#!/usr/bin/env python3
import json
import os
import shlex
import sys
from pathlib import Path

PIN = json.loads((Path(__file__).resolve().parents[1] / "benchmarks" / "qengine-qwen4.json").read_text())
KEYS = {
    "reasoning_effort": "REASONING_EFFORT",
    "flash_max_seqs": "FLASH_MAX_SEQS",
    "flash_kv_archive_gb": "FLASH_KV_ARCHIVE_GB",
    "flash_prefix_gb": "FLASH_PREFIX_GB",
    "flash_lookup": "FLASH_LOOKUP",
    "flash_dflash": "FLASH_DFLASH",
    "flash_ngram_pin": "FLASH_NGRAM_PIN",
    "flash_ec_margin_mb": "FLASH_EC_MARGIN_MB",
    "flash_vram_low_mb": "FLASH_VRAM_LOW_MB",
    "flash_vram_target_mb": "FLASH_VRAM_TARGET_MB",
    "qe_host_reserve_gb": "QE_HOST_RESERVE_GB",
    "qe_mem_margin_gb": "QE_MEM_MARGIN_GB",
    "qe_load_drop": "QE_LOAD_DROP",
}


def choose(gpu_name):
    requested = os.environ.get("FREEHOLD_QWEN4_PROFILE")
    if requested:
        if requested not in PIN["profiles"]:
            raise SystemExit(f"unknown FREEHOLD_QWEN4_PROFILE {requested}")
        return requested
    for name, profile in PIN["profiles"].items():
        if profile["match"] in gpu_name:
            return name
    return "rtx-3090-ti"


def main():
    gpu_name = sys.argv[1] if len(sys.argv) > 1 else ""
    name = choose(gpu_name)
    profile = PIN["profiles"][name]
    print("FREEHOLD_QWEN4_PROFILE=" + shlex.quote(name))
    for key, env_name in KEYS.items():
        if key in profile and env_name not in os.environ:
            print(env_name + "=" + shlex.quote(str(profile[key])))
    if "QE_EXTRA_ARGS" not in os.environ:
        print("QE_EXTRA_ARGS=" + shlex.quote(PIN["server"]["extra_args"]))
    if "VISION" not in os.environ:
        print("VISION=0")


if __name__ == "__main__":
    main()
