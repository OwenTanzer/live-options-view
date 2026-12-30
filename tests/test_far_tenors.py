"""#493: hourly one- and three-month QQQ captures. Every quote here is made up."""
import csv
import io
import json
import math
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

import market_data.live_market as collector  # noqa: E402
from market_data.live_market import far_tenors as far  # noqa: E402
from market_data.live_market import weekly  # noqa: E402
from verify_weekly_collection import FakeS3  # noqa: E402

ET, TODAY, SPOT = collector.ET, date(2026, 12, 29), 674.5
FIXTURE = ROOT / "tests" / "fixtures" / "far_tenors_v1.json"
LISTED = ["2026-12-29", "2026-12-30", "2026-12-31", "2027-01-06", "2027-01-15", "2027-01-22", "2027-01-29",
          "2027-02-19", "2027-03-19", "2027-03-31", "2027-06-18"]


def at(hour, minute, second=0, day=TODAY):
    return ET.localize(datetime(day.year, day.month, day.day, hour, minute, second))


def nested(expiration, strikes):
    code = expiration.replace("-", "")[2:]
    return {"expiration-date": expiration, "strikes": [
        {"strike-price": str(k), "call": f"QQQ   {code}C{k * 1000:08d}", "put": f"QQQ   {code}P{k * 1000:08d}",
         "call-streamer-symbol": f".QQQ{code}C{k}", "put-streamer-symbol": f".QQQ{code}P{k}"} for k in strikes]}


def premium(strike, years, kind, vol=0.2, forward=678.0):
    a = math.log(forward / strike) / (vol * math.sqrt(years)) + vol * math.sqrt(years) / 2
    n = lambda x: (1 + math.erf(x / math.sqrt(2))) / 2  # noqa: E731
    call = forward * n(a) - strike * n(a - vol * math.sqrt(years))
    return call if kind == "C" else call - forward + strike


class Feed:
    """Quotes every subscribed contract, and records when it was touched."""

    def __init__(self, clock):
        self.clock, self.known, self.touched, self.calls = clock, set(), [], []

    def add_option_subscriptions(self, symbols, *, monthly=False):
        assert monthly
        added = set(symbols) - self.known
        self.known |= added
        self.touched.append((self.clock(), "subscribe"))
        return len(added) * 4

    def capture_state(self, symbols):
        now = self.clock()
        self.touched.append((now, "capture"))
        self.calls.append(list(symbols))
        stamp = (now - timedelta(seconds=1)).isoformat()
        state = {}
        for symbol in symbols:
            if symbol == "QQQ":
                state[symbol] = {"bid": SPOT - 0.01, "ask": SPOT + 0.01, "bid_ts": stamp, "ask_ts": stamp}
            elif symbol in self.known:
                code, kind, strike = symbol[4:10], symbol[10], int(symbol[11:])
                expiry = at(16, 0, day=datetime.strptime(code, "%y%m%d").date())
                mid = premium(strike, (expiry - now).total_seconds() / (365 * 86400), kind)
                state[symbol] = {"bid": round(mid * 0.995, 2), "ask": round(mid * 1.005 + 0.01, 2),
                                 "bid_ts": stamp, "ask_ts": stamp, "oi": 100, "volume": 5}
        return now, state


class Session:
    """A session_ended event whose waiting moves a pretend clock."""

    def __init__(self, start, end):
        self.now, self.end = start, end

    def wait(self, seconds):
        self.now += timedelta(seconds=seconds)
        return self.now >= self.end


def run(start=at(9, 30), end=at(16, 0), s3=None, environ={"FAR_TENORS": "1"}, fetch=None, feed=None):
    session = Session(start, end)
    feed = feed or Feed(lambda: session.now)
    feed.clock = lambda: session.now
    s3 = s3 or FakeS3({"dates": []})
    fetch = fetch or (lambda: [nested(e, range(400, 800)) for e in LISTED])
    far.run(s3, feed, fetch, session.now.date(), session, clock=lambda: session.now, environ=environ)
    return s3, feed


@pytest.fixture(autouse=True)
def session_hours(monkeypatch):
    def bounds(day):
        return (at(9, 30, day=day), at(13 if day == date(2026, 12, 24) else 16, 0, day=day))
    monkeypatch.setattr(collector, "_weekly_session_bounds", bounds)


def test_closest_listed_expiration_inside_each_range():
    assert [(e["expiration"], e["tenor"], e["days"]) for e in far.far_expirations(TODAY, LISTED)] == [
        ("2027-01-29", "about_one_month", 31), ("2027-03-31", "about_three_months", 92)]
    assert far.far_expirations(TODAY, ["2026-12-30", "2027-02-19", "2027-06-18"]) == []
    # A tie goes to the nearer date, and the order of the listing does not matter.
    assert far.far_expirations(TODAY, ["2027-01-30", "2027-01-26"])[0]["expiration"] == "2027-01-26"


def test_a_full_day_is_seven_hourly_captures_away_from_the_minute_snapshots():
    s3, feed = run()
    keys = [k for k in s3.put_calls if k.endswith(".csv")]
    assert len(keys) == 14 and {k.split("/")[2] for k in keys} == {"20270129", "20270331"}
    times = sorted({k.rsplit("_", 1)[1][:6] for k in keys})
    assert times == ["093830", "103730", "113730", "123730", "133730", "143730", "153730"]
    assert {moment.second for moment, _ in feed.touched} == {30}
    index = json.loads(s3.store["manifest.json"])
    assert index["weekly_expirations"].keys() == {"2027-01-29", "2027-03-31"} and index["dates"] == []


def test_the_same_day_chain_is_never_read_or_subscribed():
    _, feed = run()
    symbols = feed.known | {s for call in feed.calls for s in call}
    assert symbols and not any(s.startswith((".QQQ261229", ".QQQ261230", ".QQQ261231", ".QQQ270106")) for s in symbols)
    # Two expirations, 45 or fewer strikes each, calls and puts.
    assert len(feed.known) <= 180


def test_the_early_close_ends_captures():
    day = date(2026, 12, 24)
    s3, _ = run(at(9, 30, day=day), at(16, 0, day=day), fetch=lambda: [nested("2027-01-22", range(400, 800))])
    assert [k.rsplit("_", 1)[1][:4] for k in s3.put_calls if k.endswith(".csv")] == ["0938", "1037", "1137", "1237"]


def test_a_restart_in_the_same_hour_reuses_the_file_and_repairs_the_index():
    s3, _ = run(end=at(10, 0))
    before = [k for k in s3.store if k.endswith(".csv")]
    s3._stamp("manifest.json", json.dumps({"dates": []}).encode())
    run(start=at(9, 50), end=at(10, 20), s3=s3)
    assert [k for k in s3.store if k.endswith(".csv")] == before
    assert sum(map(len, json.loads(s3.store["manifest.json"])["weekly_expirations"].values())) == 2


def test_it_is_off_by_default():
    def fail():
        raise AssertionError("fetched while off")
    for environ in ({}, {"FAR_TENORS": "0"}, {"FAR_TENORS": "true"}):
        s3, feed = run(environ=environ, fetch=fail)
        assert s3.put_calls == [] and feed.touched == []


def test_budget_stops_before_first_subscription(monkeypatch):
    monkeypatch.setattr(far, "MAX_SYMBOLS", 10)
    s3, feed = run()
    assert not feed.known and not s3.put_calls


@pytest.mark.parametrize("flag", ["0", "1"])
def test_runner_reuses_only_qqq_discovery(monkeypatch, flag):
    from queue import Queue
    from threading import Event
    from market_data.live_market import runner

    starts, calls = [], []

    def discover(token, today, calendar, ticker, **kwargs):
        calls.append(ticker)
        if "listed_out" in kwargs:
            kwargs["listed_out"].append(ticker)
        return [ticker]

    monkeypatch.setenv("FAR_TENORS", flag)
    monkeypatch.setattr(runner, "WEEKLY_UNDERLYINGS", ("QQQ", "SPY"))
    monkeypatch.setattr(runner, "past_stop", lambda: False)
    monkeypatch.setattr(collector, "_load_calendar", lambda: set())
    monkeypatch.setattr(runner, "load_collection_chains", discover)
    monkeypatch.setattr(runner.threading, "Thread", lambda **kw: type("Worker", (), {"start": lambda self: starts.append(kw)})())
    queue, stop = Queue(), Event()
    runner._discover_weekly_collections("fixture", TODAY, queue, stop, ("store", "feed"))
    assert calls == ["QQQ", "SPY"] and queue.get_nowait() == ["QQQ"] and queue.get_nowait() == ["SPY"]
    assert len(starts) == int(flag)
    if starts:
        worker = starts[0]
        assert worker["target"] is far.run and worker["daemon"]
        store, feed, fetch, day, event = worker["args"]
        assert (store, feed, fetch(), day, event) == ("store", "feed", ["QQQ"], TODAY, stop)


def test_failures_are_retried_and_one_expiration_does_not_block_the_other():
    class Flaky(FakeS3):
        failed = 0

        def put_object(self, Bucket, Key, Body, **kwargs):  # noqa: N803
            if "20270129" in Key and self.failed < 2:
                self.failed += 1
                raise RuntimeError("storage")
            return super().put_object(Bucket, Key, Body, **kwargs)
    attempts = []

    def fetch():
        attempts.append(1)
        if len(attempts) < 3:
            raise RuntimeError("broker")
        return [nested(e, range(400, 800)) for e in LISTED]
    s3, _ = run(end=at(10, 0), s3=Flaky({"dates": []}), fetch=fetch)
    assert len(attempts) == 3
    assert sorted(k.split("/")[2] for k in s3.put_calls if k.endswith(".csv")) == ["20270129", "20270331"]


def test_no_usable_quote_writes_nothing():
    class Silent(Feed):
        def capture_state(self, symbols):
            now, state = super().capture_state(symbols)
            return now, {k: v for k, v in state.items() if k == "QQQ"}
    s3, _ = run(end=at(10, 0), feed=Silent(None))
    assert s3.put_calls == []


def test_files_match_the_weekly_archive_byte_for_byte():
    """Same strikes, same quotes: the staged writer and the running one must agree."""
    now, expiration = at(9, 38, 30), "2027-01-29"
    feed = Feed(lambda: now)
    strikes = collector._parse_expiration_strikes(nested(expiration, range(645, 705, 5)))
    feed.known = {row[s] for row in strikes for s in ("call_sym", "put_sym")}
    _, state = feed.capture_state(["QQQ", *sorted(feed.known)])
    old = (now - timedelta(seconds=weekly.STALE_FEED_SECS + 1)).isoformat()
    symbols = sorted(feed.known)
    state[symbols[0]]["bid_ts"] = old                                      # one stale side
    state[symbols[1]].update(bid=5.0, ask=4.0)                             # crossed
    del state[symbols[2]]                                                  # never quoted
    s3 = FakeS3({"dates": []})
    key = collector.take_weekly_snapshot(s3, feed, strikes, expiration, TODAY, now, state=state)
    want = s3.store[key].decode()
    import pandas as pd
    got = io.StringIO()
    table = far.rows(far.window(strikes, SPOT), state, expiration, TODAY, now, weekly.weekly_underlying(state, now))
    pd.DataFrame(table, columns=weekly.WEEKLY_CHAIN_COLUMNS).to_csv(got, index=False)
    assert got.getvalue() == want


def fixture():
    """What the archive holds after one far capture, for market_mcp's own test."""
    s3, _ = run(end=at(9, 40))
    keep = ("TradeDate", "Expiration", "Strike", "Type", "OptionSymbol", "Bid", "Ask", "UnderlyingPrice",
            "BidReceivedAt", "AskReceivedAt")
    files = {}
    for key in sorted(k for k in s3.store if k.endswith(".csv")):
        out = io.StringIO()
        writer = csv.DictWriter(out, keep, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        writer.writerows(csv.DictReader(io.StringIO(s3.store[key].decode())))
        files[key] = out.getvalue().splitlines()
    return {"note": "Made-up quotes from tests/test_far_tenors.py; not market data.",
            "weekly_expirations": json.loads(s3.store["manifest.json"])["weekly_expirations"], "files": files}


def test_the_shared_fixture_is_current():
    assert json.loads(FIXTURE.read_text(encoding="utf-8")) == fixture()


if __name__ == "__main__":  # python tests/test_far_tenors.py rewrites the fixture
    collector._weekly_session_bounds = lambda day: (at(9, 30, day=day), at(16, 0, day=day))
    FIXTURE.write_text(json.dumps(fixture(), indent=0) + "\n", encoding="utf-8", newline="\n")
