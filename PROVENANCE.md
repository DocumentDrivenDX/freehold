# Provenance of recorded output

The logs and JSON result records under `benchmarks/`, and everything under
`logs/` and `qwen4-3090ti/logs/`, are recorded output. They are kept
byte-for-byte as they were written, and some are hashed by pins or
cross-checked by the tests, so they are not edited after the fact.

They contain the original machine's absolute paths, host names and network
names. Those values are provenance for where and how each run happened. They
are not setup instructions and do not describe your machine.

`benchmarks/repo-eval/finalize.py` is a one-shot historical script that
finished one evaluation run. It embeds that run's paths and text and is kept
only as a record; do not re-run it.

Current settings live in the scripts and in `SETUP.md`. Host names, tailnet
addresses and the remote gateway are configured per machine, the gateway
through the `FREEHOLD_GATEWAY_*` environment variables described in
`README.md`.
