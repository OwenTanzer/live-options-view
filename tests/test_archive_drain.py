"""Offline tests. Every mutated path belongs to this test's TemporaryDirectory."""
from contextlib import chdir, closing, redirect_stdout
import io
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from market_data.news import archive, reader
from scripts.archive_drain import core, fixture, mediaflow, projection
from scripts.archive_drain.__main__ import main

REPO = Path(__file__).resolve().parents[1]
COPY = "--copy-fixture"


class DrainTest(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(chdir(tmp))
        self.profile = mediaflow.synthetic()
        self.root = Path(fixture.initialize(self.profile))
        self.dest = self.root / "private" / self.profile.prefix
        self.spool = self.root / self.profile.writer_mount / self.profile.identity
        self.source = self.spool / "observations.jsonl.gz"
        self.seal = self.root / "seal.json"
        self.meter = self.root / "meter.json"

    def invoke(self, *flags, code=0):
        out = io.StringIO()
        with redirect_stdout(out):
            actual = main([str(self.root), *flags])
        self.assertEqual(code, actual, out.getvalue())
        report = json.loads(out.getvalue())
        if code:
            self.assertEqual(report["state"], "protected")
            self.assertFalse(report["reclaim_eligible"])
        return report

    def command(self, *args, code=0):
        p = subprocess.run([sys.executable, "-B", "-m", "scripts.archive_drain", *args],
                           env={"PYTHONPATH": str(REPO)}, timeout=10, text=True, capture_output=True)
        self.assertEqual(code, p.returncode, p.stdout + p.stderr)
        return json.loads(p.stdout) if p.stdout else None

    def test_module_exact_plan_copy_repeat_and_restore_without_spool(self):
        root = Path(self.command("--init-fixture")["fixture"])
        dest = root / "private" / self.profile.prefix
        spool = root / self.profile.writer_mount
        plan = self.command(root)
        self.assertEqual((plan["state"], plan["puts"]), ("ready_to_copy", 0))
        self.assertFalse(plan["reclaim_eligible"])
        self.assertEqual(list(dest.iterdir()), [])
        self.assertEqual(plan["writer"]["device"], spool.stat().st_dev)
        result = self.command(root, COPY)
        stored = sum(p.stat().st_size for p in dest.iterdir())
        self.assertEqual(result["stored_bytes"], stored)
        self.assertEqual(plan["planned_put_bytes"], stored)
        self.assertEqual(result["put_bytes"], stored)
        self.assertEqual((result["puts"], result["gets"]), (4, 8))
        self.assertTrue(result["reclaim_eligible"])
        stamps = {p: p.stat().st_mtime_ns for p in dest.iterdir()}
        repeat = self.command(root, COPY)
        self.assertEqual((repeat["gets"], repeat["puts"], repeat["put_bytes"]), (4, 0, 0))
        self.assertEqual(stamps, {p: p.stat().st_mtime_ns for p in dest.iterdir()})
        self.assertTrue(self.command(root)["reclaim_eligible"])
        self.assertEqual(plan["local_bytes"], sum(p.stat().st_size for p in
                                                 (spool / self.profile.identity).iterdir()))
        spool.rename(root / "withheld")
        self.command(root, code=2)
        restored = self.command(root, "--restore")
        self.assertEqual(restored["restored"], result["restored"])
        self.assertFalse(restored["reclaim_eligible"])
        # Also replay directly off disk through the stock reader with no fixture adapter.
        history = reader.load_archive(archive.LocalObjectStore(root / "private"), use_checkpoint=False)
        items = reader.as_of(history, restored["restored"]["archived_at"], mode="archive")["items"]
        self.assertEqual([i["revision_id"] for i in items], [result["restored"]["revision_id"]])

    def test_automatic_index_repair_without_copy_or_local_data(self):
        first = self.invoke(COPY)
        db_path = self.root / projection.DATABASE
        self.assertEqual(first["projection"], "repaired")
        stamp = db_path.stat().st_mtime_ns
        self.assertEqual(self.invoke(COPY)["projection"], "current")
        self.assertEqual(db_path.stat().st_mtime_ns, stamp)
        with closing(sqlite3.connect(db_path)) as db:
            row = db.execute("SELECT * FROM drain_receipts").fetchone()
            self.assertEqual(row, (first["profile"], first["run_id"], first["receipt_key"],
                                   first["manifest_sha256"], first["restored"]["archived_at"]))
            db.execute("DELETE FROM drain_receipts")
            db.commit()
        self.assertEqual(self.invoke()["projection"], "missing")
        replay = self.command(self.root, COPY)
        self.assertEqual((replay["projection"], replay["puts"]), ("repaired", 0))
        with closing(sqlite3.connect(db_path)) as db:
            db.execute("UPDATE drain_receipts SET receipt_key='stale'")
            db.commit()
        self.spool.rename("withheld")
        self.assertEqual(self.invoke("--restore")["projection"], "stale")
        fixed = self.command(self.root, "--replay-index")
        self.assertEqual((fixed["puts"], fixed["gets"], fixed["projection"]), (0, 4, "repaired"))
        self.assertFalse(fixed["reclaim_eligible"])
        db_path.rename("withheld-index")
        self.assertEqual(self.invoke("--replay-index")["projection"], "repaired")
        with closing(sqlite3.connect(db_path)) as db:
            self.assertEqual(db.execute("SELECT * FROM drain_receipts").fetchall(), [row])

    def test_d1_outage_does_not_invalidate_archive_or_mask_corruption(self):
        with mock.patch.object(sqlite3, "connect", side_effect=sqlite3.OperationalError):
            result = self.invoke(COPY)
            self.assertTrue(result["reclaim_eligible"])
            self.assertEqual(result["projection"], "unavailable")
        self.assertEqual(self.invoke(COPY)["projection"], "repaired")
        receipt = self.dest / "commit.json"
        receipt.write_bytes(b"wrong")
        self.invoke("--replay-index", code=2)
        self.invoke(code=2)

    def test_index_symlink_never_written(self):
        before = self.source.read_bytes()
        (self.root / projection.DATABASE).symlink_to(self.source.absolute())
        self.assertEqual(self.invoke(COPY)["projection"], "unavailable")
        self.assertEqual(self.source.read_bytes(), before)

    def test_source_removed_while_reading_and_remote_replaced_after_readback(self):
        original = fixture.PrivateRunStore.get_versioned

        def disappear(store, key):
            result = original(store, key)
            if key.endswith("observations.jsonl.gz"):
                self.source.rename("withheld")
            return result

        with mock.patch.object(fixture.PrivateRunStore, "get_versioned", disappear):
            self.invoke(COPY, code=2)
        self.assertFalse(list(self.dest.iterdir()))
        self.root = Path(fixture.initialize(self.profile))
        self.dest = self.root / "private" / self.profile.prefix

        def damage(store, key):
            result = original(store, key)
            if key.endswith("manifest.json") and result:
                (self.dest / "observations.jsonl.gz").write_bytes(b"changed")
            return result

        with mock.patch.object(fixture.PrivateRunStore, "get_versioned", damage):
            self.invoke(COPY, code=2)
        self.assertFalse((self.dest / "commit.json").exists())

    def test_no_live_expiry_or_delete_flags(self):
        for flag in ("--live", "--expire", "--delete", "--copy", "--feed", "--bucket"):
            self.command(self.root, flag, code=2)
        self.assertFalse(list(self.dest.iterdir()))

    def test_banana_pressure_is_on_data(self):
        before, after = self.command("--banana")["simulated_writer_samples"]
        self.assertEqual((before["mount"], after["mount"]), ("/data", "/data"))
        self.assertTrue(before["ready"])
        self.assertFalse(after["ready"])
        for path in ("/tmp", "/data/../tmp", "/data/nested/file", "/data2"):
            with self.assertRaises(core.Hold):
                fixture.writer_capacity(path, {"/data": (999999, 100), "/tmp": (999999, 100),
                                                "/data/nested": (999999, 100)})
        self.assertFalse(fixture.writer_capacity("/data/file", {"/data": (999999, 0)})["ready"])

    def test_fail_closed_policy_and_mount(self):
        raw = self.seal.read_bytes()
        for patch in (dict(active=True), dict(owner="unknown"), dict(state="open"),
                      dict(pending=True), dict(verified=False), dict(pinned=True),
                      dict(holds=["rollback"]), dict(holds=["quarantine"]), dict(holds=["sole-copy"]),
                      dict(expire_after=0), dict(retention="aged"), dict(rights="raw-news"),
                      dict(verified=1)):
            with self.subTest(patch=patch):
                seal = json.loads(raw)
                seal["policy"].update(patch)
                self.seal.write_bytes(archive.encode_json(seal))
                with mock.patch.object(fixture, "snapshot", side_effect=AssertionError("read held source")):
                    self.invoke(COPY, code=2)
        seal = json.loads(raw)
        seal["source"]["mount"][0] += 1
        self.seal.write_bytes(archive.encode_json(seal))
        self.invoke(COPY, code=2)
        self.assertFalse(list(self.dest.iterdir()))

    def test_escape_symlinks_and_hard_links(self):
        self.command("../" + self.root.name, COPY, code=2)
        self.command(str(self.root.absolute()), COPY, code=2)
        for target in (self.root, self.root / "private", self.dest, self.spool, self.source, self.seal):
            with self.subTest(target=target):
                saved = target.with_suffix(".aside")
                target.rename(saved)
                target.symlink_to(saved.absolute())
                self.invoke(COPY, code=2)
                target.unlink()
                saved.rename(target)
        Path("alias").hardlink_to(self.source)
        self.invoke(COPY, code=2)
        self.assertFalse(list(self.dest.iterdir()))

    def test_destination_pressure_and_bad_index_root(self):
        real = fixture.space

        def full(fd, mount, profile):
            status = real(fd, mount, profile)
            if mount == "private":
                status.update(ready=False, free_bytes=0)
            return status

        with mock.patch.object(fixture, "space", full):
            self.assertEqual(self.invoke(COPY, code=2)["reason"], "capacity hold")
        self.assertFalse(list(self.dest.iterdir()))
        self.invoke(COPY)
        (self.root / "fixture.json").write_bytes(b"{}")
        self.invoke("--replay-index", code=2)

    def test_untrusted_spool_and_schema(self):
        draft = self.spool / "manifest.draft.json"
        raw = draft.read_bytes()
        for patch in (dict(schema_version="unsupported"), dict(run_id="../other"),
                      dict(objects={"observations": {"key": "../../escape"}})):
            draft.write_bytes(archive.encode_json(dict(json.loads(raw), **patch)))
            self.invoke(COPY, code=2)
        draft.write_bytes(raw)
        self.source.write_bytes(self.source.read_bytes()[:-3])
        self.invoke(COPY, code=2)
        self.source.write_bytes(b"x" * (self.profile.max_chunk + 1))
        self.assertEqual(self.invoke(COPY, code=2)["reason"], "size limit")
        self.assertFalse(list(self.dest.iterdir()))

    def test_during_copy_replace_even_with_identical_bytes(self):
        original = fixture.PrivateRunStore.put_if_absent

        def replace_file(store, *args):
            created = original(store, *args)
            copy = Path("other")
            copy.write_bytes(self.source.read_bytes())
            copy.replace(self.source)
            return created

        with mock.patch.object(fixture.PrivateRunStore, "put_if_absent", replace_file):
            self.invoke(COPY, code=2)
        self.assertFalse((self.dest / "manifest.json").exists())

    def test_disappearing_source_and_late_pin(self):
        original = fixture.PrivateRunStore.get_versioned

        def change(store, key):
            result = original(store, key)
            if key.endswith("commit.json") and result:
                self.seal.write_bytes(b'{"pinned":true}')
            return result

        with mock.patch.object(fixture.PrivateRunStore, "get_versioned", change):
            self.invoke(COPY, code=2)
        self.assertTrue((self.dest / "commit.json").exists())
        self.assertTrue(self.source.exists())
        self.source.rename("withheld")
        self.invoke(COPY, code=2)

    def test_writer_fence_and_real_process_lock(self):
        with fixture.directory_cwd(str(self.root)):
            self.assertEqual(self.command(self.root, COPY, code=2)["reason"], "BlockingIOError")
        for key in (archive.LEASE_KEY, fixture.FENCE_KEY):
            marker = self.root / "private" / key
            marker.parent.mkdir(exist_ok=True)
            marker.write_bytes(b"unknown")
            self.invoke(COPY, code=2)
            marker.rename("held-" + marker.name)
        self.assertFalse(list(self.dest.iterdir()))

    def test_low_cap_keeps_release_allowance(self):
        plan = self.invoke()
        meter = plan["meter"]
        amount = (meter["other_stored_bytes"] + meter["reserved_bytes"] + meter["uncertain_bytes"]
                  + meter["recovery_bytes"] + plan["planned_put_bytes"])
        self.assertGreater(meter["monthly_put_bytes"], amount)
        for cap, limit in ((amount - 1, 1000), (amount, 36)):
            self.meter.write_bytes(archive.encode_json(dict(meter, cap_bytes=cap, request_limit=limit)))
            self.invoke(COPY, code=2)
            self.assertFalse(list(self.dest.iterdir()))
        self.meter.write_bytes(archive.encode_json(dict(meter, cap_bytes=amount, request_limit=37)))
        self.assertTrue(self.invoke(COPY)["reclaim_eligible"])

    def test_remote_same_size_conflict_and_missing_committed_blob(self):
        self.invoke(COPY)
        item = self.dest / self.source.name
        wrong = b"x" * item.stat().st_size
        item.write_bytes(wrong)
        self.invoke(COPY, code=2)
        self.assertEqual(wrong, item.read_bytes())
        item.rename("aside")
        self.invoke(COPY, code=2)
        self.assertFalse(item.exists())
        item.symlink_to(self.source.absolute())
        self.invoke(COPY, code=2)

    def test_lost_response_resume_each_boundary(self):
        original = fixture.PrivateRunStore.put_if_absent

        def interrupt(store, *args):
            original(store, *args)
            raise ConnectionError("lost acknowledgement")

        with mock.patch.object(fixture.PrivateRunStore, "put_if_absent", interrupt):
            for count in range(1, 5):
                result = self.invoke(COPY, code=2)
                self.assertEqual(len(list(self.dest.iterdir())), count)
                self.assertGreater(result["in_doubt_bytes"], 0)
                self.assertTrue(self.source.exists())
        self.assertEqual(self.invoke(COPY)["puts"], 0)

    def test_readback_absent_forbidden_or_failed(self):
        original = fixture.PrivateRunStore.get_versioned

        def fail(store, key):
            result = original(store, key)
            if result and key.endswith(suffix):
                if error:
                    raise error
                return None
            return result

        for suffix, error in (("observations.jsonl.gz", None),
                              ("classifications.jsonl.gz", PermissionError("403")),
                              ("manifest.json", OSError("failed")), ("commit.json", None)):
            with mock.patch.object(fixture.PrivateRunStore, "get_versioned", fail):
                result = self.invoke(COPY, code=2)
                self.assertGreater(result["in_doubt_bytes"], 0)
                self.assertTrue(self.source.exists())
        self.assertEqual(self.invoke(COPY)["puts"], 0)

    def test_transient_reads_back_off_once(self):
        with mock.patch.object(fixture.PrivateRunStore, "get_versioned", side_effect=TimeoutError), \
                mock.patch.object(core.time, "sleep") as delay:
            result = self.invoke(COPY, code=2)
            self.assertEqual((result["gets"], result["puts"]), (2, 0))
            delay.assert_called_once_with(0.05)
        self.assertTrue(self.invoke(COPY)["reclaim_eligible"])


if __name__ == "__main__":
    unittest.main()
