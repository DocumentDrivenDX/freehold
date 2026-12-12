#!/usr/bin/env python3
"""Compare warm direct and routed Qwen4 SSE streams from one client."""

import argparse
import json
import statistics
import time
import urllib.request
import uuid
from pathlib import Path

MODEL = "qwen4-35b-a3b"


def stream(base, model, key, prompt, session):
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "chat_template_kwargs": {"enable_thinking": False},
        "max_tokens": 128,
        "temperature": 0,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    req = urllib.request.Request(
        base.rstrip("/") + "/chat/completions",
        json.dumps(payload).encode(),
        {"Authorization": "Bearer " + key, "Content-Type": "application/json", "X-Session-Id": session},
    )
    start = time.perf_counter()
    first = last = tokens = None
    done = False
    with urllib.request.urlopen(req, timeout=120) as response:
        backend = response.headers.get("X-Qwen-Backend")
        for line in response:
            if not line.startswith(b"data:"):
                continue
            data = line[5:].strip()
            if data == b"[DONE]":
                done = True
                break
            event = json.loads(data)
            if event.get("usage"):
                tokens = event["usage"]["completion_tokens"]
            if any(
                choice.get("delta", {}).get(field)
                for choice in event.get("choices", [])
                for field in ("content", "reasoning", "reasoning_content")
            ):
                last = time.perf_counter()
                if first is None:
                    first = last
    if not done or first is None or last <= first or not tokens:
        raise RuntimeError(f"incomplete stream measurement for {backend or model}")
    return backend, (1000 * (first - start), (tokens - 1) / (last - first), tokens)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path, help="active router config, with paths visible to this client")
    parser.add_argument("prompt", type=Path)
    parser.add_argument("--runs", type=int, default=3)
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("at least one run is required")

    cfg = json.loads(args.config.read_text())
    backends = [b for b in cfg["backends"] if b["enabled"]]
    router = f"http://{cfg['listen']}/v1"
    key = Path(cfg["keyFile"]).read_text().strip()
    prompt = args.prompt.read_text()
    sessions = {}
    for _ in range(3 * len(backends)):
        session = str(uuid.uuid4())
        backend, _ = stream(router, MODEL, key, prompt, session)
        sessions.setdefault(backend, session)
        if all(b["name"] in sessions for b in backends):
            break

    for b in backends:
        name = b["name"]
        direct_key = Path(b["keyFile"]).read_text().strip()
        session = sessions[name]
        stream(b["url"], b["model"], direct_key, prompt, session)
        endpoints = {
            "direct": (b["url"], b["model"], direct_key),
            "routed": (router, MODEL, key),
        }
        results = {path: [] for path in endpoints}
        for index in range(args.runs):
            order = ("routed", "direct") if index % 2 else ("direct", "routed")
            for path in order:
                backend, row = stream(*endpoints[path], prompt, session)
                if path == "routed" and backend != name:
                    raise RuntimeError(f"session moved from {name} to {backend}")
                results[path].append(row)
        for path, rows in results.items():
            ttft, rate, tokens = map(statistics.median, zip(*rows))
            print(f"{name:12} {path:6}  TTFT {ttft:6.1f} ms  decode {rate:6.1f} tok/s"
                  f"  {tokens:g} output tokens  n={len(rows)}", flush=True)


if __name__ == "__main__":
    main()
