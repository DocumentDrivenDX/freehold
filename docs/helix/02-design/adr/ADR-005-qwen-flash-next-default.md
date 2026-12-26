---
ddx:
  id: ADR-005
  authoring:
    home: repo
---

# ADR-005: Make Qwen3.8-Flash-Next Q4K the default model

Status: Accepted. Recorded 2026-12-11 in commit `6622650`.

## Problem

The repository serves a GLM baseline and a Qwen candidate, and needs one default.

## Decision

Qwen3.8-Flash-Next Q4K is the default. In the matched repository pilot it passed 3/3 tasks in 19.0 active minutes against GLM Q2's 1/3 in 40.4 minutes, and the DS4 default-model symlink selects it.

## Why We Chose This

Over GLM Q2: it solved fewer pilot tasks and took longer.

## Consequences

Good: the default is backed by a recorded, matched comparison. Trade-offs: the pilot is small, so the choice is revisited when new measurements follow `benchmarks/repo-eval/PROTOCOL.md`.

## Evidence

`README.md`, `benchmarks/repo-eval/PROTOCOL.md`, `benchmarks/repo-eval/REPORT.md`, `benchmarks/MODEL_AUDIT.md`.

## Concern Impact

- **No concern impact**: this records an existing decision.
