"""Offline threshold, accounting and next scheduled-command regression."""
from contextlib import closing
from copy import deepcopy
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from market_data.news import archive, budget, launch, publish
from scripts import news_meter as meter
if __package__:
    from .test_news_budget_fence import CONFIG, MeteredLocal
else:
    from test_news_budget_fence import CONFIG, MeteredLocal

DAY = meter.DAY
GB = 10**9


class Projection(unittest.TestCase):
    def test_check_entry_point(self):
        for end, code, state in [(5, 0, "ok"), (14, 1, "due"), (21, 2, None)]:
            proc = subprocess.run([sys.executable, "-B", "-m", "scripts.news_meter", "--check"],
                                  input=json.dumps([DAY, (end - 2) * GB, DAY * 2, end * GB]),
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode, code, proc.stderr)
            if state:
                self.assertEqual(json.loads(proc.stdout)["state"], state)

    def test_exact_boundaries(self):
        for days, state in [(7, "warn"), (3, "due")]:
            for extra in (0, 1):
                current = meter.CAP - days * GB - extra
                result = meter.forecast(dict(at=DAY, after=current - GB), 2 * DAY, current)
                self.assertEqual(result["state"], ("ok" if days == 7 else "warn") if extra else state)

    def test_no_credit_from_missing_stale_or_flat_samples(self):
        prior = dict(at=DAY, after=1, alert=False)
        self.assertEqual(meter.forecast(None, DAY, 1)["state"], "baseline")
        self.assertEqual(meter.forecast(prior, 4 * DAY, meter.CAP)["state"], "stale")
        self.assertIsNone(meter.forecast(prior, 2 * DAY, 1)["projected_hours"])
        for invalid in (0, True, meter.CAP + 1):
            with self.assertRaises(meter.Hold):
                meter.forecast(prior, 2 * DAY, invalid)


@unittest.skipUnless(os.name == "posix", "fixture uses flock")
class Reconciliation(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "ledger"
        self.source = meter.Fixture(self.root, 2 * DAY, 14 * GB)
        self.db = self.enterContext(closing(sqlite3.connect(self.path, timeout=0)))
        self.db.execute("CREATE TABLE usage(period TEXT PRIMARY KEY, amount INTEGER NOT NULL)")
        self.db.executemany("INSERT INTO usage VALUES (?, ?)",
                            [("bytes", 12 * GB), ("2026-11", 123), ("2026-12", 456)])
        meter.initialize(self.db)
        self.db.commit()
        meter.daily(self.db, DAY)
        self.db.execute("UPDATE usage SET amount=? WHERE period='bytes'", (14 * GB,))
        self.db.commit()

    def run_due(self):
        return meter.daily(self.db, 2 * DAY, self.source)

    def unchanged(self):
        self.assertEqual(meter.usage(self.db), {"bytes": 14 * GB, "2026-11": 123, "2026-12": 456})
        self.assertEqual(meter.latest(self.db)["at"], DAY)

    def test_exact_reserves_replay_and_history(self):
        row = self.run_due()
        expected = 117819841 + 85271714 + 5000 + 7000 + 7 * 262144 + 1000000
        self.assertEqual(row["after"], expected)
        self.assertEqual(meter.usage(self.db), {"bytes": expected, "2026-11": 123, "2026-12": 456})
        with patch.object(self.source, "capture", side_effect=AssertionError):
            self.assertEqual(self.run_due(), row)
        for sql in ("DELETE FROM news_meter_history", "UPDATE news_meter_history SET receipt='{}'",
                    "INSERT OR REPLACE INTO news_meter_history VALUES (86400, '{}')"):
            with self.assertRaises(sqlite3.IntegrityError):
                self.db.execute(sql)
            self.db.rollback()
        self.db.execute("UPDATE usage SET amount=amount+98 WHERE period='bytes'")
        self.db.commit()
        self.assertEqual(meter.daily(self.db, 3 * DAY)["attempted_since_start"], 2 * GB + 98)

    def test_incomplete_or_unsafe_even_if_pinned(self):
        original = self.source.scan
        private = meter.SCOPES[0]
        for mutate in (
            lambda s: s.update(at=DAY),
            lambda s: s.update(charged=1),
            lambda s: s.update(fence="held"),
            lambda s: s["buckets"].pop(meter.SCOPES[1]),
            lambda s: s["buckets"][private].update(objects_complete=False),
            lambda s: s["buckets"][private].update(uploads_complete=False),
            lambda s: s["buckets"][private]["uploads"]["m1"].update(complete=False),
            lambda s: s["buckets"][private]["objects"].pop(budget.FENCE_KEY),
            lambda s: s["buckets"][private]["objects"].update({archive.LEASE_KEY: dict(bytes=1, etag="a")}),
            lambda s: s["head"]["commits"].update(other={}),
            lambda s: s["head"]["incarnations"]["q1"].update(uploads={}),
            lambda s: s["pending"].clear(),
            lambda s: s["buckets"][private]["objects"][budget.FENCE_KEY].update(bytes=True),
            lambda s: s["buckets"][private]["objects"][budget.FENCE_KEY].update(bytes=14 * GB),
        ):
            with self.subTest(mutate=mutate):
                self.source.scan = deepcopy(original)
                mutate(self.source.scan)
                self.source.expected_digest = meter.digest([self.source.scan, self.source.policy])
                with self.assertRaises(meter.Hold):
                    self.run_due()
                self.unchanged()

    def test_drift_or_changed_policy(self):
        with patch.object(self.source, "capture", side_effect=[self.source.scan, {}]):
            with self.assertRaisesRegex(meter.Hold, "drift"):
                self.run_due()
        self.source.policy["recovery_bytes"] -= 1
        with self.assertRaisesRegex(meter.Hold, "pin"):
            self.run_due()
        self.unchanged()

    def test_no_exclusion_no_credit(self):
        with self.assertRaises(meter.Hold):
            meter.daily(self.db, 2 * DAY)
        with self.source.exclusive(), self.assertRaises(meter.Hold):
            self.run_due()
        self.source.stopped = False
        with self.assertRaises(meter.Hold):
            self.run_due()
        self.source.stopped = True
        self.source.busy = True
        with self.assertRaises(meter.Hold):
            self.run_due()
        self.unchanged()

    def test_writer_excluded_and_receipt_failure_is_atomic(self):
        def competing():
            with closing(sqlite3.connect(self.path, timeout=0)) as other:
                with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                    other.execute("BEGIN IMMEDIATE")
            return self.source.scan

        self.db.execute("""CREATE TRIGGER fail BEFORE INSERT ON news_meter_history
                           BEGIN SELECT RAISE(ABORT, 'disk failure'); END""")
        with patch.object(self.source, "capture", side_effect=competing):
            with self.assertRaisesRegex(sqlite3.IntegrityError, "disk failure"):
                self.run_due()
        self.unchanged()

    def test_missing_month(self):
        self.db.execute("DELETE FROM usage WHERE period='2026-11'")
        self.db.commit()
        with self.assertRaisesRegex(meter.Hold, "monthly"):
            self.run_due()
        self.assertEqual(meter.usage(self.db)["bytes"], 14 * GB)

    @unittest.skipUnless(sys.version_info >= (3, 12), "sqlite3 autocommit keyword")
    def test_autocommit_reopen_and_repeat(self):
        with closing(sqlite3.connect(self.path, autocommit=True)) as db:
            receipt = meter.daily(db, 2 * DAY, self.source)
            self.assertFalse(db.in_transaction)
        with closing(sqlite3.connect(self.path, autocommit=True)) as reopened:
            self.assertEqual(meter.usage(reopened), {"bytes": 205938563, "2026-11": 123, "2026-12": 456})
            self.assertEqual(meter.latest(reopened), receipt)
            self.assertEqual(meter.daily(reopened, 2 * DAY, self.source), receipt)
            self.assertFalse(reopened.in_transaction)
            self.assertEqual(reopened.execute("SELECT count(*) FROM news_meter_history").fetchone()[0], 2)

    @unittest.skipUnless(sys.version_info >= (3, 12), "sqlite3 autocommit keyword")
    def test_autocommit_receipt_failure_rolls_back(self):
        with closing(sqlite3.connect(self.path, autocommit=True)) as db:
            db.execute("""CREATE TRIGGER fail BEFORE INSERT ON news_meter_history
                          BEGIN SELECT RAISE(ABORT, 'disk failure'); END""")
            with self.assertRaisesRegex(sqlite3.IntegrityError, "disk failure"):
                meter.daily(db, 2 * DAY, self.source)
            self.assertFalse(db.in_transaction)
            self.assertEqual(meter.usage(db)["bytes"], 14 * GB)
            self.assertEqual(meter.latest(db)["at"], DAY)
        with closing(sqlite3.connect(self.path, autocommit=True)) as reopened:
            self.assertEqual(meter.usage(reopened)["bytes"], 14 * GB)
            self.assertEqual(meter.latest(reopened)["at"], DAY)

    def test_live_inventory_conflicts_even_when_repinned(self):
        args = ["--private", str(self.root / "p"), "--public", str(self.root / "q"),
                "--spool", str(self.root / "s"), "--clock", "2026-11-16T12:00:00Z"]
        self.assertEqual(launch.launch(str(CONFIG), args)["outcome"], "ok")
        private = archive.LocalObjectStore(self.root / "p")
        public = archive.LocalObjectStore(self.root / "q")
        original = self.source.scan
        head, _ = publish.read_head(private)
        head["incarnations"].update({k: original["head"]["incarnations"][k]
                                     for k in self.source.policy["quarantines"]})
        original["head"] = head
        for scope, store in zip(meter.SCOPES, (private, public)):
            objects = original["buckets"][scope]["objects"] = {}
            for key in store.list("news"):
                body, etag = store.get_versioned(key)
                objects[key] = dict(bytes=len(body), etag=etag)
        meter.inventory(original, self.source.policy, 2 * DAY, 14 * GB)
        nonce = head["live"]["nonce"]
        for case in ("missing index", "wrong etag", "missing commit", "missing record",
                     "wrong kind", "wrong incarnation"):
            with self.subTest(case=case):
                scan = self.source.scan = deepcopy(original)
                objects = scan["buckets"][meter.SCOPES[1]]["objects"]
                commit = scan["head"]["commits"][nonce]
                if case == "missing index":
                    del objects[publish.PUBLIC_INDEX]
                elif case == "wrong etag":
                    objects[publish.PUBLIC_INDEX]["etag"] = "other"
                elif case == "missing commit":
                    del scan["head"]["commits"][nonce]
                elif case == "missing record":
                    del scan["buckets"][meter.SCOPES[0]]["objects"][publish._commit_key(nonce)]
                elif case == "wrong kind":
                    commit["kind"] = "restore"
                else:
                    commit["inc"] = "other"
                self.source.expected_digest = meter.digest([scan, self.source.policy])
                with self.assertRaises(meter.Hold):
                    self.run_due()
                self.unchanged()

    def test_next_launcher_with_same_meter_and_real_fixture_child(self):
        row = self.run_due()
        private = MeteredLocal(self.root / "p", self.path, prepaid=True)
        args = ["--private", str(self.root / "p"), "--public", str(self.root / "q"),
                "--spool", str(self.root / "s"), "--clock", "2026-11-16T12:00:00Z"]
        with patch.object(archive, "LocalObjectStore", return_value=private):
            record = launch.launch(str(CONFIG), args)
        self.assertEqual((record["outcome"], record["child_exit"]), ("ok", 0), record)
        self.assertTrue((self.root / "q/news/v2/views/index.json").is_file())
        self.assertFalse((self.root / "p" / archive.LEASE_KEY).exists())
        sent = sum(n for op, key, n in private.ops if op == "PutObject")
        self.assertGreater(sent, 0)
        self.assertEqual(meter.usage(self.db)["bytes"], row["after"] + sent)
        self.assertGreater(meter.usage(self.db)["2026-12"], 456)
