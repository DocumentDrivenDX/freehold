---
ddx:
  id: ADR-001
  authoring:
    home: repo
---

# ADR-001: Bind the server to localhost and forward per machine

Status: Accepted. Recorded 2026-12-11 in commit `6622650`.

## Problem

A model server that listens on a network interface exposes private code and weights-backed inference to others.

## Decision

The DS4 servers bind `127.0.0.1:18000` only. The macOS oMLX server binds `127.0.0.1:18080` only. The NVIDIA Qwen4 launcher publishes the engine on `127.0.0.1:8232` and the gateway on `127.0.0.1:4000`. Reaching a machine from elsewhere is done by a per-machine forward (a tailnet forward) that the operator configures on that machine, not by changing the bind.

## Why We Chose This

Over binding all interfaces: any reachable host could use the model. Over a shared reverse proxy in this repository: it would add a multi-tenant surface that is a non-goal.

## Consequences

Good: no public endpoint by default. Trade-offs: remote clients need a per-machine forward that is not stored in the repository.

## Evidence

`SETUP.md` (localhost and forward), `serve-qwen.sh`, `serve-glm.sh`, `serve-omlx.sh`, `tests/test_weight_integrity.py::ServeScriptGateTests::test_servers_bind_localhost_port_18000`, `tests/test_launchers.py` (`OmlxServeTests`).

## Concern Impact

- **No concern impact**: this records an existing decision.
