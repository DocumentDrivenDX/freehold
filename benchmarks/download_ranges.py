#!/usr/bin/env python3
"""Resumable public-artifact download with validated HTTP byte ranges.

Accepts an optional --sha256 <hex> published digest (backwards compatible
when omitted). With a digest, an existing same-size artifact is accepted
only via a valid sidecar or a full SHA-256 check; a corrupt file and its
stale sidecar are deleted and re-downloaded, and a post-download hash
mismatch deletes the artifact and fails. On success the verified-hash
sidecar <weight>.sha256.verified is written atomically through
ops/verify_weight.py.
"""
from concurrent.futures import ThreadPoolExecutor, as_completed
import argparse
import json
import sys
import math
import os
from pathlib import Path
import time
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
OPS = ROOT / 'ops'
if str(OPS) not in sys.path:
    sys.path.insert(0, str(OPS))
import verify_weight  # noqa: E402  (shared portable helper, stdlib only)

CHUNK_DEFAULT = 32 << 20
URLOPEN = urllib.request.urlopen  # module-level indirection so tests can patch


def load_meta(path):
    return json.loads(Path(path).read_text())


def discard_state(part, state):
    """Remove resumable-download bookkeeping; missing or None paths are fine."""
    for path in (state, part):
        if path is None:
            continue
        try:
            Path(path).unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            print(f'download_ranges: cannot remove {path}: {exc}', file=sys.stderr, flush=True)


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


def check_existing(target, size, expected_sha, part=None, state=None):
    """True when the artifact is complete and acceptable; deletes corrupt copies.

    An accepted artifact also clears any leftover partial-download files.
    """
    if not target.exists() or target.stat().st_size != size:
        return False
    if expected_sha is None:
        discard_state(part, state)
        if verify_weight.sidecar_is_valid(target):
            print(f'Sidecar-verified artifact exists: {target}', flush=True)
            return True
        print('Complete-size artifact exists; verify SHA-256 before using it.', flush=True)
        return True
    if verify_weight.sidecar_is_valid(target, expected_sha):
        print(f'Sidecar-verified artifact exists: {target} (fast path)', flush=True)
        discard_state(part, state)
        return True
    digest, stat = verify_weight.sha256_file_stable(target)
    if digest == expected_sha.lower():
        verify_weight.write_verified_sidecar(target, digest, stat)
        print(f'Full SHA-256 ok for existing artifact {target}; sidecar written', flush=True)
        discard_state(part, state)
        return True
    print(f'Corrupt artifact deleted ({digest} != {expected_sha.lower()}): {target}',
          file=sys.stderr, flush=True)
    verify_weight.delete_corrupt(target)
    discard_state(part, state)  # no resumable download survived this corruption
    return False


def finalize(target, expected_sha):
    """Verify the freshly downloaded file and store the sidecar; False on mismatch."""
    if expected_sha is None:
        print('Download complete; benchmark runner will verify full SHA-256.', flush=True)
        return True
    try:
        digest, stat = verify_weight.sha256_file_stable(target)
    except verify_weight.FileChangedDuringHash as exc:
        print(f'Post-download verification failed; deleting {target}: {exc}',
              file=sys.stderr, flush=True)
        verify_weight.delete_corrupt(target)
        return False
    if digest != expected_sha.lower():
        print(f'Post-download SHA-256 mismatch; deleting {target}: '
              f'{digest} != {expected_sha.lower()}', file=sys.stderr, flush=True)
        verify_weight.delete_corrupt(target)
        return False
    verify_weight.write_verified_sidecar(target, digest, stat)
    print(f'Download complete; SHA-256 verified; sidecar written: {target}', flush=True)
    return True


def download(target, part, state, size, url, chunk=None):
    chunk = chunk or CHUNK_DEFAULT
    if not part.exists():
        # Nothing to resume from: a leftover .ranges.json must never be
        # trusted or kept around when there is no partial download.
        discard_state(None, state)
    done = set(json.loads(state.read_text())) if state.exists() and part.exists() else set()
    fd = os.open(part, os.O_CREAT | os.O_RDWR, 0o644)
    os.ftruncate(fd, size)
    count = math.ceil(size / chunk)
    start = time.monotonic()
    initial = len(done)

    def get(index):
        low = index * chunk
        high = min(size, low + chunk) - 1
        expected = f'bytes {low}-{high}/{size}'
        for attempt in range(6):
            try:
                request = urllib.request.Request(url + f'?download=true&range_part={index}',
                                                 headers={'Range': f'bytes={low}-{high}'})
                with URLOPEN(request, timeout=120) as response:
                    if response.status != 206 or response.headers.get('Content-Range') != expected:
                        raise RuntimeError('Unexpected HTTP range response')
                    position = low
                    while data := response.read(1 << 20):
                        if position + len(data) > high + 1:
                            raise RuntimeError('Response exceeds requested range')
                        view = memoryview(data)
                        while view:
                            written = os.pwrite(fd, view, position)
                            position += written
                            view = view[written:]
                    if position != high + 1:
                        raise RuntimeError('Truncated response')
                return index
            except Exception:
                if attempt == 5:
                    raise
                time.sleep(min(30, 2 ** attempt))

    try:
        with ThreadPoolExecutor(max_workers=32) as pool:
            futures = [pool.submit(get, i) for i in range(count) if i not in done]
            for future in as_completed(futures):
                done.add(future.result())
                state_tmp = state.with_suffix('.tmp')
                state_tmp.write_text(json.dumps(sorted(done)))
                state_tmp.replace(state)
                elapsed = time.monotonic() - start
                downloaded = min(size, len(done) * chunk)
                speed = (len(done) - initial) * chunk / max(elapsed, 0.01)
                if len(done) % 16 == 0 or len(done) == count:
                    print(f'{downloaded / 1e9:.2f}/{size / 1e9:.2f} GB; '
                          f'{speed / 1e6:.1f} MB/s; elapsed {elapsed:.0f}s', flush=True)
        os.fsync(fd)
    finally:
        os.close(fd)
    part.replace(target)
    _fsync_dir(target.parent)


def main(argv=None):
    parser = argparse.ArgumentParser(description='Resumable range download with optional SHA-256 gate.')
    parser.add_argument('meta', nargs='?', default='benchmarks/model.json',
                        help='model metadata JSON path (default benchmarks/model.json)')
    parser.add_argument('--sha256', metavar='HEX',
                        help='published SHA-256 hex digest; verifies the download and stores a sidecar')
    args = parser.parse_args(argv)

    try:
        expected = verify_weight.normalize_sha256(args.sha256)
    except ValueError as exc:
        print(f'download_ranges: invalid --sha256: {exc}', file=sys.stderr, flush=True)
        return 2  # reject before touching or deleting any file

    meta_path = Path(args.meta)
    if not meta_path.is_absolute():
        meta_path = ROOT / meta_path
    meta = load_meta(meta_path)
    target = ROOT / 'ds4/gguf' / meta['file']
    part = target.with_suffix('.gguf.ranged-part')
    state = target.with_suffix('.gguf.ranges.json')
    size = meta['size']
    url = f'https://huggingface.co/{meta["repo"]}/resolve/{meta["revision"]}/{meta["file"]}'

    try:
        if check_existing(target, size, expected, part, state):
            return 0
    except verify_weight.FileChangedDuringHash as exc:
        # Something else is writing the artifact: leave it alone and fail.
        print(f'download_ranges: {exc}', file=sys.stderr, flush=True)
        return 1
    download(target, part, state, size, url)
    rc = 0 if finalize(target, expected) else 1
    # Range-state bookkeeping must not survive a completed download (or one
    # deleted after a post-download hash mismatch).
    discard_state(part, state)
    return rc


if __name__ == '__main__':
    raise SystemExit(main())