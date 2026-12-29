---
ddx:
  id: product-vision
  authoring:
    home: repo
---

# Product Vision

## Mission Statement

Let an operator serve an open-weight coding model on a machine they run, with the weights kept on that machine and the server reachable only from localhost.

## Positioning

For an operator who wants a private, repeatable local coding-model server on a Mac or a Linux GPU host,
Freehold is a set of serving scripts that builds a pinned inference engine, verifies the weights and launches one model.
Unlike a hosted API or a hand-built engine checkout, Freehold keeps the weights and prompts on the operator's own machine and pins every input it depends on.

## Vision

A new machine reaches a working, verified local model server from a fresh clone and a few commands. The same scripts run on Metal, CUDA and ROCm hosts. A corrupted or substituted weight file never starts.

**North Star**: from a fresh clone, one operator serves a verified open-weight coding model on localhost and points an agent client at it.

## User Experience

The operator clones the repository and installs the stack for that host: `./bootstrap.sh --with-omlx` on macOS, `./serve-qwen4.sh` on an NVIDIA host, and `./bootstrap.sh --with-qwen` for the Linux DS4 path. They wait for the pinned engine and weights to pass their checks, start the server, then launch a coding agent against any repository with `local-code` on the Mac and DS4 paths, or with `qwen4-3090ti/pi-local.sh` on the NVIDIA Qwen4 path. If a required weight file is missing or altered the launcher refuses to start. Clients on other machines reach the server only through a forward the operator configures on that machine.

## Target Market

| Attribute | Description |
|-----------|-------------|
| Who | An operator running an open-weight coding model on their own Mac or Linux GPU host |
| Pain | Hosted models send code off the machine; hand-built engines drift and cannot be reproduced on a second host |
| Current Solution | Ad hoc engine checkouts, unverified weight downloads and per-machine notes |
| Why They Switch | Pinned, tested, verified setup that is the same on every host |

## Key Value Propositions

| Value Proposition | Customer Benefit |
|-------------------|------------------|
| Pinned engine commit plus patch | The same build on every machine |
| SHA-256 gate at download and at serve time | A bad weight file never serves requests |
| Localhost-only server | No public or multi-tenant exposure by default |
| Backend chosen from the host | One setup for Metal, CUDA and ROCm |
| Recorded benchmark and repository-pilot evidence | The default model choice can be checked |

## Success Definition

These goals guide learning and priorities; they imply no delivery gate.

| Metric | Target |
|--------|--------|
| Fresh-clone bootstrap | Reaches a built engine and verified weight on a supported host without manual edits |
| Weight integrity | No start from a missing or mismatched weight file |
| Evidence | Every default and every number in the docs traces to a recorded run |

## Why Now

Open-weight coding models now run usefully on a single workstation, and the matched repository pilot recorded in `benchmarks/repo-eval/` shows a local model completing real repository tasks. The setup needs governing artifacts so those decisions stay stable as hosts and models change.
