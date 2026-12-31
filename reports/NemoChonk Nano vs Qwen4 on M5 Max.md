# NemoChonk Nano (Mistral 5 Nano) against Qwen4-35B-A3B on an M5 Max, both on oMLX

Measured on 29 December 2026 on the same Apple M5 Max (128 GiB, macOS 27.2.1)
as `Qwen4 M5 Max serving.md`, with oMLX 0.8.9, one server at a time, the same
sweep client, concurrency client, cache client and the same three SWE-bench
Lite tasks. Raw data: `benchmarks/m5-max-nemochonk/results/` (and the
`nemochonk-omlx-pi-r1` run under `benchmarks/m5-max-qwen4/results/repo-eval/`);
launchers and the model pin: `benchmarks/m5-max-nemochonk/` and
`benchmarks/nemochonk-model.json`. Server logs: `logs/m5max/omlx-nemo-*.log`.

## Result

- **Quality on the three repo tasks is the same: 1 of 3.** NemoChonk Nano solved
  `pytest-dev__pytest-11143` and failed both Flask tasks, with the same
  failures as Qwen4 (one test in flask-4992, two in flask-5063). Under the
  relaxed grader from the Qwen4 report (accepts `mode="b"` and the
  Domain/Host/Subdomain headers) both Flask patches pass every test (19 and 57),
  so the model's code works; the hidden tests ask for `text=False` and
  `Subdomain`/`Host`, which the issue text does not say. One attempt, so this
  is one draw for each model.
- **Qwen4 is faster and smaller at every context.** Decode with MTP is 142 against
  80 tok/s at 32K, prefill 5,338 against 2,605 tok/s, and the footprint is
  37.6 against 60 GiB.
- **NemoChonk needs far more of the machine.** One 223K-token stream peaks at
  62.8 GiB, two at 73.7 GiB and three at 79.2 GiB, with the 12 to 13 GiB swap file
  nearly full during the three-stream run. Qwen4 peaks at 66.6 GiB for three
  such streams.
- **MTP works and still pays**: +42% decode at 512 tokens, +34% at 8K, +56% at
  32K, +25% at 128K. The acceptance rate is 58% to 74%, close to Qwen4's 63 to
  71%.
- **Prefix caching works and survives a restart**, with a 223K prompt going from
  105 s cold to 8.5 s warm in RAM and 4.7 s from the SSD cache after a restart.
- At the time of this report Qwen4 stayed the macOS default. NemoChonk Nano is
  a viable second model on a 128 GiB machine for one or two sessions, not three.
  The owner has since made NemoChonk the default; see
  `oMLX two-model serving on M5 Max 2026-12-31.md`.

## Setup

| Item | Qwen4 baseline | NemoChonk Nano |
| --- | --- | --- |
| Model | `mlx-community/Qwen4-35B-A3B-oQ4e-mtp`, 32.8 GiB | `mlx-community/NemoChonk-Nano-95B-A7B-Preview-oQ4e-mtp` at `61c1d01de54b593656b7120aadff1bf0b321c20f`, 54.5 GiB, 24 files, SHA-256 verified |
| Architecture | 35B, 3B active | 95B, 7B active, 40 layers, 512 experts (10 per token), 1 KV head |
| Weights | oQ4e | 4-bit affine dense layers (8-bit for attention output and shared experts), MXFP4 experts |
| Native context | 1,048,576 | 1,048,576 |
| oMLX model type | `qwen4_moe` | `mistral_large5` (built-in oMLX patch and parser) |
| Sampling | temperature 1.0, top-p 0.95, top-k 20 | temperature 1.0, top-p 1.0, min-p 0.005 (Mistral's recommendation) |
| Context window set | 262144 | 262144 |

The sweeps ran with no cache, one request at a time and temperature 0. The
Qwen4 run passed `enable_thinking: false`; the NemoChonk run passed
`reasoning_effort: low`, since that is its control. Both count reasoning and
answer tokens the same way. The Qwen4 baseline rows come from the earlier run
on the same machine. The machine had other applications open, and 12 GiB of
swap was in use during the NemoChonk runs.

## Throughput (two requests per cell, 256 generated tokens)

| Context | Model, MTP | Decode tok/s | Prefill tok/s | First token | Peak GiB |
| ---: | --- | ---: | ---: | ---: | ---: |
| 512 | NemoChonk, on | 85.5 | 2,015 | 0.3 s | 56.3 |
| 512 | NemoChonk, off | 60.4 | 1,424 | 0.4 s | 53.9 |
| 512 | Qwen4, on | 157.9 | 3,284 | 0.2 s | 34.2 |
| 8K | NemoChonk, on | 78.4 | 2,515 | 3.3 s | 59.8 |
| 8K | NemoChonk, off | 58.7 | 1,979 | 4.0 s | 57.5 |
| 8K | Qwen4, on | 141.8 | 4,543 | 1.9 s | 36.6 |
| 32K | NemoChonk, on | 80.5 | 2,605 | 12.3 s | 60.0 |
| 32K | NemoChonk, off | 51.6 | 2,070 | 15.4 s | 58.2 |
| 32K | Qwen4, on | 142.5 | 5,338 | 6.4 s | 37.6 |
| 126K | NemoChonk, on | 57.1 | 1,701 | 74.6 s | 61.9 |
| 126K | NemoChonk, off | 45.6 | 1,829 | 69.4 s | 59.5 |
| 126K | Qwen4, on | 107.4 | 4,545 | 29.7 s | 40.8 |

NemoChonk's MTP acceptance (draft tokens accepted over proposed, from the
server's per-request line) averaged 57.5% over 9 sweep requests and 74.3% over
36 requests with the cache on, at 1.8 and 2.4 tokens per verify cycle.

## 256K sessions

About 223K prompt tokens per stream (NemoChonk's tokenizer gave fewer tokens
than the 245,000 target), cache on (8 GB hot, 300 GB SSD), MTP on, memory guard
96 GB for this test.

| Streams | Peak GiB | Per-stream decode tok/s | Mean first token |
| ---: | ---: | ---: | ---: |
| 1 | 62.8 | 55.8 | 148.7 s |
| 2 | 73.7 | 28.5 (min 10.3) | 218.4 s |
| 3 | 79.2 | 10.4 (min 6.6) | 353.0 s |

Qwen4 under its final configuration, for comparison: 2 streams 55.9 tok/s and
108.5 s, 3 streams 38.9 tok/s and 167.8 s at 66.6 GiB. NemoChonk's third stream
runs with the swap file nearly full and decode drops to single digits, so
three 256K sessions are not a safe configuration on this machine. Two are
usable if nothing else heavy is running, and the 80 GB guard used for Qwen4
leaves no headroom for it (the three-stream peak was 79.2 GiB).

## Prefix and SSD cache (hot 8 GB, write-through, 300 GB SSD)

| Prompt tokens | Cold | Warm, same server | Warm after restart |
| ---: | ---: | ---: | ---: |
| 30K | 9.5 s | 0.55 s | 0.37 s |
| 119K | 43.0 s | 2.9 s | 2.0 s |
| 223K | 105.4 s | 8.5 s | 4.7 s |

Peak disk reads on a hit were 0.8 to 3.8 GB/s. Decode on hits stayed at 70 to
88 tok/s. The cache directory held 42 GB after all the runs (including the
three-stream test). Qwen4 reaches 2 to 2.5 s at 245K from the SSD, so its
cache is faster as well as smaller.

## Repo tasks (one attempt each, pi, oMLX, thinking high)

| Model | pytest-11143 | flask-4992 | flask-5063 | Solved |
| --- | --- | --- | --- | --- |
| NemoChonk Nano oQ4e MTP | pass (65 s) | fail, 1 test (234 s) | fail, 2 tests (121 s) | 1 of 3 |
| Qwen4 oQ4e MTP (3 attempts) | 3 of 3 | 0 of 3 | 0 of 3 | 1/3 each |

NemoChonk implemented `mode="b"` for `from_file` and added the routes column as
"Domain", like Qwen4. It was not run through `local-code`, which is pinned to
the Qwen4 server; the runner is the same pi harness used for the Qwen4
repeats. Extra attempts were not run.

## What this does not show

- One attempt per task, three tasks, two of which both models fail for reasons
  that have nothing to do with the model: it cannot separate their coding
  ability.
- Only the oQ4e build was measured; the 3-bit build (46.6 GiB) and the third-party
  builds were not.
- The ds4 build of the same model (`mistral5-nano-best`, 54.5 GiB) was not
  measured, so there is no engine comparison for this model.
- oMLX 0.8.10.dev1 reports faster NemoChonk decode and prefill on an M5 Max; the
  pinned 0.8.9 was used here.
- Throughput numbers carry the noise of a busy machine with swap in use.
