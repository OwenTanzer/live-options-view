"""Rotate real generated snapshots on local stores, then recover without the writer."""
import json
from unittest.mock import patch

from test_news_publish import Base, INDEX
from market_data.news import publish as pub


class BuildHistory(Base):
    def setUp(self):
        super().setUp()
        self.cfg["retention"]["snapshots"] = 5
        first = self.cycle("2026-11-09T10:05:00Z")["publication"]
        self.gen = first["gen_id"]
        self.prefix = pub.SNAPSHOT_PREFIX + self.gen + "/"
        self.receipt, = self.private.list(pub.RECEIPT_PREFIX)
        self.commit = pub._commit_key(first["commit"])
        self.snapshot = {key: self.private.get(key) for key in self.private.list(self.prefix)}
        self.manifest = self.snapshot[self.prefix + "snapshot.json"]
        self.key = pub._build_key(self.gen, self.manifest)
        self.expected = self.public_files()
        self.expected[INDEX] = self.raw_public.get(INDEX)

    def rotate(self):
        report = pub.PublishReport("next", "publish")
        removed = pub._prune_snapshots(self.private, 0, set(), report)
        return removed, report

    def assert_held(self):
        removed, report = self.rotate()
        self.assertFalse(removed)
        self.assertEqual(report.snapshot_hold["gen"], self.gen)
        self.assertEqual({key: self.private.get(key) for key in self.snapshot}, self.snapshot)

    def test_sixth_publish_exact_replay_from_three_private_objects(self):
        for when in ("10:20", "10:35", "10:50", "11:05", "11:20"):
            out = self.fresh_cycle(f"2026-11-09T{when}:00Z")
        self.assertEqual(out["publication"]["archived_build"], self.key)
        self.assertEqual(out["publication"]["snapshots_pruned"], [self.gen])
        self.assertEqual(len(pub.snapshot_ids(self.private)), 5)
        self.assertFalse(self.private.list(self.prefix))
        isolated = pub.LocalObjectStore(self.tmp / "isolated")
        for key in (self.key, self.receipt, self.commit):
            isolated.put(key, self.private.get(key))
        manifest, files = pub._unpack_build(self.gen, self.key, isolated.get(self.key))
        self.assertEqual(manifest, self.manifest)
        self.assertEqual({self.prefix + k: v for k, v in files.items()},
                         {k: v for k, v in self.snapshot.items() if k != self.prefix + "snapshot.json"})
        stamp, restored = pub.historical_publication(isolated, self.key, self.receipt)
        self.assertEqual(stamp, json.loads(isolated.get(self.receipt))["at"])
        self.assertEqual(restored, self.expected)  # includes the original index nonce
        self.assertNotEqual(restored[INDEX], self.raw_public.get(INDEX))
        raw = isolated.get(self.receipt)
        changed = dict(json.loads(raw), at="2026-11-10T10:05:00Z")
        isolated.put(self.receipt, pub.encode_json(changed))
        with self.assertRaises(pub.PublishError):
            pub.historical_publication(isolated, self.key, self.receipt)
        isolated.put(self.receipt, raw)
        record = json.loads(isolated.get(self.commit))
        record["body_sha256"] = "0" * 64
        isolated.put(self.commit, pub.encode_json(record))
        with self.assertRaises(pub.PublishError):
            pub.historical_publication(isolated, self.key, self.receipt)
        isolated.delete(self.receipt)
        with self.assertRaises(pub.PublishError):
            pub.historical_publication(isolated, self.key, self.receipt)

    def test_failed_readback_holds_snapshot_without_blocking_new_publish(self):
        self.cfg["retention"]["snapshots"] = 2
        self.fresh_cycle("2026-11-09T10:20:00Z")
        read = self.private.get

        def fail(key):
            data = read(key)
            if key == self.key and data:
                raise PermissionError("403")
            return data

        with patch.object(self.private, "get", fail):
            out = self.fresh_cycle("2026-11-09T10:35:00Z")
        self.assertEqual(out["status"], "published")
        self.assertEqual(out["publication"]["snapshot_hold"]["gen"], self.gen)
        self.assertEqual(len(pub.snapshot_ids(self.private)), 3)
        self.assertEqual({key: read(key) for key in self.snapshot}, self.snapshot)

    def test_bad_create_and_collision_keep_source(self):
        with patch.object(self.private, "put_if_absent", return_value=True):
            self.assert_held()
        self.private.put(self.key, b"corrupt")
        self.assert_held()
        self.assertEqual(self.private.get(self.key), b"corrupt")

    def test_interrupted_rotation_resumes_without_another_put(self):
        pub._preserve_build(self.private, self.gen)
        self.private.delete(self.prefix + pub.BUILDER_INDEX)
        with patch.object(self.private, "put_if_absent", side_effect=AssertionError("duplicate PUT")) as put:
            removed, _ = self.rotate()
            put.assert_not_called()
        self.assertEqual(removed, [self.gen])
        self.assertEqual(pub.historical_publication(self.private, self.key, self.receipt)[1], self.expected)

    def test_changed_source_after_copy_refuses_reclaim(self):
        pub._preserve_build(self.private, self.gen)
        key = self.prefix + pub.BUILDER_INDEX
        self.snapshot[key] = b"changed"
        self.private.put(key, self.snapshot[key])
        self.assert_held()

    def test_untracked_data_never_removed(self):
        self.private.put(self.prefix + "unique", b"retain")
        self.assert_held()
        self.assertEqual(self.private.get(self.prefix + "unique"), b"retain")

    def test_source_drift_after_create(self):
        create = self.private.put_if_absent

        def race(key, data, *args):
            result = create(key, data, *args)
            changed = self.prefix + pub.BUILDER_INDEX
            self.snapshot[changed] = b"new evidence"
            self.private.put(changed, self.snapshot[changed])
            return result

        with patch.object(self.private, "put_if_absent", race):
            self.assert_held()

    def test_conflicting_conditional_create(self):
        def conflict(key, data, *args):
            self.private.put(key, data[:-8])
            return False

        with patch.object(self.private, "put_if_absent", conflict):
            self.assert_held()

    def test_missing_source_without_durable_copy(self):
        missing = self.prefix + pub.BUILDER_INDEX
        del self.snapshot[missing]
        self.private.delete(missing)
        self.assert_held()
        self.assertIsNone(self.private.get(self.key))

    def rotation_fault(self, fault):
        for when in ("10:20", "10:35", "10:50", "11:05"):
            self.fresh_cycle(f"2026-11-09T{when}:00Z")
        original_list, original_delete = self.private.list, self.private.delete
        seen, deletes = [], []

        def fail():
            nonce = pub.commit_nonce_of(self.raw_public.get(INDEX))
            matches = [k for k in original_list(pub.RECEIPT_PREFIX)
                       if json.loads(self.private.get(k))["commit"] == nonce]
            seen.append((nonce, matches))
            raise PermissionError("retention fault")

        def listing(prefix):
            if fault == "list" and prefix == pub.SNAPSHOT_PREFIX:
                fail()
            return original_list(prefix)

        def delete(key):
            if key.startswith(self.prefix):
                deletes.append(key)
                if len(deletes) == fault:
                    fail()
            return original_delete(key)

        with patch.object(self.private, "list", listing), patch.object(self.private, "delete", delete):
            sixth = self.fresh_cycle("2026-11-09T11:20:00Z")
        self.assertEqual(sixth["status"], "published")
        report = sixth["publication"]
        self.assertEqual(report["snapshot_hold"]["reason"], "PermissionError")
        self.assertFalse(report["snapshots_pruned"])
        (nonce, (receipt,)), = seen
        self.assertEqual(nonce, report["commit"])
        self.assertEqual(len(original_list(pub.RECEIPT_PREFIX)), 6)
        self.assertEqual(len(original_list(self.prefix)), len(self.snapshot) - int(fault == 2))
        served = self.public_files()
        served[INDEX] = self.raw_public.get(INDEX)
        seventh = self.fresh_cycle("2026-11-09T11:35:00Z")
        self.assertEqual(seventh["publication"]["snapshots_pruned"], [self.gen])
        self.assertEqual(pub.historical_publication(self.private, self.key, self.receipt)[1], self.expected)
        key, _ = pub._preserve_build(self.private, report["gen_id"])
        isolated = pub.LocalObjectStore(self.tmp / "after-hold")
        for name in (key, receipt, pub._commit_key(nonce)):
            isolated.put(name, self.private.get(name))
        self.assertEqual(pub.historical_publication(isolated, key, receipt)[1], served)

    def test_sixth_snapshot_listing_failure(self):
        self.rotation_fault("list")

    def test_sixth_first_delete_failure(self):
        self.rotation_fault(1)

    def test_sixth_second_delete_failure(self):
        self.rotation_fault(2)
