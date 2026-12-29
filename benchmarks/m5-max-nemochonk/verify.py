#!/usr/bin/env python3
import hashlib
import json
import sys
from pathlib import Path

PIN = json.loads((Path(__file__).resolve().parents[1] / "nemochonk-model.json").read_text())["model"]


def main(directory):
    bad = []
    for name, meta in PIN["files"].items():
        path = Path(directory) / name
        if not path.is_file() or path.stat().st_size != meta["size"]:
            bad.append(name)
            continue
        if meta["sha256"]:
            digest = hashlib.sha256()
            with path.open("rb") as handle:
                for chunk in iter(lambda: handle.read(1 << 24), b""):
                    digest.update(chunk)
            if digest.hexdigest() != meta["sha256"]:
                bad.append(name)
    print("failed: " + ", ".join(bad) if bad else f"{len(PIN['files'])} files match {PIN['revision']}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
