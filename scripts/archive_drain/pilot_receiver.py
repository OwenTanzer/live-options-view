"""One Linux process per request. No source, vault, network listener or cleanup."""
import fcntl
import hashlib
import os
import socket
import stat
import sys

if __package__:
    from . import linux_receiver as guard

ROOT = "optionsview-tradier-pilot-20261230"
DAYS = ("2026-12-30", "2026-12-31", "2027-01-04")
LIMITS = {day + "-" + sym: size << 20 for day in DAYS
          for sym, size in (("QQQ", 194), ("IBIT", 120))}
FLOOR = 8 << 30
CAP = 1 << 30
SLACK = 32 << 20
require = guard.require


def open_root():
    root = os.open("/", guard.FLAGS)
    guard.ancestor(root)
    srv = os.open("srv", guard.FLAGS, dir_fd=root)
    guard.ancestor(srv)
    directory = os.open(ROOT, guard.FLAGS, dir_fd=srv)
    guard.owner(directory, stat.S_IFDIR | 0o700)
    require(os.fstat(root).st_dev == os.fstat(srv).st_dev == os.fstat(directory).st_dev)
    return directory


def budget(directory, additional=0):
    space = os.fstatvfs(directory)
    require(space.f_frsize > 0 and space.f_favail >= 128)
    require(space.f_bavail * space.f_frsize >= FLOOR + SLACK + additional)
    base = os.fstat(directory)
    used = max(4096, base.st_blocks * 512)
    with os.scandir(directory) as entries:
        for index, entry in enumerate(entries):
            require(index < len(LIMITS) * 4)
            slot, _, kind = entry.name.partition(".")
            require(slot in LIMITS and kind in ("stage", "bin", "verify", "restore"))
            info = entry.stat(follow_symlinks=False)
            require(info.st_dev == base.st_dev and info.st_mode == stat.S_IFREG | 0o600)
            require(info.st_uid == base.st_uid and info.st_gid == base.st_gid)
            require(info.st_size <= (LIMITS[slot] if kind in ("stage", "bin") else 64))
            if kind in ("stage", "bin"):
                if kind == "bin":
                    stage = os.stat(slot + ".stage", dir_fd=directory, follow_symlinks=False)
                    require(info.st_nlink == 2 and os.path.samestat(stage, info))
                    continue  # already charged to the retained staging inode
                require(info.st_nlink in (1, 2))
            else:
                require(info.st_nlink == 1)
            used += max(4096, info.st_size, info.st_blocks * 512)
    require(used + additional + SLACK <= CAP)


def persist(directory, name, data, final=None):
    budget(directory, len(data))
    fd = os.open(name, os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_NOFOLLOW,
                 0o600, dir_fd=directory)
    with os.fdopen(fd, "r+b", buffering=0) as handle:
        guard.owner(fd, stat.S_IFREG | 0o600)
        budget(directory, len(data))
        os.posix_fallocate(fd, 0, len(data))
        budget(directory)
        for pos in range(0, len(data), 1 << 20):
            block = data[pos:pos + (1 << 20)]
            budget(directory)
            require(handle.write(block) == len(block))
            budget(directory)
        os.fsync(fd)
        os.fsync(directory)
        budget(directory)
        if final:
            require(os.path.samestat(os.fstat(fd), os.stat(name, dir_fd=directory,
                                                          follow_symlinks=False)))
            # Link the held inode, never a reopened staging pathname.
            os.link("/proc/self/fd/" + str(fd), final, dst_dir_fd=directory,
                    follow_symlinks=True)
            os.fsync(directory)
            budget(directory)


def request(directory, action, slot, pin, size, stream):
    require(slot in LIMITS and 28 < size <= LIMITS[slot])
    require(action in ("put", "verify", "restore", "preflight"))
    require(len(pin) == 64 and bytes.fromhex(pin).hex() == pin)
    fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
    budget(directory)
    if action == "preflight":
        require(not stream.read(1))
        budget(directory, LIMITS[slot])
        require(not any(name.startswith(slot + ".") for name in os.listdir(directory)))
        return b"ready"
    name = slot + ".bin"
    if action == "put":
        data = stream.read(size + 1)
        require(len(data) == size and hashlib.sha256(data).hexdigest() == pin)
        persist(directory, slot + ".stage", data, name)
        return pin.encode()
    require(not stream.read(1))
    if action == "restore":
        marker = os.open(slot + ".verify", os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory)
        with os.fdopen(marker, "rb") as previous:
            require(previous.read(65) == pin.encode())
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    with os.fdopen(fd, "rb") as handle:
        guard.owner(fd, stat.S_IFREG | 0o600)
        info = os.fstat(fd)
        require(info.st_size == size and info.st_nlink == 2)
        persist(directory, slot + "." + action, pin.encode())
        data = handle.read(size + 1)
        require(os.path.samestat(info, os.stat(name, dir_fd=directory, follow_symlinks=False)))
        require(len(data) == size and hashlib.sha256(data).hexdigest() == pin)
        return data


if __name__ == "__main__":
    require(os.getuid() == os.getgid() == 1000)
    require(hashlib.sha256(socket.gethostname().encode()).hexdigest() ==
            "078073f74046001b72f7e66136d70d5e60c4054c75416eb236e983e53a2621f5")
    os.umask(0o077)
    sys.stdout.buffer.write(request(open_root(), *sys.argv[1:4], int(sys.argv[4]), sys.stdin.buffer))
