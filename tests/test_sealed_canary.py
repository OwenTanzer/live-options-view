import io
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from importlib.util import find_spec

from scripts.archive_drain import sealed_canary as c


class Memory:
    def __init__(self):
        self.meta = SimpleNamespace(endpoint_url="https://" + "a"*32 + ".r2.cloudflarestorage.com",
                                    config=SimpleNamespace(retries={"total_max_attempts": 1}))
        self.writes = []
        self.reads = 0
        self.timeout = False

    def put_object(self, **kw):
        self.writes.append(kw)
        if self.timeout:
            raise TimeoutError

    def get_object(self, **kw):
        self.reads += 1
        return {"Body": io.BytesIO(self.writes[0]["Body"])}


@unittest.skipUnless(find_spec("cryptography"), "requires cryptography")
class Tests(unittest.TestCase):
    def setUp(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        self.signer = Ed25519PrivateKey.generate()
        self.client = Memory()
        self.raw = b"fixture-only"
        self.key = os.urandom(32)
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(c, "_root", return_value=self.directory))
        self.enterContext(patch.multiple(c, ACCOUNT_HASH=c.sha(b"a"*32),
                                         VERIFIER=self.signer.public_key().public_bytes_raw(),
                                         WIRE=len(self.raw)+28, validate=self.validate))
        self.job = c.Canary(self.client, self.raw, self.key)
        self.doc = dict(schema="r2.owner.ciphertext.canary.v1", authenticated=True,
                        endpoint=self.client.meta.endpoint_url, account_hash=c.ACCOUNT_HASH,
                        bucket=c.BUCKET, object=c.OBJECT, challenge=self.job.challenge,
                        manifest=c.MANIFEST, ciphertext=self.job.digest, bytes=c.WIRE,
                        storage="Standard", empty=True, public_url=False, custom_domains=[],
                        worker_bindings=[], external_readers=[], expiry_rules=[], notifications=[],
                        existing_super_admins=2, existing_all_bucket_tokens=6,
                        inventory_matches_review=True, admins_ciphertext_only=True,
                        dedicated_key_recovered=True, owner_only_key=True, checked_at=int(time.time()),
                        billing_cliff_excluded=True, max_puts=1, max_gets=2, max_incremental_cents=100)

    def validate(self, raw):
        self.assertEqual(raw, self.raw)
        return {"reclaim": False}

    def attempt(self, **kwargs):
        body = c.encode(dict(self.doc, **kwargs))
        return self.job.run(body, self.signer.sign(body))

    def test_once_and_independent_read(self):
        self.assertFalse(self.attempt()["reclaim"])
        put, = self.client.writes
        self.assertEqual((put["Bucket"], put["Key"], put["IfNoneMatch"]), (c.BUCKET, c.OBJECT, "*"))
        self.assertNotIn(self.raw, put["Body"])
        self.assertFalse(c.restore(self.client, self.key, self.job.digest)["reclaim"])
        self.assertEqual(self.client.reads, 2)
        with self.assertRaises(FileExistsError):
            self.attempt()
        self.assertEqual(len(self.client.writes), 1)

    def test_lost_ack_consumes_attempt(self):
        self.client.timeout = True
        with self.assertRaises(TimeoutError):
            self.attempt()
        with self.assertRaises(FileExistsError):
            self.attempt()
        self.assertEqual(len(self.client.writes), 1)

    def test_hold_before_upload(self):
        for k, v in dict(worker_bindings=["app"], external_readers=["reader"], public_url=True,
                         custom_domains=["example.org"], empty=False, max_incremental_cents=101,
                         billing_cliff_excluded=False, existing_all_bucket_tokens=7,
                         authenticated=False, owner_only_key=False, dedicated_key_recovered=False,
                         max_puts=2, manifest="wrong", checked_at=0, challenge="wrong",
                         ciphertext="wrong", endpoint="wrong", bucket="wrong", account_hash="wrong").items():
            with self.subTest(k=k), self.assertRaises(ValueError):
                self.attempt(**{k: v})
        with patch.object(c, "VERIFIER", None), self.assertRaises(ValueError):
            self.attempt()
        self.client.meta.config.retries["total_max_attempts"] = 2
        with self.assertRaises(ValueError):
            self.attempt()
        self.assertFalse(self.client.writes)

    def test_bad_source_and_substitution(self):
        with self.assertRaises(AssertionError):
            c.Canary(self.client, b"different", self.key)
        self.job._client = Memory()
        with self.assertRaises(ValueError):
            self.attempt()
        self.assertFalse(self.job._client.writes)

    def test_tamper(self):
        self.attempt()
        self.client.writes[0]["Body"] += b"x"
        with self.assertRaises(ValueError):
            c.restore(self.client, self.key, self.job.digest)


    def test_invalid_inputs_do_not_spend_get(self):
        self.attempt()
        for key, pin in [(self.key, "bad"), (self.key, None), (self.key, "0"*64),
                         (b"short", self.job.digest), (os.urandom(32), self.job.digest)]:
            with self.assertRaises(ValueError):
                c.restore(self.client, key, pin)
        self.assertEqual(self.client.reads, 1)
        c.restore(self.client, self.key, self.job.digest)
        for _ in range(3):
            with self.assertRaises(FileExistsError):
                c.restore(self.client, self.key, self.job.digest)
        self.assertEqual(self.client.reads, 2)

    def test_concurrent_independent_read(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        self.attempt()
        barrier = Barrier(8)

        def read(_):
            barrier.wait(timeout=10)
            try:
                c.restore(self.client, self.key, self.job.digest)
                return 1
            except FileExistsError:
                return 0

        with ThreadPoolExecutor(8) as pool:
            self.assertEqual(sum(pool.map(read, range(8))), 1)
        self.assertEqual(self.client.reads, 2)

    def test_lost_restore_response_consumes_slot(self):
        self.attempt()
        with patch.object(self.client, "get_object", side_effect=TimeoutError) as get:
            with self.assertRaises(TimeoutError):
                c.restore(self.client, self.key, self.job.digest)
            with self.assertRaises(FileExistsError):
                c.restore(self.client, self.key, self.job.digest)
            self.assertEqual(get.call_count, 1)

    def test_no_verified_receipt_no_restore(self):
        with patch.object(self.client, "get_object", side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):
                self.attempt()
        with self.assertRaises(FileNotFoundError):
            c.restore(self.client, self.key, self.job.digest)
        self.assertEqual(self.client.reads, 0)

    def test_fsync_failure_consumes_slot(self):
        self.attempt()
        with patch.object(c.os, "fsync", side_effect=OSError):
            with self.assertRaises(OSError):
                c.restore(self.client, self.key, self.job.digest)
        with self.assertRaises(FileExistsError):
            c.restore(self.client, self.key, self.job.digest)
        self.assertEqual(self.client.reads, 1)
