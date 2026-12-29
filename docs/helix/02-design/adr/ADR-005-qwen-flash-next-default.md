---
ddx:
  id: ADR-005
  authoring:
    home: repo
---

# ADR-005: Serve Qwen4-35B-A3B as the default model

Status: Accepted. Recorded 2026-12-11 in commit `6622650`.

## Problem

The repository serves more than one measured model, and each host needs one default.

## Decision

The default model is Qwen4-35B-A3B. On macOS the default server is that model as oQ4e on oMLX, recorded in `reports/Qwen4 M5 Max serving.md` and in the M2 Ultra short runs in `reports/M2 Ultra local serving.md`. On an NVIDIA host the recommended server is Qwen4-35B-A3B on QEngine 2.7.1, recorded in `reports/Qwen4 NVIDIA QEngine serving.md` and started with `serve-qwen4.sh`. The earlier RTX 3090 Ti throughput run is `reports/Qwen4 RTX 3090 Ti QEngine serving.md`. Qwen3.8-Flash-Next Q4K remains the DS4 model. In the matched repository pilot it passed 3/3 tasks in 19.0 active minutes against GLM Q2's 1/3 in 40.4 minutes, and the DS4 default-model symlink selects it. `serve.sh` on a non-Metal host still starts that DS4 server.

## Why We Chose This

Over Qwen3.8-Flash-Next on a Mac: the M2 Ultra short runs decoded Qwen4 on oMLX at 141.8 and 152.3 tok/s, against 34.40 tok/s for DS4 Qwen3.8 and 49.64 tok/s with DS4 MTP. Over DS4 on the same Qwen4 build: the M5 Max measurements found oMLX faster. Over a different NVIDIA model: the recorded NVIDIA servers run Qwen4-35B-A3B on QEngine. Over GLM Q2 on the DS4 path: GLM solved fewer pilot tasks and took longer.

## Consequences

Good: the Mac and NVIDIA recommendations use the same model, and each engine choice is backed by a recorded measurement or a recorded running stack. Trade-offs: the pilots are small, the NVIDIA throughput run is one card, and `serve.sh` on Linux still starts the DS4 Qwen3.8 server. The choice is revisited when new measurements follow `benchmarks/repo-eval/PROTOCOL.md`.

## Evidence

`README.md`, `benchmarks/repo-eval/PROTOCOL.md`, `benchmarks/repo-eval/REPORT.md`, `benchmarks/MODEL_AUDIT.md`, `reports/Qwen4 M5 Max serving.md`, `reports/M2 Ultra local serving.md`, `reports/Qwen4 RTX 3090 Ti QEngine serving.md`, `reports/Qwen4 NVIDIA QEngine serving.md`, `benchmarks/omlx-model.json`, `benchmarks/qengine-qwen4.json`, `benchmarks/qwen-combo/oq4e.json`.

## Concern Impact

- **No concern impact**: this records an existing decision.
