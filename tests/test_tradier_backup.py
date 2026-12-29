"""Tradier backup: every unsupported value is blank, named and counted.

All responses here are synthetic. Classes follow the five review groups on
#487: usable values, open-interest skew, coverage, clocks, and failures.
"""
import copy
import csv
import hashlib
import json
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests

from market_data.live_market.config import WEEKLY_CHAIN_COLUMNS
from market_data.options_scanner.tradier import BudgetExhausted, RateLimited
from market_data.tradier_backup import __main__ as cli
from market_data.tradier_backup import snapshot as snap

NOW = datetime(2026, 12, 28, 17, 0, 5, tzinfo=timezone.utc)
TODAY = date(2026, 12, 28)


def ms(seconds_ago):
    return int((NOW - timedelta(seconds=seconds_ago)).timestamp() * 1000)


def contract(strike, kind, symbol="QQQ", day="2026-12-28", **changes):
    row = {"symbol": f"{symbol}{day[2:4]}{day[5:7]}{day[8:]}{kind[0].upper()}{round(strike * 1000):08d}",
           "underlying": symbol, "strike": strike, "option_type": kind, "expiration_date": day,
           "contract_size": 100, "bid": 1.0, "ask": 1.1, "last": 1.05, "volume": 10, "open_interest": 100,
           "bid_date": ms(2), "ask_date": ms(1), "trade_date": ms(30),
           "greeks": {"delta": 0.5, "gamma": 0.1, "theta": -1.0, "vega": 0.2, "mid_iv": 0.15,
                      "updated_at": "2026-12-28 15:59:06"}}
    row.update(changes)
    return row


def fresh_greeks(**changes):
    return {"delta": 0.5, "gamma": 0.1, "theta": -1.0, "vega": 0.2, "mid_iv": 0.15,
            "updated_at": "2026-12-28 16:59:30", **changes}


QUOTE = {"symbol": "QQQ", "bid": 674.9, "ask": 675.1, "last": 675.3,
         "bid_date": ms(3), "ask_date": ms(1), "trade_date": ms(1)}
CHAIN = [contract(675.0, "call", open_interest=300), contract(675.0, "put")]


def build(chain=CHAIN, quote=QUOTE, listed=None, symbol="QQQ", decided_at=NOW, quote_received_at=NOW):
    listed = {c["strike"] for c in chain} if listed is None else listed
    return snap.build_snapshot(
        symbol, trade_date=TODAY, expiration=snap.select_expiration(symbol, [TODAY], TODAY), listed=listed,
        chain=copy.deepcopy(chain), quote=dict(quote), listing_received_at=NOW - timedelta(seconds=2),
        chain_received_at=NOW - timedelta(seconds=1), quote_received_at=quote_received_at, decided_at=decided_at)


class SchemaTests(unittest.TestCase):
    def test_columns_extend_the_collectors_own_in_order(self):
        self.assertEqual(snap.COLUMNS[:len(WEEKLY_CHAIN_COLUMNS)], WEEKLY_CHAIN_COLUMNS)
        self.assertEqual(list(build()["rows"][0]), snap.COLUMNS)

    def test_fresh_complete_chain_is_ok_and_every_row_names_its_source(self):
        out = build()
        self.assertEqual((out["status"], out["reasons"], out["source"]), ("ok", [], "tradier"))
        self.assertEqual({(r["Source"], r["SnapshotId"]) for r in out["rows"]}, {("tradier", out["snapshot_id"])})
        self.assertEqual((out["rows"][0]["Mid"], out["underlying"]["price"]), (1.05, 675.0))


class UsableValueTests(unittest.TestCase):
    """Review item 1."""

    def test_fresh_stamps_with_null_prices_are_unusable(self):
        out = build([contract(675.0, k, bid=None, ask=None) for k in ("call", "put")])
        self.assertEqual((out["status"], out["reasons"]), ("unusable", ["no_usable_two_sided_quote"]))
        self.assertEqual((out["coverage"]["usable_bids"], out["coverage"]["usable_asks"]), (0, 0))
        self.assertEqual(out["coverage"]["bid_states"], {"missing": 2})

    def test_crossed_pair_has_no_sides_and_no_mid(self):
        out = build([contract(675.0, "call", bid=2.0, ask=1.1), contract(675.0, "put")])
        row = out["rows"][0]
        self.assertEqual((row["Bid"], row["Ask"], row["Mid"], row["BidState"]), (None, None, None, "crossed"))
        self.assertEqual(out["coverage"]["usable_pairs"], 1)

    def test_old_ask_with_fresh_bid_has_no_mid_and_is_kept_as_quiet(self):
        row = build([contract(675.0, "call", ask_date=ms(500)), contract(675.0, "put")])["rows"][0]
        self.assertEqual((row["Bid"], row["Ask"], row["Mid"]), (1.0, None, None))
        self.assertEqual((row["AskState"], row["QuietAsk"]), ("quiet", 1.1))
        self.assertIsNone(row["AskObservedAt"])
        self.assertTrue(row["QuietAskObservedAt"])

    def test_only_quiet_pairs_is_unusable(self):
        old = {"bid_date": ms(500), "ask_date": ms(500)}
        self.assertEqual(build([contract(675.0, k, **old) for k in ("call", "put")])["reasons"],
                         ["no_usable_two_sided_quote"])

    def test_zero_bid_is_real_and_zero_ask_is_no_offer(self):
        call, put = build([contract(675.0, "call", bid=0.0, ask=0.01), contract(675.0, "put", bid=0.0, ask=0.0)])["rows"]
        self.assertEqual((call["Bid"], call["Mid"], call["BidState"]), (0.0, 0.005, "ok"))
        self.assertEqual((put["Bid"], put["Ask"], put["Mid"], put["AskState"]), (0.0, None, None, "no_offer"))

    def test_locked_pair_is_usable(self):
        self.assertEqual(build([contract(675.0, "call", bid=1.1), contract(675.0, "put")])["rows"][0]["Mid"], 1.1)

    def test_impossible_prices_and_counts_are_blank(self):
        for bad in (-1, float("nan"), float("inf"), True, "1.0", 10 ** 400):
            with self.subTest(bad=str(bad)[:8]):
                row = build([contract(675.0, "call", bid=bad, last=bad, volume=bad, open_interest=bad),
                             contract(675.0, "put")])["rows"][0]
                self.assertEqual([row[k] for k in ("Bid", "Mid", "Last", "Volume", "OpenInterest")], [None] * 5)
                self.assertEqual(row["BidState"], "invalid")
        self.assertIsNone(build([contract(675.0, "call", volume=1.5), contract(675.0, "put")])["rows"][0]["Volume"])


class OpenInterestSkewTests(unittest.TestCase):
    """Review item 2."""

    def assertIncomplete(self, out, reason, unknown):
        skew = out["reference_oi_skew"]
        self.assertEqual(skew["status"], {"code": "incomplete", "reason": reason})
        self.assertEqual(set(skew["values"].values()), {None})
        self.assertEqual(skew["coverage"]["unknown_legs"], unknown)

    def test_known_legs_give_the_collectors_number(self):
        skew = build()["reference_oi_skew"]
        self.assertEqual((skew["status"]["code"], skew["values"]["imbalance_ratio"]), ("ok", 0.5))
        self.assertIsNone(skew["open_interest_observed_at"])

    def test_missing_put_interest_is_unknown_not_zero(self):
        out = build([contract(675.0, "call", open_interest=300), contract(675.0, "put", open_interest=None)])
        self.assertIncomplete(out, "unknown_open_interest_in_reference_band", ["675 put"])
        self.assertIsNone(out["rows"][1]["OpenInterest"])

    def test_absent_put_is_unknown_and_makes_the_snapshot_partial(self):
        out = build([contract(675.0, "call", open_interest=300)])
        self.assertIncomplete(out, "unknown_open_interest_in_reference_band", ["675 put"])
        self.assertEqual((out["status"], out["coverage"]["missing_contracts"]), ("partial", ["675 put"]))

    def test_reported_zero_is_evidence(self):
        out = build([contract(675.0, "call", open_interest=300), contract(675.0, "put", open_interest=0)])
        self.assertEqual(out["reference_oi_skew"]["values"]["imbalance_ratio"], 1.0)
        self.assertEqual(out["coverage"]["reported_zero_open_interest"], 1)

    def test_repeated_contract_is_counted_once_and_withholds_skew(self):
        out = build([*CHAIN, CHAIN[0]])
        self.assertIncomplete(out, "duplicate_contract_in_reference_band", [])
        self.assertEqual((out["status"], len(out["rows"]), out["coverage"]["repeated_contracts"]), ("partial", 2, 1))

    def test_two_different_answers_for_one_contract_are_both_withheld(self):
        out = build([*CHAIN, {**CHAIN[0], "open_interest": 999}])
        self.assertEqual([r["Type"] for r in out["rows"]], ["put"])
        self.assertEqual((out["coverage"]["conflicting_contracts"], out["coverage"]["missing_contracts"]), (1, ["675 call"]))

    def test_unknown_leg_outside_the_band_does_not_block(self):
        out = build([*CHAIN, contract(700.0, "call", open_interest=None), contract(700.0, "put")])
        self.assertEqual(out["reference_oi_skew"]["status"]["code"], "ok")

    def test_in_band_contracts_missing_from_the_listing_withhold_skew(self):
        chain = [*CHAIN, contract(676.0, "call", open_interest=0), contract(676.0, "put", open_interest=1000)]
        both = build(chain)["reference_oi_skew"]
        self.assertEqual((both["status"]["code"], round(both["values"]["imbalance_ratio"], 4)), ("ok", -0.5714))
        out = build(chain, listed={675.0})
        self.assertIncomplete(out, "chain_contract_not_listed_in_reference_band", [])
        self.assertEqual(out["reference_oi_skew"]["coverage"], {
            "band_legs": 4, "known_legs": 2, "unknown_legs": [], "disputed_legs": ["676 call", "676 put"]})
        self.assertEqual((out["status"], out["reasons"]), ("partial", ["chain_contracts_not_listed"]))

    def test_out_of_band_contracts_missing_from_the_listing_leave_skew_intact(self):
        out = build([*CHAIN, contract(700.0, "call", open_interest=0), contract(700.0, "put", open_interest=1000)],
                    listed={675.0})
        skew = out["reference_oi_skew"]
        self.assertEqual((skew["status"]["code"], skew["values"]["imbalance_ratio"]), ("ok", 0.5))
        self.assertEqual(skew["coverage"]["disputed_legs"], [])
        self.assertEqual(out["reasons"], ["chain_contracts_not_listed"])

    def test_disputed_and_unknown_legs_are_reported_apart(self):
        out = build([CHAIN[0], contract(676.0, "put")], listed={675.0})
        self.assertIncomplete(out, "chain_contract_not_listed_in_reference_band", ["675 put"])
        self.assertEqual(out["reference_oi_skew"]["coverage"]["disputed_legs"], ["676 put"])

    def test_unlisted_contract_with_two_answers_is_still_disputed(self):
        out = build([*CHAIN, contract(676.0, "put", open_interest=1), contract(676.0, "put", open_interest=2)], listed={675.0})
        self.assertIncomplete(out, "chain_contract_not_listed_in_reference_band", [])
        self.assertEqual(out["reference_oi_skew"]["coverage"]["disputed_legs"], ["676 put"])
        self.assertEqual(out["coverage"]["chain_contracts_not_listed"], 1)


class CoverageTests(unittest.TestCase):
    """Review item 3."""

    def test_same_day_symbols_never_fall_through_to_tomorrow(self):
        tomorrow = TODAY + timedelta(days=1)
        for symbol in ("QQQ", "SPY"):
            pick = snap.select_expiration(symbol, [tomorrow], TODAY)
            self.assertEqual((pick["selected"], pick["reason"]), (None, "same_day_expiration_not_listed"))
            self.assertEqual(pick["nearest_listed"], "2026-12-29")
        self.assertEqual(snap.select_expiration("SLV", [tomorrow], TODAY)["selected"], "2026-12-29")

    def test_listing_order_does_not_matter_and_past_dates_are_ignored(self):
        days = [TODAY + timedelta(days=n) for n in (7, 1, 0, -4)]
        for symbol in ("QQQ", "IBIT"):
            self.assertEqual(snap.select_expiration(symbol, days, TODAY)["selected"], "2026-12-28")

    def test_listing_merges_repeated_dates_and_drops_what_it_cannot_read(self):
        listing, dropped = snap.parse_listing([
            {"date": "2026-12-28", "strikes": {"strike": [675, 676.0]}},
            {"date": "2026-12-28", "strikes": {"strike": 677}, "contract_size": 100},
            {"date": "2026-12-28", "strikes": {"strike": [1]}, "contract_size": 10},
            {"date": "soon"}, None, {"date": "2026-12-29", "strikes": None}])
        self.assertEqual(listing, {TODAY: {675.0, 676.0, 677.0}, TODAY + timedelta(days=1): set()})
        self.assertEqual(dropped, 3)

    def test_window_follows_the_fresh_midpoint_not_a_stale_last(self):
        chain = [contract(k, t) for k in (675.0, 676.0) for t in ("call", "put")]
        self.assertEqual(len(build(chain, {**QUOTE, "last": 1.0, "trade_date": ms(9999)})["rows"]), 4)

    def test_windows_match_the_collector(self):
        listed = {float(k) for k in range(500, 900)}
        for symbol in ("QQQ", "SPY"):
            policy, chosen = snap.select_strikes(symbol, listed, 675.0)
            self.assertEqual((len(chosen), min(chosen), max(chosen)), (67, 642.0, 708.0), policy)
        half_dollars = {k / 2 for k in range(40, 160)}
        self.assertEqual(len(snap.select_strikes("SLV", half_dollars, 38.0)[1]), 67)

    def test_expected_excluded_and_missing_are_reported(self):
        coverage = build(CHAIN, listed={675.0, 676.0, 800.0})["coverage"]
        self.assertEqual((coverage["expected_contracts"], coverage["excluded_by_strike_policy"]), (4, 2))
        self.assertEqual(coverage["missing_contracts"], ["676 call", "676 put"])

    def test_wrong_contracts_are_rejected_by_reason(self):
        out = build([*CHAIN, contract(675.0, "call", underlying="SPY"), contract(675.0, "call", contract_size=10),
                     contract(675.0, "call", day="2026-12-29"), {**contract(675.0, "call"), "strike": 676.0},
                     {**contract(675.0, "call"), "strike": float("nan")}, "text"], listed={675.0})
        self.assertEqual(out["coverage"]["rejected_contracts"], {
            "wrong_underlying": 1, "non_standard_size": 1, "wrong_expiration": 1, "symbol_mismatch": 1, "malformed": 2})
        self.assertEqual((out["status"], len(out["rows"])), ("ok", 2))

    def test_chain_contract_missing_from_the_listing_is_a_named_gap(self):
        out = build([*CHAIN, contract(676.0, "call")], listed={675.0})
        self.assertEqual((out["reasons"], out["coverage"]["chain_contracts_not_listed"]), (["chain_contracts_not_listed"], 1))


class ClockTests(unittest.TestCase):
    """Review item 4."""

    def test_rows_carry_the_chain_time_and_age_until_the_decision(self):
        out = build()
        self.assertEqual(out["rows"][0]["BidReceivedAt"], out["times"]["chain_received_at"])
        self.assertNotEqual(out["times"]["chain_received_at"], out["times"]["underlying_received_at"])
        later = NOW + timedelta(seconds=130)
        late = build(quote={**QUOTE, "bid_date": ms(-129), "ask_date": ms(-129)}, decided_at=later, quote_received_at=later)
        self.assertEqual((late["underlying"]["price"], late["reasons"]), (675.0, ["no_usable_two_sided_quote"]))

    def test_last_trade_time_is_kept_and_an_unknown_one_stays_unknown(self):
        call, put = build([contract(675.0, "call"), contract(675.0, "put", trade_date=0)])["rows"]
        self.assertEqual(call["LastObservedAt"], (NOW - timedelta(seconds=30)).isoformat())
        self.assertEqual((put["Last"], put["LastObservedAt"], put["LastState"]), (1.05, None, "unstamped"))

    def test_unreadable_unstamped_and_future_times_never_crash_or_pass(self):
        for stamp, state in ((10 ** 30, "unstamped"), (10 ** 400, "unstamped"), (float("inf"), "unstamped"),
                             (-5, "unstamped"), (None, "unstamped"), ("x", "unstamped"), (ms(-600), "future")):
            with self.subTest(stamp=str(stamp)[:8]):
                row = build([contract(675.0, "call", bid_date=stamp), contract(675.0, "put")])["rows"][0]
                self.assertEqual((row["Bid"], row["Mid"], row["BidState"], row["Ask"]), (None, None, state, 1.1))

    def test_future_is_judged_at_the_chains_own_arrival(self):
        # Chain arrived 1 s before NOW. Five seconds past that is clock drift; six
        # is impossible, however long the run then waits for the spot.
        later = NOW + timedelta(seconds=60)
        wait = {"quote": {**QUOTE, "bid_date": ms(-60), "ask_date": ms(-60)}, "decided_at": later, "quote_received_at": later}
        stamped = lambda seconds: contract(675.0, "call", **dict.fromkeys(("bid_date", "ask_date", "trade_date"), ms(-seconds)))
        row = build([stamped(4), contract(675.0, "put")], **wait)["rows"][0]
        self.assertEqual((row["BidState"], row["LastState"], row["Mid"], row["Last"]), ("ok", "ok", 1.05, 1.05))
        row = build([stamped(5), contract(675.0, "put")], **wait)["rows"][0]
        self.assertEqual((row["BidState"], row["AskState"], row["LastState"]), ("future",) * 3)
        self.assertEqual([row[k] for k in ("Bid", "Ask", "Mid", "QuietBid", "QuietAsk", "Last", "LastObservedAt")], [None] * 7)

    def test_future_greeks_have_no_values_time_or_age(self):
        out = build([contract(675.0, k, greeks=fresh_greeks(updated_at="2026-12-28 17:00:20")) for k in ("call", "put")],
                    decided_at=NOW + timedelta(seconds=20))
        self.assertEqual([out["rows"][0][k] for k in (*snap.GREEKS, "GreeksObservedAt")], [None] * 6)
        self.assertEqual(out["coverage"]["greeks_states"], {"future": 2})
        self.assertIsNone(out["coverage"]["greeks_age_seconds"])

    def test_underlying_future_is_judged_at_its_own_arrival_and_named(self):
        future = {**QUOTE, **dict.fromkeys(("bid_date", "ask_date", "trade_date"), ms(-20))}
        spot = snap.select_underlying(future, NOW, NOW + timedelta(seconds=30))
        self.assertEqual((spot["price"], spot["reason"]), (None, "no_fresh_underlying_quote"))
        self.assertEqual(spot["stamp_states"], dict.fromkeys(("bid", "ask", "trade"), "future"))

    def test_a_clock_that_steps_back_does_not_loosen_the_check(self):
        self.assertEqual(snap._stamp_state(NOW, NOW, NOW - timedelta(seconds=60), 120), "future")

    def test_stale_greeks_are_blank_with_age_and_reason(self):
        out = build()
        self.assertEqual([out["rows"][0][k] for k in snap.GREEKS], [None] * 5)
        self.assertEqual(out["rows"][0]["GreeksObservedAt"], "2026-12-28T15:59:06+00:00")
        self.assertEqual(out["coverage"]["greeks_states"], {"stale": 2})
        self.assertEqual(out["coverage"]["greeks_age_seconds"], {"newest": 3659.0, "oldest": 3659.0})

    def test_each_greek_is_counted_on_its_own(self):
        only_iv = dict.fromkeys(("delta", "gamma", "theta", "vega"))
        out = build([contract(675.0, "call", greeks=fresh_greeks(**only_iv)),
                     contract(675.0, "put", greeks=fresh_greeks(delta=-7, vega=-1))])
        self.assertEqual(out["coverage"]["with_greeks"], {"IV": 2, "Delta": 0, "Gamma": 1, "Theta": 1, "Vega": 0})

    def test_uncomputed_zeroes_and_absent_greeks_are_named(self):
        zero = dict.fromkeys(("delta", "gamma", "theta", "vega", "mid_iv"), 0.0)
        call, put = build([contract(675.0, "call", greeks=fresh_greeks(**zero)), contract(675.0, "put", greeks=None)])["rows"]
        self.assertEqual((call["GreeksState"], call["Delta"], put["GreeksState"]), ("not_computed", None, "not_supplied"))

    def test_underlying_uses_the_older_side_then_only_a_fresh_trade(self):
        pick = lambda **changes: snap.select_underlying({**QUOTE, **changes}, NOW, NOW)
        self.assertEqual(pick()["observed_at"], (NOW - timedelta(seconds=3)).isoformat())
        self.assertEqual(pick(bid_date=ms(500))["basis"], "last_trade")
        self.assertEqual(pick(bid=676.0)["basis"], "last_trade")
        self.assertEqual(pick(bid_date=ms(500), trade_date=ms(500))["reason"], "no_fresh_underlying_quote")

    def test_no_fresh_spot_keeps_the_rows_but_is_unusable(self):
        out = build(quote={})
        self.assertEqual((out["reasons"], len(out["rows"])), (["no_fresh_underlying_quote"], 2))
        self.assertIsNone(out["rows"][0]["UnderlyingPrice"])
        self.assertEqual(out["reference_oi_skew"]["status"]["reason"], "no_fresh_underlying_quote")


class Provider:
    """A synthetic Tradier: one same-day expiration per symbol, plus faults."""

    def __init__(self, faults=None, days=("2026-12-29", "2026-12-28")):
        self.faults, self.days, self.calls = faults or {}, days, []
        self.available, self.reserve, self.budget_deadline = 100, 20, None
        self.clock = lambda: 0.0

    def request(self, method, path, *, params=None, data=None, attempts):
        symbol = (params or {}).get("symbol") or data["symbols"]
        kind = path.rsplit("/", 1)[-1]
        self.calls.append((symbol, kind))
        fault = self.faults.get((symbol, kind))
        if isinstance(fault, list):
            fault = fault.pop(0) if fault else None
        if isinstance(fault, Exception):
            raise fault
        if fault is not None:
            return fault
        if kind == "expirations":
            return {"expirations": {"expiration": [{"date": d, "strikes": {"strike": [675.0]}} for d in self.days]}}
        if kind == "chains":
            return {"options": {"option": [contract(675.0, t, symbol, params["expiration"]) for t in ("call", "put")]}}
        return {"quotes": {"quote": {**QUOTE, "symbol": symbol}}}


def http_error(status, text=""):
    response = requests.Response()
    response.status_code, response._content = status, text.encode()
    return requests.HTTPError(response=response)


class FailureTests(unittest.TestCase):
    """Review item 5."""

    def run_capture(self, faults=None, symbols=("QQQ", "SPY", "IBIT"), **kwargs):
        provider, saved = Provider(faults, **kwargs), []
        results = cli.capture(provider, list(symbols), saved.append, clock=lambda: NOW)
        self.assertEqual(saved, results)
        self.assertEqual({tuple(sorted(r)) for r in results}, {tuple(sorted(build()))})
        self.assertEqual({r["source"] for r in results}, {"tradier"})
        return provider, results

    def test_today_is_requested_whatever_the_listing_order(self):
        _, results = self.run_capture()
        self.assertEqual({(r["status"], r["expiration"]["selected"]) for r in results}, {("ok", "2026-12-28")})

    def test_missed_same_day_target_makes_no_chain_request(self):
        provider, results = self.run_capture(symbols=("QQQ", "SPY"), days=("2026-12-29",))
        self.assertEqual({(r["status"], *r["reasons"]) for r in results}, {("unusable", "same_day_expiration_not_listed")})
        self.assertEqual({kind for _, kind in provider.calls}, {"expirations"})

    def test_one_symbols_failure_costs_only_that_symbol(self):
        for fault, reason in ((http_error(404), "http_404"), ([], "malformed_response"),
                              ([RuntimeError("HTTP 502")] * 2, "server_error"),
                              ([requests.ConnectionError()] * 2, "transport_error")):
            with self.subTest(reason=reason):
                faults = {("SPY", "chains"): [["x"], ["x"]] if reason == "malformed_response" else fault}
                _, results = self.run_capture(faults)
                self.assertEqual([r["status"] for r in results], ["ok", "failed", "ok"])
                self.assertEqual(results[1]["reasons"], [reason])

    def test_a_transient_fault_gets_one_retry(self):
        provider, results = self.run_capture({("SPY", "chains"): [RuntimeError("HTTP 502")]})
        self.assertEqual([r["status"] for r in results], ["ok"] * 3)
        self.assertEqual(provider.calls.count(("SPY", "chains")), 2)

    def test_shared_limit_or_login_stops_the_run_without_retrying(self):
        for fault, reason in ((RateLimited("429"), "shared_rate_limit_exhausted"),
                              (http_error(400, "Quota Violation: Expires 1799200800000"), "shared_rate_limit_exhausted"),
                              (http_error(401), "credentials_rejected"), (BudgetExhausted(), "run_deadline_reached")):
            with self.subTest(fault=repr(fault)):
                provider, results = self.run_capture({("SPY", "chains"): fault})
                self.assertEqual([(r["status"], r["reasons"]) for r in results],
                                 [("ok", []), ("failed", [reason]), ("skipped", [reason])])
                self.assertEqual(provider.calls[-1], ("SPY", "chains"))

    def test_an_ordinary_bad_request_does_not_stop_the_run(self):
        self.assertEqual([r["status"] for r in self.run_capture({("SPY", "chains"): http_error(400, "Invalid symbol")})[1]],
                         ["ok", "failed", "ok"])

    def test_waiting_for_the_spot_cannot_make_an_impossible_chain_usable(self):
        at = lambda second: datetime(2026, 12, 28, 17, 0, second, tzinfo=timezone.utc)
        stamp = int(at(20).timestamp() * 1000)
        chain = [contract(675.0, k, bid_date=stamp, ask_date=stamp, trade_date=stamp,
                          greeks=fresh_greeks(updated_at="2026-12-28 17:00:20")) for k in ("call", "put")]
        spot = {**QUOTE, "bid_date": stamp, "ask_date": stamp}
        provider = Provider({("QQQ", "chains"): {"options": {"option": chain}}, ("QQQ", "quotes"): {"quotes": {"quote": spot}}})
        # Run start, listing, chain, spot, decision.
        times = iter([at(4), at(4), at(5), at(25), at(25)])
        out, = cli.capture(provider, ["QQQ"], lambda r: None, clock=lambda: next(times))
        self.assertEqual((out["times"]["chain_received_at"], out["times"]["decided_at"]), (at(5).isoformat(), at(25).isoformat()))
        self.assertEqual((out["status"], out["reasons"]), ("unusable", ["no_usable_two_sided_quote"]))
        for row in out["rows"]:
            self.assertEqual([row[k] for k in ("BidState", "AskState", "LastState", "GreeksState")], ["future"] * 4)
            self.assertEqual([row[k] for k in ("Bid", "Ask", "Mid", "Last", "LastObservedAt", "Delta")], [None] * 6)

    def test_empty_sections_are_gaps_not_crashes(self):
        _, results = self.run_capture({("QQQ", "expirations"): {"expirations": None}, ("SPY", "chains"): {"options": "null"},
                                       ("IBIT", "quotes"): {"quotes": {"unmatched_symbols": {}}}})
        self.assertEqual([r["reasons"][0] for r in results],
                         ["no_listed_expiration", "no_contracts", "no_fresh_underlying_quote"])

    def test_files_link_rows_to_metadata_under_a_tradier_name(self):
        with tempfile.TemporaryDirectory() as folder:
            cli.capture(Provider({("SPY", "chains"): http_error(500)}), ["QQQ", "SPY"],
                        lambda r: cli.save_local(Path(folder), r), clock=lambda: NOW)
            files = sorted(p.relative_to(folder).as_posix() for p in Path(folder).rglob("*.*"))
            self.assertEqual([f.split("/")[1] + Path(f).suffix for f in files], ["QQQ.csv", "QQQ.json", "SPY.json"])
            self.assertTrue(all(f.startswith("tradier-backup/") and "/tradier-" in f for f in files))
            meta = json.loads((Path(folder) / files[1]).read_text(encoding="utf-8"))
            body = (Path(folder) / files[0]).read_bytes()
            self.assertEqual(meta["rows_file"]["sha256"], hashlib.sha256(body).hexdigest())
            rows = list(csv.DictReader(body.decode("utf-8").splitlines()))
            self.assertEqual({(r["Source"], r["SnapshotId"]) for r in rows}, {("tradier", meta["snapshot_id"])})
            self.assertIsNone(json.loads((Path(folder) / files[2]).read_text(encoding="utf-8"))["rows_file"])

    def test_no_storage_client_is_reachable_from_this_package(self):
        for path in Path(cli.__file__).parent.glob("*.py"):
            source = path.read_text(encoding="utf-8")
            self.assertNotIn("boto3", source)
            self.assertNotIn("put_object", source)


if __name__ == "__main__":
    unittest.main()
