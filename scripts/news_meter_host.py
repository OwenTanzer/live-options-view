"""One supervised News ledger adjustment. No daemon, provider writes or retention operations."""
import argparse
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import select
import sqlite3
import subprocess
import sys
import time

from market_data.news import archive, budget, publish
from scripts import news_meter as meter
from scripts.archive_drain.mediaflow import restore
from scripts.news_meter import require

LIMITS = {"A": 256, "B": 32}
MAX_COST = LIMITS["A"] * budget.PUT_COST + LIMITS["B"] * 360
PREFIX = archive.run_prefix("2026-11-27", "20261127T220015Z-b66c6ac5")
NAMES = ("manifest.json", "commit.json", "observations.jsonl.gz", "classifications.jsonl.gz")


def save(path, data):
    with path.open("x") as out:
        out.write(meter.encode(data))
        out.flush()
        os.fsync(out.fileno())


def systemctl(*args):
    return subprocess.run(["systemctl", "--user", *args], check=True, timeout=15,
                          text=True, stdout=subprocess.PIPE).stdout


def unit(name):
    fields = "LoadState,ActiveState,SubState,MainPID,ControlPID,ControlGroup,Job,Triggers,UnitFileState,Id,FragmentPath,DropInPaths,NeedDaemonReload"
    return dict(line.split("=", 1) for line in systemctl("show", "--all", name, "--property=" + fields).splitlines())


def no_workers(group):
    if group:
        events = Path("/sys/fs/cgroup") / group.lstrip("/") / "cgroup.events"
        if events.parent.exists():
            require("populated 0" in events.read_text().splitlines(), "populated service cgroup")
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            if proc.stat().st_uid == os.getuid():
                args = (proc / "cmdline").read_bytes().split(b"\0")
                require(b"market_data.news.launch" not in args and b"market_data.news" not in args,
                        "News process still present")
        except (FileNotFoundError, ProcessLookupError):
            continue


class Supervisor:
    """Single scheduler host. Never kill a worker, break a lease or clear a fence."""
    def __init__(self, plan):
        name = plan["unit"]
        require(re.fullmatch(r"[a-zA-Z0-9_-]*news[a-zA-Z0-9_-]*", name), "wrong unit")
        self.timer, self.service = name + ".timer", name + ".service"
        self.spool = Path(plan["spool"])
        self.ledger = Path(plan["ledger"])
        self.until = plan["expires"]
        self.checks = []
        self.proof_group = ""

        require(name == "mediaflow-news", "only the approved incumbent")
        state = Path.home() / ".local/state/mediaflow-news"
        require(self.ledger == state / "budget.sqlite" and self.spool == state / "spool"
                and os.environ["XDG_RUNTIME_DIR"] == f"/run/user/{os.getuid()}", "wrong host paths")
        self.pins = plan["worker"]
        self.drop = Path(os.environ["XDG_RUNTIME_DIR"]) / "systemd/user" / (self.service + ".d/90-meter-hold.conf")

    def identity(self, guarded):
        for name in (self.service, self.timer):
            u = unit(name)
            path = Path.home() / ".config/systemd/user" / name
            require(u["Id"] == name and u["LoadState"] == "loaded" and u["NeedDaemonReload"] == "no"
                    and u["FragmentPath"] == str(path) and not path.is_symlink()
                    and sha256(path.read_bytes()).hexdigest() == self.pins[name]
                    and u["DropInPaths"].split() == ([str(self.drop)] if guarded and name == self.service else []),
                    "unexpected unit identity")
        root = Path.home() / ".local/share/mediaflow-news"
        for path in (root / "venv/bin/python", self.ledger.parent / "pilot.json",
                     *(root / "repo/market_data/news" / f"{m}.py"
                       for m in ("launch", "__main__", "budget", "publish", "archive"))):
            require(sha256(path.read_bytes()).hexdigest() == self.pins[path.name], "worker changed")
        require(self.ledger.stat().st_ino == self.pins["ledger_inode"]
                and self.spool.stat().st_ino == self.pins["spool_inode"], "storage identity changed")
        conditions = json.loads(subprocess.run(
            ["busctl", "--user", "--json=short", "get-property", "org.freedesktop.systemd1",
             "/org/freedesktop/systemd1/unit/mediaflow_2dnews_2eservice", "org.freedesktop.systemd1.Unit",
             "Conditions"], check=True, capture_output=True, text=True, timeout=5).stdout)["data"]
        require([c[:4] for c in conditions] == ([["ConditionPathExists", False, True, "/"]] if guarded else []),
                "unexpected effective conditions")

    def quiet(self):
        for name in ("mediaflow-build-proof.timer", "mediaflow-build-proof.service"):
            u = unit(name)
            require(u["ActiveState"] == "inactive" and not u["Job"], "build proof may charge ledger")
            if name.endswith(".service"):
                require(u["MainPID"] == u["ControlPID"] == "0", "build proof worker still present")
                # Keep checking the observed cgroup if systemd clears ControlGroup on exit.
                group = u["ControlGroup"]
                require(not group or not self.proof_group or group == self.proof_group,
                        "build proof cgroup changed")
                self.proof_group = group or self.proof_group
                no_workers(self.proof_group)

    def confirm(self, guarded=True):
        self.identity(guarded)
        self.quiet()
        require(time.time() < self.until and time.monotonic() < self.deadline, "window expired")
        timer, service = unit(self.timer), unit(self.service)
        require(timer["ActiveState"] == "inactive" and not timer["Job"]
                and service["LoadState"] == "loaded"
                and service["ActiveState"] == "inactive" and not service["Job"]
                and service["MainPID"] == service["ControlPID"] == "0", "writer not excluded")
        no_workers(service["ControlGroup"] or self.group)
        require(self.spool.is_dir() and not any(self.spool.iterdir()), "pending or unknown spool")
        require(os.path.samefile(self.ledger, self.lock.fileno()), "ledger replaced")
        self.checks.append(dict(at=int(time.time()), timer=timer, service=service))

    def waiting(self, timer):
        return (timer["LoadState"] == "loaded" and timer["ActiveState"] == "active"
                and timer["SubState"] == "waiting" and timer["Triggers"].split() == [self.service]
                and not timer["Job"])

    @contextmanager
    def held(self):
        import fcntl
        self.deadline = time.monotonic() + 300
        with self.ledger.open("rb") as self.lock:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            timer, service = unit(self.timer), unit(self.service)
            require(self.waiting(timer) and service["LoadState"] == "loaded"
                    and service["ActiveState"] == "inactive" and not service["Job"]
                    and not service["UnitFileState"].startswith("masked"), "not an idle scheduled gap")
            runtime = Path(os.environ["XDG_RUNTIME_DIR"]) / "systemd/user" / self.service
            require(not os.path.lexists(runtime), "runtime unit already present")
            require(not os.path.lexists(self.drop.parent), "unexpected drop-in directory")
            self.identity(False)
            self.quiet()
            self.group = service["ControlGroup"]
            try:
                systemctl("stop", self.timer)
                self.confirm(False)
                self.drop.parent.mkdir(parents=True, mode=0o700)
                data = b"[Unit]\nConditionPathExists=!/\n"
                with self.drop.open("xb") as f:
                    f.write(data)
                    owned = os.fstat(f.fileno())
                try:
                    systemctl("daemon-reload")
                    self.confirm()
                    yield
                finally:
                    require(os.path.samestat(owned, self.drop.lstat()) and self.drop.read_bytes() == data,
                            "foreign guard, manual recovery required")
                    self.drop.unlink()
                    self.drop.parent.rmdir()
                    systemctl("daemon-reload")
            finally:
                try:
                    self.identity(False)
                    require(unit(self.service)["LoadState"] == "loaded", "service not restored")
                    systemctl("start", self.timer)
                    self.released = unit(self.timer)
                    require(self.waiting(self.released), "timer not waiting for expected service")
                except Exception as exc:
                    raise meter.Hold("timer recovery required: inspect units and ledger, "
                                     "do not repeat reconciliation") from exc


class Requests:
    def __init__(self, guard):
        self.guard = guard
        self.used = dict(A=0, B=0)

    def count(self, request, event_name, **kwargs):
        op = event_name.split(".")[-1]
        require(op in ("GetObject", "ListObjectsV2", "ListMultipartUploads", "ListParts")
                and request.method == "GET", "unexpected operation")
        require(time.monotonic() < self.guard.deadline and time.time() < self.guard.until, "inventory timed out")
        kind = "B" if op == "GetObject" else "A"
        require(self.used[kind] < LIMITS[kind], "request ceiling")
        self.used[kind] += 1

    def client(self, scope, bucket, account):
        import boto3
        from botocore.config import Config
        env = "NEWS_" + scope.upper() + "_R2_"
        require(os.environ[env + "BUCKET_NAME"] == bucket and os.environ[env + "ACCOUNT_ID"] == account
                and re.fullmatch("[a-f0-9]{32}", account), "destination mismatch")
        client = boto3.client("s3", endpoint_url=f"https://{account}.r2.cloudflarestorage.com",
                              region_name="auto", aws_access_key_id=os.environ[env + "ACCESS_KEY_ID"],
                              aws_secret_access_key=os.environ[env + "SECRET_ACCESS_KEY"],
                              config=Config(retries={"total_max_attempts": 1}, connect_timeout=3, read_timeout=8))
        client.meta.events.register_first("before-send.s3", self.count)
        budget.install(client, str(self.guard.ledger))
        return client


def pages(call, markers, **kwargs):
    seen = set()
    while True:
        page = call(**kwargs)
        # Validate the provider's scope and cursor echoes before dropping metadata.
        bucket = kwargs["Bucket"]
        field = "Name" if "ContinuationToken" in markers else "Bucket"
        require(page.get(field) == bucket and page.get("Bucket", bucket) == bucket
                and page.get("Name", bucket) == bucket, "foreign listing bucket")
        require(all(page.get(k) in (None, "") for k in ("Prefix", "Delimiter", "StartAfter"))
                and not page.get("CommonPrefixes"), "restricted listing scope")
        if "UploadId" in kwargs:
            require(page.get("Key") == kwargs["Key"] and page.get("UploadId") == kwargs["UploadId"],
                    "foreign multipart identity")
        for key in markers:
            default = 0 if key == "PartNumberMarker" else ""
            actual, expected = page.get(key, default), kwargs.get(key, default)
            if key == "PartNumberMarker":
                require(str(actual) == str(expected), "wrong part marker")
            else:
                require(actual == expected, "wrong request marker")
        more = page.get("IsTruncated")
        require(type(more) is bool, "ambiguous pagination")
        cursor = tuple(page.get("Next" + key) for key in markers)
        if "KeyMarker" in markers:
            # Keys are ordered, upload IDs are opaque. Only resume exactly
            # after the final returned pair, never after an unseen upload.
            last = kwargs.get("KeyMarker", "")
            rows = page.get("Uploads", [])
            require(rows or not (more or last), "empty multipart continuation")
            for row in rows:
                key, uid = row.get("Key"), row.get("UploadId")
                require(isinstance(key, str) and key and key >= last and isinstance(uid, str) and uid,
                        "invalid or backward upload key")
                last = key
            if more:
                require(cursor == (last, rows[-1]["UploadId"]), "skipped multipart boundary")
        if "PartNumberMarker" in markers:
            # A final parts page can echo its last part number even when complete.
            last = int(kwargs.get("PartNumberMarker", 0))
            for part in page.get("Parts", []):
                number = part["PartNumber"]
                require(type(number) is int and last < number <= 10000, "out-of-order multipart page")
                last = number
            if more or cursor[0] not in (None, "", 0, "0"):
                require(page.get("Parts") and str(cursor[0]) == str(last), "invalid next part marker")
        elif more:
            require(all(isinstance(v, str) and v for v in cursor) and cursor not in seen, "broken pagination")
        else:
            require(all(value in (None, "") for value in cursor), "unexpected next marker")
        yield page
        if not more:
            return
        seen.add(cursor)
        kwargs.update(zip(markers, cursor))


def listing(client, bucket):
    objects, uploads, seen = {}, {}, set()
    for page in pages(client.list_objects_v2, ("ContinuationToken",), Bucket=bucket):
        rows = page.get("Contents", [])
        require(page["KeyCount"] == len(rows), "partial listing")
        for item in rows:
            key = item["Key"]
            require(key not in objects, "duplicate key")
            objects[key] = dict(bytes=item["Size"], etag=item["ETag"])
    for page in pages(client.list_multipart_uploads, ("KeyMarker", "UploadIdMarker"), Bucket=bucket):
        for item in page.get("Uploads", []):
            key, uid = item["Key"], item["UploadId"]
            ident = meter.encode([key, uid])
            require(key and uid and ident not in seen, "invalid upload")
            seen.add(ident)
            parts, tags = {}, {}
            for chunk in pages(client.list_parts, ("PartNumberMarker",), Bucket=bucket, Key=key, UploadId=uid):
                for part in chunk.get("Parts", []):
                    num = str(part["PartNumber"])
                    require(num not in parts and part["ETag"], "invalid part")
                    parts[num], tags[num] = part["Size"], part["ETag"]
            uploads[meter.encode([ident, tags])] = dict(complete=True, parts=parts)
    return dict(objects=objects, uploads=uploads, objects_complete=True, uploads_complete=True)


def get(client, bucket, listed, key):
    meta = listed[key]
    require(0 < meter.amount(meta["bytes"]) <= 8 * 1024**2, "unbounded read")
    response = client.get_object(Bucket=bucket, Key=key, IfMatch=meta["etag"])
    with closing(response["Body"]) as stream:
        body = stream.read(meta["bytes"] + 1)
    require(response["ETag"] == meta["etag"] and len(body) == response["ContentLength"] == meta["bytes"],
            "readback mismatch")
    return body

def capture(plan, clients):
    private, public = plan["buckets"]
    p, q = clients
    a, b = listing(p, private), listing(q, public)
    fence = json.loads(get(p, private, a["objects"], budget.FENCE_KEY))
    require(fence["state"] == "idle", "held fence")
    head = json.loads(get(p, private, a["objects"], publish.HEAD_KEY))
    live = head["live"]
    nonce, inc = live["nonce"], live["inc"]
    index = get(q, public, b["objects"], publish.PUBLIC_INDEX)
    doc = json.loads(index)
    record = json.loads(get(p, private, a["objects"], publish._commit_key(nonce)))
    entry = head["incarnations"][inc]
    page_set = record["page_set"]
    require(publish.commit_nonce_of(index) == nonce == record["nonce"]
            and record["schema_version"] == publish.COMMIT_SCHEMA and record["kind"] == live["kind"]
            and record["inc"] == doc["gen"] == inc and record["gen"] == doc["logical_gen"] == entry["gen"]
            and record["body_sha256"] == sha256(index).hexdigest() == head["commits"][nonce]["body_sha256"]
            and record["pages_sha256"] == publish.files_digest_of_hashes(page_set)
            and doc["pages_sha256"] == entry["pages_sha256"]
            and len(page_set) == entry["pages"] > 0
            and all(k.startswith(publish.PAGES_PREFIX + inc + "/") and k in b["objects"] for k in page_set),
            "inconsistent published generation")
    scan = dict(at=plan["at"], charged=plan["charged"], buckets=dict(zip(meter.SCOPES, (a, b))),
                fence="idle", head=head, pending=plan["policy"]["pending"])
    meter.inventory(scan, plan["policy"], plan["at"], plan["charged"])
    return scan


def verify_anchor(plan, client, scan):
    pins = plan["anchor"]
    require(set(pins) == {PREFIX + name for name in NAMES}, "wrong recovery run")
    objects = {}
    for key, pin in pins.items():
        body = get(client, plan["buckets"][0], scan["buckets"][meter.SCOPES[0]]["objects"], key)
        require(pin == [len(body), sha256(body).hexdigest()], "recovery pin mismatch")
        objects[key] = body
    return restore(objects)


def approve(path, deadline):
    print("Independent reviewer must supply SHA-256 of", path, flush=True, file=sys.stderr)
    require(sys.stdin.isatty() and select.select([sys.stdin], [], [], max(0, deadline - time.monotonic()))[0],
            "approval unavailable")
    return input().strip()


class Frozen:
    """Keep systemd exclusion outside daily(), through independent reopen."""
    def __init__(self, guard, counters, scans, policy, pin):
        self.guard, self.counters = guard, counters
        self.scans, self.policy, self.expected_digest = iter(scans), policy, pin

    @contextmanager
    def exclusive(self):
        self.guard.confirm()
        yield

    def capture(self):
        return next(self.scans)

    def confirm(self):
        self.guard.confirm()
        with closing(connect(self.guard.ledger)) as other:
            require(meter.usage(other) == self.counters, "ledger changed during inventory")


def connect(path):
    return sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=2, isolation_level=None)


def apply(plan, evidence):
    guard = Supervisor(plan)
    ledger = guard.ledger
    require(ledger.is_file() and (ledger.stat().st_mode & 0o777) == 0o600
            and ledger.is_absolute() and ledger.resolve(strict=True) == ledger == Path(os.environ["NEWS_BUDGET_DB"])
            and ledger.stat().st_dev == plan["device"] == guard.spool.stat().st_dev
            and guard.spool.resolve(strict=True) == guard.spool, "wrong ledger or mount")
    require(len(plan["buckets"]) == len(set(plan["buckets"])) == 2, "wrong bucket pair")
    now = int(time.time())
    at, charged = plan["at"], plan["charged"]
    require(at <= now < plan["expires"] <= at + 600 and now - at <= 300, "stale authorization")
    prior = plan["prior"]
    require(type(charged) is int and isinstance(prior["requests"], dict)
            and all(type(v) is int and 0 <= v <= plan["usage"].get(k, -1)
                    and k != "bytes" for k, v in prior["requests"].items())
            and meter.forecast(prior, at, charged)["due"], "outside intervention threshold")
    month = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m")
    require(month == datetime.fromtimestamp(plan["expires"], timezone.utc).strftime("%Y-%m"), "month boundary")
    evidence.mkdir(mode=0o700)
    save(evidence / "plan.json", plan)
    with guard.held(), closing(connect(ledger)) as db:
        before = meter.usage(db)
        require(before == plan["usage"] and before["bytes"] == charged
                and before.get(month, 0) + MAX_COST <= budget.REQUEST_ALLOWANCE, "meter or headroom changed")
        require(not db.execute("SELECT 1 FROM sqlite_master WHERE name='news_meter_history'").fetchone(),
                "first supervised trial already recorded")
        with closing(sqlite3.connect(evidence / "before.sqlite")) as backup:
            db.backup(backup)
            require(backup.execute("PRAGMA integrity_check").fetchone() == ("ok",)
                    and meter.usage(backup) == before, "backup mismatch")
        limits = Requests(guard)
        clients = [limits.client(scope, name, plan["account"])
                   for scope, name in zip(("private", "public"), plan["buckets"])]
        guard.confirm()
        first = capture(plan, clients)
        restored = verify_anchor(plan, clients[0], first)
        policy = plan["policy"]
        data = [first, policy]
        path = evidence / "inventory.json"
        save(path, data)
        pin = approve(path, min(guard.deadline, time.monotonic() + guard.until - time.time()))
        require(pin == meter.digest(data), "reviewer pin mismatch")
        guard.confirm()
        second = capture(plan, clients)
        require(pin == meter.digest([second, policy]), "inventory changed")
        expected = before.copy()
        expected[month] = before.get(month, 0) + limits.used["A"] * budget.PUT_COST + limits.used["B"] * 360
        require(limits.used["A"] >= 8 and limits.used["B"] == 12 and meter.usage(db) == expected,
                "missing or unexpected request charges")
        save(evidence / "proof.json", dict(pin=pin, replay=restored, requests=limits.used, usage=expected))
        source = Frozen(guard, expected, [first, second], policy, pin)
        result = meter.daily(db, at, source, opening=prior)
        with closing(connect(ledger)) as reopened:
            require(result["state"] == "reconciled" and meter.latest(reopened) == result
                    and meter.usage(reopened) == dict(expected, bytes=result["after"])
                    and meter.daily(reopened, at) == result, "committed state uncertain, inspect before retry")
        save(evidence / "receipt.json", result)
        save(evidence / "exclusion.json", guard.checks)
    save(evidence / "released.json", guard.released)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply-once", type=Path, required=True, metavar="PLAN")
    parser.add_argument("--plan-sha256", required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    args = parser.parse_args(argv)
    require(sys.stdin.isatty(), "interactive supervision required")
    raw = args.apply_once.read_bytes()
    require(sha256(raw).hexdigest() == args.plan_sha256, "unapproved plan")
    print(meter.encode(apply(json.loads(raw), args.evidence)))


if __name__ == "__main__":
    main()
