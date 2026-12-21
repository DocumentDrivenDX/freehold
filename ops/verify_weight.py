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
2 file missing, unreadable, or an invalid --sha256 argument. Stdlib only;
safe on any python3 >= 3.8.
"""
import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from stat import S_ISREG

SIDECAR_SUFFIX = '.sha256.verified'
READ_CHUNK = 8 << 20
SHA256_RE = re.compile(r'[0-9a-fA-F]{64}')


def normalize_sha256(value):
    """Return value lowercased when it is exactly 64 hex chars, else raise.

    An explicitly supplied empty string is invalid; None means omitted.
    """
    if value is None:
        return None
    if not isinstance(value, str) or not SHA256_RE.fullmatch(value):
        raise ValueError('--sha256 must be exactly 64 hex characters [0-9a-fA-F]')
    return value.lower()


class FileChangedDuringHash(RuntimeError):
    """Raised when a weight changed size/mtime/inode while being hashed."""


def sidecar_path(weight):
    return Path(str(weight) + SIDECAR_SUFFIX)


def sha256_file(weight):
    digest = hashlib.sha256()
    with open(weight, 'rb') as handle:
        for chunk in iter(lambda: handle.read(READ_CHUNK), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _stat_key(stat_result):
    return (stat_result.st_size, stat_result.st_mtime_ns, stat_result.st_ino)


def sha256_file_stable(weight):
    """Hash the file and prove it did not change during hashing.

    Stats the path before hashing, fstats the open fd before and after
    reading, and stats the path again afterwards; size, mtime_ns, and
    inode must agree everywhere. Raises FileChangedDuringHash otherwise,
    so callers never record a sidecar for a file that moved under them.
    Returns (digest, stat) where stat is the verified state of the file.
    """
    weight = Path(weight)
    stat_before = weight.stat()
    fd = os.open(str(weight), os.O_RDONLY)
    try:
        key_open = _stat_key(os.fstat(fd))
        digest = hashlib.sha256()
        while True:
            chunk = os.read(fd, READ_CHUNK)
            if not chunk:
                break
            digest.update(chunk)
        key_after_read = _stat_key(os.fstat(fd))
    finally:
        os.close(fd)
    stat_after = weight.stat()
    if key_open != key_after_read or _stat_key(stat_before) != key_open \
            or _stat_key(stat_after) != key_open:
        raise FileChangedDuringHash(
            f'{weight} changed (size/mtime/inode) during hashing; refusing to record a sidecar')
    return digest.hexdigest(), stat_after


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


def write_verified_sidecar(weight, digest_hex, stat=None):
    """Record {sha256, size, mtime_ns} atomically after a passing check.

    Writes through a unique NamedTemporaryFile in the same directory and
    swaps it in with os.replace, which replaces an existing sidecar symlink
    instead of following it. If the directory is read-only or full, cleans
    up the temp file, warns on stderr, and returns False so the caller can
    still report the verified hash as a success.

    Pass the stat returned by sha256_file_stable so a change made after
    hashing leaves the sidecar stale instead of vouching for new content.
    """
    weight = Path(weight)
    sidecar = sidecar_path(weight)
    tmp_name = None
    try:
        if stat is None:
            stat = weight.stat()
        payload = json.dumps({'sha256': digest_hex.lower(),
                              'size': stat.st_size,
                              'mtime_ns': stat.st_mtime_ns}, indent=2) + '\n'
        with tempfile.NamedTemporaryFile(mode='wb', dir=str(sidecar.parent),
                                         prefix=sidecar.name + '.', suffix='.tmp',
                                         delete=False) as tmp:
            tmp_name = tmp.name
            tmp.write(payload.encode())
            tmp.flush()
            os.fsync(tmp.fileno())
        os.chmod(tmp_name, 0o644)
        os.replace(tmp_name, str(sidecar))
        tmp_name = None
        _fsync_dir(sidecar.parent)
        return True
    except OSError as exc:
        if tmp_name is not None:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
        print(f'verify_weight: warning: could not write sidecar {sidecar}: {exc}; '
              f'continuing without it', file=sys.stderr, flush=True)
        return False


def read_sidecar(weight):
    """Return the sidecar record, or None when it is absent or untrustworthy.

    Only a regular file is read; a symlinked (or otherwise special) sidecar
    is invalid, which sends the caller to a full SHA-256.
    """
    sidecar = sidecar_path(weight)
    if os.path.islink(sidecar):
        return None
    # O_NOFOLLOW closes the race after islink; O_NONBLOCK keeps a FIFO from hanging.
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
    try:
        fd = os.open(str(sidecar), flags)
    except OSError:
        return None
    try:
        if not S_ISREG(os.fstat(fd).st_mode):
            return None
        with os.fdopen(fd, 'rb', closefd=False) as handle:
            return json.loads(handle.read())
    except (OSError, ValueError):
        return None
    finally:
        os.close(fd)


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
    """Remove a corrupt weight and any stale sidecar next to it.

    When the weight path is a symlink only the link itself is unlinked and
    its target is left untouched. Sidecars are removed as-is too, so a
    symlinked sidecar is never followed.
    """
    weight = Path(weight)
    if weight.is_symlink():
        try:
            weight.unlink()
            print(f'verify_weight: removed symlink {weight}; '
                  f'its target was left untouched', file=sys.stderr, flush=True)
        except FileNotFoundError:
            pass
        except OSError as exc:
            print(f'verify_weight: cannot remove {weight}: {exc}', file=sys.stderr, flush=True)
    else:
        try:
            weight.unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            print(f'verify_weight: cannot remove {weight}: {exc}', file=sys.stderr)
    sidecar = sidecar_path(weight)
    try:
        sidecar.unlink()  # unlinks the sidecar entry itself even if it is a symlink
    except FileNotFoundError:
        pass
    except OSError as exc:
        print(f'verify_weight: cannot remove {sidecar}: {exc}', file=sys.stderr)


def check(weight, expected_sha=None, expected_size=None, delete_on_mismatch=True):
    """Verify one weight file. Returns (verified, detail) with a human-readable detail."""
    weight = Path(weight)
    try:
        expected_sha = normalize_sha256(expected_sha)
    except ValueError as exc:
        return False, f'invalid sha256 argument: {exc}'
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
    try:
        digest, stat = sha256_file_stable(weight)
    except FileChangedDuringHash as exc:
        return False, str(exc)
    if expected_sha is not None and digest != expected_sha:
        detail = f'SHA-256 mismatch for {weight}: {digest} != {expected_sha}'
        if delete_on_mismatch:
            delete_corrupt(weight)
            detail += '; corrupt file and stale sidecar removed'
        return False, detail
    if write_verified_sidecar(weight, digest, stat):
        return True, f'SHA-256 ok {weight}; sidecar written'
    return True, f'SHA-256 ok {weight}; sidecar could not be written (see warning)'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('weight', help='path to the weight file (GGUF or shard)')
    parser.add_argument('--sha256', help='expected published SHA-256 hex digest')
    parser.add_argument('--size', type=int, help='expected file size in bytes')
    parser.add_argument('--no-delete', action='store_true',
                        help='on mismatch, keep the corrupt file instead of deleting it')
    args = parser.parse_args(argv)
    try:
        expected_sha = normalize_sha256(args.sha256)
    except ValueError as exc:
        print(f'verify_weight: {exc}', file=sys.stderr)
        return 2  # reject before touching or deleting any file
    verified, detail = check(args.weight, expected_sha, args.size,
                             delete_on_mismatch=not args.no_delete)
    print(detail, flush=True)
    if verified:
        return 0
    return 2 if detail.startswith('missing') else 1


if __name__ == '__main__':
    raise SystemExit(main())