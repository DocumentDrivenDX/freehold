# oMLX serving NemoChonk Nano and Qwen4 together on an M5 Max, 31 December 2026

Measured on the same Apple M5 Max (128 GiB) with oMLX 0.8.9, after the owner made
NemoChonk-Nano-95B-A7B-Preview-oQ4e-mtp the macOS default model and kept
Qwen4-35B-A3B-oQ4e-mtp selectable. These are hand-run checks on one machine,
without raw result files in this repository.

## Decision

NemoChonk is the default for `local-code`, `serve.sh`, and the generated pi and
opencode configs. The choice is the owner's. The measurements do not make it the
better model: Qwen4 decodes faster (142 against about 80 to 88 tok/s) and is
smaller (37.6 against 60 GiB footprint at 32K), and both solve the same 1 of 3
repository tasks (`NemoChonk Nano vs Qwen4 on M5 Max.md`). That result was not
re-run.

## Setup that worked

- One oMLX server on `127.0.0.1:18080` serves both models from a directory of
  symlinks and swaps to the model each request names; `single_model_mode` is off
  and `idle_timeout_seconds` is 300.
- Memory guard: custom ceiling 96 GB. At 80 GB, NemoChonk (weights about 57 GB,
  footprint about 75 GB on a 75K-token prefill) hit hard-pressure aborts. The
  default macOS GPU wired cap is about 96 GB; more needs
  `sudo sysctl iogpu.wired_limit_mb`.
- Per model: MTP on, adaptive depth 3, context 262144, max tokens 32768.
- Started at login by the launchd agent from `ops/omlx-service.sh`.

## Results

- Two simultaneous sessions of about 230K tokens on NemoChonk both completed, in
  121 s and 243 s. Prefill is serialized, at about 1,900 tok/s. Peak footprint
  was about 76 GB with no memory-guard events at the 96 GB ceiling.
- Swapping Qwen4, then NemoChonk, then Qwen4 worked with both models served.
- A single short decode on NemoChonk ran at about 88 tok/s with MTP.
- The earlier report found three 256K streams on NemoChonk reach 79 GiB and slow
  badly, so two concurrent sessions is the practical limit.

## Not shown

One run of each check, no repeated trials, and no new repository-task attempts.
