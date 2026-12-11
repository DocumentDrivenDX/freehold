# Qwen Q4K versus GLM Q2: real repository pilot

Status: complete.

Measured on this Mac Studio: M2 Ultra, 60 GPU cores, 192 GiB unified memory, macOS 27.0.1, DS4 `fc80bd6`. Same native DS4 agent, three pinned SWE-bench Lite tasks, one attempt per model/task. See [protocol](PROTOCOL.md) and [recorded configuration](config.json).

| Task | Model | Resolved | Acceptance | Active agent time | Initialization | Tokens in completed rounds | Decode t/s | Stop |
| --- | --- | --- | --- | ---: | ---: | ---: | ---: | --- |
| pallets__flask-4992 | glm | no | 18/19 | 852.7s | 2.2s | 14406 | 18.64 | generation_budget_between_rounds |
| pallets__flask-5063 | glm | no | 55/57 | 857.2s | 2.1s | 14022 | 18.70 | generation_budget_between_rounds |
| pytest-dev__pytest-11143 | glm | yes | 116/116 | 712.3s | 2.5s | 12211 | 19.18 | generation_budget_between_rounds |
| pallets__flask-4992 | qwen | yes | 19/19 | 313.6s | 3.2s | 8557 | 31.09 | completed |
| pallets__flask-5063 | qwen | yes | 57/57 | 484.5s | 2.5s | 13917 | 31.31 | generation_budget_between_rounds |
| pytest-dev__pytest-11143 | qwen | yes | 116/116 | 341.0s | 3.0s | 9004 | 30.76 | completed |

| Model | Accepted source fixes | Normal agent finishes | Acceptance cases passed | Total active time |
| --- | ---: | ---: | ---: | ---: |
| glm | 1/3 | 0/3 | 189/192 | 2422.2s |
| qwen | 3/3 | 2/3 | 192/192 | 1139.1s |

Token counts and decode rates cover completed continuations; a continuation cut off mid-generation by the wall limit is not counted. Measured decode t/s includes thinking and tool syntax. It is computed from trace events between prefill completion and generation completion, excluding prefill and tool execution. Active agent time includes prefill, generation, tools, and its own tests; initialization ends when the agent trace is created after engine open. Cache state was not controlled, so initialization is not a cold-load comparison.

The original issue for Flask config loading proposes a mode argument, whereas the benchmark acceptance test calls `text=False`. A different working API can fail that test; read the source patch and failure message before interpreting this as inability to load TOML. In this GLM run, the saved patch also passes `mode="b"` directly to `open()`; its own added binary-loading tests failed with `ValueError`, independently of the canonical API mismatch.

Only three public historical tasks, one seed, fixed GLM-then-Qwen batch order, focused regression suites, and different quantizations. These results cannot establish an overall best coding model or an official SWE-bench score. The interrupted incompatible-dependency setup attempt is excluded.

All model attempts, source diffs, traces, grading logs, and JUnit XML are under `results/<model>/<task>/`. Acceptance tests were restored and independently applied after each run; agent-generated tests do not count toward the score. Accepted source fixes can include budget-stopped attempts; this does not establish that the complete agent patch, including its added tests and docs, is ready to merge.

## glm / pallets__flask-4992

- tests.test_config::test_config_from_file_toml: TypeError: Config.from_file() got an unexpected keyword argument 'text'

## glm / pallets__flask-5063

- tests.test_cli.TestRoutes::test_subdomain: AssertionError: assert 'Subdomain' in 'Endpoint  Methods  Rule\n--------  -------  ----\na         GET      /a\nb         GET      /b\n'  +  where 'Endpoint  Methods  Rule\n--------  -------  ----\na         GET      /a\nb         GET      /b\n' = <Result okay>.output
- tests.test_cli.TestRoutes::test_host: AssertionError: assert 'Host' in 'Endpoint  Methods  Rule\n--------  -------  ----\na         GET      /a\nb         GET      /b\n'  +  where 'Endpoint  Methods  Rule\n--------  -------  ----\na         GET      /a\nb         GET      /b\n' = <Result okay>.output

## Runtime allocation at 32K context

| Model | Resident weights | Planned model + KV + buffers |
| --- | ---: | ---: |
| glm | 89.87 GiB | 93.21 GiB |
| qwen | 69.73 GiB | 78.51 GiB |

These are DS4 allocation plans, not measured peak process or system memory. Qwen additionally stores its 95.37 GiB BF16 n-gram table on SSD, read on demand; the file is 165.11 GiB. Native per-model prefill defaults are retained.

## Supplementary full Flask suites

| Model | Task | Passed | Failed | Errors | Existing skips |
| --- | --- | ---: | ---: | ---: | ---: |
| glm | pallets__flask-4992 | 481 | 1 | 0 | 2 |
| glm | pallets__flask-5063 | 478 | 2 | 0 | 2 |
| qwen | pallets__flask-4992 | 482 | 0 | 0 | 2 |
| qwen | pallets__flask-5063 | 480 | 0 | 0 | 2 |

These supplementary checks ran after all agent attempts; they do not change the focused-task score. Both original full Flask suites had two optional-dependency skips.

## Qwen serving validation

- ordinary: check passed = True; observed streaming decode rates: 36.40, 36.00, 36.42 tokens/s.
- MTP: check passed = True; observed streaming decode rates: 49.94, 50.58, 50.03 tokens/s.

Serving checks use the earlier fixed LRU prompt, temperature zero, 512 output tokens, three streams. They verify API functionality and measure throughput; they are not additional repository successes. MTP was disabled for every repository attempt.
