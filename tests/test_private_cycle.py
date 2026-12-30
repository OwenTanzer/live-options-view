import os
import unittest

import test_kalshi_archive as fixtures
from test_kalshi_archive import Store, OWNER, START, END
from types import SimpleNamespace
from unittest.mock import patch
import gzip
import time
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
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        self.signer = Ed25519PrivateKey.generate()
        account = 'a' * 32
        pin = patch.object(c, "MANAGEMENT_PIN", (account, self.signer.public_key().public_bytes_raw()))
        pin.start()
        self.addCleanup(pin.stop)
        url = f"https://{account}.r2.cloudflarestorage.com"
        self.store.meta = SimpleNamespace(endpoint_url=url)
        self.evidence = dict(schema="cloudflare.management.v1", account=account,
                             endpoint=url, bucket=c.k.BUCKET, challenge=self.v.challenge,
                             authenticated=True, public_url=False, custom_domains=[],
                             independent_admins=[], other_readers=[], broad_tokens=[],
                             worker_bindings=[], expiry_rules=[], checked_at=int(time.time()))
        self.authorize()
        self.start = self.prefix + "/run-started-123456789abc.json"
        self.event = self.prefix + "/123456789abc-part-0000.ndjson.gz"
        self.summary = self.prefix + "/summary-123456789abc.json"
        self.data = {self.start: b'{"private-data":true}', self.event: gzip.compress(b'{"event":1}\n')}
        self.doc = dict(underlying="QQQ", status="complete", issue="MOO-169", partial_reasons=[],
                        run_id="2026-12-29-123456789abc", schema_version=2, prefix=self.prefix)
        self.report = dict(self.doc, provider="tradier", stopped_by_signal=False, fatal_error=None,
                           needs_review=[], lane_unavailable_reason=None, spool_overloaded=False,
                           upload_failures=0, total_records_this_run_plus_reconciled=1,
                           event_parts=[dict(self.items()[1], records=1)])
        self.refresh()

    def refresh(self):
        self.data[self.summary] = encode(self.report)
        self.doc["artifacts"] = self.items()
        self.doc["artifacts"][1]["records"] = 1

    def authorize(self, **kwargs):
        data = encode(dict(self.evidence, **kwargs))
        self.v.authorize(data, self.signer.sign(data))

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
        self.assertEqual(len(self.store.items), 4)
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

    def test_attestation_is_mandatory_and_fresh_for_every_put(self):
        for name, value in dict(account="b"*32, public_url=True, bucket="other",
                                authenticated=False, checked_at=1, challenge="wrong",
                                other_readers=["another"], broad_tokens=["admin"],
                                worker_bindings=["worker"], custom_domains=["public.example"],
                                independent_admins=["other"], expiry_rules=["expire"]).items():
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.authorize(**{name: value})
            with self.assertRaises(ValueError):
                self.run_day()
        self.authorize()
        with patch.object(c.time, "time", return_value=self.evidence["checked_at"]+300):
            with self.assertRaises(ValueError):
                self.run_day()
        with patch.object(c, "MANAGEMENT_PIN", None), self.assertRaises(ValueError):
            self.run_day()
        with patch.object(self.store.meta, "endpoint_url", "https://bad.invalid"), self.assertRaises(ValueError):
            self.run_day()
        with patch.object(self.v, "client", Store()), self.assertRaises(ValueError):
            self.run_day()
        self.assertFalse(self.store.items)

    def test_forgery(self):
        from cryptography.exceptions import InvalidSignature
        raw = encode(self.evidence)
        with self.assertRaises(InvalidSignature):
            self.v.authorize(raw, bytes(64))
        with self.assertRaises(ValueError):
            self.run_day()
        self.assertFalse(self.store.items)

    def test_duplicate_keys_and_artifacts(self):
        valid = encode(self.doc)
        for bad in [b'{"artifacts":[],'+valid[1:], valid.replace(b'"bytes":', b'"bytes":2,"bytes":', 1)]:
            with self.assertRaises(ValueError):
                c.copy_day(self.v, "tradier", bad, sha(bad), lambda n, s: self.data[n])
        self.doc["artifacts"].append(self.doc["artifacts"][1])
        with self.assertRaises(ValueError):
            self.run_day()
        self.assertFalse(self.store.items)

    def test_summary_cannot_double_as_event(self):
        a = dict(self.items()[1], key=self.prefix+"/summary-x.ndjson.gz")
        self.doc["artifacts"] = [a]
        with self.assertRaises(ValueError):
            self.run_day()
        self.assertFalse(self.store.items)

    def test_inconsistent_summary(self):
        for field, value in dict(run_id="other", status="partial", upload_failures=1,
                                 partial_reasons=["gap"], needs_review=["hold"], event_parts=[],
                                 total_records_this_run_plus_reconciled=3).items():
            with patch.dict(self.report, {field: value}), self.assertRaises(ValueError):
                self.refresh()
                self.run_day()
        self.assertFalse(self.store.items)

    def test_event_content(self):
        for content in (b"{}", b"{}\n{}\n", b'{"a":1,"a":2}'):
            with self.assertRaises(ValueError):
                c.validate_events(gzip.compress(content), 2 if content == b"{}" else 1)

    def test_before_any_put(self):
        with patch.object(self.store, "put_object", side_effect=AssertionError) as put:
            with patch.dict(self.doc, partial_reasons=["missing"]), self.assertRaises(ValueError):
                self.run_day()
            self.v = c.Vault(self.store, self.key)
            with self.assertRaises(ValueError):
                self.run_day()
            with self.assertRaises(ValueError):
                self.authorize()  # evidence from the original client instance
            put.assert_not_called()
