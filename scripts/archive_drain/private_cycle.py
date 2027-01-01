"""One bounded, repeatable private copy. No scheduler, source writes or reclamation."""
from datetime import date
import gzip
import time
import io
import json
import os
import re

from . import kalshi as k

MAX_FILE = 8 << 20
MAX_TOTAL = 192 << 20
MAX_ITEMS = 512


def check(ok):
    if not ok:
        raise ValueError("incomplete archive proof")


def verify(body, size, digest):
    check(type(body) is bytes and len(body) == size and k.sha(body) == digest)
    return body



# No production trust anchors until independent management review. Never accept
# these from the copy caller, S3 metadata, or the attestation itself.
MANAGEMENT_PIN = None  # (approved account ID, raw Ed25519 verification key)


def strict_load(raw):
    def unique(pairs):
        result = dict(pairs)
        check(len(result) == len(pairs))
        return result

    def invalid(_):
        raise ValueError("non-finite JSON")

    return json.loads(raw, object_pairs_hook=unique, parse_constant=invalid)


def check_target(client, challenge, statement, signature):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    check(MANAGEMENT_PIN is not None and type(statement) is bytes and len(statement) <= 8192)
    account, public_key = MANAGEMENT_PIN
    check(re.fullmatch("[a-f0-9]{32}", account))
    Ed25519PublicKey.from_public_bytes(public_key).verify(signature, statement)
    evidence = strict_load(statement)
    endpoint = f"https://{account}.r2.cloudflarestorage.com"
    check(client.meta.endpoint_url == endpoint)
    issued = evidence.pop("checked_at")
    now = time.time()
    check(type(issued) is int and 0 <= now - issued < 300)
    expected = dict(schema="cloudflare.management.v1", account=account,
                    endpoint=endpoint, bucket=k.BUCKET, challenge=challenge,
                    authenticated=True, public_url=False, custom_domains=[],
                    independent_admins=[], other_readers=[], broad_tokens=[],
                    worker_bindings=[], expiry_rules=[])
    check(k.encode(evidence) == k.encode(expected))


class Vault:
    """Inject a pre-authorized private client and a dedicated recoverable key."""

    def __init__(self, client, key):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        check(type(key) is bytes and len(key) == 32)
        self.cipher = AESGCM(key)
        self.client = self._bound_client = client
        self.challenge = os.urandom(32).hex()
        self._approval = (None, None)

    def authorize(self, statement, signature):
        self._approval = (None, None)
        check(self.client is self._bound_client)
        check_target(self.client, self.challenge, statement, signature)
        self._approval = statement, signature

    def address(self, lane, size, digest):
        check(lane in ("tradier", "scanner", "kalshi"))
        check(type(size) is int and 0 < size <= MAX_FILE)
        check(re.fullmatch("[0-9a-f]{64}", digest))
        return f"preservation/v1/{lane}/{digest}"

    def read(self, lane, size, digest):
        path = self.address(lane, size, digest)
        body = self.client.get_object(Bucket=k.BUCKET, Key=path)["Body"]
        try:
            blob = body.read(size + 29)
        finally:
            body.close()
        check(len(blob) == size + 28)
        raw = self.cipher.decrypt(blob[:12], blob[12:], path.encode())
        return verify(raw, size, digest)

    def save(self, lane, raw):
        size, digest = len(raw), k.sha(raw)
        path = self.address(lane, size, digest)
        nonce = os.urandom(12)
        blob = nonce + self.cipher.encrypt(nonce, raw, path.encode())
        check(self.client is self._bound_client)
        check_target(self.client, self.challenge, *self._approval)
        try:
            self.client.put_object(Bucket=k.BUCKET, Key=path, Body=blob,
                                   IfNoneMatch="*", ContentType="application/octet-stream")
        except Exception as exc:
            if getattr(exc, "response", {}).get("ResponseMetadata", {}).get("HTTPStatusCode") != 412:
                raise
        check(self.read(lane, size, digest) == raw)
        return size, digest


def day_plan(lane, manifest):
    check(lane in ("tradier", "scanner") and len(manifest) <= 1 << 20)
    data = strict_load(manifest)
    if lane == "tradier":
        sym = data["underlying"]
        check(sym in ("QQQ", "IBIT") and data["status"] == "complete")
        check(data["schema_version"] == 2 and data["issue"] == "MOO-169")
        day = data["prefix"].split("/")[-1]
        prefix = ("moo144/tradier" if sym == "QQQ" else "moo144/tradier-ibit") + "/" + day
        check(data["prefix"] == prefix)
    else:
        day = data["day"]
        prefix = "oa203/scanner/" + day
        check(data["kind"] == "scanner-local-census-v1")
    check(date.fromisoformat(day).isoformat() == day)
    plan = {}
    check(0 < len(data["artifacts"]) <= MAX_ITEMS)
    for item in data["artifacts"]:
        name, size, digest = (item[f] for f in ("key", "bytes", "sha256"))
        check(name.startswith(prefix + "/") and name not in plan)
        check(all(re.fullmatch(r"[.a-zA-Z0-9_-]+", part) and part not in (".", "..")
                  for part in name.split("/")))
        check(type(size) is int and 0 < size <= MAX_FILE and re.fullmatch("[0-9a-f]{64}", digest))
        plan[name] = size, digest
    check(sum(s for s, _ in plan.values()) <= MAX_TOTAL)
    if lane == "scanner":
        check(prefix + "/uploads.json" in plan and prefix + "/.uploads-receipt.json" in plan)
    else:
        validate_tradier(data)
    return plan



def validate_tradier(data):
    prefix = data["prefix"]
    day = prefix.split("/")[-1]
    check(re.fullmatch(re.escape(day) + "-[a-f0-9]{12}", data["run_id"]))
    owner = data["run_id"][-12:]
    check(data["partial_reasons"] == [])
    artifacts = data["artifacts"]
    check(len(artifacts) >= 3)
    check(artifacts[0]["key"] == f"{prefix}/run-started-{owner}.json")
    check(artifacts[-1]["key"] == f"{prefix}/summary-{owner}.json")
    for item in artifacts[1:-1]:
        check(re.fullmatch(re.escape(prefix) + r"/[a-f0-9]{12}-part-[0-9]{4,}\.ndjson\.gz",
                           item["key"]))
        check(type(item["records"]) is int and item["records"] > 0)


def completion(data, raw):
    report = strict_load(raw)
    for field in ("schema_version", "issue", "underlying", "run_id", "partial_reasons", "status"):
        check(k.encode(report[field]) == k.encode(data[field]))
    check(report["provider"] == "tradier" and report["stopped_by_signal"] is False)
    check(report["fatal_error"] is None and report["needs_review"] == [])
    check(report["lane_unavailable_reason"] is None and report["spool_overloaded"] is False)
    check(type(report["upload_failures"]) is int and report["upload_failures"] == 0)
    events = data["artifacts"][1:-1]
    check(k.encode(report["event_parts"]) == k.encode(events))
    count = report["total_records_this_run_plus_reconciled"]
    check(type(count) is int and count == sum(x["records"] for x in events))


def validate_events(raw, expected):
    # Bound expanded bytes and individual records even for malformed gzip input.
    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
        remaining = 64 << 20
        records = 0
        while line := stream.readline((1 << 20) + 1):
            remaining -= len(line)
            check(remaining >= 0 and len(line) <= 1 << 20)
            check(isinstance(strict_load(line), dict))
            records += 1
        check(records == expected)


def copy_day(vault, lane, manifest, pinned_digest, read_source, compare=None):
    """Callbacks return bytes bounded to size+1. Only confirmed absence returns None."""
    check(k.sha(manifest) == pinned_digest)
    plan = day_plan(lane, manifest)
    if lane == "tradier":
        data = strict_load(manifest)
        summary = data["artifacts"][-1]["key"]
        report = verify(read_source(summary, plan[summary][0]), *plan[summary])
        completion(data, report)
        counts = {a["key"]: a["records"] for a in data["artifacts"][1:-1]}
    copied = []
    for name, (size, digest) in plan.items():
        if lane == "tradier" and name == summary:
            src = report
        else:
            src = verify(read_source(name, size), size, digest)
        if lane == "tradier" and name in counts:
            validate_events(src, counts[name])
        if lane == "scanner":
            remote = compare(name, size)
            check(remote is None or type(remote) is bytes)
            if remote == src:
                continue
        vault.save(lane, src)
        copied.append(name)
    raw = k.encode(dict(lane=lane, manifest=manifest.decode(), copied=copied))
    size, root = vault.save(lane, raw)
    return replay_day(vault, lane, size, root)


def replay_day(vault, lane, size, root):
    """Scanner receipts cover exceptions only, never a complete day restore."""
    doc = strict_load(vault.read(lane, size, root))
    check(doc["lane"] == lane)
    plan = day_plan(lane, doc["manifest"].encode())
    names = doc["copied"]
    check(len(names) == len(set(names)) and set(names) <= plan.keys())
    if lane == "tradier":
        check(set(names) == plan.keys())
        data = strict_load(doc["manifest"])
        counts = {a["key"]: a["records"] for a in data["artifacts"][1:-1]}
    for name in names:
        body = vault.read(lane, *plan[name])
        if lane == "tradier":
            if name in counts:
                validate_events(body, counts[name])
            elif name == data["artifacts"][-1]["key"]:
                completion(data, body)
    return dict(lane=lane, size=size, root=root, verified=len(names),
                compared_only=len(plan)-len(names), reclaim=False)


def replay_kalshi(vault, owner, size, root):
    manifest = vault.read("kalshi", size, root)
    parts = strict_load(manifest)["parts"]
    check(0 < len(parts) <= k.MAX_PARTS and all(0 < p["size"] <= k.MAX_BYTES for p in parts))

    class Reader:
        def get_object(self, *, Bucket, Key):
            check(Bucket == k.BUCKET)
            if Key == f"{k.PREFIX}/manifests/{root}":
                return {"Body": io.BytesIO(manifest)}
            part, = [p for p in parts if Key == f"{k.PREFIX}/parts/{p['sha256']}"]
            return {"Body": io.BytesIO(vault.read("kalshi", part["size"], part["sha256"]))}

    return k.restore(Reader(), root, size, owner)


def copy_kalshi(vault, query, owner, start, end):
    manifest, parts = k.extract(query, owner, start, end)
    for part in parts:
        vault.save("kalshi", part)
    size, root = vault.save("kalshi", manifest)
    return replay_kalshi(vault, owner, size, root)
