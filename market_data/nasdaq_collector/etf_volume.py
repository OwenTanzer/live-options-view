"""Usual volume and time-of-day pace for nine ETFs (#494, #495). Staged, not running.

Same Yahoo bars and the same arithmetic as the stock snapshot (#504), for ETFs
the stock snapshot does not carry. The result goes to its own object,
``etf-volume/v1/latest.json``. Nothing in the hourly publisher imports this
module; ``python -m market_data.nasdaq_collector.etf_volume --out FILE`` builds
the file locally.

Two rules differ from the stock snapshot, and both are stated in the output:

* An early-close day is never part of the pace baseline, not even in the morning,
  when all its minutes exist. The 20-session average keeps it, because leaving a
  session out would make it an average of something else; the date is listed.
* A missing number always carries a reason.
"""

from __future__ import annotations

import argparse
import json
import time as clock
from datetime import date, datetime, timezone
from pathlib import Path

from . import candles
from .collector import EARLY_CLOSES_2026

ARTIFACT_KEY = "etf-volume/v1/latest.json"
SYMBOLS = ("SMH", "HYG", "LQD", "IEF", "TLT", "IWM", "RSP", "KRE", "XLV")
EARLY_CLOSES = EARLY_CLOSES_2026 | {date(2027, 11, 26)}


def _days(bars, regular=False):
    """The bars of each New York date; ``regular`` keeps 09:30-16:00 only."""
    days = {}
    for bar in bars:
        start = candles._bar_time(bar)
        if not regular or candles.SESSION_OPEN <= start.time() < candles.SESSION_CLOSE:
            days.setdefault(start.date(), []).append(bar)
    return days


def average(daily_bars):
    """Mean volume of the 20 sessions before the latest one, or null with a reason."""
    reference = candles.daily_reference(daily_bars) or {}
    volume = reference.get("average_volume_20d")
    days = sorted(day for day, bars in _days(daily_bars).items() if candles._positive(bars[-1].get("close")))
    window = days[-1 - candles.AVERAGE_VOLUME_SESSIONS:-1]
    reason = None
    if volume is None:
        reason = ("fewer_than_20_earlier_sessions" if len(window) < candles.AVERAGE_VOLUME_SESSIONS
                  else "volume_missing_in_20_session_window")
    return {"volume": volume, "sessions": candles.AVERAGE_VOLUME_SESSIONS,
            "from": reference.get("average_volume_from"), "to": reference.get("average_volume_to"),
            "shortened_dates": [day.isoformat() for day in window if day in EARLY_CLOSES] if volume else []}, reason


def pace(minute_bars):
    """Volume so far against the same minutes of earlier full-length sessions."""
    days = _days(minute_bars, regular=True)
    blank = {"ratio": None, "baseline_dates": [], "excluded_dates": []}
    if not days:
        return blank, "no_minute_bars"
    latest = max(days)
    earlier = [day for day in sorted(days) if day != latest]
    shortened = [day for day in earlier if day in EARLY_CLOSES]
    result = candles.volume_pace([bar for day, bars in days.items() if day not in shortened for bar in bars])
    used = result["typical_sessions"] if result else []
    # Without a result it is not known which of the days had every minute, so none is named.
    excluded = [{"date": day.isoformat(), "reason": "shortened_session"} for day in shortened]
    if result:
        excluded += [{"date": day.isoformat(), "reason": "minutes_missing"} for day in earlier
                     if day not in shortened and day.isoformat() not in used]
    out = {**blank, "excluded_dates": sorted(excluded, key=lambda row: row["date"])}
    if result is None:
        short = len(earlier) - len(shortened) < candles.PACE_MIN_SESSIONS
        return out, "fewer_than_3_full_length_sessions" if short else "minutes_missing"
    out.update({key: result[key] for key in ("session", "through", "minutes", "volume", "typical_volume", "ratio")},
               baseline_dates=used)
    return out, None if result["ratio"] is not None else "baseline_volume_is_zero"


def row(daily_bars, minute_bars):
    averaged, no_average = average(daily_bars)
    paced, no_pace = pace(minute_bars)
    latest = max((candles._bar_time(bar) for bar in minute_bars), default=None)
    reasons = [f"{name}:{reason}" for name, reason in (("average", no_average), ("pace", no_pace)) if reason]
    if latest is not None and latest.date() in EARLY_CLOSES:
        reasons.append("pace:current_session_shortened")
    return {"average": averaged, "pace": paced, "reasons": reasons,
            "observed_at": latest.astimezone(timezone.utc).isoformat() if latest else None}


def unavailable(reason):
    return {"average": {"volume": None, "sessions": candles.AVERAGE_VOLUME_SESSIONS, "from": None, "to": None,
                        "shortened_dates": []},
            "pace": {"ratio": None, "baseline_dates": [], "excluded_dates": []},
            "reasons": [reason], "observed_at": None}


def build(fetch_daily, fetch_minutes, now=None, pause=0.0):
    """Every symbol gets a row; one that cannot be read never stops the others."""
    rows = {}
    for symbol in SYMBOLS:
        try:
            rows[symbol] = row(fetch_daily(symbol)["bars"], fetch_minutes(symbol)["bars"])
        except Exception as error:  # provider text can carry a URL, so only the type is kept
            rows[symbol] = unavailable(f"source_unavailable:{type(error).__name__}")
        clock.sleep(pause)
    return {"schema_version": 1, "dataset": "etf_volume_pace", "source": "yahoo_finance",
            "basis": "Yahoo daily and regular-session minute bars", "symbols": rows,
            "generated_at": (now or datetime.now(timezone.utc)).isoformat()}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    import requests
    session = requests.Session()
    payload = build(lambda s: candles.fetch_daily_bars(s, session), lambda s: candles.fetch_1m_bars(s, session), pause=0.5)
    args.out.write_text(json.dumps(payload, allow_nan=False, indent=1), encoding="utf-8")
    print(json.dumps({s: r["reasons"] or "ok" for s, r in payload["symbols"].items()}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
