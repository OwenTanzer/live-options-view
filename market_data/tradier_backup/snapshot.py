"""Turn Tradier chain and quote responses into collector-shaped snapshot rows.

WHY this module: when the tastytrade/DXLink session is unavailable, Tradier
can supply the same contracts, but not every field at the same freshness. The
mapping is pure (no network, no storage) and has one rule: a value Tradier
cannot support is blank and counted in `coverage`; it is never replaced by an
older value, a zero, or a computed estimate.
"""

from __future__ import annotations

import math
from datetime import date, datetime, timezone
from typing import Any

from market_data.live_market.config import STALE_FEED_SECS, WEEKLY_CHAIN_COLUMNS
from market_data.overview.readings import compute_reference_oi_skew

SCHEMA_VERSION = "tradier_backup_snapshot.v1"
SOURCE = "tradier"
# The collector's own chain columns and quote-time columns, in order, then the
# one time Tradier supplies that the collector does not: when Greeks were made.
COLUMNS = [*WEEKLY_CHAIN_COLUMNS, "GreeksObservedAt"]
# Tradier refreshes Greeks and IV about hourly, so this blanks them in practice.
GREEKS_MAX_AGE_SECS = STALE_FEED_SECS
# Provider stamps are whole seconds and hosts drift; beyond this a stamp from
# the future is not evidence of anything.
FUTURE_TOLERANCE_SECS = 5
_GREEK_COLUMNS = {"IV": "mid_iv", "Delta": "delta", "Gamma": "gamma", "Theta": "theta", "Vega": "vega"}


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return value


def _epoch_ms(value: Any) -> datetime | None:
    number = _number(value)
    return datetime.fromtimestamp(number / 1000, timezone.utc) if number and number > 0 else None


def _greeks_time(value: Any) -> datetime | None:
    try:
        return datetime.strptime(str(value), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _age(observed: datetime | None, now: datetime) -> float | None:
    """Seconds since the provider's stamp, or None when it proves nothing."""
    if observed is None:
        return None
    age = (now - observed).total_seconds()
    return max(0.0, age) if age >= -FUTURE_TOLERANCE_SECS else None


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def select_underlying(quote: dict[str, Any], now: datetime) -> dict[str, Any]:
    """Midpoint first, then last trade, as the collector does; only while fresh.

    A midpoint takes the older side's time. There is no remembered-spot step:
    a backup has no earlier price of its own to carry forward.
    """
    bid, ask, last = (_number(quote.get(k)) for k in ("bid", "ask", "last"))
    sides = [_epoch_ms(quote.get("bid_date")), _epoch_ms(quote.get("ask_date"))]
    if bid and ask and ask >= bid and all(_age(s, now) is not None for s in sides):
        observed = min(sides)
        if _age(observed, now) <= STALE_FEED_SECS:
            return {"price": round((bid + ask) / 2, 2), "basis": "bid_ask_midpoint",
                    "observed_at": _iso(observed), "reason": None}
    traded = _epoch_ms(quote.get("trade_date"))
    age = _age(traded, now)
    if last and age is not None and age <= STALE_FEED_SECS:
        return {"price": last, "basis": "last_trade", "observed_at": _iso(traded), "reason": None}
    return {"price": None, "basis": None, "observed_at": None, "reason": "no_fresh_underlying_quote"}


def _row(contract: dict[str, Any], *, trade_date: date, expiration: date,
         underlying: float | None, now: datetime) -> dict[str, Any]:
    row: dict[str, Any] = dict.fromkeys(COLUMNS)
    row.update({
        "TradeDate": trade_date.isoformat(), "Expiration": expiration.isoformat(),
        "Strike": float(contract["strike"]), "Type": contract["option_type"],
        "OptionSymbol": contract["symbol"], "DTE": (expiration - trade_date).days,
        # None stays None: a missing count is not a count of zero.
        "OpenInterest": _number(contract.get("open_interest")),
        "Volume": _number(contract.get("volume")), "Last": _number(contract.get("last")),
        "UnderlyingPrice": underlying,
    })
    for side in ("bid", "ask"):
        name, observed = side.capitalize(), _epoch_ms(contract.get(f"{side}_date"))
        row[f"{name}ObservedAt"] = _iso(observed)
        value = _number(contract.get(side))
        if value is not None and value >= 0 and _age(observed, now) is not None:
            row[name], row[f"{name}ReceivedAt"] = value, now.isoformat()
    if row["Bid"] is not None and row["Ask"] is not None:
        row["Mid"] = round((row["Bid"] + row["Ask"]) / 2, 4)
    greeks = contract.get("greeks") or {}
    observed = _greeks_time(greeks.get("updated_at"))
    row["GreeksObservedAt"] = _iso(observed)
    age = _age(observed, now)
    # mid_iv 0 is Tradier's "not computed"; its zero Greeks are placeholders.
    if age is not None and age <= GREEKS_MAX_AGE_SECS and _number(greeks.get("mid_iv")):
        for column, key in _GREEK_COLUMNS.items():
            row[column] = _number(greeks.get(key))
    return row


def build_snapshot(symbol: str, expiration: str, chain: list[dict[str, Any]],
                   quote: dict[str, Any], *, received_at: datetime, trade_date: date,
                   strike_window: float | None = None) -> dict[str, Any]:
    """One underlying and expiration as rows plus an explicit coverage record.

    `status` is `ok` only with a fresh underlying price, a fresh newest option
    quote, and at least one row. An individual quiet contract keeps its price
    with its own observed time: no update is not the same as no quote.
    """
    if received_at.tzinfo is None:
        raise ValueError("received_at must be timezone-aware")
    expiry = date.fromisoformat(expiration)
    spot = select_underlying(quote, received_at)
    center = spot["price"]
    rows, rejected = [], 0
    for contract in chain:
        if (contract.get("underlying") != symbol or contract.get("expiration_date") != expiration
                or contract.get("option_type") not in ("call", "put") or not contract.get("symbol")
                or _number(contract.get("strike")) is None or contract.get("contract_size") != 100):
            rejected += 1
            continue
        if strike_window is not None and center is not None and abs(contract["strike"] - center) > strike_window:
            continue
        rows.append(_row(contract, trade_date=trade_date, expiration=expiry,
                         underlying=center, now=received_at))
    rows.sort(key=lambda r: (r["Strike"], r["Type"]))

    stamps = [datetime.fromisoformat(r[k]) for r in rows for k in ("BidObservedAt", "AskObservedAt")
              if r[k] and _age(datetime.fromisoformat(r[k]), received_at) is not None]
    newest = _age(max(stamps), received_at) if stamps else None
    greek_ages = [a for a in (_age(datetime.fromisoformat(r["GreeksObservedAt"]), received_at)
                              for r in rows if r["GreeksObservedAt"]) if a is not None]
    reasons = []
    if not rows:
        reasons.append("no_contracts")
    if center is None:
        reasons.append(spot["reason"])
    if rows and (newest is None or newest > STALE_FEED_SECS):
        reasons.append("no_fresh_option_quote")
    have = lambda column: sum(r[column] is not None for r in rows)
    return {
        "schema_version": SCHEMA_VERSION, "source": SOURCE, "symbol": symbol,
        "expiration": expiration, "trade_date": trade_date.isoformat(),
        "received_at": received_at.isoformat(),
        "status": "ok" if not reasons else "unusable", "reasons": reasons,
        "underlying": spot, "rows": rows,
        "reference_oi_skew": compute_reference_oi_skew(rows, center) if not reasons else None,
        "coverage": {
            "rows": len(rows), "rejected_contracts": rejected,
            "with_bid": have("Bid"), "with_ask": have("Ask"),
            "with_open_interest": have("OpenInterest"), "with_greeks": have("Delta"),
            "newest_option_quote_age_seconds": newest,
            "sides_older_than_limit": sum((received_at - s).total_seconds() > STALE_FEED_SECS for s in stamps),
            "greeks_age_seconds": min(greek_ages) if greek_ages else None,
            "greeks_withheld": bool(rows) and have("Delta") == 0,
            # Tradier gives no as-of time for open interest.
            "open_interest_observed_at": None,
            "not_supplied": ["underlying_session_vwap", "macro_price_columns", "open_interest_time"],
        },
    }
