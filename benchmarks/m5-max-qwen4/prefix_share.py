#!/usr/bin/env python3
import json
import os
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sweep

URL = "http://127.0.0.1:18080/v1/chat/completions"
MODEL = "Qwen4-35B-A3B-oQ4e-mtp"
KEY = os.environ["FREEHOLD_OMLX_API_KEY"]
EXTRA = {"chat_template_kwargs": {"enable_thinking": False}}


def ask(base, suffix, out, delay=0.0):
    time.sleep(delay)
    start, first, end, usage, _ = sweep.stream(URL, MODEL, base + "\n\n" + suffix, 64, EXTRA, 3600, KEY)
    details = usage.get("prompt_tokens_details") or {}
    out.append({"suffix": suffix[:24], "prompt_tokens": usage.get("prompt_tokens"),
                "cached_tokens": details.get("cached_tokens"), "ttft_s": round(first - start, 2)})


def main():
    base = sweep.build_prompt(int(sys.argv[1]), 3.3, int(sys.argv[2]))
    rows = []
    ask(base, "Question A: who is the main character?", rows)
    ask(base, "Question B: where does the story begin?", rows)
    concurrent = []
    base2 = sweep.build_prompt(int(sys.argv[1]), 3.3, int(sys.argv[2]) + 1)
    threads = [threading.Thread(target=ask, args=(base2, f"Concurrent question {i}", concurrent, i * 3.0)) for i in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    print(json.dumps({"sequential_shared_prefix": rows, "concurrent_shared_prefix": concurrent}, indent=1))


if __name__ == "__main__":
    main()
