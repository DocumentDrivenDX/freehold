#!/usr/bin/env python3
"""Measure one concurrent Qwen4 wave through a router from its host."""
import argparse
import concurrent.futures
import json
from pathlib import Path
import threading
import time
import urllib.error
import urllib.request
import uuid

MODEL = "qwen4-35b-a3b"


def prompt(shape, nonce):
    task = "Write a complete Python LRU cache with thread safety, annotations, and a unittest suite."
    if shape == "short":
        return f"Request {nonce}. {task}"
    context = "\n".join(
        f"def transform_{i:04d}(entry, index): return (entry.get('sequence_{i:04d}', {i * 7927 + 8311}) "
        f"^ (index * {i * 1291 + 1009})) % {i * 313 + 100003}"
        for i in range(695)
    )
    return f"Request {nonce}. Review this synthetic source snapshot:\n{context}\n\n{task}"


def stream(base, key, session, text, max_tokens, barrier=None):
    body = json.dumps({
        "model": MODEL,
        "messages": [{"role": "user", "content": text}],
        "chat_template_kwargs": {"enable_thinking": False},
        "temperature": 0,
        "stream": True,
        "stream_options": {"include_usage": True},
        "max_tokens": max_tokens,
    }).encode()
    request = urllib.request.Request(
        base + "/chat/completions", body,
        {"Authorization": "Bearer " + key, "Content-Type": "application/json", "X-Session-Id": session},
    )
    if barrier is not None:
        barrier.wait(timeout=10)
    start = time.perf_counter()
    first = last = None
    usage = {}
    backend = None
    done = False
    try:
        with urllib.request.urlopen(request, timeout=50) as response:
            backend = response.headers.get("X-Qwen-Backend")
            for line in response:
                if not line.startswith(b"data:"):
                    continue
                data = line[5:].strip()
                if data == b"[DONE]":
                    done = True
                    break
                event = json.loads(data)
                if event.get("error"):
                    return {"backend": backend, "error": "upstream SSE error"}
                if event.get("usage"):
                    usage = event["usage"]
                if any(choice.get("delta", {}).get(field)
                       for choice in event.get("choices", [])
                       for field in ("content", "reasoning", "reasoning_content")):
                    last = time.perf_counter()
                    if first is None:
                        first = last
    except urllib.error.HTTPError as error:
        return {"backend": backend, "error": f"HTTP {error.code}"}
    except (OSError, ValueError) as error:
        return {"backend": backend, "error": type(error).__name__}
    tokens = usage.get("completion_tokens")
    if not done or first is None or last <= first or not tokens:
        return {"backend": backend, "error": "incomplete stream or missing usage"}
    return {
        "backend": backend, "prompt_tokens": usage["prompt_tokens"], "output_tokens": tokens,
        "ttft_ms": round((first - start) * 1000, 2), "decode_tps": round((tokens - 1) / (last - first), 2),
        "start": start, "last": last,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path, help="active router config with client-visible key-file path")
    parser.add_argument("backend")
    parser.add_argument("shape", choices=("short", "long"))
    parser.add_argument("concurrency", type=int, choices=(1, 2, 4, 8))
    args = parser.parse_args()
    cfg = json.loads(args.config.read_text())
    active = [b["name"] for b in cfg["backends"] if b["enabled"]]
    if args.backend not in active:
        parser.error("target backend must be enabled")
    base = f"http://{cfg['listen']}/v1"
    key = Path(cfg["keyFile"]).read_text().strip()
    for _ in range(3 * len(active)):
        session = str(uuid.uuid4())
        if stream(base, key, session, prompt("short", session), 24)["backend"] == args.backend:
            break
    else:
        parser.error("could not pin a session to the requested backend")

    barrier = threading.Barrier(args.concurrency)
    wave_start = time.time()
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        futures = [pool.submit(stream, base, key, session, prompt(args.shape, str(uuid.uuid4())), 384, barrier)
                   for _ in range(args.concurrency)]
        samples = [future.result() for future in futures]
    for sample in samples:
        if sample["backend"] != args.backend or (args.shape == "long" and sample.get("prompt_tokens", 0) < 16384):
            sample.setdefault("error", "backend changed or prompt shorter than 16K")
    completed = [row for row in samples if "error" not in row]
    overall = 0
    if completed:
        overall = round(sum(row["output_tokens"] for row in completed)
                        / (max(row["last"] for row in completed) - min(row["start"] for row in completed)), 2)
    print(json.dumps({
        "backend": args.backend, "shape": args.shape, "concurrency": args.concurrency,
        "started": wave_start, "ended": time.time(), "aggregate_tps": overall,
        "sum_decode_tps": round(sum(row["decode_tps"] for row in completed), 2), "requests": samples,
        "passed": len(completed) == args.concurrency and min(row["decode_tps"] for row in completed) >= 60,
    }), flush=True)


if __name__ == "__main__":
    main()
