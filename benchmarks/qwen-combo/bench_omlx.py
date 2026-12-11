#!/usr/bin/env python3
"""One warm-up and two timed streams against a local oMLX server.

The prompt is benchmarks/coding-prompt.txt. Thinking is off, temperature is 0,
and the completion cap is 128 tokens. Load time stays in the warm-up request.
"""
import json
import sys
import subprocess
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PROMPT = (ROOT / "benchmarks" / "coding-prompt.txt").read_text()
URL = "http://127.0.0.1:18080/v1/chat/completions"


def footprint():
    try:
        out = subprocess.check_output(["pgrep", "-f", "omlx serve"], text=True)
    except subprocess.CalledProcessError:
        return None
    pids = [line.strip() for line in out.splitlines() if line.strip()]
    best = None
    for pid in pids:
        try:
            text = subprocess.check_output(["footprint", "-p", pid], text=True, stderr=subprocess.DEVNULL)
        except subprocess.CalledProcessError:
            continue
        phys = None
        for line in text.splitlines():
            if "phys_footprint" in line:
                parts = line.split()
                # footprint prints bytes in the last column of the phys_footprint row
                for part in parts:
                    if part.isdigit():
                        phys = int(part)
                break
        if phys is not None and (best is None or phys > best):
            best = phys
    swap = subprocess.check_output(["sysctl", "-n", "vm.swapusage"], text=True).strip()
    return {"phys_footprint_bytes": best, "swap": swap}


def one_request(model):
    body = {
        "model": model,
        "messages": [{"role": "user", "content": PROMPT}],
        "max_tokens": 128,
        "temperature": 0,
        "stream": True,
        "stream_options": {"include_usage": True},
        "chat_template_kwargs": {"enable_thinking": False},
    }
    req = urllib.request.Request(
        URL,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    start = time.perf_counter()
    first = None
    usage = None
    text = []
    with urllib.request.urlopen(req, timeout=1800) as resp:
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
            choices = event.get("choices") or []
            if not choices:
                continue
            delta = (choices[0].get("delta") or {}).get("content") or ""
            if delta and first is None:
                first = time.perf_counter()
            if delta:
                text.append(delta)
    end = time.perf_counter()
    completion = (usage or {}).get("completion_tokens")
    prompt_tokens = (usage or {}).get("prompt_tokens")
    decode_s = (end - first) if first is not None else None
    return {
        "ttft_s": None if first is None else round(first - start, 3),
        "total_s": round(end - start, 3),
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion,
        "decode_tps": None
        if not completion or not decode_s or decode_s <= 0
        else round((completion - 1) / decode_s, 2),
        "chars": sum(len(part) for part in text),
        "preview": "".join(text)[:240],
    }


def main():
    model = sys.argv[1]
    out = Path(sys.argv[2])
    rows = []
    for label in ("warmup", "run1", "run2"):
        mem_before = footprint()
        row = one_request(model)
        row["label"] = label
        row["model"] = model
        row["memory_after"] = footprint()
        row["memory_before"] = mem_before
        rows.append(row)
        print(json.dumps(row), flush=True)
    out.write_text(json.dumps(rows, indent=2) + "\n")
    print("WROTE", out)


if __name__ == "__main__":
    main()
