import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock

from jobs_adapter import ARCHIVE, BASE, JobsStore

PATH = "/news.release/archives/empsit_12042026.htm"
URL = BASE + PATH
INDEX = f'<a href="{PATH}">November</a><a href="/news.release/archives/empsit_11062026.htm">October</a>'.encode()
# Small offline examples of the dated BLS narrative grammar.
RAW = b"""<pre>embargoed until USDL-26-1747 8:30 a.m. (ET) Friday, December 4, 2026
THE EMPLOYMENT SITUATION - NOVEMBER 2026 Total nonfarm payroll employment was essentially
unchanged in November (-6,000), and the unemployment rate changed little at 4.0 percent,
the U.S. Bureau of Labor Statistics reported today. The change in total nonfarm payroll employment
for September was revised down by 57,000, from +60,000 to +3,000, and the change for October
was revised down by 21,000, from +165,000 to +144,000.</pre>"""
DELAYED = datetime(2026, 12, 7, 2, 3, 4, 567890, tzinfo=timezone.utc)
RETRY = datetime(2026, 12, 8, tzinfo=timezone.utc)


class JobsTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "jobs.sqlite"
        self.store = JobsStore(self.path)
        self.addCleanup(self.store.db.close)

    def test_delayed_fetch_failed_then_successful_then_restart_retry(self):
        clock = Mock(return_value=DELAYED)
        with self.assertRaises(TimeoutError):
            self.store.refresh(Mock(side_effect=[INDEX, TimeoutError()]), clock)
        clock.assert_not_called()
        self.assertIsNone(self.store.latest())
        read = Mock(side_effect={ARCHIVE: INDEX, URL: RAW}.__getitem__)
        first = self.store.refresh(read, clock)
        self.assertEqual([c.args[0] for c in read.call_args_list], [ARCHIVE, URL])
        self.assertEqual(first["first_received_at"], "2026-12-07T02:03:04.567890Z")
        self.assertEqual(first["official_published_at"], "2026-12-04T13:30:00.000000Z")
        self.assertEqual(first["publication_precision"], "minute")
        reopened = JobsStore(self.path)
        self.addCleanup(reopened.db.close)
        self.assertEqual(first, reopened.refresh(read, lambda: RETRY))
        self.assertEqual(reopened.db.execute("SELECT count(*) FROM jobs_versions").fetchone(), (1,))

    def test_standalone_latest_and_revisions(self):
        row = self.store.record(RAW, URL, DELAYED)
        self.assertEqual(row["reporting_period"], "2026-11")
        self.assertEqual(row["household"], {"survey":"CPS", "unemployment_rate_percent":4.0})
        self.assertEqual(row["establishment"]["payroll_change_jobs"], -6000)
        self.assertEqual([(r["period"], r["previous_jobs"], r["revised_jobs"])
                          for r in row["establishment"]["revisions"]],
                         [("2026-09",60000,3000),("2026-10",165000,144000)])

    def test_corrected_bytes_and_old_retry(self):
        first = self.store.record(RAW, URL, DELAYED)
        second = self.store.record(RAW.replace(b"-6,000",b"-7,000"), URL, RETRY)
        self.assertNotEqual(first["version_sha256"],second["version_sha256"])
        self.assertEqual(second["first_received_at"],"2026-12-08T00:00:00.000000Z")
        self.assertEqual(self.store.record(RAW, URL, RETRY), second)
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM jobs_versions").fetchone(), (2,))

    def test_partial_release_leaves_last_success_intact(self):
        original = self.store.record(RAW, URL, DELAYED)
        with self.assertRaises(ValueError):
            self.store.record(RAW.replace(b"+144,000",b"+145,000"), URL, RETRY)
        self.assertEqual(original, self.store.latest())


if __name__ == "__main__":
    unittest.main()
