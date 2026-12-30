"""#495: the theme watchlist and its staged builder. Every price and volume here is made up."""
import copy
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from market_data.nasdaq_collector import candles, collector  # noqa: E402
from market_data.theme_watchlist import fetcher  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "theme_watchlist_v1.json"
NINE = ["AMAT", "ASML", "LRCX", "KLAC", "TSM", "CCJ", "CEG", "MP", "CRML"]
NOW = datetime(2026, 12, 29, 11, 0, 20, tzinfo=candles.ET)
SESSIONS = [date(2026, 12, 22), date(2026, 12, 23), date(2026, 12, 24), date(2026, 12, 28), date(2026, 12, 29)]


def epoch(day, hour, minute):
    return int(datetime(day.year, day.month, day.day, hour, minute, tzinfo=candles.ET).timestamp())


def chart(symbol, interval, stamps, closes, volumes, price):
    """A Yahoo chart response, so the real parser and identity checks run."""
    return {"chart": {"result": [{
        "meta": {"symbol": symbol, "longName": f"{symbol} test company", "currency": "USD", "instrumentType": "EQUITY",
                 "dataGranularity": interval, "regularMarketPrice": price, "regularMarketTime": int(NOW.timestamp()) - 15,
                 "fiftyTwoWeekHigh": 200.0,
                 "currentTradingPeriod": {"regular": {"start": epoch(SESSIONS[-1], 9, 30), "end": epoch(SESSIONS[-1], 16, 0)}}},
        "timestamp": stamps, "indicators": {"quote": [{"open": closes, "high": closes, "low": closes, "close": closes, "volume": volumes}]}}]}}


def responses(symbol, price=110.0):
    minutes, volumes = [], []
    for day in SESSIONS:
        count = 91 if day == SESSIONS[-1] else 210 if day == date(2026, 12, 24) else 390
        minutes += [epoch(day, 9, 30) + 60 * i for i in range(count)]
        volumes += [30 if day == SESSIONS[-1] else 9000 if day == date(2026, 12, 24) else 20] * count
    days, day = [], SESSIONS[-1]
    while len(days) < 30:
        if day.weekday() < 5 and day != date(2026, 12, 25):
            days.insert(0, day)
        day -= timedelta(days=1)
    return {"1m": chart(symbol, "1m", minutes, [price] * len(minutes), volumes, price),
            "1d": chart(symbol, "1d", [epoch(d, 9, 30) for d in days], [100.0] * 29 + [price], [1000] * 30, price)}


class Web:
    """Stands in for requests.Session and records what was asked for."""

    def __init__(self, change=None):
        self.data = {s: responses(s) for s in NINE}
        self.asked = []
        if change:
            change(self.data)

    def get(self, url, params=None, **_):
        symbol = url.rsplit("/", 1)[1]
        self.asked.append((symbol, params["interval"]))
        body = self.data[symbol][params["interval"]]
        if isinstance(body, Exception):
            raise body

        class Response:
            content = b"{}"

            def raise_for_status(self):
                pass

            def json(self):
                return body
        return Response()


def build(change=None, now=NOW, watchlist=None):
    web = Web(change)
    out = fetcher.build(lambda s: candles.fetch_1m_bars(s, web), lambda s: candles.fetch_daily_bars(s, web),
                        clock=lambda: now, watchlist=watchlist)
    return out, web


def test_all_nine_names_have_a_labelled_timed_price_and_context():
    out, web = build()
    assert [r["symbol"] for r in out["rows"]] == NINE
    assert (out["schema"], out["revision"], out["max_symbols"]) == ("theme-watchlist-v1", 1, 20)
    assert len(web.asked) == 18
    for row in out["rows"]:
        assert row["reasons"] == [] and row["status"] == "available"
        assert (row["price"], row["price_source"], row["price_basis"]) == (110.0, "yahoo_finance", "yahoo_regular_market_price")
        assert row["observed_at"] == "2026-12-29T16:00:05+00:00" and row["received_at"] >= row["observed_at"]
        assert (row["previous_close"], row["previous_close_date"]) == (100.0, "2026-12-28")
        assert row["change_pct"] == pytest.approx(10)
        assert row["daily_reference"]["average_volume_20d"] == 1000
        assert row["daily_reference"]["from_high_52w_pct"] == pytest.approx(-45)
        # Same minutes, exact ratio, and the 9,000-share early-close minutes never enter it.
        assert row["volume_pace"]["ratio"] == 1.5
        assert row["volume_pace"]["typical_sessions"] == ["2026-12-22", "2026-12-23", "2026-12-28"]
    json.dumps(out, allow_nan=False)


def test_one_failure_is_named_and_stays_alone():
    def change(data):
        data["TSM"]["1m"] = RuntimeError("https://provider.example/?token=secret")
        data["CCJ"]["1d"] = RuntimeError("down")
        data["MP"]["1m"]["chart"]["result"][0]["meta"]["currency"] = "CAD"
        data["CEG"]["1m"]["chart"]["result"][0]["meta"]["regularMarketTime"] -= 3600
        data["CRML"]["1m"]["chart"]["result"][0]["meta"]["symbol"] = "OTHER"
    out, _ = build(change)
    rows = {r["symbol"]: r for r in out["rows"]}
    assert len(rows) == 9 and "secret" not in json.dumps(out)
    for symbol, reason in (("TSM", "minute_source_unavailable"), ("CRML", "minute_source_unavailable"),
                           ("MP", "price_not_timed_in_this_session"), ("CEG", "price_not_timed_in_this_session")):
        row = rows[symbol]
        assert reason in row["reasons"] and row["status"] == "unavailable"
        assert (row["price"], row["change_pct"], row["observed_at"], row["price_source"]) == (None, None, None, "unavailable")
    ccj = rows["CCJ"]
    assert ccj["price"] == 110.0 and ccj["previous_close"] is None and ccj["change_pct"] is None
    assert ccj["reasons"] == ["daily_source_unavailable"] and ccj["daily_reference"] is None
    assert all(rows[s]["reasons"] == [] for s in ("AMAT", "ASML", "LRCX", "KLAC"))


def test_a_missing_minute_leaves_pace_null_with_a_reason():
    def change(data):
        data["KLAC"]["1m"]["chart"]["result"][0]["indicators"]["quote"][0]["close"][-20] = None
    row = next(r for r in build(change)[0]["rows"] if r["symbol"] == "KLAC")
    assert row["volume_pace"] is None and row["reasons"] == ["volume_minutes_incomplete"] and row["price"] == 110.0


def test_a_closed_market_builds_nothing_and_asks_for_nothing():
    for now in (NOW.replace(hour=16, minute=1), NOW.replace(day=25), NOW.replace(day=24, hour=13, minute=5)):
        out, web = build(now=now)
        assert out is None and web.asked == []


def test_the_cap_and_version_are_enforced():
    good = fetcher.load_watchlist()
    assert [s for t in good["themes"] for s in t["symbols"]] == NINE

    def bad(**change):
        document = copy.deepcopy(good)
        document.update(change)
        return document
    full = [chr(65 + i) * 3 for i in range(20)]
    assert fetcher.load_watchlist(bad(themes=[{"id": "x", "label": "X", "symbols": full}]))
    for document in (bad(themes=[{"id": "x", "label": "X", "symbols": full + ["ZZZ"]}]), bad(max_symbols=21),
                     bad(schema="theme-watchlist-v2"), bad(revision=0), bad(themes=[]),
                     bad(themes=[{"id": "x", "label": "X", "symbols": ["MP", "MP"]}]),
                     bad(themes=[{"id": "x", "label": "X", "symbols": ["../MP"]}]),
                     bad(themes=[{"id": "x", "label": "X", "symbols": ["MP"]}, {"id": "x", "label": "X", "symbols": ["CCJ"]}])):
        with pytest.raises(ValueError):
            fetcher.load_watchlist(document)
        with pytest.raises(ValueError):
            build(watchlist=document)


def test_the_overview_contract_is_separate_and_nothing_runs_this():
    universe = json.loads((ROOT / "market_data" / "overview" / "universe.json").read_text(encoding="utf-8"))
    assert not set(NINE) & {i["label"] for i in universe["instruments"]}
    users = [p for p in (ROOT / "market_data").rglob("*.py") if "theme_watchlist" in p.read_text(encoding="utf-8")]
    assert {p.parent.name for p in users} == {"theme_watchlist"}


def test_the_shared_fixture_is_current():
    assert json.loads(FIXTURE.read_text(encoding="utf-8")) == json.loads(json.dumps(build()[0]))


if __name__ == "__main__":  # python tests/test_theme_watchlist.py rewrites the fixture
    FIXTURE.write_text(json.dumps(build()[0], indent=1) + "\n", encoding="utf-8", newline="\n")
