"""Fictional wire frames only. No socket or account required."""
import json
import unittest
from unittest.mock import Mock, patch

from market_data.live_market.feed import DXLinkFeed
from market_data.live_market.quote_clock_diagnostic import _LIMIT


class QuoteClockTest(unittest.TestCase):
    def setUp(self):
        self.feed = DXLinkFeed("", "")

    def frame(self, kind, channel=1, **kwargs):
        self.feed._on_message(None, json.dumps(dict(type=kind, channel=channel, **kwargs)))

    def config(self, names, fmt="FULL"):
        self.frame("FEED_CONFIG", dataFormat=fmt, eventFields={"Quote": names})

    def diag(self):
        return self.feed.get_health()["quote_clock_diagnostic"]

    def test_full_missing_and_invalid_values_stay_distinct(self):
        self.config(["eventSymbol", "bidTime", "askTime", "PRIVATE"])
        event = dict(eventType="Quote", eventSymbol="FICTION", bidPrice=123.45, askPrice=125)
        cases = [{}, {"bidTime": None}, {"bidTime": 0}, {"bidTime": "0"},
                 {"bidTime": "bad"}, {"bidTime": False}, {"bidTime": -1},
                 {"bidTime": 1800000000000}, {"bidTime": "1800000000000"}]
        with patch("market_data.live_market.feed.log") as log:
            self.frame("FEED_DATA", data=[dict(event, askTime=None, **x) for x in cases])
            self.assertFalse(log.mock_calls)
        d = self.diag()
        self.assertEqual(d["bidTime"], dict(absent=1, null=1, zero=2, malformed=3, valid=2))
        self.assertEqual(d["askTime"]["null"], len(cases))
        for private in ("PRIVATE", "FICTION", "123.45", "1800000000000"):
            self.assertNotIn(private, json.dumps(d))
        self.assertEqual(self.feed.get_state()["FICTION"]["bid"], 123.45)
        self.assertIsNone(self.feed.get_state()["FICTION"]["ask_observed_at"])

    def test_compact_positions_and_multiple_batches_diagnostic_only(self):
        self.config(["askTime", "eventSymbol", "bidTime"], "COMPACT")
        self.frame("FEED_DATA", data=["Trade", [1], "Quote", [0, "A", None, 1800000000000,
                                                               "B", "bad"], "Quote", [None, "C", 0]])
        d = self.diag()
        self.assertEqual(d["bidTime"], dict(absent=0, null=1, zero=1, malformed=1, valid=0))
        self.assertEqual(d["askTime"], dict(absent=0, null=1, zero=1, malformed=0, valid=1))
        self.assertEqual(self.feed.get_state(), {})

    def test_renegotiation_channel_isolation_and_reset(self):
        self.config(["eventSymbol"], "COMPACT")
        self.frame("FEED_DATA", data=["Quote", ["A", "B"]])
        self.config(["eventSymbol"], "COMPACT")
        self.frame("FEED_CONFIG", channel=3, eventFields={"Quote": ["bidTime"]})
        self.frame("FEED_DATA", channel=3, data=["Quote", ["A"]])
        self.assertEqual(self.diag()["bidTime"]["absent"], 2)
        self.config(["bidTime"], "COMPACT")
        self.assertEqual(self.diag()["bidTime"]["absent"], 0)
        self.feed._on_open(Mock())
        self.assertIsNone(self.diag()["quote_fields"])

    def test_unmapped_is_not_absent(self):
        self.frame("FEED_DATA", data=["Quote", [123]])
        self.assertEqual(self.diag()["unmapped_compact_batches"], 1)
        self.config(["bidTime", "bidTime"], "COMPACT")
        self.frame("FEED_DATA", data=["Quote", [123, 456]])
        self.assertIsNone(self.diag()["quote_fields"])
        self.config(["bidTime", "askTime"], "COMPACT")
        self.frame("FEED_DATA", data=["Quote", [123], "Quote"])
        self.assertEqual(self.diag()["unmapped_compact_batches"], 2)
        self.assertEqual(sum(self.diag()["askTime"].values()), 0)

    def test_bounded_no_per_event_logging_or_mutable_health_reference(self):
        self.feed._quote_clock.bid["absent"] = _LIMIT-1
        old = self.diag()
        with patch("market_data.live_market.feed.log") as log:
            self.frame("FEED_DATA", data=[dict(eventType="Quote", eventSymbol="X")]*10000)
            self.assertFalse(log.mock_calls)
        self.assertEqual(self.diag()["bidTime"]["absent"], _LIMIT)
        self.assertEqual(old["askTime"]["absent"], 0)
        self.assertEqual(self.diag()["askTime"]["absent"], 10000)
