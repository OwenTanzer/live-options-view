from pathlib import Path
from datetime import datetime, timedelta, timezone
import tempfile
import unittest
from unittest.mock import patch
from importlib.util import find_spec

from scripts.archive_drain import closed_source as a
from scripts.archive_drain import three_close as p
from scripts.archive_drain.kalshi import sha, encode
from test_three_close import fixture, SLOT


@unittest.skipUnless(find_spec("cryptography"), "needs cryptography")
class Source(unittest.TestCase):
    def setUp(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(p.base, "_root", return_value=root))
        self.signer = Ed25519PrivateKey.generate()
        self.clock = datetime(2026, 12, 30, 23, 5, tzinfo=timezone.utc)
        self.enterContext(patch.object(a, "now", return_value=self.clock))
        self.enterContext(patch.object(p, "datetime")).now.return_value = self.clock
        self.b = dict(item="a"*26, key_hash="b"*64, root=p.ROOT,
                      billing_bounds=["2026-12-18", "2027-01-18"], account="a"*32,
                      access_hash=sha(b"fixture"), reviewer=self.signer.public_key().public_bytes_raw().hex())
        self.enterContext(patch.object(a, "ACCOUNT_HASH", sha(b"a"*32)))
        (root / (p.ROOT + ".binding")).write_bytes(encode(self.b))
        self.parts = fixture()
        m = a.strict_load(self.parts[0])
        self.lease = dict(owner_id="abcdef012345", run_date="2026-12-30",
                          acquired_at="2026-12-30T20:59:00Z", expires_at="2026-12-30T21:04:00Z")
        m["lease"] = dict(self.lease)
        self.parts[0] = encode(m)
        self.proof = dict(binding=sha(encode(self.b)), issued=int(self.clock.timestamp()),
                          completed_at=int(self.clock.timestamp())-7400, owner=self.lease["owner_id"],
                          manifest=sha(self.parts[0]), length=len(self.parts[0]), total_cents=36,
                          ledger_confirmed=True, tax_and_fees_cents=0,
                          slot=SLOT, bucket=a.BUCKET, storage="STANDARD", deployment=a.DEPLOYMENT,
                          revision=a.REVISION, event="collector_complete", run_id=m["run_id"],
                          status="complete", partial_reasons=[], writer_stopped=True,
                          manifest_key=m["prefix"]+"/manifest-abcdef012345.json",
                          rights_confirmed=True, billing_confirmed=True, owner_approved=True,
                          per_slot=516, total=3096)
        self.pre = self.enterContext(patch.object(p, "exchange", return_value=b"ready"))
        self.get = self.enterContext(patch.object(a, "get", side_effect=self.fetch))
        self.publish = self.enterContext(patch.object(p, "publish"))
        self.damage = None

    def fetch(self, host, credentials, key, limit, match=None):
        rows = [encode(self.lease), *self.parts, self.parts[0], encode(self.lease)]
        i = self.get.call_count - 1
        if i == self.damage:
            return b"changed", '"2"'
        return rows[i], '"1"'

    def run_slot(self, **overrides):
        body = encode(dict(self.proof, **overrides))
        return a.acquire(SLOT, sha(encode(self.b)), body, self.signer.sign(body), "fixture", "fake")

    def test_closed(self):
        self.run_slot()
        self.assertIsNone(p.KEY_PIN)
        self.assertEqual(self.get.call_count, 7)
        slot, pin, reader = self.publish.call_args.args
        self.assertEqual(p.inspect(slot, p.snapshot(slot, pin, reader), pin)["records"], 1)
        self.assertEqual(len(p.path(slot, "source").read_bytes().splitlines()), 7)
        self.assertEqual(self.get.call_args.args[4], '"1"')
        with self.assertRaises(FileExistsError):
            self.run_slot()
        self.assertEqual(self.get.call_count, 7)

    def test_request_boundary(self):
        doc = a.strict_load(self.parts[0])
        event = doc["artifacts"][1]
        events = [dict(event, key=event["key"].replace("0001.", f"{i:04d}.")) for i in range(510)]
        doc["artifacts"][1:-1] = events
        self.parts = [encode(doc), self.parts[1], *([self.parts[2]] * 510), self.parts[-1]]
        self.run_slot(length=len(self.parts[0]), manifest=sha(self.parts[0]))
        self.assertEqual(self.get.call_count, 516)
        self.assertEqual(len(p.path(SLOT, "source").read_bytes().splitlines()), 516)
        self.assertEqual(len(p.LIMITS)*a.MAX, 3096)

    def test_changed_binding(self):
        with self.assertRaises(ValueError):
            a.binding("f"*64)
        self.get.assert_not_called()

    def test_scoped_key(self):
        from contextvars import Context
        with a.scoped_key(self.b):
            self.assertEqual(p.bound_key.get()[0], self.b["item"])
            self.assertIsNone(Context().run(p.bound_key.get))
            with self.assertRaises(ValueError), a.scoped_key(self.b):
                pass
        self.assertIsNone(p.bound_key.get())

    def test_private_vault_identity_and_key_digest(self):
        import base64
        key = b"x"*32
        b = dict(self.b, key_hash=sha(key))
        row = dict(id=b["item"], vault={"id":"personal"}, title=p.TITLE,
                   fields=[dict(purpose="PASSWORD", type="CONCEALED",
                                value=base64.b64encode(key).decode())])
        with patch.object(p.base, "_personal", return_value=["--vault","personal"]), \
                patch.object(p.base, "_op", return_value=row), a.scoped_key(b):
            self.assertEqual(p.key(), key)
            row["fields"][0]["value"] = base64.b64encode(b"y"*32).decode()
            with self.assertRaises(ValueError):
                p.key()
            row["vault"]["id"] = "wrong"
            with self.assertRaises(ValueError):
                p.key()

    def test_gates(self):
        for name, value in dict(per_slot=517, total=3097, total_cents=101, status="partial",
                                slot="2026-12-30-IBIT", owner_approved=False, issued=1,
                                rights_confirmed=False, billing_confirmed=False, writer_stopped=False,
                                storage="IA", revision="bad", manifest_key="outside",
                                completed_at=0, bucket="wrong", binding="bad").items():
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.run_slot(**{name:value})
        self.pre.assert_not_called()
        self.get.assert_not_called()

    def test_bad_signature(self):
        from cryptography.exceptions import InvalidSignature
        with self.assertRaises(InvalidSignature):
            a.acquire(SLOT, sha(encode(self.b)), encode(self.proof), bytes(64), "fixture", "fake")
        self.get.assert_not_called()

    def test_no_capacity(self):
        self.pre.return_value = b""
        with self.assertRaises(ValueError):
            self.run_slot()
        self.get.assert_not_called()

    def producer_lease(self, gap, start="20:59:00"):
        first = datetime.fromisoformat("2026-12-30T" + start + "+00:00")
        second = first + timedelta(microseconds=gap)
        self.lease.update(acquired_at=first.isoformat(),
                          expires_at=(second + timedelta(seconds=300)).isoformat())

    def test_one_microsecond(self):
        self.producer_lease(1)
        self.run_slot()
        self.publish.assert_called_once()

    def test_twenty_five_microseconds(self):
        self.producer_lease(25)
        self.run_slot()
        self.publish.assert_called_once()

    def test_excess_duration(self):
        self.producer_lease(101)
        with self.assertRaises(ValueError):
            self.run_slot()
        self.get.assert_called_once()

    def test_negative_duration(self):
        self.producer_lease(-301000000, "21:04:00")
        with self.assertRaises(ValueError):
            self.run_slot()
        self.get.assert_called_once()

    def test_negative_sample_gap(self):
        self.producer_lease(-1)
        with self.assertRaises(ValueError):
            self.run_slot()
        self.get.assert_called_once()

    def test_active_by_one_microsecond(self):
        self.producer_lease(1, "23:00:00")
        with self.assertRaises(ValueError):
            self.run_slot()
        self.get.assert_called_once()

    def split_period(self):
        self.b["billing_bounds"] = ["2026-12-01", "2027-01-01", "2027-02-01"]
        (p.base._root() / (p.ROOT + ".binding")).write_bytes(encode(self.b))
        self.proof["binding"] = sha(encode(self.b))

    def test_split_at_cap(self):
        self.split_period()
        self.run_slot(total_cents=100, tax_and_fees_cents=28)
        self.publish.assert_called_once()

    def test_split_denied_before_reservation(self):
        self.split_period()
        for fields in [dict(total_cents=36), dict(total_cents=101, tax_and_fees_cents=29),
                       dict(total_cents=100, tax_and_fees_cents=29),
                       dict(total_cents=72, ledger_confirmed=False),
                       dict(total_cents=72, tax_and_fees_cents=None),
                       dict(total_cents=71, tax_and_fees_cents=-1)]:
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.run_slot(**fields)
        self.get.assert_not_called()
        self.assertFalse(p.path(SLOT, "source").exists())

    def test_incomplete_billing_coverage(self):
        self.b["billing_bounds"] = ["2026-12-01", "2027-01-01"]
        (p.base._root() / (p.ROOT + ".binding")).write_bytes(encode(self.b))
        with self.assertRaises(ValueError):
            self.run_slot(binding=sha(encode(self.b)))
        self.get.assert_not_called()

    def test_active(self):
        self.lease.update(acquired_at="2026-12-30T23:04:00Z", expires_at="2026-12-30T23:09:00Z")
        with self.assertRaises(ValueError):
            self.run_slot()
        self.assertEqual(self.get.call_count, 1)

    def test_wrong_owner(self):
        self.lease["owner_id"] = "000000000000"
        with self.assertRaises(ValueError):
            self.run_slot()
        self.publish.assert_not_called()

    def test_missing(self):
        self.get.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            self.run_slot()
        with self.assertRaises(FileExistsError):
            self.run_slot()
        self.get.assert_called_once()
        self.publish.assert_not_called()

    def test_replaced_manifest(self):
        self.damage = 5
        with self.assertRaises(ValueError):
            self.run_slot()
        self.publish.assert_not_called()

    def test_replaced_lease(self):
        self.damage = 6
        with self.assertRaises(ValueError):
            self.run_slot()
        self.publish.assert_not_called()

    def test_replaced_artifact(self):
        self.damage = 3
        with self.assertRaises(ValueError):
            self.run_slot()
        self.publish.assert_not_called()


@unittest.skipUnless(find_spec("botocore"), "needs local botocore signer")
class Wire(unittest.TestCase):
    def test_one_signed_get(self):
        with patch.object(a.http.client, "HTTPSConnection") as conn:
            response = conn.return_value.getresponse.return_value
            response.status, response.chunked = 206, False
            response.getheader.side_effect = {"Content-Length":"3", "Content-Range":"bytes 0-2/3",
                                             "ETag":'"abc"'}.get
            response.read.return_value = b"abc"
            a.get("r2.invalid", ("fixture", "fake"), "moo144/tradier/2026-12-30/lease.json", 4)
            call = conn.return_value.request
            call.assert_called_once()
            self.assertEqual(call.call_args.args[0], "GET")
            self.assertIn("Authorization", call.call_args.kwargs["headers"])
            response.status = 302
            with self.assertRaises(ValueError):
                a.get("r2.invalid", ("fixture", "fake"), "moo144/tradier/2026-12-30/lease.json", 4)
            self.assertEqual(call.call_count, 2)
