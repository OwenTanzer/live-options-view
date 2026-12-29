"""Bounded, single-artifact drain over get_versioned + put_if_absent."""
from dataclasses import dataclass
from hashlib import sha256
import time
from typing import Callable


class Hold(Exception):
    """Retain the source. Messages must be safe for the operator report."""


def require(condition, reason):
    if not condition:
        raise Hold(reason)


@dataclass(frozen=True)
class Profile:
    name: str
    identity: str
    writer_mount: str
    prefix: str
    # Ordered immutable objects, manifest penultimate, availability receipt last.
    files: dict[str, bytes]
    restore: Callable
    max_chunk: int = 64 * 1024
    backlog: int = 128 * 1024
    recovery: int = 32 * 1024


def capacity(mount, free, inodes, *, peak, backlog, recovery):
    require(all(type(v) is int and v >= 0 for v in (free, inodes, peak, backlog, recovery)),
            "unknown capacity")
    floor = peak + backlog + recovery
    return dict(mount=mount, free_bytes=free, free_inodes=inodes, floor_bytes=floor,
                headroom_bytes=free - floor, ready=free >= floor and inodes >= 16)


def validate_meter(meter):
    require(isinstance(meter, dict), "unknown meter")
    # Snapshot counters are separate. Never subtract historical PUT bytes from storage.
    require(set(meter) == {"other_stored_bytes", "reserved_bytes", "uncertain_bytes",
                           "cap_bytes", "recovery_bytes", "monthly_put_bytes",
                           "monthly_requests", "request_limit", "reserved_requests"},
            "unknown meter")
    require(all(type(n) is int and n >= 0 for n in meter.values()), "invalid meter")
    require(meter["recovery_bytes"] > 0, "missing recovery reserve")


def reserve(meter, stored, missing, requests):
    validate_meter(meter)
    require(meter["monthly_requests"] + meter["reserved_requests"] + requests + 1
            <= meter["request_limit"], "request reserve exhausted")
    if missing:
        require(stored + meter["other_stored_bytes"] + meter["reserved_bytes"]
                + meter["uncertain_bytes"] + missing + meter["recovery_bytes"]
                <= meter["cap_bytes"], "storage reserve exhausted")


def drain(profile, store, mode, meter, recheck, report, ledger=None):
    """Caller holds the exclusive namespace lock through return. No automatic PUT retry."""
    keys = list(profile.files)
    manifest, receipt = keys[-2:]
    require(all(len(body) <= profile.max_chunk for body in profile.files.values()), "size limit")
    # One inventory, at most one PUT and one readback per missing key, one
    # transient read retry across the whole run. Keep one extra op for recovery.
    reserve(meter, 0, 0, len(keys) + 1)
    report["meter"] = meter
    report.update(gets=0, puts=0, creates=[], create_races=[], put_bytes=0, in_doubt_bytes=0)
    copying = mode == "copy-fixture"
    if copying:
        require(ledger is not None, "missing ledger")
        ledger.append("requests", len(keys) + 1)
    retried = False

    def read(key):
        nonlocal retried
        while True:
            report["gets"] += 1
            try:
                result = store.get_versioned(key)
                break
            except TimeoutError:
                if retried:
                    raise Hold("read timeout, retain and back off")
                retried = True
                time.sleep(0.05)
        if result is None:
            return None
        body, _etag = result
        expected = profile.files[key]
        require(len(body) == len(expected) and sha256(body).digest() == sha256(expected).digest(),
                "size or SHA-256 conflict, quarantine")
        return body

    verified = {key: read(key) for key in keys}
    if ledger is not None:
        ledger.reconcile(verified, copying)
    missing = [k for k in keys if verified[k] is None]
    delta = sum(len(profile.files[k]) for k in missing)
    stored = sum(len(body) for body in verified.values() if body is not None)
    report.update(initial_stored_bytes=stored, stored_bytes=stored,
                  planned_put_bytes=delta, planned_puts=len(missing),
                  receipt_key=receipt, manifest_sha256=sha256(profile.files[manifest]).hexdigest())
    require(verified[receipt] is None or not missing, "incomplete committed archive")
    require(verified[manifest] is None or missing in ([], [receipt]), "manifest missing objects")
    if mode in ("restore", "replay-index"):
        require(not missing, "missing committed archive")
    if missing:
        reserve(meter, stored, delta, len(keys) + 1 + 2 * len(missing))
        require(report["destination"]["ready"] and report["writer"]["ready"], "capacity hold")
        recheck()
        if mode == "inspect":
            report.update(state="ready_to_copy")
            return
        require(mode == "copy-fixture", "copy disabled")
        ledger.append("requests", 2 * len(missing))
        for key in missing:
            recheck()
            body = profile.files[key]
            ledger.append("send", key)
            report["in_doubt_bytes"] = len(body)
            report["puts"] += 1
            report["put_bytes"] += len(body)
            # A lost response stops the run. On restart the versioned inventory
            # resolves it. A lost create race still requires byte verification.
            kind = "application/gzip" if key.endswith(".gz") else "application/json"
            created = store.put_if_absent(key, body, kind)
            require(type(created) is bool, "unknown conditional result")
            report["creates" if created else "create_races"].append(key)
            verified[key] = read(key)
            require(verified[key] is not None, "missing readback")
            report["stored_bytes"] += len(body)
            ledger.append("verified", key)
            report["in_doubt_bytes"] = 0
            require(created, "conditional create race, recheck ownership")
    report["restored"] = profile.restore(verified)
    recheck()
    return verified[receipt]
