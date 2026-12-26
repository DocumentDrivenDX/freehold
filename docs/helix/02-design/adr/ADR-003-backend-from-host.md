---
ddx:
  id: ADR-003
  authoring:
    home: repo
---

# ADR-003: Select the build backend from the host

Status: Accepted. Recorded 2026-12-11 in commit `864c608`.

## Problem

Metal, CUDA and ROCm hosts need different DS4 build targets, and one setup should serve all.

## Decision

`ops/backend.sh` detects the backend from the host (Metal on macOS, CUDA when `nvidia-smi` sees a GPU, ROCm when its tools exist) and accepts `MODEL_SERVING_BACKEND` as an override. Impossible choices are refused.

## Why We Chose This

Over a hard-coded Metal build: it fails on Linux. Over a required flag: it makes every setup manual.

## Consequences

Good: one setup for every supported host. Trade-offs: detection relies on host tools being installed.

## Evidence

`ops/backend.sh`, `SETUP.md`, `tests/test_launchers.py` (`BackendDetectionTests`, `BackendMakeTests`).

## Concern Impact

- **No concern impact**: this records an existing decision.
