# Set up Freehold on macOS and Linux

Freehold serves one local OpenAI-compatible model on localhost.
On macOS the default is oMLX serving NemoChonk-Nano-95B-A7B oQ4e, with
Qwen4-35B-A3B oQ4e also available, on `127.0.0.1:18080`. On an NVIDIA host the recommended server is QEngine
serving Qwen4-35B-A3B, started with `./serve-qwen4.sh`. On Linux,
`./serve.sh` still starts DwarfStar4 with Qwen3.8-Flash-Next Q4K on
`127.0.0.1:18000`. GLM-5.3-Flash Q2 is the baseline server, not the
default. `FREEHOLD_OMLX_MODEL=Qwen4-35B-A3B-oQ4e-mtp ./local-code` selects Qwen4.
`FREEHOLD_ENGINE=ds4` selects DwarfStar on a Mac.

`ops/backend.sh` selects the DS4 build and the runtime flag:

| Host | Build | Server flag |
| --- | --- | --- |
| macOS | `make` (Metal) | `--metal` |
| Linux, NVIDIA GPU visible to `nvidia-smi` | `make cuda-generic` | `--cuda` |
| Linux, `hipcc` or `rocminfo` and no visible NVIDIA GPU | `make rocm` | `--rocm` |

Set `MODEL_SERVING_BACKEND` to `metal`, `cuda`, or `rocm` when the automatic
choice is wrong. A machine with both NVIDIA and AMD toolchains uses CUDA when
`nvidia-smi -L` succeeds.

Weights, the `ds4/` checkout, `.venv/`, and `.cache/` are not in git. Clone
this repository, then build on the host that will serve.

## Every host

Install git, python3, make, and a C compiler. From the clone on macOS:

```sh
./bootstrap.sh
./bootstrap.sh --with-omlx
./serve.sh
```

On an NVIDIA host, start the recommended Qwen4 server:

```sh
./serve-qwen4.sh
```

On Linux, for the DS4 path:

```sh
./bootstrap.sh
./bootstrap.sh --with-qwen
./serve.sh
```

`./bootstrap.sh` clones DS4, applies `benchmarks/dwarfstar-glm-tool-types.patch`,
builds the host backend, and installs `requirements.txt` into `.venv`.
`--with-omlx` installs oMLX 0.8.9 and both pinned models (NemoChonk Nano and Qwen4).
`--with-qwen` downloads about 177 GB into `ds4/gguf/` and checks the SHA-256
in `benchmarks/qwen-model.json`. `--with-glm` does the same for the GLM
baseline in `benchmarks/model.json` (about 97 GB). A re-run leaves a checkout
that is already on the pinned commit and already patched. It refuses to check
out over a dirty `ds4/` tree at a different commit.

The default server listens on localhost only. Do not publish that port.
Tailscale Serve, or another tailnet forward, is configured on each machine
separately. On macOS the default model name is `NemoChonk-Nano-95B-A7B-Preview-oQ4e-mtp` (or
`Qwen4-35B-A3B-oQ4e-mtp`; oMLX swaps to whichever a request names) and the
loopback key is `freehold-local`:

```sh
curl http://127.0.0.1:18080/v1/chat/completions \
  -H 'Authorization: Bearer freehold-local' \
  -H 'Content-Type: application/json' \
  -d '{"model":"NemoChonk-Nano-95B-A7B-Preview-oQ4e-mtp","messages":[{"role":"user","content":"Write a Python binary search."}],"max_tokens":512}'
```

On the DS4 path the chat name is `qwen3.8-flash-next-chat` and the reasoning
name is `qwen3.8-flash-next-reasoner`:

```sh
curl http://127.0.0.1:18000/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"qwen3.8-flash-next-chat","messages":[{"role":"user","content":"Write a Python binary search."}],"max_tokens":512}'
```

Stop any other model process first. On Linux, 131072 context, 8192 output
tokens, and an 8 GiB disk prefix cache are the Qwen defaults in
`serve-qwen.sh`. `./local-code` runs the agent against a repository with the
host default model.

```sh
python3 ops/qwen-service.py start
python3 ops/qwen-service.py status
python3 ops/qwen-service.py stop
```

Those commands manage the DS4 process. The process is detached from the shell
and is not installed as a login service. `status` counts the launcher and its
checksum step as running until `ds4-server` listens, so a second `start` is
refused during startup. `stop` signals the whole process group and leaves
alone a process it cannot prove it started. Logs go to `logs/qwen-service.log`.
On macOS, `./serve-omlx.sh --detach`, `--status`, and `--stop` manage the
oMLX server. `ops/omlx-service.sh install` runs it instead as a per-user launchd
agent that starts at login (see [macOS: oMLX default](#macos-omlx-default)).

After the server answers, register it with the current user's clients:

```sh
.venv/bin/python ops/install-local-model.py
FREEHOLD_GATEWAY_URL=http://<host>:4000/v1 .venv/bin/python ops/install-gateway-model.py
```

Those rewrite Pi, OpenCode, and Omnigent config in the home directory and
back up the files they replace. The gateway installer is optional and needs
`FREEHOLD_GATEWAY_URL`; `FREEHOLD_GATEWAY_FALLBACK_URL` and
`FREEHOLD_GATEWAY_NAME` (default `gateway`) are optional. The clients read
`FREEHOLD_GATEWAY_API_KEY` from the environment. No gateway key is written
into the config files.

## macOS: oMLX default

NemoChonk-Nano-95B-A7B oQ4e with MTP on oMLX is the default model on a Mac;
Qwen4-35B-A3B oQ4e stays available and selectable. The owner chose this default
after the measurements in `reports/NemoChonk Nano vs Qwen4 on M5 Max.md`, which
also show that Qwen4 is faster (142 against about 80 to 88 tok/s decode) and
smaller (37.6 against 60 GiB footprint at 32K), and that the repository-task
result is the same 1 of 3. Everything below is pinned in
`benchmarks/omlx-model.json` and `benchmarks/nemochonk-model.json`.

```sh
ops/omlx-setup.sh                  # oMLX 0.8.9 cask, both model downloads (~90 GiB), SHA-256 verify
brew install pi-coding-agent       # the agent client local-code runs
./serve-omlx.sh --detach           # or just run ./local-code
```

| Item | Value |
| --- | --- |
| Engine | oMLX 0.8.9, `brew install --cask omlx` |
| Models | Default `mlx-community/NemoChonk-Nano-95B-A7B-Preview-oQ4e-mtp` at `61c1d01de54b593656b7120aadff1bf0b321c20f`, about 54 GiB of weights, and `mlx-community/Qwen4-35B-A3B-oQ4e-mtp` at `b2ba2a33a33b9885ec2795ad418bcf54735499d1`, 32.8 GiB. Both are served from one directory of symlinks; oMLX loads the model each request names and swaps when it changes. |
| Server | 127.0.0.1:18080, state in `.cache/omlx` (not `~/.omlx`) for `serve-omlx.sh`, memory guard 96 GB, 2 concurrent requests, MTP adaptive depth 3, 262144 context (native 1M for Qwen4, no YaRN needed) |
| Cache | 8 GB hot RAM, 300 GB SSD cold tier in `.cache/omlx/cache.noindex` (write-through, survives restarts, excluded from Spotlight and Time Machine) |
| Clients | `ops/install-local-model.py` writes matching pi and opencode providers (window 262144, output 32768, compaction, long timeouts) |
| Client | `local-code` uses a private pi config in `.cache/omlx/pi-agent` and does not rewrite `~/.pi`. `ops/install-local-model.py` updates the home catalogs. |

`FREEHOLD_OMLX_MODEL=Qwen4-35B-A3B-oQ4e-mtp ./local-code` selects Qwen4.
`FREEHOLD_ENGINE=ds4` selects DwarfStar on a Mac for `local-code` and
`serve.sh`. `./serve-omlx.sh --stop` stops the server this checkout started.
Override with `FREEHOLD_OMLX_GUARD_GB`, `FREEHOLD_OMLX_MAX_CONCURRENT`, `FREEHOLD_OMLX_HOT_CACHE`, `FREEHOLD_OMLX_SSD_CACHE`, `FREEHOLD_OMLX_CACHE_DIR`, `FREEHOLD_OMLX_MTP=off`. Measured on Qwen4: 3 sessions at 256K peak 66.6 GiB; later sessions queue behind a serial prefill (about 60 s each) and per-stream decode falls about 1/N. A 245K prompt takes 59 s cold and 2 to 2.5 s from the SSD cache, also after a restart. NemoChonk is heavier: three 256K streams reach 79 GiB and slow badly, so two sessions is the practical limit (`reports/oMLX two-model serving on M5 Max 2026-12-31.md`). For ds4 on a Mac, `serve-qwen.sh` keeps its KV cache in `.cache/kv-qwen38` (100 GB, cold limit 131072 tokens; override `FREEHOLD_KV_DISK_MB`). `bootstrap.sh --with-omlx` runs the setup.
Model files default to `~/.omlx/models`; set `FREEHOLD_OMLX_MODELS` to move them.

### Start at login (launchd)

```sh
ops/omlx-service.sh install    # idempotent; status | render | uninstall also exist
```

This installs `~/Library/LaunchAgents/dev.freehold.omlx.plist`, rendered for the
current user from `ops/omlx-launchd.plist.template`. It runs
`omlx serve --headless --base-path ~/.omlx --model-dir ~/.omlx/serve/oQ4e --host 127.0.0.1 --port 18080`
with `RunAtLoad`, `KeepAlive` and `ThrottleInterval` 10, logging to
`~/.omlx/logs`. It also links every downloaded pinned model into
`~/.omlx/serve/oQ4e` and applies these oMLX settings, saving a
`.bak-<timestamp>` copy of each file it changes first:

| File | Setting |
| --- | --- |
| `~/.omlx/settings.json` | memory guard tier `custom`, ceiling 96 GB; `idle_timeout_seconds` 300; `single_model_mode` false |
| `~/.omlx/model_settings.json` | per model: `mtp_enabled` true, `mtp_adaptive_max_depth` 3, `max_context_window` 262144, `max_tokens` 32768 |

The 96 GB ceiling matters. At 80 GB, a 75K-token prefill on NemoChonk (weights
about 57 GB, footprint about 75 GB) hit hard-pressure aborts. The default macOS
GPU wired cap is about 96 GB; a higher ceiling needs
`sudo sysctl iogpu.wired_limit_mb=...` (`ops/mac-wire-limit.sh`). The API key in
`settings.json` is neither read nor written; use the same value in
`FREEHOLD_OMLX_API_KEY` for the clients. The older `dev.freehold.qwen4` agent on
port 18001 is retired; this agent does not touch it.

## Fit

Qwen3.8-Flash-Next Q4K keeps about 69.73 GiB of weights resident and leaves
its 95.37 GiB n-gram table on SSD. The measured plan on the 192 GiB M2 Ultra
was about 83 GiB at 131072 context. GLM-5.3-Flash Q2 is about 90 GiB before
runtime allocations. A GPU or unified-memory machine that cannot hold the
resident set cannot serve these files. The download flags do not pick a
smaller quant.

`./serve-glm.sh` uses the same backend flag, context 32768, and its own
prefix cache. The upstream ROCm note for this GLM file starts at
`--ssd-streaming --ctx 4096` on a 128 GB Strix Halo. Pass those extra
arguments on a host that cannot hold the resident model:

```sh
./serve-glm.sh --ssd-streaming --ctx 4096
```

Arguments after the script name are forwarded to `ds4-server`. The backend
flag is already supplied. Do not pass a second `--metal`, `--cuda`, or
`--rocm`.

## macOS

Install the Xcode command-line tools (`git`, `make`, `clang`). Bootstrap
then runs the Metal `make` target and the launchers pass `--metal`.

On a 192 GiB Mac that also runs browsers and compiles, set the GPU wired
limit to 96 GiB before the server starts. Runtimes read it at launch. It
is system-wide and clears at reboot.

```sh
ops/mac-wire-limit.sh
ops/mac-wire-limit.sh --apply
```

`--apply` runs `sudo sysctl iogpu.wired_limit_mb=98304`. A different size
is `ops/mac-wire-limit.sh --apply 65536` (mebibytes). `0` restores the
system default until the next change. The October M2 measurements were
taken at the default, not at this fence.

## Linux with NVIDIA

The recommended NVIDIA server is Qwen4-35B-A3B on QEngine. Start it with
`./serve-qwen4.sh`. The pins, card profiles, and agent settings are in
[Qwen4 on an NVIDIA GPU](#qwen4-on-an-nvidia-gpu). The CUDA steps below
build DwarfStar for the DS4 fallback. `./serve.sh` on this host still starts
that DS4 server.

Install the NVIDIA driver and the CUDA toolkit for that machine. `nvidia-smi`
must list the GPU, and `nvcc` plus cuBLAS must be on the build. The DS4
Spark guide is the checklist in the pinned tree: `ds4/docs/DGX_SPARK.md`
after bootstrap.

Bootstrap runs `make cuda-generic`, which builds for `CUDA_ARCH=native`.
Name the architecture when native detection is wrong:

```sh
CUDA_ARCH=sm_90 ./bootstrap.sh
```

A DGX Spark / GB10 uses the Spark target (`sm_121`) instead:

```sh
MODEL_SERVING_CUDA_TARGET=spark ./bootstrap.sh
```

`cuda-generic`, `cuda`, and `cuda-spark` force a rebuild. A second bootstrap
on an NVIDIA host compiles again. Launchers pass `--cuda`. Do not pass
`--cuda-tensor-parallel` on one GPU. Stop other GPU processes before load.

## Linux with AMD ROCm

The pinned tree's ROCm target is the Strix Halo guide,
`ds4/docs/STRIX_HALO.md`. Its Ubuntu 26.04 package set is:

```sh
sudo apt-get update
sudo apt-get install -y hipcc rocminfo rocm-smi \
  libamdhip64-dev libhipblas-dev libhipblaslt-dev librocblas-dev \
  librocwmma-dev libhipcub-dev
sudo usermod -aG render,video "$USER"
```

Log out and back in after the group change. `rocminfo` must open `/dev/kfd`
before the server runs. Other distributions need the same tools: HIP,
hipBLAS, hipBLASLt, rocBLAS, rocWMMA, and hipCUB.

`make rocm` is an alias of `make strix-halo` and offloads for `gfx1151`
unless `ROCM_ARCH` is set:

```sh
ROCM_ARCH=gfx942 ./bootstrap.sh
```

Launchers pass `--rocm`. Some 128 GB Strix Halo machines expose only about
62 GB to the GPU. The upstream guide's GTT/TTM kernel parameters are
host-specific; read that guide before changing boot options. Confirm the
pool with `rocminfo` before downloading a 70 GiB resident model.

## Weight integrity

On the DS4 path, `serve-qwen.sh`, `serve-glm.sh` and `agent-qwen.sh` share
one check in `ops/gate.sh`. On Linux that is also `serve.sh` and
`./local-code`. On macOS those two commands use oMLX unless
`FREEHOLD_ENGINE=ds4`. Each DS4 launcher checks its default GGUF against
the `lfs.sha256` in `benchmarks/qwen-model.json` or `benchmarks/model.json`
before it starts `ds4-server` or `ds4-agent`. A missing file or a digest
mismatch stops the launch with a nonzero exit. The launchers pass
`--no-delete`, so a corrupt file stays in place for inspection.
`./bootstrap.sh --with-qwen` and `--with-glm` behave differently: a mismatch
deletes the file and its sidecar, and the next run downloads it again.
`ops/omlx-setup.sh` checks every pinned oMLX file size and SHA-256 in
`benchmarks/omlx-model.json`.

A passing check writes `ds4/gguf/<file>.gguf.sha256.verified`, a JSON record
of the digest, file size, and mtime. A start whose size and mtime still match
the sidecar, with the expected digest, skips hashing. A missing or stale
sidecar forces a full SHA-256 of the file, which takes a while on a
100 GB weight. The download writes the sidecar, so the first start after a
completed `bootstrap.sh` takes the fast path.

The gate is skipped for `-h`, `--help`, and `--version`. It is also skipped
when `-m` or `--model` names a different file; the launcher prints a note to
stderr. A symlink or alias to the default GGUF stays gated.

To verify by hand:

```sh
python3 ops/verify_weight.py ds4/gguf/Qwen3.8-Flash-Next-Q4.gguf \
    --sha256 <lfs.sha256 from benchmarks/qwen-model.json> --no-delete
```

Exit 0 means verified, 1 a mismatch, 2 a missing file or bad argument.
Without `--no-delete` a mismatch removes the file. `--size <bytes>` adds a
size check.

## What this setup leaves alone

`reports/M2 Ultra local serving.md` describes a later plan: Unsloth's
Qwen4 GGUF on llama.cpp, inside the 96 GiB fence. The scripts in this
repository do not build or launch llama.cpp. Bootstrap rebuilds the DS4
commit the Qwen3.8 and GLM launchers were measured with. On macOS the
default server is the pinned oMLX build, not that llama.cpp plan.

The repository-pilot trees under `benchmarks/repo-eval/repos/` are not in
git. Their commits are in `benchmarks/repo-eval/tasks.json`.

## Qwen4 on an NVIDIA GPU

This is the recommended NVIDIA stack: Qwen4-35B-A3B on QEngine 2.7.1.
The engine image, checkpoint, drafter, and card profiles are pinned in
`benchmarks/qengine-qwen4.json`. `qwen4-3090ti/serve.sh` still clones
club-3090 at the commit in `qwen4-3090ti/lib.sh` for the gateway and the pi
setup patch. Nothing from that checkout is vendored here. The script needs
Docker with the NVIDIA Container Toolkit, git, python3, and room for about
46 GB of weights, a 0.8 GB drafter, a 100 GB disk cache, and the engine
image. Re-runs skip a download whose files already match the pin.
`pi-local.sh` drives the result and `agent-bench.sh` benchmarks it; each
prints usage with `--help`.

The checkout, weights, drafter, and disk cache live under
`$FREEHOLD_QWEN4_HOME` (default `~/.local/share/freehold/qwen4-3090ti`),
never inside this repository. The checkout is pinned to one upstream commit.
If it is at another commit and has local changes, the scripts refuse to
continue; commit or stash them, or point `FREEHOLD_QWEN4_HOME` elsewhere.
`patches/pi-setup-qwen4.patch` is applied once. It gives pi-setup the
model's thinking-level map, because the Qwen4 chat template accepts only
`xhigh`, `high`, `low` and `off`.

The scripts create `.venv` in the repository from `requirements.txt`, which
installs `huggingface_hub` and `PyYAML`.

The engine listens on `127.0.0.1:8232` and the gateway on `127.0.0.1:4000`.
The served model id is `qwen4-35b-a3b`. Vision input is off. Context is
262144, with `--disk-cache` on a 100 GB cache. `QE_EXTRA_ARGS` overrides
those engine arguments.

The launcher picks a card profile from the GPU name. Profiles are matched
in `benchmarks/qengine-qwen4.json` order, most specific first; `RTX 3090 Ti`
is checked before bare `3090` so Ti hosts keep their profile.
`FREEHOLD_QWEN4_PROFILE` selects one explicitly by name. The RTX 3090 Ti and
RTX 3090 profiles use 4 slots, a 16 GB KV archive, an 8 GB prefix cache,
prompt lookup off, a 32 GB host reserve, and reasoning effort `high`. The RTX
5090 Laptop profile uses 2 slots, an 8 GB KV archive, no prefix cache, a 10 GB
host reserve, a 40 GB container memory limit, and reasoning effort `low`. The
RTX 5080 profile fits the sub-18 GiB small-VRAM path QEngine takes on its own:
experts that miss the card stay host-backed, 2 slots, an 8 GB KV archive, the
DFlash2 drafter off (`FLASH_DFLASH=0`, MTP drafting only) to leave the card
room for the expert cache, a 1024 MB expert-cache margin, a 32 GB host reserve,
and reasoning effort `high`. The RTX 3060 profile matches thor's running
small-VRAM configuration: 1 slot, a 4 GB KV archive, prompt lookup and the
DFlash2 drafter both off, a 1024 MB expert-cache margin, a 10 GB host reserve,
and reasoning effort `low`. Any of those values can be overridden in the
environment. An unknown GPU name uses the RTX 3090 Ti profile.

`REASONING_EFFORT` accepts `low`, `high`, and `xhigh`. QEngine maps `medium`
onto `high`. The agent settings keep pi thinking at `low`, which budgets
8192 tokens, and the reply cap is 32768. `agent-bench.sh` runs the bench
with thinking off, then on at `low`, and writes
`qwen4-3090ti/logs/agent-bench.log`. The earlier RTX 3090 Ti throughput
numbers are in `reports/Qwen4 RTX 3090 Ti QEngine serving.md`.

## Tests

`make test` runs the test suite. It needs `uv`, and no GPU, weights or
network beyond installing `requirements.txt`.
