# Freehold

Serve an open-weight model on a machine you operate. The setup is public. The
weights stay on that machine, and the server binds to localhost.

After `./bootstrap.sh`, this repository contains DwarfStar4 in `ds4/` and a
checkout-local Hugging Face CLI in `.venv/`; reproducible benchmarks are in
`benchmarks/`. The scripts and docs
are MIT, copyright DocumentDrivenDX. DwarfStar4, the model files, and the
upstream task sources keep their own licenses.

The recommended coding model on an NVIDIA card is Qwen4-35B-A3B. On macOS the
default server is oMLX 0.8.9 serving the oQ4e builds with MTP, with
NemoChonk-Nano-95B-A7B as the default model and Qwen4-35B-A3B selectable (see
`SETUP.md`); `FREEHOLD_ENGINE=ds4` selects DwarfStar.
On an NVIDIA host the recommended server is QEngine, started with
`./serve-qwen4.sh`. `./serve.sh` on a non-Metal host still starts DwarfStar
with Qwen3.8-Flash-Next Q4K. That DS4 path passed 3/3 tasks in 19.0 active
minutes in the matched pilot, compared with GLM Q2's 1/3 in 40.4 minutes.
Qwen4 and NemoChonk on oMLX each solve 1 of 3 of the same Flask-heavy pilot;
the cause is hidden-test underspecification (see `reports/Qwen4 M5 Max serving.md`
and `reports/NemoChonk Nano vs Qwen4 on M5 Max.md`).
On an M2 Ultra, short oMLX runs decoded at 141.8 and 152.3 tok/s, against
34.40 tok/s for DS4 Qwen3.8 and 49.64 tok/s with DS4 MTP
(`reports/M2 Ultra local serving.md`).

## Bootstrap another machine

macOS and Linux setup, including the Metal, CUDA, and ROCm choices, is in
[SETUP.md](SETUP.md). Weights, the DS4 checkout, virtual environments, and
prefix caches are not in git. From a fresh clone of this repository:

On macOS:

```sh
./bootstrap.sh
./bootstrap.sh --with-omlx
```

On an NVIDIA host, the recommended server fetches its own stack:

```sh
./serve-qwen4.sh
```

On Linux, including the DS4 fallback and a ROCm host:

```sh
./bootstrap.sh
./bootstrap.sh --with-qwen
```

`bootstrap.sh` clones [antirez/ds4](https://github.com/antirez/ds4) at the
commit in `benchmarks/m5-comparison.json`, applies
`benchmarks/dwarfstar-glm-tool-types.patch`, builds the host backend, and creates
`.venv` from `requirements.txt`. `--with-omlx` installs oMLX 0.8.9 and downloads
the pinned NemoChonk-Nano-95B-A7B and Qwen4-35B-A3B oQ4e builds. `--with-qwen` downloads the 177 GB
Qwen3.8-Flash-Next Q4K file into `ds4/gguf/` and checks its published SHA-256.
`--with-glm` does the same for the GLM baseline. Run `./bootstrap.sh --help`
for the client-catalog commands. Those edit the current user's Pi, OpenCode,
and Omnigent configs and are not part of the default bootstrap.

Bootstrap rebuilds the DS4 engine used on Linux and as the macOS fallback.
`serve-qwen4.sh` fetches its own stack. The M2 Ultra llama.cpp plan in
`reports/M2 Ultra local serving.md` is not what these scripts build.
`reports/Qwen4 NVIDIA QEngine serving.md` records the QEngine stack the
launcher starts. `reports/Qwen4 RTX 3090 Ti QEngine serving.md` is the earlier
throughput measurement on that card.
The repository-pilot source trees under `benchmarks/repo-eval/repos/` stay on
the machine that ran them; their commits are pinned in
`benchmarks/repo-eval/tasks.json` and `PROTOCOL.md`.

## Launch against any repository

Run these commands from the root of the Freehold checkout, wherever
you placed it on this machine. All paths below are relative to that root unless
explicitly described otherwise. The M2 measurements are baseline results;
installation state and PATH commands do not carry over to another machine.

You can launch directly without installing a command:

```sh
./local-code "/path/to/target repo"
./local-code /path/to/target-repo -p "Investigate the failing tests"
```

For short commands from any repository, define these functions in your current
shell while you are still at the checkout root:

```sh
export MODEL_SERVING_ROOT="$(pwd -P)"
local-code() { "$MODEL_SERVING_ROOT/local-code" "$@"; }
local-code-serve() { "$MODEL_SERVING_ROOT/serve.sh" "$@"; }
```

The functions capture this machine's checkout location. Re-run that block in
a new shell, or save it in your shell configuration using this machine's actual
checkout location. Then:

```sh
cd /path/to/repo
local-code
# Or choose a repository directly (paths containing spaces are supported):
local-code "/path/to/my repo"
local-code /path/to/repo -p "Investigate the failing tests"
# One initial task without the interactive interface:
local-code /path/to/repo --non-interactive -p "Explain this repository"
```

The agent starts in the selected directory with the host default: on macOS, pi
against oMLX at 256K context; on Linux, `ds4-agent` with the host backend
(CUDA or ROCm; see [SETUP.md](SETUP.md)), 128K context, thinking, and ordinary
decoding. The NVIDIA Qwen4 server is a separate command, `./serve-qwen4.sh`,
and is driven with `./qwen4-3090ti/pi-local.sh`. The original repository pilot used 32K context. It can edit files and
run commands there. Use `/quit` to exit, `/save` to save a session, and
`local-code --help` for usage. On the DS4 path, additional DS4 options are
forwarded. The launcher starts the local server when nothing answers. Stop any
other model server before starting a second one.

The checkout launcher is `./local-code`; the shell function delegates to it,
so future launcher updates apply automatically. `agent-qwen.sh` remains the
explicit Qwen launcher. Weights, the DS4 build and the server prefix cache stay
inside this checkout; `ds4-agent` keeps saved sessions in `~/.ds4/kvcache` and
chat logs in `~/.ds4/chatlogs/`.
Any previously installed PATH wrappers on the M2 Ultra are machine-specific;
create the functions above on the M5 instead of copying those wrappers.

The server has a local compatibility fix for GLM tool arguments: upstream
serialized all native GLM argument values as JSON strings. The fix restores
matching explicitly declared JSON types while preserving text and unknown
arguments. It is covered by the upstream server regression suite and saved as
`benchmarks/dwarfstar-glm-tool-types.patch`. The inference engine is unchanged.

## macOS default: oMLX with NemoChonk Nano and Qwen4

On macOS `./local-code` and `./serve.sh` (`local-code-serve`) use oMLX 0.8.9
serving both `mlx-community/NemoChonk-Nano-95B-A7B-Preview-oQ4e-mtp` (the
default) and `mlx-community/Qwen4-35B-A3B-oQ4e-mtp`, MTP on. oMLX swaps to the
model each request names. `local-code` runs `pi` against NemoChonk
(`FREEHOLD_OMLX_MODEL=Qwen4-35B-A3B-oQ4e-mtp` picks Qwen4) and starts the server
if nothing answers on 127.0.0.1:18080. `ops/omlx-service.sh install` runs the
server at login as a launchd agent.
Every `./serve-*.sh` script run by name keeps its own engine. DwarfStar is the
fallback on a Mac: `FREEHOLD_ENGINE=ds4 ./local-code` or
`FREEHOLD_ENGINE=ds4 ./serve.sh`. On an M2 Ultra the short oMLX runs in
`benchmarks/qwen-combo/` decoded at 141.8 and 152.3 tok/s.

```sh
ops/omlx-setup.sh        # brew install --cask omlx, pinned download, SHA-256 check
brew install pi-coding-agent
./local-code /path/to/repo -p "Fix the failing test"
```

The choice of NemoChonk as default is the owner's, not a measured win. On an
M5 Max with 128 GiB Qwen4 is faster and smaller: it decodes 142 tok/s at 32K
against about 80 to 88 for NemoChonk and peaks near 38 GiB against 60. The
repository-task result is the same for both, 1 of 3. NemoChonk can hold two
simultaneous 230K-token sessions (peak footprint about 76 GiB); a third slows
badly. DwarfStar with MTP on the same machine decodes about 85. The numbers,
the settings behind them and the repository-task results are in
[reports/Qwen4 M5 Max serving.md](<reports/Qwen4 M5 Max serving.md>),
[reports/NemoChonk Nano vs Qwen4 on M5 Max.md](<reports/NemoChonk Nano vs Qwen4 on M5 Max.md>)
and [reports/oMLX two-model serving on M5 Max 2026-12-31.md](<reports/oMLX two-model serving on M5 Max 2026-12-31.md>). The model
revision, file hashes and every server setting are pinned in
`benchmarks/omlx-model.json` and `benchmarks/nemochonk-model.json`. The server key is a loopback placeholder; set
`FREEHOLD_OMLX_API_KEY` to use another.

## Serve

After the model is downloaded and verified:

```sh
./serve.sh
```

On macOS that starts oMLX on `127.0.0.1:18080` with both pinned builds,
262144 context, and the loopback key `freehold-local`. The default model name is
`NemoChonk-Nano-95B-A7B-Preview-oQ4e-mtp`; `Qwen4-35B-A3B-oQ4e-mtp` is also served. For example:

```sh
curl http://127.0.0.1:18080/v1/chat/completions \
  -H 'Authorization: Bearer freehold-local' \
  -H 'Content-Type: application/json' \
  -d '{"model":"NemoChonk-Nano-95B-A7B-Preview-oQ4e-mtp","messages":[{"role":"user","content":"Write a Python binary search."}],"max_tokens":512}'
```

On a non-Metal host, and on a Mac with `FREEHOLD_ENGINE=ds4`, `./serve.sh`
starts DwarfStar. That server binds to localhost port 18000, allocates 128K
context, and uses an 8 GiB disk prefix-cache budget in this checkout. Use
`qwen3.8-flash-next-chat` for non-thinking requests or
`qwen3.8-flash-next-reasoner` for reasoning requests. The recommended NVIDIA
server is `./serve-qwen4.sh`, described below.
`./serve.sh --mtp` tries DS4 speculative decoding. GLM remains available through
`./serve-glm.sh`. Stop the running server before a benchmark that starts another
model process.

## Benchmark

The current model-selection and upstream review is in
`benchmarks/MODEL_AUDIT.md`. GLM-5.3-Flash Q2 is a measured baseline. Qwen3.8
Flash Next Q4K has now been tested in the matched repository pilot below. A
resource-qualified DeepSeek V4.1 Flash Q2 remains untested. No overall best-model
coding-quality result has been established.

`benchmarks/run.py` is a frozen record of the October GLM-5.3-Flash Q2 baseline
on the M2 Ultra. It is GLM-only and macOS-only (`--metal`, `/usr/bin/time -l`)
and is kept so its results stay reproducible, not for new measurements. New
model comparisons go through the repository-evaluation protocol in
`benchmarks/repo-eval/PROTOCOL.md`, described in the next section.

```sh
.venv/bin/python benchmarks/run.py
.venv/bin/python benchmarks/summarize.py
```

The runner waits for the finished download, verifies its full SHA-256, records
the source commit and environment, runs a short smoke prompt, then performs
three ordinary-decoding sweeps from 2K through 64K context and alternating
plain/MTP coding-prompt comparisons. It never runs two model processes at once.
Raw CSVs, commands, wall times, output, and diagnostic logs go in
`benchmarks/results/`. `benchmarks/REPORT.md` is the generated GLM baseline summary.

The context sweep measures incremental prefill and forced-length generation;
it is not a cold time-to-first-token benchmark or a coding capability score.

Download log: `benchmarks/logs/download-glm53.log`. Runner progress: `benchmarks/progress.log`.

The completed transfer used `benchmarks/download_ranges.py` because the
standard downloader was slow. It pins the published revision, validates HTTP
byte ranges, and resumes from a segment manifest; `run.py` verifies the full
published SHA-256 before any model run. Transfer progress:
`benchmarks/logs/download-ranges.log`; the Qwen transfer is
`benchmarks/logs/download-qwen-ranges.log`.

## Qwen Q4K and matched repository comparison

Pilot result: Qwen passed 3/3 source-fix tasks in 19.0 active minutes; GLM
passed 1/3 in 40.4 minutes. Normal agent finishes were 2/3 and 0/3,
respectively. See `benchmarks/repo-eval/REPORT.md` for budgets and limitations.

Qwen3.8-Flash-Next Q4K is installed at
`ds4/gguf/Qwen3.8-Flash-Next-Q4.gguf` (177,280,286,720 bytes); its complete
published SHA-256 is verified in `benchmarks/repo-eval/verified-qwen.json`.
The pinned artifact metadata is `benchmarks/qwen-model.json`. DS4 keeps its
95.37 GiB original BF16 n-gram table on SSD; resident weights are about 69.73 GiB.
The default-model symlink selects Qwen.

From the checkout root, launch against a repository of your choice:

```sh
./local-code /path/to/target-repo
```

Or use `local-code` from inside the target repository after defining the shell
function above.

To serve Qwen instead, stop the agent or other model server first and run:

```sh
./serve-qwen.sh
# Optional speculative decoding (verified separately from coding quality):
./serve-qwen.sh --mtp
```

The chat alias is `qwen3.8-flash-next-chat`; the reasoning alias is
`qwen3.8-flash-next-reasoner`. Ordinary and MTP tool-call round trips and
streaming API checks passed. The repository benchmark uses ordinary decoding.

See `benchmarks/repo-eval/REPORT.md` for all six measured attempts on three
real Flask/pytest SWE-bench Lite tasks; `PROTOCOL.md` and `config.json` there
record identical agent, settings, budgets, base snapshots, and acceptance tests.
All patches, traces, JUnit XML, and test logs are retained. This small public-task
pilot is not an overall best-model claim. To regenerate the report:

```sh
.venv/bin/python benchmarks/repo-eval/summarize.py
```

The report generator also includes supplementary full Flask checks and Qwen
serving checks when those records are available.

## 64K context validation

The 64K setting was validated before moving the default to 128K. On this M2 Ultra,
a 50,147-token synthetic coding prompt completed successfully: Qwen retrieved
markers from the beginning, middle, and end and generated an LRU cache that
passed independent execution checks (eviction, refreshed recency, updates,
zero capacity, and capacity one). This was an API smoke test, not a repeat of
the repository coding comparison or a comprehensive long-context evaluation.

Engine planned allocation increased from 78.51 GiB at 32K to 80.05 GiB at 64K
(KV 2.08 GiB, buffers 8.24 GiB, weights 69.73 GiB). System swap remained 0.75 MiB
throughout the sampled run. Prefill took 81.31 seconds; decoding averaged
31.88 tokens/sec. Raw process RSS and footprint exclude much of the clean
file-backed model mapping and should not be read as total model RAM.

Records and the reproducible check are in `benchmarks/context-64k/`.
For a smaller context, use `local-code --ctx 32768` or
`local-code-serve --ctx 32768`.

## 128K context validation and M5 comparison

The agent and Qwen server now default to 131,072 tokens. The same synthetic LRU
coding/retrieval check passed with a 120,147-token prompt and 250 output tokens.
All beginning/middle/end markers were retrieved and generated code passed all
execution checks. The API check uses the chat alias, temperature 0, and MTP off;
it does not test native-agent reasoning or comprehensive long-context quality.

| Measurement | 64K allocation / 50,147-token prompt | 128K allocation / 120,147-token prompt |
| --- | ---: | ---: |
| Engine planned memory | 80.05 GiB | 83.14 GiB |
| KV allocation | 2.08 GiB | 4.17 GiB |
| Prefill | 81.31 s / 616.74 tokens/s | 198.46 s / 605.41 tokens/s |
| Decode | 31.88 tokens/s | 28.27 tokens/s |

Swap remained at 0.75 MiB throughout both sampled runs. The 128K results and
memory samples are in `benchmarks/context-128k/result.json`; server timing is
in the adjacent `server.log`. These are single runs at different prompt lengths,
not an isolated measurement of the cost of allocating a larger context.

For the M5 Max, clone this repository anywhere on that
machine. Rebuild DS4 there and provide the model at
`ds4/gguf/Qwen3.8-Flash-Next-Q4.gguf`. Use the DS4 commit and model revision/checksum
pinned in `benchmarks/m5-comparison.json`. Recreate Python environments on the
M5 rather than copying the M2 virtual environments, which contain absolute
interpreter paths. Historical logs retain original paths as provenance; they
are not setup instructions.

From that machine's checkout root, repeat the unchanged scripts. Their paths
are resolved relative to the scripts; shell functions and PATH wrappers are
not required:

```sh
python3 benchmarks/context-64k/check.py
python3 benchmarks/context-128k/check.py
```

Run them sequentially with no other model process active. Each script writes
results beside itself, so keep the M2 result directories separately before
running on another machine. Model downloads and environment setup are excluded
from the timed requests. These checks execute generated Python and should run
in a disposable benchmark environment.

The repository tasks are `pallets__flask-4992`, `pallets__flask-5063`, and
`pytest-dev__pytest-11143`, with 19, 57, and 116 acceptance cases respectively.
For a direct comparison to the original M2 pilot, use its frozen 32K settings,
prompts, source snapshots, dependencies, and grading rules from
`benchmarks/repo-eval/PROTOCOL.md` and `config.json`. Rebuild DS4 on the M5 and
record its binary hash; do not expect a byte-identical binary across builds.
The default launcher context does not change the evaluator's fixed 32K setting.
The M5 Max measurements are in
[reports/Qwen4 M5 Max serving.md](<reports/Qwen4 M5 Max serving.md>).

To override the new default: `local-code --ctx 65536` (64K) or
`local-code --ctx 32768` (32K).

## Running service and client catalogs

The default server binds localhost only. A tailnet forward, when one is needed,
is configured on that machine and is not stored in this repository. No
Funnel or public endpoint is used.

On macOS the default listener is `http://127.0.0.1:18080/v1`. The client
catalogs use the loopback placeholder `freehold-local`; set
`FREEHOLD_OMLX_API_KEY` to use another key, and start the server with the same
value. `./serve-omlx.sh --detach` starts that server in the background, and
`./serve-omlx.sh --status` reports whether it answers with the configured key.
`local-code` writes a private pi config under `.cache/omlx/pi-agent` and does
not rewrite `~/.pi`.

On Linux, and on a Mac with `FREEHOLD_ENGINE=ds4`, the DS4 listener is
`http://127.0.0.1:18000/v1`. DS4 does not enforce the `ds4-local` placeholder.
The NVIDIA Qwen4 gateway listens on `http://127.0.0.1:4000/v1`.
`ops/qwen-service.py` can start, stop, and report that DS4 process. Logs are in
`logs/qwen-service.log`.

Pi, OpenCode, and Omnigent receive the matching local provider from
`ops/install-local-model.py`. On macOS that provider is `omlx` with a
262144-token window, listing both models and defaulting to NemoChonk. On Linux the installer still writes `dwarfstar4` with the
Qwen3.8 aliases, 131072 context, and 8192 maximum output tokens, matching
`./serve.sh`. The NVIDIA Qwen4 client settings are in `qwen4-3090ti/`. The installer resolves this
checkout and the current user's home dynamically, preserves other providers,
and backs up replaced files beside their originals with a
`.before-qwen-TIMESTAMP` suffix. Tailscale naming and forwarding must be
configured for each machine separately.

OpenCode's custom provider uses its documented OpenAI-compatible adapter:
https://opencode.ai/docs/providers/#custom-provider

## Remote gateway catalog

Pi, OpenCode, and Omnigent can also register an OpenAI-compatible remote
gateway with model `qwen3.8-27b`. The gateway is configured per machine with
environment variables:

- `FREEHOLD_GATEWAY_URL` (required): primary base URL, for example
  `http://<host>:4000/v1`. The installer exits without changing any file when
  it is unset.
- `FREEHOLD_GATEWAY_FALLBACK_URL` (optional): a second base URL, for example
  `http://<tailnet-ip>:4000/v1`, registered as provider `<name>-fallback`.
- `FREEHOLD_GATEWAY_NAME` (optional, default `gateway`): the provider name.
- `FREEHOLD_GATEWAY_API_KEY`: bearer key, read by the clients at run time; no
  gateway key is stored in these config files. Launch the clients/Omnigent
  daemon with this variable available. An already-running daemon will not
  inherit variables newly exported in a terminal.
- Context: 65,536 tokens; maximum output: 32,768 tokens.

```sh
FREEHOLD_GATEWAY_URL=http://<host>:4000/v1 .venv/bin/python ops/install-gateway-model.py
pi --model gateway/qwen3.8-27b
opencode --model gateway/qwen3.8-27b
# Select the fallback explicitly when required:
pi --model gateway-fallback/qwen3.8-27b
opencode --model gateway-fallback/qwen3.8-27b
```

The fallback is a separate selectable provider, not automatic failover.
The local provider written by `ops/install-local-model.py` remains the default.
Omnigent's provider catalog contains every configured route. An existing
OpenCode provider with the same name and a different base URL is retained as
`<name>-legacy`. Reapply the entries with `ops/install-gateway-model.py` using
Python with PyYAML.

Catalog loading and token limits were validated. Authenticated inference has
not been verified: no gateway key was available in this session, and connection
attempts to both supplied gateway addresses timed out.

## NVIDIA default: Qwen4-35B-A3B with QEngine

The recommended NVIDIA stack serves Qwen4-35B-A3B through QEngine 2.7.1.
The checkpoint is `bpx03/Qwen4-35B-A3B-KF4-DenseINT8-QEngine`, the drafter is
`RadixArk/Qwen4-35B-A3B-Dflash2`, context is 262144, and the engine keeps a
100 GB disk cache. The served model id is `qwen4-35b-a3b`. An RTX 3090 Ti
profile uses 4 slots and reasoning effort high. An RTX 5090 Laptop profile
uses 2 slots and reasoning effort low. From the repository root, one command
fetches the pinned checkout and SHA-verified weights and launches:

```sh
./serve-qwen4.sh          # then drive it with ./qwen4-3090ti/pi-local.sh
```

The earlier RTX 3090 Ti throughput run, on QEngine 2.1.0, measured about
319/501 tok/s decode with thinking off. That measurement is
[reports/Qwen4 RTX 3090 Ti QEngine serving.md](reports/Qwen4%20RTX%203090%20Ti%20QEngine%20serving.md).
The stack the launcher starts is
[reports/Qwen4 NVIDIA QEngine serving.md](reports/Qwen4%20NVIDIA%20QEngine%20serving.md).
The scripts, bench harness, and integration patch are in `qwen4-3090ti/`.
