---
ddx:
  id: ADR-002
  authoring:
    home: repo
---

# ADR-002: Verify weights by SHA-256 at download and at serve time

Status: Accepted. Recorded 2026-12-21 in commit `9f983a0`.

## Problem

Weights are 70 to 177 GB; a truncated, corrupted or substituted file can load and serve wrong output.

## Decision

Downloads verify the published SHA-256. Serving refuses a missing or mismatched default weight. A verified-hash sidecar bound to the file state makes re-checks fast, and a custom model override skips the gate with a note.

## Why We Chose This

Over trusting the file size: same-size corruption passes. Over hashing on every start: too slow at this size, so the sidecar caches a verified result.

## Consequences

Good: a bad weight never serves. Trade-offs: the first start after a download hashes the whole file. The DS4 launchers, including `agent-qwen.sh`, share `ops/gate.sh`. The macOS oMLX setup checks every pinned file size and SHA-256 in `benchmarks/omlx-model.json`.

## Evidence

`ops/verify_weight.py`, `ops/gate.sh`, `serve-qwen.sh`, `serve-glm.sh`, `agent-qwen.sh`, `ops/omlx-setup.sh`, `ops/omlx-config.py`, `bootstrap.sh`, `tests/test_weight_integrity.py`, `tests/test_pins.py`.

## Concern Impact

- **No concern impact**: this records an existing decision.
