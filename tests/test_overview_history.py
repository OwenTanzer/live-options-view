"""#492: the staged price-history writer. All prices here are made up."""
import copy
import gzip
import json
import os
import random
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from market_data import overview_history as h

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/overview_history_v1.json"
OPEN = int(datetime(2026, 12, 29, 14, 30, tzinfo=timezone.utc).timestamp() * 1000)
MINUTE = 60_000


def iso(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat()


def trade(price, observed, received=None, **extra):
    return {"price": price, "source": "dxlink", "price_basis": "last_trade", "observed_at": iso(observed),
            "collector_received_at": iso(received or observed + 80), "session": "regular",
            "market_session": "regular", "observation_granularity": "event", "refresh_error": None, **extra}


def daily(price, day="2026-12-29"):
    return {"price": price, "source": "yfinance", "price_basis": "daily_bar_close", "observed_at": None,
            "collector_received_at": None, "observation_granularity": "day", "observation_date": day,
            "observation_timezone": "America/Chicago", "session": "daily", "market_session": "daily"}


def strip(at, rows, **extra):
    return {"schema_version": 2, "universe_version": h.UNIVERSE_VERSION, "timestamp": iso(at),
            "feed_stale": False, "prices": rows, **extra}


def midpoint(price, received):
    return trade(price, received, observed_at=None, collector_received_at=iso(received), session=None,
                 price_basis="bid_ask_midpoint", observation_granularity=None)


def small_day():
    """Ten minutes around the open, with one missing stretch. Shared with the JS reader's test."""
    out = []
    for minute in (0, 2, 4, 10):
        at = OPEN + minute * MINUTE + 700
        out.append(strip(at, {
            "QQQ": trade(600 + minute, at - 1234), "SPY": midpoint(700 - minute, at - 400),
            "HYG": trade(76.25, OPEN - 5 * MINUTE, session="extended", market_session="premarket"),
            "10Y": daily(5.0 + minute / 100), "BTC/USD": trade(48000 + minute, at - 90, market_session="continuous")}))
    return out


def replay(strips, cadence=h.CADENCE_SECONDS):
    history = h.empty(cadence)
    for item in strips:
        history, _ = h.append(history, item)
    return history


def full_session(cadence):
    rng, price, strips = random.Random(1), {}, []
    for minute in range(390):
        at, rows = OPEN + minute * MINUTE + rng.randrange(900), {}
        for label in h.LABELS:
            price[label] = price.get(label, 50 + rng.random() * 400) * (1 + rng.gauss(0, 0.0004))
            rows[label] = trade(round(price[label], 2), at - rng.randrange(9000))
        strips.append(strip(at, rows))
    return strips, replay(strips, cadence)


@pytest.mark.parametrize("cadence, samples", [(60, 390), (120, 195), (300, 78)])
def test_full_session_replay_is_repeatable_and_small(cadence, samples):
    strips, history = full_session(cadence)
    body = h.encode(history)
    assert len(history["cycles"]) == samples and len(history["series"]) == 100
    assert body == h.encode(replay(copy.deepcopy(strips), cadence))
    assert len(gzip.compress(body)) < 256 * 1024
    assert len(body) < h.MAX_BYTES


def test_every_point_keeps_its_exact_observation_time_and_live_state():
    history, at = replay(small_day()), OPEN + 700
    qqq = history["series"]["QQQ"]
    times = [history["cycles"][c] - a for c, a in zip(qqq["c"], qqq["a"])]
    assert times == [at + m * MINUTE - 1234 for m in (0, 2, 4, 10)] and qqq["p"] == [600, 602, 604, 610]
    assert set(qqq["f"]) == {h.FLAG_LIVE | h.FLAG_PROVIDER_TIME}
    # A midpoint without a provider time is dated by receipt, says so, and is never live.
    assert set(history["series"]["SPY"]["f"]) == {h.FLAG_MIDPOINT} and history["series"]["SPY"]["a"] == [400] * 4


def test_the_same_observation_is_stored_once():
    hyg = replay(small_day())["series"]["HYG"]
    assert hyg["c"] == [0] and hyg["f"] == [h.FLAG_PROVIDER_TIME | h.FLAG_EXTENDED]


def test_daily_values_never_become_points():
    history = replay(small_day())
    assert "10Y" not in history["series"]
    assert history["dated"]["10Y"] == {"price": 5.1, "observation_date": "2026-12-29", "source": "yfinance",
                                       "observation_timezone": "America/Chicago", "price_basis": "daily_bar_close"}


@pytest.mark.parametrize("change", [
    {"stale": True}, {"refresh_error": "x"}, {"session": None}, {"market_session": "closed"},
    {"observed_at": iso(OPEN - 121_000)}, {"price_basis": "undated"}, {"source": "yfinance"}])
def test_live_needs_a_recent_provider_event_in_an_open_session(change):
    history = replay([strip(OPEN, {"QQQ": trade(600, OPEN - 100) | change})])
    assert not history["series"]["QQQ"]["f"][0] & h.FLAG_LIVE
    assert not replay([strip(OPEN, {"QQQ": trade(600, OPEN - 100)}, feed_stale=True)])["series"]["QQQ"]["f"][0] & h.FLAG_LIVE


@pytest.mark.parametrize("row", [
    trade(None, OPEN - 100), trade(float("nan"), OPEN - 100), trade(True, OPEN - 100), trade(600, OPEN + 1),
    trade(600, OPEN - 100, source="last-known"), trade(600, OPEN - 100, observed_at=None, collector_received_at=None),
    trade(600, OPEN - 100, observed_at="2026-12-29T14:30:00", collector_received_at="x"), None, "x"])
def test_unusable_rows_add_nothing(row):
    assert replay([strip(OPEN, {"QQQ": row, "NOT_LISTED": trade(1, OPEN - 1)})])["series"] == {}


def test_repeated_early_and_older_strips_change_nothing():
    first = strip(OPEN, {"QQQ": trade(600, OPEN - 100)})
    history, _ = h.append(None, first)
    before = h.encode(history)
    for at in (OPEN, OPEN + 60_000, OPEN - MINUTE):
        again, changed = h.append(history, strip(at, {"QQQ": trade(601, at - 1)}))
        assert not changed and h.encode(again) == before
    # Slightly early is still on time; the caller's history object is left alone.
    later, changed = h.append(history, strip(OPEN + 116_000, {"QQQ": trade(601, OPEN + 115_000)}))
    assert changed and h.encode(history) == before and len(later["cycles"]) == 2


def test_retention_drops_old_samples_and_renumbers_the_rest():
    strips = [strip(OPEN + m * MINUTE, {"QQQ": trade(600 + m, OPEN + m * MINUTE - 5)} | (
        {"HYG": trade(76, OPEN - 5)} if m < 4 else {})) for m in range(0, 700, 2)]
    history = h.validate(replay(strips))
    assert history["cycles"][0] == OPEN + 98 * MINUTE and len(history["cycles"]) == 301
    qqq = history["series"]["QQQ"]
    assert qqq["c"] == list(range(301)) and qqq["p"][0] == 698 and "HYG" not in history["series"]


def test_the_size_limit_drops_the_oldest_samples(monkeypatch):
    strips, _ = full_session(300)
    monkeypatch.setattr(h, "MAX_BYTES", 40_000)
    history = h.validate(replay(strips, 300))
    assert len(h.encode(history)) <= 40_000 and 1 < len(history["cycles"]) < 78
    assert history["cycles"][-1] == h._ms(strips[385]["timestamp"])


@pytest.mark.parametrize("bad", [None, {}, {"schema_version": 1}, strip(OPEN, {}, universe_version="other"), strip(OPEN, {}, timestamp="2026-12-29T14:30:00")])
def test_an_unknown_strip_is_refused(bad):
    with pytest.raises(h.HistoryError):
        h.append(None, bad)


@pytest.mark.parametrize("damage", [
    lambda x: x.update(universe_version="other"), lambda x: x["cycles"].reverse(), lambda x: x["series"]["QQQ"]["p"].pop(),
    lambda x: x["series"]["QQQ"]["c"].__setitem__(0, 99), lambda x: x.update(cadence_seconds=5)])
def test_a_damaged_history_is_never_extended(damage):
    history = replay(small_day())
    damage(history)
    with pytest.raises(h.HistoryError):
        h.append(history, strip(OPEN + 60 * MINUTE, {}))


class Store:
    """A minimal object store with the conditional writes the writer relies on."""
    def __init__(self, **objects):
        self.objects, self.writes, self.version = {k: v for k, v in objects.items()}, [], 0

    def get_object(self, Bucket, Key):
        if Key not in self.objects:
            error = RuntimeError("absent")
            error.response = {"Error": {"Code": "NoSuchKey"}}
            raise error
        body = self.objects[Key]
        return {"Body": type("Body", (), {"read": lambda _: body})(), "ETag": f'"{hash(body)}"'}

    def put_object(self, Bucket, Key, Body, IfMatch=None, IfNoneMatch=None, **_):
        current = self.objects.get(Key)
        if (IfNoneMatch == "*" and current is not None) or (IfMatch is not None and IfMatch != f'"{hash(current)}"'):
            raise RuntimeError("PreconditionFailed")
        self.writes.append(Key)
        self.objects[Key] = Body


def test_publishing_writes_only_the_history_and_never_the_strip():
    strips = [json.dumps(s).encode() for s in small_day()]
    store = Store()
    for body in strips:
        store.objects[h.SOURCE_KEY] = body
        assert h.publish_once(store, "b") == "published"
        assert store.objects[h.SOURCE_KEY] == body
    assert h.publish_once(store, "b") == "not_due"
    assert set(store.writes) == {h.HISTORY_KEY} and len(store.writes) == 4
    assert store.objects[h.HISTORY_KEY] == h.encode(replay(small_day()))


def test_a_second_writer_and_an_unreadable_history_stop_the_run():
    first, second = (json.dumps(s).encode() for s in small_day()[:2])
    store = Store()
    store.objects[h.SOURCE_KEY] = first
    h.publish_once(store, "b")
    store.objects[h.SOURCE_KEY] = second
    real = store.get_object

    def raced(Bucket, Key):
        found = real(Bucket, Key)
        if Key == h.HISTORY_KEY:
            store.objects[Key] += b" "  # someone else wrote in between
        return found
    store.get_object = raced
    with pytest.raises(RuntimeError, match="PreconditionFailed"):
        h.publish_once(store, "b")
    store.get_object = real
    store.objects[h.HISTORY_KEY] = b'{"schema_version": 9}'
    with pytest.raises(h.HistoryError):
        h.publish_once(store, "b")
    assert store.objects[h.HISTORY_KEY] == b'{"schema_version": 9}'


def test_publication_is_off_unless_switched_on(tmp_path):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("R2_", "OVERVIEW_HISTORY"))}
    run = subprocess.run([sys.executable, "-m", "market_data.overview_history", "--publish"], cwd=ROOT, env=env, capture_output=True, text=True)
    assert run.returncode == 2 and "switched off" in run.stderr
    paths = []
    for i, item in enumerate(small_day()):
        paths.append(tmp_path / f"{i}.json")
        paths[-1].write_text(json.dumps(item))
    h.main([*map(str, paths), "--out", str(tmp_path / "out.json")])
    assert (tmp_path / "out.json").read_bytes() == h.encode(replay(small_day()))


def test_no_running_service_imports_the_writer():
    users = [p for p in (ROOT / "market_data").rglob("*.py") if p.name != "overview_history.py" and "overview_history" in p.read_text(encoding="utf-8")]
    assert users == []


def test_the_shared_fixture_is_what_the_writer_produces():
    assert FIXTURE.read_bytes().strip() == h.encode(replay(small_day()))
