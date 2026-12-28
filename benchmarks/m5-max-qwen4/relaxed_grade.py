#!/usr/bin/env python3
import csv
import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("agent_eval", HERE / "agent_eval.py")
ae = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ae)
ev = ae.ev

RELAX = {
    "pallets__flask-4992": [("text=False", 'mode="b"')],
    "pallets__flask-5063": [
        ('assert "Subdomain" in result.output', 'assert any(w in result.output for w in ("Subdomain", "Domain", "Host"))'),
        ('assert "Host" in result.output', 'assert any(w in result.output for w in ("Subdomain", "Domain", "Host"))'),
    ],
}


def main():
    rows = []
    for task in ev.TASKS:
        tid = task["instance_id"]
        if tid not in RELAX:
            continue
        variants = [task["test_patch"]]
        for old, new in RELAX[tid]:
            assert old in task["test_patch"], (tid, old)
            variants = [v.replace(old, new) for v in variants]
        if tid == "pallets__flask-4992":
            variants.append(variants[0].replace('mode="b"', 'mode="rb"'))
        repo = ev.ROOT / "repos" / tid
        for src in sorted((HERE / "results" / "repo-eval").glob(f"*/{tid}/source.patch")):
            label = src.parts[-3]
            body = src.read_bytes()
            best = None
            for n, patch in enumerate(variants):
                ev.clean(repo)
                if body:
                    ev.apply(repo, body.decode())
                ev.apply(repo, patch)
                out = HERE / "results" / "relaxed-grade" / label / tid
                g = ev.grade(task, repo, out, f"relaxed{n}")
                ev.clean(repo)
                if best is None or g["failed"] < best["failed"]:
                    best = g
            g = best
            rows.append({"config": label, "task": tid, "failed": g["failed"], "tests": g["tests"], "has_source_patch": bool(body)})
            print(rows[-1], flush=True)
    with (HERE / "results" / "relaxed-grade.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


if __name__ == "__main__":
    sys.exit(main())
