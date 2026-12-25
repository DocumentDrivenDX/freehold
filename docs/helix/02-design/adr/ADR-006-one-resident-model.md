---
ddx:
  id: ADR-006
  authoring:
    home: repo
---

# ADR-006: Run one resident model process at a time

Status: Accepted. Recorded 2026-12-11 in commit `6622650`.

## Problem

The default weights occupy about 70 GiB resident, so two model processes cannot share a typical host.

## Decision

One model process serves one session at a time. A second start is refused while port 18000 serves, and stop signals only this checkout's processes.

## Why We Chose This

Over running several models: memory would not fit. Over silently replacing the running model: it would drop the live session.

## Consequences

Good: predictable memory and a single port. Trade-offs: switching models means stopping the current one first.

## Evidence

`SETUP.md`, `ops/qwen-service.py`, `tests/test_weight_integrity.py::QwenServiceTests`, `benchmarks/repo-eval/PROTOCOL.md`.

## Concern Impact

- **No concern impact**: this records an existing decision.
