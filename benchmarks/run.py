#!/usr/bin/env python3
"""Run one model process at a time; preserve commands, outputs and raw timings."""
import datetime
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent.parent
DS4 = ROOT / 'ds4'
OUT = ROOT / 'benchmarks' / 'results'
MODEL = DS4 / 'gguf' / 'GLM-5.3-Flash-Q2.gguf'
OUT.mkdir(exist_ok=True)


def run(name, args):
    command = [str(x) for x in args]
    print(f'{datetime.datetime.now(datetime.timezone.utc).isoformat()} START {name}', flush=True)
    start = time.monotonic()
    with (OUT / f'{name}.stdout').open('w') as stdout, (OUT / f'{name}.stderr').open('w') as stderr:
        proc = subprocess.run(['/usr/bin/time', '-l', *command], cwd=DS4, stdout=stdout, stderr=stderr)
    result = {'command': command, 'exit_code': proc.returncode,
              'wall_seconds': time.monotonic() - start}
    (OUT / f'{name}.json').write_text(json.dumps(result, indent=2) + '\n')
    print(f'END {name}: {result}', flush=True)
    if proc.returncode:
        raise RuntimeError(f'{name} failed; inspect {OUT / (name + ".stderr")}')


def main():
    metadata = json.loads((ROOT / 'benchmarks/model.json').read_text())
    print('Waiting for completed model download.', flush=True)
    while not MODEL.exists():
        time.sleep(30)
    if MODEL.stat().st_size != metadata['size']:
        raise RuntimeError('Model byte size differs from published metadata')
    print('Verifying full model SHA-256.', flush=True)
    digest = hashlib.sha256()
    with MODEL.open('rb') as stream:
        for block in iter(lambda: stream.read(32 << 20), b''):
            digest.update(block)
    if digest.hexdigest() != metadata['lfs']['sha256']:
        raise RuntimeError('Model SHA-256 mismatch')
    (OUT / 'verified-model.json').write_text(json.dumps({**metadata, 'verified_sha256': digest.hexdigest()}, indent=2) + '\n')
    environment = {
        'utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
        'commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=DS4, text=True).strip(),
        'hardware': 'Mac Studio, Apple M2 Ultra, 24 CPU cores, 60 GPU cores, 192 GiB unified memory',
        'os': subprocess.check_output(['sw_vers'], text=True),
        'compiler': subprocess.check_output(['clang', '--version'], text=True),
        'memory_before': subprocess.check_output(['sysctl', 'vm.swapusage'], text=True),
        'mode': 'Metal, resident weights, single session, default kernels and prefill chunk',
    }
    (OUT / 'environment.json').write_text(json.dumps(environment, indent=2) + '\n')
    run('smoke', ['./ds4', '-m', MODEL, '--metal', '--ctx', '4096', '--temp', '0', '--nothink', '-n', '32', '-p', 'Reply with exactly: LOCAL_MODEL_READY'])
    # Raw, fixed-token context sweep: continued-prefill speed, not cold TTFT.
    for repeat in range(1, 4):
        run(f'sweep-{repeat}', ['./ds4-bench', '-m', MODEL, '--metal',
            '--prompt-file', 'speed-bench/promessi_sposi.txt', '--ctx-start', '2048',
            '--ctx-max', '65536', '--step-mul', '2', '--gen-tokens', '128',
            '--warm-weights', '--csv', OUT / f'sweep-{repeat}.csv'])
    prompt = ROOT / 'benchmarks/coding-prompt.txt'
    # Alternate order to reduce systematic warm-up/thermal bias.
    for repeat, modes in enumerate((('plain', 'mtp'), ('mtp', 'plain')), 1):
        for mode in modes:
            args = ['./ds4', '-m', MODEL, '--metal', '--ctx', '32768', '--temp', '0',
                    '--nothink', '-n', '1024', '--prompt-file', prompt]
            if mode == 'mtp':
                args += ['--mtp-timing']
            run(f'coding-{mode}-{repeat}', args)
    run('server-check-process', [sys.executable, ROOT / 'benchmarks/check_server.py'])
    run('server-check-mtp-process', [sys.executable, ROOT / 'benchmarks/check_server.py', '--mtp'])
    run('memory-after', ['sysctl', 'vm.swapusage'])
    (OUT / 'COMPLETE').write_text(datetime.datetime.now(datetime.timezone.utc).isoformat() + '\n')
    subprocess.run([sys.executable, str(ROOT / 'benchmarks/summarize.py')], check=True)
    print('BENCHMARK COMPLETE', flush=True)


if __name__ == '__main__':
    main()
