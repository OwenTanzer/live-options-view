"""Single closed IBIT canary. No scheduler, provisioning, deletion, or general vault exception."""
import hmac
import os
import re
import time
from pathlib import Path

from .private_cycle import check, completion, day_plan, strict_load, validate_events, verify
from .kalshi import encode, sha

ACCOUNT_HASH = "5b31fc600be6143aa84e0376184e433795b1636a074c7fe3c006fa90739534a4"
BUCKET = "optionsview-sealed-canary-20261229"
OBJECT = "v1/one.bin"
MANIFEST = "794bd1429c507d31736cc84d333f3a956a6f81b818d7ceb11c788575f9eb2f54"
PACK = "aa72e5707b1d1815b2a3714943a240e396899951451dbcc741afe3ab315b582d"
MANIFEST_BYTES = 29772
SIZE = 9823397
WIRE = SIZE + 28
# No live writes until the independent verifier's public key is pinned by review.
VERIFIER = None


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


def target(client):
    url = client.meta.endpoint_url
    match = re.fullmatch(r"https://([0-9a-f]{32})\.r2\.cloudflarestorage\.com", url)
    check(match and sha(match[1].encode()) == ACCOUNT_HASH)
    check(client.meta.config.retries.get("total_max_attempts") == 1)
    return url


def aad(client):
    return encode([target(client), BUCKET, OBJECT, PACK])


def _root():
    check(os.name == "nt")
    directory = Path(r"C:\Users\Owen\AppData\Local\OptionsView\PrivateEvidence")
    check(directory.resolve(strict=True) == directory)
    return directory


def _reserve(slot, body):
    # The exclusive file is the transaction. Even a torn record consumes the slot.
    with (_root() / ("sealed-canary-20261229." + slot)).open("xb") as f:
        check(f.write(body) == len(body))
        f.flush()
        os.fsync(f.fileno())


def _binding(key, pin, context):
    check(type(key) is bytes and len(key) == 32)
    check(type(pin) is str and re.fullmatch("[0-9a-f]{64}", pin))
    return hmac.digest(key, b"verified-v1" + context + pin.encode(), "sha256")


def restore(client, key, pinned_ciphertext):
    """Separate operator, same protected MSI ledger. No access to original payload."""
    return _read(client, key, pinned_ciphertext, independent=True)


def _read(client, key, pinned_ciphertext, *, independent):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    context = aad(client)
    binding = _binding(key, pinned_ciphertext, context)
    with (_root() / "sealed-canary-20261229.attempt").open("rb") as f:
        receipt = strict_load(f.read(4096))
    check(receipt["ciphertext"] == pinned_ciphertext and receipt["binding"] == binding.hex())
    if independent:
        with (_root() / "sealed-canary-20261229.verified").open("rb") as f:
            check(hmac.compare_digest(f.read(33), binding))
    _reserve("restore" if independent else "verify", binding)
    stream = client.get_object(Bucket=BUCKET, Key=OBJECT, Range=f"bytes=0-{WIRE}")["Body"]
    try:
        blob = verify(stream.read(WIRE + 1), WIRE, pinned_ciphertext)
    finally:
        stream.close()
    result = validate(AESGCM(key).decrypt(blob[:12], blob[12:], context))
    if not independent:
        _reserve("verified", binding)
    return result


class Canary:
    def __init__(self, client, raw, key):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        validate(raw)
        check(type(key) is bytes and len(key) == 32)
        self._client = self._bound_client = client
        self._key = key
        self.challenge = os.urandom(32).hex()
        nonce = os.urandom(12)
        self._sealed = nonce + AESGCM(key).encrypt(nonce, raw, aad(client))
        self.digest = sha(self._sealed)

    def _gate(self, statement, signature):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        check(self._client is self._bound_client)
        check(VERIFIER is not None and type(statement) is bytes and len(statement) <= 8192)
        Ed25519PublicKey.from_public_bytes(VERIFIER).verify(signature, statement)
        proof = strict_load(statement)
        checked = proof.pop("checked_at")
        check(type(checked) is int and 0 <= time.time() - checked < 300)
        cap = proof.pop("max_incremental_cents")
        check(type(cap) is int and 0 <= cap <= 100)
        expected = dict(schema="r2.owner.ciphertext.canary.v1", authenticated=True,
                        endpoint=target(self._client), account_hash=ACCOUNT_HASH,
                        bucket=BUCKET, object=OBJECT, challenge=self.challenge,
                        manifest=MANIFEST, ciphertext=self.digest, bytes=WIRE,
                        storage="Standard", empty=True, public_url=False, custom_domains=[],
                        worker_bindings=[], external_readers=[], expiry_rules=[], notifications=[],
                        existing_super_admins=2, existing_all_bucket_tokens=6,
                        inventory_matches_review=True, admins_ciphertext_only=True,
                        dedicated_key_recovered=True, owner_only_key=True,
                        billing_cliff_excluded=True, max_puts=1, max_gets=2)
        check(encode(proof) == encode(expected))

    def run(self, statement, signature):
        """Reserve once on the designated MSI. A failed or ambiguous PUT consumes the attempt."""
        self._gate(statement, signature)
        binding = _binding(self._key, self.digest, aad(self._client))
        receipt = dict(binding=binding.hex(), object=OBJECT, bucket=BUCKET, ciphertext=self.digest, bytes=WIRE,
                       manifest=MANIFEST, statement=sha(statement), reclaim=False)
        _reserve("attempt", encode(receipt))
        self._gate(statement, signature)
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        blob = verify(self._sealed, WIRE, self.digest)
        validate(AESGCM(self._key).decrypt(blob[:12], blob[12:], aad(self._client)))
        self._gate(statement, signature)
        self._client.put_object(Bucket=BUCKET, Key=OBJECT, Body=blob,
                                ContentType="application/octet-stream", IfNoneMatch="*")
        return _read(self._client, self._key, self.digest, independent=False)
