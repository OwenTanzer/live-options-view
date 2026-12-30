"""Offline News meter rehearsal. No credentials, provider client, timer or live apply."""
import argparse
from contextlib import closing, contextmanager, nullcontext
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
import sys
import tempfile

from market_data.news import archive, budget, publish, views

DAY = 86400
CAP = budget.STORAGE_ALLOWANCE
SCOPES = ("fixture-private", "fixture-public")


class Hold(Exception):
    """Retain every existing charge and refuse reconciliation."""


def require(ok, message):
    if not ok:
        raise Hold(message)


def amount(value):
    require(type(value) is int and 0 <= value <= CAP, "invalid byte count")
    return value


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return sha256(encode(value).encode()).hexdigest()


def usage(db):
    records = db.execute("SELECT period, amount FROM usage").fetchall()
    rows = dict(records)
    require(len(rows) == len(records) and "bytes" in rows, "missing or duplicate storage meter")
    for period, value in rows.items():
        amount(value)
        require(period == "bytes" or (type(period) is str and re.fullmatch(r"[0-9]{4}-(0[1-9]|1[012])", period)
                                      and value <= budget.REQUEST_ALLOWANCE), "invalid monthly meter")
    return rows


def forecast(previous, now, current):
    """Use the last post-reconciliation reading, never the previous high-water mark."""
    require(type(now) is int and now > 0, "bad clock")
    left = CAP - amount(current)
    result = dict(at=now, before=current, headroom=left, alert=False, due=False)
    if previous is None:
        return dict(result, state="baseline", alert=True)
    require(type(previous["at"]) is int and previous["at"] > 0, "invalid prior clock")
    elapsed = now - previous["at"]
    delta = current - amount(previous["after"])
    require(delta >= 0, "unexplained meter decrease")
    require(elapsed > 0, "non-increasing sample time")
    if elapsed < DAY:
        return dict(result, state="sampling", alert=True)
    if elapsed > 2 * DAY:
        return dict(result, state="stale", alert=True)
    # Compare integers before rounding the displayed projection.
    due = left * elapsed <= 3 * DAY * delta
    alert = left * elapsed <= 7 * DAY * delta
    return dict(result, state="due" if due else "warn" if alert else "ok",
                alert=alert, due=due, growth_bytes=delta, elapsed_seconds=elapsed,
                projected_hours=left * elapsed // (3600 * delta) if delta else None)


def inventory(scan, policy, now, current):
    """Validate two dedicated, fully paginated scopes and separately pinned obligations."""
    require(set(scan) == {"buckets", "head", "fence", "pending", "at", "charged"}, "incomplete evidence")
    require(type(scan["at"]) is int and scan["at"] == now and amount(scan["charged"]) == current,
            "stale inventory")
    require(set(scan["buckets"]) == set(SCOPES), "wrong bucket scope")
    require(scan["fence"] == "idle", "launcher not idle")
    totals = {}
    multipart = 0
    for scope in SCOPES:
        bucket = scan["buckets"][scope]
        require(set(bucket) == {"objects", "uploads", "objects_complete", "uploads_complete"}
                and bucket["objects_complete"] is True and bucket["uploads_complete"] is True,
                "incomplete inventory")
        objects = bucket["objects"]
        require(isinstance(objects, dict) and objects, "empty inventory")
        total = 0
        for key, entry in objects.items():
            require(type(key) is str and key and set(entry) == {"bytes", "etag"}
                    and type(entry["etag"]) is str and entry["etag"], "unversioned key")
            total += amount(entry["bytes"])
        totals[scope] = total
        require(isinstance(bucket["uploads"], dict), "missing multipart inventory")
        for upload, entry in bucket["uploads"].items():
            require(upload and set(entry) == {"parts", "complete"} and entry["complete"] is True
                    and isinstance(entry["parts"], dict), "incomplete parts")
            multipart += sum(amount(size) for size in entry["parts"].values())

    private = scan["buckets"][SCOPES[0]]["objects"]
    require({publish.HEAD_KEY, budget.FENCE_KEY} <= private.keys()
            and not {archive.LEASE_KEY, publish.PUBLISH_LEASE_KEY} & private.keys(), "ownership unknown")
    head = scan["head"]
    require(set(head) == set(publish._empty_head()) and head["schema_version"] == publish.HEAD_SCHEMA
            and isinstance(head["commits"], dict) and head["withdrawing"] is None
            and head["withdrawn"] is None and not publish._open_commits(head), "unsettled publication")
    # _open_commits deliberately skips the live nonce. Check that link separately.
    live = head["live"]
    index = scan["buckets"][SCOPES[1]]["objects"].get(publish.PUBLIC_INDEX)
    require(isinstance(live, dict) and index and index["etag"] == live.get("etag"),
            "missing or conflicting live index")
    nonce, inc = live.get("nonce"), live.get("inc")
    require(isinstance(nonce, str) and nonce and publish._commit_key(nonce) in private,
            "missing live commit record")
    commit = head["commits"].get(nonce)
    require(isinstance(commit, dict) and live.get("kind") in publish.INDEX_KINDS
            and commit.get("kind") == live["kind"] and isinstance(inc, str) and inc
            and inc in head["incarnations"] and commit.get("inc") == inc,
            "inconsistent live commit")
    holds = {}
    for inc, entry in head["incarnations"].items():
        require(type(entry.get("uploads", {})) is dict, "invalid upload status")
        attempts = publish._unsettled_uploads(entry)
        if attempts:
            pages = amount(entry["pages"])
            require(pages > 0, "empty quarantine")
            holds[inc] = [pages, attempts]
    require(encode(holds) == encode(policy["quarantines"]) and len(holds) == 2, "quarantine mismatch")
    # Full reservation even when some of those pages already appear in storage.
    quarantine = sum(pages * views.LIMITS.page_bytes for pages, _ in holds.values())
    pending = scan["pending"]
    require(isinstance(pending, dict) and pending == policy["pending"], "reservation mismatch")
    require(all(key and amount(size) > 0 for key, size in pending.items()), "unknown reservation")
    reserve = amount(policy["recovery_bytes"])
    require(reserve > 0, "missing recovery margin")
    parts = dict(retained=sum(totals.values()), multipart=multipart, pending=sum(pending.values()),
                 quarantined=quarantine, recovery=reserve)
    return dict(buckets=totals, components=parts, after=sum(parts.values()), evidence=digest([scan, policy]))


def latest(db):
    row = db.execute("SELECT receipt FROM news_meter_history ORDER BY at DESC LIMIT 1").fetchone()
    return json.loads(row[0]) if row else None


def initialize(db):
    """Initialize once, inside the caller’s transaction. Leave the writer's usage schema alone."""
    db.execute("CREATE TABLE news_meter_history(at INTEGER PRIMARY KEY, receipt TEXT NOT NULL)")
    db.execute("""CREATE TRIGGER prevent_replace BEFORE INSERT ON news_meter_history
                  WHEN EXISTS (SELECT 1 FROM news_meter_history WHERE at >= NEW.at)
                  BEGIN SELECT RAISE(ABORT, 'immutable meter history'); END""")
    for op in ("UPDATE", "DELETE"):
        db.execute(f"""CREATE TRIGGER immutable_{op} BEFORE {op} ON news_meter_history
                       BEGIN SELECT RAISE(ABORT, 'immutable meter history'); END""")


def daily(db, now, source=None, *, opening=None):
    """One transaction under the same SQLite write lock as budget.install.

    The supervisor also excludes already-admitted writers through
    commit. A SQLite transaction alone cannot prove an idle producer.
    """
    with source.exclusive() if source is not None else nullcontext():
        db.execute("BEGIN IMMEDIATE")
        try:
            counters = usage(db)
            current = counters["bytes"]
            if opening is not None:
                # Import the signed-off daily sample atomically with the first adjustment.
                require(source is not None and forecast(opening, now, current)["due"], "invalid opening")
                initialize(db)
                initial = dict(at=opening["at"], after=opening["after"], state="opening",
                               requests=opening["requests"], attempted_since_start=0)
                db.execute("INSERT INTO news_meter_history VALUES (?, ?)", (initial["at"], encode(initial)))
            prior = latest(db)
            if prior:
                require(all(counters.get(k, -1) >= v for k, v in prior["requests"].items()),
                        "monthly history regressed")
            if prior and prior["at"] == now:
                require(current == prior["after"], "meter changed since receipt")
                db.execute("ROLLBACK")
                return prior
            result = forecast(prior, now, current)
            if result["state"] == "sampling":
                db.execute("ROLLBACK")
                return result
            result.update(after=current, requests={k: v for k, v in counters.items() if k != "bytes"})
            if prior:
                result["attempted_since_start"] = prior["attempted_since_start"] + current - prior["after"]
            else:
                result["attempted_since_start"] = 0
            if result["due"]:
                require(source is not None, "exclusive reconciliation required")
                first = source.capture()
                proof = inventory(first, source.policy, now, current)
                require(proof["evidence"] == source.expected_digest, "inventory differs from recovery pin")
                require(digest([source.capture(), source.policy]) == proof["evidence"], "inventory drift")
                require(0 < proof["after"] < current <= CAP, "no verified relief")
                source.confirm()
                changed = db.execute("UPDATE usage SET amount=? WHERE period='bytes' AND amount=?",
                                     (proof["after"], current)).rowcount
                require(changed == 1, "baseline compare failed")
                result.update(proof, state="reconciled", post_headroom=CAP - proof["after"])
            db.execute("INSERT INTO news_meter_history VALUES (?, ?)", (now, encode(result)))
            require(usage(db) == dict(counters, bytes=result["after"]) and latest(db) == result,
                    "transaction readback mismatch")
            # Connection.commit()/rollback() do nothing with autocommit=True.
            db.execute("COMMIT")
            return result
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise


class Fixture:
    """Synthetic complete inventory. No production timer, storage or lock adapter."""
    def __init__(self, root, at, charged):
        self.root = root
        self.lock = root / "producer.lock"
        self.lock.touch(exist_ok=False)
        self.stopped = True
        self.busy = False
        self.policy = dict(quarantines={"q1": [3, ["a"]], "q2": [4, ["b"]]},
                           pending={"ambiguous": 7000}, recovery_bytes=1000000)
        head = publish._empty_head()
        nonce = "1" * 32
        head["live"] = dict(nonce=nonce, etag="public", kind="publish", inc="current")
        head["commits"][nonce] = dict(kind="publish", inc="current")
        head["incarnations"]["current"] = dict(pages=1, uploads={})
        for inc, (pages, attempts) in self.policy["quarantines"].items():
            head["incarnations"][inc] = dict(pages=pages, uploads={a: {} for a in attempts})
        buckets = {scope: dict(objects={}, uploads={}, objects_complete=True, uploads_complete=True)
                   for scope in SCOPES}
        buckets[SCOPES[0]]["objects"] = {
            publish.HEAD_KEY: dict(bytes=3000, etag="h"),
            budget.FENCE_KEY: dict(bytes=71, etag="idle"),
            publish._commit_key(nonce): dict(bytes=770, etag="commit"),
            "news/v1/runs/example": dict(bytes=117816000, etag="archive")}
        buckets[SCOPES[1]]["objects"] = {
            publish.PUBLIC_INDEX: dict(bytes=1714, etag="public"),
            f"{views.PAGES_ROOT}/current/page.json": dict(bytes=85000, etag="page"),
            "news/v2/views/retained": dict(bytes=85185000, etag="retained")}
        buckets[SCOPES[0]]["uploads"] = {"m1": dict(complete=True, parts={"1": 5000})}
        self.scan = dict(at=at, charged=charged, buckets=buckets, head=head, fence="idle", pending=dict(self.policy["pending"]))
        self.expected_digest = digest([self.scan, self.policy])

    def confirm(self):
        require(self.stopped is True and self.busy is False, "scheduler or writer active")

    @contextmanager
    def exclusive(self):
        import fcntl
        with self.lock.open("rb") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Hold("writer lock held") from None
            self.confirm()
            yield

    def capture(self):
        self.confirm()
        return self.scan


def demo():
    with tempfile.TemporaryDirectory() as tmp, closing(sqlite3.connect(":memory:")) as db:
        source = Fixture(Path(tmp), 4 * DAY, 14000000000)
        db.execute("CREATE TABLE usage(period TEXT PRIMARY KEY, amount INTEGER NOT NULL)")
        db.execute("INSERT INTO usage VALUES ('2026-12', 11111)")
        initialize(db)
        for day, charged in enumerate((8000000000, 10000000000, 12000000000, 14000000000), 1):
            db.execute("INSERT INTO usage VALUES ('bytes', ?) ON CONFLICT(period) DO UPDATE SET amount=excluded.amount", (charged,))
            db.commit()
            active = source if day == 4 else None
            print(json.dumps(daily(db, day * DAY, active), sort_keys=True))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true",
                        help="forecast only from two saved readings on stdin [start, bytes, end, bytes]")
    if parser.parse_args().check:
        try:
            start, baseline, end, current = json.load(sys.stdin)
            report = forecast(dict(at=start, after=baseline), end, current)
        except (Hold, ValueError, TypeError) as exc:
            parser.error(str(exc))
        print(encode(report))
        sys.exit(int(report["alert"]))
    else:
        demo()
