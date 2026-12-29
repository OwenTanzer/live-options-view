"""Offline tests for the NASDAQ-100 collector (part 1 of the panel PR).

No provider calls, no R2, no clock dependence beyond fixed fixtures:

    python -m pytest tests/test_nasdaq_collector.py

Covers the embedded universe (101 listings), the snapshot schema and its
two differently-labelled percentage bases, the provenance sidecar shape,
candle aggregation (including 9m bucketing from 1-minute bars), news
parsing / the 12-hour publication window, the equity session model, and
dynamic membership (live constituent list re-fetched every run, diffed
against the embedded list, with an embedded fallback that never empties
the snapshot).
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from market_data.nasdaq_collector import candles as candles_mod  # noqa: E402
from market_data.nasdaq_collector import news as news_mod  # noqa: E402
from market_data.nasdaq_collector.collector import (  # noqa: E402
    INDEX_PCT_BASIS, STOCK_PCT_BASIS, build_snapshot, collect, market_status,
    parse_nasdaq_quote, resolve_universe,
)
from market_data.nasdaq_collector.provenance import build_provenance  # noqa: E402
from market_data.nasdaq_collector.publish import publish_snapshot  # noqa: E402
from market_data.nasdaq_collector.symbols import (  # noqa: E402
    DUAL_CLASS_PAIRS, EXPECTED_LISTINGS, SYMBOLS, diff_universe, names,
    parse_list_response, symbols, validate, validate_unique,
)

UTC = timezone.utc
NOW = datetime(2026, 11, 23, 15, 0, tzinfo=UTC)  # Monday, 10:00 ET, in session


def _quote(symbol, price, pct, cap, fetched_at=NOW):
    return {"symbol": symbol, "price": price, "change": round(price * pct / 100, 2),
            "percent_change": pct, "market_cap": cap, "volume": 1000,
            "previous_close": price, "day_high": price + 1, "day_low": price - 1,
            "fetched_at": fetched_at.isoformat()}


def _quotes():
    quotes = {}
    for i, symbol in enumerate(symbols()):
        # Alternate gainers/losers; AAPL largest cap, last symbol smallest.
        pct = 1.5 if i % 2 == 0 else -0.5
        quotes[symbol] = _quote(symbol, 100.0 + i, pct, (101 - i) * 10**9)
    return quotes


def _index():
    return _quote("NDX", 27000.0, 0.8, None)


# ---------------------------------------------------------------- universe

def test_universe_has_101_listings():
    assert len(SYMBOLS) == EXPECTED_LISTINGS == 101
    assert len(set(symbols())) == 101
    assert symbols() == sorted(symbols())


def test_universe_names_and_dual_class_pair():
    by_name = names()
    assert by_name["AAPL"].startswith("Apple")
    assert by_name["GOOGL"].startswith("Alphabet")
    assert by_name["GOOG"].startswith("Alphabet")
    assert DUAL_CLASS_PAIRS == (("GOOGL", "GOOG"),)
    # Only Alphabet has two listings: 101 listings, 100 distinct companies.
    companies = {name.split(" Common")[0].split(" Class")[0] for name in by_name.values()}
    assert len(companies) <= 101


def test_validate_fails_closed():
    validate()
    with pytest.raises(ValueError):
        validate(SYMBOLS[:100])
    with pytest.raises(ValueError):
        validate(SYMBOLS + (SYMBOLS[0],))


# ------------------------------------------------------- snapshot schema

def test_snapshot_schema_and_coverage():
    snap = build_snapshot(_quotes(), _index(), now=NOW)
    assert snap["schema_version"] == 1
    assert snap["dataset"] == "nasdaq_snapshot"
    assert snap["universe"]["listings"] == 101
    assert len(snap["stocks"]) == 101
    assert snap["coverage"] == {"listings": 101, "available": 101,
                                "source_unavailable": 0, "with_news": 0,
                                "with_candles": 0}
    aapl = next(r for r in snap["stocks"] if r["symbol"] == "AAPL")
    assert aapl["rank"] == 1  # largest market cap in the fixture
    assert aapl["status"] == "available"
    assert aapl["price_basis"] == "nasdaq_last_sale"
    assert aapl["provider_observed_at"] is None  # fixture quotes carry none
    assert aapl["freshness"]["status"] == "fresh"
    assert aapl["freshness"]["basis"].startswith("provider last-trade time")
    assert snap["index"]["level"] == 27000.0
    assert snap["index"]["market_status"] == {"status": "open", "reason": "in_session"}


def test_percent_change_bases_are_labelled_differently():
    snap = build_snapshot(_quotes(), _index(), now=NOW)
    stock = snap["stocks"][0]
    assert stock["percent_change_basis"] == STOCK_PCT_BASIS
    assert "after-hours" in stock["percent_change_basis"]
    assert snap["index"]["percent_change_basis"] == INDEX_PCT_BASIS
    assert "regular-session" in snap["index"]["percent_change_basis"]
    assert stock["percent_change_basis"] != snap["index"]["percent_change_basis"]


def test_breadth_and_top_movers():
    snap = build_snapshot(_quotes(), _index(), now=NOW)
    # Fixture: even indices +1.5%, odd indices -0.5% over 101 symbols.
    assert snap["index"]["breadth"] == {"advancers": 51, "decliners": 50, "unchanged": 0}
    gainers = snap["index"]["top_gainers"]
    assert len(gainers) == 5
    assert all(g["percent_change"] == 1.5 for g in gainers)
    losers = snap["index"]["top_losers"]
    assert len(losers) == 5
    assert all(g["percent_change"] == -0.5 for g in losers)


def test_source_unavailable_is_explicit_never_substituted():
    quotes = _quotes()
    quotes["AAPL"] = None
    quotes["MSFT"] = None
    snap = build_snapshot(quotes, _index(), now=NOW)
    aapl = next(r for r in snap["stocks"] if r["symbol"] == "AAPL")
    assert aapl["status"] == "source_unavailable"
    assert aapl["price"] is None and aapl["percent_change"] is None
    assert aapl["rank"] is None
    assert snap["coverage"]["available"] == 99
    assert snap["coverage"]["source_unavailable"] == 2
    assert snap["index"]["breadth"]["advancers"] + snap["index"]["breadth"]["decliners"] == 99


def test_missing_index_is_explicit():
    snap = build_snapshot(_quotes(), None, now=NOW)
    assert snap["index"]["status"] == "source_unavailable"
    assert snap["index"]["level"] is None
    assert snap["index"]["percent_change"] is None
    # Breadth still comes from the stocks, and the basis label stays put.
    assert snap["index"]["percent_change_basis"] == INDEX_PCT_BASIS
    assert snap["index"]["breadth"]["advancers"] == 51


def test_news_attached_with_source_link_and_time():
    items = [{"title": "AAPL unveils chip", "source": "Reuters",
              "link": "https://example.invalid/a", "published_at": "2026-11-23T12:00:00+00:00"}]
    snap = build_snapshot(_quotes(), _index(), news_by_symbol={"AAPL": items}, now=NOW)
    aapl = next(r for r in snap["stocks"] if r["symbol"] == "AAPL")
    assert aapl["news"] == items
    assert snap["coverage"]["with_news"] == 1


# ------------------------------------------------------------- nasdaq parse

def test_parse_nasdaq_quote_money_dayrange_and_trade_time():
    # Real quote/info shape (verified live 2026-11-23): primaryData has no
    # marketCap/previousClose/dayRange; day range lives in keyStats and the
    # last-trade timestamp in primaryData.lastTradeTimestamp.
    payload = {"data": {"marketStatus": "Market Open", "primaryData": {
        "lastSalePrice": "$348.85", "netChange": "$0.23",
        "percentageChange": "-0.07%",
        "volume": "12,345",
        "lastTradeTimestamp": "Nov 23, 2026 6:38 PM ET"},
        "keyStats": {"dayrange": {"label": "High/Low:", "value": "345.44 - 352.60"}}}}
    quote = parse_nasdaq_quote(payload, "AAPL")
    assert quote["price"] == 348.85
    assert quote["change"] == 0.23
    assert quote["percent_change"] == -0.07
    assert quote["previous_close"] == pytest.approx(348.85 - 0.23)
    assert quote["market_cap"] is None  # list-type endpoint only
    assert quote["volume"] == 12345
    assert quote["day_low"] == 345.44 and quote["day_high"] == 352.60
    assert quote["provider_observed_at"] == "2026-11-23T23:38:00+00:00"
    # Date-only stamps (as published for NDX) carry no usable time.
    assert parse_nasdaq_quote(
        {"data": {"primaryData": {"lastSalePrice": "26746.10",
                                  "lastTradeTimestamp": "Nov 23, 2026"}}},
        "NDX")["provider_observed_at"] is None


def test_parse_nasdaq_quote_unch_is_none_and_missing_is_none():
    payload = {"data": {"primaryData": {"lastSalePrice": "$10.00",
                                        "netChange": "UNCH", "percentageChange": "UNCH"}}}
    quote = parse_nasdaq_quote(payload, "X")
    assert quote["change"] is None and quote["percent_change"] is None
    assert parse_nasdaq_quote({"data": {}}, "X") is None
    assert parse_nasdaq_quote({}, "X") is None


# -------------------------------------------------------------- provenance

def test_provenance_shape_unpublished_then_published():
    snap = build_snapshot(_quotes(), _index(), now=NOW)
    prov = build_provenance(snap, publication_status="not_published",
                            publication_reason="local run: --publish not given")
    assert prov["schema"] == "snapshot_provenance.v1"
    assert prov["artifact"] == "nasdaq/latest.json"
    assert prov["constructed_at"] == snap["generated_at"]
    assert prov["archive_uploaded_at"] is None
    assert prov["latest_published_at"] is None
    assert prov["publication"] == {"status": "not_published",
                                   "reason": "local run: --publish not given"}
    assert prov["as_of"] == snap["as_of"]
    assert set(prov["stocks"]) == set(symbols())
    assert prov["stocks"]["AAPL"]["price_basis"] == "nasdaq_last_sale"
    assert prov["stocks"]["AAPL"]["freshness"]["status"] == "fresh"
    assert prov["index"]["symbol"] == "NDX"
    assert prov["coverage"]["available"] == 101
    published = build_provenance(snap, publication_status="published",
                                 latest_published_at="2026-11-23T15:01:00+00:00")
    assert published["publication"]["status"] == "published"
    assert published["latest_published_at"] == "2026-11-23T15:01:00+00:00"


def test_publish_writes_snapshot_then_sidecar_keys():
    class FakeS3:
        def __init__(self):
            self.puts = []

        def put_object(self, Bucket, Key, Body, **kwargs):
            self.puts.append((Bucket, Key, json.loads(Body)))

    snap = build_snapshot(_quotes(), _index(), now=NOW)
    prov = build_provenance(snap)
    fake = FakeS3()
    result = publish_snapshot(snap, prov,
                              config={"R2_ENDPOINT_URL": "https://example.invalid",
                                      "R2_ACCESS_KEY_ID": "x", "R2_SECRET_ACCESS_KEY": "y",
                                      "NASDAQ_R2_BUCKET": "bucket"},
                              client=fake)
    assert result["keys"] == ["nasdaq/latest.json", "nasdaq/latest.provenance.json"]
    assert [key for _, key, _ in fake.puts] == result["keys"]
    assert fake.puts[0][2]["dataset"] == "nasdaq_snapshot"
    assert fake.puts[1][2]["schema"] == "snapshot_provenance.v1"
    # The host launcher verifies exact receipt equality after publication.
    assert fake.puts[1][2] == prov
    assert prov["latest_published_at"] is not None
    assert prov["publication"]["status"] == "published"


# ------------------------------------------------------- candles: 9m et al

def _minute_bars(start_et, count, start_price=100.0):
    """Synthetic 1m bars starting at an aware ET datetime."""
    bars = []
    for i in range(count):
        t = start_et + timedelta(minutes=i)
        bars.append({"t": t, "open": start_price + i, "high": start_price + i + 0.5,
                     "low": start_price + i - 0.5, "close": start_price + i + 0.25,
                     "volume": 10})
    return bars


def test_aggregate_9m_buckets_from_1m_bars():
    from zoneinfo import ZoneInfo
    et = ZoneInfo("America/New_York")
    bars = _minute_bars(datetime(2026, 11, 23, 9, 30, tzinfo=et), 30)
    out = candles_mod.aggregate_bars(bars, "9m")
    # 30 minutes -> 09:30, 09:39, 09:48, 09:57 (9+9+9+3 bars).
    assert [b["start"] for b in out] == [
        "2026-11-23T09:30:00-05:00", "2026-11-23T09:39:00-05:00",
        "2026-11-23T09:48:00-05:00", "2026-11-23T09:57:00-05:00"]
    assert [b["bars"] for b in out] == [9, 9, 9, 3]
    assert out[0]["open"] == 100.0 and out[0]["close"] == 108.25
    assert out[0]["high"] == 108.5 and out[0]["low"] == 99.5
    assert out[0]["volume"] == 90
    assert out[-1]["bars"] == 3 and out[-1]["close"] == 129.25


def test_aggregate_2h_and_3m_buckets():
    from zoneinfo import ZoneInfo
    et = ZoneInfo("America/New_York")
    bars = _minute_bars(datetime(2026, 11, 23, 9, 30, tzinfo=et), 150)
    two_hour = candles_mod.aggregate_bars(bars, "2h")
    assert [b["start"] for b in two_hour] == ["2026-11-23T09:30:00-05:00",
                                              "2026-11-23T11:30:00-05:00"]
    assert [b["bars"] for b in two_hour] == [120, 30]
    three = candles_mod.aggregate_bars(bars[:10], "3m")
    assert [b["bars"] for b in three] == [3, 3, 3, 1]


def test_aggregate_drops_pre_market_bars():
    from zoneinfo import ZoneInfo
    et = ZoneInfo("America/New_York")
    bars = _minute_bars(datetime(2026, 11, 23, 8, 0, tzinfo=et), 120)
    out = candles_mod.aggregate_bars(bars, "9m")
    assert out[0]["start"] == "2026-11-23T09:30:00-05:00"
    assert sum(b["bars"] for b in out) == 30  # only 09:30-10:00 kept


def test_parse_yahoo_chart_skips_null_closes():
    payload = {"chart": {"result": [{"meta": {"symbol": "AAPL"},
                                     "timestamp": [1000, 1060, 1120],
                                     "indicators": {"quote": [{"open": [1, 2, 3],
                                                              "high": [1, 2, 3],
                                                              "low": [1, 2, 3],
                                                              "close": [1.5, None, 3.5],
                                                              "volume": [5, 6, 7]}]}}]}}
    parsed = candles_mod.parse_yahoo_chart(payload)
    assert [b["close"] for b in parsed["bars"]] == [1.5, 3.5]
    assert candles_mod.parse_yahoo_chart({}) == {"bars": [], "meta": {}}
    assert candles_mod.parse_yahoo_chart({"chart": {"result": []}})["bars"] == []


def test_change_1h_and_7d():
    from zoneinfo import ZoneInfo
    et = ZoneInfo("America/New_York")
    bars = _minute_bars(datetime(2026, 11, 23, 9, 30, tzinfo=et), 120, start_price=100.0)
    pct = candles_mod.change_1h_pct(bars, now=datetime(2026, 11, 23, 11, 30, tzinfo=et))
    # Last bar starts 11:29 (close 219.25); anchored to it, the 1h-ago
    # reference is the 10:29 bar (close 159.25).
    assert pct == pytest.approx((219.25 - 159.25) / 159.25 * 100)
    assert candles_mod.change_1h_pct(bars[:30]) is None  # under an hour of bars
    # Regression: after the close, wall-clock now is hours past the last
    # bar; anchoring to now would compare the last close with itself (0%).
    late_now = datetime(2026, 11, 23, 23, 30, tzinfo=et)
    assert candles_mod.change_1h_pct(bars, now=late_now) == pytest.approx(
        (219.25 - 159.25) / 159.25 * 100)
    daily = [{"close": 90.0}, {"close": 95.0}, {"close": 100.0},
             {"close": 105.0}, {"close": 110.0}, {"close": 115.0},
             {"close": 120.0}]
    assert candles_mod.change_7d_pct(daily) == pytest.approx((120 - 95) / 95 * 100)
    assert candles_mod.change_7d_pct([{"close": 100.0}]) is None


def _sessions(count, last=datetime(2026, 12, 29, tzinfo=UTC)):
    """The ``count`` weekdays ending at ``last``, oldest first."""
    days, day = [], last
    while len(days) < count:
        if day.weekday() < 5:
            days.insert(0, day.date())
        day -= timedelta(days=1)
    return days


def _daily(count, volume=1000):
    return [{"t": datetime(d.year, d.month, d.day, 14, 30, tzinfo=UTC), "close": 100.0 + i,
             "high": 101.0 + i, "volume": volume} for i, d in enumerate(_sessions(count))]


def test_daily_reference_is_dated_and_excludes_the_latest_session_from_the_average():
    bars = _daily(30)
    bars[-1]["volume"] = 7  # a part-day must not dilute the average
    days = [d.isoformat() for d in _sessions(30)]
    ref = candles_mod.daily_reference(bars, {"fiftyTwoWeekHigh": 200.0})
    assert (ref["session"], ref["price"]) == ("2026-12-29", 129.0)
    assert ref["change_5d_pct"] == pytest.approx((129 - 124) / 124 * 100)
    assert ref["change_5d_pct"] == pytest.approx(candles_mod.change_7d_pct(bars))
    assert ref["change_20d_pct"] == pytest.approx((129 - 109) / 109 * 100)
    assert (ref["change_5d_from"], ref["change_20d_from"]) == (days[-6], days[-21])
    assert ref["from_high_52w_pct"] == pytest.approx((129 - 200) / 200 * 100)
    assert ref["average_volume_20d"] == 1000
    assert (ref["average_volume_from"], ref["average_volume_to"]) == (days[-21], days[-2])


def test_daily_reference_leaves_short_or_broken_history_null():
    ref = candles_mod.daily_reference(_daily(12), {})
    assert ref["change_5d_pct"] is not None
    assert [ref[k] for k in ("change_20d_pct", "change_20d_from", "high_52w", "from_high_52w_pct",
                             "average_volume_20d", "average_volume_from")] == [None] * 6
    bars = _daily(30)
    bars[-3]["volume"] = None
    assert candles_mod.daily_reference(bars)["average_volume_20d"] is None
    assert candles_mod.daily_reference([]) is None
    assert candles_mod.daily_reference(_daily(1)) is None
    # Yahoo can repeat the live day; it is one session, and the last bar wins.
    bars = _daily(30)
    repeated = candles_mod.daily_reference(bars + [{**bars[-1], "close": 150.0}])
    assert repeated["price"] == 150.0
    assert repeated["change_5d_from"] == _sessions(30)[-6].isoformat()


def _pace_bars(minutes, volume):
    et = candles_mod.ET
    bars = []
    for day, count, size in zip(_sessions(len(minutes)), minutes, volume):
        start = datetime(day.year, day.month, day.day, 9, 30, tzinfo=et)
        bars += [{"t": start + timedelta(minutes=i), "close": 1.0, "volume": size} for i in range(count)]
    return bars


def test_volume_pace_compares_the_same_minutes_and_drops_the_open_minute():
    bars = _pace_bars([390, 390, 390, 390, 61], [10, 20, 30, 40, 50])
    bars[-1]["volume"] = 999999  # the unfinished 10:30 minute
    pace = candles_mod.volume_pace(bars)
    assert pace["through"] == "2026-12-29T10:30:00-05:00"
    assert (pace["volume"], pace["typical_volume"], pace["ratio"]) == (3000, 1500, 2.0)
    assert pace["typical_sessions"] == [d.isoformat() for d in _sessions(5)[:-1]]


def test_volume_pace_skips_early_closes_and_needs_three_sessions():
    # 211 minutes is a 13:00 close: usable at 10:30, not at 15:00.
    morning = candles_mod.volume_pace(_pace_bars([390, 390, 211, 390, 61], [10] * 5))
    assert len(morning["typical_sessions"]) == 4
    afternoon = candles_mod.volume_pace(_pace_bars([390, 390, 211, 390, 331], [10] * 5))
    assert len(afternoon["typical_sessions"]) == 3
    assert _sessions(5)[2].isoformat() not in afternoon["typical_sessions"]
    assert candles_mod.volume_pace(_pace_bars([390, 211, 211, 390, 331], [10] * 5)) is None
    assert candles_mod.volume_pace([]) is None
    missing = _pace_bars([390, 390, 390, 390, 61], [10] * 5)
    missing[-5]["volume"] = None
    assert candles_mod.volume_pace(missing) is None


def test_volume_pace_needs_every_minute_on_both_sides():
    def drop(bars, session, *minutes):
        day = _sessions(5)[session]
        gone = {datetime(day.year, day.month, day.day, 9, 30, tzinfo=candles_mod.ET) + timedelta(minutes=m) for m in minutes}
        return [bar for bar in bars if bar["t"] not in gone]

    # CM-32's review case: earlier sessions hold only their 09:30 and 10:30 bars
    # and the latest one every minute, all at 100 shares. That read as 60x.
    sparse = _pace_bars([390, 390, 390, 390, 61], [100] * 5)
    for session in range(4):
        sparse = drop(sparse, session, *(m for m in range(390) if m not in (0, 60)))
    assert candles_mod.volume_pace(sparse) is None

    full = _pace_bars([390, 390, 390, 390, 61], [10, 20, 30, 40, 50])
    assert candles_mod.volume_pace(full)["minutes"] == 60
    days = [d.isoformat() for d in _sessions(5)]
    for minute in (0, 1, 30, 59):  # one gap anywhere, the open included, removes that session
        pace = candles_mod.volume_pace(drop(full, 0, minute))
        assert (pace["typical_sessions"], pace["typical_volume"]) == (days[1:4], 1800)
        assert candles_mod.volume_pace(drop(drop(full, 0, minute), 2, minute)) is None
        assert candles_mod.volume_pace(drop(full, 4, minute)) is None
    # Gaps at or after the cutoff do not matter; a repeated bar is one minute.
    assert len(candles_mod.volume_pace(drop(full, 0, 60, 61, 200))["typical_sessions"]) == 4
    assert candles_mod.volume_pace(full + [dict(full[5]), dict(full[-3])]) == candles_mod.volume_pace(full)
    for bad in (float("nan"), -1, "10", True):
        broken = [dict(bar) for bar in full]
        broken[-5]["volume"] = bad
        assert candles_mod.volume_pace(broken) is None


def test_volume_pace_keeps_reported_zeros_and_drops_only_missing_minutes():
    def at_0931(*first_minute):
        # One complete minute (09:30) and the open 09:31 bar per session.
        bars = _pace_bars([2] * len(first_minute), [100] * len(first_minute))
        for session, volume in enumerate(first_minute):
            bars[2 * session]["volume"] = volume
        return bars

    # CM-32's review cases: a complete session that reports zero is a peer.
    pace = candles_mod.volume_pace(at_0931(0, 100, 100, 100, 100))
    assert (len(pace["typical_sessions"]), pace["typical_volume"]) == (4, 75)
    assert pace["ratio"] == pytest.approx(4 / 3)
    pace = candles_mod.volume_pace(at_0931(0, 100, 100, 100))
    assert (len(pace["typical_sessions"]), pace["ratio"]) == (3, pytest.approx(1.5))

    # Every earlier session at zero: the volumes are known, the ratio is not.
    pace = candles_mod.volume_pace(at_0931(0, 0, 0, 0, 100))
    assert (pace["volume"], pace["typical_volume"], pace["ratio"]) == (100, 0, None)
    assert len(pace["typical_sessions"]) == 4
    assert candles_mod.volume_pace(at_0931(100, 100, 100, 100, 0))["ratio"] == 0
    json.dumps(pace, allow_nan=False)

    # Missing is not zero: a blank volume or an absent bar still removes the session.
    pace = candles_mod.volume_pace(at_0931(None, 100, 100, 100, 100))
    assert (len(pace["typical_sessions"]), pace["ratio"]) == (3, 1.0)
    assert candles_mod.volume_pace(at_0931(None, 0, 100, 100)) is None
    absent = at_0931(100, 0, 100, 100)
    del absent[0]
    assert candles_mod.volume_pace(absent) is None


def test_snapshot_rows_carry_reference_fields_and_null_when_unavailable():
    quotes = _quotes()
    quotes["MSFT"] = None
    data = {"bars_1m": _pace_bars([390, 390, 390, 390, 61], [10] * 5), "daily": _daily(30),
            "daily_meta": {"fiftyTwoWeekHigh": 200.0}}
    snap = build_snapshot(quotes, _index(), {}, {"AAPL": data, "MSFT": data}, now=NOW)
    rows = {r["symbol"]: r for r in snap["stocks"]}
    assert rows["AAPL"]["daily_reference"]["high_52w"] == 200.0
    assert rows["AAPL"]["volume_pace"]["ratio"] == 1.0
    for symbol in ("MSFT", "NVDA"):
        assert rows[symbol]["daily_reference"] is None and rows[symbol]["volume_pace"] is None
    json.dumps(snap, allow_nan=False)


# ------------------------------------------------------------------- news

RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>test</title>
<item><title>Apple unveils chip &amp; more</title><link>https://example.invalid/a</link>
<source url="https://example.invalid">Reuters</source>
<pubDate>Mon, 23 Nov 2026 12:00:00 GMT</pubDate></item>
<item><title>Second headline</title><link>https://example.invalid/b</link>
<pubDate>Mon, 23 Nov 2026 11:00:00 GMT</pubDate></item>
</channel></rss>"""


def test_news_rss_parsing():
    items = news_mod.parse_rss(RSS)
    assert len(items) == 2
    assert items[0] == {"title": "Apple unveils chip & more", "source": "Reuters",
                        "link": "https://example.invalid/a",
                        "published_at": "2026-11-23T12:00:00+00:00"}
    assert items[1]["source"] is None
    assert items[1]["published_at"] == "2026-11-23T11:00:00+00:00"
    assert news_mod.parse_rss("not xml") == []
    assert news_mod.news_url("AAPL").startswith("https://news.google.com/rss/search?q=AAPL+stock")


def _headline(title, published_at):
    return {"title": title, "source": None, "link": None,
            "published_at": published_at}


def test_news_12h_window_filters_old_and_undated():
    # NOW is 15:00 UTC. 11h old and exactly-12h old are kept; 12h+1m,
    # undated, and garbage-dated headlines are excluded.
    items = [_headline("fresh", "2026-11-23T04:00:00+00:00"),
             _headline("edge", "2026-11-23T03:00:00+00:00"),
             _headline("stale", "2026-11-23T02:59:00+00:00"),
             _headline("undated", None),
             _headline("garbage", "not a date")]
    kept = news_mod.filter_recent(items, now=NOW)
    assert [i["title"] for i in kept] == ["fresh", "edge"]
    assert news_mod.prune_news(items, now=NOW) == kept


def test_news_fetch_filters_to_last_12h():
    rss = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>test</title>
<item><title>Fresh headline</title><link>https://example.invalid/fresh</link>
<pubDate>Mon, 23 Nov 2026 14:00:00 GMT</pubDate></item>
<item><title>Stale headline</title><link>https://example.invalid/stale</link>
<pubDate>Mon, 23 Nov 2026 02:00:00 GMT</pubDate></item>
<item><title>Undated headline</title><link>https://example.invalid/nodate</link>
</item>
</channel></rss>"""

    class _Resp:
        text = rss

        def raise_for_status(self):
            return None

    class _Session:
        def __init__(self):
            self.calls = 0

        def get(self, url, timeout=20):
            self.calls += 1
            return _Resp()

    session = _Session()
    # Fetching is fresh on every call — no reuse window: two calls, two
    # fetches, same single recent headline each time.
    assert [i["title"] for i in news_mod.fetch_news("AAPL", session, now=NOW)] == ["Fresh headline"]
    assert [i["title"] for i in news_mod.fetch_news("AAPL", session, now=NOW)] == ["Fresh headline"]
    assert session.calls == 2


def test_snapshot_prunes_old_news_at_read_time():
    items = [_headline("fresh", "2026-11-23T12:00:00+00:00"),
             _headline("stale", "2026-11-22T12:00:00+00:00"),
             _headline("undated", None)]
    snap = build_snapshot(_quotes(), _index(), news_by_symbol={"AAPL": items}, now=NOW)
    aapl = [r for r in snap["stocks"] if r["symbol"] == "AAPL"][0]
    assert [i["title"] for i in aapl["news"]] == ["fresh"]
    assert snap["coverage"]["with_news"] == 1


# ---------------------------------------------------------------- session

def test_market_status_session_model():
    assert market_status(datetime(2026, 11, 23, 15, 0, tzinfo=UTC)) == {"status": "open", "reason": "in_session"}  # Mon 10:00 ET
    assert market_status(datetime(2026, 11, 23, 13, 0, tzinfo=UTC))["status"] == "closed"  # Mon 08:00 ET
    assert market_status(datetime(2026, 11, 21, 15, 0, tzinfo=UTC)) == {"status": "closed", "reason": "weekend"}  # Sat
    assert market_status(datetime(2026, 11, 26, 15, 0, tzinfo=UTC)) == {"status": "closed", "reason": "holiday_2026"}  # Thanksgiving
    assert market_status(datetime(2026, 11, 23, 21, 0, tzinfo=UTC))["status"] == "closed"  # Mon 16:00 ET, close


# ------------------------------------------------------- dynamic membership

def _list_payload(members):
    """Nasdaq list-type payload for ``[(symbol, name, market_cap)]``."""
    return {"data": {"data": {
        "totalrecords": len(members),
        "rows": [{"symbol": s, "companyName": n, "marketCap": c}
                 for s, n, c in members]}}}


def _live_members():
    """Embedded universe minus XEL plus NEW1 — one removal, one entrant."""
    embedded = [(s, names()[s], 10**9) for s in symbols() if s != "XEL"]
    return embedded + [("NEW1", "New Entrant Inc. Common Stock", 5 * 10**9)]


class _ListResp:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


class _ListSession:
    """Serves the list-type endpoint from a fixed member list."""

    def __init__(self, members):
        self.payload = _list_payload(members)
        self.calls = 0

    def get(self, url, timeout=20):
        self.calls += 1
        assert "list-type" in url
        return _ListResp(self.payload)


class _FailingSession:
    def get(self, url, timeout=20):
        raise RuntimeError("list endpoint down")


def test_parse_list_response_members_sorted_and_named():
    members = parse_list_response(_list_payload(
        [("MSFT", "Microsoft Corporation Common Stock", 3 * 10**12),
         ("AAPL", "Apple Inc. Common Stock", 5 * 10**12),
         ("NONAME", None, 10**9)]))
    assert members == [("AAPL", "Apple Inc. Common Stock"),
                       ("MSFT", "Microsoft Corporation Common Stock"),
                       ("NONAME", "NONAME")]
    # Duplicate symbols keep the first row; symbol-less rows are skipped.
    assert parse_list_response(_list_payload(
        [("AAPL", "Apple Inc. Common Stock", 1),
         ("AAPL", "Apple Inc. (duplicate)", 1)])) == [
        ("AAPL", "Apple Inc. Common Stock")]


def test_parse_list_response_empty_or_garbled_raises():
    for bad in ({}, {"data": {}}, {"data": {"data": {}}},
                {"data": {"data": {"rows": []}}},
                {"data": {"data": {"rows": "not a list"}}},
                {"data": {"data": {"rows": [{"companyName": "No Symbol"}]}}},
                "not an object", None):
        with pytest.raises(ValueError):
            parse_list_response(bad)


def test_diff_universe_added_removed():
    old = [("AAPL", "Apple Inc. Common Stock"), ("XEL", "Xcel Energy Inc. Common Stock")]
    new = [("AAPL", "Apple Inc. Common Stock"), ("NEW1", "New Entrant Inc. Common Stock")]
    assert diff_universe(old, new) == {
        "added": [("NEW1", "New Entrant Inc. Common Stock")],
        "removed": [("XEL", "Xcel Energy Inc. Common Stock")]}
    assert diff_universe(old, old) == {"added": [], "removed": []}


def test_validate_unique_allows_other_counts_but_not_duplicates():
    validate_unique([("AAPL", "Apple"), ("MSFT", "Microsoft")])
    with pytest.raises(ValueError):
        validate_unique([("AAPL", "Apple"), ("AAPL", "Apple")])
    # The embedded 101-count check still applies to validate() itself.
    with pytest.raises(ValueError):
        validate(SYMBOLS[:100])


def test_resolve_universe_live_diff():
    resolution = resolve_universe(_ListSession(_live_members()), now=NOW)
    assert resolution["source"] == "live"
    assert resolution["error"] is None
    assert len(resolution["universe"]) == 101
    assert ("NEW1", "New Entrant Inc. Common Stock") in resolution["universe"]
    assert all(s != "XEL" for s, _ in resolution["universe"])
    assert resolution["added"] == [("NEW1", "New Entrant Inc. Common Stock")]
    assert resolution["removed"] == [("XEL", "Xcel Energy Inc. Common Stock")]
    assert resolution["caps"]["NEW1"] == 5 * 10**9
    assert "XEL" not in resolution["caps"]


@pytest.mark.parametrize("issue", ["truncated", "duplicate", "missing_symbol", "invalid_total"])
def test_incomplete_declared_membership_retains_baseline(issue):
    session = _ListSession(_live_members())
    table = session.payload["data"]["data"]
    if issue == "truncated":
        table["rows"].pop()
    elif issue == "duplicate":
        table["rows"][-1] = table["rows"][0]
    elif issue == "missing_symbol":
        table["rows"][-1]["symbol"] = ""
    else:
        table["totalrecords"] = "unknown"
    result = resolve_universe(session, now=NOW)
    assert result["source"] == "embedded_fallback"
    assert result["universe"] == list(SYMBOLS)
    assert result["added"] == result["removed"] == []


def test_official_nasdaq_envelope_declares_count_above_rows():
    session = _ListSession(_live_members())
    envelope = session.payload["data"]
    envelope["totalrecords"] = envelope["data"].pop("totalrecords")
    assert resolve_universe(session, now=NOW)["source"] == "live"
    envelope["data"]["rows"].pop()
    assert resolve_universe(session, now=NOW)["source"] == "embedded_fallback"


def test_complete_one_hundred_listings_accepted():
    session = _ListSession(_live_members()[:100])
    session.payload["data"]["data"]["totalrecords"] = "100"
    result = resolve_universe(session, now=NOW)
    assert result["source"] == "live"
    assert len(result["universe"]) == 100


def test_resolve_universe_fallback_on_failure_and_on_empty_response():
    for session in (_FailingSession(),
                    _ListSession([]), _ListSession(_live_members()[:1])):
        resolution = resolve_universe(session, now=NOW)
        assert resolution["source"] == "embedded_fallback"
        assert resolution["universe"] == list(SYMBOLS)
        assert resolution["caps"] == {}
        assert resolution["added"] == [] and resolution["removed"] == []
        assert resolution["error"] is not None


def test_build_snapshot_dynamic_universe_and_index_changes():
    universe = [("AAPL", "Apple Inc. Common Stock"),
                ("NEW1", "New Entrant Inc. Common Stock"),
                ("MSFT", "Microsoft Corporation Common Stock")]
    quotes = {"AAPL": _quote("AAPL", 350.0, 2.0, 5 * 10**12),
              "NEW1": _quote("NEW1", 42.0, 1.0, 5 * 10**9),
              "MSFT": _quote("MSFT", 490.0, -0.5, 3 * 10**12)}
    membership = {"added": [("NEW1", "New Entrant Inc. Common Stock")],
                  "removed": [("XEL", "Xcel Energy Inc. Common Stock")],
                  "source": "live", "error": None, "as_of": "2026-11-23"}
    snap = build_snapshot(quotes, _index(), now=NOW, universe=universe,
                          membership=membership)
    assert len(snap["stocks"]) == 3
    assert snap["coverage"] == {"listings": 3, "available": 3,
                                "source_unavailable": 0, "with_news": 0,
                                "with_candles": 0}
    assert snap["universe"]["listings"] == 3
    assert snap["universe"]["companies"] == 3
    assert snap["universe"]["membership_source"] == "live"
    assert snap["index_changes"] == {
        "as_of": "2026-11-23",
        "added": [{"symbol": "NEW1", "name": "New Entrant Inc. Common Stock"}],
        "removed": [{"symbol": "XEL", "name": "Xcel Energy Inc. Common Stock"}],
        "source": "live", "fallback": False}
    # The leaver is preserved in index_changes, not as a live row.
    assert all(r["symbol"] != "XEL" for r in snap["stocks"])
    assert next(r for r in snap["stocks"]
                if r["symbol"] == "NEW1")["name"] == "New Entrant Inc. Common Stock"
    # No membership given: an embedded fallback with no recorded changes.
    default = build_snapshot(quotes, _index(), now=NOW, universe=universe)
    assert default["index_changes"]["source"] == "embedded_fallback"
    assert default["index_changes"]["fallback"] is True
    assert default["index_changes"]["added"] == []
    assert default["index_changes"]["removed"] == []


class _QuoteSession:
    """Serves list-type plus one quote/info response per requested symbol."""

    def __init__(self, members):
        self.payload = _list_payload(members)

    def get(self, url, timeout=20, params=None):
        if "list-type" in url:
            return _ListResp(self.payload)
        symbol = url.split("/quote/")[1].split("/")[0]
        return _ListResp({"data": {
            "primaryData": {"lastSalePrice": "$100.00", "netChange": "$1.00",
                            "percentageChange": "1.00%", "volume": "1,000",
                            "lastTradeTimestamp": "Nov 23, 2026 10:00 AM ET"},
            "keyStats": {"dayrange": {"value": "99.00 - 101.00"}}}})


def test_collect_dynamic_membership_end_to_end():
    snap, stats = collect(include_news=False, include_candles=False,
                          session=_QuoteSession(_live_members()), now=NOW)
    assert len(snap["stocks"]) == 101
    assert snap["coverage"]["listings"] == 101
    assert snap["coverage"]["available"] == 101
    new1 = next(r for r in snap["stocks"] if r["symbol"] == "NEW1")
    assert new1["name"] == "New Entrant Inc. Common Stock"
    assert new1["market_cap"] == 5 * 10**9
    assert new1["status"] == "available"
    assert all(r["symbol"] != "XEL" for r in snap["stocks"])
    assert snap["index_changes"]["added"] == [
        {"symbol": "NEW1", "name": "New Entrant Inc. Common Stock"}]
    assert snap["index_changes"]["removed"] == [
        {"symbol": "XEL", "name": "Xcel Energy Inc. Common Stock"}]
    assert snap["index_changes"]["fallback"] is False
    assert stats["membership"] == {"added": ["NEW1"], "removed": ["XEL"],
                                   "source": "live"}
    assert stats["quotes_ok"] == 101
    assert stats["market_caps"] == 101
    prov = build_provenance(snap)
    assert prov["index_changes"] == snap["index_changes"]


def test_collect_falls_back_to_embedded_universe_when_list_fails():
    # The list fetch fails; quotes still come from a session that serves
    # the embedded symbols. (Built inline: _QuoteSession with the
    # embedded members would serve the list, so fail the list only.)
    class _ListFailsQuotesOk(_QuoteSession):
        def get(self, url, timeout=20, params=None):
            if "list-type" in url:
                raise RuntimeError("list endpoint down")
            return super().get(url, timeout=timeout, params=params)

    snap, stats = collect(include_news=False, include_candles=False,
                          session=_ListFailsQuotesOk(
                              [(s, names()[s], 10**9) for s in symbols()]),
                          now=NOW)
    assert len(snap["stocks"]) == 101
    assert snap["index_changes"]["source"] == "embedded_fallback"
    assert snap["index_changes"]["fallback"] is True
    assert stats["membership"]["source"] == "embedded_fallback"
    assert "__membership__" in stats["errors"]
    assert stats["market_caps"] == 0  # no caps without the list response


def test_collection_assesses_age_after_fetch_and_preserves_both_clocks(monkeypatch):
    from market_data.nasdaq_collector import collector

    event = NOW + timedelta(minutes=1)
    received = event + timedelta(seconds=3)
    completed = NOW + timedelta(minutes=3)
    times = iter([NOW, completed])

    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            return next(times)

    def quote(symbol, session, **kwargs):
        row = _quote(symbol, 101, 1, None, received)
        if symbol != "NDX":
            row["provider_observed_at"] = event.isoformat()
        return row

    monkeypatch.setattr(collector, "datetime", Clock)
    monkeypatch.setattr(collector, "fetch_nasdaq_quote", quote)
    snapshot, _ = collect(symbols=["AAPL"], include_news=False, include_candles=False,
                          session=object())
    assert snapshot["as_of"] == snapshot["generated_at"] == completed.isoformat()
    stock = snapshot["stocks"][0]
    assert stock["freshness"]["age_seconds"] == 120
    assert stock["provider_observed_at"] == event.isoformat()
    assert snapshot["index"]["provider_observed_at"] is None
    assert snapshot["index"]["freshness"]["age_seconds"] == 117
    sidecar = build_provenance(snapshot)
    for row in (stock, snapshot["index"], sidecar["stocks"]["AAPL"], sidecar["index"]):
        assert row["collector_received_at"] == received.isoformat()

    # Fixed-cutoff replay cannot convert future trades or receipts to fresh data.
    replay, _ = collect(symbols=["AAPL"], include_news=False, include_candles=False,
                        session=object(), now=NOW)
    assert replay["as_of"] == NOW.isoformat()
    for row in (replay["stocks"][0], replay["index"]):
        assert row["freshness"]["status"] == "unknown"
        assert row["freshness"]["age_seconds"] is None


@pytest.mark.parametrize("day", [(11, 27), (12, 24)])
def test_early_close_2026(day):
    close = datetime(2026, *day, 18, tzinfo=UTC)
    assert market_status(close - timedelta(seconds=1))["status"] == "open"
    assert market_status(close)["status"] == "closed"


@pytest.mark.parametrize("failure", [None, "nasdaq/latest.json", "nasdaq/latest.provenance.json"])
def test_cli_publication_time_follows_snapshot_ack(monkeypatch, failure):
    from market_data.nasdaq_collector import cli, publish

    snapshot = build_snapshot(_quotes(), _index(), now=NOW)
    ack = NOW + timedelta(seconds=8)
    puts = []

    class Clock:
        @staticmethod
        def now(tz):
            assert [key for key, _ in puts] == ["nasdaq/latest.json"]
            return ack

    class Store:
        def put_object(self, *, Key, Body, **kwargs):
            puts.append((Key, json.loads(Body)))
            if Key == failure:
                raise OSError("write failed")

    local_receipt = build_provenance(snapshot)
    monkeypatch.setattr(cli, "build_provenance", lambda *args, **kwargs: local_receipt)
    monkeypatch.setattr(cli, "collect", lambda **kwargs: (snapshot, {}))
    monkeypatch.setattr(cli, "read_config", lambda: {"NASDAQ_R2_BUCKET": "offline"})
    monkeypatch.setattr(publish, "make_client", lambda config: Store())
    monkeypatch.setattr(publish, "datetime", Clock)
    if failure:
        with pytest.raises(OSError, match="write failed"):
            cli.main(["collect", "--publish"])
        assert puts[-1][0] == failure
        assert local_receipt["publication"]["status"] == "not_published"
        assert local_receipt["latest_published_at"] is None
    else:
        assert cli.main(["collect", "--publish"]) == 0
        assert puts[1][1] == local_receipt
        assert puts[1][1]["latest_published_at"] == ack.isoformat()
        assert puts[1][1]["publication"] == {"status": "published", "reason": None}


def test_quote_failures_reach_launcher_without_response_details(caplog):
    import requests
    from market_data.nasdaq_collector import collector

    class Session:
        def get(self, url, **kwargs):
            symbol = url.split("/quote/")[1].split("/")[0]
            if symbol == "AAPL":
                raise requests.ReadTimeout("private-request")
            if symbol == "MSFT":
                response = requests.Response()
                response.status_code = 503
                raise requests.HTTPError("private-request", response=response)
            if symbol == "NVDA":
                return _ListResp({"data": {}})
            if symbol == "META":
                raise ValueError("private-request")
            return _ListResp({"data": {"primaryData": {"lastSalePrice": "$10"}}})

    _, stats = collector.collect(symbols=["AAPL", "MSFT", "NVDA", "META", "AMD"],
                                 session=Session(), include_news=False, include_candles=False)
    assert stats["quotes_ok"] == 1
    assert stats["quotes_failed"] == 4
    for symbol, reason in [("AAPL", "read_timeout"), ("MSFT", "http_503"),
                           ("NVDA", "missing_primary"), ("META", "parse_error")]:
        assert stats["errors"][symbol] == reason
        assert reason in caplog.text
    assert "untimed=1" in caplog.text
    assert "private-request" not in caplog.text + str(stats)


def test_invalid_last_sale_is_never_a_priced_row():
    from market_data.nasdaq_collector import collector
    for price in (True, "$0", "-1", "NaN", "Infinity", None):
        data = {"primaryData": {"lastSalePrice": price}}
        assert collector.parse_nasdaq_quote({"data": data}, "AAPL") is None


def _chart_meta(symbol, now):
    stamp = int(now.timestamp())
    return {"symbol": symbol, "currency": "USD", "dataGranularity": "1m",
            "instrumentType": "INDEX" if symbol == "^NDX" else "EQUITY",
            "regularMarketPrice": 123.5, "regularMarketTime": stamp - 10,
            "currentTradingPeriod": {"regular": {"start": stamp - 3600, "end": stamp + 3600}}}


def test_yahoo_regular_guard():
    from market_data.nasdaq_collector import collector as c
    now = datetime.fromisoformat("2026-12-29T15:40:00+00:00")
    meta = _chart_meta("AAPL", now)
    stamp = int(now.timestamp())
    for field, values in {
        "regularMarketPrice": [False, 0, -1, float("nan"), float("inf"), "$123"],
        "regularMarketTime": [None, stamp + 1, stamp - 1201, stamp * 1000],
        "symbol": ["MSFT"], "currency": ["CAD"], "instrumentType": ["INDEX"],
        "dataGranularity": ["1d"], "currentTradingPeriod": [{}, None],
    }.items():
        for value in values:
            assert c._regular_quote("AAPL", {**meta, field: value}, now, now) is None
    assert c._regular_quote("AAPL", meta, now - timedelta(seconds=11), now) is None
    for day in ("2026-12-24T18:10", "2026-12-25T15:00", "2026-12-29T21:05"):
        closed = datetime.fromisoformat(day + ":00+00:00")
        assert c._regular_quote("AAPL", _chart_meta("AAPL", closed), closed, closed) is None


def test_regular_fallback_full_universe_and_mixed(monkeypatch):
    from market_data.nasdaq_collector import collector as c
    from market_data.nasdaq_collector.provenance import build_provenance
    now = datetime.fromisoformat("2026-12-29T15:40:00+00:00")
    calls = []

    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            return now

    def chart(symbol, session):
        calls.append(symbol)
        return {"meta": _chart_meta(symbol, now), "bars": []}

    def unavailable(*args, **kwargs):
        raise TimeoutError()

    monkeypatch.setattr(c, "datetime", Clock)
    monkeypatch.setattr(c.candles_mod, "fetch_1m_bars", chart)
    monkeypatch.setattr(c.candles_mod, "fetch_daily_bars", unavailable)
    monkeypatch.setattr(c, "fetch_nasdaq_quote", unavailable)
    symbols = [s for s, _ in c.SYMBOLS]
    snap, stats = collect(symbols=symbols, session=object(), include_news=False)
    assert sorted(calls) == sorted(symbols + ["^NDX"])
    assert stats["quotes_failed"] == 101
    assert snap["price_coverage"] == {"nasdaq": 0, "yahoo_regular": 101,
                                      "missing": 0, "index": "yahoo_finance"}
    assert snap["index"]["level"] == 123.5
    assert snap["index"]["source_symbol"] == "^NDX"
    assert snap["index"]["breadth"]["unchanged"] == 0
    assert not snap["index"]["top_gainers"]
    receipt = build_provenance(snap)
    assert receipt["index"]["price_basis"] == c.YAHOO_BASIS
    for row in snap["stocks"]:
        assert row["freshness"]["age_seconds"] == 10
        assert row["collector_received_at"] == now.isoformat()
        assert receipt["stocks"][row["symbol"]]["price_provider"] == "yahoo_finance"
        assert all(row[k] is None for k in ("change", "percent_change", "rank", "market_cap"))

    def primary(symbol, session, **kw):
        if symbol == "MSFT":
            raise TimeoutError()
        return _quote(symbol, 100, 2, None, now)

    calls.clear()
    monkeypatch.setattr(c, "fetch_nasdaq_quote", primary)
    snap, _ = collect(symbols=["AAPL", "MSFT"], session=object(), include_news=False)
    assert "^NDX" not in calls
    assert snap["index"]["level"] == 100
    assert [r["price"] for r in snap["stocks"]] == [100, 123.5]
    assert len({r["percent_change_basis"] for r in snap["stocks"]}) == 1
    assert snap["price_coverage"]["nasdaq"] == 1


def test_offline_three_source_preview_isolated_from_public_snapshot():
    from copy import deepcopy
    import pytest
    from market_data.nasdaq_collector import collector as c
    from market_data.nasdaq_collector.source_preview import preview

    now = datetime.fromisoformat("2026-12-29T16:00:00+00:00")
    receipt = (now - timedelta(seconds=1)).isoformat()
    updated = now - timedelta(seconds=3)
    symbols = [s for s, _ in c.SYMBOLS]
    quotes = {s: c._regular_quote(s, _chart_meta(s, now), now, now) for s in symbols}
    ndx = c._regular_quote("NDX", _chart_meta("^NDX", now), now, now)
    baseline = c.build_snapshot(quotes, ndx, now=now)
    original = deepcopy(baseline)
    items = [{"symbol": s, "instrument-type": "Index" if s == "NDX" else "Equity",
              "last": "999.125", "updated-at": updated.isoformat()}
             for s in symbols + ["NDX"]]

    def batches(rows):
        return [(receipt, {"data": {"items": rows[i:i+40]}}) for i in range(0, len(rows), 40)]

    assert {x.provider for x in preview(baseline, now)} == {"yahoo_finance"}
    result = preview(baseline, now, synthetic_batches=batches(items))
    assert [x.symbol for x in result] == symbols + ["NDX"]
    assert len(result) == 102
    for x in result:
        assert x.provider == "tastytrade" and x.basis == "snapshot_last"
        assert x.price == 999.125 and x.observed_at is None
        assert x.provider_updated_at == updated and x.received_at.isoformat() == receipt
    assert "999.125" not in repr(result)
    with pytest.raises(TypeError):
        json.dumps(result)
    assert baseline == original

    quotes[symbols[0]] = _quote(symbols[0], 100, 2, None, now)
    quotes[symbols[3]] = None
    mixed = c.build_snapshot(quotes, ndx, now=now)
    result = preview(mixed, now, synthetic_batches=batches(items[:2]))
    assert [x.provider for x in result[:4]] == [
        "nasdaq", "tastytrade", "yahoo_finance", "unavailable"]
    assert result[0].price == 100 and result[-1].provider == "yahoo_finance"

    for bad in [{"last": v} for v in (True, None, 0, "NaN", "inf", -1)] + [
        {"symbol": "OTHER"}, {"instrument-type": "Equity"}, {"is-trading-halted": True},
        {"updated-at": now.isoformat()}, {"updated-at": "2026-12-29T15:59:59"},
        {"updated-at": (now - timedelta(seconds=61)).isoformat()},
    ]:
        batch = batches([{**items[-1], **bad}])
        assert preview(mixed, now, synthetic_batches=batch)[-1].provider == "yahoo_finance"
    for batch in (batches(items[-1:]*2), [(receipt, {})], [(receipt, {"data": None})]):
        assert preview(mixed, now, synthetic_batches=batch)[-1].provider == "yahoo_finance"
    assert preview(baseline, now + timedelta(hours=1), synthetic_batches=batches(items))[-1].price is None
