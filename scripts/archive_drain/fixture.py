"""Linux disposable workspace. All names below the root come from the profile."""
import fcntl
import json
import os
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
import re
import stat
import tempfile

from market_data.news import archive
from market_data.news.launch import FENCE_KEY
from . import mediaflow, projection
from .reservation import Ledger
from .readback import DirectoryClient, ExactReads
from .core import capacity, drain, require

DIRECTORY = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
METER = dict(other_stored_bytes=512, reserved_bytes=128, uncertain_bytes=64,
             cap_bytes=1_000_000, recovery_bytes=8192, monthly_put_bytes=2_000_000,
             monthly_requests=21, request_limit=1000, reserved_requests=2)
POLICY = dict(owner="fixture", state="sealed", verified=True, active=False, pending=False,
              pinned=False, holds=[], rights="synthetic-only", retention="fixture-released-v1")


@contextmanager
def directory(parent, path):
    fd = os.dup(parent)
    try:
        for name in path.strip("/").split("/"):
            require(name not in ("", ".", ".."), "unsafe path")
            child = os.open(name, DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def identity(info):
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]


def read_file(parent, name, limit=65536):
    require("/" not in name and name not in ("", ".", ".."), "unsafe file")
    fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=parent)
    with os.fdopen(fd, "rb") as handle:
        before = os.fstat(fd)
        require(stat.S_ISREG(before.st_mode) and before.st_nlink == 1, "unsupported file")
        require(before.st_dev == os.fstat(parent).st_dev, "wrong file mount")
        require(before.st_size <= limit, "size limit")
        body = handle.read(limit + 1)
        after = os.stat(name, dir_fd=parent, follow_symlinks=False)
        require(len(body) == before.st_size and identity(before) == identity(after), "source changed")
        return body, identity(before)


def space(fd, mount, profile):
    stats = os.fstatvfs(fd)
    return dict(device=os.fstat(fd).st_dev, **capacity(
        mount, stats.f_bavail * stats.f_frsize, stats.f_favail,
        peak=profile.max_chunk, backlog=profile.backlog, recovery=profile.recovery))


def banana():
    """Two synthetic volume samples. No host or scanner paths are opened."""
    writer = "/data/spool"
    samples = [{"/data": (500000, 80), "/tmp": (10000000, 900)},
               {"/data": (100000, 12), "/tmp": (10000000, 900)}]
    return [writer_capacity(writer, sample) for sample in samples]


def writer_capacity(writer, mounts):
    path = Path(writer)
    require(path.is_absolute() and ".." not in path.parts, "unknown writer path")
    names = [name for name in mounts if path.is_relative_to(name)]
    require(names, "writer filesystem unknown")
    mount = max(names, key=len)
    require(mount == "/data", "wrong writer mount")
    return capacity(mount, *mounts[mount], peak=65536, backlog=131072, recovery=32768)


class PrivateRunStore:
    """Directory-pinned LocalObjectStore facade. Never list or read unrelated runs."""
    def __init__(self, fd, profile):
        self.versions = {}
        self.fd = fd
        self.profile = profile
        self.local = archive.LocalObjectStore(f"/proc/self/fd/{fd}")

    def name(self, key):
        require(key in self.profile.files, "key outside profile")
        return key.rsplit("/", 1)[1]

    def get_versioned(self, key):
        try:
            body, stamp = read_file(self.fd, self.name(key), self.profile.max_chunk)
            self.versions[self.name(key)] = stamp
        except FileNotFoundError:
            return None
        return body, archive.content_etag(body)

    def put_if_absent(self, key, body, content_type):
        created = self.local.put_if_absent(self.name(key), body, content_type)
        os.fsync(self.fd)
        return created


def snapshot(root, profile):
    files = {}
    ids = {}
    with directory(root, profile.writer_mount) as mount:
        ids["mount"] = identity(os.fstat(mount))[:2]
        with directory(mount, profile.identity) as run:
            ids["run"] = identity(os.fstat(run))
            require(ids["run"][0] == ids["mount"][0], "wrong writer mount")
            for key, name in mediaflow.local_names(profile).items():
                body, ids[name] = read_file(run, name, profile.max_chunk)
                require(body == profile.files[key], "source schema or digest mismatch")
                files[key] = body
            return files, ids, space(run, profile.writer_mount, profile)


def check_seal(raw, profile, root, dest):
    supplied = json.loads(raw)
    require(isinstance(supplied, dict), "unknown seal")
    policy = supplied.get("policy")
    require(isinstance(policy, dict), "unknown policy")
    for field, value in POLICY.items():
        require(field in policy and type(policy[field]) is type(value) and policy[field] == value,
                "policy hold: " + field)
    ids = supplied.get("source")
    require(isinstance(ids, dict), "unknown source")
    require(raw == archive.encode_json(seal(profile, ids, dest)), "unknown seal, destination, or policy field")
    with directory(root, profile.writer_mount) as mount:
        require(identity(os.fstat(mount))[:2] == ids.get("mount"), "wrong writer mount")
    return ids


def fixture_marker(profile, root, dest):
    return archive.encode_json(dict(profile=profile.name, root=identity(os.fstat(root))[:2],
                                    destination=identity(os.fstat(dest))[:2]))


def seal(profile, ids, dest):
    return dict(profile=profile.name, path=profile.writer_mount + "/" + profile.identity,
                policy=POLICY, source=ids, destination=identity(os.fstat(dest))[:2])


def initialize(profile):
    root = Path(tempfile.mkdtemp(prefix="drain-fixture-", dir="."))
    mediaflow.seed(profile, root)
    with directory_cwd(root.name) as fd, directory(fd, "private/" + profile.prefix) as dest:
        _, ids, _ = snapshot(fd, profile)
        (root / "fixture.json").write_bytes(fixture_marker(profile, fd, dest))
        (root / Ledger.name).touch(mode=0o600, exist_ok=False)
        (root / "meter.json").write_bytes(archive.encode_json(METER))
        (root / "seal.json").write_bytes(archive.encode_json(seal(profile, ids, dest)))
    return root.name


@contextmanager
def directory_cwd(name):
    require(re.fullmatch(r"drain-fixture-[a-z0-9_]{8}", name), "expected generated fixture basename")
    fd = os.open(name, DIRECTORY)
    try:
        info = os.fstat(fd)
        require(info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o700, "unsafe fixture")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield fd
    finally:
        os.close(fd)


def check_writers(root):
    for key in (archive.LEASE_KEY, FENCE_KEY):
        parent, name = key.rsplit("/", 1)
        try:
            with directory(root, "private/" + parent) as fd:
                read_file(fd, name)
        except FileNotFoundError:
            continue
        require(False, "writer marker present")


def run(name, mode, report):
    profile = mediaflow.synthetic()
    report.update(profile=profile.name, run_id=profile.identity, mode=mode,
                  state="protected", reclaim_eligible=False, local_bytes=None)
    with directory_cwd(name) as root, directory(root, "private/" + profile.prefix) as dest:
        marker = read_file(root, "fixture.json")
        require(marker[0] == fixture_marker(profile, root, dest), "wrong fixture or destination")
        report["destination"] = space(dest, "private", profile)
        meter_raw = read_file(root, "meter.json")
        meter = json.loads(meter_raw[0])
        require(isinstance(meter, dict), "unknown meter")
        check_writers(root)
        if mode not in ("restore", "replay-index"):
            control = read_file(root, "seal.json")
            expected = check_seal(control[0], profile, root, dest)
            files, ids, report["writer"] = snapshot(root, profile)
            report["local_bytes"] = sum(map(len, files.values()))
            require(expected == ids, "source identity changed")
            profile = replace(profile, files={**profile.files, **files})

        def recheck():
            check_writers(root)
            require(os.path.samestat(os.stat(name, follow_symlinks=False), os.fstat(root)), "root moved")
            for filename, stamp in store.versions.items():
                current = os.stat(filename, dir_fd=dest, follow_symlinks=False)
                require(identity(current) == stamp, "object changed after readback")
            with directory(root, "private/" + profile.prefix) as current:
                require(os.path.samestat(os.fstat(current), os.fstat(dest)), "destination moved")
            require(read_file(root, "fixture.json") == marker, "fixture changed")
            require(read_file(root, "meter.json") == meter_raw, "meter changed")
            if mode not in ("restore", "replay-index"):
                require(read_file(root, "seal.json") == control, "seal or hold changed")
                _, current_ids, report["writer"] = snapshot(root, profile)
                require(current_ids == ids, "source identity changed")
            report["destination"] = space(dest, "private", profile)
            if mode in ("copy-fixture", "inspect"):
                require(report["writer"]["ready"] and report["destination"]["ready"], "capacity hold")
            elif mode == "replay-index":
                require(report["destination"]["ready"], "capacity hold")

        receipt_key = profile.prefix + "commit.json"
        report["projection"] = projection.reconcile(root, profile, receipt_key,
                                                     profile.files[receipt_key], False)
        require(report["projection"] != "conflict", "projection identity conflict, quarantine")
        store = PrivateRunStore(dest, profile)
        ledger = None
        reader = store
        if mode in ("restore", "replay-index"):
            reader = ExactReads(DirectoryClient(store), "fixture-private", profile)
        else:
            ledger = Ledger(root, read_file(root, Ledger.name), profile, meter, report)
        recheck()
        receipt = drain(profile, reader, mode, meter, recheck, report, ledger)
        if receipt is not None:
            repair = mode in ("copy-fixture", "replay-index") and space(root, "index", profile)["ready"]
            report["projection"] = projection.reconcile(root, profile, report["receipt_key"], receipt, repair)
            require(report["projection"] != "conflict", "projection identity conflict, quarantine")
            recheck()
            report.update(state="verified", reclaim_eligible=mode in ("inspect", "copy-fixture"))
