"""Single fixture, single budget epoch. Caller holds the exclusive root flock.

Append and fsync before transmission. An incomplete record blocks further
work. Only authoritative matching readback can settle a sent key.
"""
import hashlib
import json
import os
import stat

from .core import require, validate_meter


class Ledger:
    name = "reservations.jsonl"

    def __init__(self, root, raw, profile, meter, report):
        validate_meter(meter)  # bool + int would silently become an admissible int.
        self.root = root
        self.stamp = raw[1][:2]
        self.pending = set()
        self.requests = 0
        self.attempted = 0
        self.report = report
        self.profile = profile
        self.size = len(raw[0])
        require(not raw[0] or raw[0].endswith(b"\n"), "torn ledger")
        baseline = json.dumps(meter, sort_keys=True).encode()
        self.baseline = hashlib.sha256(baseline).hexdigest()
        for line in raw[0].splitlines():
            epoch, action, value = json.loads(line)
            require(epoch == self.baseline, "meter changed since reservation")
            self.apply(action, value)
        meter["monthly_requests"] += self.requests
        self.summary()

    def summary(self):
        self.report["ledger"] = dict(requests_prepaid=self.requests, attempted_bytes=self.attempted,
                                     unsettled_bytes=sum(len(self.profile.files[k]) for k in self.pending))

    def apply(self, action, value):
        if action == "requests":
            require(type(value) is int and value > 0, "invalid reservation")
            self.requests += value
        elif action == "send":
            require(value in self.profile.files and value not in self.pending, "duplicate send")
            self.pending.add(value)
            self.attempted += len(self.profile.files[value])
        else:
            require(action == "verified" and value in self.pending, "invalid settlement")
            self.pending.remove(value)

    def append(self, action, value):
        record = (json.dumps([self.baseline, action, value]) + "\n").encode()
        require(self.size + len(record) <= 65536, "ledger full")
        fd = os.open(self.name, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=self.root)
        try:
            info = os.fstat(fd)
            require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size == self.size
                    and [info.st_dev, info.st_ino] == self.stamp, "ledger changed")
            require(os.write(fd, record) == len(record), "short reservation")
            os.fsync(fd)
        finally:
            os.close(fd)
        self.size += len(record)
        self.apply(action, value)
        self.summary()

    def reconcile(self, verified, write):
        for key in sorted(self.pending):
            require(verified[key] is not None, "unresolved prior send, quarantine")
            if write:
                self.append("verified", key)
