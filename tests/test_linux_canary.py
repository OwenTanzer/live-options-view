import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from importlib.util import find_spec

from scripts.archive_drain import linux_canary as c


@unittest.skipUnless(find_spec("cryptography"), "requires cryptography")
class Trial(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.key = os.urandom(32)
        self.raw = b"synthetic payload"
        self.calls = []
        self.item = "a"*26
        self.enterContext(patch.multiple(c, _root=lambda: self.root, _recover=lambda _: self.key,
                                         _new_key=self.new_key, _ssh=self.transport,
                                         _known=lambda: [b"fake"], HOST_PIN=c.sha(b"fake"),
                                         _check_host=lambda _: None, WIRE=len(self.raw)+28,
                                         validate=self.validate))

    def validate(self, data):
        if data != self.raw:
            raise ValueError
        return {"reclaim": False}

    def new_key(self):
        c._reserve("key-attempt", b"one")
        c._reserve("item", self.item.encode())
        return self.item, self.key

    def transport(self, action, pin, data=b""):
        self.calls.append(action)
        if action == "put":
            self.assertNotIn(self.raw, data)
            self.blob = data
            return pin.encode()
        return self.blob

    def test_concurrent_replay(self):
        pin = c.run(self.raw)["ciphertext"]

        def replay(_):
            try:
                return not c.restore(self.item, pin)["reclaim"]
            except FileExistsError:
                return False

        with ThreadPoolExecutor(8) as pool:
            self.assertEqual(sum(pool.map(replay, range(8))), 1)
        self.assertFalse(replay(1))
        self.assertEqual(self.calls, ["put", "verify", "restore"])

    def test_bad_key_and_pin(self):
        pin = c.run(self.raw)["ciphertext"]
        for bad in ("", "0"*64):
            with self.assertRaises(ValueError):
                c.restore(self.item, bad)
        self.key = os.urandom(32)
        with self.assertRaises(ValueError):
            c.restore(self.item, pin)
        self.assertEqual(self.calls, ["put", "verify"])

    def test_lost_ack(self):
        with patch.object(c, "_ssh", side_effect=TimeoutError), self.assertRaises(TimeoutError):
            c.run(self.raw)
        with self.assertRaises(FileExistsError):
            c.run(self.raw)
        with self.assertRaises(FileNotFoundError):
            c.restore(self.item, c._path("pin").read_text())
        self.assertFalse(self.calls)

    def test_corrupt_remote(self):
        pin = c.run(self.raw)["ciphertext"]
        self.blob += b"!"
        with self.assertRaises(ValueError):
            c.restore(self.item, pin)
        with self.assertRaises(FileExistsError):
            c.restore(self.item, pin)
        self.assertEqual(self.calls, ["put", "verify", "restore"])

    def test_vault_readback_mismatch_stops_before_upload(self):
        with patch.object(c, "_new_key", side_effect=ValueError), self.assertRaises(ValueError):
            c.run(self.raw)
        self.assertFalse(self.calls)

    def test_restore_fsync_failure(self):
        pin = c.run(self.raw)["ciphertext"]
        with patch.object(c.os, "fsync", side_effect=OSError), self.assertRaises(OSError):
            c.restore(self.item, pin)
        with self.assertRaises(FileExistsError):
            c.restore(self.item, pin)
        self.assertEqual(self.calls, ["put", "verify"])

    def test_bad_source(self):
        with self.assertRaises(ValueError):
            c.run(self.raw + b"!")
        self.assertFalse(list(self.root.iterdir()))


class Host(unittest.TestCase):
    def test_wrong_host(self):
        with self.assertRaises(ValueError):
            c._check_host(b"bad ssh-ed25519 YQ==\n")


@unittest.skipUnless(sys.platform == "linux", "Linux filesystem semantics")
class Receiver(unittest.TestCase):
    def setUp(self):
        self.home = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(self.home) / ".ov-ibit-20261229"
        self.data = b"fake ciphertext"

    def send(self, action, data=b""):
        script = ("from scripts.archive_drain import linux_receiver as r; "
                  f"r.HOME={self.home!r}; r.SIZE={len(self.data)}; "
                  f"r.serve({action!r},{c.sha(self.data)!r})")
        return subprocess.run([sys.executable, "-B", "-c", script], input=data,
                              capture_output=True, timeout=10)

    def test_no_overwrite_and_once(self):
        self.assertEqual(self.send("put", self.data).stdout, c.sha(self.data).encode())
        self.assertNotEqual(self.send("put", self.data).returncode, 0)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o700)
        self.assertEqual((self.path / "one.bin").stat().st_mode & 0o777, 0o600)
        for action in ("verify", "restore"):
            self.assertEqual(self.send(action).stdout, self.data)
            self.assertNotEqual(self.send(action).returncode, 0)

    def test_conflict_and_symlink(self):
        self.assertNotEqual(self.send("put", b"bad").returncode, 0)
        self.assertFalse(self.path.exists())
        self.path.symlink_to(self.home)
        self.assertNotEqual(self.send("put", self.data).returncode, 0)
        self.assertNotEqual(self.send("restore").returncode, 0)
        self.assertFalse((Path(self.home) / "one.bin").exists())
