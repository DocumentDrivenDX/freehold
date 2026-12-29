# Freehold alignment and work queue, 2026-12-24

This is a dated snapshot of `c24bebb`. Later commits added CI, the HELIX
marker, the oMLX macOS default, and the M5 Max measurements. Do not treat the
queue below as the current state of the repository.

Base: `origin/main` at `c24bebb`. In flight elsewhere: branch `easel/qwen4-router` (adds `qwen4-router/`, edits `.gitignore`). It is not touched here. There were no open pull requests or issues at alignment time; the slices built since are listed by number in the queue.

This is a dated snapshot. File:line references and test counts are as of `c24bebb`.

## Governing artifacts

The repository has no HELIX artifacts: no `.helix.yml`, no `docs/helix/`, no vision, PRD, feature specs, ADRs, designs, test plan or roadmap. Desired state was taken from `README.md`, `SETUP.md` and `AGENTS.md`. The decisions those files record are:

- localhost-only binding
- one model process at a time
- the DS4 pin in `benchmarks/m5-comparison.json`
- SHA-256-verified weights
- a backend chosen from the host
- the comment contract

Implementation was taken from the scripts, `tests/`, the recorded evidence under `benchmarks/`, `logs/` and `qwen4-3090ti/logs/`, and git history. The repository has no CI.

## Five-line summary

1. Scripts and docs mostly agree. These checked out: ports, context, tokens, cache sizes, bootstrap flags, the model revision, SHA and size pins, the context-script hashes, every README number, and both generated reports, which regenerate byte-identical.
2. Nothing is running the tests. There is no CI, and a bare `python3 -m unittest` fails one test because PyYAML is missing. With `requirements.txt` installed the suite passes: 49 passed, 1 skipped, about 5 minutes on this Mac.
3. The code is ahead of the docs on the serve-time weight gate. The gate, its sidecar and its skip rules are not documented.
4. The docs are ahead of the code in three places:
   - The client installers crash on a host without Omnigent.
   - `local-code` and `agent-qwen.sh` run the weight without the gate.
   - `serve-glm.sh` relies on DS4 defaults for its localhost binding.
5. Prose is stale against later evidence:
   - The M2 Ultra Qwen4 and Flash-Next runs in `benchmarks/qwen-combo/` are never cited.
   - `MODEL_AUDIT.md` still calls Qwen untested.
   - "Unmeasured" is applied to the measured 3090 Ti report.
   - Committed files carry personal tailnet hosts, IPs and absolute paths.

## Findings

### Code behind specs
- F1. The SETUP "after the server answers" step should work on any host, but it crashes. `ops/install-local-model.py:28` and `ops/install-hel-model.py:26` read `~/.omnigent/config.yaml` with no existence check, so they crash on a host without Omnigent after Pi and OpenCode have already been rewritten.
- F2. SETUP says `local-code` uses "the same model" as the server, but it runs the weight with no SHA-256 gate (`agent-qwen.sh:8`). `serve-qwen.sh` and `serve-glm.sh` gate it. Lines 8–84 of those two scripts are a near-verbatim duplicate, which breaks the single-code-path rule.
- F3. SETUP says the server listens on `127.0.0.1:18000` only. `serve-glm.sh:86` passes no `--host` or `--port`, so this rests on unverified DS4 defaults.

### Specs behind code
- F4. The serve-time weight gate is undocumented: refusal on a missing or mismatched weight, the `.sha256.verified` sidecar, the skip for a custom `-m`, and the `--help`/`--version` bypass. README and SETUP mention SHA checks only for bootstrap and `run.py`.
- F5. Launcher text is wrong in three places:
  - README "starts … with Metal" and `local-code:18` "Uses Metal": the backend is chosen from the host.
  - `local-code:20` "Pass --help runtime" is garbled.
  - README calls the root by an old workspace name, and its opening says `ds4/` and `.venv/` are present in what is a fresh clone.
- F6. Stale or contradicted prose:
  - README:35-37 says `reports/` is unmeasured, but the 3090 Ti report is measured.
  - README calls `benchmarks/REPORT.md` "the human-readable summary" without saying it covers only the GLM baseline.
  - README:162 says 69.74 GiB resident; every engine log says 69.73.
  - `MODEL_AUDIT.md:5-7,150-151` call Qwen untested, and its upstream-tip section has no date.
- F7. The M2 Ultra evidence in `benchmarks/qwen-combo/` (commit `5abdc8d`) is never cited. Its figures: Qwen4 oMLX decode about 130–152 tok/s, Flash-Next DS4 34.4 tok/s plain and 49.6 with MTP at 8K. README:36, SETUP:176 and `reports/M2 Ultra local serving.md` still say these were not measured.
- F8. `qwen4-3090ti/lib.sh:28` claims `hf_transfer` is installed, but `requirements.txt` does not install it. `benchmarks/model.json` uses `pointer_size` where its siblings use `pointerSize`.
- F9. `benchmarks/run.py`, `check_server.py` and `summarize.py` work only for GLM on macOS (GLM model, `/usr/bin/time -l`, `--metal`, a hardcoded host string). SETUP says the same commands run on Linux. `summarize.py` ignores `results/api-qwen/api-mtp`. `run.py` re-implements the SHA check instead of using `ops/verify_weight.py`.
- F10. `benchmarks/repo-eval/finalize.py:23` holds an absolute path and the stale text "default-model symlink still selects GLM".

### Specified and untested
- F11. Nothing tests:
  - `ops/backend.sh` backend selection, including the `MODEL_SERVING_BACKEND` override
  - `ops/mac-wire-limit.sh` argument handling
  - `local-code` argument parsing (exit 2 on a missing directory, `--help`)
  - bootstrap re-run idempotence and its refusal on a dirty `ds4/` (`SETUP.md:37-40`)
  - `install-local-model.py` as a whole
- F12. No test asserts that the duplicated pins agree: the `model` block in `m5-comparison.json` against `qwen-model.json`, and the `context_scripts` hashes against the files.
- F13. Nothing checks that the DS4 pin and the Qwen4 pin (`lib.sh:18`) are still fetchable, or that `pi-setup-qwen4.patch` still applies.
- F14. No target checks that the generated reports are in sync with their generators.

### Broken or stale
- F15. There is no CI. The only gate is `make check-comments`, which checks the diff and needs `uv`.
- F16. `tests/test_weight_integrity.py:390` fails without PyYAML, and no command installs the test dependencies before running. Its inline comment says "no PyYAML import needed".
- F17. Existing scripts break the AGENTS.md comment contract with narrative comments: `serve-*.sh`, `bootstrap.sh`, `ops/*`, `qwen4-3090ti/*`. Only new lines are gated.
- F18. Personal or machine data is committed:
  - tailnet hostnames and IPs in README and in `ops/install-hel-model.py:7`
  - `/Volumes/...` and `/Users/<user>/...` paths in about 85 evidence files
  - a Mach-O binary, `benchmarks/research/metal-budget`
  - three top-level download logs, one of them unreferenced
- F19. Stack drift: none. The repository is shell plus Python, with no UMF or batten surface. That is consistent with "execution belongs to the host" and with no Node on the serving host.

### Missing governing artifacts (queue items, owner-shaped)
- G1. A `.helix.yml` marker and a short vision/PRD: who Freehold serves, in-scope hosts, and the one-model-per-host principle.
- G2. ADRs for decisions already made: localhost bind plus tailnet forward; the SHA-256 gate and sidecar; host-selected backend; DS4 versus the llama.cpp plan; Qwen3.8 as the default model.
- G3. A test plan that maps the behaviours in F11–F14 to tests and states what CI must run.
- G4. A roadmap: the M5 comparison, the DeepSeek candidate, the Qwen4 router (in flight).

## Ranked queue

Each slice is one PR against `main` with no stacking. Sizes: S is under 2 hours, M is half a day, L is a day or more.

| # | Slice | Closes | Proof | Size | Model | Depends | Files | Status |
|---|---|---|---|---|---|---|---|---|
| 1 | CI workflow plus `make test` that installs `requirements.txt` and runs unittest, `check-comments`, a shell syntax check by shebang (`sh -n` or `bash -n`) and `py_compile` | F15, F16 | workflow green on the PR; `make test` passes locally | S | Sonnet | – | `.github/workflows/ci.yml`, `Makefile` | merged #7 |
| 2 | Client installers treat a missing Omnigent config as empty, with a test for each installer on a home directory that has no Omnigent | F1, part of F11 | new tests fail before the fix and pass after | S | Sonnet | – | `ops/install-local-model.py`, `ops/install-hel-model.py`, `tests/test_client_installers.py` | merged #6 |
| 3 | Document the serve-time weight gate in SETUP | F4 | the doc matches `serve-qwen.sh:51-84` and `ops/verify_weight.py` | S | Sonnet | – | `SETUP.md` | merged #4 |
| 4 | Make launcher help and README launch text backend-neutral, fix `--help` wording, fix the workspace name and the fresh-clone framing | F5 | text matches `agent-qwen.sh` and `ops/backend.sh` | S | Sonnet | – | `local-code`, `README.md` (intro and Launch sections) | merged #5 |
| 5 | Correct stale claims: the reports framing, the GLM-only label on REPORT.md, 69.73 GiB, MODEL_AUDIT superseded and dated | F6 | each sentence cites the evidence file | S | Sonnet | – | `README.md` (Bootstrap, Benchmark, Qwen sections), `benchmarks/MODEL_AUDIT.md` | merged #3 |
| 6 | `serve-glm.sh` binds `--host 127.0.0.1 --port 18000` explicitly, with a test asserting both serve scripts pass them | F3 | a stubbed `ds4-server` argv test | S | Sonnet | – | `serve-glm.sh`, `tests/test_weight_integrity.py` | merged #9 |
| 7 | Tests that the duplicated pins agree | F12 | the new test | S | Sonnet | – | `tests/test_pins.py` | merged #8 |
| 8 | Stubbed-binary tests for `ops/backend.sh`, `ops/mac-wire-limit.sh` and `local-code` argument parsing | part of F11 | the new tests | M | Sonnet | 1 | `tests/test_launchers.py` | merged #11 |
| 9 | Bootstrap idempotence tests with fake git and a fake `ds4/` | part of F11 | the new tests | M | Sonnet | 1 | `tests/test_bootstrap.py` | merged #12 |
| 10 | One shared gated launcher used by `serve-qwen.sh`, `serve-glm.sh` and `agent-qwen.sh` | F2 | the existing gate tests run against all three scripts | M | Opus | 6 | `ops/gate.sh` (new), `serve-*.sh`, `agent-qwen.sh`, tests | held until review of #3–#7 |
| 11 | Cite the `qwen-combo` M2 Ultra measurements and qualify the "unmeasured" sentences | F7 | the numbers match `oq3e.json`, `oq4e.json` and `ds4-*.log` | S | Sonnet | 5 | `reports/M2 Ultra local serving.md`, `README.md`, `SETUP.md` | ready after 5 |
| 12 | `make check-reports`: regenerate into a temp copy, diff, and add it to CI | F14 | target green; fails when the prose is hand-edited | S | Sonnet | 1 | `Makefile`, CI | ready after 1 |
| 13 | Scheduled CI job checking that the pins are fetchable and the patch applies | F13 | the job is green | M | Sonnet | 1 | CI | ready after 1 |
| 14 | Small fixes: the `hf_transfer` comment and the `pointerSize` key; refresh `finalize.py` text | F8, F10 | grep | S | Sonnet | – | `qwen4-3090ti/lib.sh`, `benchmarks/model.json`, `benchmarks/repo-eval/finalize.py` | needs care: `model.json` is read by `bootstrap.sh` and `run.py`; check before renaming |
| 15 | Bring existing scripts under the comment contract | F17 | `check-comments --repo-wide` clean | M | Sonnet | 1 | many scripts; conflicts with 6, 10 and 14 | after 10 |
| 16 | Either label the benchmark runner as GLM/macOS only or parametrise it | F9 | — | S or L | Opus | owner Q3 | `benchmarks/run.py`, `check_server.py`, `summarize.py`, README | no |
| 17 | Remove personal data from tracked files | F18 | grep is clean | M–L | Sonnet | owner Q1 | README, `ops/install-hel-model.py`, evidence | no |
| 18 | Add the HELIX marker, vision/PRD, ADRs, test plan and roadmap | G1–G4 | `helix validate` | M | Opus | owner Q2 | `.helix.yml`, `docs/helix/**` | no |

The parallel slices touch separate files, except that slices 4 and 5 both edit README, in separate sections.

## Owner questions

1. Committed personal tailnet hostnames and IPs (README, `ops/install-hel-model.py`), absolute home and volume paths in about 85 evidence logs, and author metadata in history: replace the hosts with environment variables or placeholders and leave the hashed evidence as it is under a PROVENANCE note? Recommendation: yes, and no history rewrite.
2. Adopt HELIX for this repository: a marker, a one-page vision/PRD, and ADRs for decisions already made? Recommendation: yes, kept small; the ADRs record existing decisions rather than make new ones.
3. Should the GLM baseline benchmark runner be parametrised to run Qwen on Linux, or labelled as a frozen GLM/macOS record? Recommendation: label it frozen; new measurement goes through the repo-eval protocol.
4. Untrack the `metal-budget` Mach-O binary and move or drop the three top-level download logs? Recommendation: untrack the binary, keep the `.m` source, and move the logs under `benchmarks/logs/`.
