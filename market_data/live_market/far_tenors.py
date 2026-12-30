"""One- and three-month QQQ option captures for the weekly archive (#493, #501). Opt-in.

The weekly archive holds expirations up to about a week and a half out. This adds
the listed expirations closest to 30 and 90 days, captured once an hour, in the
same files and the same index: ``raw/weekly/<EXP>/qqq_chain_<DAY>_<TIME>.csv``
and ``manifest.json`` ``weekly_expirations``. ``qqq_term_structure`` then stops
listing those tenors as missing without any change of its own.

The collector reuses weekly QQQ discovery when FAR_TENORS=1. A separate
daemon shares the feed and session stop event. Captures begin seven and a
half minutes into each hour, away from the minute snapshots.

It archives quotes only. Put/call ratio, max pain and reference skew stay with the
same-day snapshot that owns them (#107); nothing here computes a market reading.
"""

from __future__ import annotations

import io
import logging
import os
import re
from datetime import date, datetime, timedelta
from typing import Callable, Optional

# (tenor, target days, earliest, latest): the ranges qqq_term_structure accepts.
TENORS = (("about_one_month", 30, 21, 45), ("about_three_months", 90, 70, 110))
MAX_SYMBOLS = 200
MAX_ATTEMPTS = 4
CAPTURE_SECS = 3600
CAPTURE_OFFSET_SECS = 450
# Room for a 10-delta put at three months, on $5 strikes to keep the feed small:
# about 45 strikes, 90 contracts, for each of the two expirations.
STRIKE_STEP = 5
WINDOW_BELOW, WINDOW_ABOVE = 0.20, 0.12

log = logging.getLogger(__name__)


def enabled(environ=os.environ) -> bool:
    return environ.get("FAR_TENORS") == "1"


def far_expirations(today: date, listed: list[str]) -> list[dict]:
    """The listed expiration closest to each target, or none when the range is empty."""
    out = []
    for tenor, target, low, high in TENORS:
        days = {(date.fromisoformat(d) - today).days: d for d in listed}
        inside = [n for n in days if low <= n <= high]
        if inside:
            best = min(inside, key=lambda n: (abs(n - target), n))
            out.append({"expiration": days[best], "tenor": tenor, "days": best})
    return out


def window(strikes: list[dict], spot: float) -> list[dict]:
    return [row for row in strikes if row["strike"] % STRIKE_STEP == 0
            and spot * (1 - WINDOW_BELOW) <= row["strike"] <= spot * (1 + WINDOW_ABOVE)]


def capture_slot(now: datetime) -> Optional[datetime]:
    """Start of the current hourly slot, or None before its offset and outside the session."""
    from market_data.live_market import weekly
    bounds = weekly._entry._weekly_session_bounds(now.date())
    if bounds is None or not bounds[0] <= now < bounds[1]:
        return None
    elapsed = int((now - bounds[0]).total_seconds())
    if elapsed % CAPTURE_SECS < CAPTURE_OFFSET_SECS:
        return None
    return bounds[0] + timedelta(seconds=elapsed // CAPTURE_SECS * CAPTURE_SECS)


def seconds_to_half_minute(now: datetime) -> float:
    return (30 - now.second - now.microsecond / 1e6) % 60 or 60.0


def broker_expirations(access_token: str) -> list[dict]:
    """QQQ's nested chain, the same read-only request the weekly archive makes."""
    import requests
    from market_data.live_market import chain
    response = requests.get(f"{chain.TASTY_BASE}/option-chains/{chain.TICKER}/nested",
                            headers=chain._bearer_headers(access_token), timeout=30)
    response.raise_for_status()
    items = response.json().get("data", {}).get("items", [])
    return items[0].get("expirations", []) if items else []


def load(fetch_expirations: Callable[[], list[dict]], today: date) -> list[dict]:
    """One chain lookup a session. ``fetch_expirations`` returns the broker's nested expirations."""
    from market_data.live_market.chain import _parse_expiration_strikes
    by_date = {e["expiration-date"]: e for e in fetch_expirations() if e.get("expiration-date")}
    chains = []
    for entry in far_expirations(today, list(by_date)):
        strikes = _parse_expiration_strikes(by_date[entry["expiration"]])
        if strikes:
            chains.append({**entry, "strikes": strikes})
    log.info("far tenors: %s", ", ".join(f"{c['expiration']} ({c['tenor']})" for c in chains) or "none listed")
    return chains


def rows(strikes, state, expiration, today, observed, underlying) -> list[dict]:
    """The weekly archive's rows for these strikes. A test holds the two layouts equal."""
    from market_data.live_market import weekly
    out = []
    for row in strikes:
        for kind in ("call", "put"):
            data = state.get(row[f"{kind}_sym"], {})
            bid, ask = (weekly._fresh_side(data, side, observed) for side in ("bid", "ask"))
            if bid is not None and ask is not None and ask < bid:
                bid = ask = None  # crossed: neither side is usable
            out.append({
                "TradeDate": today.isoformat(), "Expiration": expiration, "Strike": row["strike"], "Type": kind,
                "OptionSymbol": row[f"{kind}_occ"] or row[f"{kind}_sym"],
                "DTE": (date.fromisoformat(expiration) - today).days,
                "OpenInterest": data.get("oi"), "Volume": data.get("volume"), "Bid": bid,
                "Mid": round((bid + ask) / 2, 4) if bid is not None and ask is not None else None, "Ask": ask,
                "Last": data.get("last"), "IV": data.get("volatility"), "Delta": data.get("delta"),
                "Gamma": data.get("gamma"), "Theta": data.get("theta"), "Vega": data.get("vega"),
                "UnderlyingPrice": underlying,
                "BidReceivedAt": data.get("bid_ts") if bid is not None else None,
                "AskReceivedAt": data.get("ask_ts") if ask is not None else None,
                "BidObservedAt": data.get("bid_observed_at") if bid is not None else None,
                "AskObservedAt": data.get("ask_observed_at") if ask is not None else None})
    return out


def _already_captured(s3, bucket, prefix, slot) -> Optional[str]:
    """A file from this hour, left by a process that has since restarted."""
    for item in s3.list_objects_v2(Bucket=bucket, Prefix=prefix).get("Contents", []):
        match = re.search(r"_(\d{2})(\d{2})(\d{2})\d*\.csv$", item.get("Key", ""))
        if match:
            at = slot.replace(hour=int(match[1]), minute=int(match[2]), second=int(match[3]), microsecond=0)
            if slot <= at < slot + timedelta(seconds=CAPTURE_SECS):
                return item["Key"]
    return None


def capture(s3, feed, chain: dict, today: date) -> Optional[str]:
    """Write one expiration for the current hour. None means nothing usable yet, so it is retried."""
    import pandas as pd
    from market_data.live_market import weekly
    observed, state = weekly.capture_weekly_state(feed, chain["strikes"], weekly.TICKER)
    slot = capture_slot(observed)
    if slot is None or slot.date() != today:
        return None
    prefix = weekly._weekly_day_prefix(chain["expiration"], today)
    key = _already_captured(s3, weekly.R2_BUCKET, prefix, slot)
    if key is None:
        underlying = weekly.weekly_underlying(state, observed)
        if underlying is None:
            return None
        table = rows(window(chain["strikes"], underlying), state, chain["expiration"], today, observed, underlying)
        if not any(row["Mid"] is not None for row in table):
            return None
        key = f"{prefix}{observed.strftime('%H%M%S%f')}.csv"
        buffer = io.StringIO()
        pd.DataFrame(table, columns=weekly.WEEKLY_CHAIN_COLUMNS).to_csv(buffer, index=False)
        s3.put_object(Bucket=weekly.R2_BUCKET, Key=key, Body=buffer.getvalue().encode(), ContentType="text/csv")
    weekly._update_weekly_manifest(s3, chain["expiration"], key)
    return key


def run(s3, feed, fetch_expirations, today: date, session_ended, *, clock=None, environ=os.environ) -> None:
    """Capture each far expiration once an hour until the session ends. Off unless FAR_TENORS=1."""
    if not enabled(environ):
        return
    from market_data.live_market import weekly
    now = clock or (lambda: datetime.now(weekly.ET))
    chains, done = None, {}
    subscribed, attempts = set(), {}
    while not session_ended.wait(seconds_to_half_minute(now())):
        try:
            if chains is None:
                chains = load(fetch_expirations, today)
            slot = capture_slot(now())
            pending = [c for c in chains if slot is not None and done.get(c["expiration"]) != slot
                       and attempts.get((slot, c["expiration"]), 0) < MAX_ATTEMPTS]
            for chain in pending:
                key = (slot, chain["expiration"])
                attempts[key] = attempts.get(key, 0) + 1
            if pending:
                observed, state = feed.capture_state([weekly.TICKER])
                spot = weekly.weekly_underlying(state, observed.astimezone(weekly.ET))
                # Only strikes spot has moved towards are new. Their quotes need a moment to arrive,
                # and a capture taken before that would look complete with most of it blank.
                if spot is None:
                    continue
                symbols = {row[side] for c in pending for row in window(c["strikes"], spot)
                           for side in ("call_sym", "put_sym")}
                if len(subscribed | symbols) > MAX_SYMBOLS:
                    log.warning("far tenors stopped at session subscription budget")
                    return
                subscribed.update(symbols)
                if feed.add_option_subscriptions(sorted(symbols), monthly=True):
                    continue
            for chain in pending:
                try:
                    if capture(s3, feed, chain, today):
                        done[chain["expiration"]] = slot
                except Exception as error:
                    log.error("far tenor %s not captured (%s); retrying", chain["expiration"], type(error).__name__)
        except Exception as error:
            log.error("far tenors paused (%s); retrying", type(error).__name__)
