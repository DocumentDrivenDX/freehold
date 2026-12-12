#!/usr/bin/env python3
"""Install the single-model oMLX LaunchAgent for the logged-in user."""

import argparse
import json
import os
from pathlib import Path
import plistlib
import secrets
import shutil
import subprocess

LABEL = "org.freehold.qwen4-backend"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path, help="installed oMLX model directory")
    parser.add_argument("--port", type=int, default=18442)
    parser.add_argument("--memory-ceiling", type=int, default=64, help="oMLX process memory ceiling in GB")
    parser.add_argument("--trust-model-code", action="store_true",
                        help="allow Python code bundled with this specific local checkpoint")
    args = parser.parse_args()
    model = args.model.expanduser().absolute()
    omlx = shutil.which("omlx")
    if not omlx or not (model / "config.json").is_file():
        parser.error("oMLX and an installed model directory are required")
    if not 1024 <= args.port <= 65535 or args.memory_ceiling < 1:
        parser.error("invalid port or memory ceiling")
    os.umask(0o077)
    base = Path.home() / ".local/share/freehold-qwen4-backend"
    plist = Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist"
    if base.exists() or plist.exists():
        parser.error(f"installation already exists at {base} or {plist}")

    models = base / "models"
    models.mkdir(parents=True)
    (models / model.name).symlink_to(model, target_is_directory=True)
    key = secrets.token_hex(32)
    (base / "backend.key").write_text(key + "\n")
    (base / "settings.json").write_text(json.dumps({
        "auth": {"api_key": key, "secret_key": secrets.token_hex(32)},
        "idle_timeout": {"idle_timeout_seconds": 300},
    }))
    if args.trust_model_code:
        (base / "model_settings.json").write_text(json.dumps({
            "version": 3,
            "models": {model.name: {"trust_remote_code": True}},
        }))
    command = [
        omlx, "serve", "--headless", "--base-path", str(base),
        "--model-dir", str(models), "--host", "127.0.0.1", "--port", str(args.port),
        "--max-concurrent-requests", "1", "--memory-guard-gb", str(args.memory_ceiling),
        "--paged-ssd-cache-dir", str(base / "cache"),
        "--paged-ssd-cache-max-size", "10GB", "--sse-keepalive-mode", "off",
        "--log-level", "warning",
    ]
    plist.parent.mkdir(parents=True, exist_ok=True)
    with plist.open("wb") as f:
        plistlib.dump({
            "Label": LABEL,
            "ProgramArguments": command,
            "RunAtLoad": True,
            "KeepAlive": True,
            "ThrottleInterval": 20,
            "Umask": 0o077,
            "StandardOutPath": str(base / "stdout.log"),
            "StandardErrorPath": str(base / "stderr.log"),
        }, f)
    subprocess.run(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(plist)], check=True)


if __name__ == "__main__":
    main()
