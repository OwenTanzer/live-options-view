import json
import sqlite3
import unittest
from datetime import datetime, timezone
from urllib.parse import urlsplit, parse_qs
from unittest.mock import Mock

from fred_adapter import SERIES, context, observe

DAY = "2026-12-03"
FIRST = datetime(2026,12,7,tzinfo=timezone.utc)


def synthetic(value, day=DAY):
    return json.dumps({"units":"lin", "observations":[{"date":day,"value":value}]}).encode()


class FredTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)

    def test_scoped_requests_and_independent_receipts(self):
        read = Mock(side_effect=[synthetic("3.75"), synthetic("4.00"), synthetic("3.90")])
        rows = context(self.db, DAY, "test-only", read, lambda: FIRST)
        for series, call in zip(SERIES, read.call_args_list):
            params = parse_qs(urlsplit(call.args[0]).query)
            self.assertEqual([params[k][0] for k in ("series_id","observation_start","observation_end")],
                             [series,DAY,DAY])
            self.assertIsNone(rows[series]["published_at"])
        self.assertNotIn("test-only", json.dumps(rows))
        self.assertEqual(rows["IORB"]["percent"], 3.9)

    def test_retry_and_changed_value(self):
        def run(value, day):
            return observe(self.db,"IORB",DAY,"test-only",lambda url: synthetic(value),
                           lambda: FIRST.replace(day=day))
        self.assertEqual(run("3.90",7),run("3.90",8))
        self.assertNotEqual(run("3.95",8)["first_received_at"],run("3.90",9)["first_received_at"])

    def test_missing_invalid_date_and_units(self):
        for raw in (synthetic("."), b'{"units":"lin","observations":[]}'):
            row=observe(self.db,"IORB",DAY,"test-only",lambda url:raw,lambda:FIRST)
            self.assertIsNone(row["percent"])
        for raw in (synthetic("NaN"), synthetic("3.90","2026-12-04"),synthetic("3").replace(b"lin",b"pch")):
            with self.assertRaises(ValueError):
                observe(self.db,"IORB",DAY,"test-only",lambda url:raw)
        with self.assertRaises(ValueError):
            context(self.db,DAY,"test-only",Mock(side_effect=[synthetic("5"),synthetic("4"),synthetic("3")]))
