"""Focused offline verification for MOO-149 weekly-expiry collection."""

import csv
import io
import json
import sys
import threading
from datetime import date, datetime, timedelta
from pathlib import Path
from queue import Queue
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import market_data.live_market as collector


class FakeBody:
    def __init__(self, payload: bytes):
        self.payload = payload

    def read(self):
        return self.payload


class MissingKey(Exception):
    response = {"Error": {"Code": "NoSuchKey"}}


class PreconditionFailed(Exception):
    """What R2 raises when a conditional write loses the race."""

    response = {"Error": {"Code": "PreconditionFailed"}}


class FakeS3:
    """In-memory R2 stub that models ETags and conditional writes.

    `manifest.json` is written compare-and-swap now, so a double that accepted
    every `put_object` would pass whether or not the precondition was sent. The
    stub therefore keeps a version per object, returns it as the ETag, and
    rejects a stale `IfMatch` (or a create-only `IfNoneMatch` against an
    existing object) the way the service does.
    """

    def __init__(self, manifest=None):
        self.store = {}
        self.etags = {}
        self.version = 0
        self.put_calls = []
        self.conflicts = 0
        if manifest is not None:
            self._stamp("manifest.json", json.dumps(manifest).encode())

    def _stamp(self, key, payload):
        self.version += 1
        self.store[key] = payload
        self.etags[key] = f'"{self.version}"'
        return {"ETag": self.etags[key]}

    def get_object(self, Bucket, Key):  # noqa: N803
        if Key not in self.store:
            raise MissingKey(Key)
        return {"Body": FakeBody(self.store[Key]), "ETag": self.etags[Key]}

    def put_object(self, Bucket, Key, Body, **kwargs):  # noqa: N803
        payload = Body if isinstance(Body, bytes) else Body.encode()
        current = self.etags.get(Key)
        expected = kwargs.get("IfMatch")
        create_only = kwargs.get("IfNoneMatch")
        if expected is not None and expected != current:
            self.conflicts += 1
            raise PreconditionFailed(f"IfMatch {expected} != {current}")
        if create_only == "*" and current is not None:
            self.conflicts += 1
            raise PreconditionFailed(f"{Key} already exists")
        self.put_calls.append(Key)
        return self._stamp(Key, payload)

    def list_objects_v2(self, Bucket, Prefix):  # noqa: N803
        return {
            "Contents": [
                {"Key": key} for key in sorted(self.store) if key.startswith(Prefix)
            ]
        }


class FakeFeed:
    def __init__(self, state, clock=None):
        self.state = state
        self.clock = clock

    def get_state(self):
        return {key: dict(value) for key, value in self.state.items()}

    def capture_state(self, symbols):
        return self.clock(), {key: dict(self.state[key]) for key in symbols if key in self.state}


class FakeResponse:
    def __init__(self, expirations):
        self.expirations = expirations

    def raise_for_status(self):
        return None

    def json(self):
        return {"data": {"items": [{"expirations": self.expirations}]}}


def _weekday_calendar(start: date, end: date, holidays=()):
    holidays = set(holidays)
    days = set()
    current = start
    while current <= end:
        if current.weekday() < 5 and current not in holidays:
            days.add(current)
        current += timedelta(days=1)
    return days


def _expiration(exp_date: str, strike: int):
    compact = exp_date.replace("-", "")[2:]
    return {
        "expiration-date": exp_date,
        "strikes": [{
            "strike-price": str(strike),
            "call": {"symbol": f"QQQ   {compact}C{strike * 1000:08d}"},
            "put": {"symbol": f"QQQ   {compact}P{strike * 1000:08d}"},
        }],
    }


def assert_equal(actual, expected, label):
    if actual != expected:
        raise AssertionError(f"{label}: expected {expected!r}, got {actual!r}")


def test_nearest_weekly_selection_matches_pipeline_behavior():
    normal_days = _weekday_calendar(date(2026, 8, 24), date(2026, 8, 28))
    assert_equal(
        collector.nearest_weekly_expiration(date(2026, 8, 25), normal_days),
        date(2026, 8, 28),
        "normal Friday EoW",
    )

    holiday_days = _weekday_calendar(
        date(2026, 6, 29), date(2026, 7, 3), holidays={date(2026, 7, 3)}
    )
    assert_equal(
        collector.nearest_weekly_expiration(date(2026, 7, 2), holiday_days),
        date(2026, 7, 2),
        "holiday-shortened EoW",
    )


def test_chain_load_selects_current_and_actual_weekly_expiration():
    original_get = collector.requests.get
    original_calendar = collector._load_calendar
    expirations = [
        _expiration("2026-08-26", 700),
        _expiration("2026-08-28", 700),
    ]
    def get_chain(*args, **kwargs):
        assert_equal(kwargs["headers"]["Authorization"], "Bearer session-token",
                     "weekly chain uses OAuth bearer authentication")
        return FakeResponse(expirations)
    collector.requests.get = get_chain
    collector._load_calendar = lambda: _weekday_calendar(
        date(2026, 8, 24), date(2026, 8, 28)
    )
    try:
        current, current_exp, weekly, weekly_exp = collector.load_chain(
            "session-token", date(2026, 8, 26)
        )
        assert_equal(current_exp, "2026-08-26", "current expiration")
        assert_equal(weekly_exp, "2026-08-28", "weekly expiration")
        assert_equal(current[0]["strike"], 700.0, "current strike parsed")
        assert_equal(weekly[0]["strike"], 700.0, "weekly strike parsed")
    finally:
        collector.requests.get = original_get
        collector._load_calendar = original_calendar


def test_missing_weekly_chain_does_not_break_current_expiration():
    original_get = collector.requests.get
    original_calendar = collector._load_calendar
    collector.requests.get = lambda *args, **kwargs: FakeResponse([
        _expiration("2026-08-26", 700),
    ])
    collector._load_calendar = lambda: _weekday_calendar(
        date(2026, 8, 24), date(2026, 8, 28)
    )
    try:
        current, current_exp, weekly, weekly_exp = collector.load_chain(
            "session-token", date(2026, 8, 26)
        )
        assert_equal(current_exp, "2026-08-26", "current expiration preserved")
        assert_equal(len(current), 1, "current chain preserved")
        assert_equal(weekly_exp, "2026-08-28", "intended weekly expiration reported")
        assert_equal(weekly, [], "weekly collection disabled only")
    finally:
        collector.requests.get = original_get
        collector._load_calendar = original_calendar


def test_fifteen_minute_regular_session_slots():
    et = collector.ET
    day = date(2026, 8, 25)

    def at(hour, minute):
        return et.localize(datetime(day.year, day.month, day.day, hour, minute))

    assert_equal(collector._weekly_snapshot_slot(at(9, 29)), None, "before open")
    assert_equal(collector._weekly_snapshot_slot(at(9, 30)), at(9, 30), "open slot")
    assert_equal(collector._weekly_snapshot_slot(at(9, 44)), at(9, 30), "same slot")
    assert_equal(collector._weekly_snapshot_slot(at(9, 45)), at(9, 45), "next slot")
    assert_equal(collector._weekly_snapshot_slot(at(10, 29)), at(10, 15), "fourth slot")
    assert_equal(collector._weekly_snapshot_slot(at(15, 59)), at(15, 45), "last slot")
    slots = {collector._weekly_snapshot_slot(at(9, 30) + timedelta(minutes=m))
             for m in range(390)}
    assert_equal(len(slots), 26, "26 slots in a regular session")
    assert_equal(collector.WEEKLY_SNAPSHOT_SECS, 15 * 60, "weekly cadence")
    assert_equal(collector._weekly_snapshot_slot(at(16, 0)), None, "at close")
    assert_equal(collector.SNAPSHOT_SECS, 60, "0DTE cadence unchanged")


def test_weekly_csv_manifest_and_restart_idempotency():
    trade_date = date(2026, 8, 25)
    expiration = "2026-08-28"
    observed = collector.ET.localize(datetime(2026, 8, 25, 10, 31, 2, 123456))
    call_sym = ".QQQ260828C700"
    put_sym = ".QQQ260828P700"
    strikes = [{
        "strike": 700.0,
        "call_sym": call_sym,
        "put_sym": put_sym,
        "call_occ": "QQQ260828C00700000",
        "put_occ": "QQQ260828P00700000",
    }]
    feed = FakeFeed({
        "QQQ": {"bid": 699.9, "ask": 700.1, "last": 700.0},
        call_sym: {
            "bid": 5.0, "ask": 5.2, "last": 5.1, "oi": 123, "volume": 12,
            "volatility": 0.2, "delta": 0.55, "gamma": 0.03,
            "theta": -0.4, "vega": 0.1,
        },
        put_sym: {
            "bid": 4.8, "ask": 5.0, "last": 4.9, "oi": 456, "volume": 34,
            "volatility": 0.21, "delta": -0.45, "gamma": 0.03,
            "theta": -0.4, "vega": 0.1,
        },
    })
    original_manifest = {
        "dates": ["2026-08-25"],
        "note": "authoritative pipeline metadata",
        "updated_at": "before",
    }
    for data in feed.state.values():
        data.update(bid_ts=observed.isoformat(), ask_ts=observed.isoformat(),
                    last_ts=observed.isoformat())
    s3 = FakeS3(original_manifest)

    key = collector.take_weekly_snapshot(
        s3, feed, strikes, expiration, trade_date, observed
    )
    expected_key = (
        "raw/weekly/20260828/qqq_chain_20260825_103102123456.csv"
    )
    assert_equal(key, expected_key, "expiry-dated weekly key")

    rows = list(csv.DictReader(io.StringIO(s3.store[key].decode())))
    assert_equal(list(rows[0])[:18], collector.PIPELINE_CHAIN_COLUMNS, "pipeline CSV columns first, in order")
    assert_equal(list(rows[0]), collector.WEEKLY_CHAIN_COLUMNS, "quote-time columns appended")
    assert_equal(rows[0]["BidReceivedAt"], observed.isoformat(), "bid receipt time")
    assert_equal(rows[0]["BidObservedAt"], "", "no provider time in fixture stays blank")
    assert_equal(len(rows), 2, "call and put rows")
    assert_equal(rows[0]["TradeDate"], "2026-08-25", "trade date")
    assert_equal(rows[0]["Expiration"], expiration, "actual expiration")
    assert_equal(rows[0]["DTE"], "3", "aging DTE")
    assert_equal(rows[0]["OpenInterest"], "123", "settled OI passthrough")

    manifest = json.loads(s3.store["manifest.json"])
    assert_equal(manifest["dates"], original_manifest["dates"], "dates preserved")
    assert_equal(manifest["note"], original_manifest["note"], "metadata preserved")
    assert_equal(
        manifest["weekly_expirations"][expiration], [expected_key],
        "weekly snapshot indexed by actual expiration",
    )

    second = collector.take_weekly_snapshot(
        s3, feed, strikes, expiration, trade_date,
        collector.ET.localize(datetime(2026, 8, 25, 10, 44, 59)),
    )
    assert_equal(second, expected_key, "restart reuses same slot")
    weekly_csv_puts = [item for item in s3.put_calls if item.startswith("raw/weekly/")]
    assert_equal(len(weekly_csv_puts), 1, "one CSV per 15-minute slot")
    next_slot = collector.ET.localize(datetime(2026, 8, 25, 10, 45, 3))
    for data in feed.state.values():
        data.update(bid_ts=next_slot.isoformat(), ask_ts=next_slot.isoformat(),
                    last_ts=next_slot.isoformat())
    third = collector.take_weekly_snapshot(
        s3, feed, strikes, expiration, trade_date, next_slot,
    )
    assert_equal(third, "raw/weekly/20260828/qqq_chain_20260825_104503000000.csv",
                 "next 15-minute slot writes a new key in the same layout")
    weekly_csv_puts = [item for item in s3.put_calls if item.startswith("raw/weekly/")]
    assert_equal(len(weekly_csv_puts), 2, "one CSV per slot")
    manifest = json.loads(s3.store["manifest.json"])
    assert_equal(manifest["weekly_expirations"][expiration], [expected_key, third],
                 "both slots indexed under the expiry, sorted")
    restarted = collector.take_weekly_snapshot(
        s3, feed, strikes, expiration, trade_date,
        collector.ET.localize(datetime(2026, 8, 25, 10, 59, 30)),
    )
    assert_equal(restarted, third, "restart late in the slot reuses its key")


def _snapshot_fixture():
    observed = collector.ET.localize(datetime(2026, 8, 25, 10, 31))
    strikes = [{"strike": 700.0, "call_sym": "C", "put_sym": "P",
                "call_occ": "C", "put_occ": "P"}]
    state = {
        "QQQ": {"bid": 699.9, "ask": 700.1},
        "C": {"bid": 5, "ask": 6, "oi": 0},
        "P": {"bid": 4, "ask": 5},
    }
    for data in state.values():
        data.update(bid_ts=observed.isoformat(), ask_ts=observed.isoformat())
    return observed, strikes, state


def test_missing_or_stale_data_remains_retryable_after_restart():
    observed, strikes, state = _snapshot_fixture()
    for invalid in ({}, {"QQQ": state["QQQ"]},
                    {key: {**data, "bid_ts": (observed - timedelta(minutes=3)).isoformat()}
                     for key, data in state.items()}):
        s3 = FakeS3({"dates": []})
        key = collector.take_weekly_snapshot(s3, FakeFeed(invalid), strikes,
                                            "2026-08-28", observed.date(), observed)
        assert_equal(key, None, "no successful snapshot for unavailable data")
        assert_equal(s3.put_calls, [], "failed observation claims no CSV or manifest slot")
        # Fresh feed object simulates restarting with data inside the same slot.
        key = collector.take_weekly_snapshot(s3, FakeFeed(state), strikes,
                                            "2026-08-28", observed.date(), observed)
        rows = list(csv.DictReader(io.StringIO(s3.store[key].decode())))
        assert_equal(float(rows[0]["OpenInterest"]), 0, "observed zero retained")
        assert_equal(rows[1]["OpenInterest"], "", "unknown OI stays blank")
        assert_equal(rows[0]["Volume"], "", "unknown volume stays blank")
        assert_equal(len(rows[0]), 22, "18 pipeline columns + 4 quote-time columns")
        second = collector.take_weekly_snapshot(s3, FakeFeed({}), strikes,
                                               "2026-08-28", observed.date(), observed)
        assert_equal(second, key, "restart reuses only a successful observation")


def test_manifest_failure_reuses_written_csv():
    observed, strikes, state = _snapshot_fixture()
    class FailOnceS3(FakeS3):
        fail = True
        def put_object(self, Bucket, Key, Body, **kwargs):
            if Key == "manifest.json" and self.fail:
                self.fail = False
                raise RuntimeError("simulated manifest failure")
            return super().put_object(Bucket, Key, Body, **kwargs)
    s3 = FailOnceS3({"dates": ["preserve"], "metadata": {"keep": True}})
    try:
        collector.take_weekly_snapshot(s3, FakeFeed(state), strikes,
                                       "2026-08-28", observed.date(), observed)
    except RuntimeError as exc:
        assert "simulated manifest failure" in str(exc)
    else:
        raise AssertionError("manifest failure must propagate for retry")
    key = collector.take_weekly_snapshot(s3, FakeFeed({}), strikes,
                                        "2026-08-28", observed.date(), observed)
    assert_equal(len([k for k in s3.put_calls if k.endswith(".csv")]), 1,
                 "manifest retry creates no duplicate CSV")
    manifest = json.loads(s3.store["manifest.json"])
    assert_equal(manifest["weekly_expirations"]["2026-08-28"], [key], "index repaired")
    assert_equal(manifest["dates"], ["preserve"], "daily dates retained")
    assert_equal(manifest["metadata"], {"keep": True}, "metadata retained")


def test_early_close_holiday_and_timezone_boundaries():
    at = lambda day, h, m: collector.ET.localize(datetime(2026, 11, day, h, m))
    assert_equal(collector._weekly_snapshot_slot(at(27, 12, 59)), at(27, 12, 45),
                 "last shortened-session slot")
    for ts in (at(27, 13, 0), at(27, 13, 30), at(26, 10, 30), at(28, 10, 30)):
        assert_equal(collector._weekly_snapshot_slot(ts), None, "closed exchange")
    assert_equal(collector._weekly_snapshot_slot(at(27, 12, 59).astimezone(collector.timezone.utc)),
                 at(27, 12, 45), "slot selection normalizes timezone")


def test_calendar_failure_leaves_weekly_slot_retryable():
    observed, strikes, state = _snapshot_fixture()
    s3 = FakeS3()
    with patch.object(collector, "_weekly_session_bounds", side_effect=RuntimeError("calendar offline")):
        try:
            collector.take_weekly_snapshot(s3, FakeFeed(state), strikes,
                                           "2026-08-28", observed.date(), observed)
        except RuntimeError:
            pass
        else:
            raise AssertionError("calendar failure must not invent a session")
    assert_equal(s3.put_calls, [], "calendar failure writes nothing")
    assert collector.take_weekly_snapshot(s3, FakeFeed(state), strikes,
                                         "2026-08-28", observed.date(), observed)


def _nyse_like(start, end):
    # Thanksgiving 2026 (Thu Nov 26) closed; Christmas Fri Dec 25 closed.
    return _weekday_calendar(start, end, holidays={date(2026, 11, 26), date(2026, 12, 25)})


def test_collection_expirations_one_to_five_sessions_and_next_weekly():
    days = _nyse_like(date(2026, 11, 16), date(2027, 1, 8))
    listed = sorted(d.isoformat() for d in days)  # a daily listing on every session

    def chosen(today):
        return [(c["expiration"], c["roles"], c["sessions_out"])
                for c in collector.collection_expirations(today, listed, days)]

    assert_equal(chosen(date(2026, 11, 23)), [
        ("2026-11-24", ["dte_1_5"], 1), ("2026-11-25", ["dte_1_5"], 2),
        ("2026-11-27", ["nearest_weekly", "dte_1_5"], 3),
        ("2026-11-30", ["dte_1_5"], 4), ("2026-12-01", ["dte_1_5"], 5),
    ], "Monday: 1-5 sessions, holiday skipped, no next weekly before Wednesday")
    assert_equal(chosen(date(2026, 11, 25))[-1], ("2026-12-04", ["next_weekly"], 6),
                 "Wednesday adds next week's weekly beyond the window")
    assert_equal(chosen(date(2026, 11, 27))[0], ("2026-11-27", ["nearest_weekly"], 0),
                 "expiry day keeps the existing 0DTE weekly archive")
    assert_equal(chosen(date(2026, 11, 27))[-1], ("2026-12-04", ["dte_1_5", "next_weekly"], 5),
                 "Friday: next weekly inside the window is collected once")
    assert_equal(chosen(date(2026, 12, 21))[2], ("2026-12-24", ["nearest_weekly", "dte_1_5"], 3),
                 "holiday Friday moves the weekly to Thursday")
    sparse = ["2026-11-27", "2026-12-04"]  # only Friday weeklies listed
    assert_equal([c["expiration"] for c in collector.collection_expirations(date(2026, 11, 30), sparse, days)],
                 ["2026-12-04"], "unlisted expiries are never collected")
    assert_equal(collector.collection_expirations(date(2026, 11, 25), listed, set()),
                 [{"expiration": "2026-11-27", "roles": ["nearest_weekly"], "sessions_out": None}],
                 "no calendar: nearest weekly only")


def test_load_collection_chains_fetches_once_and_parses_each_expiry():
    original_get = collector.requests.get
    calls = []
    expirations = [_expiration(d, 700) for d in
                   ("2026-11-24", "2026-11-25", "2026-11-27", "2026-11-30", "2026-12-01", "2026-12-04")]
    def get_chain(*args, **kwargs):
        calls.append(args)
        return FakeResponse(expirations)
    collector.requests.get = get_chain
    try:
        got = collector.load_collection_chains(
            "session-token", date(2026, 11, 25), _nyse_like(date(2026, 11, 16), date(2027, 1, 8)))
    finally:
        collector.requests.get = original_get
    assert_equal(len(calls), 1, "one chain request")
    assert_equal([c["expiration"] for c in got],
                 ["2026-11-27", "2026-11-30", "2026-12-01", "2026-12-04"], "listed expiries in the set")
    assert_equal(got[0]["strikes"][0]["call_occ"], "QQQ261127C00700000", "strikes parsed per expiry")


def test_unusable_qqq_nearest_weekly_keeps_farther_expiries():
    today = date(2026, 11, 30)
    calendar = _nyse_like(date(2026, 11, 16), date(2027, 1, 8))
    current = _expiration(today.isoformat(), 700)
    farther = [_expiration(day, 700) for day in ("2026-12-01", "2026-12-07")]
    nearest = {"expiration-date": "2026-12-04", "strikes": [None, {"strike-price": "invalid"}]}
    for malformed_nearest in ([], [nearest]):
        with patch.object(collector, "_load_calendar", return_value=calendar), \
                patch.object(collector.requests, "get", return_value=FakeResponse(
                    [current, *farther, *malformed_nearest])):
            current_strikes, _, weekly_strikes, _ = collector.load_chain("session-token", today)
            expanded = collector.load_collection_chains("session-token", today, calendar)
        assert_equal(bool(current_strikes), True, "valid current chain unaffected")
        assert_equal(weekly_strikes, [], "missing or malformed nearest weekly unavailable")
        assert_equal([c["expiration"] for c in expanded], ["2026-12-01", "2026-12-07"],
                     "other listed QQQ expiries still usable")


def test_runner_starts_live_capture_while_weekly_discovery_waits():
    from contextlib import ExitStack
    from market_data.live_market import overview_sources, runner

    feed_started = threading.Event()
    lookup_started = threading.Event()
    capture_started = threading.Event()
    discovered_all = threading.Event()
    fixture_finished = threading.Event()
    archive_started = threading.Event()
    all_tickers = ("QQQ", "IBIT", "SPY", "SLV", "DRAM", "USO", "NVDA", "GOOGL",
                   "IWM", "AAPL", "MSFT", "AMZN", "META", "TSLA", "GLD")
    attempted = []
    discovered = []
    stops = []
    startup_entries = []
    first_capture = []
    cancellation = []

    class PublishedCollections(Queue):
        def put(self, entries):
            super().put(entries)
            discovered.extend(c["underlying"] for c in entries)
            if len(discovered) == len(all_tickers) - 1:
                discovered_all.set()

    class SessionFeed:
        def __init__(self, *_):
            pass

        def set_subscriptions(self, option_syms, price_syms):
            assert set(all_tickers) <= set(price_syms)

        def start(self):
            feed_started.set()

        def wait_ready(self, **_):
            return True

        wait_first_data = wait_ready

        def needs_reauth(self):
            return False

        def restart_if_dead(self):
            pass

        def get_state(self):
            return {}

        def stop(self):
            stops.append(True)

    def load_collections(_, today, calendar, ticker):
        assert feed_started.is_set(), "discovery must run after the live feed starts"
        attempted.append(ticker)
        if ticker == "QQQ":
            lookup_started.set()
            assert capture_started.wait(5), "live capture was blocked by the slow QQQ lookup"
        elif ticker == "SPY":
            raise TimeoutError("fixture optional chain timeout")
        return [{"underlying": ticker, "expiration": "2026-12-07"}]

    def live_capture(*_, **__):
        try:
            first_capture.extend((archive_started.wait(5), lookup_started.wait(5), not discovered))
            capture_started.set()
            first_capture.append(discovered_all.wait(5))
        finally:
            fixture_finished.set()

    def archive_loop(s3, feed, startup, today, **kwargs):
        startup_entries.extend(startup)
        cancellation.append(kwargs["session_ended"])
        archive_started.set()

    class Registry:
        def set_session(self, *_):
            pass

        def clear_session(self, **_):
            pass

    stubs = {
        "make_s3": lambda: None,
        "_classify_startup": lambda *_: None,
        "restore_state": lambda *_: None,
        "load_rvol_baseline": lambda *_: {},
        "tasty_auth": lambda _: {"access_token": "fixture", "streamer_url": "fixture", "streamer_token": "fixture"},
        "classify_tier": lambda _: "fixture",
        "load_chain": lambda *_: ([], "2026-11-30", [], "2026-12-04"),
        "load_collection_chains": load_collections,
        "DXLinkFeed": SessionFeed,
        "_log_ticker_health": lambda *_: None,
        "price_writer_plan": lambda: "fixture-no-price-writer",
        "health_loop": lambda *_: None,
        "weekly_snapshot_loop": archive_loop,
        "Queue": PublishedCollections,
        "_publication_queue": lambda *_: None,
        "take_snapshot": live_capture,
        "past_stop": fixture_finished.is_set,
        "push_health": lambda *_: None,
        "finalize_rvol_baseline": lambda *_: None,
    }
    with ExitStack() as stack:
        for name, value in stubs.items():
            stack.enter_context(patch.object(runner, name, value))
        # Run the fixture inside its own exchange session even on overnight CI.
        opened = runner.ET.localize(datetime(2026, 11, 30, 10))
        clock = stack.enter_context(patch.object(runner, "datetime"))
        clock.now.side_effect = lambda zone: opened.astimezone(zone)
        stack.enter_context(patch.object(runner._entry, "_exchange_session_dates",
                                         return_value={opened.date()}))
        stack.enter_context(patch.object(runner, "WEEKLY_UNDERLYINGS", all_tickers))
        stack.enter_context(patch.object(runner, "UNDERLYING_SESSIONS", {}))
        stack.enter_context(patch.object(runner._entry, "_load_calendar", return_value=set()))
        stack.enter_context(patch.object(overview_sources, "resolve_futures"))
        stack.enter_context(patch.object(runner.time, "sleep"))
        runner._run_session(None, Registry())

        fixture_finished.clear()
        failure_discovery_started = threading.Event()

        def observe_discovery(*_):
            failure_discovery_started.set()

        def unexpected_feed_failure(_):
            assert failure_discovery_started.wait(5), "weekly discovery should already be running"
            raise RuntimeError("unexpected fixture feed failure")

        archive_started.clear()
        with patch.object(runner, "_discover_weekly_collections", observe_discovery), \
                patch.object(SessionFeed, "restart_if_dead", unexpected_feed_failure):
            try:
                runner._run_session(None, Registry())
            except RuntimeError as exc:
                assert_equal(str(exc), "unexpected fixture feed failure", "runner propagates the failure")
            else:
                raise AssertionError("expected the fixture feed failure to propagate")
        assert archive_started.wait(5), "weekly archive worker should have been started"

    assert_equal(attempted, list(all_tickers), "all 15 underlyings retained in discovery")
    assert_equal(first_capture, [True, True, True, True],
                 "archive started, QQQ discovery remains pending at first live capture, then discovery completes")
    assert_equal(discovered, [ticker for ticker in all_tickers if ticker != "SPY"],
                 "slow QQQ lookup and timed-out SPY remain isolated")
    assert_equal(startup_entries, [], "expanded QQQ discovery starts without the legacy nearest weekly")
    assert_equal(stops, [True], "fixture session stops normally")
    assert_equal([event.is_set() for event in cancellation], [True, True],
                 "archive workers are cancelled on success and unexpected failure")


def test_every_window_contract_written_with_stale_sides_blank():
    observed = collector.ET.localize(datetime(2026, 11, 30, 10, 31, 0))
    fresh = observed.isoformat()
    stale = (observed - timedelta(minutes=5)).isoformat()
    provider = "2026-11-30T15:30:59.500000+00:00"
    def strike(k):
        return {"strike": float(k), "call_sym": f".C{k}", "put_sym": f".P{k}",
                "call_occ": f"QQQ261204C00{k}000", "put_occ": f"QQQ261204P00{k}000"}
    strikes = [strike(k) for k in (600, 601, 602, 700)]  # 700 is outside the window
    state = {
        "QQQ": {"bid": 600.9, "ask": 601.1, "bid_ts": fresh, "ask_ts": fresh, "last": 601.0, "last_ts": fresh},
        ".C600": {"bid": 5.0, "ask": 5.2, "bid_ts": fresh, "ask_ts": fresh,
                  "bid_observed_at": provider, "ask_observed_at": provider, "oi": 10},
        ".P600": {"bid": 4.0, "ask": 4.2, "bid_ts": stale, "ask_ts": fresh, "oi": 11},
        ".C601": {"bid": 4.5, "ask": 4.4, "bid_ts": fresh, "ask_ts": fresh},  # crossed
        # .P601, .C602 and .P602 were never quoted
    }
    s3 = FakeS3({"dates": []})
    key = collector.take_weekly_snapshot(s3, FakeFeed(state), strikes, "2026-12-04",
                                         observed.date(), observed)
    rows = list(csv.DictReader(io.StringIO(s3.store[key].decode())))
    by_symbol = {row["OptionSymbol"]: row for row in rows}
    assert_equal(len(rows), 6, "a row for every contract in the strike window")
    assert_equal(set(by_symbol), {f"QQQ261204{t}00{k}000" for t in "CP" for k in (600, 601, 602)},
                 "out-of-window strike excluded")
    c600 = by_symbol["QQQ261204C00600000"]
    assert_equal((c600["Bid"], c600["Ask"], c600["Mid"]), ("5.0", "5.2", "5.1"), "fresh two-sided row")
    assert_equal((c600["BidReceivedAt"], c600["AskObservedAt"]), (fresh, provider), "per-side times")
    p600 = by_symbol["QQQ261204P00600000"]
    assert_equal((p600["Bid"], p600["BidReceivedAt"], p600["Ask"], p600["Mid"]),
                 ("", "", "4.2", ""), "stale bid blank with its time; no mid")
    assert_equal(float(p600["OpenInterest"]), 11, "row kept with its other fields")
    c601 = by_symbol["QQQ261204C00601000"]
    assert_equal((c601["Bid"], c601["Ask"], c601["AskReceivedAt"]), ("", "", ""), "crossed quote blank")
    p602 = by_symbol["QQQ261204P00602000"]
    assert_equal((p602["Bid"], p602["Ask"], p602["BidReceivedAt"]), ("", "", ""), "unquoted contract blank")

    no_quotes = {k: v for k, v in state.items() if k == "QQQ"}
    s3_empty = FakeS3({"dates": []})
    assert_equal(collector.take_weekly_snapshot(s3_empty, FakeFeed(no_quotes), strikes, "2026-12-04",
                                                observed.date(), observed), None,
                 "no fresh two-sided quote: slot stays retryable")
    assert_equal(s3_empty.put_calls, [], "nothing written without a usable quote")


def test_loop_collects_each_expiry_once_per_slot():
    import market_data.live_market.sessions as sessions
    now = collector.ET.localize(datetime(2026, 11, 25, 10, 31, 0))
    fresh = now.isoformat()
    feed = FakeFeed({"QQQ": {"bid": 600.9, "ask": 601.1, "bid_ts": fresh, "ask_ts": fresh}}, lambda: now)
    subscribed = []
    feed.add_option_subscriptions = lambda syms: subscribed.append(list(syms))
    def strikes(exp, ks):
        return [{"strike": float(k), "call_sym": f".{exp}C{k}", "put_sym": f".{exp}P{k}"} for k in ks]
    collections = [
        {"expiration": "2026-11-27", "roles": ["nearest_weekly", "dte_1_5"], "strikes": strikes("a", (600,))},
        {"expiration": "2026-11-30", "roles": ["dte_1_5"], "strikes": strikes("b", (600, 641, 700))},
        {"expiration": "2026-12-04", "roles": ["next_weekly"], "strikes": strikes("c", (561, 560))},
    ]
    written = []
    def take(s3, feed_, strikes_, expiry, today, ts, ticker="QQQ", *, state):
        written.append(expiry)
        if expiry == "2026-11-30" and written.count(expiry) == 1:
            raise RuntimeError("storage hiccup")
        return f"key-{expiry}"
    class FixedNow:
        @staticmethod
        def now(tz=None):
            return now
    discovered = Queue()
    discovered.put([{**c, "underlying": "QQQ"} for c in collections[1:]])
    with patch.object(sessions, "past_stop", side_effect=[False, False, True]), \
            patch.object(sessions, "take_weekly_snapshot", side_effect=take), \
            patch.object(sessions, "datetime", FixedNow), \
            patch.object(sessions.time, "sleep"):
        sessions.weekly_snapshot_loop(None, feed, collections[:1], now.date(), discovered=discovered)
    assert_equal(written, ["2026-11-27", "2026-11-30", "2026-12-04", "2026-11-30"],
                 "each expiry once per slot; a failed expiry retries without blocking others")
    assert_equal(subscribed[0], [".bC600", ".bP600", ".bC641", ".bP641", ".cC561", ".cP561"],
                 "window subscriptions for non-nearest expiries only (+/-40 of spot)")


def test_delayed_storage_keeps_each_expirys_actual_capture_and_slot():
    from market_data.live_market import sessions

    before = collector.ET.localize(datetime(2026, 11, 30, 10, 44, 59, 800000))
    after = collector.ET.localize(datetime(2026, 11, 30, 10, 45, 0, 200000))
    current_time = before

    def build_collections():
        return [{"underlying": "QQQ", "expiration": expiry, "roles": ["dte_1_5"],
                 "strikes": [{"strike": 600, "call_sym": f"C{label}", "put_sym": f"P{label}",
                              "call_occ": f"C{label}", "put_occ": f"P{label}"}]}
                for label, expiry in (("first", "2026-12-01"), ("second", "2026-12-02"))]

    def quotes(on, bid):
        received = (on - timedelta(milliseconds=100)).isoformat()
        return {symbol: {"bid": 600 if symbol == "QQQ" else bid,
                         "ask": 601 if symbol == "QQQ" else bid + 0.25,
                         "bid_ts": received, "ask_ts": received}
                for symbol in ("QQQ", "Cfirst", "Pfirst", "Csecond", "Psecond")}

    feed = FakeFeed(quotes(before, 2.0), lambda: current_time)
    feed.add_option_subscriptions = lambda _: None

    class DelayedList(FakeS3):
        def list_objects_v2(self, **kwargs):
            nonlocal current_time
            if current_time == before:
                current_time = after
                feed.state = quotes(after, 3.0)
            return super().list_objects_v2(**kwargs)

    class FixtureClock:
        @staticmethod
        def now(tz=None):
            return current_time

    s3 = DelayedList({"dates": []})
    with patch.object(sessions, "past_stop", side_effect=[False, False, True]), \
            patch.object(sessions, "datetime", FixtureClock), \
            patch.object(sessions.time, "sleep"):
        sessions.weekly_snapshot_loop(s3, feed, build_collections(), before.date())

    csv_keys = [key for key in s3.put_calls if key.endswith(".csv")]
    assert_equal(csv_keys, [
        "raw/weekly/20261201/qqq_chain_20261130_104459800000.csv",
        "raw/weekly/20261202/qqq_chain_20261130_104500200000.csv",
        "raw/weekly/20261201/qqq_chain_20261130_104500200000.csv",
    ], "keys use each capture's real time, with one write per expiry and slot")
    for key, instant, bid in zip(csv_keys, [before, after, after], ["2.0", "3.0", "3.0"]):
        rows = list(csv.DictReader(io.StringIO(s3.store[key].decode())))
        assert_equal({(row["Bid"], row["BidReceivedAt"]) for row in rows},
                     {(bid, (instant - timedelta(milliseconds=100)).isoformat())},
                     "stored quotes match the captured state even when storage spans the boundary")


def test_weekly_snapshot_commits_through_one_clock_publication_contract():
    import uuid
    from market_data.live_market import publications, weekly_one_clock as woc

    class Missing(Exception):
        response = {"Error": {"Code": "NoSuchKey"}}

    class ConditionalStore:
        def __init__(self):
            self.data = {}

        def get_object(self, *, Bucket, Key, **_):
            if Key not in self.data:
                raise Missing()
            return {"Body": io.BytesIO(self.data[Key]), "ETag": publications.digest(self.data[Key])}

        def put_object(self, *, Bucket, Key, Body, ContentType, IfNoneMatch=None, IfMatch=None):
            if IfNoneMatch and Key in self.data or IfMatch and publications.digest(self.data.get(Key, b"")) != IfMatch:
                raise RuntimeError("precondition")
            self.data[Key] = Body

    observed = collector.ET.localize(datetime(2026, 11, 30, 10, 46, 5))
    fresh = observed.isoformat()
    strikes = [{"strike": 600.0, "call_sym": ".C", "put_sym": ".P",
                "call_occ": "QQQ261204C00600000", "put_occ": "QQQ261204P00600000"}]
    state = {"QQQ": {"bid": 599.9, "ask": 600.1, "bid_ts": fresh, "ask_ts": fresh},
             ".C": {"bid": 5.0, "ask": 5.2, "bid_ts": fresh, "ask_ts": fresh,
                    "bid_observed_at": "2026-11-30T15:46:04.250000+00:00"}}
    archive = FakeS3({"dates": []})
    key = collector.take_weekly_snapshot(archive, FakeFeed(state), strikes, "2026-12-04",
                                         observed.date(), observed)
    body = archive.store[key]
    records = woc.project_weekly_snapshot(key, observed, body, ["dte_1_5", "next_weekly"], 5)
    assert_equal(records[0]["id"], key, "record identity is the archive key (names expiry, date, capture)")
    assert_equal(records[0]["value"]["expiration"], "2026-12-04", "expiry identity in the value")
    assert_equal(records[0]["value"]["sessionsOut"], 5, "sessions out")
    assert_equal((records[0]["value"]["twoSided"], records[0]["value"]["blankBids"]), (1, 1), "coverage counts")
    assert_equal(records[0]["value"]["newestQuoteReceivedAt"], fresh, "row quote times summarized")

    store = ConditionalStore()
    descriptor = woc.WEEKLY_DESCRIPTOR
    log_ = publications.PublicationLog(store, "fixture", source=descriptor["id"], instrument="QQQ",
                                       owner=descriptor["owner"], outputs=descriptor["outputs"],
                                       session_basis=descriptor["session_basis"])
    result = log_.publish(publication_id=str(uuid.uuid5(uuid.NAMESPACE_URL, key)), records=records,
                          evidence=woc.weekly_evidence(body), created_at=observed.isoformat())
    entry = json.loads(store.data[result["key"]])
    assert_equal(result["key"], "publications/v1/collector-weekly-chain/QQQ/entries/000000000001.json",
                 "first entry of the weekly stream")
    assert_equal(entry["records"][0]["eventAt"], "2026-11-30T15:46:05.000Z", "eventAt = capture time, UTC ms")
    assert_equal(entry["records"][0]["session"], "2026-11-30", "new-york session")
    assert_equal(entry["evidence"][0]["schema"], "collector.weekly.csv.v2", "CSV evidence schema")
    assert_equal(store.data[entry["evidence"][0]["key"]], body, "evidence is the exact archived CSV")
    changed = [{**records[0], "value": {**records[0]["value"], "contracts": 99}}]
    try:
        log_.publish(publication_id=str(uuid.uuid5(uuid.NAMESPACE_URL, key + "/2")), records=changed,
                     evidence=woc.weekly_evidence(body), created_at=observed.isoformat())
    except publications.PublicationError:
        pass
    else:
        raise AssertionError("same identity and revision with different content must fail")
    try:
        woc.project_weekly_snapshot(key.replace("20261204", "20261211"), observed, body, ["dte_1_5"], 5)
    except ValueError:
        pass
    else:
        raise AssertionError("a key naming another expiry must be refused")


def _spy_strikes(exp_compact, ks):
    return [{"strike": float(k), "call_sym": f".SPY{exp_compact}C{k}", "put_sym": f".SPY{exp_compact}P{k}",
             "call_occ": f"SPY{exp_compact}C00{k}000", "put_occ": f"SPY{exp_compact}P00{k}000"} for k in ks]


def test_other_underlying_has_own_prefix_manifest_spot_and_window():
    from market_data.live_market import weekly
    from market_data.live_market.manifest import ManifestDamaged
    observed = collector.ET.localize(datetime(2026, 11, 30, 10, 31, 2, 5))
    fresh = observed.isoformat()
    strikes = _spy_strikes("261204", (640, 643, 680, 717, 720))  # +/-5.5% of 680 = +/-37.4
    state = {"SPY": {"bid": 679.9, "ask": 680.1, "bid_ts": fresh, "ask_ts": fresh},
             **{f".SPY261204{t}{k}": {"bid": 2.0, "ask": 2.1, "bid_ts": fresh, "ask_ts": fresh}
                for t in "CP" for k in (640, 643, 680, 717, 720)}}
    qqq_manifest = {"dates": ["2026-11-30"], "weekly_expirations": {"2026-12-04": ["raw/weekly/x.csv"]}}
    s3 = FakeS3(qqq_manifest)
    before = s3.store["manifest.json"]
    key = collector.take_weekly_snapshot(s3, FakeFeed(state), strikes, "2026-12-04",
                                         observed.date(), observed, ticker="SPY")
    assert_equal(key.startswith("raw/weekly-spy/20261204/spy_chain_20261130_103102"), True,
                 f"own archive prefix and file name ({key})")
    rows = list(csv.DictReader(io.StringIO(s3.store[key].decode())))
    assert_equal(sorted({float(r["Strike"]) for r in rows}), [643.0, 680.0, 717.0],
                 "window is +/-5.5% of spot, not QQQ's +/-$33")
    assert_equal({r["UnderlyingPrice"] for r in rows}, {"680.0"}, "spot from the underlying's own quote")
    index = json.loads(s3.store["manifests/weekly/SPY.json"])
    assert_equal((index["underlying"], index["weekly_expirations"]), ("SPY", {"2026-12-04": [key]}),
                 "indexed in the underlying's own manifest")
    assert_equal(s3.store["manifest.json"], before, "manifest.json untouched")
    again = collector.take_weekly_snapshot(s3, FakeFeed(state), strikes, "2026-12-04",
                                           observed.date(), observed + timedelta(minutes=5), ticker="SPY")
    assert_equal(again, key, "restart in the same slot reuses the key")
    assert_equal(collector.take_weekly_snapshot(FakeS3({"dates": []}), FakeFeed({"QQQ": state["SPY"]}),
                                                strikes, "2026-12-04", observed.date(), observed,
                                                ticker="SPY"), None,
                 "no fresh SPY spot (QQQ's does not count): slot stays retryable")
    assert_equal((weekly.weekly_archive_prefix("QQQ"), weekly._weekly_day_prefix("2026-12-04", observed.date())),
                 ("raw/weekly", "raw/weekly/20261204/qqq_chain_20261130_"), "QQQ keys unchanged")
    assert_equal(weekly.weekly_strike_window(600.4), (600, 33), "QQQ window unchanged")
    assert_equal(len(weekly.weekly_window_symbols(strikes, 680.0, ticker="SPY")), 10,
                 "subscription reach is the window x 40/33 (+/-45.3 at 680)")
    damaged = FakeS3({"dates": []})
    damaged._stamp("manifests/weekly/SPY.json", json.dumps({"underlying": "IWM"}).encode())
    try:
        weekly._update_weekly_manifest(damaged, "2026-12-04", key, "SPY")
    except ManifestDamaged:
        pass
    else:
        raise AssertionError("a manifest naming another underlying must be refused")


def test_load_collection_chains_per_underlying():
    original_get = collector.requests.get
    urls = []
    def spy_exp(exp_date):
        e = _expiration(exp_date, 680)
        for side in ("call", "put"):
            e["strikes"][0][side]["symbol"] = e["strikes"][0][side]["symbol"].replace("QQQ", "SPY")
        return e
    def get_chain(url, *args, **kwargs):
        urls.append(url)
        return FakeResponse([spy_exp(d) for d in ("2026-11-30", "2026-12-01", "2026-12-02", "2026-12-04")])
    collector.requests.get = get_chain
    try:
        got = collector.load_collection_chains(
            "session-token", date(2026, 11, 30), _nyse_like(date(2026, 11, 16), date(2027, 1, 8)), ticker="SPY")
    finally:
        collector.requests.get = original_get
    assert_equal(urls[0].endswith("/option-chains/SPY/nested"), True, "the underlying's own chain")
    assert_equal([(c["underlying"], c["expiration"]) for c in got],
                 [("SPY", "2026-12-01"), ("SPY", "2026-12-02"), ("SPY", "2026-12-04")],
                 "listed 1-5 session expiries and the nearest weekly; 0DTE (11-30) not in the set")
    assert_equal(got[0]["strikes"][0]["call_occ"], "SPY261201C00680000", "SPY contracts parsed")


def test_loop_runs_each_underlying_on_its_own_spot():
    import market_data.live_market.sessions as sessions
    now = collector.ET.localize(datetime(2026, 11, 25, 10, 31, 0))
    fresh = now.isoformat()
    feed = FakeFeed({"QQQ": {"bid": 600.9, "ask": 601.1, "bid_ts": fresh, "ask_ts": fresh},
                     "SPY": {"bid": 679.9, "ask": 680.1, "bid_ts": fresh, "ask_ts": fresh}}, lambda: now)
    subscribed = []
    feed.add_option_subscriptions = lambda syms: subscribed.append(list(syms))
    collections = [
        {"expiration": "2026-11-27", "roles": ["nearest_weekly"], "strikes":
            [{"strike": 600.0, "call_sym": ".QC", "put_sym": ".QP"}]},
        {"underlying": "SPY", "expiration": "2026-11-27", "roles": ["nearest_weekly"],
         "strikes": _spy_strikes("261127", (680, 760))},
        {"underlying": "IWM", "expiration": "2026-11-27", "roles": ["nearest_weekly"],
         "strikes": [{"strike": 240.0, "call_sym": ".IC", "put_sym": ".IP"}]},
    ]
    written = []
    def take(s3, feed_, strikes_, expiry, today, ts, ticker="QQQ", *, state):
        written.append((ticker, expiry))
        return f"key-{ticker}-{expiry}"
    class FixedNow:
        @staticmethod
        def now(tz=None):
            return now
    with patch.object(sessions, "past_stop", side_effect=[False, False, True]), \
            patch.object(sessions, "take_weekly_snapshot", side_effect=take), \
            patch.object(sessions, "datetime", FixedNow), \
            patch.object(sessions.time, "sleep"):
        sessions.weekly_snapshot_loop(None, feed, collections, now.date())
    assert_equal(written, [("QQQ", "2026-11-27"), ("SPY", "2026-11-27"), ("IWM", "2026-11-27")],
                 "the same expiry is a separate collection per underlying, once per slot")
    assert_equal(subscribed[0], [".SPY261127C680", ".SPY261127P680"],
                 "SPY's nearest weekly subscribes its window on SPY spot; QQQ's keeps its startup set; "
                 "IWM without a fresh spot subscribes nothing")


def test_one_clock_projection_names_the_underlying():
    from market_data.live_market import weekly_one_clock as woc
    body = ("TradeDate,Expiration,Strike,Type,OptionSymbol,DTE,OpenInterest,Volume,Bid,Mid,Ask,Last,IV,"
            "Delta,Gamma,Theta,Vega,UnderlyingPrice,BidReceivedAt,AskReceivedAt,BidObservedAt,AskObservedAt\n"
            "2026-11-30,2026-12-04,680,call,SPY261204C00680000,4,,,2.0,2.05,2.1,,,,,,,680,t,t,,\n").encode()
    key = "raw/weekly-spy/20261204/spy_chain_20261130_103102000005.csv"
    observed = collector.ET.localize(datetime(2026, 11, 30, 10, 31, 2))
    rec = woc.project_weekly_snapshot(key, observed, body, ["dte_1_5"], 4, underlying="SPY")[0]
    assert_equal((rec["value"]["underlying"], rec["value"]["expiration"]), ("SPY", "2026-12-04"),
                 "underlying and expiry identity in the value")
    assert_equal("SPY" in woc.WEEKLY_DESCRIPTOR["instruments"], True, "SPY is a stream instrument")
    for bad_key, bad_underlying in ((key, "IWM"), (key.replace("spy_chain", "iwm_chain"), "SPY")):
        try:
            woc.project_weekly_snapshot(bad_key, observed, body, ["dte_1_5"], 4, underlying=bad_underlying)
        except ValueError:
            continue
        raise AssertionError("a key or rows naming another underlying must be refused")


def run():
    tests = [
        test_nearest_weekly_selection_matches_pipeline_behavior,
        test_chain_load_selects_current_and_actual_weekly_expiration,
        test_missing_weekly_chain_does_not_break_current_expiration,
        test_fifteen_minute_regular_session_slots,
        test_weekly_csv_manifest_and_restart_idempotency,
        test_missing_or_stale_data_remains_retryable_after_restart,
        test_manifest_failure_reuses_written_csv,
        test_early_close_holiday_and_timezone_boundaries,
        test_calendar_failure_leaves_weekly_slot_retryable,
        test_collection_expirations_one_to_five_sessions_and_next_weekly,
        test_load_collection_chains_fetches_once_and_parses_each_expiry,
        test_unusable_qqq_nearest_weekly_keeps_farther_expiries,
        test_runner_starts_live_capture_while_weekly_discovery_waits,
        test_every_window_contract_written_with_stale_sides_blank,
        test_loop_collects_each_expiry_once_per_slot,
        test_delayed_storage_keeps_each_expirys_actual_capture_and_slot,
        test_weekly_snapshot_commits_through_one_clock_publication_contract,
        test_other_underlying_has_own_prefix_manifest_spot_and_window,
        test_load_collection_chains_per_underlying,
        test_loop_runs_each_underlying_on_its_own_spot,
        test_one_clock_projection_names_the_underlying,
    ]
    for test in tests:
        test()
        print(f"PASS {test.__name__}")
    print(f"\n{len(tests)} weekly collection checks passed.")


if __name__ == "__main__":
    run()
