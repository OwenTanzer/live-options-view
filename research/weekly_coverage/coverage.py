"""Weekly-expiry archive coverage for multi-session option holds (read-only, offline).

Question: which (session, expiry) pairs in the collector's nearest-weekly archive
(`raw/weekly/<EXPIRY>/qqq_chain_<TRADE>_<HHMMSSffffff>.csv`, written by
`market_data/live_market/weekly.py`) can price the SAME contract across sessions,
and where usable bid/ask quotes or timestamps go missing.

Two layers:

* `holding_plan` is structural. From the trading calendar and the collector's own
  expiry rule (`nearest_weekly_expiration`: the week's Friday, or the last trading
  day before it), it says which entry sessions can hold the archived weekly
  contract for the proposed window. It reads no archive data.
* `inventory` reads a bounded read-only export (object listing + CSV bodies +
  manifest). It checks slot coverage, manifest indexing, upload lag and
  cross-session pricing of each entered contract. It never connects to R2.

Proposed provisional replay rules (research settings, not approved):

* The entry session counts as hold session 1.
* `sessions_left` = trading sessions strictly after the entry session, up to and
  including the expiry session. Entry is eligible only if `sessions_left >= 2`.
* The last hold session is the earlier of: entry session + (max_sessions - 1),
  and the session before the expiry session (exit by the session before expiry,
  even when that shortens the maximum).
* Marks are observed bids from archived snapshots only. Nothing between snapshots
  is inferred: no intra-hour crossing, no fill at a stop threshold.
"""
from __future__ import annotations

import csv
import io
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Callable, Iterable, Mapping, Optional
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
HOURLY = 60 * 60                # WEEKLY_SNAPSHOT_SECS before the 15-minute change
FIFTEEN_MIN = 15 * 60           # market_data/live_market/config.py WEEKLY_SNAPSHOT_SECS now
STRIKE_WINDOW = 33              # market_data/live_market/config.py STRIKE_WINDOW
STALE_FEED_SECS = 120           # market_data/live_market/config.py STALE_FEED_SECS
WINDOW_FRACTION = 0.055         # market_data/live_market/config.py WEEKLY_WINDOW_FRACTION (non-QQQ)
KEY_RE = re.compile(r"^raw/weekly/(\d{8})/qqq_chain_(\d{8})_(\d{6,12})\.csv$")


def key_re(underlying: str = "QQQ") -> re.Pattern:
    """QQQ: raw/weekly/<EXP>/qqq_chain_...; others: raw/weekly-<sym>/<EXP>/<sym>_chain_..."""
    if underlying == "QQQ":
        return KEY_RE
    sym = re.escape(underlying.lower())
    return re.compile(rf"^raw/weekly-{sym}/(\d{{8}})/{sym}_chain_(\d{{8}})_(\d{{6,12}})\.csv$")


def outside_window(strike: float, spot: float, underlying: str = "QQQ") -> bool:
    """The collector's strike window: QQQ +/-$33 of rounded spot, others +/-5.5% of spot."""
    if underlying == "QQQ":
        return abs(strike - round(spot)) > STRIKE_WINDOW
    return abs(strike - spot) > WINDOW_FRACTION * spot
OCC_RE = re.compile(r"^([A-Z]+)(\d{6})([CP])(\d{8})$")


@dataclass(frozen=True)
class Session:
    day: date
    open: datetime   # tz-aware ET
    close: datetime  # tz-aware ET

    @property
    def early_close(self) -> bool:
        return (self.close - self.open) < timedelta(hours=6, minutes=30)


def nyse_sessions(start: date, end: date) -> list[Session]:
    """NYSE sessions with exchange hours (holidays and early closes), as the collector uses."""
    import pandas_market_calendars as mcal
    sched = mcal.get_calendar("NYSE").schedule(start_date=start.isoformat(), end_date=end.isoformat())
    return [Session(idx.date(),
                    row["market_open"].to_pydatetime().astimezone(ET),
                    row["market_close"].to_pydatetime().astimezone(ET))
            for idx, row in sched.iterrows()]


def nearest_weekly(day: date, valid_days: set[date]) -> date:
    """Mirror of `market_data.live_market.chain.nearest_weekly_expiration` (parity-tested)."""
    expiry = day + timedelta(days=(4 - day.weekday()) % 7)
    for _ in range(30):
        if expiry in valid_days:
            return expiry
        expiry -= timedelta(days=1)
    raise ValueError(f"no trading day at or before the Friday of {day}")


class Cadence:
    """Slot length per session: hourly archive history, 15-minute from a cutover session.

    The key layout carries no cadence, so the cutover is an explicit input: the
    first session collected entirely at 15 minutes. The deploy session itself
    (a restart mid-session) stays hourly here, and its extra 15-minute captures
    show up as `finer_than_cadence` instead of being silently regridded.
    """

    def __init__(self, fifteen_min_from: Optional[date] = None):
        self.fifteen_min_from = fifteen_min_from

    def __call__(self, day: date) -> int:
        if self.fifteen_min_from is not None and day >= self.fifteen_min_from:
            return FIFTEEN_MIN
        return HOURLY


def slot_grid(s: Session, secs: int = HOURLY) -> list[datetime]:
    """Regular-session slot starts at `secs`, as `_weekly_snapshot_slot` floors them."""
    out, t = [], s.open
    while t < s.close:
        out.append(t)
        t += timedelta(seconds=secs)
    return out


def slot_of(ts: datetime, s: Session, secs: int = HOURLY) -> Optional[datetime]:
    if not s.open <= ts < s.close:
        return None
    k = int((ts - s.open).total_seconds() // secs)
    return s.open + timedelta(seconds=k * secs)


# -- structural layer ---------------------------------------------------------

def holding_plan(sessions: list[Session], min_sessions_left: int = 2,
                 max_sessions: int = 3) -> list[dict]:
    """One row per entry session: archived expiry, eligibility and the feasible hold."""
    valid = {s.day for s in sessions}
    index = {s.day: i for i, s in enumerate(sessions)}
    last_known = sessions[-1].day if sessions else None
    rows = []
    for i, s in enumerate(sessions):
        nominal_friday = s.day + timedelta(days=(4 - s.day.weekday()) % 7)
        if nominal_friday > last_known:
            continue  # calendar window too short to resolve this week's expiry
        expiry = nearest_weekly(s.day, valid)
        j = index[expiry]
        sessions_left = j - i
        eligible = sessions_left >= min_sessions_left
        hold_last = min(i + max_sessions - 1, j - 1) if eligible else None
        row = {
            "entry_session": s.day.isoformat(),
            "weekday": s.day.strftime("%a"),
            "archived_expiry": expiry.isoformat(),
            "holiday_week_expiry": expiry != nominal_friday,
            "sessions_left": sessions_left,
            "eligible": eligible,
            "hold_sessions_incl_entry": (hold_last - i + 1) if eligible else 0,
            "hold_last_session": sessions[hold_last].day.isoformat() if eligible else None,
            "shortened_by_expiry": eligible and (hold_last - i + 1) < max_sessions,
            "early_close_sessions_in_hold": [sessions[k].day.isoformat()
                                             for k in range(i, (hold_last + 1) if eligible else i)
                                             if sessions[k].early_close],
            "short_reason": None,
        }
        if not eligible:
            row["short_reason"] = ("expiry_day_entry" if sessions_left == 0
                                   else "nearest_weekly_too_close")
        rows.append(row)
    return rows


def next_weekly(day: date, valid_days: set[date]) -> date:
    """The following week's weekly expiry (collector role `next_weekly`)."""
    return nearest_weekly(day + timedelta(days=7 - day.weekday()), valid_days)


def expanded_plan(sessions: list[Session], max_sessions: int = 3,
                  max_sessions_out: int = 5) -> list[dict]:
    """Longest hold per entry session under the expanded collection set.

    `weekly_roles_only` uses only expiries the collector collects whenever they
    are listed on a weekly cycle: the nearest weekly and, Wednesday-Friday, next
    week's weekly. `with_listed_dailies` also assumes an expiry is listed on
    each of the next `max_sessions_out` sessions (true only if QQQ lists them;
    the archive inventory, not this plan, shows what was actually collected).
    """
    valid = {s.day for s in sessions}
    index = {s.day: i for i, s in enumerate(sessions)}
    out = []
    for i, s in enumerate(sessions):
        if s.day + timedelta(days=14) > sessions[-1].day:
            continue
        weekly = [nearest_weekly(s.day, valid)]
        if s.day.weekday() in (2, 3, 4):
            weekly.append(next_weekly(s.day, valid))
        left_weekly = max(index[e] - i for e in weekly)
        left_daily = max(left_weekly, min(max_sessions_out, len(sessions) - 1 - i))
        def hold(left):
            return min(max_sessions, left) if left >= 2 else 0
        out.append({"entry_session": s.day.isoformat(), "weekday": s.day.strftime("%a"),
                    "weekly_roles_only": {"sessions_left": left_weekly, "hold": hold(left_weekly)},
                    "with_listed_dailies": {"sessions_left": left_daily, "hold": hold(left_daily)}})
    return out


def expanded_summary(rows: list[dict], max_sessions: int = 3) -> dict:
    def tally(kind):
        return {"eligible": sum(r[kind]["hold"] > 0 for r in rows),
                "full_window": sum(r[kind]["hold"] >= max_sessions for r in rows),
                "ineligible_by_weekday": dict(sorted(Counter(r["weekday"] for r in rows
                                                             if r[kind]["hold"] == 0).items()))}
    return {"entry_sessions": len(rows), "weekly_roles_only": tally("weekly_roles_only"),
            "with_listed_dailies": tally("with_listed_dailies")}


def plan_summary(rows: list[dict]) -> dict:
    by_day = defaultdict(lambda: Counter())
    for r in rows:
        by_day[r["weekday"]]["eligible" if r["eligible"] else "ineligible"] += 1
    return {
        "entry_sessions": len(rows),
        "eligible": sum(r["eligible"] for r in rows),
        "full_window": sum(r["eligible"] and not r["shortened_by_expiry"] for r in rows),
        "shortened_by_expiry": sum(r["shortened_by_expiry"] for r in rows),
        "ineligible": Counter(r["short_reason"] for r in rows if not r["eligible"]),
        "holiday_week_expiries": sorted({r["archived_expiry"] for r in rows if r["holiday_week_expiry"]}),
        "by_weekday": {k: dict(v) for k, v in sorted(by_day.items())},
    }


# -- archive layer ------------------------------------------------------------

def parse_key(key: str, underlying: str = "QQQ") -> Optional[tuple[date, date, datetime]]:
    """(expiry, trade_date, capture time ET) from an archive key, or None."""
    m = key_re(underlying).match(key)
    if not m:
        return None
    exp, trade, hms = m.groups()
    try:
        e = datetime.strptime(exp, "%Y%m%d").date()
        d = datetime.strptime(trade, "%Y%m%d").date()
        frac = (hms + "000000000000")[:12]
        t = datetime.strptime(frac[:6], "%H%M%S").time().replace(microsecond=int(frac[6:12]))
    except ValueError:
        return None
    return e, d, datetime.combine(d, t, tzinfo=ET)


def _num(v) -> Optional[float]:
    if v is None or v == "":
        return None
    try:
        x = float(v)
    except ValueError:
        return None
    return x if math.isfinite(x) else None


def read_rows(body: bytes) -> list[dict]:
    return list(csv.DictReader(io.StringIO(body.decode("utf-8"))))


def quote_state(row: Mapping) -> str:
    """'ok' (two-sided, bid > 0, not crossed), or why the row cannot price an exit/entry.

    Since the expanded collector, a listed contract without a usable quote is a
    row with blank Bid and Ask ('no_quote'); one usable side is 'missing_side'.
    """
    bid, ask = _num(row.get("Bid")), _num(row.get("Ask"))
    if bid is None and ask is None:
        return "no_quote"
    if bid is None or ask is None:
        return "missing_side"
    if ask < bid:
        return "crossed"
    if bid <= 0:
        return "zero_bid"
    return "ok"


def _strike(symbol: str) -> Optional[float]:
    m = OCC_RE.match(symbol or "")
    return int(m.group(4)) / 1000 if m else None


def expiry_collected(day: date, expiry: date, valid: set[date], expanded: bool) -> bool:
    """Whether the collector version for `day` collects `expiry` (when listed)."""
    if expiry == nearest_weekly(day, valid):
        return True
    if not expanded:
        return False
    if 1 <= sum(1 for d in valid if day < d <= expiry) <= 5:
        return True
    return day.weekday() in (2, 3, 4) and expiry == next_weekly(day, valid)


def inventory(listing: Iterable[Mapping], sessions: list[Session],
              read_body: Callable[[str], Optional[bytes]],
              manifest: Optional[Mapping] = None,
              min_sessions_left: int = 2, max_sessions: int = 3,
              cadence: Optional[Callable[[date], int]] = None,
              underlying: str = "QQQ") -> dict:
    """Coverage + cross-session pricing over an exported archive listing.

    `listing` rows: {"key", "size", "etag", "last_modified"} (ISO time, the R2
    LastModified = earliest provable availability). `read_body(key)` returns the
    exported CSV bytes or None when the body was not exported. `cadence(day)`
    gives each session's slot length (default: hourly for every session).
    """
    cadence = cadence or Cadence()
    by_day = {s.day: s for s in sessions}
    valid = set(by_day)
    order = [s.day for s in sessions]
    pos = {d: i for i, d in enumerate(order)}

    unparsed, off_session, wrong_expiry = [], [], []
    snaps = defaultdict(list)   # (trade_day, expiry) -> [(capture, key, last_modified)]
    for o in listing:
        key = o["key"]
        p = parse_key(key, underlying)
        if p is None:
            if key.endswith(".csv"):
                unparsed.append(key)
            continue
        exp, d, cap = p
        s = by_day.get(d)
        if s is None or slot_of(cap, s) is None:
            off_session.append(key)
            continue
        if not expiry_collected(d, exp, valid, cadence(d) == FIFTEEN_MIN):
            wrong_expiry.append(key)
        snaps[(d, exp)].append((cap, key, o.get("last_modified")))

    pairs, lags = [], []
    marks = {}  # (day, expiry) -> {slot: {symbol: (state, bid, ask, underlying)}}
    body_missing = []
    for (d, exp), items in sorted(snaps.items()):
        s = by_day[d]
        secs = cadence(d)
        grid = slot_grid(s, secs)
        per_slot = defaultdict(list)
        for cap, key, lm in sorted(items):
            per_slot[slot_of(cap, s, secs)].append((cap, key, lm))
        fine = {slot_of(cap, s, FIFTEEN_MIN) for cap, _, _ in items}
        slot_rows = {}
        row_states = Counter()
        for slot, caps in per_slot.items():
            cap, key, lm = caps[0]  # the collector keeps the first observation per slot
            if lm:
                lag = (datetime.fromisoformat(lm).astimezone(ET) - cap).total_seconds()
                lags.append(lag)
            body = read_body(key)
            if body is None:
                body_missing.append(key)
                continue
            quotes = {}
            for r in read_rows(body):
                st = quote_state(r)
                row_states[st] += 1
                quotes[r.get("OptionSymbol", "")] = (st, _num(r.get("Bid")), _num(r.get("Ask")),
                                                     _num(r.get("UnderlyingPrice")),
                                                     r.get("BidReceivedAt") or None)
            slot_rows[slot] = (cap, quotes)
        marks[(d, exp)] = slot_rows
        pairs.append({
            "trade_session": d.isoformat(),
            "expiry": exp.isoformat(),
            "sessions_to_expiry": pos[exp] - pos[d] if exp in pos else None,
            "early_close": s.early_close,
            "cadence_seconds": secs,
            # More distinct 15-minute slots than the assumed cadence allows: a
            # mid-session deploy, or a cutover date set too late.
            "finer_than_cadence": secs > FIFTEEN_MIN and len(fine) > len(per_slot),
            "slots_expected": len(grid),
            "slots_observed": len(per_slot),
            "slots_missing": [g.strftime("%H:%M") for g in grid if g not in per_slot],
            "duplicate_slot_objects": sum(len(v) - 1 for v in per_slot.values()),
            "first_capture": min(c for c, _, _ in items).strftime("%H:%M:%S"),
            "last_capture": max(c for c, _, _ in items).strftime("%H:%M:%S"),
            "minutes_last_capture_before_close": round(
                (s.close - max(c for c, _, _ in items)).total_seconds() / 60, 1),
            "row_quote_states": dict(row_states),
        })

    holds = _cross_session(marks, sessions, pos, valid, min_sessions_left, max_sessions, underlying)

    indexed_missing, listed_unindexed = [], []
    if manifest is not None:
        idx = {k for keys in (manifest.get("weekly_expirations") or {}).values() for k in keys}
        listed = {k for items in snaps.values() for _, k, _ in items}
        indexed_missing = sorted(idx - listed - set(off_session) - set(wrong_expiry))
        listed_unindexed = sorted(listed - idx)

    lags_sorted = sorted(lags)
    return {
        "pairs": pairs,
        "holds": holds,
        "hold_summary": _hold_summary(holds),
        "defects": {
            "unparsed_keys": unparsed,
            "off_session_or_outside_rth_keys": off_session,
            "expiry_not_collector_rule": wrong_expiry,
            "bodies_not_exported": body_missing,
            "manifest_indexed_not_listed": indexed_missing,
            "listed_not_in_manifest": listed_unindexed,
            "per_quote_timestamps_archived": False,  # structural: weekly.py writes no bid_ts/ask_ts
        },
        "upload_lag_seconds": {
            "n": len(lags_sorted),
            "median": lags_sorted[len(lags_sorted) // 2] if lags_sorted else None,
            "max": lags_sorted[-1] if lags_sorted else None,
            "negative": sum(x < 0 for x in lags_sorted),
        },
    }


def _first_ok(slot_rows: Mapping, symbol: str, reverse: bool = False):
    for slot in sorted(slot_rows, reverse=reverse):
        cap, quotes = slot_rows[slot]
        q = quotes.get(symbol)
        if q and q[0] == "ok":
            return cap, q
    return None


def _absence_reason(slot_rows: Mapping, symbol: str, underlying: str = "QQQ") -> str:
    if not slot_rows:
        return "no_snapshot_body_for_session"
    seen = [quotes[symbol][0] for _, quotes in slot_rows.values() if symbol in quotes]
    if seen:
        return "only_unusable_quotes:" + ",".join(sorted(set(seen)))
    strike = _strike(symbol)
    unders = [q[3] for _, quotes in slot_rows.values() for q in quotes.values() if q[3]]
    if strike is not None and unders and all(outside_window(strike, u, underlying) for u in unders):
        return "outside_strike_window"
    # Hourly archive: stale/unquoted contracts were omitted, so this is ambiguous.
    # Expanded collector: every window contract has a row, so this means unlisted.
    return "absent_from_snapshots"


def _cross_session(marks, sessions, pos, valid, min_left, max_sessions,
                   underlying: str = "QQQ") -> list[dict]:
    """For every contract with a usable ask at an entry slot, check the later marks it needs."""
    out = []
    for (d, exp), slot_rows in sorted(marks.items()):
        if exp not in pos:
            continue
        i, j = pos[d], pos[exp]
        if j - i < min_left:
            continue
        last = min(i + max_sessions - 1, j - 1)
        later = [sessions[k].day for k in range(i + 1, last + 1)]
        for slot in sorted(slot_rows):
            cap, quotes = slot_rows[slot]
            for sym, q in sorted(quotes.items()):
                if q[0] != "ok":
                    continue
                needs = []
                for nd in later:
                    rows_nd = marks.get((nd, exp), {})
                    first = _first_ok(rows_nd, sym)
                    close = _first_ok(rows_nd, sym, reverse=True)
                    needs.append({
                        "session": nd.isoformat(),
                        "first_bid_capture": first[0].strftime("%H:%M:%S") if first else None,
                        "last_bid_capture": close[0].strftime("%H:%M:%S") if close else None,
                        # Per-row bid receipt time (expanded collector only; else None).
                        "first_bid_received_at": first[1][4] if first else None,
                        "usable_slots": sum(1 for _, qs in rows_nd.values()
                                            if sym in qs and qs[sym][0] == "ok"),
                        "slots_with_body": len(rows_nd),
                        "missing_reason": None if first else _absence_reason(rows_nd, sym, underlying),
                    })
                out.append({
                    "entry_session": d.isoformat(), "entry_capture": cap.strftime("%H:%M:%S"),
                    "expiry": exp.isoformat(), "symbol": sym,
                    "priced_every_session": all(n["first_bid_capture"] for n in needs),
                    "later_sessions": needs,
                })
    return out


def _hold_summary(holds: list[dict]) -> dict:
    reasons = Counter(n["missing_reason"] for h in holds for n in h["later_sessions"]
                      if n["missing_reason"])
    entries = Counter((h["entry_session"], h["expiry"]) for h in holds)
    ok = Counter((h["entry_session"], h["expiry"]) for h in holds if h["priced_every_session"])
    return {
        "entry_candidates": len(holds),
        "priced_every_later_session": sum(h["priced_every_session"] for h in holds),
        "missing_reasons": dict(reasons),
        "by_entry_session": [{"entry_session": d, "expiry": e, "candidates": n,
                              "priced_every_later_session": ok.get((d, e), 0)}
                             for (d, e), n in sorted(entries.items())],
    }
