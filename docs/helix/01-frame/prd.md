---
ddx:
  id: prd
  authoring:
    home: repo
kind: product
---

# Product Requirements Document

## Summary

Freehold is a set of shell and Python scripts that lets an operator serve one open-weight coding model on a machine they run. On macOS it installs pinned oMLX and serves Qwen4-35B-A3B on `127.0.0.1:18080`. On an NVIDIA host the recommended server is Qwen4-35B-A3B on QEngine 2.7.1, started with `serve-qwen4.sh`. On Linux, `serve.sh` builds the DwarfStar4 (DS4) engine at a pinned commit, downloads and verifies the weights, and launches a localhost-only OpenAI-compatible server on `127.0.0.1:18000`. It also ships client installers, a benchmark harness and a repository-pilot protocol. The weights never leave the machine, and no endpoint is public.

## Problem and Goals

### Problem

Running a large open-weight model locally needs an engine build, a 97 to 177 GB weight download and client configuration. Done by hand these steps drift between machines and a corrupted download can start silently.

### Goals

1. A fresh clone reaches a verified, running local model server with the documented commands.
2. The same setup works on Metal, CUDA and ROCm hosts.
3. Every input is pinned and every weight is verified before it serves.
4. The default model choice is backed by recorded evidence.

### Success Metrics

| Metric | Target | Measurement Method |
|--------|--------|--------------------|
| Unit run | All tests pass | `make test` in CI |

### Non-Goals

- No public or internet-facing endpoint.
- No multi-tenant serving or load balancing.
- No concurrent model processes on one machine.
- No weights, DS4 checkout or caches in git.

## Users and Scope

### Primary Persona: Local operator

**Role**: Administers one workstation or GPU host. **Goals**: Serve a private coding model to an agent client. **Pain Points**: Unreproducible builds and unverified downloads.

## Requirements

### Must Have (P0)

1. Reproducible bootstrap, host-selected backend, verified weights, localhost-only server, one model process at a time.

### Should Have (P1)

1. Client catalog installers and the benchmark and repository-evaluation protocol.

### Nice to Have (P2)

1. A second engine path; the llama.cpp plan in `reports/` is not built here.

## Functional Requirements

### Subsystem: Bootstrap

- **FR-1** — Bootstrap checks out DS4 at the commit pinned in `benchmarks/m5-comparison.json`, applies the repository patch and builds. Re-runs are safe and a dirty tree at another commit is refused. Proof: `tests/test_bootstrap.py`, `tests/test_pins.py`.

### Subsystem: Backend selection

- **FR-2** — The build backend (Metal, CUDA or ROCm) is chosen from the host, with an explicit override, and impossible choices are refused. Proof: `tests/test_launchers.py` (`BackendDetectionTests`, `BackendMakeTests`).

### Subsystem: Weight integrity

- **FR-3** — Downloads verify the published SHA-256 and a mismatched file is deleted and refetched. Proof: `tests/test_weight_integrity.py` (`DownloadRangesTests`, `VerifyWeightTests`, `BootstrapGateTests`).
- **FR-4** — Serving refuses a missing or mismatched default weight, using a verified-hash sidecar; a custom model override skips the gate with a note. The NVIDIA launcher refuses a checkpoint or drafter whose SHA-256 does not match `benchmarks/qengine-qwen4.json`. Proof: `tests/test_weight_integrity.py` (`ServeScriptGateTests`, `MidHashMutationTests`), `tests/test_pins.py`.

### Subsystem: Serving

- **FR-5** — The DS4 Qwen and GLM servers bind `127.0.0.1:18000` only. The macOS oMLX server binds `127.0.0.1:18080` only. The NVIDIA Qwen4 launcher publishes the engine on `127.0.0.1:8232` and the gateway on `127.0.0.1:4000`. Proof: `tests/test_weight_integrity.py::ServeScriptGateTests::test_servers_bind_localhost_port_18000`, `tests/test_launchers.py` (`OmlxServeTests`), `tests/test_pins.py`.
- **FR-6** — At most one model process runs; a second start is refused and stop signals only this checkout's processes. Proof: `tests/test_weight_integrity.py` (`QwenServiceTests`).
- **FR-7** — `local-code` launches the agent from the caller's directory against the local server. On macOS that server is oMLX unless `FREEHOLD_ENGINE=ds4`. Proof: `tests/test_launchers.py` (`LocalCodeTests`, `AgentQwenTests`, `OmlxDispatchTests`).

### Subsystem: Client catalog

- **FR-8** — The Pi, OpenCode and Omnigent installers write the local model entry, including on a host without an Omnigent config. Proof: `tests/test_client_installers.py`.

### Subsystem: Evidence

- **FR-9** — Benchmarks and the repository pilot follow `benchmarks/repo-eval/PROTOCOL.md`; duplicated pins in the model, verified and context records agree. Proof: `tests/test_pins.py`.

### Subsystem: Continuous integration

- **FR-10** — Pull requests run the shell syntax check, Python compilation, `make test` and the comment-contract check. Proof: `.github/workflows/ci.yml`.

## Acceptance Test Sketches

| Requirement | Scenario | Input | Expected Output |
|-------------|----------|-------|-----------------|
| FR-4 | Serve with a tampered weight | Stale sidecar | Start refused |

## Technical Context

- **Language/Runtime**: Bash and Python 3.12 run through `uv`.
- **Key Libraries**: PyYAML from `requirements.txt`; DS4 pinned in `benchmarks/m5-comparison.json`.
- **Platform Targets**: macOS (Metal), Linux (CUDA, ROCm).
- Stack decisions are recorded in `docs/helix/02-design/adr/`.

## Constraints, Assumptions, Dependencies

### Constraints

- **Technical**: One resident model needs about 33 GiB for the macOS Qwen4 oQ4e build, about 46 GB of weights plus a 100 GB disk cache for the NVIDIA Qwen4 QEngine build, and about 70 GiB for the DS4 Qwen3.8 Q4K weights.
- **Legal/Compliance**: Scripts are MIT; DS4, weights and task sources keep their own licenses.

### Assumptions and dependencies

- The operator controls the host and any network forward to it. The upstream DS4 repository and the model host supply the pinned files.

## Risks

| Risk | Probability | Impact | Mitigation |
|------|-------------|--------|------------|
| Upstream pin becomes unfetchable | Med | High | The weekly pins workflow, `.github/workflows/pins.yml`, fetches each pin and checks its patch applies |
| Weight host changes a file | Low | High | SHA-256 gate refuses the file |

## Open Questions

- [ ] None recorded. The 2026-12-24 alignment note is a dated snapshot and is superseded by later commits.

## Success Criteria

CI is green on main and every requirement above names a passing test or a recorded document that proves it.
