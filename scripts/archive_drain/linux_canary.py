"""Single closed IBIT canary. No scheduler, provisioning, deletion, or general vault exception."""
import hmac
import os
import re
import base64
import json
import subprocess
from pathlib import Path

from .private_cycle import check, completion, day_plan, strict_load, validate_events, verify
from .kalshi import encode, sha

MANIFEST = "794bd1429c507d31736cc84d333f3a956a6f81b818d7ceb11c788575f9eb2f54"
PACK = "aa72e5707b1d1815b2a3714943a240e396899951451dbcc741afe3ab315b582d"
MANIFEST_BYTES = 29772
SIZE = 9823397
WIRE = SIZE + 28
HOST_PIN = "c252f6ce660422c892cbb06b6b06a17011aa60913f1634e36c8e3c23667336f3"
AAD = encode(["linux-ibit-v1", HOST_PIN, "/srv/optionsview-ibit-20261229/one.bin", PACK])
TITLE = "OptionsView Linux IBIT 20261229 - one-time recovery"
ACCOUNT = "0768a804fa9b814bf1384952f08f1ffcd0e5d7564ba391620de402f004e44ba8"
USER = "625793539fd710f83313bebf9cdd93b9e8a21a7ab755f57aa434c9b02d4cc648"


def validate(raw):
    verify(raw, SIZE, PACK)
    manifest = verify(raw[:MANIFEST_BYTES], MANIFEST_BYTES, MANIFEST)
    plan = day_plan("tradier", manifest)
    data = strict_load(manifest)
    pos = MANIFEST_BYTES
    for item in data["artifacts"]:
        key = item["key"]
        size, digest = plan[key]
        part = verify(raw[pos:pos + size], size, digest)
        pos += size
        if key.endswith(".ndjson.gz"):
            validate_events(part, item["records"])
        elif "/summary-" in key:
            completion(data, part)
    check(pos == SIZE)
    return dict(artifacts=len(plan), records=sum(i.get("records", 0) for i in data["artifacts"]),
                manifest=MANIFEST, pack=PACK, reclaim=False)


def _root():
    check(os.name == "nt")
    check(sha(str(Path.home()).encode()) == "7f4b28fa48a1564d0f30dd5c815c60d1fefcf1b46c6c843bf6c99ef562b0d0c0")
    path = Path.home() / "AppData/Local/OptionsView/PrivateEvidence"
    check(path.resolve(strict=True) == path)
    return path


def _path(slot):
    return _root() / ("linux-ibit-20261229." + slot)


def _reserve(slot, data):
    with _path(slot).open("xb") as out:
        check(out.write(data) == len(data))
        out.flush()
        os.fsync(out.fileno())


def _op(*args, data=b""):
    exe = _root().parents[1] / "Microsoft/WinGet/Links/op.exe"
    result = subprocess.run([str(exe), *args, "--format=json"], input=data,
                            capture_output=True, timeout=120)
    check(result.returncode == 0)
    return json.loads(result.stdout)


def _personal():
    check(not any(k.startswith("OP_") for k in os.environ))
    account, = _op("account", "list")
    check(sha(account["account_uuid"].encode()) == ACCOUNT)
    check(sha(account["user_uuid"].encode()) == USER)
    options = ["--account", account["account_uuid"]]
    vault = _op("vault", "get", "Personal", *options)
    check(vault["name"] == "Personal" and re.fullmatch("[a-z0-9]{26}", vault["id"]))
    return [*options, "--vault", vault["id"]]


def _recover(item):
    check(type(item) is str and re.fullmatch("[a-z0-9]{26}", item))
    options = _personal()
    record = _op("item", "get", item, *options)
    check(record["title"] == TITLE and record["id"] == item and record["vault"]["id"] == options[-1])
    field, = [f for f in record["fields"] if f.get("purpose") == "PASSWORD"]
    check(field["type"] == "CONCEALED")
    key = base64.b64decode(field["value"], validate=True)
    check(len(key) == 32)
    return key


def _new_key():
    options = _personal()
    check(all(row["title"] != TITLE for row in _op("item", "list", *options)))
    key = os.urandom(32)
    template = dict(title=TITLE, category="PASSWORD", fields=[
        dict(id="password", type="CONCEALED", purpose="PASSWORD", label="password",
             value=base64.b64encode(key).decode())])
    _reserve("key-attempt", PACK.encode())
    item = _op("item", "create", "-", *options, data=encode(template))["id"]
    _reserve("item", item.encode())
    check(hmac.compare_digest(key, _recover(item)))
    return item, key


def _check_host(entry):
    # Commit to the complete reviewed address, algorithm and Ed25519 public key.
    check(entry.endswith(b"\n") and sha(entry[:-1]) == HOST_PIN)
    return entry.split()[0].decode("ascii")


def _ssh(action, pin, data=b""):
    check(action in ("put", "verify", "restore") and re.fullmatch("[a-f0-9]{64}", pin))
    if action == "put":
        verify(data, WIRE, pin)
    else:
        check(data == b"")
    identity = Path.home() / ".ssh/id_ed25519"
    hosts = _path("host")
    host = _check_host(hosts.read_bytes())
    script = Path(__file__).with_name("linux_receiver.py").read_bytes()
    code = base64.b64encode(script).decode()
    command = f"""/usr/bin/python3 -I -S -c 'import base64;exec(base64.b64decode("{code}"))' {action} {pin}"""
    args = [r"C:\Windows\System32\OpenSSH\ssh.exe", "-F", "none", "-T", "-i", str(identity)]
    for opt in ("BatchMode=yes", "IdentitiesOnly=yes", "StrictHostKeyChecking=yes",
                "HostKeyAlgorithms=ssh-ed25519", "UpdateHostKeys=no", "GlobalKnownHostsFile=none",
                "ConnectTimeout=10", "ConnectionAttempts=1", "ClearAllForwardings=yes",
                "ForwardAgent=no", "UserKnownHostsFile=" + hosts.as_posix()):
        args.extend(["-o", opt])
    result = subprocess.run([*args, Path.home().name.lower() + "@" + host, command], input=data,
                            capture_output=True, timeout=120)
    check(result.returncode == 0)
    return result.stdout


def _binding(key, pin):
    check(type(pin) is str and re.fullmatch("[a-f0-9]{64}", pin))
    return hmac.digest(key, AAD + pin.encode(), "sha256")


def _read(key, pin, action):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    check(action in ("verify", "restore"))
    proof = _binding(key, pin)
    check(hmac.compare_digest(_path("attempt").read_bytes(), proof))
    if action == "restore":
        check(hmac.compare_digest(_path("verified").read_bytes(), proof))
    _reserve(action, proof)
    blob = verify(_ssh(action, pin), WIRE, pin)
    raw = AESGCM(key).decrypt(blob[:12], blob[12:], AAD)
    result = validate(raw)
    _reserve("restored" if action == "restore" else "verified", proof)
    return dict(result, ciphertext=pin, size=WIRE)


def _known():
    return (Path.home() / ".ssh/known_hosts").read_bytes().splitlines()


def run(raw):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    validate(raw)
    known = _known()
    entry, = [line for line in known if sha(line) == HOST_PIN]
    _check_host(entry + b"\n")
    item, key = _new_key()
    _reserve("host", entry + b"\n")
    nonce = os.urandom(12)
    blob = nonce + AESGCM(key).encrypt(nonce, raw, AAD)
    pin = sha(blob)
    validate(AESGCM(key).decrypt(nonce, blob[12:], AAD))
    _reserve("pin", pin.encode())
    _reserve("attempt", _binding(key, pin))
    check(_ssh("put", pin, blob) == pin.encode())
    return dict(_read(key, pin, "verify"), item=item)


def restore(item, pin):
    """Separate operator process. Only the pin, receipts and vault are needed locally."""
    check(_path("item").read_bytes() == item.encode() and _path("pin").read_bytes() == pin.encode())
    return _read(_recover(item), pin, "restore")
