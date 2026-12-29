# Qwen4 on NVIDIA with QEngine 2.7.1

On 29 December 2026, two working NVIDIA hosts were serving Qwen4-35B-A3B
through QEngine 2.7.1. This note records that stack. It is a capture of the
running servers, not a new throughput measurement. The earlier RTX 3090 Ti
throughput run remains in `reports/Qwen4 RTX 3090 Ti QEngine serving.md`.

## Shared stack

- Engine: QEngine 2.7.1, image
  `ghcr.io/bpx03/qengine@sha256:7023e1f96b50160f98aefdea8eb10ea19d5c52afef5d1b2f2652ca25cf37c16b`
  (`ghcr.io/bpx03/qengine:2.7.1`). The container reports version 2.7.1 and
  was healthy on both hosts.
- Checkpoint: `bpx03/Qwen4-35B-A3B-KF4-DenseINT8-QEngine` at revision
  `93d42a4a509a2ef71987ef459be52c59ba9e51c9`. The served directory holds 97
  files and 46,150,169,849 bytes. `qengine-assets` is not part of the served
  directory. `config.json` SHA-256 is
  `f837ec8ac1a5b5d09e485027c6a5f4f075d547d62e87360f5b9e717a6cbf6711`.
- Drafter: `RadixArk/Qwen4-35B-A3B-Dflash2` at revision
  `cb9d9b21871526620506c9a6fb4d3f5ffff1bdc7`. `model.safetensors` is
  790,326,352 bytes, SHA-256
  `50dd263ecee4e8e8ec26c1a7c3d3b9630450305483c35cad2f4b60cb7ad3dc9d`.
- Served model id `qwen4-35b-a3b`, context 262144, vision off.
- Engine arguments include `--max-ctx 262144 --disk-cache /kv-cache --disk-cache-gb 100`.
- Gateway: LiteLLM `ghcr.io/berriai/litellm:v1.100.3`.
- club-3090 checkout commit `597045d768d12486cd30bf63d94b0c8ca07dde1e`,
  slug `qengine/qwen4-35b-a3b-single`.
- The pin used by the launcher is `benchmarks/qengine-qwen4.json`.
- On both hosts, all 97 checkpoint files and the three drafter files matched
  that pin by size and SHA-256.

## Card profiles

| Setting | RTX 3090 Ti | RTX 5090 Laptop GPU |
| --- | ---: | ---: |
| Card memory | 24564 MiB | 24463 MiB |
| Driver | 620.85.02 | 620.85.02 |
| Power limit at capture | 225 W | not reported |
| Slots | 4 | 2 |
| KV archive | 16 GB | 8 GB |
| Prefix cache | 8 GB | 0 |
| Prompt lookup | off | engine default |
| Host reserve | 32 GB | 10 GB |
| Memory margin | 8 GB | 10 GB |
| Reasoning effort | high | low |
| Engine bind | `127.0.0.1:8232` | `127.0.0.1:8232` |
| Gateway bind at capture | all interfaces, port 4000 | `127.0.0.1:4000` |

The RTX 3090 Ti host also published the engine on the Docker bridge address
so the gateway container could reach it. The launcher publishes both the
engine and the gateway on `127.0.0.1`.

## What this capture does not include

No new decode, prefill, or agent-task measurement was taken. The servers
were left running.
