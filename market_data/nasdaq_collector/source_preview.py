"""Offline source-selection experiment. Synthetic inputs only, no live adapter.

Take a #490 result and optionally overlay simulated broker snapshots. Never
mutate the publisher input or return a publishable snapshot. See README.
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from math import isfinite

from .collector import ET, INDEX_SYMBOL, PRICE_BASIS, YAHOO_BASIS, market_status


@dataclass(frozen=True, slots=True)
class Selection:
    symbol: str
    provider: str
    basis: str
    price: float | None = field(repr=False)
    received_at: datetime | None
    observed_at: datetime | None = None
    provider_updated_at: datetime | None = None


def _instant(value):
    try:
        stamp = datetime.fromisoformat(value)
    except (ValueError, TypeError):
        return None
    return stamp if stamp.utcoffset() is not None else None


def _price(value):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if isfinite(number) and number > 0 else None


def _broker(symbol, item, received, now):
    expected = "Index" if symbol == INDEX_SYMBOL else "Equity"
    if item.get("instrument-type") != expected or item.get("is-trading-halted") is True:
        return None
    price = _price(item.get("last"))
    updated = _instant(item.get("updated-at"))
    if not price or not updated or not received or not updated <= received <= now:
        return None
    if (now - updated > timedelta(seconds=60)
            or updated.astimezone(ET).date() != now.astimezone(ET).date()
            or market_status(updated)["status"] != "open"
            or market_status(now)["status"] != "open"):
        return None
    # updated-at dates the entire snapshot. It cannot date the last trade.
    return Selection(symbol, "tastytrade", "snapshot_last", price, received,
                     provider_updated_at=updated)


def preview(snapshot, now, *, synthetic_batches=()):
    """Select within the baseline universe, in order, followed by NDX.

    Each optional pair contains an ISO receipt time and simulated by-type
    response. Conflicting duplicate identities are never resolved by order.
    """
    if now.utcoffset() is None:
        raise ValueError("Timezone required")
    stocks = snapshot["stocks"]
    symbols = {row["symbol"] for row in stocks}
    if (len(symbols) != len(stocks) or INDEX_SYMBOL in symbols
            or snapshot["index"]["symbol"] != INDEX_SYMBOL):
        raise ValueError("Invalid baseline identities")
    candidates = {}
    for receipt, response in synthetic_batches:
        data = response.get("data") if isinstance(response, dict) else None
        items = data.get("items") if isinstance(data, dict) else None
        if not isinstance(items, list):
            continue
        for item in items:
            symbol = item.get("symbol") if isinstance(item, dict) else None
            if not isinstance(symbol, str) or (symbol not in symbols and symbol != INDEX_SYMBOL):
                continue
            candidates[symbol] = (None if symbol in candidates else
                                  _broker(symbol, item, _instant(receipt), now))

    def select(row):
        symbol = row["symbol"]
        price = _price(row.get("level" if symbol == INDEX_SYMBOL else "price"))
        received = _instant(row.get("collector_received_at"))
        observed = _instant(row.get("provider_observed_at"))
        basis = row.get("price_basis")
        available = price and row.get("status") == "available"
        if available and basis == PRICE_BASIS and row.get("price_provider") == "nasdaq":
            return Selection(symbol, "nasdaq", basis, price, received, observed)
        if candidates.get(symbol):
            return candidates[symbol]
        if (available and basis == YAHOO_BASIS and row.get("price_provider") == "yahoo_finance"
                and row.get("source_symbol") == ("^NDX" if symbol == INDEX_SYMBOL else symbol)
                and observed and received and observed <= received <= now
                and now - observed <= timedelta(minutes=20)
                and market_status(now)["status"] == "open"
                and market_status(observed)["status"] == "open"):
            return Selection(symbol, "yahoo_finance", basis, price, received, observed)
        return Selection(symbol, "unavailable", "none", None, None)

    return tuple(select(row) for row in [*stocks, snapshot["index"]])
