import json
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from inflation_adapter import import_receipts, ingest, latest, open_store

ROOT = Path(__file__).resolve().parent
CPI = "https://www.bls.gov/news.release/archives/cpi_11102026.htm"
BEA = "https://www.bea.gov/news/2026/personal-income-and-outlays-october-2026"
MANIFESTS = [ROOT / n for n in ("acquisition.json", "rss-acquisition.json", "sep-acquisition.json")]


class InflationTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "inflation.sqlite"
        self.db = open_store(self.path)
        self.addCleanup(self.db.close)

    def test_failed_fetch_delayed_success_and_retry_after_restart(self):
        raw = (ROOT / "oct-cpi.html").read_bytes()
        def unavailable(url):
            raise TimeoutError()
        with self.assertRaises(TimeoutError):
            ingest(self.db, CPI, unavailable)
        self.assertEqual(latest(self.db), {})
        clock = iter([datetime(2026, 12, d, 19, 5, tzinfo=timezone.utc) for d in (7, 8)])
        ingest(self.db, CPI, lambda url: raw, lambda: next(clock))
        first = latest(self.db)["CPI-U"]
        self.assertEqual(first["reference_period"], "2026-10")
        self.assertEqual(first["publication_precision"], "minute")
        self.assertEqual(first["official_published_at"], "2026-11-10T13:30:00.000000Z")
        self.assertEqual(first["first_received_at"], "2026-12-07T19:05:00.000000Z")
        for key, expected in [("headline", 0.4), ("core", 0.3)]:
            self.assertEqual(first["metrics"][key]["year_over_year"], {"status":"not_published","value":None})
            self.assertEqual(first["metrics"][key]["month_over_month"]["value"], expected)
        with closing(open_store(self.path)) as reopened:
            ingest(reopened, CPI, lambda url: raw, lambda: next(clock))
            self.assertEqual(latest(reopened)["CPI-U"], first)

    def test_same_url_new_version_and_previous_version_retry(self):
        raw = (ROOT / "oct-pce.html").read_bytes()
        revised = raw.replace(b'October increased 3.8 percent', b'October increased 3.9 percent')
        clock = iter([datetime(2026,12,d,tzinfo=timezone.utc) for d in (7,8,9)])
        for data in (raw, revised, raw):
            ingest(self.db, BEA, lambda url: data, lambda: next(clock))
        item = latest(self.db)["PCE price index"]
        self.assertEqual(item["metrics"]["headline"]["year_over_year"]["value"], 3.9)
        self.assertEqual(item["first_received_at"], "2026-12-08T00:00:00.000000Z")
        self.assertEqual(self.db.execute("SELECT count(*) FROM inflation_versions").fetchone()[0], 2)

    def test_actual_receipts_replay_alias_and_out_of_order_periods(self):
        import_receipts(self.db, [MANIFESTS[0], MANIFESTS[1]])
        result = latest(self.db)
        import_receipts(self.db, MANIFESTS)
        self.assertEqual(result, latest(self.db))
        self.assertEqual(self.db.execute("SELECT count(*) FROM inflation_versions").fetchone()[0], 4)
        pce = result["PCE price index"]
        self.assertEqual(pce["official_published_at"], "2026-11-25T13:30:00.000000Z")
        self.assertEqual(pce["first_received_at"], "2026-12-07T00:56:19.724893Z")
        self.assertEqual(pce["metrics"]["core"]["year_over_year"]["value"], 3.3)
        self.assertEqual(result["CPI-U"]["first_received_at"], "2026-12-07T00:56:15.684535Z")
        sep = self.db.execute("SELECT result FROM inflation_versions WHERE source_url LIKE '%10142026.htm'").fetchone()
        self.assertEqual(json.loads(sep[0])["official_published_at"], "2026-10-14T12:30:00.000000Z")

    def test_unrecognized_release_keeps_last_good(self):
        import_receipts(self.db, MANIFESTS)
        before = latest(self.db)
        with self.assertRaises(ValueError):
            ingest(self.db, CPI, lambda url: b"unparseable response")
        self.assertEqual(before, latest(self.db))
        self.assertEqual(self.db.execute("SELECT count(*) FROM inflation_versions WHERE result IS NULL").fetchone()[0], 1)
