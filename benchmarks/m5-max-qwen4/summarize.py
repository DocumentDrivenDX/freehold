#!/usr/bin/env python3
import csv
import glob
import json
import re
import statistics as st
from pathlib import Path

HERE = Path(__file__).resolve().parent
LOGS = HERE.parents[1] / "logs" / "m5max"
RESULTS = HERE / "results"

OMLX_ACCEPT = re.compile(r"MTP\[\d+\] .*accept=(\d+)/(\d+)")
DS4_ACCEPT = re.compile(r"mtp: (\d+) verify cycles, (\d+) first drafts accepted")


def mean(rows, key):
    values = [r[key] for r in rows if r.get(key) is not None]
    return round(st.mean(values), 1) if values else None


def omlx_acceptance(log):
    path = LOGS / log
    if not path.exists():
        return {}
    hits = [tuple(map(int, m.groups())) for m in map(OMLX_ACCEPT.search, path.read_text().splitlines()) if m]
    return hits[1:]


def main():
    rows_out = []
    for path in sorted(RESULTS.glob("*.json")):
        rows = json.loads(path.read_text())
        if not isinstance(rows, list) or not rows or "prefill_tps" not in rows[0]:
            continue
        for ctx in sorted({r["context_target"] for r in rows}):
            rs = [r for r in rows if r["context_target"] == ctx]
            rows_out.append(
                {
                    "config": path.stem,
                    "context": ctx,
                    "prompt_tokens": rs[0]["prompt_tokens"],
                    "prefill_tps": mean(rs, "prefill_tps"),
                    "decode_tps": mean(rs, "decode_tps"),
                    "decode_min": min(r["decode_tps"] for r in rs),
                    "decode_max": max(r["decode_tps"] for r in rs),
                    "peak_footprint_gib": max(r["peak_footprint_gib"] for r in rs),
                    "runs": len(rs),
                }
            )
    with (RESULTS / "summary.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows_out[0]))
        w.writeheader()
        w.writerows(rows_out)

    repo = []
    for path in sorted(RESULTS.glob("repo-eval/*/*/result.json")):
        r = json.loads(path.read_text())
        repo.append(
            {
                "config": path.parts[-3],
                "task": r["instance_id"],
                "resolved": r["resolved"],
                "seconds": r["seconds"],
                "stop_reason": r["stop_reason"],
                "tests": r["grading"]["tests"],
                "failed": r["grading"]["failed"],
            }
        )
    with (RESULTS / "repo-eval-summary.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(repo[0]))
        w.writeheader()
        w.writerows(repo)

    for config in sorted({r["config"] for r in repo}):
        rs = [r for r in repo if r["config"] == config]
        print(config, f"{sum(r['resolved'] for r in rs)}/{len(rs)}", [r["task"].split("-")[-1] + ("+" if r["resolved"] else "-") for r in rs])
    for r in rows_out:
        print(r)


if __name__ == "__main__":
    main()
