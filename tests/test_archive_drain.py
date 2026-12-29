"""Offline tests. Every mutated path belongs to this test's TemporaryDirectory."""
from contextlib import closing, redirect_stdout
import io
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

if sys.platform != "linux" or sys.version_info < (3, 11):
    raise unittest.SkipTest("archive drain fixture requires Linux and Python 3.11+")

from contextlib import chdir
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
            db.execute("UPDATE drain_receipts SET committed_at='stale'")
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

    def test_different_receipt_or_digest_quarantined_even_on_replay(self):
        self.invoke(COPY)
        with closing(sqlite3.connect(self.root / projection.DATABASE)) as db:
            for column in ("receipt_key", "manifest_sha256"):
                original = db.execute("SELECT * FROM drain_receipts").fetchone()
                db.execute(f"UPDATE drain_receipts SET {column}='different'")
                db.commit()
                for flag in (COPY, "--replay-index"):
                    report = self.command(self.root, flag, code=2)
                    self.assertEqual(report["projection"], "conflict")
                    self.assertEqual(db.execute(f"SELECT {column} FROM drain_receipts").fetchone(),
                                     ("different",))
                db.execute("UPDATE drain_receipts SET receipt_key=?, manifest_sha256=?", original[2:4])
                db.commit()

    def test_racing_insert_cannot_replace_conflicting_identity(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute(projection.CREATE)
            db.execute(projection.UPSERT, ("p", "id", "first", "digest", "then"))
            db.execute(projection.UPSERT, ("p", "id", "second", "digest", "now"))
            self.assertEqual(db.execute(projection.LOOKUP, ("p", "id")).fetchone()[2:],
                             ("first", "digest", "then"))

    def test_lost_create_race_stops_after_verified_readback(self):
        original = fixture.PrivateRunStore.put_if_absent

        def compete(store, *args):
            original(store, *args)
            return False

        with mock.patch.object(fixture.PrivateRunStore, "put_if_absent", compete):
            result = self.invoke(COPY, code=2)
        self.assertEqual(result["creates"], [])
        self.assertEqual(result["create_races"], [next(iter(self.profile.files))])
        self.assertEqual((result["gets"], result["in_doubt_bytes"]), (5, 0))
        self.assertEqual(self.invoke(COPY)["puts"], 3)

    def test_unexpected_sdk_error_keeps_durable_pending_record(self):
        with mock.patch.object(fixture.PrivateRunStore, "put_if_absent",
                               side_effect=RuntimeError("must not leak")):
            result = self.invoke(COPY, code=2)
        self.assertNotIn("must not leak", str(result))
        self.assertGreater(result["in_doubt_bytes"], 0)
        again = self.command(self.root, COPY, code=2)
        self.assertEqual(again["ledger"]["unsettled_bytes"], result["in_doubt_bytes"])
        self.assertEqual(again["puts"], 0)
        self.assertFalse(list(self.dest.iterdir()))

    def test_atomic_prepayment_survives_process_exit_and_retains_release(self):
        self.meter.write_bytes(archive.encode_json(dict(fixture.METER, request_limit=37)))
        result = self.command(self.root, COPY)
        self.assertEqual(result["ledger"]["requests_prepaid"], 13)
        self.assertEqual(result["ledger"]["attempted_bytes"], result["stored_bytes"])
        self.assertEqual(result["ledger"]["unsettled_bytes"], 0)
        again = self.command(self.root, COPY, code=2)
        self.assertEqual(again["reason"], "request reserve exhausted")
        self.assertNotIn("gets", again)

    def test_torn_ledger_blocks_before_any_send(self):
        (self.root / fixture.Ledger.name).write_bytes(b"[")
        self.assertEqual(self.invoke(COPY, code=2)["reason"], "torn ledger")
        self.assertFalse(list(self.dest.iterdir()))

    def test_restore_calls_real_r2_reader_with_four_exact_keys(self):
        self.invoke(COPY)
        original = archive.R2ObjectStore.get_versioned
        with mock.patch.object(archive.R2ObjectStore, "get_versioned",
                               autospec=True, side_effect=original) as gets:
            self.assertEqual(self.invoke("--restore")["restored"]["items"], 1)
        self.assertEqual([c.args[1] for c in gets.call_args_list], list(self.profile.files))

    def test_adapter_denies_403_excess_bytes_and_repeated_key(self):
        class Denied(Exception):
            response = {"Error": {"Code": "403"}}

        client = mock.Mock()
        key = next(iter(self.profile.files))
        client.get_object.side_effect = Denied
        store = fixture.ExactReads(client, "fixture-private", self.profile)
        with self.assertRaises(Denied):
            store.get_versioned(key)
        with self.assertRaises(core.Hold):
            store.get_versioned(key)
        client.get_object.assert_called_once()
        client.get_object.side_effect = None
        stream = io.BytesIO(b"x" * 65537)
        client.get_object.return_value = dict(Body=stream, ContentLength=65537, ETag="ignored")
        with self.assertRaises(core.Hold):
            fixture.ExactReads(client, "fixture-private", self.profile).get_versioned(key)
        self.assertTrue(stream.closed)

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

    def test_boolean_request_counts_never_reach_ledger_arithmetic(self):
        for value in (True, False):
            with self.subTest(value=value):
                root = Path(self.command("--init-fixture")["fixture"])
                meter = dict(fixture.METER, monthly_requests=value)
                (root / "meter.json").write_bytes(archive.encode_json(meter))
                result = self.command(root, COPY, code=2)
                self.assertEqual(result["reason"], "invalid meter")
                self.assertEqual((root / fixture.Ledger.name).stat().st_size, 0)
                self.assertFalse(list((root / "private" / self.profile.prefix).iterdir()))

    def check_pressure(self, after, mounts, free, inodes):
        self.root = Path(fixture.initialize(self.profile))
        dest = self.root / "private" / self.profile.prefix
        original = fixture.space

        def sample(fd, mount, profile):
            if mount in mounts and len(list(dest.iterdir())) >= after:
                return core.capacity(mount, free, inodes, peak=profile.max_chunk,
                                     backlog=profile.backlog, recovery=profile.recovery)
            return original(fd, mount, profile)

        with mock.patch.object(fixture, "space", sample):
            result = self.invoke(COPY, code=2)
        self.assertEqual(result["reason"], "capacity hold")
        self.assertEqual(result["puts"], after)
        self.assertEqual(len(list(dest.iterdir())), after)
        self.assertEqual(result["eligible_bytes"], 0)
        self.assertEqual(result["protected_bytes"], result["local_bytes"])
        for key, mount in (("destination", "private"), ("writer", self.profile.writer_mount)):
            latest = result[key]
            self.assertEqual(latest["ready"], mount not in mounts)
            if mount in mounts:
                self.assertEqual((latest["free_bytes"], latest["free_inodes"]), (free, inodes))
        self.assertFalse((self.root / projection.DATABASE).exists())
        self.assertEqual(self.invoke(COPY)["puts"], 4 - after)

    def test_pressure_mid_copy_refreshes_both_filesystems(self):
        self.check_pressure(1, {"private", self.profile.writer_mount}, 143360, 15)
        self.check_pressure(1, {"private"}, 143360, 16)
        self.check_pressure(2, {self.profile.writer_mount}, 229376, 15)

    def test_pressure_after_receipt_prevents_projection_and_eligibility(self):
        self.check_pressure(4, {"private"}, 143360, 15)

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
            self.root = Path(fixture.initialize(self.profile))
            self.dest = self.root / "private" / self.profile.prefix
            self.meter = self.root / "meter.json"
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
