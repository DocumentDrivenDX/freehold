#!/usr/bin/env python3
"""Write the oMLX and pi configuration for the pinned Qwen4 build."""
import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PIN = json.loads((ROOT / "benchmarks" / "omlx-model.json").read_text())


def model_settings(base):
    path = Path(base) / "model_settings.json"
    document = json.loads(path.read_text()) if path.exists() else {"version": 4, "models": {}}
    settings = dict(PIN["model_settings"])
    if os.environ.get("FREEHOLD_OMLX_MTP") == "off":
        settings["mtp_enabled"] = False
    document.setdefault("models", {})[PIN["model"]["served_id"]] = settings
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2) + "\n")


def pi_settings(agent):
    return {
        "defaultThinkingLevel": agent["thinking"],
        "compaction": {
            "enabled": True,
            "reserveTokens": agent["compaction_reserve_tokens"],
            "keepRecentTokens": agent["compaction_keep_recent_tokens"],
        },
        "httpIdleTimeoutMs": agent["http_idle_timeout_ms"],
    }


def pi_agent_dir(target):
    server = PIN["server"]
    agent = PIN["agent"]
    model_id = PIN["model"]["served_id"]
    models = {
        "providers": {
            "omlx": {
                "baseUrl": f"http://{server['host']}:{server['port']}/v1",
                "api": "openai-completions",
                "apiKey": os.environ.get("FREEHOLD_OMLX_API_KEY", server["api_key"]),
                "compat": {
                    "supportsStore": False,
                    "supportsDeveloperRole": False,
                    "supportsReasoningEffort": True,
                    "supportsUsageInStreaming": True,
                    "maxTokensField": "max_tokens",
                    "supportsStrictMode": False,
                },
                "models": [
                    {
                        "id": model_id,
                        "name": "Qwen4-35B-A3B oQ4e MTP (oMLX)",
                        "reasoning": True,
                        "input": ["text"],
                        "thinkingLevelMap": {
                            "minimal": "low", "low": "low", "medium": "high",
                            "high": "high", "xhigh": "xhigh",
                        },
                        "contextWindow": agent["context_window"],
                        "maxTokens": agent["max_tokens"],
                        "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0},
                    }
                ],
            }
        }
    }
    settings = pi_settings(agent)
    settings.update(defaultProvider="omlx", defaultModel=model_id)
    target = Path(target)
    target.mkdir(parents=True, exist_ok=True)
    (target / "models.json").write_text(json.dumps(models, indent=2) + "\n")
    (target / "settings.json").write_text(json.dumps(settings, indent=2) + "\n")


def verify(directory):
    directory = Path(directory)
    bad = []
    for name, meta in PIN["model"]["files"].items():
        path = directory / name
        if not path.is_file() or path.stat().st_size != meta["size"]:
            bad.append(name)
            continue
        if meta["sha256"]:
            digest = hashlib.sha256()
            with path.open("rb") as handle:
                for chunk in iter(lambda: handle.read(1 << 24), b""):
                    digest.update(chunk)
            if digest.hexdigest() != meta["sha256"]:
                bad.append(name)
    if bad:
        print("omlx-config: failed verification: " + ", ".join(bad), file=sys.stderr)
        return 1
    print(f"omlx-config: {len(PIN['model']['files'])} files match {PIN['model']['revision']}")
    return 0


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="action", required=True)
    sub.add_parser("model-settings").add_argument("base")
    sub.add_parser("pi-agent-dir").add_argument("target")
    sub.add_parser("verify").add_argument("directory")
    args = ap.parse_args()
    if args.action == "model-settings":
        model_settings(args.base)
    elif args.action == "pi-agent-dir":
        pi_agent_dir(args.target)
    else:
        return verify(args.directory)
    return 0


if __name__ == "__main__":
    sys.exit(main())
