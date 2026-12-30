"""Executed with /usr/bin/python3 -I -S through pinned SSH. Ciphertext only."""
import errno
import hashlib
import os
import socket
import stat
import sys

NAME = "optionsview-ibit-20261229"
SIZE = 9823425
FLAGS = os.O_NOFOLLOW | os.O_DIRECTORY | os.O_RDONLY


def require(ok):
    if not ok:
        raise ValueError("Linux archive guard")


def no_acl(fd):
    for name in ("system.posix_acl_access", "system.posix_acl_default"):
        try:
            os.getxattr(fd, name)
        except OSError as error:
            require(error.errno == errno.ENODATA)
        else:
            raise ValueError("extended or inherited access")


def ancestor(fd):
    info = os.fstat(fd)
    require(info.st_uid == info.st_gid == 0 and info.st_mode == stat.S_IFDIR | 0o755)
    no_acl(fd)


def archive():
    root = os.open("/", FLAGS)
    ancestor(root)
    srv = os.open("srv", FLAGS, dir_fd=root)
    ancestor(srv)
    directory = os.open(NAME, FLAGS, dir_fd=srv)
    require(os.fstat(root).st_dev == os.fstat(srv).st_dev == os.fstat(directory).st_dev)
    return directory


def owner(fd, mode):
    info = os.fstat(fd)
    require(info.st_uid == os.getuid() and info.st_gid == os.getgid() and info.st_mode == mode)
    no_acl(fd)


def create(directory, name, data):
    fd = os.open(name, os.O_EXCL | os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW,
                 0o600, dir_fd=directory)
    with os.fdopen(fd, "wb") as output:
        owner(fd, stat.S_IFREG | 0o600)
        require(output.write(data) == len(data))
        output.flush()
        os.fsync(fd)
    os.fsync(directory)


def serve(action, digest):
    require(action in ("put", "verify", "restore"))
    require(len(digest) == 64 and bytes.fromhex(digest).hex() == digest)
    os.umask(0o077)
    directory = archive()
    owner(directory, stat.S_IFDIR | 0o700)
    if action == "put":
        with os.scandir(directory) as entries:
            require(next(entries, None) is None)
        space = os.fstatvfs(directory)
        require(space.f_bavail * space.f_frsize > 1 << 30)
        data = sys.stdin.buffer.read(SIZE + 1)
        require(len(data) == SIZE and hashlib.sha256(data).hexdigest() == digest)
        create(directory, ".staged", data)
        # link(2) publishes a complete file atomically or fails on collision.
        # Keep the staging link. Both names refer to the same inode.
        os.link(".staged", "one.bin", src_dir_fd=directory, dst_dir_fd=directory,
                follow_symlinks=False)
        os.fsync(directory)
        sys.stdout.buffer.write(digest.encode())
        return
    require(not sys.stdin.buffer.read(1))
    create(directory, action + ".attempt", digest.encode())
    fd = os.open("one.bin", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    with os.fdopen(fd, "rb") as source:
        owner(fd, stat.S_IFREG | 0o600)
        info = os.fstat(fd)
        require(info.st_size == SIZE and info.st_nlink == 2)
        require(os.path.samestat(info, os.stat(".staged", dir_fd=directory,
                                               follow_symlinks=False)))
        data = source.read(SIZE + 1)
    require(len(data) == SIZE and hashlib.sha256(data).hexdigest() == digest)
    sys.stdout.buffer.write(data)


if __name__ == "__main__":
    require(os.getuid() == os.getgid() == 1000)
    require(hashlib.sha256(socket.gethostname().encode()).hexdigest() ==
            "078073f74046001b72f7e66136d70d5e60c4054c75416eb236e983e53a2621f5")
    serve(*sys.argv[1:])
