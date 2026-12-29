"""Tradier backup mapping: every unsupported value is blank and counted."""
import copy
import unittest
from datetime import date, datetime, timedelta, timezone

from market_data.live_market.config import WEEKLY_CHAIN_COLUMNS
from market_data.tradier_backup import __main__ as cli
from market_data.tradier_backup.snapshot import COLUMNS, build_snapshot, select_underlying

NOW = datetime(2026, 12, 28, 17, 0, 5, tzinfo=timezone.utc)
ms = lambda seconds_ago: int((NOW - timedelta(seconds=seconds_ago)).timestamp() * 1000)


def contract(strike, kind, **changes):
    row = {"symbol": f"QQQ261228{kind[0].upper()}{int(strike * 1000):08d}", "underlying": "QQQ",
           "strike": strike, "option_type": kind, "expiration_date": "2026-12-28", "contract_size": 100,
           "bid": 1.0, "ask": 1.1, "last": 1.05, "volume": 10, "open_interest": 100,
           "bid_date": ms(2), "ask_date": ms(1),
           "greeks": {"delta": 0.5, "gamma": 0.1, "theta": -1.0, "vega": 0.2, "mid_iv": 0.15,
                      "updated_at": "2026-12-28 15:59:06"}}
    row.update(changes)
    return row


QUOTE = {"symbol": "QQQ", "bid": 674.9, "ask": 675.1, "last": 675.3,
         "bid_date": ms(3), "ask_date": ms(1), "trade_date": ms(1)}
CHAIN = [contract(675.0, "call", open_interest=300), contract(675.0, "put")]


def build(chain=CHAIN, quote=QUOTE, **kwargs):
    return build_snapshot("QQQ", "2026-12-28", copy.deepcopy(chain), dict(quote),
                          received_at=NOW, trade_date=date(2026, 12, 28), **kwargs)


class SnapshotTests(unittest.TestCase):
    def test_columns_extend_the_collectors_own_in_order(self):
        self.assertEqual(COLUMNS[:len(WEEKLY_CHAIN_COLUMNS)], WEEKLY_CHAIN_COLUMNS)
        self.assertEqual(list(build()["rows"][0]), COLUMNS)

    def test_fresh_chain_is_ok_and_names_its_source(self):
        snap = build()
        self.assertEqual((snap["status"], snap["source"], snap["reasons"]), ("ok", "tradier", []))
        self.assertEqual(snap["rows"][0]["Mid"], 1.05)
        self.assertEqual(snap["underlying"]["price"], 675.0)
        self.assertEqual(snap["reference_oi_skew"]["values"]["imbalance_ratio"], 0.5)

    def test_hour_old_greeks_are_blank_with_their_time_kept(self):
        snap = build()
        for column in ("IV", "Delta", "Gamma", "Theta", "Vega"):
            self.assertIsNone(snap["rows"][0][column])
        self.assertEqual(snap["rows"][0]["GreeksObservedAt"], "2026-12-28T15:59:06+00:00")
        self.assertTrue(snap["coverage"]["greeks_withheld"])
        self.assertGreater(snap["coverage"]["greeks_age_seconds"], 3600)

    def test_current_greeks_pass_but_uncomputed_zeroes_do_not(self):
        chain = copy.deepcopy(CHAIN)
        for c in chain:
            c["greeks"]["updated_at"] = "2026-12-28 16:59:30"
        chain[1]["greeks"].update(mid_iv=0.0, delta=0.0)
        call, put = build(chain)["rows"]
        self.assertEqual((call["Delta"], call["IV"]), (0.5, 0.15))
        self.assertIsNone(put["Delta"])

    def test_missing_open_interest_is_not_zero(self):
        chain = [contract(675.0, "call", open_interest=None), contract(675.0, "put", open_interest=0)]
        call, put = build(chain)["rows"]
        self.assertIsNone(call["OpenInterest"])
        self.assertEqual(put["OpenInterest"], 0)

    def test_unstamped_or_future_side_is_blank_and_has_no_mid(self):
        for stamp in (0, None, ms(-600)):
            with self.subTest(stamp=stamp):
                row = build([contract(675.0, "call", bid_date=stamp)])["rows"][0]
                self.assertIsNone(row["Bid"])
                self.assertIsNone(row["BidReceivedAt"])
                self.assertIsNone(row["Mid"])
                self.assertEqual(row["Ask"], 1.1)

    def test_real_zero_bid_survives(self):
        row = build([contract(690.0, "call", bid=0.0, ask=0.01)])["rows"][0]
        self.assertEqual((row["Bid"], row["Mid"]), (0.0, 0.005))

    def test_quiet_contract_keeps_price_and_is_counted(self):
        snap = build([CHAIN[0], contract(690.0, "call", bid_date=ms(900), ask_date=ms(900))])
        self.assertEqual(snap["status"], "ok")
        self.assertEqual(snap["rows"][1]["Bid"], 1.0)
        self.assertEqual(snap["coverage"]["sides_older_than_limit"], 2)

    def test_frozen_feed_is_unusable_even_though_the_response_is_new(self):
        old = {k: ms(600) for k in ("bid_date", "ask_date")}
        snap = build([contract(675.0, "call", **old)], {**QUOTE, **old, "trade_date": ms(600)})
        self.assertEqual(snap["status"], "unusable")
        self.assertEqual(snap["reasons"], ["no_fresh_underlying_quote", "no_fresh_option_quote"])
        self.assertIsNone(snap["reference_oi_skew"])
        self.assertIsNone(snap["rows"][0]["UnderlyingPrice"])

    def test_wrong_or_adjusted_contracts_are_rejected(self):
        chain = [*CHAIN, contract(675.0, "call", underlying="SPY"), contract(675.0, "call", contract_size=10),
                 contract(675.0, "call", expiration_date="2026-12-29")]
        coverage = build(chain)["coverage"]
        self.assertEqual((coverage["rows"], coverage["rejected_contracts"]), (2, 3))

    def test_empty_chain_is_unusable(self):
        self.assertEqual(build([])["reasons"], ["no_contracts"])

    def test_strike_window_is_centred_on_the_fresh_price(self):
        self.assertEqual(len(build([*CHAIN, contract(720.0, "call")], strike_window=33)["rows"]), 2)


class UnderlyingTests(unittest.TestCase):
    def test_midpoint_takes_the_older_side_time(self):
        self.assertEqual(select_underlying(QUOTE, NOW)["observed_at"], "2026-12-28T17:00:02+00:00")

    def test_stale_side_falls_back_to_a_fresh_trade_only(self):
        quote = {**QUOTE, "bid_date": ms(500)}
        self.assertEqual(select_underlying(quote, NOW)["basis"], "last_trade")
        self.assertIsNone(select_underlying({**quote, "trade_date": ms(500)}, NOW)["price"])

    def test_crossed_quote_is_not_a_midpoint(self):
        self.assertEqual(select_underlying({**QUOTE, "bid": 676.0}, NOW)["basis"], "last_trade")


class CaptureTests(unittest.TestCase):
    class Client:
        def __init__(self):
            self.paths = []

        def quotes(self, symbols):
            return {s: {**QUOTE, "symbol": s} for s in symbols}

        def expirations(self, symbol):
            return ["2026-12-24", "2026-12-28", "2026-12-29"] if symbol == "QQQ" else []

        def request(self, method, path, params):
            self.paths.append((method, path, params["expiration"], params["greeks"]))
            return {"options": {"option": CHAIN}}

    def test_nearest_live_expiration_and_a_named_gap(self):
        client = self.Client()
        qqq, dram = cli.capture(client, ["QQQ", "DRAM"], clock=lambda: NOW)
        self.assertEqual(client.paths, [("GET", "/markets/options/chains", "2026-12-28", "true")])
        self.assertEqual(qqq["status"], "ok")
        self.assertEqual(dram["reasons"], ["no_listed_expiration"])

    def test_no_storage_client_is_reachable_from_this_package(self):
        from pathlib import Path
        for path in Path(cli.__file__).parent.glob("*.py"):
            source = path.read_text(encoding="utf-8")
            self.assertNotIn("boto3", source)
            self.assertNotIn("put_object", source)


if __name__ == "__main__":
    unittest.main()
