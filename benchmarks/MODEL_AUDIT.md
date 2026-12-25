# Model and DwarfStar4 audit — October 16, 2026

Statements below that Qwen Q4 is untested predate the pilot recorded in
[Repository pilot follow-up](#repository-pilot-follow-up-2026-10-16), which
supersedes them.

GLM-5.3-Flash is a current, credible candidate for this Mac. Our installed Q2
artifact has demonstrated useful throughput and basic tool compatibility. Its
coding quality, particularly after aggressive quantization, has not established
it as the best model on this machine. The comparison needs at least Qwen3.8
Flash Next Q4 and a resource-qualified DeepSeek V4.1 Flash Q2 run.

## Checkout and artifact freshness

As of 2026-10-16, a fresh `git fetch origin --prune --tags` and an independent live GitHub API
lookup both returned upstream main
`fc80bd695da76ee14bcb86820bf900a5cdfda806`, committed October 7. HEAD is zero
commits ahead and zero behind. There are no published GitHub releases or tags
in the fetched repository; the commit history and `QA_BEFORE_RELEASES.md` are
the useful change records. Cached web commit pages showed older September
content, so the fetched Git objects and live API were used for the tip check.

Our local server argument-type patch remains the only source modification. It
is saved separately as `dwarfstar-glm-tool-types.patch`; it is not an upstream
merge. No experimental performance PRs have been integrated.

The current published GLM Q2 remains exactly our downloaded artifact:

- Repository revision: `b2fa29d7a6b410db11221c904973967b80b760f5`.
- File: `GLM-5.3-Flash-Q2.gguf`, 96,505,816,384 bytes.
- SHA-256: `e81fd6241c6e55a64e1e14e47a3eab61a173fa8d7e4b5c1d1848827119705b32`.

[Upstream tip](https://github.com/antirez/ds4/commit/fc80bd695da76ee14bcb86820bf900a5cdfda806),
[release page](https://github.com/antirez/ds4/releases),
[published quantization](https://huggingface.co/antirez/glm-5.3-flash-gguf).
Raw audit responses are retained in `research/`.

## What recent changes mean for the measurements

The latest merged work includes DSpark response-boundary reuse, corrected API
choice scoring, and CUDA/Spark attention, speculation and two-host execution.
Earlier September commits include GLM padded-selection masking and inline tool
formatting, Qwen streaming fixes, and Qwen Metal batching. They are already in
our checkout. The recent Spark improvements are not M2 Ultra performance claims.

Several newer changes remain **open PRs**, not updates available through a
normal pull:

| Work | Review finding | Consequence for our test |
| --- | --- | --- |
| [GLM MTP #1213](https://github.com/antirez/ds4/pull/1213) | Removes discarded-output work; author reports no general recovery of MTP slowdowns on an M5 Max | Our short-prompt 14% gain is workload-specific; compare MTP on longer, varied coding requests |
| [GLM width-2 MTP #920](https://github.com/antirez/ds4/pull/920) | Reports measured gains on M4 Max and extensive state/logit checks | Candidate experimental branch; its results do not predict an M2 gain |
| [GLM rewind #1205](https://github.com/antirez/ds4/pull/1205), [fork selection #1005](https://github.com/antirez/ds4/pull/1005) | Addresses rebuilding recurrent state after a conversation is shortened or edited; #1005 explicitly retracts an earlier family-gate explanation | Test compaction, forks and task switching, including correct receipt of edited history |
| [M3 Ultra kernels #1090](https://github.com/antirez/ds4/pull/1090) | Reports Q4 improvements and exactness checks on an M3 Ultra 512 GiB | Different chip, quantization and memory tier; requires isolated M2 validation |
| [Multiple tool calls #1140](https://github.com/antirez/ds4/pull/1140) | Extends GLM/Qwen beyond the first call in a turn | Our one-call smoke does not establish multi-call agent compatibility |
| [Qwen context tracker #1201](https://github.com/antirez/ds4/issues/1201), [prefill tracker #1202](https://github.com/antirez/ds4/issues/1202) | Separates history correctness, replay identity, checkpoints and kernel changes | Benchmark stock main separately from any reviewed patch combination |

Open issues also report disk-cache churn under long conversations and auxiliary
requests ([#1186](https://github.com/antirez/ds4/issues/1186)), reasoning-echo
checkpoint misses ([#1211](https://github.com/antirez/ds4/issues/1211)), and
Qwen vision-history cache misses ([#1214](https://github.com/antirez/ds4/issues/1214)).
These are reported reproductions, not failures reproduced on our GLM setup.
The vision issue specifically reports a different scope from pure text.

The greedy repetition report [#1196](https://github.com/antirez/ds4/issues/1196)
used DeepSeek V4 Flash Q2 on M5 Max. It is a reason to retain token/time budgets
and test the models' recommended sampling for quality. It does not establish
that GLM has the same failure. Greedy decoding remains appropriate for our
repeatable throughput probe.

## Candidates and practical fit

Live official model catalogs still show the August Qwen3.8 and GLM-5.3 families,
and the September DeepSeek V4.1 Flash release. Repository creation dates below
identify their generation; they are not inferred from third-party rankings.

| Candidate | Current evidence and generation | Place in this Mac comparison |
| --- | --- | --- |
| **GLM-5.3-Flash Q2** | August; official card reports 63.4 DeepSWE and 84.3 Terminal-Bench 2.1 | Installed baseline; about 90 GiB weights and measured 28 t/s short-prompt MTP serving. Qualify Q2 fidelity and real issue-solving next |
| **Qwen3.8-Flash-Next Q4K** | August; official card reports 62.5 SWE-bench Pro and 81.0 Multilingual | Essential DS4 comparator; about 69.74 GiB resident weights by the upstream guide (69.73 GiB in local engine logs) plus 95.37 GiB disk n-grams. A less aggressively quantized candidate |
| **DeepSeek-V4.1-Flash Q2** | September; official card reports 74.2 DeepSWE v1.1 and 90.6 Terminal-Bench 2.1 | Newer quality contender; 152 GiB main weights plus 189 GiB disk Engram. Resource/admission gate before a full test; streaming fallback may affect latency substantially |
| **DeepSeek V4 Flash 0731 Q4** | July checkpoint; supported by DS4 | Useful higher-precision control if the newer V4.1 path is too constrained. Verify actual file and runtime allocation before downloading |

Primary sources: [GLM model card](https://huggingface.co/zai-org/GLM-5.3-Flash),
[Qwen model card](https://huggingface.co/Qwen/Qwen3.8-Flash-Next),
[DeepSeek model card](https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash),
[DS4 artifact and memory guide](https://github.com/antirez/ds4/blob/main/docs/MODELS.md).
Scores above are vendor evaluations, with differing harnesses, budgets and
precision. They are not a head-to-head ranking, nor scores for these GGUFs.

The actual device reports a **161.28 GiB recommended Metal working set**, below
its 192 GiB physical memory. Our probe is saved in `research/metal-budget.txt`. Rebuild it on macOS with
`clang -fobjc-arc -framework Foundation -framework Metal research/metal-budget.m -o research/metal-budget`;
the binary is not tracked.
V4.1's main weights leave only about 9 GiB inside that recommendation before
runtime state and safety reserves. DS4's guide validates larger resident hosts;
192 GiB residency is not established here. Use the normal memory guard and
begin with one small-context session. GLM Flash Q4 (~178 GiB) and full GLM-5.3
Q2 (~197 GiB) are streaming/distributed candidates, not safe resident defaults
for this machine.

## Models beyond the DS4 shortlist

The survey also checked the official MiniMax, Moonshot, Mistral, NVIDIA and
StepFun sources. DS4 support is a constraint of this comparison, not a claim
that other runtimes cannot win.

- [Kimi K3](https://huggingface.co/moonshotai/Kimi-K3) is a 2.8T model. Even a
  naive two-bit weight estimate is about 700 GB before overhead, so it is not a
  resident candidate for this Mac.
- [MiniMax M3](https://huggingface.co/MiniMaxAI/MiniMax-M3) is publicly available
  but has about 427B parameters and lacks a DS4 implementation. Its newer
  [M3.1 Flash Preview service](https://agent.minimax.io/tools/m3-1-flash-preview)
  is real, but no public M3.1 weights appeared in the live MiniMaxAI catalog.
  An API preview does not qualify as a verified local model.
- [Mistral Medium 3.5](https://huggingface.co/mistralai/Mistral-Medium-3.5-128B),
  [Nemotron 3 Super](https://huggingface.co/nvidia/NVIDIA-Nemotron-3-Super-120B-A12B-BF16)
  and [Step 3.5 Flash](https://huggingface.co/stepfun-ai/Step-3.5-Flash) are
  legitimate broader-runtime alternatives. This audit found no local matched
  evidence establishing them above the primary shortlist. They have not been
  benchmarked here. Qwen3.8-27B is also a useful smaller control in a broader
  MLX comparison.

## Latest official model changes worth tracking

GLM's October 15 update optimizes tool-result validation/reordering in its chat
template; it is not a new weight generation. Its current DS4 Q2 file remains
unchanged. DS4 uses its own renderer, so template behavior should be checked
against the official contract rather than assuming it loads the new Jinja.
[GLM commit](https://huggingface.co/zai-org/GLM-5.3-Flash/commit/46a050bec13002ad29ee795c16e61cf4fa3c4a9c).

DeepSeek's October 12 reference update restores each indexer's own K cache on
incomplete compression steps. This is newer than DS4 main and makes reference
correctness an explicit gate for V4.1. A different implementation is not
automatically affected; equivalence has not been established in this audit.
[Reference fix](https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash/discussions/12).

## What is needed before saying “best”

1. Run DS4's GLM-5.3 Q2 100-case official-continuation fixture and the eight
   long sparse-attention cases. Upstream records higher continuation NLL for
   Q2 than Q4 (about 0.458 versus 0.300); these are fidelity measures, not
   coding pass rates. Our seven generated unit tests do not replace this gate.
2. Compare actual repository fixes using the same agent, tools, issue set,
   context cap, output/time limits and test-based acceptance criteria. Include
   each model's recommended reasoning and sampling. Our greedy/no-thinking
   throughput runs cannot stand in for vendors' large-context reasoning runs.
3. Measure successful task completion time, interventions, invalid tool calls,
   retries and peak memory. Pair throughput with cold prefill and continued
   tool-turn latency. Compare MTP both ways on multiple prompts and lengths.
4. Exercise edited history, compaction, forks, restart, slot eviction and
   multiple calls per turn. A fast response with stale or dropped context is
   not a successful agent run.

The current result is **a qualified throughput baseline for a serious current
candidate**, with a documented local API fix. Qwen Q4 and V4.1 Q2 remain
untested comparators; no “best local coding agent” result has been established.

## Repository pilot follow-up, 2026-10-16

Qwen3.8-Flash-Next Q4K is now installed and full-checksum verified. With the
same native DS4 agent, prompts, 32K context, sampling, budgets, and tests,
Qwen passed 3/3 accepted-source-fix tasks versus GLM Q2 at 1/3. Active attempt
time totaled 19.0 versus 40.4 minutes. Normal finishes were 2/3 versus 0/3;
a budget-stopped attempt can still leave a passing source patch. Both full
Flask suites passed for Qwen, with their two existing optional-dependency skips.

Qwen ordinary and MTP API tool round trips passed. Three fixed-prompt streams
measured median client decode rates of 36.40 and 50.03 tokens/s, respectively;
MTP was off in the repository evaluation. DS4 planned 78.51 GiB for the 32K
Qwen runtime versus 93.21 GiB for GLM. These are allocation plans, not measured
peak memory.

This makes Qwen Q4K the preferred tested configuration in this small public-task
pilot, while leaving the broader best-model question open. See the
[full comparison](repo-eval/REPORT.md) and [protocol](repo-eval/PROTOCOL.md).
The model-selection discussion above records the audit before this follow-up.
