"""Weekly snapshots: 15-minute RTH option-chain archives.

WHY this module: the weekly snapshot is the pipeline's archival record --
one CSV per 15-minute regular-session slot (WEEKLY_SNAPSHOT_SECS; hourly
before this change), per weekly expiration, in the
pipeline's 18-column schema, with a manifest entry per key. It is a
separate rhythm from the minute snapshot (every 15 minutes, not every minute; it
archives observed contracts instead of the minute row set). Its test
patch point (_weekly_session_bounds, stubbed by
verify_weekly_collection) resolves through the package entry.
"""

import io
import math
import re
from datetime import date, datetime, timedelta
from functools import lru_cache
from typing import Optional

import pandas as pd

import market_data.live_market as _entry  # entry indirection for _weekly_snapshot_slot's _weekly_session_bounds patch point

from .config import (
    ET,
    R2_BUCKET,
    STALE_FEED_SECS,
    STRIKE_WINDOW,
    TICKER,
    WEEKLY_CHAIN_COLUMNS,
    WEEKLY_MANIFEST_PREFIX,
    WEEKLY_R2_PREFIX,
    WEEKLY_SNAPSHOT_SECS,
    WEEKLY_SUBSCRIBE_MARGIN,
    WEEKLY_SUBSCRIBE_MARGIN_RATIO,
    WEEKLY_WINDOW_FRACTION,
    log,
)
from .feed import DXLinkFeed
from .manifest import (
    add_underlying_weekly_key,
    add_weekly_key,
    empty_manifest_seed,
    underlying_weekly_manifest_seed,
    update_manifest,
)
from .market import _resolve_underlying_spot

@lru_cache(maxsize=32)
def _weekly_session_bounds(day: date) -> Optional[tuple[datetime, datetime]]:
    """Exchange hours, including holidays and early closes; fail closed on errors."""
    import pandas_market_calendars as mcal
    schedule = mcal.get_calendar("NYSE").schedule(start_date=day, end_date=day)
    if schedule.empty:
        return None
    row = schedule.iloc[0]
    return (row["market_open"].to_pydatetime().astimezone(ET),
            row["market_close"].to_pydatetime().astimezone(ET))


def _weekly_snapshot_slot(ts_et: datetime) -> Optional[datetime]:
    """Return the WEEKLY_SNAPSHOT_SECS RTH slot containing ``ts_et``, or None outside RTH."""
    ts_et = ts_et.astimezone(ET)
    bounds = _entry._weekly_session_bounds(ts_et.date())
    if bounds is None:
        return None
    session_open, session_close = bounds
    if not session_open <= ts_et < session_close:
        return None
    elapsed = (ts_et - session_open).total_seconds()
    return session_open + timedelta(
        seconds=int(elapsed // WEEKLY_SNAPSHOT_SECS) * WEEKLY_SNAPSHOT_SECS
    )


def weekly_archive_prefix(ticker: str = TICKER) -> str:
    """QQQ keeps raw/weekly; every other underlying gets raw/weekly-<sym>."""
    return WEEKLY_R2_PREFIX if ticker == TICKER else f"{WEEKLY_R2_PREFIX}-{ticker.lower()}"


def weekly_manifest_key(ticker: str) -> str:
    """Index object for a non-QQQ underlying (QQQ stays in manifest.json)."""
    return f"{WEEKLY_MANIFEST_PREFIX}/{ticker}.json"


def _weekly_day_prefix(exp_date: str, trade_date: date, ticker: str = TICKER) -> str:
    expiry = date.fromisoformat(exp_date).strftime("%Y%m%d")
    return (f"{weekly_archive_prefix(ticker)}/{expiry}/"
            f"{ticker.lower()}_chain_{trade_date.strftime('%Y%m%d')}_")


def _weekly_existing_snapshot(s3, exp_date: str, trade_date: date,
                              slot: datetime, ticker: str = TICKER) -> Optional[str]:
    """Find an already-written observation in this slot after a restart."""
    prefix = _weekly_day_prefix(exp_date, trade_date, ticker)
    response = s3.list_objects_v2(Bucket=R2_BUCKET, Prefix=prefix)
    for item in response.get("Contents", []):
        key = item.get("Key", "")
        match = re.search(r"_(\d{6,12})\.csv$", key)
        if not match:
            continue
        observed_time = datetime.strptime(match.group(1)[:4], "%H%M").time()
        observed = datetime.combine(trade_date, observed_time)
        observed_et = ET.localize(observed)
        if _weekly_snapshot_slot(observed_et) == slot:
            return key
    return None


def _update_weekly_manifest(s3, exp_date: str, snapshot_key: str, ticker: str = TICKER) -> None:
    """Index one weekly key under its expiry without touching anyone's field.

    Compare-and-swap on the object's ETag: read, merge only `weekly_expirations`,
    write back with `IfMatch`. A concurrent daily-pipeline write therefore costs
    one re-read, not the new date it just added. Exhaustion raises, and the
    already-uploaded CSV stays discoverable through the prefix listing, so the
    next slot re-derives this index entry.
    """
    if ticker != TICKER:
        # Other underlyings: their own index object, one writer, same CAS.
        manifest_key = weekly_manifest_key(ticker)
        update_manifest(
            s3,
            lambda document: add_underlying_weekly_key(document, ticker, exp_date, snapshot_key),
            seed=underlying_weekly_manifest_seed(ticker),
            key=manifest_key,
        )
        log.info(f"{manifest_key} indexed {snapshot_key} under {exp_date}")
        return
    update_manifest(
        s3,
        lambda document: add_weekly_key(document, exp_date, snapshot_key),
        seed=empty_manifest_seed(),
    )
    log.info(f"manifest.json indexed {snapshot_key} under {exp_date}")


def _weekly_fresh_value(value, observed_at, now: datetime) -> bool:
    """Only finite nonnegative prices with recent feed observations qualify."""
    try:
        age = (now - datetime.fromisoformat(observed_at)).total_seconds()
        return (not isinstance(value, bool) and math.isfinite(float(value))
                and float(value) >= 0 and 0 <= age <= STALE_FEED_SECS)
    except (TypeError, ValueError, OverflowError):
        return False


def weekly_underlying(state: dict, ts_et: datetime, ticker: str = TICKER) -> Optional[float]:
    """Fresh spot for the weekly archive (quote midpoint, else last), or None."""
    qqq = state.get(ticker, {})
    if (_weekly_fresh_value(qqq.get("bid"), qqq.get("bid_ts"), ts_et)
            and _weekly_fresh_value(qqq.get("ask"), qqq.get("ask_ts"), ts_et)
            and qqq["ask"] >= qqq["bid"]):
        underlying, spot_ts = _resolve_underlying_spot(qqq, None, None)
    else:
        underlying, spot_ts = qqq.get("last"), qqq.get("last_ts")
    if not underlying or not _weekly_fresh_value(underlying, spot_ts, ts_et):
        return None
    return underlying


def _fresh_side(data: dict, side: str, now: datetime) -> Optional[float]:
    value = data.get(side)
    return value if _weekly_fresh_value(value, data.get(side + "_ts"), now) else None


def weekly_strike_window(underlying: float, ticker: str = TICKER) -> tuple[float, float]:
    """(center, half width) of the archived strike window.

    QQQ keeps +/-STRIKE_WINDOW dollars around the rounded spot, unchanged.
    Other underlyings use the same share of spot (WEEKLY_WINDOW_FRACTION),
    centred on spot itself, so a $30 SLV and a $680 SPY each get a
    comparable moneyness range.
    """
    if ticker == TICKER:
        return round(underlying), STRIKE_WINDOW
    return underlying, WEEKLY_WINDOW_FRACTION * underlying


def weekly_window_symbols(strikes: list[dict], underlying: float,
                          margin: float = WEEKLY_SUBSCRIBE_MARGIN,
                          ticker: str = TICKER) -> list[str]:
    """Streamer symbols within the archive strike window (plus margin) of spot."""
    center, half = weekly_strike_window(underlying, ticker)
    reach = half + margin if ticker == TICKER else half * WEEKLY_SUBSCRIBE_MARGIN_RATIO
    return [row[key] for row in strikes if abs(row["strike"] - center) <= reach
            for key in ("call_sym", "put_sym")]


def take_weekly_snapshot(s3, feed: DXLinkFeed, strikes: list[dict],
                         exp_date: str, today: date,
                         ts_et: Optional[datetime] = None,
                         ticker: str = TICKER, *,
                         state: Optional[dict] = None) -> Optional[str]:
    """Archive every contract in the strike window, one row per contract.

    Columns are the pipeline's 18 (unchanged, in order) plus per-side receipt
    and provider quote times (WEEKLY_CHAIN_COLUMNS). A side is written only when
    its quote is fresh (received within STALE_FEED_SECS); a stale, unavailable
    or crossed side is blank with blank times, so a row with blank quotes is a
    listed contract without a usable quote, never a missing contract. Mid needs
    both sides. Success requires a fresh underlying and at least one fresh,
    non-crossed two-sided quote; otherwise the slot remains retryable. OI,
    volume, last and Greeks keep the feed's existing semantics.
    """
    if ts_et is None:
        ts_et, state = capture_weekly_state(feed, strikes, ticker)
    slot = _weekly_snapshot_slot(ts_et)
    if slot is None or slot.date() != today:
        return None

    # Freeze quote state before R2 I/O so its duration cannot change which
    # observation or slot this write represents.
    if state is None:
        state = feed.get_state()
    existing_key = _weekly_existing_snapshot(s3, exp_date, today, slot, ticker)
    if existing_key:
        _update_weekly_manifest(s3, exp_date, existing_key, ticker)
        log.info(f"weekly slot already collected -> {existing_key}")
        return existing_key

    underlying = weekly_underlying(state, ts_et, ticker)
    if underlying is None:
        log.warning(f"{ticker} weekly snapshot awaiting fresh underlying data -- slot remains retryable")
        return None
    center, half = weekly_strike_window(underlying, ticker)

    rows = []
    two_sided = 0
    dte = (date.fromisoformat(exp_date) - today).days
    for strike_row in strikes:
        strike = strike_row["strike"]
        if abs(strike - center) > half:
            continue
        for option_type, sym_key, occ_key in (
            ("call", "call_sym", "call_occ"),
            ("put",  "put_sym",  "put_occ"),
        ):
            sym = strike_row[sym_key]
            data = state.get(sym, {})
            bid = _fresh_side(data, "bid", ts_et)
            ask = _fresh_side(data, "ask", ts_et)
            if bid is not None and ask is not None and ask < bid:
                bid = ask = None  # crossed: neither side is usable
            if bid is not None and ask is not None:
                two_sided += 1
            mid = round((bid + ask) / 2, 4) if bid is not None and ask is not None else None
            rows.append({
                "TradeDate":       today.isoformat(),
                "Expiration":      exp_date,
                "Strike":          strike,
                "Type":            option_type,
                "OptionSymbol":    strike_row[occ_key] or sym,
                "DTE":             dte,
                "OpenInterest":    data.get("oi"),
                "Volume":          data.get("volume"),
                "Bid":             bid,
                "Mid":             mid,
                "Ask":             ask,
                "Last":            data.get("last"),
                "IV":              data.get("volatility"),
                "Delta":           data.get("delta"),
                "Gamma":           data.get("gamma"),
                "Theta":           data.get("theta"),
                "Vega":            data.get("vega"),
                "UnderlyingPrice": underlying,
                "BidReceivedAt":   data.get("bid_ts") if bid is not None else None,
                "AskReceivedAt":   data.get("ask_ts") if ask is not None else None,
                "BidObservedAt":   data.get("bid_observed_at") if bid is not None else None,
                "AskObservedAt":   data.get("ask_observed_at") if ask is not None else None,
            })

    if not two_sided:
        log.warning(f"{ticker} weekly snapshot awaiting fresh option quotes -- slot remains retryable")
        return None

    key = (
        _weekly_day_prefix(exp_date, today, ticker)
        + ts_et.strftime("%H%M%S%f")
        + ".csv"
    )
    csv_buf = io.StringIO()
    pd.DataFrame(rows, columns=WEEKLY_CHAIN_COLUMNS).to_csv(csv_buf, index=False)
    s3.put_object(
        Bucket=R2_BUCKET,
        Key=key,
        Body=csv_buf.getvalue().encode(),
        ContentType="text/csv",
    )
    _update_weekly_manifest(s3, exp_date, key, ticker)
    bid_count = sum(1 for row in rows if row["Bid"] is not None)
    log.info(
        f"-> {key}  ({len(rows)} weekly rows, expiration={exp_date}, "
        f"underlying={underlying}, bids={bid_count}, two_sided={two_sided})"
    )
    return key


def capture_weekly_state(feed: DXLinkFeed, strikes: list[dict], ticker: str) -> tuple[datetime, dict[str, dict]]:
    symbols = [ticker] + [row[side] for row in strikes for side in ("call_sym", "put_sym")]
    captured_at, state = feed.capture_state(symbols)
    return captured_at.astimezone(ET), state


__all__ = [
    "_weekly_session_bounds",
    "_weekly_snapshot_slot",
    "_weekly_day_prefix",
    "_weekly_existing_snapshot",
    "_update_weekly_manifest",
    "_weekly_fresh_value",
    "weekly_archive_prefix",
    "weekly_manifest_key",
    "weekly_strike_window",
    "weekly_window_symbols",
    "weekly_underlying",
    "take_weekly_snapshot",
]
