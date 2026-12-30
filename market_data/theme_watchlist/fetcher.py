"""Build ``theme-watchlist/v1/latest.json`` (#495). Staged, not running.

Covers names the 100-symbol overview does not carry, without touching that
contract. Prices, history and volume come from the same Yahoo charts, parsing and
identity checks as the hourly stock snapshot (#490, #504), and the price passes
through the same source order as ``source_preview`` (#496). That order also allows
Nasdaq and a broker; neither is read here, so every price says ``yahoo_finance``
or is unavailable with a reason.

Nothing imports this module. ``python -m market_data.theme_watchlist.fetcher
--out FILE`` writes a local file; publishing it is a separate, reviewed step. A
run costs two requests per symbol, at most 40.
"""

from __future__ import annotations

import argparse
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path

from market_data.nasdaq_collector import candles, collector
from market_data.nasdaq_collector.source_preview import preview

SCHEMA = "theme-watchlist-v1"
ARTIFACT_KEY = "theme-watchlist/v1/latest.json"
WATCHLIST = Path(__file__).with_name("watchlist.json")
MAX_SYMBOLS = 20
CADENCE_SECONDS = 900


def load_watchlist(document=None) -> dict:
    """The themes, or ValueError. The cap is here and not only in the file, so a file cannot raise it."""
    document = json.loads(WATCHLIST.read_text(encoding="utf-8")) if document is None else document
    if (document.get("schema") != SCHEMA or type(document.get("revision")) is not int or document["revision"] < 1
            or document.get("max_symbols") != MAX_SYMBOLS):
        raise ValueError("Unsupported watchlist version")
    symbols = [s for theme in document["themes"] for s in theme["symbols"]]
    if not 1 <= len(symbols) <= MAX_SYMBOLS:
        raise ValueError(f"A watchlist holds 1 to {MAX_SYMBOLS} symbols, not {len(symbols)}")
    if len(set(symbols)) != len(symbols) or not all(re.fullmatch(r"[A-Z][A-Z.]{0,5}", s) for s in symbols):
        raise ValueError("Watchlist symbols must be unique tickers")
    if len({t["id"] for t in document["themes"]}) != len(document["themes"]):
        raise ValueError("Watchlist themes must be unique")
    return document


def _previous_close(daily, session):
    """The last daily close before ``session``, with its date."""
    earlier = {candles._bar_time(b).date().isoformat(): b["close"] for b in daily if candles._positive(b.get("close"))}
    day = max((d for d in earlier if d < session), default=None)
    return (earlier[day], day) if day else (None, None)


def _pace(minute):
    """#504's volume pace, with early-close days left out of the usual volume at every hour."""
    bars = (minute or {}).get("bars") or []
    days = [candles._bar_time(bar).date() for bar in bars]
    latest = max(days, default=None)
    return candles.volume_pace([bar for bar, day in zip(bars, days)
                                if day == latest or day not in collector.EARLY_CLOSES_2026])


def _row(symbol, theme, selected, minute, daily, reasons):
    price, observed = selected.price, selected.observed_at
    bars = (daily or {}).get("bars") or []
    session = observed.astimezone(candles.ET).date().isoformat() if observed else None
    close, close_date = _previous_close(bars, session) if session else (None, None)
    row = {
        "symbol": symbol, "theme": theme, "name": ((minute or {}).get("meta") or {}).get("longName"),
        "status": "available" if price else "unavailable",
        "price": price, "price_source": selected.provider, "price_basis": selected.basis,
        "observed_at": observed.isoformat() if observed else None,
        "received_at": selected.received_at.isoformat() if selected.received_at else None,
        "previous_close": close, "previous_close_date": close_date,
        "change_pct": (price - close) / close * 100.0 if price and close else None,
        "daily_reference": candles.daily_reference(bars, (daily or {}).get("meta")),
        "volume_pace": _pace(minute),
    }
    if not price and not reasons:
        reasons = ["price_not_timed_in_this_session"]
    if row["daily_reference"] is None and "daily_source_unavailable" not in reasons:
        reasons = [*reasons, "daily_history_too_short"]
    if row["volume_pace"] is None and "minute_source_unavailable" not in reasons:
        reasons = [*reasons, "volume_minutes_incomplete"]
    return {**row, "reasons": reasons}


def build(fetch_minutes, fetch_daily, *, clock=None, watchlist=None, pause=0.0) -> dict | None:
    """The watchlist document, or None outside the regular session.

    A closed market has no new regular-session price, and rebuilding then would
    replace the day's last timed prices with blanks. A symbol that cannot be read
    keeps its row, with a reason, and never stops the others.
    """
    def utc_now():
        return clock().astimezone(timezone.utc) if clock else datetime.now(timezone.utc)

    document = load_watchlist(watchlist)
    themes = document["themes"]
    if collector.market_status(utc_now())["status"] != "open":
        return None
    read = {}
    for symbol in (s for theme in themes for s in theme["symbols"]):
        parts, reasons = [], []
        for name, fetch in (("minute", fetch_minutes), ("daily", fetch_daily)):
            try:
                parts.append(fetch(symbol))
            except Exception:  # provider text can carry a URL, so it is not repeated
                parts.append(None)
                reasons.append(f"{name}_source_unavailable")
            if name == "minute":
                received = utc_now()
            time.sleep(pause)
        read[symbol] = (*parts, received, reasons)
    now = utc_now()
    quotes = {s: collector._regular_quote(s, minute["meta"] if minute else None, received, now)
              for s, (minute, _, received, _) in read.items()}
    baseline = [{"symbol": s, "status": "available" if q else "source_unavailable", "price": q and q["price"],
                 "provider_observed_at": q and q["provider_observed_at"], "collector_received_at": q and q["fetched_at"],
                 **collector._price_identity(q)} for s, q in quotes.items()]
    # The selector always ends with the index, which a watchlist does not have.
    *chosen, _ = preview({"stocks": baseline, "index": {"symbol": collector.INDEX_SYMBOL}}, now)
    selected = {s.symbol: s for s in chosen}
    rows = [_row(symbol, theme["id"], selected[symbol], read[symbol][0], read[symbol][1], read[symbol][3])
            for theme in themes for symbol in theme["symbols"]]
    return {"schema": SCHEMA, "revision": document["revision"], "generated_at": now.isoformat(),
            "cadence_seconds": CADENCE_SECONDS, "max_symbols": MAX_SYMBOLS,
            "themes": [{"id": t["id"], "label": t["label"]} for t in themes], "rows": rows}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    import requests
    session = requests.Session()
    payload = build(lambda s: candles.fetch_1m_bars(s, session), lambda s: candles.fetch_daily_bars(s, session), pause=0.5)
    if payload is None:
        print("The regular session is closed; nothing was written.")
        return 0
    args.out.write_text(json.dumps(payload, allow_nan=False, indent=1), encoding="utf-8")
    print(json.dumps({r["symbol"]: r["reasons"] or "ok" for r in payload["rows"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
