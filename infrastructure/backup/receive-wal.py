#!/usr/bin/python3
import hashlib
import os
from pathlib import Path
import re
import sys
import tempfile

ROOT = Path("/var/lib/library-backup/wal")
COMMAND = r"put ([0-9A-F]{24}(?:\.[0-9A-F]{8}\.backup)?|[0-9A-F]{8}\.history) ([a-f0-9]{64})"
match = re.fullmatch(COMMAND, os.environ.get("SSH_ORIGINAL_COMMAND", ""))
if match is None:
    sys.exit("Invalid WAL upload command")
name, checksum = match.groups()
destination = ROOT / name
digest = hashlib.sha256()
maximum = 64 * 1024 * 1024
size = 0
with tempfile.NamedTemporaryFile(dir=ROOT, prefix=".incoming-") as incoming:
    while chunk := sys.stdin.buffer.read(1024 * 1024):
        size += len(chunk)
        if size > maximum:
            sys.exit("WAL file exceeds size limit")
        incoming.write(chunk)
        digest.update(chunk)
    if not size or digest.hexdigest() != checksum:
        sys.exit("WAL checksum mismatch")
    incoming.flush()
    os.fsync(incoming.fileno())
    try:
        os.link(incoming.name, destination)
    except FileExistsError:
        with destination.open("rb") as existing:
            existing_digest = hashlib.sha256()
            for chunk in iter(lambda: existing.read(1024 * 1024), b""):
                existing_digest.update(chunk)
            if existing_digest.hexdigest() != checksum:
                sys.exit("Existing WAL has different contents")
    directory = os.open(ROOT, os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
