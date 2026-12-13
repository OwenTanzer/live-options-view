"""The real launcher/budget hook, using only a local fake S3 request boundary."""
import json
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from market_data.news import budget, launch, publish
from market_data.news.archive import LocalObjectStore

CONFIG = Path(__file__).resolve().parents[1] / "market_data/news/deploy/news-pilot.json"
STAMP = "2026-12-13T20:15:00.123456+00:00"
NOW = datetime.fromisoformat(STAMP)
OWNER = "0" * 32


class MeteredLocal(LocalObjectStore):
    def __init__(self, root, db, prepaid):
        super().__init__(root)
        self.ops = []
        self.prepaid = prepaid
        client = SimpleNamespace(meta=SimpleNamespace(events=SimpleNamespace(register=self.register)))
        self.reserve = budget.install(client, db, clock=lambda: NOW)

    def register(self, _, hook):
        self.hook = hook

    def charge(self, op, key, body=b""):
        request = SimpleNamespace(url=f"https://fixture.invalid/bucket/{key}",
                                  headers={"Content-Length": str(len(body))})
        self.hook(request, f"before-send.s3.{op}")
        self.ops.append((op, key, len(body)))

    def reserve_fence_cleanup(self, key, body):
        from contextlib import nullcontext

        return self.reserve(key, len(body)) if self.prepaid else nullcontext()

    def put_if_match(self, key, data, etag):
        self.charge("PutObject", key, data)
        return super().put_if_match(key, data, etag)

    def get_versioned(self, key):
        self.charge("GetObject", key)
        return super().get_versioned(key)


class BudgetFence(unittest.TestCase):
    def usage(self, path):
        db = sqlite3.connect(path)
        try:
            return dict(db.execute("select period, amount from usage"))
        finally:
            db.close()

    def exercise(self, prepaid):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            db_path = folder / "budget.sqlite"
            src = MeteredLocal(folder / "store", db_path, prepaid)
            cfg = json.loads(CONFIG.read_bytes())
            cfg["active"] = True
            p = folder / "active_fixture_config.json"
            p.write_text(json.dumps(cfg))
            pending = json.dumps({"state": "running", "owner": OWNER, "at": STAMP}).encode()
            idle = json.dumps({"state": "idle", "previous_owner": OWNER}).encode()
            db = sqlite3.connect(db_path)
            db.execute("insert into usage values (?,?)", ("bytes", budget.STORAGE_ALLOWANCE - len(pending) - len(idle) - 2))
            db.commit()
            db.close()

            def simulated_child(_):
                # Without reserve, ordinary work can eat the bytes needed to
                # release. With reserve it may spend only its remaining 2.
                src.charge("PutObject", "ordinary", b"x" * (2 if prepaid else len(idle) + 2))
                with self.assertRaises(budget.BudgetExhausted):
                    src.charge("PutObject", "denied", b"x")
                return SimpleNamespace(pid=22, returncode=1)

            with (mock.patch.dict("os.environ", {"NEWS_ALLOW_BUCKET_WRITES": "1"}),
                  mock.patch.object(publish, "bucket_store_from_env", return_value=src),
                  mock.patch.object(launch, "_now", return_value=STAMP),
                  mock.patch.object(launch.uuid, "uuid4", return_value=SimpleNamespace(hex=OWNER)),
                  mock.patch.object(launch, "_spawn", side_effect=simulated_child) as spawn,
                  mock.patch.object(launch, "_group_alive", return_value=False)):
                reply = launch.launch(str(p), ["--live"])
                self.assertEqual(reply["outcome"], "cycle_failed" if prepaid else "fence_release_unconfirmed")
                self.assertEqual(json.loads(src.get(launch.FENCE_KEY))["state"], "idle" if prepaid else "running")
                before_next = self.usage(db_path)
                self.assertEqual(before_next["bytes"], budget.STORAGE_ALLOWANCE)
                self.assertEqual(before_next["2026-12"], 3 * budget.PUT_COST + 360 if prepaid else
                                 2 * budget.PUT_COST + 360)
                next_reply = launch.launch(str(p), ["--live"])
                self.assertEqual(next_reply["outcome"], "fence_unavailable" if prepaid else "fence_held")
                self.assertEqual(spawn.call_count, 1)
                self.assertEqual(self.usage(db_path)["bytes"], budget.STORAGE_ALLOWANCE)
                self.assertEqual(self.usage(db_path)["2026-12"], before_next["2026-12"] + 360)

    def test_cleanup_reservation_refuses_a_hidden_retry(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "meter.sqlite"
            store = MeteredLocal(Path(root) / "store", path, True)
            with store.reserve_fence_cleanup(launch.FENCE_KEY, b"idle"):
                store.charge("PutObject", launch.FENCE_KEY, b"idle")
                with self.assertRaisesRegex(budget.BudgetExhausted, "exactly one matching PUT"):
                    store.charge("PutObject", launch.FENCE_KEY, b"idle")
            self.assertEqual(self.usage(path), {"2026-12": budget.PUT_COST, "bytes": 4})

    def test_reproduces_budget_exhaustion_stranding_fence_without_reserve(self):
        self.exercise(False)

    def test_prepaid_release_keeps_fence_idle_at_unchanged_cap(self):
        self.exercise(True)


if __name__ == "__main__":
    unittest.main()
