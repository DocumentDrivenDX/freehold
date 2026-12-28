#!/usr/bin/env python3
import argparse
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sweep


def disk_reader(samples, stop, disk):
    proc = subprocess.Popen(["iostat", "-d", "-w", "1", disk], stdout=subprocess.PIPE, text=True)
    try:
        for line in proc.stdout:
            parts = line.split()
            if len(parts) == 3 and parts[0].replace(".", "").isdigit():
                samples.append(float(parts[2]))
            if stop.is_set():
                break
    finally:
        proc.terminate()


def one(args, ctx, salt):
    prompt = sweep.build_prompt(ctx, args.ratio, salt)
    samples, stop = [], threading.Event()
    reader = threading.Thread(target=disk_reader, args=(samples, stop, args.disk), daemon=True)
    reader.start()
    start, first, end, usage, _ = sweep.stream(args.url, args.model, prompt, args.gen, args.extra, 3600, args.key)
    stop.set()
    n = usage.get("prompt_tokens") or 0
    c = usage.get("completion_tokens") or 0
    details = usage.get("prompt_tokens_details") or {}
    return {
        "context_target": ctx,
        "prompt_tokens": n,
        "cached_tokens": details.get("cached_tokens"),
        "ttft_s": round(first - start, 2) if first else None,
        "decode_tps": round((c - 1) / (end - first), 1) if first and c > 1 else None,
        "disk_read_mb_s_peak": round(max(samples), 1) if samples else None,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:18080/v1/chat/completions")
    ap.add_argument("--model", required=True)
    ap.add_argument("--key", required=True)
    ap.add_argument("--label", required=True)
    ap.add_argument("--contexts", default="32768,131072,253000")
    ap.add_argument("--repeats", type=int, default=2)
    ap.add_argument("--salt", type=int, required=True)
    ap.add_argument("--gen", type=int, default=128)
    ap.add_argument("--disk", default="disk0")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    a.extra = {"chat_template_kwargs": {"enable_thinking": False}}
    a.ratio = 3.3
    sweep.stream(a.url, a.model, "Say hello.", 8, a.extra, 3600, a.key)
    rows = []
    for ctx in [int(x) for x in a.contexts.split(",")]:
        for i in range(a.repeats):
            row = one(a, ctx, a.salt + ctx)
            row.update(label=a.label, request=i + 1)
            rows.append(row)
            print(json.dumps(row), flush=True)
    Path(a.out).write_text(json.dumps(rows, indent=2) + "\n")


if __name__ == "__main__":
    main()
