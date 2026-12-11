#!/usr/bin/env python3
"""Resumable public-artifact download with validated HTTP byte ranges."""
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import sys
import math
import os
from pathlib import Path
import time
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
META = json.loads((ROOT / (sys.argv[1] if len(sys.argv) > 1 else 'benchmarks/model.json')).read_text())
TARGET = ROOT / 'ds4/gguf' / META['file']
PART = TARGET.with_suffix('.gguf.ranged-part')
STATE = TARGET.with_suffix('.gguf.ranges.json')
CHUNK = 32 << 20
SIZE = META['size']
URL = f'https://huggingface.co/{META["repo"]}/resolve/{META["revision"]}/{META["file"]}'


def main():
    if TARGET.exists() and TARGET.stat().st_size == SIZE:
        print('Complete-size artifact exists; verify SHA-256 before using it.', flush=True)
        return
    done = set(json.loads(STATE.read_text())) if STATE.exists() and PART.exists() else set()
    fd = os.open(PART, os.O_CREAT | os.O_RDWR, 0o644)
    os.ftruncate(fd, SIZE)
    count = math.ceil(SIZE / CHUNK)
    start = time.monotonic()
    initial = len(done)

    def get(index):
        low = index * CHUNK
        high = min(SIZE, low + CHUNK) - 1
        expected = f'bytes {low}-{high}/{SIZE}'
        for attempt in range(6):
            try:
                request = urllib.request.Request(URL + f'?download=true&range_part={index}',
                                                 headers={'Range': f'bytes={low}-{high}'})
                with urllib.request.urlopen(request, timeout=120) as response:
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
                state_tmp = STATE.with_suffix('.tmp')
                state_tmp.write_text(json.dumps(sorted(done)))
                state_tmp.replace(STATE)
                elapsed = time.monotonic() - start
                downloaded = min(SIZE, len(done) * CHUNK)
                speed = (len(done) - initial) * CHUNK / max(elapsed, 0.01)
                if len(done) % 16 == 0 or len(done) == count:
                    print(f'{downloaded / 1e9:.2f}/{SIZE / 1e9:.2f} GB; '
                          f'{speed / 1e6:.1f} MB/s; elapsed {elapsed:.0f}s', flush=True)
        os.fsync(fd)
    finally:
        os.close(fd)
    PART.replace(TARGET)
    print('Download complete; benchmark runner will verify full SHA-256.', flush=True)


if __name__ == '__main__':
    main()
