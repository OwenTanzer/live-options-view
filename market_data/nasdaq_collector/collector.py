"""NASDAQ-100 snapshot collection from public sources only.

Primary prices come from Nasdaq's official quote API (``api.nasdaq.com``) with a
browser-style User-Agent header; no account or auth. Candles come from the
Yahoo Finance chart API and headlines from Google News RSS (see
``candles.py`` and ``news.py``).

Session model (stated explicitly): US equity sessions, weekdays 09:30-16:00
America/New_York. ``market_status`` is ``open`` only inside those hours on
a non-holiday weekday; otherwise ``closed`` with a reason (weekend,
holiday, outside hours). The embedded holiday calendar covers 2026 only
(NYSE holidays); for other years holidays are not asserted and the status
falls back to the weekday/hours rule, labelled as such. When a primary quote fails, a validated same-session Yahoo regular
price may be used, separately labeled. A stock without either source is reported with ``status: "source_unavailable"``
and null price fields — a price is never carried forward or
invented.

The two percentage bases are labelled differently, as the tracker does:

- per-stock ``percent_change``: Nasdaq's latest reported move, i.e. the
  after-hours move after the close (``STOCK_PCT_BASIS``);
- index ``percent_change``: the regular-session move vs the previous close
  (``INDEX_PCT_BASIS``).

Nasdaq's quote endpoint publishes a per-quote last-trade timestamp
(``primaryData.lastTradeTimestamp``, e.g. "Nov 23, 2026 6:38 PM ET"), so
``provider_observed_at`` carries it when present and freshness is measured
from it; when only a date is published (as for NDX) the timestamp is null
and freshness falls back to collector receipt. That basis is stated on
every row rather than implied. ``secondaryData`` is the regular-session
close; ``primaryData`` is the latest (after-hours) quote, which is what
the per-stock price/percent report.

Dynamic membership: on every run the collector re-fetches Nasdaq's
official constituent list (the same list-type endpoint the embedded
universe came from), diffs it against the embedded list, and collects
the live members — entrants get full treatment (quote, market cap, news,
candles on demand) and leavers get no live row. The diff is recorded in
the snapshot's ``index_changes`` section (added/removed with names and
the run date), so a leaver's identity is preserved in the snapshot and
its provenance sidecar even though it is no longer a live row. A failed,
empty or garbled list fetch falls back to the embedded universe and
records that fallback — a bad fetch never empties the snapshot.
"""

from __future__ import annotations

import json
import logging
import math
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo

from . import candles as candles_mod
from . import news as news_mod
from .symbols import (SOURCE_AS_OF, SOURCE_LABEL, SYMBOLS, diff_universe,
                      parse_list_response, validate_unique)

ET = ZoneInfo("America/New_York")
UTC = timezone.utc

USER_AGENT = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
NASDAQ_QUOTE_URL = "https://api.nasdaq.com/api/quote/{symbol}/info"
NASDAQ_LIST_URL = "https://api.nasdaq.com/api/quote/list-type/nasdaq100"

INDEX_SYMBOL = "NDX"
STOCK_PCT_BASIS = ("Nasdaq latest reported move "
                   "(after-hours move after the close)")
INDEX_PCT_BASIS = "regular-session move vs previous close"
PRICE_BASIS = "nasdaq_last_sale"
FRESHNESS_BASIS = ("provider last-trade time when Nasdaq publishes one, "
                   "else collector receipt")
STALE_AFTER_SECONDS = 3600  # hourly cadence

# NYSE holidays, 2026 only. Verified against the NYSE calendar pattern for
# 2026 (Jul 3 is the observed Independence Day closure; Jul 4 is a
# Saturday). Other years are NOT asserted: see market_status().
HOLIDAYS_2026 = frozenset({
    date(2026, 1, 1),    # New Year's Day
    date(2026, 1, 19),   # Martin Luther King Jr. Day
    date(2026, 2, 16),   # Presidents' Day
    date(2026, 4, 3),    # Good Friday
    date(2026, 5, 25),   # Memorial Day
    date(2026, 6, 19),   # Juneteenth
    date(2026, 7, 3),    # Independence Day (observed)
    date(2026, 9, 7),    # Labor Day
    date(2026, 11, 26),  # Thanksgiving Day
    date(2026, 12, 25),  # Christmas Day
})


# Nasdaq 2026 exchange calendar. Both dates close at 13:00 Eastern.
EARLY_CLOSES_2026 = frozenset({date(2026, 11, 27), date(2026, 12, 24)})


def market_status(now=None):
    """Equity session state for ``now`` (aware datetime, default UTC now).

    Returns ``{"status": "open"|"closed", "reason": ...}``. ``reason`` is
    one of ``in_session``, ``weekend``, ``holiday_2026``,
    ``outside_hours`` or ``outside_hours_holiday_calendar_unverified``
    (weekday in-hours for a year other than 2026, where no holiday list
    is asserted — the status is computed from weekday/hours only).
    """
    now = now or datetime.now(UTC)
    et_now = now.astimezone(ET)
    day = et_now.date()
    if et_now.weekday() >= 5:
        return {"status": "closed", "reason": "weekend"}
    if day.year == 2026 and day in HOLIDAYS_2026:
        return {"status": "closed", "reason": "holiday_2026"}
    close = time(13) if day in EARLY_CLOSES_2026 else time(16)
    if time(9, 30) <= et_now.time() < close:
        reason = "in_session"
        if day.year != 2026:
            reason = "outside_hours_holiday_calendar_unverified"
        return {"status": "open", "reason": reason}
    return {"status": "closed", "reason": "outside_hours"}


def _money(value):
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace("$", "").replace(",", "")
    if text in ("", "UNCH", "N/A", "--"):
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _pct(value):
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace("%", "")
    if text in ("", "UNCH", "N/A", "--"):
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _int(value):
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip().replace(",", "")
    if text in ("", "N/A", "--"):
        return None
    try:
        return int(float(text))
    except ValueError:
        return None


def _parse_trade_ts(value):
    """Parse Nasdaq's ``lastTradeTimestamp`` to an aware UTC datetime.

    Full form: "Nov 23, 2026 6:38 PM ET" (optionally prefixed "Closed at ").
    Date-only form ("Nov 23, 2026", as published for NDX) has no usable
    time and returns None rather than inventing one.
    """
    if not isinstance(value, str):
        return None
    text = value.strip().removeprefix("Closed at ").strip()
    for fmt in ("%b %d, %Y %I:%M %p ET", "%b %d, %Y %I:%M %p"):
        try:
            naive = datetime.strptime(text, fmt)
            return naive.replace(tzinfo=ET).astimezone(UTC)
        except ValueError:
            continue
    return None


def parse_nasdaq_quote(payload, symbol):
    """Parse one Nasdaq quote/info response into a normalized quote dict.

    Returns None when the payload carries no usable primary data (the
    caller records the symbol as source-unavailable). Day high/low come
    from ``keyStats.dayrange`` ("low - high"); ``previous_close`` is
    price minus net change; ``provider_observed_at`` is the parsed
    ``lastTradeTimestamp`` (None for date-only stamps). Market cap is NOT
    in this response — it comes from the list-type endpoint, see
    :func:`fetch_list_market_caps`.
    """
    data = (payload or {}).get("data") or {}
    primary = data.get("primaryData") or {}
    raw = primary.get("lastSalePrice")
    price = _money(raw)
    if isinstance(raw, bool) or price is None or not math.isfinite(price) or price <= 0:
        return None
    change = _money(primary.get("netChange"))
    day_high = _money(primary.get("dayHigh"))
    day_low = _money(primary.get("dayLow"))
    day_range = (data.get("keyStats") or {}).get("dayrange", {}).get("value")
    if (day_high is None or day_low is None) and isinstance(day_range, str):
        parts = [p.strip() for p in day_range.split("-")]
        if len(parts) == 2:
            day_low = day_low if day_low is not None else _money(parts[0])
            day_high = day_high if day_high is not None else _money(parts[1])
    observed = _parse_trade_ts(primary.get("lastTradeTimestamp"))
    return {
        "symbol": symbol,
        "price": price,
        "change": change,
        "percent_change": _pct(primary.get("percentageChange")),
        "market_cap": None,  # filled from the list-type endpoint in collect()
        "volume": _int(primary.get("volume")),
        "previous_close": (price - change) if change is not None else None,
        "day_high": day_high,
        "day_low": day_low,
        "provider_market_status": data.get("marketStatus"),
        "provider_observed_at": observed.isoformat() if observed else None,
        "provider_observed_label": primary.get("lastTradeTimestamp"),
    }


def fetch_list_members(session):
    """Fetch the live constituent list and market caps in one request.

    Returns ``(members, caps)`` where ``members`` is the sorted
    ``[(symbol, name)]`` list from :func:`symbols.parse_list_response`
    and ``caps`` is ``{symbol: market_cap}`` from the same rows. Raises
    on transport/HTTP errors or on an empty/garbled response; the caller
    falls back to the embedded universe rather than publishing a bad one.
    """
    resp = session.get(NASDAQ_LIST_URL, timeout=20)
    resp.raise_for_status()
    payload = resp.json()
    members = parse_list_response(payload)
    table = payload["data"]["data"]
    envelope = payload["data"]
    declared = str(envelope.get("totalrecords", table.get("totalrecords", ""))).strip()
    if not declared.isascii() or not declared.isdecimal():
        raise ValueError("Missing or invalid Nasdaq constituent total")
    if len(members) != int(declared):
        raise ValueError(f"Nasdaq declared {declared} listings but returned {len(members)} distinct symbols")
    caps = {}
    for row in ((payload.get("data") or {}).get("data") or {}).get("rows") or []:
        cap = _money(row.get("marketCap")) if isinstance(row, dict) else None
        if isinstance(row, dict) and row.get("symbol") and cap is not None:
            caps[row["symbol"]] = cap
    return members, caps


def fetch_list_market_caps(session):
    """Fetch per-listing market caps from Nasdaq's list-type endpoint.

    One request; the same official source as the embedded universe.
    Returns ``{symbol: market_cap}``. Raises on transport/HTTP errors;
    the caller leaves market caps (and ranks) null rather than guessing.
    """
    _, caps = fetch_list_members(session)
    return caps


def resolve_universe(session, now=None):
    """Resolve the universe for this run: live list vs embedded fallback.

    Returns a dict with ``universe`` (sorted ``[(symbol, name)]``),
    ``caps`` (``{symbol: market_cap}`` from the same response),
    ``added`` / ``removed`` (the diff against the embedded list, each a
    sorted ``[(symbol, name)]``), ``source`` (``"live"`` or
    ``"embedded_fallback"``) and ``error`` (the fetch failure, or None).
    A failed, empty or garbled list fetch returns the embedded universe
    with empty caps and no recorded changes — a bad fetch never empties
    the snapshot, and the fallback is visible in the snapshot's
    ``universe.membership_source`` and ``index_changes``.
    """
    now = now or datetime.now(UTC)
    try:
        members, caps = fetch_list_members(session)
        # The index tracks 100 companies and may include multiple share classes.
        if len(members) < 100:
            raise ValueError(f"Incomplete Nasdaq-100 list: {len(members)} usable listings")
    except Exception as exc:  # noqa: BLE001 - any list failure falls back
        return {"universe": list(SYMBOLS), "caps": {}, "added": [],
                "removed": [], "source": "embedded_fallback",
                "error": str(exc), "as_of": now.date().isoformat()}
    changes = diff_universe(SYMBOLS, members)
    return {"universe": members, "caps": caps, "added": changes["added"],
            "removed": changes["removed"], "source": "live",
            "error": None, "as_of": now.date().isoformat()}


def live_universe():
    """Resolve the live universe with a throwaway session (CLI helper)."""
    session = _session()
    try:
        return resolve_universe(session)
    finally:
        session.close()


class _UnavailableQuote(ValueError):
    """Fixed diagnostic code, safe to aggregate without response bodies."""


def fetch_nasdaq_quote(symbol, session, asset_class="stocks"):
    """Fetch and parse one Nasdaq quote. Raises on transport/HTTP errors."""
    resp = session.get(NASDAQ_QUOTE_URL.format(symbol=symbol),
                       params={"assetclass": asset_class}, timeout=20)
    resp.raise_for_status()
    payload = resp.json()
    if not ((payload or {}).get("data") or {}).get("primaryData"):
        raise _UnavailableQuote("missing_primary")
    quote = parse_nasdaq_quote(payload, symbol)
    if quote is None:
        raise _UnavailableQuote("invalid_price")
    quote["fetched_at"] = datetime.now(UTC).isoformat()
    return quote


def _freshness(fetched_at, now, observed_at=None):
    """Freshness measured from the provider's last-trade time when known.

    ``observed_at`` is an ISO-8601 timestamp (or None); when absent the
    collector receipt time (``fetched_at``) is used instead. Either way the
    basis is stated, never implied.
    """
    observed = None
    if observed_at:
        try:
            observed = (datetime.fromisoformat(observed_at) if isinstance(observed_at, str)
                        else observed_at)
        except ValueError:
            observed = None
    anchor = observed or fetched_at
    # A future input is evidence of clock skew, never a zero-age trade.
    age = (now - anchor).total_seconds() if anchor and anchor.tzinfo else None
    if age is None or age < 0:
        age = None
        status = "unknown"
    else:
        status = "fresh" if age <= STALE_AFTER_SECONDS else "stale"
    return {"status": status,
            "observed_at": anchor.isoformat() if anchor else None,
            "age_seconds": age,
            "stale_after_seconds": STALE_AFTER_SECONDS,
            "basis": FRESHNESS_BASIS}


def _companies(universe):
    """Distinct companies in a universe, by name before any class suffix.

    Alphabet Inc. appears as GOOGL (Class A) and GOOG (Class C), so the
    company count is one less than the listing count for the embedded
    universe; the same stripping applies to any live universe.
    """
    return len({name.split(" Common")[0].split(" Class")[0].strip()
                for _, name in universe})


def build_snapshot(quotes, index_quote, news_by_symbol=None,
                   candles_by_symbol=None, now=None, universe=None,
                   membership=None):
    """Build the ``nasdaq/latest.json`` snapshot from fetched inputs.

    ``quotes`` maps symbol -> parsed Nasdaq quote dict or None (unavailable).
    ``index_quote`` is the parsed NDX quote or None. ``news_by_symbol``
    maps symbol -> headline list; ``candles_by_symbol`` maps symbol ->
    ``{"bars_1m": [...], "daily": [...]}`` for the 1h/7d changes.
    ``universe`` is the ``[(symbol, name)]`` list to publish live rows
    for (default: the embedded ``SYMBOLS``); ``membership`` is the
    ``resolve_universe`` result for this run (default: an embedded
    fallback with no recorded changes). Pure apart from the clock: no
    network, no files. Only the universe's members get live rows; a
    listing that left the index is preserved in ``index_changes.removed``
    (symbol + name) instead of as a row.
    """
    now = now or datetime.now(UTC)
    universe = list(universe) if universe is not None else list(SYMBOLS)
    validate_unique(universe)
    membership = membership or {"added": [], "removed": [],
                                "source": "embedded_fallback", "error": None,
                                "as_of": now.date().isoformat()}
    # Read-time enforcement of the 12-hour publication window: anything
    # stored or passed in that is older than 12 hours (or undated) is
    # cycled out here, so nothing older is ever published.
    news_by_symbol = {symbol: news_mod.filter_recent(items, now)
                      for symbol, items in (news_by_symbol or {}).items()}
    candles_by_symbol = candles_by_symbol or {}
    name_by_symbol = dict(universe)
    rows = []
    for symbol, _ in universe:
        quote = quotes.get(symbol)
        candle_data = candles_by_symbol.get(symbol) or {}
        bars_1m = candle_data.get("bars_1m") or []
        daily = candle_data.get("daily") or []
        fetched_at = None
        if quote and quote.get("fetched_at"):
            try:
                fetched_at = datetime.fromisoformat(quote["fetched_at"])
            except ValueError:
                fetched_at = None
        if quote is None:
            rows.append({
                "symbol": symbol, "name": name_by_symbol.get(symbol),
                "price": None, "change": None, "percent_change": None,
                "percent_change_basis": STOCK_PCT_BASIS,
                "market_cap": None, "rank": None,
                "day_high": None, "day_low": None, "volume": None,
                "change_1h_pct": None, "change_7d_pct": None,
                "daily_reference": None, "volume_pace": None,
                "news": news_by_symbol.get(symbol) or [],
                "status": "source_unavailable",
                "price_basis": PRICE_BASIS,
                "provider_observed_at": None,
                "collector_received_at": None,
                "freshness": {"status": "unknown", "observed_at": None,
                              "age_seconds": None,
                              "stale_after_seconds": STALE_AFTER_SECONDS,
                              "basis": FRESHNESS_BASIS},
            })
            continue
        day_high = quote.get("day_high")
        day_low = quote.get("day_low")
        if (day_high is None or day_low is None) and daily and quote.get("price_basis") != YAHOO_BASIS:
            # Fall back to the latest Yahoo daily bar's range; the quote
            # endpoint's keyStats.dayrange is preferred when present.
            day_high = day_high if day_high is not None else daily[-1].get("high")
            day_low = day_low if day_low is not None else daily[-1].get("low")
        rows.append({
            "symbol": symbol, "name": name_by_symbol.get(symbol),
            "price": quote["price"], "change": quote["change"],
            "percent_change": quote["percent_change"],
            "percent_change_basis": STOCK_PCT_BASIS,
            "market_cap": quote.get("market_cap"), "rank": None,
            "day_high": day_high, "day_low": day_low,
            "volume": quote.get("volume"),
            "change_1h_pct": candles_mod.change_1h_pct(bars_1m, now) if bars_1m else None,
            "change_7d_pct": candles_mod.change_7d_pct(daily) if daily else None,
            "daily_reference": candles_mod.daily_reference(daily, candle_data.get("daily_meta")),
            "volume_pace": candles_mod.volume_pace(bars_1m),
            "news": news_by_symbol.get(symbol) or [],
            "status": "available",
            **_price_identity(quote),
            "provider_observed_at": quote.get("provider_observed_at"),
            "collector_received_at": fetched_at.isoformat() if fetched_at else None,
            "freshness": _freshness(fetched_at, now,
                                    observed_at=quote.get("provider_observed_at")),
        })
    # Rank available stocks by market cap, largest first (1-based).
    ranked = sorted((r for r in rows if r["status"] == "available"
                     and r["market_cap"] is not None),
                    key=lambda r: r["market_cap"], reverse=True)
    for i, row in enumerate(ranked, start=1):
        row["rank"] = i
    available = [r for r in rows if r["status"] == "available"]
    advancers = sum(1 for r in available if (r["percent_change"] or 0) > 0)
    decliners = sum(1 for r in available if (r["percent_change"] or 0) < 0)
    unchanged = sum(r["percent_change"] == 0 for r in available)
    by_pct = sorted((r for r in available if r["percent_change"] is not None),
                    key=lambda r: r["percent_change"], reverse=True)
    index = {"symbol": INDEX_SYMBOL, "status": "available" if index_quote else "source_unavailable",
             "level": index_quote["price"] if index_quote else None,
             "change": index_quote["change"] if index_quote else None,
             "percent_change": index_quote["percent_change"] if index_quote else None,
             "percent_change_basis": INDEX_PCT_BASIS,
             "previous_close": index_quote.get("previous_close") if index_quote else None,
             "day_high": index_quote.get("day_high") if index_quote else None,
             "day_low": index_quote.get("day_low") if index_quote else None,
             "market_status": market_status(now),
             **_price_identity(index_quote),
             "provider_observed_at": index_quote.get("provider_observed_at") if index_quote else None,
             "collector_received_at": index_quote.get("fetched_at") if index_quote else None,
             "freshness": _freshness(
                 datetime.fromisoformat(index_quote["fetched_at"])
                 if index_quote and index_quote.get("fetched_at") else None, now,
                 observed_at=index_quote.get("provider_observed_at") if index_quote else None)
             if index_quote else {"status": "unknown", "observed_at": None,
                                  "age_seconds": None,
                                  "stale_after_seconds": STALE_AFTER_SECONDS,
                                  "basis": FRESHNESS_BASIS},
             "breadth": {"advancers": advancers, "decliners": decliners,
                         "unchanged": unchanged},
             "top_gainers": [{"symbol": r["symbol"], "percent_change": r["percent_change"]}
                             for r in by_pct[:5]],
             "top_losers": [{"symbol": r["symbol"], "percent_change": r["percent_change"]}
                            for r in by_pct[-5:][::-1]]}
    as_of = now.isoformat()
    yahoo_count = sum(r["price_basis"] == YAHOO_BASIS for r in available)
    yahoo_index = index["price_basis"] == YAHOO_BASIS
    # The snapshot contract has one percentage definition for all stocks.
    if yahoo_count:
        for row in rows:
            row["percent_change_basis"] = STOCK_PCT_BASIS + " (unavailable for Yahoo prices)"
            if row["price_basis"] == YAHOO_BASIS:
                row["freshness"]["basis"] = "Yahoo regularMarketTime"
    if yahoo_index:
        index["percent_change_basis"] = "unavailable for Yahoo regular-session index"
        index["freshness"]["basis"] = "Yahoo regularMarketTime"
    return {
        "schema_version": 1,
        "dataset": "nasdaq_snapshot",
        "as_of": as_of,
        "generated_at": as_of,
        "universe": {"source": SOURCE_LABEL, "source_url": NASDAQ_LIST_URL,
                     "as_of": SOURCE_AS_OF, "listings": len(universe),
                     "companies": _companies(universe),
                     "membership_source": membership["source"]},
        "index_changes": {
            "as_of": membership.get("as_of") or now.date().isoformat(),
            "added": [{"symbol": s, "name": n}
                      for s, n in membership.get("added") or []],
            "removed": [{"symbol": s, "name": n}
                        for s, n in membership.get("removed") or []],
            "source": membership["source"],
            "fallback": membership["source"] == "embedded_fallback",
        },
        "index": index,
        "stocks": rows,
        "coverage": {
            "listings": len(universe),
            "available": len(available),
            "source_unavailable": len(universe) - len(available),
            "with_news": sum(1 for r in rows if r["news"]),
            "with_candles": sum(1 for s in candles_by_symbol
                                if (candles_by_symbol[s] or {}).get("bars_1m")),
        },
        **({"price_coverage": {"nasdaq": len(available) - yahoo_count,
                               "yahoo_regular": yahoo_count,
                               "missing": len(rows) - len(available),
                               "index": index.get("price_provider")}}
           if yahoo_count or yahoo_index else {}),
        "sources": {
            "prices": ("Nasdaq primary / Yahoo Finance regular-session fallback by row"
                       if yahoo_count or yahoo_index else "Nasdaq official quote API (api.nasdaq.com)"),
            "candles": "Yahoo Finance chart API (query1.finance.yahoo.com)",
            "news": "Google News RSS (news.google.com)",
            "index": ("Yahoo Finance regular session (^NDX)" if yahoo_index
                      else "Nasdaq official quote API (NDX)"),
        },
        "session": {"model": "US equity session, weekdays 09:30-16:00 America/New_York (13:00 on 2026 early closes)",
                    "holiday_calendar": "NYSE holidays, 2026 only; other years not asserted",
                    "status": index["market_status"]},
        "notes": [
            "Per-stock percent_change is Nasdaq's latest reported move "
            "(after-hours move after the close); index percent_change is the "
            "regular-session move vs previous close. The two bases differ.",
            "News headlines are evidence only; they do not establish a cause "
            "for any price move.",
        ],
    }


YAHOO_BASIS = "yahoo_regular_market_price"


def _regular_quote(symbol, meta, received, now):
    """Accept only a timed regular-session observation from this collection."""
    if not isinstance(meta, dict) or not received:
        return None
    index = symbol == INDEX_SYMBOL
    source_symbol = "^NDX" if index else symbol
    if (meta.get("symbol") != source_symbol or meta.get("dataGranularity") != "1m"
            or meta.get("instrumentType") != ("INDEX" if index else "EQUITY")
            or meta.get("currency") != "USD"):
        return None
    price, stamp = meta.get("regularMarketPrice"), meta.get("regularMarketTime")
    if type(price) not in (int, float) or not 0 < price < math.inf or type(stamp) is not int:
        return None
    try:
        period = meta["currentTradingPeriod"]["regular"]
        start, end = period["start"], period["end"]
        if type(start) is not int or type(end) is not int or not start <= stamp <= end:
            return None
        observed = datetime.fromtimestamp(stamp, UTC)
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return None
    if (not observed <= received <= now or (now - observed).total_seconds() > 1200
            or observed.astimezone(ET).date() != now.astimezone(ET).date()
            or market_status(observed)["status"] != "open"
            or market_status(now)["status"] != "open"):
        return None
    return {"symbol": symbol, "source_symbol": source_symbol,
            "price_basis": YAHOO_BASIS, "price": price, "change": None,
            "percent_change": None, "provider_observed_at": observed.isoformat(),
            "fetched_at": received.isoformat()}


def _price_identity(quote):
    if quote and quote.get("price_basis") == YAHOO_BASIS:
        return {"price_basis": YAHOO_BASIS, "price_provider": "yahoo_finance",
                "source_symbol": quote["source_symbol"]}
    return {"price_basis": PRICE_BASIS, "price_provider": "nasdaq" if quote else None}


def _session():
    import requests
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json"})
    return session


def collect(symbols=None, include_news=True, include_candles=True,
            max_workers=10, now=None, session=None):
    """Fetch everything and build the snapshot.

    Returns ``(snapshot, stats)`` where ``stats`` counts fetched/failed
    primary quotes, news and candles plus per-symbol errors. A failed
    primary may use a separately labeled regular-session fallback.
    News is re-fetched fresh on every run (hourly, and on demand) and only
    headlines published within the last 12 hours are kept — see ``news.py``.
    Membership is dynamic: unless an explicit symbol subset is given, the
    live constituent list is re-fetched first and the run collects the
    live members (see :func:`resolve_universe`); a failed, empty or
    garbled list fetch falls back to the embedded universe and records
    that fallback in the snapshot and in ``stats["membership"]``.
    """
    # Resolve membership at run start. An injected now freezes both clocks
    # for offline replay, while a live run assesses age after all requests.
    fixed_now = now
    now = now or datetime.now(UTC)
    explicit = list(symbols) if symbols else None
    own_session = session is None
    session = session or _session()
    stats = {"quotes_ok": 0, "quotes_failed": 0, "news_ok": 0,
             "news_failed": 0, "candles_ok": 0, "candles_failed": 0,
             "market_caps": 0, "errors": {}, "membership": {}}
    try:
        if explicit is not None:
            from .symbols import names as _names
            embedded_names = _names()
            universe = [(s, embedded_names.get(s, s)) for s in explicit]
            caps: dict = {}
            membership = {"added": [], "removed": [],
                          "source": "explicit_subset", "error": None,
                          "as_of": now.date().isoformat()}
        else:
            resolution = resolve_universe(session, now=now)
            universe = resolution["universe"]
            caps = resolution["caps"]
            membership = resolution
            stats["market_caps"] = len(caps)
            if resolution["error"]:
                stats["errors"]["__membership__"] = resolution["error"]
        stats["membership"] = {
            "added": [s for s, _ in membership["added"]],
            "removed": [s for s, _ in membership["removed"]],
            "source": membership["source"]}
        symbols = [s for s, _ in universe]
        quotes = {}
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = {pool.submit(_safe_quote, session, s): s for s in symbols}
            for future in as_completed(futures):
                symbol = futures[future]
                quote, reason = future.result()
                if quote is None:
                    stats["quotes_failed"] += 1
                    stats["errors"][symbol] = reason
                else:
                    stats["quotes_ok"] += 1
                quotes[symbol] = quote
        # The installed publisher discards stats. Keep one safe summary in stderr.
        failures = Counter(stats["errors"][s] for s in symbols if quotes[s] is None)
        untimed = sum(1 for q in quotes.values() if q and not q.get("provider_observed_at"))
        if failures or untimed:
            logging.getLogger(__name__).warning(
                "Nasdaq stocks priced=%d untimed=%d failures=%s",
                stats["quotes_ok"], untimed, dict(sorted(failures.items())))
        index_quote, reason = _safe_quote(session, INDEX_SYMBOL, asset_class="index")
        if index_quote is None:
            stats["errors"][INDEX_SYMBOL] = reason
        news_by_symbol = {}
        if include_news:
            with ThreadPoolExecutor(max_workers=max_workers) as pool:
                futures = {pool.submit(_safe_news, session, s, now): s for s in symbols}
                for future in as_completed(futures):
                    symbol = futures[future]
                    items = future.result()
                    if items is None:
                        stats["news_failed"] += 1
                        stats["errors"].setdefault(symbol, "news unavailable")
                    else:
                        stats["news_ok"] += 1
                        news_by_symbol[symbol] = items
        candles_by_symbol = {}
        if include_candles:
            # Bound chart concurrency during a Nasdaq outage. No additional
            # stock requests or retries are needed for fallback prices.
            workers = min(3, max_workers) if failures else max_workers
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = {pool.submit(_safe_candles, session, s): s for s in symbols}
                for future in as_completed(futures):
                    symbol = futures[future]
                    data = future.result()
                    if data is None:
                        stats["candles_failed"] += 1
                        stats["errors"].setdefault(symbol, "candles unavailable")
                    else:
                        stats["candles_ok"] += 1
                        candles_by_symbol[symbol] = data
        # Reuse the existing chart response. NDX has no stock candle task.
        index_chart = None
        if include_candles and index_quote is None and market_status(fixed_now)["status"] == "open":
            try:
                index_chart = candles_mod.fetch_1m_bars("^NDX", session)
                index_received = datetime.now(UTC)
            except Exception:  # keep the primary failure and leave the index unavailable
                stats["errors"]["^NDX"] = "chart_unavailable"
        completed = fixed_now or datetime.now(UTC)
        if index_chart:
            index_quote = _regular_quote(INDEX_SYMBOL, index_chart.get("meta"),
                                         index_received, completed)
        for symbol, chart in candles_by_symbol.items():
            if quotes[symbol] is None:
                quotes[symbol] = _regular_quote(symbol, chart.get("meta"),
                                                chart.get("received"), completed)
        # Market caps come from the list-type endpoint (one request, the
        # same fetch that resolved the universe); the quote endpoint does
        # not publish them. A fallback run leaves caps (and ranks) null
        # rather than guessed.
        for quote in quotes.values():
            if quote is not None and quote.get("price_basis") != YAHOO_BASIS:
                quote["market_cap"] = caps.get(quote["symbol"])
        snapshot = build_snapshot(quotes, index_quote, news_by_symbol,
                                  candles_by_symbol, now=completed,
                                  universe=universe, membership=membership)
        if "price_coverage" in snapshot:
            stats["price_coverage"] = snapshot["price_coverage"]
            logging.getLogger(__name__).warning("Stocks price coverage %s", stats["price_coverage"])
        return snapshot, stats
    finally:
        if own_session:
            session.close()


def _safe_quote(session, symbol, asset_class="stocks"):
    try:
        return fetch_nasdaq_quote(symbol, session, asset_class=asset_class), None
    except _UnavailableQuote as exc:
        return None, str(exc)
    except Exception as exc:  # isolate failures and never log arbitrary request text
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if isinstance(status, int) and 400 <= status <= 599:
            return None, f"http_{status}"
        if isinstance(exc, (ValueError, TypeError, KeyError, AttributeError)):
            return None, "parse_error"
        if isinstance(exc, OSError):
            return None, "read_timeout" if type(exc).__name__ == "ReadTimeout" else "transport_error"
        return None, "unexpected_error"


def _safe_news(session, symbol, now=None):
    try:
        return news_mod.fetch_news(symbol, session, now=now)
    except Exception:  # noqa: BLE001 - per-symbol failure is recorded by caller
        return None


def _safe_candles(session, symbol):
    try:
        bars = candles_mod.fetch_1m_bars(symbol, session)
        received = datetime.now(UTC)
        try:
            chart = candles_mod.fetch_daily_bars(symbol, session)
            daily, daily_meta = chart["bars"], chart["meta"]
        except Exception:  # a failed daily request cannot invalidate the minute receipt
            daily, daily_meta = [], {}
        return {"bars_1m": bars["bars"], "daily": daily, "daily_meta": daily_meta,
                "meta": bars.get("meta"), "received": received}
    except Exception:  # noqa: BLE001 - per-symbol failure is recorded by caller
        return None

