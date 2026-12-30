"""Ex-dividend context for the bond ETFs on the price strip (#492 gap 4). Off by default.

A bond fund drops by its distribution on the ex-date, and the strip reads that as
a loss. This adds the distribution to the HYG, LQD, IEF and TLT rows so a reader
can tell the two apart. ``DIVIDEND_CONTEXT=1`` switches it on.

Yahoo's daily history is the only source, through the same reader and the same
``auto_adjust=False`` as the strip's daily fallback. It is read once an hour in the
background; the price loop never waits for it, and a failure leaves prices alone.

``ex_dividend_today`` is False only once Yahoo's history has a bar for today without a
distribution. Before that nobody knows yet, so it is null with a reason.
"""

import threading
from datetime import datetime, timedelta, timezone

from .config import ET, log

LABELS = ("HYG", "LQD", "IEF", "TLT")
REFRESH_SECS = 3600
MAX_AGE_SECS = 36 * 3600
_LOCK = threading.Lock()
_STATE = {"attempted": None, "worker": None, "history": {}}


def fetch_history(symbol) -> list[dict]:
    """Three months of unadjusted daily closes with the distribution on each ex-date."""
    import yfinance as yf
    bars = yf.Ticker(symbol).history(period="3mo", interval="1d", auto_adjust=False, actions=True, timeout=10)
    return [{"date": stamp.date().isoformat(), "close": float(row["Close"]), "dividend": float(row["Dividends"])}
            for stamp, row in bars.iterrows()]


def summarize(bars, today) -> dict:
    """The three dividend fields for one fund, as known from ``bars`` on ``today``."""
    days = {bar["date"]: bar for bar in bars if bar["date"] <= today and bar["close"] > 0}
    paid = [day for day in sorted(days) if days[day]["dividend"] > 0]
    last = paid[-1] if paid else None
    ex_today = True if last == today else False if today in days else None
    reason = None
    if ex_today is None:
        reason = "no_daily_bar_for_today_yet"
    elif last is None:
        reason = "no_distribution_in_three_months"
    return {"ex_dividend_today": ex_today, "last_ex_dividend_date": last,
            "last_dividend_amount": days[last]["dividend"] if last else None, "dividend_reason": reason}


def _previous_close_is_unadjusted(row, bars) -> bool:
    """Whether the row's previous close equals Yahoo's unadjusted close of the same date.

    On an ex-date an adjusted close is lower by the distribution. On other days the
    two are the same number, so "unadjusted" is true of a value that is equal. This
    says nothing about how DXLink makes its closes in general.
    """
    reference = row.get("reference") or {}
    close = next((bar["close"] for bar in bars if bar["date"] == reference.get("observation_date")), None)
    return (close is not None and isinstance(reference.get("value"), (int, float))
            and round(close, 2) == round(reference["value"], 2))


def _refresh(now, fetch):
    """Start at most one background read an hour."""
    with _LOCK:
        worker, attempted = _STATE["worker"], _STATE["attempted"]
        if (worker is not None and worker.is_alive()) or (
                attempted is not None and (now - attempted).total_seconds() < REFRESH_SECS):
            return worker

        def read():
            for label in LABELS:
                try:
                    bars = fetch(label)
                    if bars:
                        _STATE["history"][label] = {"at": now, "bars": bars}
                except Exception as error:  # no provider text: it can carry a URL
                    log.warning(f"{label} dividend history unavailable: {type(error).__name__}")
        _STATE["attempted"] = now
        _STATE["worker"] = threading.Thread(target=read, name="dividend-history", daemon=True)
        _STATE["worker"].start()
        return _STATE["worker"]


def attach(prices, now=None, fetch=None) -> None:
    """Add the dividend fields to the four rows, in place."""
    now = now or datetime.now(timezone.utc)
    _refresh(now, fetch or fetch_history)
    today = now.astimezone(ET).date().isoformat()
    for label in LABELS:
        row = prices.get(label)
        if row is None:
            continue
        known = _STATE["history"].get(label)
        fields = {"ex_dividend_today": None, "last_ex_dividend_date": None, "last_dividend_amount": None,
                  "dividend_reason": "dividend_history_not_read_yet"}
        usable = known is not None and now - known["at"] <= timedelta(seconds=MAX_AGE_SECS)
        if known is not None:
            fields = summarize(known["bars"], today) if usable else {
                **fields, "dividend_reason": "dividend_history_out_of_date"}
        row.update(fields, dividend_source="yfinance",
                   dividend_checked_at=known["at"].isoformat() if known else None)
        # The last trade is a traded price, so only the previous close needs proof.
        if usable and row.get("source") == "dxlink" and row.get("price_basis") == "last_trade" \
                and _previous_close_is_unadjusted(row, known["bars"]):
            row["adjustment_basis"] = "unadjusted"
            row["reference"] = {**row["reference"], "adjustment_basis": "unadjusted"}
            row["adjustment_basis_evidence"] = "previous_close_equals_yahoo_unadjusted_close"


__all__ = ["LABELS", "attach", "fetch_history", "summarize"]
