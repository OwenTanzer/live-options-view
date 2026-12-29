"""Ex-dividend context on the bond ETF rows (#492 gap 4). Offline: no provider calls."""
import copy
import json
import sys
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import market_data.live_market as entry
from market_data.live_market import dividends as d
from market_data.live_market import prices as p

UTC = timezone.utc
BARS = json.loads((Path(__file__).parent / "fixtures" / "bond_etf_distribution_v1.json").read_text())["bars"]
EX_DATE = datetime(2026, 12, 18, 16, 0, tzinfo=UTC)          # 11:00 ET
FIELDS = ("ex_dividend_today", "last_ex_dividend_date", "last_dividend_amount", "dividend_reason")


def up_to(day):
    return lambda symbol: [bar for bar in BARS[symbol] if bar["date"] <= day]


def row(value=100.0, date="2026-12-17", **over):
    return {"price": 99.8, "source": "dxlink", "price_basis": "last_trade", "adjustment_basis": "unknown",
            "reference": {"value": value, "observation_date": date, "adjustment_basis": "unknown"}, **over}


class DividendContext(unittest.TestCase):
    def setUp(self):
        d._STATE.update(attempted=None, worker=None, history={})
        self.addCleanup(d._STATE.update, attempted=None, worker=None, history={})

    def attach(self, prices, now=EX_DATE, fetch=None):
        """Attach once to start the read, wait for it, and attach again as the next cycle would."""
        d.attach(prices, now, fetch or up_to(now.date().isoformat()))
        d._STATE["worker"].join(5)
        d.attach(prices, now, fetch or up_to(now.date().isoformat()))
        return prices

    def test_the_known_distribution_date(self):
        prices = self.attach({label: row() for label in d.LABELS})
        amounts = {"HYG": 0.421, "LQD": 0.461, "IEF": 0.334, "TLT": 0.326}
        for label, amount in amounts.items():
            got = prices[label]
            self.assertEqual([got[k] for k in FIELDS], [True, "2026-12-18", amount, None])
            self.assertEqual((got["price"], got["reference"]["value"]), (99.8, 100.0), "prices are never changed")
            self.assertEqual((got["dividend_source"], got["dividend_checked_at"]), ("yfinance", EX_DATE.isoformat()))

    def test_the_days_around_it(self):
        before = self.attach({"HYG": row()}, EX_DATE - timedelta(days=1))["HYG"]
        self.assertEqual([before[k] for k in FIELDS], [False, "2026-12-01", 0.395, None])
        d._STATE.update(attempted=None, history={})
        after = self.attach({"HYG": row()}, EX_DATE + timedelta(days=3))["HYG"]
        self.assertEqual([after[k] for k in FIELDS], [False, "2026-12-18", 0.421, None])

    def test_before_todays_bar_the_answer_is_unknown_not_false(self):
        got = self.attach({"HYG": row()}, fetch=up_to("2026-12-17"))["HYG"]
        self.assertEqual([got[k] for k in FIELDS], [None, "2026-12-01", 0.395, "no_daily_bar_for_today_yet"])

    def test_the_day_is_the_exchange_day(self):
        late = datetime(2026, 12, 19, 1, 0, tzinfo=UTC)      # still Dec 18, 20:00 ET
        self.assertIs(self.attach({"HYG": row()}, late, up_to("2026-12-18"))["HYG"]["ex_dividend_today"], True)

    def test_unadjusted_is_claimed_only_when_the_previous_close_matches(self):
        match = self.attach({"HYG": row()})["HYG"]
        self.assertEqual((match["adjustment_basis"], match["reference"]["adjustment_basis"]), ("unadjusted", "unadjusted"))
        self.assertEqual(match["adjustment_basis_evidence"], "previous_close_equals_yahoo_unadjusted_close")
        for other in (row(value=round(100 - 0.421, 2)),        # what an adjusted close would be
                      row(date="2026-12-14"), row(date=None), row(price_basis="bid_ask_midpoint"),
                      row(source="last-known"), {**row(), "reference": None}):
            got = self.attach({"HYG": other})["HYG"]
            self.assertEqual(got["adjustment_basis"], "unknown")
            self.assertNotIn("adjustment_basis_evidence", got)
            self.assertIs(got["ex_dividend_today"], True)

    def test_a_failed_read_leaves_prices_and_says_why(self):
        def broken(symbol):
            if symbol == "HYG":
                raise RuntimeError("https://provider.example/?crumb=secret")
            return up_to("2026-12-18")(symbol)
        with self.assertLogs(d.log, "WARNING") as logs:
            prices = self.attach({"HYG": row(), "TLT": row(), "QQQ": {"price": 1}}, fetch=broken)
        self.assertNotIn("secret", " ".join(logs.output))
        self.assertEqual([prices["HYG"][k] for k in FIELDS], [None, None, None, "dividend_history_not_read_yet"])
        self.assertIs(prices["TLT"]["ex_dividend_today"], True)
        self.assertEqual(prices["QQQ"], {"price": 1}, "no other row is touched")

    def test_old_history_is_not_used(self):
        self.attach({"HYG": row()})
        with patch.object(d, "_refresh"):
            got = {"HYG": row()}
            d.attach(got, EX_DATE + timedelta(hours=37))
        self.assertEqual([got["HYG"][k] for k in FIELDS], [None, None, None, "dividend_history_out_of_date"])

    def test_the_price_loop_never_waits_and_reads_once_an_hour(self):
        release, calls = threading.Event(), []

        def slow(symbol):
            calls.append(symbol)
            release.wait(5)
            return up_to("2026-12-18")(symbol)
        prices = {"HYG": row()}
        for second in range(0, 60, 10):
            d.attach(prices, EX_DATE + timedelta(seconds=second), slow)
        self.assertEqual(prices["HYG"]["dividend_reason"], "dividend_history_not_read_yet")
        release.set()
        d._STATE["worker"].join(5)
        d.attach(prices, EX_DATE + timedelta(minutes=59), slow)
        self.assertEqual(calls, list(d.LABELS))
        d.attach(prices, EX_DATE + timedelta(minutes=61), slow)
        d._STATE["worker"].join(5)
        self.assertEqual(calls, list(d.LABELS) * 2)


class PublishedStrip(unittest.TestCase):
    """The switch, through the real publisher."""

    def setUp(self):
        old = copy.deepcopy(p._last_prices)
        p._last_prices.clear()
        self.addCleanup(lambda: (p._last_prices.clear(), p._last_prices.update(old)))
        d._STATE.update(attempted=None, worker=None, history={})
        self.addCleanup(d._STATE.update, attempted=None, worker=None, history={})

    def publish(self, on, **patches):
        saved = {}
        now = EX_DATE.isoformat()
        raw = {"last": 99.8, "last_ts": now, "last_observed_at": now, "prev_close": 100.0, "prev_close_date": "2026-12-17"}

        class Feed:
            get_state = staticmethod(lambda: {"HYG": raw})
            get_health = staticmethod(lambda: {"last_feed_event_time": EX_DATE})

        class Sink:
            put_object = staticmethod(lambda **kw: saved.update(json.loads(kw["Body"])))
        with patch.object(p, "DIVIDEND_CONTEXT", on), patch.object(entry, "fetch_yf_prices_bounded", return_value={}), \
                patch.object(d, "fetch_history", patches.get("fetch", up_to("2026-12-18"))):
            p.push_prices(Sink, Feed, entry.Counters(), now_utc=EX_DATE)
            if d._STATE["worker"]:
                d._STATE["worker"].join(5)
        return saved["prices"]["HYG"]

    def test_off_by_default_and_the_row_is_unchanged(self):
        self.assertFalse(p.DIVIDEND_CONTEXT)
        off = self.publish(False)
        self.assertFalse([key for key in off if "dividend" in key])
        self.assertIsNone(d._STATE["worker"])

    def test_on_adds_the_fields_and_moves_nothing_else(self):
        off = self.publish(False)
        self.publish(True)
        on = self.publish(True)
        self.assertEqual([on[k] for k in FIELDS], [True, "2026-12-18", 0.421, None])
        added = {"dividend_source", "dividend_checked_at", "adjustment_basis_evidence", *FIELDS}
        self.assertEqual({k for k in on if k not in off}, added)
        self.assertEqual({k for k in off if on[k] != off[k]}, {"adjustment_basis", "reference"})
        self.assertEqual({k for k in off["reference"] if on["reference"][k] != off["reference"][k]}, {"adjustment_basis"})

    def test_a_fault_in_the_context_still_publishes_prices(self):
        with patch.object(d, "attach", side_effect=ValueError("x")), self.assertLogs(p.log, "WARNING"):
            self.assertEqual(self.publish(True)["price"], 99.8)


if __name__ == "__main__":
    unittest.main()
