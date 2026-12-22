"""Operations shared by the template readers and bundle verifier."""

import hashlib
import os
import stat
from pathlib import PurePosixPath


class BundleError(ValueError):
    pass


def fail(message):
    raise BundleError(message)


def safe_relative(value):
    if not isinstance(value, str) or not value or any(ord(char) < 32 for char in value):
        fail("Invalid payload path")
    path = PurePosixPath(value)
    if path.is_absolute() or path.as_posix() != value or ".." in path.parts or "\\" in value:
        fail("Invalid payload path")
    return path


def source_at(root, relative):
    current = root
    for part in safe_relative(relative).parts:
        current = current / part
        mode = current.lstat().st_mode
        if not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
            fail(f"Unsupported source type: {relative}")
    return current


def regular_stream(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    stream = os.fdopen(fd, "rb")
    if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
        stream.close()
        fail("Expected a regular file")
    return stream


def digest(stream):
    checksum = hashlib.sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        checksum.update(block)
    return checksum.hexdigest()


def file_digest(path):
    with regular_stream(path) as stream:
        return digest(stream)
