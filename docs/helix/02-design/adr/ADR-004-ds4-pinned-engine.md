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

Bootstrap clones DS4 at the commit in `benchmarks/m5-comparison.json` and applies `benchmarks/dwarfstar-glm-tool-types.patch`. The llama.cpp plan in `reports/M2 Ultra local serving.md` is a recorded plan and is not built by these scripts; `serve-qwen4.sh` fetches its own separate stack.

## Why We Chose This

Over tracking upstream tip: results would drift. Over building llama.cpp here: it is not what the measured launchers run.

## Consequences

Good: reproducible builds. Trade-offs: moving the pin is a deliberate change that updates the recorded benchmarks.

## Evidence

`bootstrap.sh`, `benchmarks/m5-comparison.json`, `tests/test_bootstrap.py`, `tests/test_pins.py`.

## Concern Impact

- **No concern impact**: this records an existing decision.
