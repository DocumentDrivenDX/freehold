# GLM-5.3-Flash Q2 on M2 Ultra

192 GiB unified memory; 60 GPU cores; DwarfStar4 Metal, resident weights.

Selection and freshness review: [model audit](MODEL_AUDIT.md). This report establishes throughput for one candidate; it does not establish the best coding agent.

## Context sweep

Raw public-domain text, warm weights, greedy 128-token decode per frontier. Prefill measures the new interval at each frontier, not a full cold prompt. These are throughput measurements, not coding accuracy scores.

| Context | Runs | Median prefill t/s | Median generation t/s | Generation range t/s |
| ---: | ---: | ---: | ---: | ---: |
| 2,048 | 3 | 187.38 | 20.44 | 19.88–20.46 |
| 4,096 | 3 | 178.89 | 20.39 | 19.74–20.41 |
| 8,192 | 3 | 178.86 | 20.29 | 19.81–20.30 |
| 16,384 | 3 | 177.60 | 20.17 | 19.52–20.18 |
| 32,768 | 3 | 175.10 | 19.88 | 19.43–19.92 |
| 65,536 | 3 | 170.37 | 19.50 | 19.40–19.51 |

Source commit: `fc80bd695da76ee14bcb86820bf900a5cdfda806`.

The engine reported 93.64 GiB planned for resident weights plus the 65,665-token allocation used in the sweeps. This is an allocation estimate, not a measured peak. macOS process RSS/footprint counters do not account for all mapped Metal model residency. Full `/usr/bin/time -l` records are retained in each run’s stderr log.

System memory sample during the first 64K run:

```text
vm.swapusage: total = 1024.00M  used = 0.25M  free = 1023.75M  (encrypted)
System-wide memory free percentage: 32%
```

## Coding prompt comparison

Identical LRU-cache prompt; greedy, no thinking, 32K allocation, 1,024 output-token cap. Two repetitions with alternating mode order. Outputs may stop before the cap.

| Mode | Run | Prefill t/s | Generation t/s | Process wall time s |
| --- | ---: | ---: | ---: | ---: |
| mtp | 1 | 84.63 | 27.98 | 34.32 |
| mtp | 2 | 84.85 | 28.02 | 33.66 |
| plain | 1 | 84.98 | 24.55 | 37.84 |
| plain | 2 | 85.28 | 24.58 | 36.99 |

4 of 4 generated implementations passed their seven included unit tests. This is a small smoke check using model-generated tests, not an independent repository-level coding evaluation.

## Local server compatibility fix

The initial API smoke check found that upstream GLM argument parsing returned integer-schema arguments as strings. A local patch restores JSON types only when the property explicitly declares a matching non-string type. Declared strings and undeclared arguments remain strings. The server parser/rendering/cache regression suite passes, including a new test for numbers, booleans, containers, null, and numeric-looking text. The inference engine is unchanged. Patch: `dwarfstar-glm-tool-types.patch`. Initial failure details are retained in `results/server-check-initial.stdout`.

## Serving API: ordinary

Tool round trip passed: True.

Repeated identical coding prompt, no thinking, 512 output-token cap. Client-observed decode excludes time before the first content chunk; transport and finalization remain included.

| Request | TTFT s | Total s | Completion tokens | Observed decode t/s |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 1.551 | 22.02 | 512 | 24.97 |
| 2 | 1.585 | 22.03 | 512 | 24.99 |
| 3 | 1.586 | 22.03 | 512 | 24.99 |

Tool-result continuation reused 181 of 188 prompt tokens from the live prefix cache.

## Serving API: MTP

Tool round trip passed: True.

Repeated identical coding prompt, no thinking, 512 output-token cap. Client-observed decode excludes time before the first content chunk; transport and finalization remain included.

| Request | TTFT s | Total s | Completion tokens | Observed decode t/s |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 1.559 | 19.81 | 512 | 28.00 |
| 2 | 1.557 | 19.78 | 512 | 28.05 |
| 3 | 1.553 | 19.82 | 512 | 27.98 |

Tool-result continuation reused 181 of 188 prompt tokens from the live prefix cache.

Status: completed
