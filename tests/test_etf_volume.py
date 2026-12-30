"""#494/#495: usual volume and pace for nine ETFs. All volumes here are made up."""
import json
from datetime import date, datetime, timedelta

import pytest

from market_data.nasdaq_collector import candles, collector
from market_data.nasdaq_collector import etf_volume as etf

DAYS = [date(2026, 12, d) for d in (21, 22, 23, 24, 28, 29)]


def minutes(plan):
    """plan: {day: (minute count, volume per minute)}"""
    out = []
    for day, (count, volume) in plan.items():
        start = datetime(day.year, day.month, day.day, 9, 30, tzinfo=candles.ET)
        out += [{"t": start + timedelta(minutes=i), "close": 1.0, "volume": volume} for i in range(count)]
    return out


def daily(count, volume=1000, last=date(2026, 12, 29)):
    days, day = [], last
    while len(days) < count:
        if day.weekday() < 5 and day != date(2026, 12, 25):
            days.insert(0, day)
        day -= timedelta(days=1)
    return [{"t": datetime(d.year, d.month, d.day, 9, 30, tzinfo=candles.ET), "close": 100.0, "volume": volume} for d in days]


FULL = {d: (390, 10) for d in DAYS[1:5]} | {DAYS[3]: (210, 10), DAYS[5]: (61, 30)}


def test_pace_is_exact_and_never_uses_the_early_close():
    paced, reason = etf.pace(minutes(FULL))
    assert reason is None
    assert (paced["minutes"], paced["volume"], paced["typical_volume"], paced["ratio"]) == (60, 1800, 600, 3.0)
    assert paced["baseline_dates"] == ["2026-12-22", "2026-12-23", "2026-12-28"]
    assert paced["excluded_dates"] == [{"date": "2026-12-24", "reason": "shortened_session"}]
    # All its morning minutes exist, and an extreme volume there still changes nothing.
    assert etf.pace(minutes(FULL | {DAYS[3]: (210, 10**6)}))[0]["ratio"] == 3.0


@pytest.mark.parametrize("plan, reason", [
    ({}, "no_minute_bars"),
    ({k: FULL[k] for k in DAYS[2:]}, "fewer_than_3_full_length_sessions"),
    (FULL | {DAYS[1]: (30, 10)}, "minutes_missing"),
    (FULL | {DAYS[5]: (61, None)}, "minutes_missing"),
    ({d: (c, 0 if d != DAYS[5] else v) for d, (c, v) in FULL.items()}, "baseline_volume_is_zero")])
def test_a_missing_pace_is_null_with_a_reason(plan, reason):
    paced, why = etf.pace(minutes(plan))
    assert paced["ratio"] is None and why == reason


def test_a_minute_gap_is_not_filled_but_a_reported_zero_counts():
    bars = minutes(FULL)
    index = next(i for i, b in enumerate(bars) if b["t"].date() == DAYS[5]) + 20
    assert etf.pace(bars[:index] + bars[index + 1:])[0]["ratio"] is None
    bars[index]["volume"] = 0
    assert etf.pace(bars)[0]["ratio"] == (1800 - 30) / 600


def test_a_day_with_missing_minutes_is_named():
    paced, reason = etf.pace(minutes({DAYS[0]: (390, 10)} | FULL | {DAYS[2]: (30, 10)}))
    assert reason is None and {"date": "2026-12-23", "reason": "minutes_missing"} in paced["excluded_dates"]


def test_average_covers_twenty_named_sessions_and_lists_the_early_close():
    bars = daily(25)
    bars[-1]["volume"] = 5
    averaged, reason = etf.average(bars)
    assert reason is None and averaged["volume"] == 1000 and averaged["to"] == "2026-12-28"
    assert averaged["shortened_dates"] == ["2026-12-24"] and averaged["from"] == bars[-21]["t"].date().isoformat()
    assert etf.average(daily(12)) == ({"volume": None, "sessions": 20, "from": None, "to": None, "shortened_dates": []}, "fewer_than_20_earlier_sessions")
    bars[-5]["volume"] = None
    assert etf.average(bars)[1] == "volume_missing_in_20_session_window"


def test_every_symbol_has_a_row_and_one_failure_stays_alone():
    def fetch(symbol):
        if symbol == "KRE":
            raise RuntimeError("https://provider.example/secret?token=abc")
        return {"bars": daily(25)}
    payload = etf.build(fetch, lambda _: {"bars": minutes(FULL)}, datetime(2026, 12, 29, 16, tzinfo=candles.UTC))
    assert tuple(payload["symbols"]) == etf.SYMBOLS and len(etf.SYMBOLS) == 9
    assert payload["symbols"]["KRE"]["reasons"] == ["source_unavailable:RuntimeError"]
    assert "secret" not in json.dumps(payload, allow_nan=False)
    assert all(row["reasons"] == [] for symbol, row in payload["symbols"].items() if symbol != "KRE")
    # Null always travels with a reason.
    for row in payload["symbols"].values():
        assert (row["pace"]["ratio"] is not None and row["average"]["volume"] is not None) or row["reasons"]


def test_the_current_early_close_day_says_so():
    plan = {date(2026, 12, d): (390, 10) for d in (21, 22, 23)} | {DAYS[3]: (61, 10)}
    assert etf.row(daily(25, last=DAYS[3]), minutes(plan))["reasons"] == ["pace:current_session_shortened"]


def test_the_running_publisher_does_not_import_this():
    source = (collector.__file__, candles.__file__, collector.__file__.replace("collector.py", "cli.py"), collector.__file__.replace("collector.py", "publish.py"))
    assert all("etf_volume" not in open(path, encoding="utf-8").read() for path in source)
