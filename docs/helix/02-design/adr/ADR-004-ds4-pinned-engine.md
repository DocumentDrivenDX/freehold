---
ddx:
  id: ADR-004
  authoring:
    home: repo
---

# ADR-004: Run the Qwen3.8 and GLM launchers on a pinned DS4 build

Status: Accepted. Recorded 2026-12-11 in commit `6622650`.

## Problem

An unpinned engine makes results and builds differ between machines.

## Decision

Bootstrap clones DS4 at the commit in `benchmarks/m5-comparison.json` and applies `benchmarks/dwarfstar-glm-tool-types.patch`. DS4 remains the engine for the Qwen3.8 and GLM launchers, the Linux `serve.sh` path, and the macOS fallback when `FREEHOLD_ENGINE=ds4`. The macOS default engine is oMLX 0.8.9, pinned in `benchmarks/omlx-model.json`. The recommended NVIDIA engine is QEngine 2.7.1, pinned by image digest in `benchmarks/qengine-qwen4.json` and started by `serve-qwen4.sh`. The llama.cpp plan in `reports/M2 Ultra local serving.md` is a recorded plan and is not built by these scripts.

## Why We Chose This

Over tracking upstream tip: results would drift. Over building llama.cpp here: it is not what the measured launchers run.

## Consequences

Good: reproducible builds. Trade-offs: moving the pin is a deliberate change that updates the recorded benchmarks.

## Evidence

`bootstrap.sh`, `benchmarks/m5-comparison.json`, `benchmarks/qengine-qwen4.json`, `tests/test_bootstrap.py`, `tests/test_pins.py`.

## Concern Impact

- **No concern impact**: this records an existing decision.
