"""One approved close, direct authenticated GET only. No scheduler or credential discovery."""
import http.client
from contextlib import contextmanager
import os
import re
import ssl
from datetime import date, datetime, timedelta, timezone

from . import three_close as pilot
from .private_cycle import check, day_plan, strict_load, verify
from .kalshi import encode, sha

ACCOUNT_HASH = "5b31fc600be6143aa84e0376184e433795b1636a074c7fe3c006fa90739534a4"
BUCKET = "qqq-options-chain-data"
DEPLOYMENT = "720c55c3-4db1-46cd-b390-7eab659e9f2f"
REVISION = "330721b554744d83ff8cac6f22135a82222964e2"
MAX = 516


def now():
    return datetime.now(timezone.utc)


def digest(text):
    check(type(text) is str and re.fullmatch("[a-f0-9]{64}", text))
    return text


def binding(pin):
    # Pin comes from the independent review receipt, not the file or source.
    path = pilot.base._root() / (pilot.ROOT + ".binding")
    with path.open("rb") as stream:
        raw = stream.read(4097)
    check(len(raw) <= 4096 and sha(raw) == digest(pin))
    b = strict_load(raw)
    check(set(b) == {"item", "key_hash", "reviewer", "account", "access_hash", "root", "billing_bounds"})
    check(b["root"] == pilot.ROOT and re.fullmatch("[a-z0-9]{26}", b["item"]))
    check(re.fullmatch("[a-f0-9]{32}", b["account"]) and sha(b["account"].encode()) == ACCOUNT_HASH)
    for name in ("key_hash", "reviewer", "access_hash"):
        digest(b[name])
    # Independently pinned, contiguous monthly invoice boundaries (end exclusive).
    bounds = b["billing_bounds"]
    check(type(bounds) is list and len(bounds) in (2, 3))
    dates = [date.fromisoformat(s) for s in bounds]
    check(all(28 <= (end - start).days <= 31 for start, end in zip(dates, dates[1:])))
    first, last = date.fromisoformat(pilot.DAYS[0]), date.fromisoformat(pilot.DAYS[-1])
    check(dates[0] <= first < dates[1] and dates[-2] <= last < dates[-1])
    return b


def fresh(slot, issued):
    clock = now()
    check(type(issued) is int and 0 <= clock.timestamp() - issued < 1800)
    check(clock.date().isoformat() == slot[:10] and clock.hour == 23)


def authorize(b, slot, statement, signature):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    check(slot in pilot.LIMITS and type(statement) is bytes and len(statement) <= 4096)
    Ed25519PublicKey.from_public_bytes(bytes.fromhex(b["reviewer"])).verify(signature, statement)
    proof = strict_load(statement)
    issued = proof.pop("issued")
    fresh(slot, issued)
    owner = proof.pop("owner")
    check(re.fullmatch("[a-f0-9]{12}", owner))
    pin = digest(proof.pop("manifest"))
    length = proof.pop("length")
    check(type(length) is int and 0 < length <= 1 << 20)
    cost = proof.pop("total_cents")
    # Each affected period can independently cross one Standard Class B unit.
    fees = proof.pop("tax_and_fees_cents")
    check(type(fees) is int and fees >= 0)
    units = len(b["billing_bounds"]) - 1
    check(type(cost) is int and cost == 36 * units + fees and cost <= 100)
    closed = proof.pop("completed_at")
    check(type(closed) is int and closed <= issued)
    close = datetime.fromisoformat(slot[:10] + "T21:00:00+00:00")
    check(closed >= close.timestamp())
    day, sym = slot[:10], slot[11:]
    prefix = ("moo144/tradier" if sym == "QQQ" else "moo144/tradier-ibit") + "/" + day
    name = prefix + "/manifest-" + owner + ".json"
    expected = dict(binding=sha(encode(b)), slot=slot, bucket=BUCKET, storage="STANDARD",
                    deployment=DEPLOYMENT, revision=REVISION, event="collector_complete",
                    run_id=day + "-" + owner, status="complete", partial_reasons=[],
                    manifest_key=name, writer_stopped=True, rights_confirmed=True,
                    billing_confirmed=True, ledger_confirmed=True, owner_approved=True, per_slot=MAX, total=3096)
    check(encode(proof) == encode(expected))
    return issued, owner, pin, length, name, close


def get(host, credentials, name, limit, match=None):
    from botocore.auth import S3SigV4Auth
    from botocore.awsrequest import AWSRequest
    from botocore.credentials import Credentials
    check(re.fullmatch(r"moo144/tradier(?:-ibit)?/[0-9-]+/[a-z0-9.-]+", name))
    path = "/" + BUCKET + "/" + name
    headers = {"Range": f"bytes=0-{limit-1}", "Accept-Encoding": "identity"}
    if match is not None:
        headers["If-Match"] = match
    request = AWSRequest(method="GET", url="https://" + host + path, headers=headers)
    S3SigV4Auth(Credentials(*credentials), "s3", "auto").add_auth(request)
    conn = http.client.HTTPSConnection(host, timeout=12, context=ssl.create_default_context())
    try:
        conn.request("GET", path, headers=dict(request.headers))
        response = conn.getresponse()
        check(response.status in (200, 206))
        size = int(response.getheader("Content-Length"))
        check(0 < size < limit and not response.chunked)
        if response.status == 206:
            check(response.getheader("Content-Range") == f"bytes 0-{size-1}/{size}")
        check(response.getheader("x-amz-storage-class", "STANDARD") == "STANDARD")
        etag = response.getheader("ETag")
        check(re.fullmatch('"[a-fA-F0-9-]{1,100}"', etag))
        check(match is None or etag == match)
        raw = response.read(limit)
        check(len(raw) == size)
        return raw, etag
    finally:
        conn.close()


@contextmanager
def scoped_key(b):
    check(pilot.KEY_PIN is None and pilot.bound_key.get() is None)
    token = pilot.bound_key.set((b["item"], b["key_hash"]))
    try:
        yield
    finally:
        pilot.bound_key.reset(token)


def acquire(slot, binding_pin, statement, signature, access, secret):
    b = binding(binding_pin)
    issued, owner, pin, length, name, close = authorize(b, slot, statement, signature)
    check(type(access) is str and sha(access.encode()) == b["access_hash"])
    check(type(secret) is str and secret and re.fullmatch("[a-zA-Z0-9]+", access))
    check(pilot.KEY_PIN is None and pilot.bound_key.get() is None)
    check(not pilot.path(slot, "admit").exists())
    check(pilot.exchange("preflight", dict(slot=slot, ciphertext=pin,
                                            size=pilot.LIMITS[slot])) == b"ready")
    host = b["account"] + ".r2.cloudflarestorage.com"
    lease = "moo144/tradier/" + slot[:10] + "/lease.json"
    # Exclusive, never reopened. Six slot names x 516 calls. Reserve before socket I/O.
    with pilot.path(slot, "source").open("xb", buffering=0) as ledger:
        count = 0

        def fetch(key, limit, match=None):
            nonlocal count
            fresh(slot, issued)
            check(count < MAX)
            count += 1
            record = encode([count, sha(key.encode()), limit]) + b"\n"
            check(ledger.write(record) == len(record))
            os.fsync(ledger.fileno())
            return get(host, (access, secret), key, limit, match)

        pilot.reserve(slot, "approval", statement)
        pilot.reserve(slot, "signature", signature)
        first, lease_tag = fetch(lease, 4097)
        identity = strict_load(first)
        check(identity["owner_id"] == owner and identity["run_date"] == slot[:10])
        start = datetime.fromisoformat(identity["acquired_at"])
        expiry = datetime.fromisoformat(identity["expires_at"])
        check(start < expiry and close <= expiry < now() and expiry.timestamp() <= issued)
        check(start.date().isoformat() == slot[:10])
        # Producer 330721b samples now() twice. Bound only that gap (4x observed
        # 25 us), never the actual expiry, close or signed authorization time.
        gap = expiry - start - timedelta(seconds=300)
        check(timedelta(0) <= gap <= timedelta(microseconds=100))
        body, tag = fetch(name, length + 1)
        verify(body, length, pin)
        doc = strict_load(body)
        check(doc["run_id"] == slot[:10] + "-" + owner and doc["underlying"] == slot[11:])
        check(doc["lease"]["owner_id"] == owner and doc["lease"]["run_date"] == slot[:10])
        plan = day_plan("tradier", body)
        check(doc["prefix"] == name.rsplit("/", 1)[0])
        check(len(plan) + 4 <= MAX and 32 + length + sum(n for n, _ in plan.values()) <= pilot.LIMITS[slot])
        parts = [body]
        for key, (n, expected) in plan.items():
            value, _ = fetch(key, n + 1)
            parts.append(verify(value, n, expected))
        check(fetch(name, length + 1, tag) == (body, tag))
        check(fetch(lease, 4097, lease_tag) == (first, lease_tag))
        fresh(slot, issued)
        pilot.reserve(slot, "frozen", encode(dict(manifest=pin, lease=sha(first),
                                                 etag=tag, requests=count, approval=sha(statement))))

    def frozen(index, limit):
        check(len(parts[index]) < limit)
        return parts[index]

    with scoped_key(b):
        return pilot.publish(slot, pin, frozen, before_send=lambda: fresh(slot, issued))



def restore(slot, binding_pin, receipt_pin):
    b = binding(binding_pin)
    check(pilot.KEY_PIN is None)
    with scoped_key(b):
        return pilot.restore(slot, digest(receipt_pin))
