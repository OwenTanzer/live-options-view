"""Turn Tradier responses into collector-shaped rows that name every gap.

WHY this module: when the tastytrade/DXLink session is unavailable, Tradier
can supply the same contracts, but not every field at the same freshness. The
mapping is pure (no network, no storage) and has one rule: a value Tradier
cannot support is blank, with a state saying why. It is never replaced by an
older value, a zero, or an estimate.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from datetime import date, datetime, timezone
from typing import Any

from market_data.live_market.config import SPY_MAX_STRIKES, STALE_FEED_SECS, STRIKE_WINDOW, WEEKLY_CHAIN_COLUMNS
from market_data.overview.readings import REFERENCE_OI_SKEW_BAND, compute_reference_oi_skew

SCHEMA_VERSION = "tradier_backup_snapshot.v2"
SOURCE = "tradier"
# The collector's columns in order, then what a second provider needs: times
# and states for fields whose freshness differs, and an identity in each row.
COLUMNS = [*WEEKLY_CHAIN_COLUMNS, "LastObservedAt", "GreeksObservedAt", "GreeksState",
           "BidState", "AskState", "QuietBid", "QuietBidObservedAt", "QuietAsk", "QuietAskObservedAt",
           "Source", "SnapshotId"]
GREEKS = {"IV": "mid_iv", "Delta": "delta", "Gamma": "gamma", "Theta": "theta", "Vega": "vega"}
# Tradier refreshes Greeks and IV about hourly, so this blanks them in practice.
GREEKS_MAX_AGE_SECS = STALE_FEED_SECS
# Tradier stamps are whole seconds and hosts drift; a stamp further ahead than
# this proves nothing about age.
FUTURE_TOLERANCE_SECS = 5
# QQQ and SPY are same-day chains in the collector; the others use the nearest
# listed expiration. A missed same-day target is reported, never replaced.
SAME_DAY, NEAREST = "same_day", "nearest_listed"
EXPIRY_POLICY = {"QQQ": SAME_DAY, "SPY": SAME_DAY}
NOT_SUPPLIED = ["VolDelta", "macro_price_columns", "session_vwap", "rvol", "open_interest_time", "volume_time"]
_OCC = re.compile(r"([A-Z][A-Z0-9.]{0,5})(\d{6})([CP])(\d{8})")


# -- values ----------------------------------------------------------------

def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return value if math.isfinite(value) else None
    except OverflowError:  # an integer too large for a float
        return None


def _count(value: Any) -> int | None:
    number = _number(value)
    return int(number) if number is not None and number >= 0 and number == int(number) else None


def _epoch_ms(value: Any) -> datetime | None:
    number = _number(value)
    if not number or number <= 0:
        return None
    try:
        return datetime.fromtimestamp(number / 1000, timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None


def _greeks_time(value: Any) -> datetime | None:
    try:
        return datetime.strptime(str(value), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _stamp_state(observed: datetime | None, now: datetime, limit: float) -> str:
    if observed is None:
        return "unstamped"
    age = (now - observed).total_seconds()
    if age < -FUTURE_TOLERANCE_SECS:
        return "future"
    return "ok" if age <= limit else "stale"


def _age(observed: datetime, now: datetime) -> float:
    return round(max(0.0, (now - observed).total_seconds()), 3)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


# -- target selection ------------------------------------------------------

def parse_listing(entries: list[Any]) -> tuple[dict[date, set[float]], int]:
    """Listed strikes per valid expiration for standard contracts, and drops."""
    listing: dict[date, set[float]] = {}
    dropped = 0
    for entry in entries:
        try:
            day = date.fromisoformat(entry["date"])
            raw = (entry.get("strikes") or {}).get("strike")
        except (AttributeError, KeyError, TypeError, ValueError):
            dropped += 1
            continue
        if entry.get("contract_size", 100) != 100:
            dropped += 1
            continue
        strikes = {float(k) for k in (raw if isinstance(raw, list) else [raw]) if _number(k) and k > 0}
        listing.setdefault(day, set()).update(strikes)
    return listing, dropped


def select_expiration(symbol: str, listed: Any, today: date) -> dict[str, Any]:
    """The expiration this symbol's collector policy asks for, or why not."""
    policy = EXPIRY_POLICY.get(symbol, NEAREST)
    upcoming = sorted(day for day in listed if day >= today)
    nearest = upcoming[0] if upcoming else None
    chosen = nearest if policy == NEAREST else (today if today in upcoming else None)
    reason = None if chosen else ("no_listed_expiration" if nearest is None else "same_day_expiration_not_listed")
    return {"policy": policy, "target": today.isoformat() if policy == SAME_DAY else _iso(nearest),
            "selected": _iso(chosen), "nearest_listed": _iso(nearest), "reason": reason}


def select_strikes(symbol: str, listed: set[float], spot: float | None) -> tuple[str, set[float]]:
    """The live collector's own window, centred on the fresh spot.

    The collector fixes the 67 strikes of every non-QQQ chain at startup; this
    re-centres on each call, so the two can differ after a large move.
    """
    if spot is None:
        return "all_listed_no_fresh_spot", set(listed)
    window = {k for k in listed if abs(k - round(spot)) <= STRIKE_WINDOW}
    if symbol == "QQQ":
        return f"within_{STRIKE_WINDOW}_dollars", window
    nearest = sorted(listed, key=lambda k: (abs(k - spot), k))[:SPY_MAX_STRIKES]
    return f"nearest_{SPY_MAX_STRIKES}_within_{STRIKE_WINDOW}_dollars", window & set(nearest)


def select_underlying(quote: dict[str, Any], received_at: datetime | None, now: datetime) -> dict[str, Any]:
    """Midpoint first, then last trade, as the collector does; only while fresh.

    A midpoint takes the older side's time. There is no remembered-spot step:
    a backup has no earlier price of its own to carry forward.
    """
    out = {"price": None, "basis": None, "observed_at": None, "received_at": _iso(received_at), "reason": None}
    bid, ask, last = (_number(quote.get(k)) for k in ("bid", "ask", "last"))
    sides = [_epoch_ms(quote.get("bid_date")), _epoch_ms(quote.get("ask_date"))]
    if (bid and ask and 0 < bid <= ask
            and all(_stamp_state(s, now, STALE_FEED_SECS) == "ok" for s in sides)):
        return {**out, "price": round((bid + ask) / 2, 2), "basis": "bid_ask_midpoint", "observed_at": _iso(min(sides))}
    traded = _epoch_ms(quote.get("trade_date"))
    if last and last > 0 and _stamp_state(traded, now, STALE_FEED_SECS) == "ok":
        return {**out, "price": last, "basis": "last_trade", "observed_at": _iso(traded)}
    return {**out, "reason": "no_fresh_underlying_quote"}


# -- contracts -------------------------------------------------------------

def _identity(contract: Any, symbol: str, expiration: date) -> tuple[tuple[float, str] | None, str | None]:
    """(strike, type) when every identity field agrees, else a named reason."""
    if not isinstance(contract, dict):
        return None, "malformed"
    strike, kind = _number(contract.get("strike")), contract.get("option_type")
    if strike is None or strike <= 0 or kind not in ("call", "put"):
        return None, "malformed"
    if contract.get("contract_size") != 100:
        return None, "non_standard_size"
    if contract.get("underlying") != symbol:
        return None, "wrong_underlying"
    if contract.get("expiration_date") != expiration.isoformat():
        return None, "wrong_expiration"
    parsed = _OCC.fullmatch(str(contract.get("symbol")))
    if not parsed or parsed.groups() != (symbol, f"{expiration:%y%m%d}", kind[0].upper(), f"{round(strike * 1000):08d}"):
        return None, "symbol_mismatch"
    return (float(strike), kind), None


def _collect(chain: list[Any], symbol: str, expiration: date):
    """Unique contracts by leg, the legs that repeated, and rejection counts."""
    legs: dict[tuple[float, str], dict] = {}
    repeated: set[tuple[float, str]] = set()
    conflicting: set[tuple[float, str]] = set()
    rejected: Counter[str] = Counter()
    for contract in chain:
        leg, reason = _identity(contract, symbol, expiration)
        if leg is None:
            rejected[reason] += 1
        elif leg in legs:
            repeated.add(leg)
            if legs[leg] != contract:
                conflicting.add(leg)
        else:
            legs[leg] = contract
    for leg in conflicting:  # two different answers for one contract: neither is evidence
        del legs[leg]
    return legs, repeated, conflicting, rejected


def _side(contract: dict, side: str, now: datetime) -> tuple[float | None, datetime | None, str]:
    raw, observed = contract.get(side), _epoch_ms(contract.get(f"{side}_date"))
    value = _number(raw)
    if raw is None:
        return None, observed, "missing"
    if value is None or value < 0:
        return None, observed, "invalid"
    if side == "ask" and value == 0:  # a zero bid is real; a zero ask is no offer
        return None, observed, "no_offer"
    state = _stamp_state(observed, now, STALE_FEED_SECS)
    return value, observed, "quiet" if state == "stale" else state


def _greeks(contract: dict, now: datetime) -> tuple[dict[str, float | None], datetime | None, str]:
    blank = dict.fromkeys(GREEKS)
    raw = contract.get("greeks")
    if not isinstance(raw, dict):
        return blank, None, "not_supplied"
    observed = _greeks_time(raw.get("updated_at"))
    state = _stamp_state(observed, now, GREEKS_MAX_AGE_SECS)
    if state != "ok":
        return blank, observed, state
    values = {column: _number(raw.get(key)) for column, key in GREEKS.items()}
    if not any(values.values()):  # Tradier writes zeros for a contract it did not compute
        return blank, observed, "not_computed"
    # Each field stands alone: one missing or impossible value blanks only itself.
    if values["IV"] is not None and values["IV"] <= 0:
        values["IV"] = None
    if values["Delta"] is not None and abs(values["Delta"]) > 1:
        values["Delta"] = None
    for column in ("Gamma", "Vega"):
        if values[column] is not None and values[column] < 0:
            values[column] = None
    return values, observed, "ok"


def _row(contract: dict, leg: tuple[float, str], *, trade_date: date, expiration: date, spot: float | None,
         chain_received_at: datetime, now: datetime, snapshot_id: str) -> dict[str, Any]:
    row: dict[str, Any] = dict.fromkeys(COLUMNS)
    last = _number(contract.get("last"))
    traded = _epoch_ms(contract.get("trade_date"))
    row.update({
        "TradeDate": trade_date.isoformat(), "Expiration": expiration.isoformat(), "Strike": leg[0], "Type": leg[1],
        "OptionSymbol": contract["symbol"], "DTE": (expiration - trade_date).days,
        # None stays None: a missing count is not a count of zero.
        "OpenInterest": _count(contract.get("open_interest")), "Volume": _count(contract.get("volume")),
        "UnderlyingPrice": spot, "Source": SOURCE, "SnapshotId": snapshot_id,
    })
    if last is not None and last > 0:
        row["Last"] = last
        if _stamp_state(traded, now, math.inf) == "ok":
            row["LastObservedAt"] = _iso(traded)
    sides = {side: _side(contract, side, now) for side in ("bid", "ask")}
    crossed = all(s[2] == "ok" for s in sides.values()) and sides["ask"][0] < sides["bid"][0]
    for side, (value, observed, state) in sides.items():
        name = side.capitalize()
        row[f"{name}State"] = "crossed" if crossed else state
        if state == "ok" and not crossed:
            row[name], row[f"{name}ObservedAt"] = value, _iso(observed)
            row[f"{name}ReceivedAt"] = _iso(chain_received_at)
        elif state == "quiet":
            # Unchanged for longer than the limit. Possibly still the market, so
            # it is kept, but outside the columns a consumer treats as current.
            row[f"Quiet{name}"], row[f"Quiet{name}ObservedAt"] = value, _iso(observed)
    if row["Bid"] is not None and row["Ask"] is not None:
        row["Mid"] = round((row["Bid"] + row["Ask"]) / 2, 4)
    values, observed, row["GreeksState"] = _greeks(contract, now)
    row.update(values)
    row["GreeksObservedAt"] = _iso(observed)
    return row


def _oi_skew(rows: dict[tuple[float, str], dict], listed: set[float], repeated: set, spot: float | None) -> dict[str, Any]:
    """The collector's own calculation, only when every leg in its band is known."""
    result = compute_reference_oi_skew(list(rows.values()), spot)
    band = {(k, t) for k in listed if spot and abs(k - spot) / spot <= REFERENCE_OI_SKEW_BAND for t in ("call", "put")}
    unknown = sorted(leg for leg in band if leg not in rows or rows[leg]["OpenInterest"] is None)
    if spot is None:
        reason = "no_fresh_underlying_quote"
    elif not band:
        reason = "no_listed_strike_in_reference_band"
    elif unknown:
        reason = "unknown_open_interest_in_reference_band"
    elif band & repeated:
        reason = "duplicate_contract_in_reference_band"
    else:
        reason = None
    if reason:
        result["values"] = dict.fromkeys(result["values"])
        result["status"] = {"code": "incomplete", "reason": reason}
    result["coverage"] = {"expected_legs": len(band), "known_legs": len(band) - len(unknown),
                          "unknown_legs": [f"{k:g} {t}" for k, t in unknown]}
    result["open_interest_observed_at"] = None  # Tradier supplies no as-of time
    return result


# -- results ---------------------------------------------------------------

def empty_result(symbol: str, trade_date: date, decided_at: datetime, status: str, reason: str | None = None,
                 expiration: dict[str, Any] | None = None) -> dict[str, Any]:
    """The one schema every outcome uses: success, gap, failure or skip."""
    return {
        "schema_version": SCHEMA_VERSION, "source": SOURCE, "symbol": symbol,
        "snapshot_id": f"{SOURCE}-{symbol}-{decided_at:%Y%m%dT%H%M%S%f}Z",
        "trade_date": trade_date.isoformat(), "status": status, "reasons": [reason] if reason else [],
        "expiration": expiration or {"policy": EXPIRY_POLICY.get(symbol, NEAREST), "target": None, "selected": None,
                                     "nearest_listed": None, "reason": None},
        "times": {"listing_received_at": None, "chain_received_at": None, "underlying_received_at": None,
                  "decided_at": decided_at.isoformat()},
        "underlying": {"price": None, "basis": None, "observed_at": None, "received_at": None, "reason": reason},
        "reference_oi_skew": None, "coverage": None, "rows": [],
    }


def _coverage(rows: list[dict], *, strike_policy: str, expected: set, listed_legs: int, missing: list,
              unlisted: int, repeated: set, conflicting: set, rejected: Counter, now: datetime) -> dict[str, Any]:
    have = lambda column: sum(row[column] is not None for row in rows)
    ages = lambda column: sorted(_age(datetime.fromisoformat(row[column]), now) for row in rows if row[column])
    quote_ages = sorted(ages("BidObservedAt") + ages("AskObservedAt"))
    greek_ages = ages("GreeksObservedAt")
    return {
        "strike_policy": strike_policy, "expected_contracts": len(expected),
        "excluded_by_strike_policy": listed_legs - len(expected), "rows": len(rows),
        "missing_contracts": [f"{k:g} {t}" for k, t in missing],
        "chain_contracts_not_listed": unlisted, "rejected_contracts": dict(rejected),
        "repeated_contracts": len(repeated), "conflicting_contracts": len(conflicting),
        "usable_pairs": have("Mid"), "usable_bids": have("Bid"), "usable_asks": have("Ask"),
        "bid_states": dict(Counter(row["BidState"] for row in rows)),
        "ask_states": dict(Counter(row["AskState"] for row in rows)),
        "usable_quote_age_seconds": {"newest": quote_ages[0], "oldest": quote_ages[-1]} if quote_ages else None,
        "with_last": have("Last"), "with_last_time": have("LastObservedAt"), "with_volume": have("Volume"),
        "with_open_interest": have("OpenInterest"),
        "reported_zero_open_interest": sum(row["OpenInterest"] == 0 for row in rows),
        "with_greeks": {column: have(column) for column in GREEKS},
        "greeks_states": dict(Counter(row["GreeksState"] for row in rows)),
        "greeks_age_seconds": {"newest": greek_ages[0], "oldest": greek_ages[-1]} if greek_ages else None,
        "not_supplied": NOT_SUPPLIED,
    }


def build_snapshot(symbol: str, *, trade_date: date, expiration: dict[str, Any], listed: set[float],
                   chain: list[Any], quote: dict[str, Any], listing_received_at: datetime,
                   chain_received_at: datetime, quote_received_at: datetime, decided_at: datetime) -> dict[str, Any]:
    """One underlying and expiration as rows plus an explicit coverage record.

    `ok` needs a fresh underlying price, at least one fresh non-crossed
    two-sided quote (the weekly archive's rule) and every expected contract.
    `partial` has usable quotes but a named coverage gap. Freshness is judged
    at `decided_at`, after every response has arrived, so a slow request ages
    the ones before it.
    """
    if any(t.tzinfo is None for t in (listing_received_at, chain_received_at, quote_received_at, decided_at)):
        raise ValueError("times must be timezone-aware")
    expiry = date.fromisoformat(expiration["selected"])
    out = empty_result(symbol, trade_date, decided_at, "ok", expiration=expiration)
    out["times"].update(listing_received_at=_iso(listing_received_at), chain_received_at=_iso(chain_received_at),
                        underlying_received_at=_iso(quote_received_at))
    out["underlying"] = select_underlying(quote, quote_received_at, decided_at)
    spot = out["underlying"]["price"]
    policy, window = select_strikes(symbol, listed, spot)
    expected = {(k, t) for k in window for t in ("call", "put")}
    legs, repeated, conflicting, rejected = _collect(chain, symbol, expiry)
    built = {leg: _row(contract, leg, trade_date=trade_date, expiration=expiry, spot=spot, now=decided_at,
                       chain_received_at=chain_received_at, snapshot_id=out["snapshot_id"])
             for leg, contract in legs.items() if leg[0] in listed}
    rows = [built[leg] for leg in sorted(built) if leg in expected]
    missing = sorted(expected - set(built))
    unlisted = sum(leg[0] not in listed for leg in legs)
    out["rows"] = rows
    out["coverage"] = _coverage(
        rows, strike_policy=policy, expected=expected, listed_legs=2 * len(listed), missing=missing,
        unlisted=unlisted, repeated=repeated, conflicting=conflicting, rejected=rejected, now=decided_at)
    out["reference_oi_skew"] = _oi_skew(built, listed, repeated, spot)

    blocking = [reason for reason, failed in (
        ("no_listed_strikes", not listed), ("no_fresh_underlying_quote", spot is None),
        ("no_contracts", not rows), ("no_usable_two_sided_quote", bool(rows) and not out["coverage"]["usable_pairs"]),
    ) if failed]
    gaps = [reason for reason, found in (
        ("missing_contracts", missing), ("chain_contracts_not_listed", unlisted),
        ("repeated_contracts", repeated)) if found]
    out["status"] = "unusable" if blocking else "partial" if gaps else "ok"
    out["reasons"] = blocking + gaps
    return out
