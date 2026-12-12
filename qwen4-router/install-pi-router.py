#!/usr/bin/env python3
"""Install or restore the Qwen4 router defaults in a Pi agent profile."""

import argparse
import ipaddress
import json
import os
from pathlib import Path
import shlex
import shutil
import stat
import tempfile
from urllib.parse import urlsplit

PROVIDER = "freehold-router"
MODEL = "qwen4-35b-a3b"
FILES = ("models.json", "settings.json", "extensions/freehold-router.ts", "freehold-router.key")


def load_json(path):
    return json.loads(path.read_text()) if path.exists() else {}


def json_bytes(payload):
    return (json.dumps(payload, indent=2) + "\n").encode()


def replace(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temporary = Path(f.name)
        try:
            f.write(data)
            f.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def restore(profile, backup, names):
    for name in names:
        previous = backup / name
        target = profile / name
        if previous.is_file():
            replace(target, previous.read_bytes())
        else:
            target.unlink(missing_ok=True)


def install(profile, url, key_file):
    endpoint = urlsplit(url)
    if (endpoint.scheme != "http" or endpoint.path != "/v1" or endpoint.query
            or endpoint.fragment or endpoint.username or not endpoint.port
            or ipaddress.ip_address(endpoint.hostname) not in ipaddress.ip_network("100.64.0.0/10")):
        raise ValueError("use an explicit HTTP Tailscale IPv4 address, port, and /v1")
    mode = key_file.stat()
    if not stat.S_ISREG(mode.st_mode) or mode.st_mode & 0o077 or mode.st_uid != os.getuid():
        raise ValueError("the source key must be an owner-only file owned by the current user")
    key = key_file.read_bytes().strip()
    if not key or any(byte <= 32 or byte >= 127 for byte in key):
        raise ValueError("invalid router key file")

    models = load_json(profile / "models.json")
    models.setdefault("providers", {})[PROVIDER] = {
        "baseUrl": url,
        "api": "openai-completions",
        "apiKey": "!cat -- " + shlex.quote(str(profile / "freehold-router.key")),
        "models": [{
            "id": MODEL, "name": "Qwen4 router", "reasoning": True,
            "contextWindow": 32768, "maxTokens": 4096,
            "compat": {
                "supportsDeveloperRole": False,
                "thinkingFormat": "qwen-chat-template",
                "maxTokensField": "max_tokens",
            },
        }],
    }
    settings = load_json(profile / "settings.json")
    settings.update(defaultProvider=PROVIDER, defaultModel=MODEL)
    extension = Path(__file__).with_name("pi-affinity.ts").read_bytes()
    new = dict(zip(FILES, (json_bytes(models), json_bytes(settings), extension, key + b"\n")))
    changed = [name for name, data in new.items()
               if not (profile / name).is_file() or (profile / name).read_bytes() != data]
    if not changed:
        print("Pi router defaults are already installed.")
        return

    backups = profile / "router-backups"
    backups.mkdir(parents=True, exist_ok=True)
    backup = Path(tempfile.mkdtemp(prefix="before-router-", dir=backups))
    for name in changed:
        if (profile / name).is_file():
            previous = backup / name
            previous.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(profile / name, previous)
    (backup / "changed.json").write_bytes(json_bytes(changed))
    applied = []
    try:
        for name in reversed(changed):
            replace(profile / name, new[name])
            applied.append(name)
    except OSError:
        restore(profile, backup, applied)
        raise
    print(f"Pi router defaults installed. Rollback snapshot {backup}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent-dir", type=Path, default=Path(
        os.environ.get("PI_CODING_AGENT_DIR") or Path.home() / ".pi/agent"))
    actions = parser.add_subparsers(dest="action", required=True)
    configure = actions.add_parser("install")
    configure.add_argument("url")
    configure.add_argument("key_file", type=Path)
    rollback = actions.add_parser("rollback")
    rollback.add_argument("backup", type=Path)
    args = parser.parse_args()

    os.umask(0o077)
    profile = args.agent_dir.expanduser().resolve()
    if args.action == "install":
        if shutil.which("pi") is None:
            parser.error("Pi is not installed")
        install(profile, args.url, args.key_file.expanduser())
    else:
        backup = args.backup.expanduser().resolve()
        if backup.parent != profile / "router-backups":
            parser.error("select a rollback snapshot from this Pi profile")
        names = load_json(backup / "changed.json")
        if not isinstance(names, list) or not all(name in FILES for name in names):
            parser.error("invalid rollback snapshot")
        restore(profile, backup, names)
        print("Restored the Pi profile from the selected snapshot.")


if __name__ == "__main__":
    main()
