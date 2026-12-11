# Qwen4 on an RTX 3090 Ti with QEngine

As of 11 December 2026, this machine serves **Qwen4-35B-A3B** through the
[club-3090](https://github.com/noonghunna/club-3090) stack on **QEngine 2.1.0**,
on one NVIDIA GeForce RTX 3090 Ti (24,564 MiB, driver 620.85.02) shared with
the desktop compositor and capped at **250 W** (`nvidia-smi` power.limit at
capture time; draw measured 248.89 W). The host has 125.7 GiB of RAM; about
29.9 GiB was available during the measured run while the server process held
81.1 GiB RSS. QEngine keeps the n-gram table and any experts that miss the card
in host RAM: the bench fingerprint recorded **4.32 GB of experts host-backed**
and fp8_e4m3 KV cache. Weights, Docker images, and the club-3090 checkout are
machine-local and not in git; this directory holds the launch scripts, the pi
integration patch, the bench logs, and the agent fixture from the session that
produced them.

## Stack

- Checkout: [noonghunna/club-3090](https://github.com/noonghunna/club-3090)
  (Apache-2.0) at pinned commit
  `597045d768d12486cd30bf63d94b0c8ca07dde1e`, cloned by `serve.sh` into
  `$FREEHOLD_QWEN4_HOME` (default `~/.local/share/freehold/qwen4-3090ti`),
  switched to slug `qengine/qwen4-35b-a3b-single` with `--max-ctx 458752`
  (the 16-slot window this card fits beside the compositor), LiteLLM gateway
  synced on top. A freehold user runs `./serve-qwen4.sh` and never interacts
  with that checkout directly; `lib.sh` pins, clones, patches, and fetches it.
  Weights (~45 GB) and the Docker image are machine-local caches.
- Engine endpoint `http://127.0.0.1:8232` inside container
  `qengine-qwen4-35b-a3b-single`; OpenAI gateway on `http://127.0.0.1:4000`.
- The served model reports 458,752 max context, 16 slots, and both text and
  image input modalities. Sampler defaults in the bench: temperature 0.6,
  top_p 0.95, top_k 20, min_p 0.
- Model directories on the card include `Qwen4-35B-A3B-QE` (the served build)
  and cached variants `qwen4-35b-a3b-qengine-int4-denseint8` and
  `qwen4-35b-a3b-dflash2`.

Start with `../serve-qwen4.sh` (or `qwen4-3090ti/serve.sh`) from anywhere;
it resolves the checkout, applies the pi-setup patch, fetches missing weights
with SHA verification, and launches. Server default effort is high;
`REASONING_EFFORT` overrides it, but this compose accepts only low | high |
xhigh, and QEngine folds medium onto high anyway.

## Measured throughput

`agent-bench.sh` runs club-3090's canonical `scripts/bench.sh` twice against
the live engine: thinking off, then thinking on at effort low (the agent
setting). Full output is in `logs/agent-bench.log`; summaries below are its own
`=== summary ===` lines.

| Metric | Thinking off | Thinking low |
| --- | ---: | ---: |
| Narrative decode (mean, n=5) | 319.1 tok/s (CV 1.5%) | 323.0 tok/s (CV 3.6%) |
| Code decode (mean, n=5) | 501.4 tok/s (CV 2.9%) | 463.3 tok/s (CV 5.2%) |
| TTFT | 33–38 ms | 32–33 ms |
| Prefill @10k prompt | 11,329 tok/s; decode @ depth 215.9 tok/s; TTFT 850 ms | 11,289 tok/s; decode @ depth 242.8 tok/s; TTFT 908 ms |
| Prefill @90k prompt (n=1) | 10,253 tok/s; TTFT 8.78 s | 10,718 tok/s; TTFT 8.40 s |

Thinking costs roughly 8% of short-prompt code decode and adds ~33 ms of TTFT
at short prompts; at 10k depth its decode is noisier (CV 15.8%, range
201–276 tok/s) but not slower on average. Both passes exited 0 with all runs
usable. These numbers will not match club-3090's catalog row for this slug
(302/458 narrative/code, measured on an older engine at 390 W): different
engine version and a lower power cap here.

## Agent settings and the pi test

The chosen configuration for agentic work:

- `pi-local.sh` launches pi with `--model club/qwen4-35b-a3b --thinking low`.
  Low budgets 8,192 thinking tokens; the reply cap is 32,768 so an answer still
  fits after thinking at low or high.
- The Qwen4 chat template accepts only `xhigh | high | low | off` and rejects
  `medium`. Pi's level map sends those names as chat-template kwargs:
  minimal→low, low→low, medium→high, high→high, xhigh→xhigh, max→xhigh. That
  change plus live-route-only listing lives in
  `patches/pi-setup-qwen4.patch`, a diff of club-3090's `scripts/pi-setup.sh`
  against upstream commit `597045d7`. `serve.sh` (via `lib.sh`) clones the
  pinned tree into `$FREEHOLD_QWEN4_HOME` and applies the patch idempotently,
  so no manual step remains.
- Server stays at default effort high; per-request effort comes from pi.

End-to-end check: a temp fixture under `task/` reproduces the failing cart bug
(`subtotal()` summed `unit_price + quantity`: 7+3+11+2 gives 23 where the test
wants 43, and a zero-quantity line gives 8 where the test wants 0 — see
`cart-before.py`). Driving pi with thinking pinned to low fixed it by restoring
multiplication (`cart-after.py`); all three unittests passed, and the agent's
own closing message is retained in `logs/pi-run.log`. This is one small task,
not a capability score.

## What was not measured

No long-context agent session beyond the 90k prefill probe, no concurrency
above the 16 configured slots, no quality sweep, and no repeat at other power
caps. The gpu-unlock experiments elsewhere on this machine (200/250 W benches)
are separate runs and their logs are not included here.