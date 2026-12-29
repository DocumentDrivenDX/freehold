---
ddx:
  id: ADR-006
  authoring:
    home: repo
---

# ADR-006: Run one resident model process at a time

Status: Accepted. Recorded 2026-12-11 in commit `6622650`.

## Problem

The default weights occupy about 33 GiB on the macOS oMLX path, about 46 GB plus a 100 GB disk cache on the NVIDIA Qwen4 path, and about 70 GiB on the DS4 path, so two model processes cannot share a typical host.

## Decision

One model process runs on a host at a time. A second start is refused while the default port already serves, and stop signals only this checkout's processes. The DS4 path serves one session. The macOS oMLX path may accept the concurrent requests pinned in `benchmarks/omlx-model.json` inside that one process.

## Why We Chose This

Over running several models: memory would not fit. Over silently replacing the running model: it would drop the live session.

## Consequences

Good: predictable memory and a single port. Trade-offs: switching models means stopping the current one first.

## Evidence

`SETUP.md`, `ops/qwen-service.py`, `serve-omlx.sh`, `tests/test_weight_integrity.py::QwenServiceTests`, `benchmarks/repo-eval/PROTOCOL.md`, `benchmarks/omlx-model.json`.

## Concern Impact

- **No concern impact**: this records an existing decision.
