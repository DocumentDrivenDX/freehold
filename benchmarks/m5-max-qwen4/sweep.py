#!/usr/bin/env python3
import argparse
import json
import random
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEXT = (ROOT / "ds4" / "speed-bench" / "promessi_sposi.txt").read_text()
CODE = (ROOT / "benchmarks" / "coding-prompt.txt").read_text()


def footprint_bytes(pid):
    with tempfile.NamedTemporaryFile(suffix=".json") as tmp:
        subprocess.run(
            ["footprint", "-j", tmp.name, "-p", str(pid)], capture_output=True
        )
        try:
            return int(json.load(open(tmp.name))["total footprint"])
        except (ValueError, KeyError, OSError):
            return 0


class Peak:
    def __init__(self, pid):
        self.pid = pid
        self.peak = 0
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)

    def run(self):
        while not self.stop.is_set():
            self.peak = max(self.peak, footprint_bytes(self.pid))
            self.stop.wait(0.5)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        self.thread.join()
        self.peak = max(self.peak, footprint_bytes(self.pid))


def stream(url, model, content, max_tokens, extra, timeout, key=None):
    body = {
        "model": model,
        "messages": [{"role": "user", "content": content}],
        "max_tokens": max_tokens,
        "temperature": 0,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    body.update(extra)
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers)
    start = time.perf_counter()
    first = None
    usage = None
    pieces = 0
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        for raw in resp:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if payload == "[DONE]":
                break
            event = json.loads(payload)
            if event.get("usage"):
                usage = event["usage"]
            for choice in event.get("choices") or []:
                delta = choice.get("delta") or {}
                if delta.get("content") or delta.get("reasoning_content") or delta.get("reasoning"):
                    pieces += 1
                    if first is None:
                        first = time.perf_counter()
    end = time.perf_counter()
    return start, first, end, usage or {}, pieces


def build_prompt(target_tokens, ratio, salt):
    chars = int(target_tokens * ratio)
    reps = chars // len(TEXT) + 1
    body = (TEXT * reps)[:chars]
    return f"[run {salt}] Read the passage, then write a detailed summary of about 400 words and finish with a list of its main characters.\n\n{body}"


def measure(args, ctx, salt):
    ratio = args.ratio.get(ctx, 3.5)
    for _ in range(3):
        prompt = CODE if ctx == 0 else build_prompt(ctx, ratio, salt)
        with Peak(args.pid) as peak:
            start, first, end, usage, pieces = stream(
                args.url, args.model, prompt, args.gen, args.extra, args.timeout, args.key
            )
        n = usage.get("prompt_tokens") or 0
        if ctx == 0 or abs(n - ctx) / ctx < 0.04:
            break
        args.ratio[ctx] = ratio * ctx / max(n, 1)
        ratio = args.ratio[ctx]
    completion = usage.get("completion_tokens") or 0
    decode_s = end - first if first else None
    return {
        "context_target": ctx,
        "prompt_tokens": n,
        "completion_tokens": completion,
        "ttft_s": round(first - start, 3) if first else None,
        "prefill_tps": round(n / (first - start), 1) if first and n else None,
        "decode_tps": round((completion - 1) / decode_s, 2) if decode_s and completion > 1 else None,
        "peak_footprint_gib": round(peak.peak / 2**30, 2),
        "swap": subprocess.run(["sysctl", "-n", "vm.swapusage"], capture_output=True, text=True).stdout.strip(),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:18080/v1/chat/completions")
    ap.add_argument("--model", required=True)
    ap.add_argument("--label", required=True)
    ap.add_argument("--pid-file", required=True)
    ap.add_argument("--contexts", default="512,8192,32768,131072")
    ap.add_argument("--gen", type=int, default=256)
    ap.add_argument("--repeats", type=int, default=2)
    ap.add_argument("--timeout", type=int, default=3600)
    ap.add_argument("--extra", default="{}")
    ap.add_argument("--key")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    args.pid = int(Path(args.pid_file).read_text().split()[0])
    args.extra = json.loads(args.extra)
    args.ratio = {}
    rows = []
    stream(args.url, args.model, "Say hello.", 8, args.extra, args.timeout, args.key)
    for ctx in [int(c) for c in args.contexts.split(",")]:
        for rep in range(args.repeats):
            row = measure(args, ctx, random.randrange(10**9))
            row.update(label=args.label, repeat=rep + 1)
            rows.append(row)
            print(json.dumps(row), flush=True)
    Path(args.out).write_text(json.dumps(rows, indent=2) + "\n")


if __name__ == "__main__":
    sys.exit(main())
