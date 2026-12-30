"""Supervised pilot library. No scheduler, provider access, provisioning or retirement."""
import base64
from contextvars import ContextVar
import hmac
import os
import re
import subprocess
import zlib
from datetime import datetime, timezone
from pathlib import Path

from . import linux_canary as base
from .kalshi import encode, sha
from .private_cycle import check, completion, day_plan, strict_load, validate_events, verify

DAYS = ("2026-12-30", "2026-12-31", "2027-01-04")
LIMITS = {day + "-" + sym: size << 20 for day in DAYS
          for sym, size in (("QQQ", 194), ("IBIT", 120))}
ROOT = "optionsview-tradier-pilot-20261230"
TITLE = "OptionsView Tradier 20261230 three-close pilot"
# Pin a dedicated Personal item ID and SHA256 of its random 32-byte key at commissioning.
# Never fall back to a canary key or ask the source for a key.
KEY_PIN = None
bound_key = ContextVar('pilot_binding', default=None)


def key():
    check(KEY_PIN is not None or bound_key.get() is not None)
    item, digest = bound_key.get() or KEY_PIN
    check(re.fullmatch("[a-z0-9]{26}", item))
    options = base._personal()
    row = base._op("item", "get", item, *options)
    check(row["id"] == item and row["title"] == TITLE and row["vault"]["id"] == options[-1])
    field, = [f for f in row["fields"] if f.get("purpose") == "PASSWORD"]
    check(field["type"] == "CONCEALED")
    value = base64.b64decode(field["value"], validate=True)
    check(len(value) == 32 and hmac.compare_digest(sha(value), digest))
    return value


def inspect(slot, raw, manifest_pin):
    check(slot in LIMITS and 4 < len(raw) <= LIMITS[slot] - 28)
    size = int.from_bytes(raw[:4], "big")
    check(0 < size <= 1 << 20)
    manifest = verify(raw[4:4+size], size, manifest_pin)
    plan = day_plan("tradier", manifest)
    data = strict_load(manifest)
    check(data["prefix"].split("/")[-1] + "-" + data["underlying"] == slot)
    pos = 4 + size
    counts = 0
    for i, artifact in enumerate(data["artifacts"]):
        length, digest = plan[artifact["key"]]
        part = verify(raw[pos:pos+length], length, digest)
        pos += length
        if i == 0:
            start = strict_load(part)
            check(all(start[k] == data[k] for k in ("run_id", "underlying", "issue")))
        elif i == len(plan) - 1:
            completion(data, part)
        else:
            validate_events(part, artifact["records"])
            counts += artifact["records"]
    check(pos == len(raw))
    return dict(slot=slot, run=data["run_id"], manifest=manifest_pin, pack=sha(raw),
                records=counts, artifacts=len(plan), reclaim=False)


def snapshot(slot, pin, read):
    # Local immutable snapshot adapter: index 0 manifest, then manifest order.
    # Per-call limit is inclusive. No producer spool handles or remote fallback.
    manifest = read(0, (1 << 20) + 1)
    check(len(manifest) <= 1 << 20 and sha(manifest) == pin)
    plan = day_plan("tradier", manifest)
    check(32 + len(manifest) + sum(n for n, _ in plan.values()) <= LIMITS[slot])
    parts = [len(manifest).to_bytes(4, "big"), manifest]
    for i, (n, digest) in enumerate(plan.values(), 1):
        parts.append(verify(read(i, n + 1), n, digest))
    check(read(0, len(manifest) + 1) == manifest)
    return b"".join(parts)


def path(slot, event):
    check(slot in LIMITS)
    return base._root() / (ROOT + "." + slot + "." + event)


def reserve(slot, event, body):
    check(len(body) <= 4096)
    with path(slot, event).open("xb") as out:
        check(out.write(body) == len(body))
        out.flush()
        os.fsync(out.fileno())


def command():
    def packed(name):
        source = Path(__file__).with_name(name).read_bytes()
        return base64.b64encode(zlib.compress(source)).decode("ascii")
    code = ('import base64,zlib,types;guard=types.ModuleType("guard");'
            f'exec(zlib.decompress(base64.b64decode("{packed("linux_receiver.py")}")),guard.__dict__);'
            f'exec(zlib.decompress(base64.b64decode("{packed("pilot_receiver.py")}")))')
    return "/usr/bin/python3 -I -S -c '" + code + "'"


def exchange(action, receipt, payload=b""):
    slot, pin, n = (receipt[k] for k in ("slot", "ciphertext", "size"))
    check(action in ("put", "verify", "restore", "preflight") and slot in LIMITS)
    check(type(n) is int and 28 < n <= LIMITS[slot] and re.fullmatch("[a-f0-9]{64}", pin))
    if action == "put":
        verify(payload, n, pin)
    else:
        check(payload == b"")
    hosts = base._path("host")  # existing pin file, read-only
    host = base._check_host(hosts.read_bytes())
    args = [r"C:\Windows\System32\OpenSSH\ssh.exe", "-F", "none", "-T",
            "-i", str(Path.home() / ".ssh/id_ed25519")]
    for opt in ("BatchMode=yes", "IdentitiesOnly=yes", "StrictHostKeyChecking=yes",
                "HostKeyAlgorithms=ssh-ed25519", "UpdateHostKeys=no", "GlobalKnownHostsFile=none",
                "ConnectTimeout=10", "ConnectionAttempts=1", "ClearAllForwardings=yes",
                "ForwardAgent=no", "UserKnownHostsFile=" + hosts.as_posix()):
        args.extend(["-o", opt])
    remote = command() + f" {action} {slot} {pin} {n}"
    result = subprocess.run([*args, Path.home().name.lower() + "@" + host, remote],
                            input=payload, capture_output=True, timeout=600)
    check(result.returncode == 0)
    return result.stdout


def aad(slot, pin):
    return encode([ROOT, base.HOST_PIN, slot, pin])


def readback(slot, receipt, secret, action):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    check(receipt["slot"] == slot and action in ("verify", "restore"))
    body = encode(receipt)
    check(path(slot, "put").read_bytes() == body)
    if action == "restore":
        check(path(slot, "verified").read_bytes() == body)
    reserve(slot, action, body)
    data = verify(exchange(action, receipt), receipt["size"], receipt["ciphertext"])
    pin = receipt["manifest"]
    raw = AESGCM(secret).decrypt(data[:12], data[12:], aad(slot, pin))
    check(encode(dict(inspect(slot, raw, pin), ciphertext=sha(data), size=len(data))) == body)
    reserve(slot, "verified" if action == "verify" else "restored", body)
    return receipt


def restore(slot, receipt_pin):
    body = path(slot, "verified").read_bytes()
    check(sha(body) == receipt_pin and not path(slot, "restore").exists())
    return readback(slot, strict_load(body), key(), "restore")


def publish(slot, manifest_pin, read, *, before_send=None):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    check(slot in LIMITS and re.fullmatch("[a-f0-9]{64}", manifest_pin))
    if path(slot, "verified").exists():
        body = path(slot, "verified").read_bytes()
        old = strict_load(body)
        check(old["manifest"] == manifest_pin and old["slot"] == slot)
        check(path(slot, "put").read_bytes() == body)
        return dict(status="prior receipt only", receipt=sha(body))
    check(KEY_PIN is not None or bound_key.get() is not None)
    now = datetime.now(timezone.utc)
    check(now.date().isoformat() == slot[:10] and now.hour == 23)
    reserve(slot, "admit", manifest_pin.encode())
    raw = snapshot(slot, manifest_pin, read)
    report = inspect(slot, raw, manifest_pin)
    secret = key()
    nonce = os.urandom(12)
    encrypted = nonce + AESGCM(secret).encrypt(nonce, raw, aad(slot, manifest_pin))
    receipt = dict(report, ciphertext=sha(encrypted), size=len(encrypted))
    end = datetime.now(timezone.utc)
    check(end.date().isoformat() == slot[:10] and end.hour == 23)
    if before_send is not None:
        before_send()
    reserve(slot, "put", encode(receipt))
    check(exchange("put", receipt, encrypted) == receipt["ciphertext"].encode())
    readback(slot, receipt, secret, "verify")
    return dict(status="verified", receipt=sha(encode(receipt)), **receipt)
