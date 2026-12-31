#!/usr/bin/env python3
"""Write the oMLX and pi configuration for the pinned macOS models."""
import argparse
import hashlib
import json
import os
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PIN = json.loads((ROOT / "benchmarks" / "omlx-model.json").read_text())


def catalog():
    pins = [PIN] + [json.loads((ROOT / name).read_text()) for name in PIN.get("other_models", [])]
    models = []
    for pin in pins:
        model = pin["model"]
        settings = dict(pin["model_settings"])
        if os.environ.get("FREEHOLD_OMLX_MTP") == "off":
            settings["mtp_enabled"] = False
        models.append({"id": model["served_id"], "label": model["label"], "settings": settings, "pin": pin})
    default = PIN.get("default_served_id", PIN["model"]["served_id"])
    models.sort(key=lambda entry: entry["id"] != default)
    return models


def load_json(path, fallback):
    return json.loads(path.read_text()) if path.exists() else fallback


def backup(path):
    if path.exists():
        shutil.copy2(path, path.with_name(f"{path.name}.bak-{int(time.time())}"))


def model_settings(base):
    path = Path(base) / "model_settings.json"
    document = load_json(path, {"version": 4, "models": {}})
    models = document.setdefault("models", {})
    before = json.dumps(document, sort_keys=True)
    for entry in catalog():
        models[entry["id"]] = {**models.get(entry["id"], {}), **entry["settings"]}
    changed = json.dumps(document, sort_keys=True) != before
    if changed:
        backup(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(document, indent=2) + "\n")
    return changed


def service_settings(base):
    path = Path(base) / "settings.json"
    document = load_json(path, {"version": "1.0"})
    before = json.dumps(document, sort_keys=True)
    server = PIN["server"]
    document.setdefault("model", {})["single_model_mode"] = False
    memory = document.setdefault("memory", {})
    memory["prefill_memory_guard"] = True
    memory["memory_guard_tier"] = "custom"
    memory["memory_guard_custom_ceiling_gb"] = float(server["memory_guard_gb"])
    document.setdefault("idle_timeout", {})["idle_timeout_seconds"] = server["idle_timeout_seconds"]
    changed = json.dumps(document, sort_keys=True) != before
    if changed:
        backup(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(document, indent=2) + "\n")
    return model_settings(base) or changed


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
    model_id = catalog()[0]["id"]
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
                        "id": entry["id"],
                        "name": entry["label"],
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
                    for entry in catalog()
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


def verify(directory, served_id):
    model = next(entry["pin"]["model"] for entry in catalog() if entry["id"] == served_id)
    directory = Path(directory)
    bad = []
    for name, meta in model["files"].items():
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
    print(f"omlx-config: {len(model['files'])} files match {model['revision']}")
    return 0


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="action", required=True)
    sub.add_parser("model-settings").add_argument("base")
    sub.add_parser("service-settings").add_argument("base")
    sub.add_parser("ids")
    sub.add_parser("pi-agent-dir").add_argument("target")
    verify_parser = sub.add_parser("verify")
    verify_parser.add_argument("directory")
    verify_parser.add_argument("--model", default=PIN["model"]["served_id"])
    args = ap.parse_args()
    if args.action == "model-settings":
        model_settings(args.base)
    elif args.action == "service-settings":
        print("changed" if service_settings(args.base) else "unchanged")
    elif args.action == "ids":
        print("\n".join(entry["id"] for entry in catalog()))
    elif args.action == "pi-agent-dir":
        pi_agent_dir(args.target)
    else:
        return verify(args.directory, args.model)
    return 0


if __name__ == "__main__":
    sys.exit(main())
