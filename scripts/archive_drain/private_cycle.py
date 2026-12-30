"""One bounded, repeatable private copy. No scheduler, source writes or reclamation."""
from datetime import date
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


class Vault:
    """Inject a pre-authorized private client and a dedicated recoverable key."""

    def __init__(self, client, key):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        check(type(key) is bytes and len(key) == 32)
        self.cipher = AESGCM(key)
        self.client = client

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
    data = json.loads(manifest)
    if lane == "tradier":
        sym = data["underlying"]
        check(sym in ("QQQ", "IBIT") and data["status"] == "complete")
        check(data["schema_version"] == 2 and data["issue"] == "MOO-169")
        day = data["prefix"].split("/")[-1]
        prefix = ("moo144/tradier" if sym == "QQQ" else "moo144/tradier-ibit") + "/" + day
        check(data["prefix"] == prefix)
        check(any(a["key"].endswith(".ndjson.gz") for a in data["artifacts"]))
        check(any(a["key"].startswith(prefix + "/summary-") for a in data["artifacts"]))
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
    return plan


def copy_day(vault, lane, manifest, pinned_digest, read_source, compare=None):
    """Callbacks return bytes bounded to size+1. Only confirmed absence returns None."""
    check(k.sha(manifest) == pinned_digest)
    plan = day_plan(lane, manifest)
    copied = []
    for name, (size, digest) in plan.items():
        src = verify(read_source(name, size), size, digest)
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
    doc = json.loads(vault.read(lane, size, root))
    check(doc["lane"] == lane)
    plan = day_plan(lane, doc["manifest"].encode())
    names = doc["copied"]
    check(len(names) == len(set(names)) and set(names) <= plan.keys())
    if lane == "tradier":
        check(set(names) == plan.keys())
    for name in names:
        vault.read(lane, *plan[name])
    return dict(lane=lane, size=size, root=root, verified=len(names),
                compared_only=len(plan)-len(names), reclaim=False)


def replay_kalshi(vault, owner, size, root):
    manifest = vault.read("kalshi", size, root)
    parts = json.loads(manifest)["parts"]
    check(0 < len(parts) <= k.MAX_PARTS and all(0 < p["size"] <= k.MAX_BYTES + 4096 for p in parts))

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
