#!/usr/bin/env python3
import argparse
import json
import random
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sweep


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--pid-file", required=True)
    ap.add_argument("--key", required=True)
    ap.add_argument("--url", default="http://127.0.0.1:18080/v1/chat/completions")
    ap.add_argument("--context", type=int, default=8192)
    ap.add_argument("--streams", default="1,2,4,8")
    ap.add_argument("--gen", type=int, default=256)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    pid = int(Path(a.pid_file).read_text().split()[0])
    extra = {"chat_template_kwargs": {"enable_thinking": False}}
    ratio = 3.3
    rows = []
    for n in [int(x) for x in a.streams.split(",")]:
        results = [None] * n

        def work(i):
            prompt = sweep.build_prompt(a.context, ratio, random.randrange(10**9))
            results[i] = sweep.stream(a.url, a.model, prompt, a.gen, extra, 3600, a.key)

        threads = [threading.Thread(target=work, args=(i,)) for i in range(n)]
        with sweep.Peak(pid) as peak:
            t0 = time.perf_counter()
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            wall = time.perf_counter() - t0
        per = []
        total = 0
        for start, first, end, usage, _ in results:
            c = usage.get("completion_tokens") or 0
            total += c
            if first and c > 1:
                per.append((c - 1) / (end - first))
        row = {
            "streams": n,
            "context": a.context,
            "prompt_tokens": results[0][3].get("prompt_tokens"),
            "wall_s": round(wall, 1),
            "aggregate_completion_tps_over_wall": round(total / wall, 1),
            "per_stream_decode_tps_mean": round(sum(per) / len(per), 1) if per else None,
            "per_stream_decode_tps_min": round(min(per), 1) if per else None,
            "mean_ttft_s": round(sum(r[1] - r[0] for r in results) / n, 1),
            "peak_footprint_gib": round(peak.peak / 2**30, 2),
        }
        rows.append(row)
        print(json.dumps(row), flush=True)
    Path(a.out).write_text(json.dumps(rows, indent=2) + "\n")


if __name__ == "__main__":
    main()
