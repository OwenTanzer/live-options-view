import os
import unittest

import test_kalshi_archive as fixtures
from test_kalshi_archive import Store, OWNER, START, END
from scripts.archive_drain import private_cycle as c
from scripts.archive_drain.kalshi import encode, sha
from importlib.util import find_spec




@unittest.skipUnless(find_spec("cryptography"), "optional private copy dependencies")
class Cycle(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.key = os.urandom(32)
        self.v = c.Vault(self.store, self.key)
        self.prefix = "moo144/tradier/2026-12-29"
        self.data = {self.prefix + "/" + n: b"private-" + n.encode()
                     for n in ("x.ndjson.gz", "summary-1.json")}
        self.doc = dict(underlying="QQQ", status="complete", issue="MOO-169",
                        schema_version=2, prefix=self.prefix, artifacts=self.items())

    def items(self):
        return [dict(key=n, bytes=len(b), sha256=sha(b)) for n, b in self.data.items()]

    def run_day(self):
        raw = encode(self.doc)
        return c.copy_day(self.v, "tradier", raw, sha(raw), lambda n, s: self.data[n])

    def test_retry(self):
        self.store.fail = "ack"
        with self.assertRaises(TimeoutError):
            self.run_day()
        self.store.fail = None
        proof = self.run_day()
        self.assertEqual(proof, self.run_day())
        self.assertFalse(proof["reclaim"])
        self.assertEqual(len(self.store.items), 3)
        self.assertTrue(all(b"private-" not in b for b in self.store.items.values()))
        self.data.clear()
        read = c.replay_day(c.Vault(self.store, self.key), "tradier", proof["size"], proof["root"])
        self.assertEqual(proof, read)

    def test_wrong_key_or_corruption(self):
        self.run_day()
        from cryptography.exceptions import InvalidTag
        with self.assertRaises(InvalidTag):
            c.Vault(self.store, os.urandom(32)).read("tradier", len(next(iter(self.data.values()))),
                                                    sha(next(iter(self.data.values()))))
        self.store.fail = "corrupt"
        with self.assertRaises(InvalidTag):
            self.run_day()

    def test_fail_closed(self):
        item = self.doc["artifacts"][0]
        for field, bad in [("bytes", c.MAX_FILE + 1), ("key", self.prefix + "/../a.ndjson.gz"),
                           ("sha256", "0"*64)]:
            old = item[field]
            item[field] = bad
            with self.assertRaises(ValueError):
                self.run_day()
            item[field] = old
        self.doc["status"] = "partial"
        with self.assertRaises(ValueError):
            self.run_day()
        self.assertFalse(self.store.items)

    def test_scanner(self):
        day = "2026-09-30"
        self.data = {"oa203/scanner/" + day + "/" + n: n.encode()
                     for n in ("uploads.json", ".uploads-receipt.json", "inprogress/budget/x",
                               "windows_live.json")}
        raw = encode(dict(kind="scanner-local-census-v1", day=day, artifacts=self.items()))
        def compare(n, s):
            if n.endswith(".uploads-receipt.json"):
                return None
            return b"conflict" if "/budget/" in n else self.data[n]
        proof = c.copy_day(self.v, "scanner", raw, sha(raw), lambda n, s: self.data[n], compare)
        self.assertEqual((proof["verified"], proof["compared_only"]), (2, 2))
        self.assertFalse(proof["reclaim"])
        self.assertEqual(len(self.store.items), 3)

    def test_kalshi(self):
        case = fixtures.Archive()
        case.setUp()
        self.addCleanup(case.doCleanups)
        proof = c.copy_kalshi(self.v, case.query, OWNER, START, END)
        case.db.close()
        self.assertEqual(proof["pins"], 1)
        self.assertEqual(proof, c.replay_kalshi(self.v, OWNER, proof["size"], proof["root"]))
