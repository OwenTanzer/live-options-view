"""Only local stores. Exercise the one-shot CLI through fake systemctl and S3 boundaries."""
from contextlib import closing, redirect_stdout
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from market_data.news import archive, budget, launch, publish
from scripts import news_meter_host as host
from scripts.archive_drain.mediaflow import synthetic
from scripts.news_meter import DAY, Hold, digest, encode, usage

NOW = 1798502400
MONTH = datetime.fromtimestamp(NOW, timezone.utc).strftime("%Y-%m")
CONFIG = Path(__file__).resolve().parents[1] / "market_data/news/deploy/news-pilot.json"


class S3:
    def __init__(self, keys):
        self.keys, self.calls, self.hooks = keys, [], []
        self.meta = SimpleNamespace(events=self)

    def register(self, event, hook):
        self.hooks.append(hook)

    register_first = register

    def send(self, name):
        for hook in self.hooks:
            hook(request=SimpleNamespace(method="GET"), event_name="before-send.s3." + name)
        self.calls.append(name)

    def list_objects_v2(self, Bucket, ContinuationToken=None):
        self.send("ListObjectsV2")
        keys = sorted(self.keys)
        chunk = keys[:2] if not ContinuationToken else keys[2:]
        return dict(Name=Bucket, Prefix="", ContinuationToken=ContinuationToken or "",
                    KeyCount=len(chunk), Contents=[
            dict(Key=k, Size=len(self.keys[k]), ETag=archive.content_etag(self.keys[k])) for k in chunk],
            IsTruncated=not ContinuationToken, NextContinuationToken="" if ContinuationToken else "next")

    def list_multipart_uploads(self, Bucket):
        self.send("ListMultipartUploads")
        return dict(Bucket=Bucket, IsTruncated=False, Uploads=[dict(Key="part", UploadId="u")] if Bucket == "private" else [])

    def list_parts(self, **kwargs):
        self.send("ListParts")
        return dict(**kwargs, IsTruncated=False, Parts=[dict(PartNumber=1, Size=123, ETag="a")])

    def get_object(self, Bucket, Key, IfMatch):
        self.send("GetObject")
        body = self.keys[Key]
        if IfMatch != archive.content_etag(body):
            raise ValueError("conditional read failed")
        return dict(Body=BytesIO(body), ContentLength=len(body), ETag=IfMatch)


class Manager:
    proof_pid = proof_control = "0"
    proof_group = ""
    active, busy, proof, shadow = True, False, False, False

    def __init__(self, root):
        self.actions = []
        self.drop = root / "systemd/user/mediaflow-news.service.d/90-meter-hold.conf"

    def bus(self, command, **kwargs):
        assert command[0] == "busctl" and command[-1] == "Conditions"
        conditions = []
        if self.drop.exists() and not self.shadow:
            assert self.drop.read_bytes() == b"[Unit]\nConditionPathExists=!/\n"
            conditions.append(["ConditionPathExists", False, True, "/", 0])
        return SimpleNamespace(stdout=json.dumps({"data": conditions}))

    def __call__(self, op, *args):
        if op == "show":
            name = args[1]
            worker = name == "mediaflow-build-proof.service"
            active = self.proof if "build-proof" in name else name == "mediaflow-news.timer" and self.active
            drop = self.drop if name == "mediaflow-news.service" and self.drop.exists() else ""
            return "\n".join(["LoadState=loaded", "Id=" + name, "NeedDaemonReload=no",
                              f"FragmentPath={Path.home()}/.config/systemd/user/{name}", f"DropInPaths={drop}",
                              "ActiveState=" + ("active" if active else "inactive"), "UnitFileState=static",
                              "SubState=waiting", "Job=", "ControlGroup=" + (self.proof_group if worker else ""), "Triggers=mediaflow-news.service",
                              "MainPID=" + (self.proof_pid if worker else "99" if self.busy else "0"),
                              "ControlPID=" + (self.proof_control if worker else "0")])
        self.actions.append((op, args))
        if op in ("stop", "start"):
            self.active = op == "start"
        elif op != "daemon-reload":
            raise AssertionError(op)


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux systemd adapter")
class Host(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as tmp:
            args = ["--private", tmp + "/p", "--public", tmp + "/q", "--spool", tmp + "/s",
                    "--clock", "2026-11-16T12:00:00Z"]
            record = launch.launch(str(CONFIG), args)
            if record["outcome"] != "ok":
                raise AssertionError(record)
            cls.stores = []
            for sub in ("p", "q"):
                store = archive.LocalObjectStore(Path(tmp) / sub)
                cls.stores.append({k: store.get(k) for k in store.list("news")})

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        home = root
        self.enterContext(patch.dict(os.environ, HOME=str(home)))
        root = home / ".local/state/mediaflow-news"
        root.mkdir(parents=True)
        self.ledger, self.out, self.path = root / "budget.sqlite", root / "out", root / "plan"
        (root / "spool").mkdir()
        with closing(sqlite3.connect(self.ledger)) as db:
            db.execute("CREATE TABLE usage(period TEXT PRIMARY KEY, amount INTEGER NOT NULL)")
            db.executemany("INSERT INTO usage VALUES (?,?)", [("bytes", 14000000000), (MONTH, 150)])
            db.commit()
        self.ledger.chmod(0o600)
        private, public = deepcopy(self.stores)
        profile = synthetic()
        private.update(profile.files)
        head = json.loads(private[publish.HEAD_KEY])
        quarantines = {"q1": [3, ["a"]], "q2": [4, ["b"]]}
        for inc, (pages, attempts) in quarantines.items():
            head["incarnations"][inc] = dict(pages=pages, uploads={attempts[0]: {}})
        private[publish.HEAD_KEY] = encode(head).encode()
        app = home / ".local/share/mediaflow-news"
        worker = dict(ledger_inode=self.ledger.stat().st_ino, spool_inode=(root / "spool").stat().st_ino)
        for path in (app / "venv/bin/python", root / "pilot.json",
                     *(app / "repo/market_data/news" / f"{m}.py"
                       for m in ("launch", "__main__", "budget", "publish", "archive")),
                     *(home / ".config/systemd/user" / f"mediaflow-news.{ext}" for ext in ("service", "timer"))):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"fixture")
            worker[path.name] = sha256(path.read_bytes()).hexdigest()
        self.plan = dict(ledger=str(self.ledger), spool=str(root / "spool"), unit="mediaflow-news", worker=worker,
                         device=root.stat().st_dev, account="1"*32, buckets=["private", "public"],
                         at=NOW, expires=NOW + 450, charged=14000000000,
                         usage={"bytes": 14000000000, MONTH: 150},
                         prior=dict(at=NOW - DAY, after=12000000000, requests={MONTH: 100}),
                         policy=dict(quarantines=quarantines, pending={"ambiguous": 7000}, recovery_bytes=1000000),
                         anchor={k: [len(v), sha256(v).hexdigest()] for k, v in profile.files.items()})
        self.p, self.q, self.manager = S3(private), S3(public), Manager(root)
        for name, value in (("systemctl", self.manager),
                            ("PREFIX", profile.prefix), ("approve", self.approval)):
            self.enterContext(patch.object(host, name, value))
        self.enterContext(patch.object(host.time, "time", return_value=NOW))
        self.enterContext(patch.object(budget, "install", self.install))
        fake = {"boto3": SimpleNamespace(client=lambda *a, **kw: next(self.clients)),
                "botocore.config": SimpleNamespace(Config=lambda **kwargs: None)}
        self.clients = iter([self.p, self.q])
        self.enterContext(patch.dict(sys.modules, fake))
        # Only the adapter sees the expected runtime name. Redirect every filesystem
        # reference to that name into the disposable fixture before running main().
        runtime = f"/run/user/{os.getuid()}"
        self.events = root / "cgroup/proof/cgroup.events"
        self.events.parent.mkdir(parents=True)
        redirects = {runtime: root, "/proc": root / "proc", "/sys/fs/cgroup": root / "cgroup"}
        paths = self.enterContext(patch.object(host, "Path", side_effect=lambda p: redirects.get(p, Path(p))))
        paths.home.return_value = home
        self.enterContext(patch.object(host, "subprocess", SimpleNamespace(run=self.manager.bus)))
        self.enterContext(patch.dict(os.environ, {"NEWS_BUDGET_DB": str(self.ledger), "XDG_RUNTIME_DIR": runtime}))
        self.enterContext(patch.object(sys.stdin, "isatty", return_value=True))
        for scope in ("private", "public"):
            env = "NEWS_" + scope.upper() + "_R2_"
            for key, value in dict(BUCKET_NAME=scope, ACCOUNT_ID="1"*32, ACCESS_KEY_ID="fake",
                                   SECRET_ACCESS_KEY="fake").items():
                os.environ[env + key] = value

    real_install = staticmethod(budget.install)

    def install(self, client, path):
        self.real_install(client, path, clock=lambda: datetime.fromtimestamp(NOW, timezone.utc))

    def approval(self, path, deadline):
        return sha256(path.read_bytes()).hexdigest()

    def run_cli(self):
        self.path.write_text(encode(self.plan))
        with redirect_stdout(StringIO()) as out:
            host.main(["--apply-once", str(self.path), "--plan-sha256", digest(self.plan),
                       "--evidence", str(self.out)])
        return json.loads(out.getvalue())

    def unchanged(self):
        with closing(host.connect(self.ledger)) as db:
            self.assertEqual(usage(db)["bytes"], 14000000000)
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='news_meter_history'").fetchone())
        self.assertTrue(self.manager.active)
        self.assertFalse(self.manager.drop.parent.exists())

    def test_command(self):
        row = self.run_cli()
        stored = sum(len(x) for store in [self.p, self.q] for x in store.keys.values())
        self.assertEqual(row["after"], stored + 123 + 7000 + 7 * 262144 + 1000000)
        with closing(host.connect(self.ledger)) as db:
            self.assertEqual(usage(db), {"bytes": row["after"], MONTH: 150 + 14 * 4500 + 12 * 360})
            self.assertEqual(host.meter.latest(db), row)
        with closing(host.connect(self.out / "before.sqlite")) as db:
            self.assertEqual(usage(db), self.plan["usage"])
        self.assertEqual(self.manager.actions, [("stop", ("mediaflow-news.timer",)), ("daemon-reload", ()),
                                               ("daemon-reload", ()), ("start", ("mediaflow-news.timer",))])
        self.assertEqual(json.loads((self.out / "released.json").read_text())["SubState"], "waiting")
        self.assertEqual(json.loads((self.out / "proof.json").read_text())["replay"]["items"], 1)
        with self.assertRaises(FileExistsError):
            self.run_cli()

    def test_not_due(self):
        self.plan["prior"]["after"] = 13900000000
        with self.assertRaises(Hold):
            self.run_cli()
        self.assertFalse(self.manager.actions)
        self.unchanged()

    def test_busy(self):
        self.manager.busy = True
        with self.assertRaises(Hold):
            self.run_cli()
        self.assertFalse(self.p.calls)
        self.unchanged()

    def test_fence(self):
        self.p.keys[budget.FENCE_KEY] = b'{"state":"held"}'
        with self.assertRaises(Hold):
            self.run_cli()
        self.unchanged()

    def test_anchor(self):
        self.plan["anchor"][next(iter(self.plan["anchor"]))][1] = "bad"
        with self.assertRaises(Hold):
            self.run_cli()
        self.unchanged()

    def test_drift(self):
        def change(path, deadline):
            self.q.keys["extra"] = b"changed"
            return self.approval(path, deadline)
        with patch.object(host, "approve", change), self.assertRaisesRegex(Hold, "inventory changed"):
            self.run_cli()
        self.unchanged()

    def test_cap(self):
        with patch.dict(host.LIMITS, A=3), self.assertRaisesRegex(Hold, "ceiling"):
            self.run_cli()
        self.assertEqual(len(self.p.calls + self.q.calls), 3)
        self.unchanged()

    def test_rejection(self):
        with patch.object(host, "approve", return_value="wrong"), self.assertRaisesRegex(Hold, "pin"):
            self.run_cli()
        self.unchanged()

    def test_rollback(self):
        with closing(host.connect(self.ledger)) as db:
            db.execute("""CREATE TRIGGER fail AFTER UPDATE ON usage WHEN NEW.amount < OLD.amount
                          BEGIN SELECT RAISE(ABORT, 'failed credit'); END""")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "failed credit"):
            self.run_cli()
        self.unchanged()

    def test_new_worker_after_inventory(self):
        def change(path, deadline):
            self.manager.busy = True
            return self.approval(path, deadline)
        with patch.object(host, "approve", change), self.assertRaisesRegex(Hold, "excluded"):
            self.run_cli()
        self.unchanged()

    def test_unexpected_request_charges(self):
        def change(path, deadline):
            with closing(host.connect(self.ledger)) as db:
                db.execute("UPDATE usage SET amount=amount+1 WHERE period=?", (MONTH,))
            return self.approval(path, deadline)
        with patch.object(host, "approve", change), self.assertRaisesRegex(Hold, "unexpected request"):
            self.run_cli()
        self.unchanged()

    def test_no_request_headroom(self):
        self.plan["usage"][MONTH] = budget.REQUEST_ALLOWANCE - host.MAX_COST + 1
        with closing(host.connect(self.ledger)) as db:
            db.execute("UPDATE usage SET amount=? WHERE period=?", (self.plan["usage"][MONTH], MONTH))
        with self.assertRaisesRegex(Hold, "headroom"):
            self.run_cli()
        self.assertFalse(self.p.calls + self.q.calls)
        self.unchanged()

    def test_nonempty_spool(self):
        (Path(self.plan["spool"]) / "pending").mkdir()
        with self.assertRaisesRegex(Hold, "spool"):
            self.run_cli()
        self.assertFalse(self.p.calls + self.q.calls)
        self.unchanged()

    def test_duplicate_pagination(self):
        repeated = dict(Name="private", Contents=[], KeyCount=0, IsTruncated=True, NextContinuationToken="again")

        def repeat(**kwargs):
            return dict(repeated, ContinuationToken=kwargs.get("ContinuationToken", ""))

        with patch.object(self.p, "list_objects_v2", repeat), self.assertRaisesRegex(Hold, "pagination"):
            self.run_cli()
        self.unchanged()

    def test_missing_quarantine(self):
        del self.plan["policy"]["quarantines"]["q1"]
        with self.assertRaisesRegex(Hold, "quarantine"):
            self.run_cli()
        self.unchanged()

    def assert_charged_hold(self, count):
        self.unchanged()
        with closing(host.connect(self.ledger)) as db:
            self.assertEqual(usage(db)[MONTH], 150 + count * 4500)
        self.assertFalse((self.out / "inventory.json").exists())

    def test_narrow_public_listing_omits_retained_object(self):
        self.q.keys["outside.bin"] = b"x" * 1000000
        original = self.q.list_objects_v2

        def narrowed(**kwargs):
            page = original(**kwargs)
            rows = [row for row in page["Contents"] if row["Key"].startswith("news/")]
            return dict(page, Prefix="news/", Contents=rows, KeyCount=len(rows))

        with patch.object(self.q, "list_objects_v2", narrowed), self.assertRaises(Hold):
            self.run_cli()
        self.assert_charged_hold(5)

    def test_wrong_continuation_echo(self):
        original = self.p.list_objects_v2

        def shifted(**kwargs):
            page = original(**kwargs)
            if "ContinuationToken" in kwargs:
                page["ContinuationToken"] = "foreign"
            return page

        with patch.object(self.p, "list_objects_v2", shifted), self.assertRaises(Hold):
            self.run_cli()
        self.assert_charged_hold(2)

    def test_foreign_part_identity(self):
        original = self.p.list_parts

        def foreign(**kwargs):
            return dict(original(**kwargs), Bucket="elsewhere", Key="other", UploadId="different")

        with patch.object(self.p, "list_parts", foreign), self.assertRaises(Hold):
            self.run_cli()
        self.assert_charged_hold(4)

    def test_wrong_upload_marker(self):
        original = self.p.list_multipart_uploads

        def shifted(**kwargs):
            return dict(original(**kwargs), KeyMarker="skip")

        with patch.object(self.p, "list_multipart_uploads", shifted), self.assertRaises(Hold):
            self.run_cli()
        self.assert_charged_hold(3)

    def check_failed_release(self, fault):
        def systemctl(op, *args):
            if op == "start" and fault == "start":
                raise OSError("failed start")
            response = self.manager(op, *args)
            if op == "show" and args[1] == "mediaflow-news.timer" and self.manager.active and self.manager.actions:
                return response.replace(*fault)
            return response

        with patch.object(host, "systemctl", systemctl), self.assertRaisesRegex(Hold, "timer recovery required"):
            self.run_cli()
        self.assertFalse((self.out / "released.json").exists())
        receipt = json.loads((self.out / "receipt.json").read_text())
        with closing(host.connect(self.ledger)) as db:
            self.assertEqual(host.meter.latest(db), receipt)
            self.assertEqual(usage(db), {"bytes": receipt["after"], MONTH: 150 + 14 * 4500 + 12 * 360})
            self.assertEqual(db.execute("SELECT count(*) FROM news_meter_history").fetchone()[0], 2)

    def test_elapsed_timer(self):
        self.check_failed_release(("SubState=waiting", "SubState=elapsed"))

    def test_failed_start(self):
        self.check_failed_release("start")

    def test_wrong_timer_target(self):
        self.check_failed_release(("Triggers=mediaflow-news.service", "Triggers=other.service"))

    def test_pending_timer_job(self):
        self.check_failed_release(("Job=", "Job=123"))

    def test_parts_scope_and_pagination(self):
        request = dict(Bucket="private", Key="k", UploadId="u")
        first = dict(request, Parts=[dict(PartNumber=2)], IsTruncated=True, NextPartNumberMarker=2)
        last = dict(request, Parts=[dict(PartNumber=4)], PartNumberMarker=2, IsTruncated=False,
                    NextPartNumberMarker=4)

        def read(page):
            def call(**kwargs):
                return first if kwargs == request else page

            return list(host.pages(call, ("PartNumberMarker",), **request))

        self.assertEqual(read(last), [first, last])
        for field in ("Bucket", "Key", "UploadId", "PartNumberMarker", "NextPartNumberMarker"):
            with self.subTest(field=field), self.assertRaises(Hold):
                read(dict(last, **{field: "foreign"}))

    def multipart(self, mode):
        items = [("a", "one"), ("b", "two"), ("c", "three")]
        if mode == "opaque":
            items[1] = ("a", "A+/==")
        sizes = dict(zip(items, (123, 1000000, 321)))

        def uploads(Bucket, KeyMarker="", UploadIdMarker=""):
            self.p.send("ListMultipartUploads")
            page = dict(Bucket=Bucket, KeyMarker=KeyMarker, UploadIdMarker=UploadIdMarker,
                        IsTruncated=not KeyMarker)
            if not KeyMarker:
                boundary = items[1] if mode == "skip" else items[0]
                page.update(NextKeyMarker=boundary[0], NextUploadIdMarker=boundary[1])
                rows = items[:1]
            else:
                rows = items[items.index((KeyMarker, UploadIdMarker)) + 1:]
                if mode == "backward":
                    rows = [("0", "earlier")] + rows
            return dict(page, Uploads=[dict(Key=k, UploadId=u) for k, u in rows])

        def parts(**kwargs):
            self.p.send("ListParts")
            size = sizes.get((kwargs["Key"], kwargs["UploadId"]), 1)
            return dict(**kwargs, IsTruncated=False, Parts=[dict(PartNumber=1, Size=size, ETag="e")])

        with patch.object(self.p, "list_multipart_uploads", uploads), patch.object(self.p, "list_parts", parts):
            return self.run_cli()

    def test_skipped_upload_boundary(self):
        with self.assertRaises(Hold):
            self.multipart("skip")
        self.assert_charged_hold(3)

    def test_backward_upload_page(self):
        with self.assertRaises(Hold):
            self.multipart("backward")
        self.assert_charged_hold(5)

    def test_complete_upload_pages(self):
        self.assertEqual(self.multipart("normal")["components"]["multipart"], 1000444)
        with closing(host.connect(self.ledger)) as db:
            self.assertEqual(usage(db)[MONTH], 150 + 20 * 4500 + 12 * 360)

    def test_opaque_upload_ids_are_not_sorted(self):
        self.assertEqual(self.multipart("opaque")["components"]["multipart"], 1000444)

    def test_worker_drift_before_admission(self):
        self.plan["worker"]["launch.py"] = "changed"
        with self.assertRaisesRegex(Hold, "worker changed"):
            self.run_cli()
        self.assertFalse(self.manager.actions)
        self.unchanged()

    def test_second_writer_before_admission(self):
        self.manager.proof = True
        with self.assertRaisesRegex(Hold, "build proof"):
            self.run_cli()
        self.assertFalse(self.manager.actions)
        self.unchanged()

    def test_second_writer_during_review(self):
        def wake(path, deadline):
            self.manager.proof = True
            return self.approval(path, deadline)
        with patch.object(host, "approve", wake), self.assertRaisesRegex(Hold, "build proof"):
            self.run_cli()
        self.unchanged()

    def test_shadowed_condition(self):
        self.manager.shadow = True
        with self.assertRaisesRegex(Hold, "effective conditions"):
            self.run_cli()
        self.assertFalse(self.p.calls + self.q.calls)
        self.unchanged()

    def test_replaced_guard_is_never_removed(self):
        def replace(path, deadline):
            self.manager.drop.write_bytes(b"foreign")
            raise RuntimeError("operator abort")
        with patch.object(host, "approve", replace), self.assertRaisesRegex(Hold, "timer recovery required"):
            self.run_cli()
        self.assertEqual(self.manager.drop.read_bytes(), b"foreign")
        self.assertFalse(self.manager.active)
        with closing(host.connect(self.ledger)) as db:
            self.assertEqual(usage(db)["bytes"], 14000000000)

    def test_residual_proof_main_pid(self):
        self.manager.proof_pid = "101"
        with self.assertRaises(Hold):
            self.run_cli()
        self.assertFalse(self.manager.actions or self.p.calls or self.q.calls)
        self.unchanged()

    def test_residual_proof_control_pid(self):
        self.manager.proof_control = "101"
        with self.assertRaises(Hold):
            self.run_cli()
        self.assertFalse(self.manager.actions or self.p.calls or self.q.calls)
        self.unchanged()

    def test_residual_proof_cgroup(self):
        self.manager.proof_group = "/proof"
        self.events.write_text("populated 1\n")
        with self.assertRaises(Hold):
            self.run_cli()
        self.assertFalse(self.manager.actions or self.p.calls or self.q.calls)
        self.unchanged()

    def test_proof_worker_during_review(self):
        self.manager.proof_group = "/proof"
        self.events.write_text("populated 0\n")

        def wake(path, deadline):
            self.manager.proof_group = ""  # systemd no longer advertises the original cgroup
            self.events.write_text("populated 1\n")
            return self.approval(path, deadline)

        with patch.object(host, "approve", wake), self.assertRaisesRegex(Hold, "populated"):
            self.run_cli()
        self.unchanged()
        self.assertEqual(self.manager.actions[-1], ("start", ("mediaflow-news.timer",)))
        with closing(host.connect(self.ledger)) as db:
            self.assertEqual(usage(db)[MONTH], 150 + 7 * 4500 + 8 * 360)

    def test_proof_pid_during_review(self):
        def wake(path, deadline):
            self.manager.proof_pid = "101"
            return self.approval(path, deadline)

        with patch.object(host, "approve", wake), self.assertRaisesRegex(Hold, "build proof worker"):
            self.run_cli()
        self.unchanged()
        self.assertEqual(self.manager.actions[-1], ("start", ("mediaflow-news.timer",)))
        with closing(host.connect(self.ledger)) as db:
            self.assertEqual(usage(db)[MONTH], 150 + 7 * 4500 + 8 * 360)
