# Qwen4-35B-A3B on an Apple M5 Max: oMLX and DwarfStar 4

Measured on 28 December 2026 on a MacBook Pro-class **Apple M5 Max** (40 GPU
cores, 128 GiB unified memory, macOS 27.2.1 build 26B131). Both engines serve
the same model, one at a time, on 127.0.0.1. Raw numbers are in
`benchmarks/m5-max-qwen4/results/` (`summary.csv`, `repo-eval-summary.csv`,
per-run JSON); launch scripts, the sweep client and the task runner are beside
them. Server logs are in `logs/m5max/`.

## Result

- **oMLX with MTP on a 4-bit build meets the decode bar**: 142 tok/s at 32K
  context (runs ranged 134 to 151), 107 tok/s at 134K, 34 to 41 GiB peak.
  Without MTP the same build does 112 tok/s at 32K.
- **DwarfStar 4 with its built-in MTP does not**: 85 tok/s at 32K (64.9 without
  MTP), 82 at 134K, with about 32 GiB resident. It is the slower engine on
  this machine at every context, for both decode (about 0.6x) and prefill
  (about 0.3x).
- **No configuration solved all three repo tasks.** Every attempt on every
  engine, quant and harness solved `pytest-dev__pytest-11143` and failed both
  Flask tasks. That is 1 of 3, against 2 of 3 for the earlier Qwen3.8-Flash-Next
  Q4 result. The sampling is stochastic, so this is six oMLX and three
  `ds4-agent` attempts that all landed on the same split, not a single draw.
- Recommended: **oMLX 0.8.9, `oQ4e-mtp`, MTP on**. The 8-bit build costs
  17% decode and 1.7x memory for no change in task outcome.

## Versions and artifacts

| Item | Value |
| --- | --- |
| oMLX | 0.8.9, Homebrew cask `omlx` (`brew install --cask omlx`), app in `~/Applications/oMLX.app`, CLI `omlx`. 0.8.10.dev1 exists on GitHub as a dev pre-release and was not used. 0.8.9 is the newest stable release and carries Qwen4 MoE MTP (Lightning MTP). Bundled mlx-lm `0d4d3d0`, mlx-vlm `36494b4` |
| oMLX model, 4-bit | `mlx-community/Qwen4-35B-A3B-oQ4e-mtp`, revision `b2ba2a33a33b9885ec2795ad418bcf54735499d1`, 32.8 GiB, all 8 LFS files verified by SHA-256 against the hub |
| oMLX model, 8-bit | `mlx-community/Qwen4-35B-A3B-oQ8e-mtp`, revision `a6ecad024f2202ba0f0969d5f98d2e4498494619`, 57.8 GiB, all LFS files verified by SHA-256 |
| ds4 | `antirez/ds4` main at `f2593ef876c0bdbd4456b4fcf98004f261edec6b` (newer than the earlier 68112aa), fresh clone in `ds4/` of this workspace, plain `make` (Metal, "Metal 4 tensor API enabled" in the log). The GLM tool-type patch was not applied |
| ds4 model | `antirez/qwen4-35b-a3b-gguf` revision `c62113c65a1619373b5da0e950ad2231e1f8192d`, `Qwen4-35B-A3B-Q4_K-Routed-BF16.gguf`, 66,253,568,128 bytes (61.7 GiB), SHA-256 `9f4ec1d7a5d00d838ff14ba914076367dd5fa9e58bcb502d0b958de1673ba956`, fetched and verified by `download_model.sh qwen4-35b-q4k` |
| Task harness | `benchmarks/repo-eval` tasks, policy text and grader, driven by `benchmarks/m5-max-qwen4/agent_eval.py`; pi 1.12.0 for oMLX |

The two oQ builds are the only MLX Qwen4-35B-A3B builds that carry the MTP head
that were measured. `unsloth/Qwen4-35B-A3B-MLX-4bit` has none, and the plain
`mlx-community` 4/6/8-bit builds were not tested. The hub shows both oQ
repositories last modified 2026-12-07; I did not verify that their MTP weights
are the ones Qwen updated that day. The oQ6e build (45.4 GiB) is listed on the
hub but was not downloaded: two quant levels were enough to see the trend.

## Throughput, memory and context

Client: `sweep.py`, streaming chat completions, thinking off, temperature 0, 256
generated tokens, a unique prefix per request so no prefix cache hits, two timed
runs per cell after a warm-up. Prompt is the first part of *I promessi sposi*
(`ds4/speed-bench/promessi_sposi.txt`) plus an instruction to write a summary.
Prefill is prompt tokens over time to first token; decode is tokens after the
first over the remaining time. Table cells are means of two runs. oMLX peak is
the server process's `footprint` total sampled every 0.5 s. ds4 maps its weights,
so its `footprint` omits them: the ds4 column adds the 22.7 GiB resident model
that ds4 prints at startup, and the n-gram table (38.1 GiB) stays on disk.

| Engine, quant | Context (prompt tokens) | Decode tok/s, MTP | Decode tok/s, no MTP | Prefill tok/s, MTP | Prefill tok/s, no MTP | Peak GiB (MTP) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| oMLX oQ4e | 512 (519) | 157.9 | 124.2 | 3,284 | 2,855 | 34.2 |
| oMLX oQ4e | 8K (8,409) | 141.8 | 117.6 | 4,543 | 3,721 | 36.6 |
| oMLX oQ4e | 32K (33,895) | 142.5 | 112.5 | 5,338 | 4,122 | 37.6 |
| oMLX oQ4e | 128K (134,835) | 107.4 | 98.4 | 4,545 | 4,050 | 40.8 |
| oMLX oQ8e | 512 | 123.1 | 108.2 | 2,569 | 2,551 | 59.1 |
| oMLX oQ8e | 8K | 117.1 | 105.5 | 3,088 | 3,493 | 61.5 |
| oMLX oQ8e | 32K | 117.3 | 102.4 | 4,097 | 4,069 | 62.6 |
| oMLX oQ8e | 128K | 92.0 | 89.6 | 3,884 | 3,971 | 65.8 |
| ds4 Q4_K | 512 | 88.9 | 70.5 | 1,229 | 1,412 | 32.0 |
| ds4 Q4_K | 8K | 85.6 | 69.3 | 1,353 | 1,814 | 32.2 |
| ds4 Q4_K | 32K | 84.9 | 64.9 | 1,444 | 1,827 | 32.2 |
| ds4 Q4_K | 128K | 82.1 | 65.1 | 1,448 | 1,505 | 32.2 |

oMLX figures are noisy between runs. The oQ4e MTP cell at 32K spans 134 to 151
tok/s, and later repeats of the 8K and 32K cells gave 124 and 135. Prefill
varied from 3,400 to 5,800 tok/s across the same 8K workload. Treat decode as
about 125 to 150 tok/s at 32K on oQ4e. Swap on the machine was 7 GiB used by
other applications for the later runs (about 1 GiB at the start), and two other
local servers were left running (ports 18000 and 18001, not started by this
work).

### MTP gain and acceptance

Acceptance is draft tokens accepted over draft tokens proposed (oMLX, from the
server's per-request line) and first drafts accepted over verify cycles (ds4,
printed at shutdown, measured in dedicated runs).

| Engine, quant | Context | MTP decode gain | Acceptance |
| --- | ---: | ---: | ---: |
| oMLX oQ4e | 8K | +21% (141.8 vs 117.6) | 63 to 66% (140/224, 147/223) |
| oMLX oQ4e | 32K | +27% (142.5 vs 112.5) | 69 to 71% (130/184, 151/219) |
| oMLX oQ8e | 8K | +11% (117.1 vs 105.5) | 62 to 67% (131/196, 138/224) |
| oMLX oQ8e | 32K | +15% (117.3 vs 102.4) | 65 to 68% (134/205, 134/196) |
| ds4 Q4_K | 8K | +24% (85.6 vs 69.3) | 70.7% (300 cycles, 212 accepted) |
| ds4 Q4_K | 32K | +31% (84.9 vs 64.9) | 70.6% (303 cycles, 214 accepted) |

ds4 pays for MTP in prefill: 1,444 tok/s at 32K against 1,827 without.

## Settings tried

oMLX (oQ4e, MTP, 8K and 32K): adaptive maximum depth 2 gave 147 and 138 tok/s,
depth 3 (kept) 142 and 142, depth 5 122 and 126. Depth 2 and 3 are within the
run noise. MTP is `mtp_enabled` in `~/.omlx/model_settings.json`; the
`vlm_mtp_*` and DFlash options are other speculative paths and were not used.
Caches were off for the throughput sweep and on (16 GiB hot RAM, 100 GB SSD,
`~/.omlx/cache`) for the repo tasks.

ds4 (Q4_K, 8K and 32K tok/s): `--mtp-timing` adaptive depth 86 and 85,
`DS4_QWEN4_MTP_DEPTH=2` 92 and 85, `=3` 72 and 67 (worse), `--ngrams-in-ram`
80 and 89 for 47.6 GiB of footprint, `--prefill-chunk 4096` 87 and 87,
`DS4_QWEN4_MTP_PREFILL=on` 91 and 91 with prefill down to 1,200 tok/s. None
moves decode past 92 tok/s. The GPU wired limit was left at the macOS default;
the model needs 34 GiB planned. Metal 4 tensor kernels were on without a flag.

## Repository tasks

Same three SWE-bench Lite tasks, the `benchmarks/repo-eval` prompt policy, grader
(whole affected test module, no skips, only `src/` changes graded) and 900 s wall
budget, thinking on, 32K context. The repo snapshot is the upstream base commit
listed in `base-commits-upstream.json`; the committed `base-commits.json`
hashes are local snapshot commits that are not on GitHub, so the preflight
(fail-before, pass-with-reference) was rerun on these checkouts and passed for
all three. The oMLX runs use pi 1.12.0 as the agent because `ds4-agent` speaks
only to ds4; the ds4 runs use the native `ds4-agent` with MTP on, as in the
earlier policy but with MTP enabled and Qwen4 weights.

| Engine and harness | Attempts | pytest-11143 | flask-4992 | flask-5063 | Solved per attempt |
| --- | ---: | ---: | ---: | ---: | ---: |
| oMLX oQ4e MTP, pi | 3 | 3 of 3 | 0 of 3 | 0 of 3 | 1/3, 1/3, 1/3 |
| oMLX oQ8e MTP, pi | 3 | 3 of 3 | 0 of 3 | 0 of 3 | 1/3, 1/3, 1/3 |
| ds4 Q4_K MTP, `ds4-agent` | 3 | 3 of 3 | 0 of 3 | 0 of 3 | 1/3, 1/3, 1/3 |
| ds4 Q4_K MTP, pi against `ds4-server` | 1 | 0 of 1 | 0 of 1 | 0 of 1 | 0/3, did not work |

The first attempt in each of the first three rows follows the one-attempt
policy; the others are repeats. The Flask failures are consistent API mismatches
with the benchmark tests (`Config.from_file()` rejecting the `text` keyword for
flask-4992; the routes table missing the Subdomain and Host columns for
flask-5063), not timeouts. Typical wall time was 15 to 260 s per task on oMLX
and 84 to 180 s on ds4-agent; several ds4-agent flask-5063 runs stopped on the
12,000-token generation budget between rounds. Pi against ds4-server produced
no source edits in 13 to 17 thousand events per task, so that row measures a
harness and server mismatch, not the model. The agent event streams and the
agent home directories (which hold KV caches) were deleted to keep the PR small;
patches, grader logs and JUnit XML are kept.

## Concurrent sessions

oMLX oQ4e, MTP on, caches on, 64 GB guard, `--max-concurrent-requests 8`
(`concurrency.py`; each stream has its own 8K or 32K prompt, 256 tokens out). The
other columns count only decode after each stream's first token.

| Streams | Context | Per-stream decode tok/s (mean, slowest) | Mean first token | Peak GiB |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 8K | 138 | warm-up run | 35.7 |
| 2 | 8K | 65, 49 | 2.4 s | 37.2 |
| 4 | 8K | 44, 31 | 4.2 s | 38.4 |
| 8 | 8K | 24, 14 | 8.9 s | 42.2 |
| 1 | 32K | 143 | 6.2 s | 40.2 |
| 2 | 32K | 63, 28 | 10.0 s | 43.2 |
| 4 | 32K | 34, 12 | 17.6 s | 46.5 |
| 8 | 32K | 22, 12 | 34.5 s | 52.3 |

Memory is not the limit: eight 32K sessions fit in 52 GiB. Decode shares the
GPU, so per-stream speed falls roughly as 1/N while the total decode rate is
about 130 to 180 tok/s from two streams up. Prefill is serial and dominates at
32K, so first-token waits grow quickly. Two to four sessions stay interactive.

## Recommended settings

oMLX:

```sh
brew install --cask omlx
hf download mlx-community/Qwen4-35B-A3B-oQ4e-mtp --local-dir ~/.omlx/models/Qwen4-35B-A3B-oQ4e-mtp
benchmarks/m5-max-qwen4/omlx-serve.sh oQ4e mtp cache 3
```

That writes `mtp_enabled: true`, `mtp_adaptive_max_depth: 3`,
`max_context_window: 262144`, temperature 1.0, top-p 0.95, top-k 20 for the
model, and starts `omlx serve` on 127.0.0.1:18080 with API key `freehold-local`,
a memory guard ceiling of 80 GB (one 256K stream peaks at 44.8 GiB: about 89 to 96 tok/s decode and 4,200 to 4,400 tok/s prefill at 259,493 prompt tokens; three at once peak at 66.6 GiB),
`--max-concurrent-requests 3`, an 8 GB hot cache and a 300 GB SSD cold cache in `cache.noindex`.
The shipped launcher (`serve-omlx.sh`, pins in `benchmarks/omlx-model.json`) uses these values.
Note that oMLX saves CLI flags into `~/.omlx/settings.json`, so they persist for
later launches. Choose 4-bit: it is 17% faster than 8-bit at 32K and uses 37.6
against 62.6 GiB, and the 8-bit build solved no more tasks. 128 GiB leaves room
for either; fidelity differences did not show in these measurements, which are
too small to rule them out.

ds4: `./ds4-server -m gguf/Qwen4-35B-A3B-Q4_K-Routed-BF16.gguf --metal --ctx 139264 --mtp`
with the n-gram table left on SSD (disk mode). `DS4_QWEN4_MTP_DEPTH=2` is the
only setting that looked better and not by a margin larger than the noise.

## What did not work or was not done

- Pi against `ds4-server` (reasoner alias) never edited source; not debugged.
- ds4 on this machine measures well below ds4's own published M5 Max figures
  (8K prefill 1,832 and decode 79 with MTP there; here 1,353 and 86). Prefill is
  the gap. A cold-start n-gram page cache explained the first request only.
- oQ6e and the plain `mlx-community` 4/6/8-bit builds, llama.cpp, MTPLX and the
  DFlash drafter path were not measured; MTP worked in oMLX, so the llama.cpp
  fallback was not needed.
- Memory for ds4 is footprint plus the 22.7 GiB the server reports, not a direct
  measurement of the mapped pages.
- Each sweep cell is two timed requests, so the means carry visible noise.
  Other applications were running on the machine throughout.
- The old 147 GB
  `gguf/qwen-q2` in the ds4 checkout and the dirty `<checkout>
  tree were not touched.

## Follow-up: Flask root cause, 256K concurrency, SSD cache

### Why the two Flask tasks fail

Both are hidden-test underspecification, not a harness or serving fault.

- **flask-4992**: the issue asks for a file mode parameter (`mode="b"`); the
  hidden test calls `from_file(..., text=False)`. All 11 patch sets across
  every configuration implemented `mode`; none implemented `text`. The October
  Qwen3.8-Flash-Next run passed because it added both. A few attempts also had
  real bugs (one passes `mode="b"` straight to `open()` and raises).
- **flask-5063**: the issue asks for a "Domain" column; the hidden tests assert
  `Subdomain` and `Host`. Models chose Domain or Host. Qwen3.8 passed with
  `"Host" if host_matching else "Subdomain"`. The 2/57 failure sometimes quoted
  for this task belongs to GLM, not Qwen3.8.
- Diagnostic only, not a score: `relaxed_grade.py` accepts `mode="b"`/`"rb"` for
  `text=False` and Domain/Host/Subdomain headers. 10 of 11 patch sets then pass
  flask-4992 and 9 of 11 pass flask-5063; the rest produced no source patch or
  had a real bug. The grader was not changed.
- Official one-attempt rerun through the shipped `local-code` on oMLX oQ4e MTP
  (thinking high): **1 of 3** (pytest-11143 passes; flask-4992 fails 1 test,
  flask-5063 fails 2), 36 s, 163 s, 51 s. Pi against `ds4-server` still made no
  edits (0 of 3).

### Concurrent 256K sessions (oQ4e, MTP on, cache on, about 245K-token prompts)

| Config | Streams | Peak GiB | Per-stream decode tok/s | Mean TTFT |
| --- | ---: | ---: | ---: | ---: |
| hot 24 GB | 1 | 44.2 | 82.5 | 61.5 s |
| hot 24 GB | 2 | 59.6 | 50 (min 11) | 105 s |
| hot 24 GB | 3 | 85.1 | 40 (min 11) | 182 s |
| hot 8 GB | 3 | 67.1 | 38 | 171 s |
| final (guard 80, hot 8 GB, 3 slots, SSD 300 GB) | 2 | 61.5 | 55.9 | 108.5 s |
| final | 3 | 66.6 | 38.9 | 167.8 s |

Maximum safe configuration: 3 sessions at 256K under an 80 GB guard. The hot
RAM tier is the memory variable (24 GB hot gives 85 GiB at three streams).
What degrades first: prefill is serial (about 60 s per 256K prompt), so later
streams' TTFT grows linearly, and running streams stall to about 11 tok/s while
another prefills. Decode per stream then falls roughly as 1/N. MTP still helps
under load but less: at 32K the gain is +29%, +8%, +6% at 1, 2, 4 streams
(110.8/58.2/32.1 off, 143/63/34 on); at 253K and 2 streams 47.8 off versus 50.0
on. Qwen4's native position limit is 1,048,576 with default rope, so 256K needs
no YaRN; 262144 is only the configured cap.

### SSD cache

oMLX (write-through, 300 GB, `cache.noindex` on the internal NVMe, excluded from
Spotlight and Time Machine; about 1.1 TB free):

| Prompt | Cold | Warm, same server | Warm after restart |
| --- | ---: | ---: | ---: |
| 32K | 5.64 s | 0.31 s | 0.36 s |
| 127K | 27.15 s | 1.15 s | 1.08 s |
| 245K | 59.18 s | 2.07 s | 2.53 s |

The cache survives restarts (51 blocks, 11.8 GB rescanned). Reads during hits
peaked at 0.85 to 5.5 GB/s; decode on hits is unchanged. Blocks are 8,192 tokens,
so `cached_tokens` rounds down. About 12 GB holds the three prompts. A shared
128K prefix across sequential requests reused 122,880 tokens (TTFT 25.8 s to
2.1 s); concurrent requests with a shared prefix also reuse it but the second
waits for the first prefill. Pi and opencode prefixes are stable across turns
(pi cached 2,757 tokens with a 99-token suffix; opencode cached 7,411 to 8,192
of about 7.4 to 8.3K), so no client change was needed.

ds4 (Q4_K, MTP, ctx 266240, `--kv-disk-dir .cache/kv-qwen4 --kv-disk-space-mb
120000 --kv-cache-cold-max-tokens 266240`, on the internal NVMe):

| Prompt | Cold | Live | After restart |
| --- | ---: | ---: | ---: |
| 32K | 17.9 s | 1.12 s | 0.97 s |
| 127K | 72.0 s | 1.61 s | 0.54 s |
| 245K | 169.7 s | 3.0 s | 1.65 s |

ds4's default cold limit is 30,000 tokens, so it must be raised to the context
length for long prompts. Its KV files are larger (46 GB for these three prompts
against about 12 GB on oMLX) and the n-gram table (38 GiB) is read from disk at
up to about 9.8 GB/s. Decode with MTP stayed at 78 to 94 tok/s.

### Client alignment

`ops/install-local-model.py` now writes the same oMLX provider into pi and
opencode (127.0.0.1:18080, context 262144, output 32768, compaction reserve
36,864, long idle and request timeouts). Both `pi -p` and `opencode run` fixed a
bug in a scratch repo against the server.
