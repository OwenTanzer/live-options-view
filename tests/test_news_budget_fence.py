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
from market_data.news.archive import CasOutcome, LocalObjectStore, R2ObjectStore

CONFIG = Path(__file__).resolve().parents[1] / "market_data/news/deploy/news-pilot.json"
STAMP = "2026-12-13T20:15:00.123456+00:00"
NOW = datetime.fromisoformat(STAMP)
OWNER = "0" * 32
BUCKET = "private-news-fixture"
ENDPOINT = "https://fixture.invalid"
ETAG = '"fixture-claim"'
IDLE = json.dumps({"state": "idle", "previous_owner": OWNER}).encode()


class MeteredLocal(LocalObjectStore):
    def __init__(self, root, db, prepaid):
        super().__init__(root)
        self.ops = []
        self.prepaid = prepaid
        self.hooks = {}
        events = SimpleNamespace(register=self.register, register_last=self.register)
        client = SimpleNamespace(meta=SimpleNamespace(endpoint_url=ENDPOINT, events=events))
        self.reserve = budget.install(client, db, clock=lambda: NOW, fence_bucket=BUCKET)

    def register(self, name, hook):
        self.hooks[name] = hook

    def charge(self, op, key, body=b"", etag=None):
        request = SimpleNamespace(url=f"{ENDPOINT}/{BUCKET}/{key}",
                                  headers={"Content-Length": str(len(body)), "If-Match": etag},
                                  method="PUT" if op == "PutObject" else "GET")
        if op == "PutObject":
            self.hooks["before-call.s3.PutObject"](params=dict(vars(request), body=body))
        self.hooks["before-send.s3"](request, f"before-send.s3.{op}")
        self.ops.append((op, key, len(body)))

    def reserve_fence_cleanup(self, key, owner, body):
        from contextlib import nullcontext

        return self.reserve(key, owner, body) if self.prepaid else lambda claim: nullcontext()

    def put_if_match(self, key, data, etag):
        self.charge("PutObject", key, data, etag)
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
            bind = store.reserve_fence_cleanup(launch.FENCE_KEY, OWNER, IDLE)
            with bind(CasOutcome("applied", ETAG)):
                store.charge("PutObject", launch.FENCE_KEY, IDLE, ETAG)
                with self.assertRaises(budget.BudgetExhausted):
                    store.charge("PutObject", launch.FENCE_KEY, IDLE, ETAG)
            self.assertEqual(self.usage(path), {"2026-12": budget.PUT_COST, "bytes": len(IDLE)})

    def test_actual_sdk_only_sends_exact_owned_private_conditional_release(self):
        import boto3
        from botocore.awsrequest import AWSResponse
        from botocore.config import Config

        class EmptyResponse:
            def stream(self, amt=1024, decode_content=False):
                yield b""

        requests = []

        def recorder(req):
            requests.append((req.method, req.url, req.headers.get("If-Match")))
            return AWSResponse(req.url, 200, {"ETag": '"idle-verified"'}, EmptyResponse())

        cas = boto3.client("s3", endpoint_url=ENDPOINT, region_name="auto",
                           aws_access_key_id="test", aws_secret_access_key="local-fixture",
                           config=Config(retries={"total_max_attempts": 1}, s3={"addressing_style": "path"}))
        try:
            with tempfile.TemporaryDirectory() as root:
                path = Path(root) / "meter.sqlite"
                reserve = budget.install(cas, path, clock=lambda: NOW, fence_bucket=BUCKET)
                store = R2ObjectStore(cas, BUCKET, cas_client=cas, cas_budget=reserve)
                valid = {"Bucket": BUCKET, "Key": launch.FENCE_KEY, "Body": IDLE, "IfMatch": ETAG}
                bad_body = IDLE.replace(OWNER.encode(), b"1" * len(OWNER))
                alternatives = [
                    dict(valid, Bucket="different-news-bucket"),
                    dict(valid, Key="different/" + launch.FENCE_KEY),
                    dict(valid, Body=bad_body),
                    dict(valid, IfMatch='"different-version"'),
                    {k: v for k, v in dict(valid, IfNoneMatch="*").items() if k != "IfMatch"},
                ]
                with mock.patch.object(cas._endpoint.http_session, "send", side_effect=recorder):
                    for altered in alternatives:
                        bind = store.reserve_fence_cleanup(launch.FENCE_KEY, OWNER, IDLE)
                        with bind(CasOutcome("applied", ETAG)):
                            with self.assertRaises(budget.BudgetExhausted):
                                cas.put_object(**altered)
                    self.assertEqual(requests, [])
                    with self.assertRaises(ValueError):
                        store.reserve_fence_cleanup(launch.FENCE_KEY, OWNER, bad_body)
                    bind = store.reserve_fence_cleanup(launch.FENCE_KEY, OWNER, IDLE)
                    with self.assertRaises(ValueError):
                        bind(CasOutcome("ambiguous", ETAG))
                    with bind(CasOutcome("applied", ETAG)):
                        self.assertEqual(store.put_if_match(launch.FENCE_KEY, IDLE, ETAG).status, "applied")
                        with self.assertRaises(budget.BudgetExhausted):
                            cas.put_object(**valid)
                    with self.assertRaises(ValueError):
                        bind(CasOutcome("applied", ETAG))
                self.assertEqual(requests, [("PUT", f"{ENDPOINT}/{BUCKET}/{launch.FENCE_KEY}", ETAG.encode())])
                allotments = len(alternatives) + 1
                self.assertEqual(self.usage(path), {"2026-12": allotments * budget.PUT_COST,
                                                   "bytes": allotments * len(IDLE)})
                # Catch leaked sqlite connections where open files cannot be unlinked.
                path.unlink()
        finally:
            cas.close()

    def test_reproduces_budget_exhaustion_stranding_fence_without_reserve(self):
        self.exercise(False)

    def test_prepaid_release_keeps_fence_idle_at_unchanged_cap(self):
        self.exercise(True)


if __name__ == "__main__":
    unittest.main()
