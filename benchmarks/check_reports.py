import difflib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

GENERATORS = ('benchmarks/summarize.py', 'benchmarks/repo-eval/summarize.py')
OUTPUTS = (
    'benchmarks/REPORT.md',
    'benchmarks/results/summary.json',
    'benchmarks/repo-eval/REPORT.md',
    'benchmarks/repo-eval/summary.json',
)


def tracked_benchmarks(root):
    listing = subprocess.run(['git', '-C', str(root), 'ls-files', '-z', '--', 'benchmarks'],
                             capture_output=True, check=True).stdout
    return [name.decode() for name in listing.split(b'\0') if name]


def check(root):
    root = Path(root).resolve()
    with tempfile.TemporaryDirectory() as scratch:
        copy = Path(scratch)
        for name in tracked_benchmarks(root):
            if (root / name).is_file():
                (copy / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(root / name, copy / name)
        for name in OUTPUTS:
            (copy / name).unlink()
        for generator in GENERATORS:
            subprocess.run([sys.executable, '-I', str(copy / generator)], cwd=str(copy),
                           check=True, stdout=subprocess.DEVNULL)
        drift = []
        for name in OUTPUTS:
            committed = (root / name).read_text().splitlines(keepends=True)
            if not (copy / name).exists():
                drift.append(name)
                print(f'{name}: not written by its generator')
                continue
            regenerated = (copy / name).read_text().splitlines(keepends=True)
            if committed != regenerated:
                drift.append(name)
                sys.stdout.writelines(difflib.unified_diff(
                    committed, regenerated, f'{name} (committed)', f'{name} (regenerated)'))
    return drift


def main(argv):
    drift = check(argv[1] if len(argv) > 1 else Path(__file__).resolve().parents[1])
    if drift:
        print('check-reports: out of date: ' + ', '.join(drift) + '. Regenerate with '
              'python3 benchmarks/summarize.py and python3 benchmarks/repo-eval/summarize.py',
              file=sys.stderr)
        return 1
    print(f'check-reports: {len(OUTPUTS)} generated files match')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
