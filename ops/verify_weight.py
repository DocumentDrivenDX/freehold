#!/usr/bin/env python3
"""Shared weight-integrity gate for downloaded GGUF artifacts.

Verifies a weight file against an expected SHA-256 and records a
verified-hash sidecar ``<weight>.sha256.verified`` holding JSON
``{sha256, size, mtime_ns}``. The sidecar is written atomically (temp
file, fsync, rename, directory fsync) only after a passing check, so a
later run can skip re-hashing huge files while the file is untouched.

A sidecar counts as valid only when the recorded size and mtime_ns still
match the file and the recorded sha256 equals the expected digest; any
staleness forces a full SHA-256 recomputation. On mismatch the corrupt
file and the stale sidecar are deleted unless --no-delete is passed, so
the resumable downloader can fetch the artifact again instead of looping
forever on a bad checksum.

Exit codes: 0 verified (fast path or full hash), 1 mismatch/corrupt,
2 file missing or unreadable. Stdlib only; safe on any python3 >= 3.8.
"""
import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

SIDECAR_SUFFIX = '.sha256.verified'
READ_CHUNK = 8 << 20


def sidecar_path(weight):
    return Path(str(weight) + SIDECAR_SUFFIX)


def sha256_file(weight):
    digest = hashlib.sha256()
    with open(weight, 'rb') as handle:
        for chunk in iter(lambda: handle.read(READ_CHUNK), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _fsync_dir(directory):
    try:
        fd = os.open(str(directory), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def write_verified_sidecar(weight, digest_hex):
    """Record {sha256, size, mtime_ns} atomically after a passing check."""
    weight = Path(weight)
    stat = weight.stat()
    payload = json.dumps({'sha256': digest_hex.lower(),
                          'size': stat.st_size,
                          'mtime_ns': stat.st_mtime_ns}, indent=2) + '\n'
    sidecar = sidecar_path(weight)
    tmp = sidecar.with_name(sidecar.name + '.tmp')
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
    try:
        os.write(fd, payload.encode())
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(str(tmp), str(sidecar))
    _fsync_dir(sidecar.parent)


def read_sidecar(weight):
    sidecar = sidecar_path(weight)
    if not sidecar.exists():
        return None
    try:
        return json.loads(sidecar.read_text())
    except (OSError, ValueError):
        return None


def sidecar_is_valid(weight, expected_sha=None):
    record = read_sidecar(weight)
    if not isinstance(record, dict):
        return False
    try:
        stat = Path(weight).stat()
    except OSError:
        return False
    if record.get('size') != stat.st_size:
        return False
    if record.get('mtime_ns') != stat.st_mtime_ns:
        return False
    if expected_sha is not None and record.get('sha256') != expected_sha.lower():
        return False
    return True


def delete_corrupt(weight):
    """Remove a corrupt weight and any stale sidecar next to it."""
    weight = Path(weight)
    for path in (weight, sidecar_path(weight)):
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            print(f'verify_weight: cannot remove {path}: {exc}', file=sys.stderr)


def check(weight, expected_sha=None, expected_size=None, delete_on_mismatch=True):
    """Verify one weight file. Returns (verified, detail) with a human-readable detail."""
    weight = Path(weight)
    if not weight.exists():
        return False, f'missing: {weight}'
    if expected_size is not None and weight.stat().st_size != expected_size:
        detail = (f'size mismatch for {weight}: '
                  f'{weight.stat().st_size} != {expected_size}')
        if delete_on_mismatch:
            delete_corrupt(weight)
        return False, detail + '; corrupt file removed' if delete_on_mismatch else detail
    if sidecar_is_valid(weight, expected_sha):
        return True, f'sidecar-verified {weight} (fast path)'
    digest = sha256_file(weight)
    if expected_sha is not None and digest != expected_sha.lower():
        detail = f'SHA-256 mismatch for {weight}: {digest} != {expected_sha.lower()}'
        if delete_on_mismatch:
            delete_corrupt(weight)
            detail += '; corrupt file and stale sidecar removed'
        return False, detail
    write_verified_sidecar(weight, digest)
    return True, f'SHA-256 ok {weight}; sidecar written'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('weight', help='path to the weight file (GGUF or shard)')
    parser.add_argument('--sha256', help='expected published SHA-256 hex digest')
    parser.add_argument('--size', type=int, help='expected file size in bytes')
    parser.add_argument('--no-delete', action='store_true',
                        help='on mismatch, keep the corrupt file instead of deleting it')
    args = parser.parse_args(argv)
    verified, detail = check(args.weight, args.sha256, args.size,
                             delete_on_mismatch=not args.no_delete)
    print(detail, flush=True)
    if verified:
        return 0
    return 2 if detail.startswith('missing') else 1


if __name__ == '__main__':
    raise SystemExit(main())