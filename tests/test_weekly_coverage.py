"""Offline checks for research/weekly_coverage (no network, no credentials)."""
import json
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "research" / "weekly_coverage"))
import coverage as wc  # noqa: E402

pytest.importorskip("pandas_market_calendars")

SESSIONS = wc.nyse_sessions(date(2026, 3, 23), date(2027, 1, 15))
BY_DAY = {s.day: s for s in SESSIONS}
PLAN = {r["entry_session"]: r for r in wc.holding_plan(SESSIONS)}


def test_expiry_rule_matches_collector():
    chain = pytest.importorskip("market_data.live_market.chain")
    valid = set(BY_DAY)
    for s in SESSIONS[:-10]:
        assert wc.nearest_weekly(s.day, valid) == chain.nearest_weekly_expiration(s.day, valid)


def test_regular_week():
    # Mon Nov 16 2026 -> Fri Nov 20: full 3-session hold Mon-Wed.
    mon = PLAN["2026-11-16"]
    assert (mon["archived_expiry"], mon["sessions_left"], mon["hold_sessions_incl_entry"],
            mon["hold_last_session"]) == ("2026-11-20", 4, 3, "2026-11-18")
    # Wed: Thu+Fri left -> eligible but cut to Wed-Thu by the exit-before-expiry rule.
    wed = PLAN["2026-11-18"]
    assert wed["eligible"] and wed["hold_sessions_incl_entry"] == 2 and wed["shortened_by_expiry"]
    # Thu: only the expiry session is left -> the nearest weekly falls short.
    assert PLAN["2026-11-19"]["short_reason"] == "nearest_weekly_too_close"
    assert PLAN["2026-11-20"]["short_reason"] == "expiry_day_entry"


def test_thanksgiving_week():
    # Nov 26 closed, Nov 27 early close and still the archived expiry.
    tue = PLAN["2026-11-24"]
    assert tue["archived_expiry"] == "2026-11-27" and not tue["holiday_week_expiry"]
    assert tue["sessions_left"] == 2 and tue["hold_last_session"] == "2026-11-25"
    assert PLAN["2026-11-25"]["short_reason"] == "nearest_weekly_too_close"
    assert BY_DAY[date(2026, 11, 27)].early_close


def test_holiday_friday_moves_expiry_to_thursday():
    # Christmas Friday 2026: the archived weekly is Thu Dec 24 (an early close).
    mon = PLAN["2026-12-21"]
    assert mon["archived_expiry"] == "2026-12-24" and mon["holiday_week_expiry"]
    assert mon["sessions_left"] == 3 and mon["hold_last_session"] == "2026-12-23"
    assert PLAN["2026-12-23"]["short_reason"] == "nearest_weekly_too_close"
    # Good Friday 2026 (Apr 3) -> Thu Apr 2.
    assert PLAN["2026-03-30"]["archived_expiry"] == "2026-04-02"


def _csv(rows):
    head = "TradeDate,Expiration,Strike,Type,OptionSymbol,DTE,OpenInterest,Volume,Bid,Mid,Ask,Last,IV,Delta,Gamma,Theta,Vega,UnderlyingPrice\n"
    return (head + "".join(
        f"{d},{e},{k},{t},{sym},{dte},,,{b},,{a},,,,,,,{u}\n" for d, e, k, t, sym, dte, b, a, u in rows
    )).encode()


def _key(exp, day, hhmm):
    return f"raw/weekly/{exp:%Y%m%d}/qqq_chain_{day:%Y%m%d}_{hhmm}00123456.csv"


def test_inventory_cross_session_pricing():
    exp = date(2026, 11, 20)
    mon, tue, wed = date(2026, 11, 16), date(2026, 11, 17), date(2026, 11, 18)
    a, b, far = "QQQ261120C00600000", "QQQ261120P00600000", "QQQ261120C00700000"
    bodies, listing = {}, []

    def put(day, hhmm, rows, lag_s=30):
        k = _key(exp, day, hhmm)
        bodies[k] = _csv([(day, exp, 600, "call", sym, 4, bid, ask, u) for sym, bid, ask, u in rows])
        cap = wc.parse_key(k)[2]
        listing.append({"key": k, "size": 1, "etag": "x",
                        "last_modified": (cap + timedelta(seconds=lag_s)).isoformat()})

    put(mon, "0931", [(a, 5.0, 5.2, 600), (b, 4.0, 4.2, 600), (far, "", 0.05, 600)])
    put(mon, "0945", [(a, 5.1, 5.3, 600)])  # duplicate in the 09:30 slot
    put(tue, "0932", [(a, 6.0, 6.2, 601), (b, 0, 0.1, 601)])
    put(tue, "1531", [(a, 6.5, 6.7, 602)])
    put(wed, "1031", [(a, 7.0, 7.2, 640)])
    listing.append({"key": _key(exp, date(2026, 11, 21), "1000"), "size": 1, "etag": "x",
                    "last_modified": None})  # Saturday: off-session
    manifest = {"weekly_expirations": {exp.isoformat(): [listing[0]["key"], "raw/weekly/ghost.csv"]}}

    inv = wc.inventory(listing, SESSIONS, bodies.get, manifest)
    pairs = {p["trade_session"]: p for p in inv["pairs"]}
    assert pairs["2026-11-16"]["duplicate_slot_objects"] == 1
    assert pairs["2026-11-16"]["slots_observed"] == 1 and len(pairs["2026-11-16"]["slots_missing"]) == 6
    assert pairs["2026-11-16"]["row_quote_states"] == {"ok": 2, "missing_side": 1}
    assert inv["defects"]["off_session_or_outside_rth_keys"] == [listing[-1]["key"]]
    assert inv["defects"]["manifest_indexed_not_listed"] == ["raw/weekly/ghost.csv"]
    assert inv["upload_lag_seconds"]["median"] == 30

    holds = {(h["entry_session"], h["symbol"]): h for h in inv["holds"]}
    ha = holds[("2026-11-16", a)]
    assert ha["priced_every_session"]
    assert [n["first_bid_capture"] for n in ha["later_sessions"]] == ["09:32:00", "10:31:00"]
    assert ha["later_sessions"][0]["last_bid_capture"] == "15:31:00"
    hb = holds[("2026-11-16", b)]
    assert not hb["priced_every_session"]
    assert hb["later_sessions"][0]["missing_reason"] == "only_unusable_quotes:zero_bid"
    assert hb["later_sessions"][1]["missing_reason"] == "outside_strike_window"
    assert ("2026-11-16", far) not in holds  # never had a usable entry quote
    assert inv["hold_summary"]["priced_every_later_session"] >= 1


def test_run_without_export(tmp_path):
    import run
    assert run.main(["--start", "2026-11-16", "--end", "2026-11-27", "--out", str(tmp_path)]) == 0
    rep = json.loads((tmp_path / "weekly_coverage.json").read_text())
    assert rep["archive"] is None and rep["plan_summary"]["entry_sessions"] == 9


def test_cadence_hourly_history_and_fifteen_minute_data():
    exp, day = date(2026, 12, 4), date(2026, 12, 1)
    sym = "QQQ261204C00600000"
    caps = ["0931", "0946", "1001"]
    listing = [{"key": _key(exp, day, hhmm), "size": 1, "etag": "x", "last_modified": None}
               for hhmm in caps]
    bodies = {o["key"]: _csv([(day, exp, 600, "call", sym, 3, 5.0, 5.2, 600)]) for o in listing}

    hourly = wc.inventory(listing, SESSIONS, bodies.get)["pairs"][0]
    assert hourly["cadence_seconds"] == 3600 and hourly["slots_expected"] == 7
    assert hourly["slots_observed"] == 1 and hourly["duplicate_slot_objects"] == 2
    assert hourly["finer_than_cadence"]  # 15-minute captures read at the hourly cadence

    fine = wc.inventory(listing, SESSIONS, bodies.get, cadence=wc.Cadence(day))["pairs"][0]
    assert fine["cadence_seconds"] == 900 and fine["slots_expected"] == 26
    assert fine["slots_observed"] == 3 and fine["duplicate_slot_objects"] == 0
    assert not fine["finer_than_cadence"]
    assert fine["slots_missing"][0] == "10:15"

    # Early close (Nov 27, 13:00): 14 fifteen-minute slots, last at 12:45.
    ec = wc.slot_grid(BY_DAY[date(2026, 11, 27)], wc.FIFTEEN_MIN)
    assert len(ec) == 14 and ec[-1].strftime("%H:%M") == "12:45"


def test_expanded_collection_plan_and_expiry_rule():
    rows = {r["entry_session"]: r for r in wc.expanded_plan(SESSIONS)}
    thu = rows["2026-11-19"]  # the archived nearest weekly alone left Thursday ineligible
    assert thu["weekly_roles_only"] == {"sessions_left": 5, "hold": 3}  # Nov 27: 20,23,24,25,27 (26 closed)
    wed_tg = rows["2026-11-25"]  # Wednesday before Thanksgiving
    assert wed_tg["weekly_roles_only"]["sessions_left"] == 6 and wed_tg["weekly_roles_only"]["hold"] == 3
    assert wed_tg["with_listed_dailies"]["hold"] == 3
    summary = wc.expanded_summary(list(rows.values()))
    assert summary["weekly_roles_only"]["eligible"] == summary["entry_sessions"]

    valid = set(BY_DAY)
    wed = date(2026, 11, 25)
    assert wc.expiry_collected(wed, date(2026, 11, 27), valid, expanded=False)
    assert not wc.expiry_collected(wed, date(2026, 12, 4), valid, expanded=False)
    assert wc.expiry_collected(wed, date(2026, 12, 4), valid, expanded=True)  # next weekly, 6 out
    assert wc.expiry_collected(wed, date(2026, 12, 3), valid, expanded=True)  # 5 sessions out
    assert not wc.expiry_collected(date(2026, 11, 23), date(2026, 12, 4), valid, expanded=True)  # Monday


def test_blank_rows_are_no_quote_not_absent():
    assert wc.quote_state({"Bid": "", "Ask": ""}) == "no_quote"
    assert wc.quote_state({"Bid": "", "Ask": "1.0"}) == "missing_side"
    assert wc.quote_state({"Bid": "1.0", "Ask": "1.1"}) == "ok"


def test_other_underlying_inventory_keys_window_and_cadence():
    exp, mon, tue = date(2026, 12, 4), date(2026, 11, 30), date(2026, 12, 1)
    near, far = "SPY261204C00680000", "SPY261204C00700000"
    bodies, listing = {}, []

    def put(day, hhmm, rows, spot):
        k = f"raw/weekly-spy/{exp:%Y%m%d}/spy_chain_{day:%Y%m%d}_{hhmm}00123456.csv"
        bodies[k] = _csv([(day, exp, 680, "call", sym, 4, bid, ask, spot) for sym, bid, ask in rows])
        listing.append({"key": k, "size": 1, "etag": "x", "last_modified": None})

    put(mon, "0930", [(near, 5.0, 5.2), (far, 1.0, 1.1)], 680)
    put(tue, "0930", [(near, 6.0, 6.2)], 660)  # 700 is 6.1% above 660: outside +/-5.5%
    listing.append({"key": f"raw/weekly/{exp:%Y%m%d}/qqq_chain_{mon:%Y%m%d}_093000123456.csv",
                    "size": 1, "etag": "x", "last_modified": None})
    inv = wc.inventory(listing, SESSIONS, bodies.get, cadence=wc.Cadence(mon), underlying="SPY")
    pair = {p["trade_session"]: p for p in inv["pairs"]}["2026-11-30"]
    assert pair["cadence_seconds"] == 900 and pair["slots_observed"] == 1
    holds = {(h["entry_session"], h["symbol"]): h for h in inv["holds"]}
    assert holds[("2026-11-30", near)]["later_sessions"][0]["first_bid_capture"] == "09:30:00"
    assert holds[("2026-11-30", far)]["later_sessions"][0]["missing_reason"] == "outside_strike_window"
    assert wc.parse_key(listing[-1]["key"], "SPY") is None  # QQQ keys are not SPY's


def test_window_constants_match_collector():
    config = pytest.importorskip("market_data.live_market.config")
    assert (wc.STRIKE_WINDOW, wc.WINDOW_FRACTION, wc.FIFTEEN_MIN) == (
        config.STRIKE_WINDOW, config.WEEKLY_WINDOW_FRACTION, config.WEEKLY_SNAPSHOT_SECS)
    assert not wc.outside_window(717, 680, "SPY") and wc.outside_window(718, 680, "SPY")
    assert not wc.outside_window(633, 600.4) and wc.outside_window(634, 600.4)
