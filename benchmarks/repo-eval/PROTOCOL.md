# Qwen Q4K versus GLM Q2: repository pilot

Both models use the same built native `ds4-agent`, direct Metal inference, and
identical task prompts. This measures the complete model/quantization/DS4
combination, not a controlled comparison of full-precision model families.

Three SWE-bench Lite test instances, pinned in `tasks.json`:

| Task | Original repository commit | Acceptance module | Cases |
| --- | --- | --- | ---: |
| pallets__flask-4992 | 4c288bc97ea371817199908d0d9b12de9dae327e | tests/test_config.py | 19 |
| pallets__flask-5063 | 182ce3dd15dfa3537391c3efaf9c3ff407d134d4 | tests/test_cli.py | 57 |
| pytest-dev__pytest-11143 | 6995257cf470d2143ad1683824962de4071c0eb7 | testing/test_assertrewrite.py | 116 |

These cover binary config loading, route domain reporting, and assertion AST
rewriting. They are public historical tasks and may be present in training data.
The sample is deliberately small and selected for runnable, validated macOS test
environments. It is not a full SWE-bench score or evidence of overall superiority.

Before model runs, the benchmark test patch was applied to each original source
snapshot. Exactly the expected new tests failed (1, 2, and 1), with no errors or
skips. Applying the reference source patch made all 192 tests pass. Reference
patches and acceptance additions are not included in agent prompts or working
trees. The prompt forbids reading outside the task repository and consulting
upstream solutions; this is an instruction boundary, not a container boundary.

The native agent has its usual read/search/edit/write/bash/web tools. Both receive
the same instruction to use installed dependencies, avoid network access, and
leave existing tests, configuration, and dependency metadata unchanged. Each
starts from a fresh identical source snapshot and isolated session cache. The
preinstalled task environment is on PATH. One attempt per model/task; no coaching,
feedback, or retries based on acceptance-test results.

Settings are frozen in `config.json`: thinking on, temperature 1, top-p .95,
min-p 0, seed 42, context 32768, ordinary decoding (MTP off), 8192 generated tokens
per assistant continuation, 40 tool rounds, 900 seconds including model load.
A 12000-token cumulative threshold is checked between completed continuations;
an in-progress continuation can overshoot it by up to the per-round cap. This is
not a hard 12000-token limit. The same monitor and stop rules apply to both.

GLM runs first as a batch, then Qwen; no two model processes run together. Artifact
downloads are stopped during measured inference. Each task starts a new agent
process; elapsed time includes model load and agent tests but excludes package
installation, model download, and post-run grading. This is a single batch order,
not a randomized latency study. Trace logs retain prompt/prefill/generation events.

After the agent exits, its complete tracked diff is saved (Qwen additionally includes new files). The grader restores
the original tree and applies only `src/` changes relative to the immutable original base (excluding generated
version metadata), then applies the benchmark test patch. New agent tests and
agent changes to tests/configuration cannot affect acceptance. Every case in the
whole affected test module must pass with zero skips. Whole modules are used
because some original PASS_TO_PASS dataset selectors truncate parameter values;
the modules include those regressions and additional cases. Logs and JUnit XML
are preserved. A task can be fixed even if the agent process stopped early;
termination status is reported separately from test success.

Sources: [SWE-bench Lite dataset](https://huggingface.co/datasets/princeton-nlp/SWE-bench_Lite),
[DS4 Qwen runtime](https://github.com/antirez/ds4/blob/main/docs/QWEN38_FLASH_NEXT.md),
[Qwen DS4 artifact](https://huggingface.co/antirez/qwen3.8-flash-next-gguf).

Environment validation also ran both full original Flask suites: 481 and 478
passed, respectively, with two existing optional-dependency skips per suite.
Werkzeug is pinned to 2.2.3 and setuptools to 68.0.0. An interrupted setup
attempt with Werkzeug 2.3.7 is preserved under `glm-setup-diagnostic/` and excluded
from every score and timing. Its broader test run exposed incompatible
deprecations. Both scored model batches use the corrected dependencies and
the same prompt advising focused tests.

Model initialization time is measured from process launch to creation of the
agent trace, which occurs after the inference engine opens. Active task time
subtracts that interval. Filesystem cache state is not controlled; initialization
times are observations rather than a model-load benchmark.

A transfer-time grader audit hardened capture before Qwen ran: source patches
are now measured against immutable `base-commits.json`, including staged,
committed, and new files. Pytest caches are removed between attempts. The
GLM repos were verified still at their original bases, and their saved statuses
contained no staged/committed/new source changes missing from the captured
patches. Replaying all three saved GLM source patches with the hardened grader
produced exactly the same case counts and outcomes (`glm-grade-replay.json`).
No agent prompt, model binary, generation setting, budget, or acceptance test
changed. Both evaluator hashes and the original source snapshot are retained.

To rerun with the installed artifacts, first stop other model processes and
preserve/move the existing `results/` directory for a new attempt; existing
`result.json` records are deliberately skipped. Run these sequentially from the
project root:

```sh
.venv/bin/python benchmarks/repo-eval/evaluate.py preflight
.venv/bin/python benchmarks/repo-eval/evaluate.py run --model glm
.venv/bin/python benchmarks/repo-eval/evaluate.py run --model qwen
.venv/bin/python benchmarks/repo-eval/summarize.py
```

Agent binary and task/prompt identity were independently checked in
`matching-inputs-check.json`. Patch capture/reset was also checked with a
throwaway repository containing committed, staged, and new source files.
