#!/usr/bin/env python3
import hashlib
import json
import sys
from pathlib import Path

from huggingface_hub import snapshot_download

ROOT = Path(__file__).resolve().parents[1]
PIN = json.loads((ROOT / "benchmarks" / "qengine-qwen4.json").read_text())


def digest(path):
    hashed = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(8 * 1024 * 1024), b""):
            hashed.update(chunk)
    return hashed.hexdigest()


def problems(directory, files):
    found = []
    for name, meta in files.items():
        path = directory / name
        if not path.is_file():
            found.append(f"missing {path}")
            continue
        if path.stat().st_size != meta["size"] or digest(path) != meta["sha256"]:
            found.append(f"mismatch {path}")
    return found


def fetch(spec, directory):
    directory.mkdir(parents=True, exist_ok=True)
    snapshot_download(
        repo_id=spec["repo"],
        revision=spec["revision"],
        local_dir=directory,
        allow_patterns=sorted(spec["files"]),
    )


def main():
    if len(sys.argv) != 2:
        print("usage: fetch_weights.py MODEL_ROOT", file=sys.stderr)
        return 2
    root = Path(sys.argv[1])
    for key in ("model", "drafter"):
        spec = PIN[key]
        directory = root / spec["directory"]
        bad = problems(directory, spec["files"])
        if bad:
            print(f"fetching {spec['repo']}@{spec['revision']}", file=sys.stderr)
            fetch(spec, directory)
            bad = problems(directory, spec["files"])
        if bad:
            print("\n".join(bad), file=sys.stderr)
            return 1
        print(f"verified {directory}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
