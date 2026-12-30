import gzip
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from importlib.util import find_spec
from types import SimpleNamespace
from unittest.mock import patch

from scripts.archive_drain import three_close as p
from scripts.archive_drain.kalshi import encode, sha

SLOT = "2026-12-30-QQQ"


def fixture():
    prefix = "moo144/tradier/2026-12-30/"
    common = dict(schema_version=2, issue="MOO-169", run_id="2026-12-30-abcdef012345",
                  underlying="QQQ", partial_reasons=[], status="complete")
    start = encode(common)
    events = gzip.compress(b'{"event":1}\n')

    def meta(key, data, **fields):
        return dict(key=prefix + key, bytes=len(data), sha256=sha(data), **fields)

    event = meta("abcdef012345-part-0001.ndjson.gz", events, records=1)
    end = encode(dict(common, provider="tradier", stopped_by_signal=False, fatal_error=None,
                      needs_review=[], lane_unavailable_reason=None, spool_overloaded=False,
                      upload_failures=0, event_parts=[event], total_records_this_run_plus_reconciled=1))
    items = [meta("run-started-abcdef012345.json", start), event,
             meta("summary-abcdef012345.json", end)]
    return [encode(dict(common, prefix=prefix[:-1], artifacts=items)), start, events, end]


class Source(unittest.TestCase):
    def test_closed_and_substitution(self):
        parts = fixture()
        pin = sha(parts[0])
        raw = p.snapshot(SLOT, pin, lambda i, n: parts[i])
        self.assertEqual(p.inspect(SLOT, raw, pin)["records"], 1)
        for slot in ("2026-12-31-QQQ", "2026-12-30-IBIT"):
            with self.assertRaises(ValueError):
                p.inspect(slot, raw, pin)
        with self.assertRaises(ValueError):
            p.inspect(SLOT, raw + b"!", pin)

    def test_changed_source(self):
        parts = fixture()
        pin = sha(parts[0])
        for i in range(5):
            calls = iter(parts + [parts[0]])
            count = iter(range(5))
            with self.assertRaises(ValueError):
                p.snapshot(SLOT, pin, lambda *_: next(calls) + (b"!" if next(count) == i else b""))

    @unittest.skipUnless(find_spec("cryptography"), "requires cryptography")
    def test_outside_window_no_source_access(self):
        with patch.object(p, "KEY_PIN", ("test", "test")), patch.object(p, "datetime") as dt, \
                tempfile.TemporaryDirectory() as tmp, patch.object(p.base, "_root", return_value=Path(tmp)):
            dt.now.return_value = datetime(2026, 12, 30, 22, tzinfo=timezone.utc)
            for slot in (SLOT, "2027-01-01-QQQ", "2026-12-30-SPY"):
                with self.assertRaises(ValueError):
                    p.publish(slot, "0"*64, None)
            self.assertFalse(list(Path(tmp).iterdir()))

    def test_no_live_key(self):
        with self.assertRaises(ValueError):
            p.key()

    @unittest.skipUnless(find_spec("cryptography"), "requires cryptography")
    def test_roundtrip_and_spent(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(p.base, "_root", return_value=Path(tmp)), \
                patch.object(p, "key", return_value=os.urandom(32)), patch.object(p, "KEY_PIN", ("test", "test")), patch.object(p, "datetime") as dt:
            dt.now.return_value = datetime(2026, 12, 30, 23, tzinfo=timezone.utc)
            parts = fixture()
            pin = sha(parts[0])
            wire = []

            def exchange(action, receipt, data=b""):
                if action == "put":
                    wire.append(data)
                    self.assertNotIn(parts[0], data)
                    return sha(data).encode()
                return wire[0]

            with patch.object(p, "exchange", side_effect=exchange) as send:
                receipt = p.publish(SLOT, pin, lambda i, n: parts[i])["receipt"]
                parts.clear()
                self.assertEqual(p.publish(SLOT, pin, None)["status"], "prior receipt only")
                with self.assertRaises(ValueError):
                    p.publish(SLOT, "0"*64, None)
                self.assertFalse(p.restore(SLOT, receipt)["reclaim"])
                with self.assertRaises(ValueError):
                    p.restore(SLOT, receipt)
                self.assertEqual(send.call_count, 3)


@unittest.skipUnless(sys.platform == "linux", "Linux descriptor semantics")
class Linux(unittest.TestCase):
    def setUp(self):
        from scripts.archive_drain import pilot_receiver as rx
        self.rx = rx
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(os, "fstatvfs", return_value=SimpleNamespace(
            f_frsize=4096, f_favail=10000, f_bavail=3 << 20)))
        self.payload = b"x"*128
        self.pin = sha(self.payload)

    def call(self, action="put"):
        data = self.payload if action == "put" else b""
        fd = os.open(self.tmp, self.rx.guard.FLAGS)
        try:
            return self.rx.request(fd, action, SLOT, self.pin, len(self.payload), io.BytesIO(data))
        finally:
            os.close(fd)

    def test_fixed_total(self):
        self.assertEqual(self.rx.LIMITS, p.LIMITS)
        self.assertLess(sum(p.LIMITS.values()) + self.rx.SLACK, 1 << 30)

    def test_preflight_no_side_effect(self):
        self.assertEqual(self.call("preflight"), b"ready")
        self.assertFalse(list(self.tmp.iterdir()))
        self.call()
        with self.assertRaises(ValueError):
            self.call("preflight")

    def test_slots(self):
        self.assertEqual(self.call(), self.pin.encode())
        for action in ("verify", "restore"):
            self.assertEqual(self.call(action), self.payload)
            with self.assertRaises(FileExistsError):
                self.call(action)
        with self.assertRaises(FileExistsError):
            self.call()

    def test_floor_and_unknown(self):
        low = SimpleNamespace(f_frsize=1, f_favail=1000, f_bavail=8 << 30)
        for effect in (OSError(), PermissionError()):
            with patch.object(os, "fstatvfs", side_effect=effect), self.assertRaises(OSError):
                self.call()
        with patch.object(os, "fstatvfs", return_value=low), self.assertRaises(ValueError):
            self.call()
        self.assertFalse(list(self.tmp.iterdir()))

    def test_drop_after_write(self):
        real = os.fstatvfs
        low = SimpleNamespace(f_frsize=1, f_favail=1000, f_bavail=8 << 30)
        count = iter(range(10))
        with patch.object(os, "fstatvfs", lambda fd: real(fd) if next(count) < 5 else low):
            with self.assertRaises(ValueError):
                self.call()
        self.assertFalse((self.tmp / (SLOT + ".bin")).exists())
        with self.assertRaises(FileExistsError):
            self.call()

    def test_partial_charge(self):
        with patch.object(self.rx, "CAP", self.rx.SLACK + 4096), self.assertRaises(ValueError):
            self.call()
        self.assertFalse((self.tmp / (SLOT + ".bin")).exists())

    def test_replacement_at_link(self):
        real_link = os.link
        def swap(source, target, **kwargs):
            stage = self.tmp / (SLOT + ".stage")
            stage.rename(self.tmp / "held")
            stage.write_bytes(b"!" * len(self.payload))
            real_link(source, target, **kwargs)
        with patch.object(os, "link", swap), self.assertRaises(ValueError):
            self.call()
        self.assertEqual((self.tmp / (SLOT + ".bin")).read_bytes(), self.payload)

    def test_race(self):
        fd = os.open(self.tmp, self.rx.guard.FLAGS)
        try:
            self.rx.fcntl.flock(fd, self.rx.fcntl.LOCK_EX)
            with self.assertRaises(BlockingIOError):
                self.call()
        finally:
            os.close(fd)

    def test_symlink(self):
        (self.tmp / (SLOT + ".stage")).symlink_to(self.tmp)
        with self.assertRaises(ValueError):
            self.call()

    def test_transport_loads_offline(self):
        # Compile the actual SSH envelope without calling the live entry point.
        code = p.command().split(" -c '")[1][:-1]
        result = subprocess.run([sys.executable, "-I", "-S", "-c",
                                 "__name__='test';" + code + ";print(ROOT)"],
                                capture_output=True, check=True)
        self.assertEqual(result.stdout.strip().decode(), p.ROOT)
