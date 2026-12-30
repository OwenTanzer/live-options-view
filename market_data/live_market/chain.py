"""Option-chain loading: OCC/DXLink symbol helpers and the chain fetch.

WHY this module: the chain is the collector's input contract -- OCC
symbols in, per-expiration strike lists out, for the 0DTE, the nearest
weekly expiration and the multi-expiry weekly collection set. It reads the calendar (tiers) for the weekly walk and
the auth header helper (oauth) for the fetch, and nothing else.
Its test patch point (_load_calendar, stubbed by stage2 and
verify_weekly_collection) resolves through the package entry.
"""

import math
import re
from datetime import date, timedelta
from typing import Optional

import requests

import market_data.live_market as _entry  # entry indirection for nearest_weekly_expiration's _load_calendar patch point

from .config import TASTY_BASE, TICKER, log
from .oauth import _bearer_headers
from .tiers import _CalendarLookupError, _TD_WALK_LIMIT

# -- option chain structure ---------------------------------------------------

def _strike_str(strike: float) -> str:
    """OCC strikes have up to three decimals. Never drop the decimal point."""
    return f"{strike:.3f}".rstrip("0").rstrip(".")


def _dxlink_symbol(occ_symbol: str) -> str:
    """Convert OCC symbol to dxFeed streamer format.
    QQQ260623C00713000 -> .QQQ260623C713
    The OCC strike field is 8 digits representing price * 1000.
    """
    occ = occ_symbol.replace(" ", "")
    i = 0
    while i < len(occ) and not occ[i].isdigit():
        i += 1
    underlying = occ[:i]
    date_part  = occ[i:i+6]
    side       = occ[i+6]
    strike     = int(occ[i+7:]) / 1000.0
    return f".{underlying}{date_part}{side}{_strike_str(strike)}"


def _build_symbol(strike: float, exp_date: str, option_type: str, ticker: str = TICKER) -> str:
    yy, mm, dd = exp_date[2:4], exp_date[5:7], exp_date[8:10]
    side = "C" if option_type.lower() == "call" else "P"
    return f".{ticker}{yy}{mm}{dd}{side}{_strike_str(strike)}"


def _occ_root(occ_symbol: str) -> str:
    """Underlying root of an OCC symbol: 'SPY   261006C00600000' -> 'SPY'."""
    occ = occ_symbol.replace(" ", "")
    i = 0
    while i < len(occ) and not occ[i].isdigit():
        i += 1
    return occ[:i]


def _contract_symbols(contract, strike: float, exp_date: str, side: str,
                      ticker: str, sibling_streamer=None) -> tuple[str, str] | None:
    """Accept provider symbols only when both identify this exact contract."""
    if not isinstance(contract, (str, dict)):
        return None
    expected_streamer = _build_symbol(strike, exp_date, side, ticker)
    occ = contract if isinstance(contract, str) else contract.get("symbol", "")
    occ = occ.replace(" ", "") if isinstance(occ, str) else ""
    if occ:
        match = re.fullmatch(r"([A-Z]+)(\d{6})([CP])(\d{8})", occ)
        expected_date = exp_date[2:4] + exp_date[5:7] + exp_date[8:10]
        expected_side = "C" if side == "call" else "P"
        if (not match or match.group(1) != ticker or match.group(2) != expected_date
                or match.group(3) != expected_side
                or int(match.group(4)) != round(strike * 1000)):
            return None
    streamer = contract.get("streamer-symbol") if isinstance(contract, dict) else None
    for supplied in (streamer, sibling_streamer):
        if supplied is not None and supplied != expected_streamer:
            return None
    return occ, streamer or sibling_streamer or expected_streamer


def nearest_weekly_expiration(as_of: date, valid_days: Optional[set[date]] = None) -> date:
    """Return the EoW expiration using qqq-data-pipeline's holiday behavior."""
    nominal_friday = as_of + timedelta(days=(4 - as_of.weekday()) % 7)
    valid = _entry._load_calendar() if valid_days is None else valid_days
    if not valid:
        # The chain lookup below still verifies that this expiration actually
        # exists. Calendar failure must not disturb the existing 0DTE path.
        return nominal_friday

    expiry = nominal_friday
    for _ in range(_TD_WALK_LIMIT):
        if expiry in valid:
            return expiry
        expiry -= timedelta(days=1)
    raise _CalendarLookupError(
        f"no trading day at or before {nominal_friday} within calendar window"
    )


def _parse_expiration_strikes(expiration: dict, ticker: str = TICKER) -> list[dict]:
    exp_date = expiration["expiration-date"]
    strikes = []
    invalid = 0
    raw_strikes = expiration.get("strikes", [])
    if not isinstance(raw_strikes, list):
        log.warning(f"{ticker} chain {exp_date}: invalid strikes payload")
        return strikes
    for s in raw_strikes:
        try:
            strike = float(s["strike-price"])
        except (KeyError, TypeError, ValueError, OverflowError):
            invalid += 1
            continue
        if not math.isfinite(strike) or not 0 < strike < 100000 or round(strike, 3) != strike:
            invalid += 1
            continue
        call = _contract_symbols(s.get("call", {}), strike, exp_date, "call", ticker,
                                 s.get("call-streamer-symbol"))
        put = _contract_symbols(s.get("put", {}), strike, exp_date, "put", ticker,
                                 s.get("put-streamer-symbol"))
        if call is None or put is None:
            invalid += 1
            continue
        call_occ, call_sym = call
        put_occ, put_sym = put
        strikes.append({
            "strike":   strike,
            "call_sym": call_sym,
            "put_sym":  put_sym,
            "call_occ": call_occ,
            "put_occ":  put_occ,
        })
    if invalid:
        log.warning(f"{ticker} chain {exp_date}: dropped {invalid} malformed or mismatched strikes")
    return strikes


def load_chain(access_token: str, today: date, ticker: str = TICKER,
               include_weekly: bool = True) -> tuple[list[dict], str, list[dict], str]:
    """Load the current expiration and the pipeline-compatible EoW expiration.

    `include_weekly=False` (SPY) returns only the current expiration.
    """
    resp = requests.get(
        f"{TASTY_BASE}/option-chains/{ticker}/nested",
        headers=_bearer_headers(access_token),
        timeout=30,
    )
    resp.raise_for_status()

    items = resp.json().get("data", {}).get("items", [])
    if not items:
        raise RuntimeError("empty option chain response")

    today_str   = today.isoformat()
    expirations = items[0].get("expirations", [])

    ordered_expirations = sorted(expirations, key=lambda e: e.get("expiration-date", ""))
    target = None
    if ticker == "SPY":
        target = next((exp for exp in ordered_expirations
                       if exp.get("expiration-date") == today_str), None)
        if target is None:
            raise RuntimeError(f"SPY 0DTE unavailable: no expiration for {today_str}")
    else:
        for exp in ordered_expirations:
            if exp.get("expiration-date", "") >= today_str:
                target = exp
                break
    if target is None:
        raise RuntimeError(f"no upcoming expiration found in chain for {today_str}")

    exp_date = target["expiration-date"]
    log.info(f"{ticker} chain expiration: {exp_date}  ({len(target.get('strikes', []))} strikes)")

    strikes = _parse_expiration_strikes(target, ticker)
    if not include_weekly:
        return strikes, exp_date, [], ""

    try:
        weekly_exp_date = nearest_weekly_expiration(today).isoformat()
    except Exception as exc:
        log.error(
            f"weekly expiration selection failed ({exc}) -- "
            "legacy weekly unavailable at startup"
        )
        return strikes, exp_date, [], ""
    weekly_target = next(
        (exp for exp in ordered_expirations
         if exp.get("expiration-date") == weekly_exp_date),
        None,
    )
    if weekly_target is None:
        log.error(
            f"nearest weekly expiration {weekly_exp_date} not found in chain -- "
            "legacy weekly unavailable at startup"
        )
        return strikes, exp_date, [], weekly_exp_date

    weekly_strikes = strikes if weekly_exp_date == exp_date else _parse_expiration_strikes(weekly_target)
    log.info(
        f"weekly chain expiration: {weekly_exp_date}  "
        f"({len(weekly_strikes)} valid strikes)"
    )
    return strikes, exp_date, weekly_strikes, weekly_exp_date



# -- multi-expiry weekly collection --------------------------------------------

MAX_COLLECTION_SESSIONS_OUT = 5


def sessions_out(today: date, expiration: date, valid_days: set[date]) -> int:
    """Exchange trading sessions after `today` up to and including `expiration`.

    Tomorrow's session is 1 (1 DTE); holidays and weekends do not count.
    """
    return sum(1 for day in valid_days if today < day <= expiration)


def collection_expirations(today: date, listed: list[str], valid_days: set[date]) -> list[dict]:
    """Expirations the weekly archive collects for `today`, each once, in date order.

    * ``nearest_weekly``: the existing archive expiry (unchanged; the 0DTE chain
      on its own expiry day).
    * ``dte_1_5``: every listed expiry 1 through 5 exchange sessions out.
    * ``next_weekly``: Wednesday through Friday, the following week's weekly
      expiry, even when it falls beyond the 5-session window.

    A listed date is required for every role: nothing is collected for an
    expiry the provider chain does not list. An empty calendar keeps only the
    nearest weekly, so a calendar failure cannot widen or invent collection.
    """
    listed_days = {date.fromisoformat(d) for d in listed}
    roles: dict[date, list[str]] = {}

    def add(expiry: date, role: str) -> None:
        if expiry in listed_days:
            roles.setdefault(expiry, []).append(role)

    add(nearest_weekly_expiration(today, valid_days or None), "nearest_weekly")
    if valid_days:
        for expiry in sorted(listed_days):
            if 1 <= sessions_out(today, expiry, valid_days) <= MAX_COLLECTION_SESSIONS_OUT:
                add(expiry, "dte_1_5")
        if today.weekday() in (2, 3, 4):
            next_monday = today + timedelta(days=7 - today.weekday())
            add(nearest_weekly_expiration(next_monday, valid_days), "next_weekly")
    return [{"expiration": expiry.isoformat(), "roles": roles[expiry],
             "sessions_out": sessions_out(today, expiry, valid_days) if valid_days else None}
            for expiry in sorted(roles)]


def load_collection_chains(access_token: str, today: date,
                           valid_days: Optional[set[date]] = None,
                           ticker: str = TICKER, *, listed_out=None) -> list[dict]:
    """Fetch one underlying's chain once and return each collected expiry with its strikes.

    Every entry carries ``underlying`` so the weekly loop can key spot,
    window, archive prefix and manifest by it.
    """
    valid = _entry._load_calendar() if valid_days is None else valid_days
    resp = requests.get(
        f"{TASTY_BASE}/option-chains/{ticker}/nested",
        headers=_bearer_headers(access_token),
        timeout=30,
    )
    resp.raise_for_status()
    items = resp.json().get("data", {}).get("items", [])
    if not items:
        raise RuntimeError(f"empty {ticker} option chain response")
    by_date = {exp.get("expiration-date"): exp for exp in items[0].get("expirations", [])
               if exp.get("expiration-date")}
    if listed_out is not None:
        listed_out.extend(by_date.values())
    collections = []
    for entry in collection_expirations(today, list(by_date), valid):
        strikes = _parse_expiration_strikes(by_date[entry["expiration"]], ticker)
        if strikes:
            collections.append({**entry, "underlying": ticker, "strikes": strikes})
    log.info(f"{ticker} weekly collection expirations: " + ", ".join(
        f"{c['expiration']} ({'+'.join(c['roles'])}, {len(c['strikes'])} strikes)" for c in collections))
    return collections


__all__ = [
    "MAX_COLLECTION_SESSIONS_OUT",
    "sessions_out",
    "collection_expirations",
    "load_collection_chains",
    "_strike_str",
    "_dxlink_symbol",
    "_build_symbol",
    "_occ_root",
    "_contract_symbols",
    "nearest_weekly_expiration",
    "_parse_expiration_strikes",
    "load_chain",
]
