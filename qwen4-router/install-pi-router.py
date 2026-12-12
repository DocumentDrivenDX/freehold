#!/usr/bin/env python3
"""Configure or restore the Freehold router in a Pi agent profile."""

import argparse
import hashlib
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
QWEN4_CONTEXT = 114688
QWEN4_OUTPUT = 8192
KEY_NAME = "freehold-router.key"
FILES = ("models.json", "settings.json", "extensions/freehold-router.ts", KEY_NAME)


def local_state(profile, *, check=True):
    profile_id = hashlib.sha256(os.fsencode(profile)).hexdigest()[:16]
    state = (Path.home() / ".local/state/freehold-pi-router" / profile_id).resolve()
    if check and (state.is_relative_to(profile) or any((parent / ".git").exists() for parent in [state, *state.parents])):
        raise ValueError("Pi router local state must be outside the profile and Git worktrees")
    return state


def profile_file(profile, state, name):
    return (state if name == KEY_NAME else profile) / name


def load_json(path):
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text())
    except json.JSONDecodeError as error:
        raise ValueError(f"invalid JSON in {path.name}: {error.msg}") from error


def json_bytes(payload):
    return (json.dumps(payload, indent=2) + "\n").encode()


def replace(path, data, mode=0o600):
    # An existing link remains the same directory entry. Write atomically
    # next to its target so dotfile layouts keep their original topology.
    target = path.resolve() if path.is_symlink() else path
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as f:
        temporary = Path(f.name)
        try:
            f.write(data)
            os.fchmod(f.fileno(), mode)
            f.close()
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)


def describe(path):
    link = os.readlink(path) if path.is_symlink() else None
    if not path.exists():
        if link is not None:
            raise ValueError(f"refusing a dangling symlink at {path}")
        return {"present": False}
    if not path.is_file():
        raise ValueError(f"expected a regular file at {path}")
    return {
        "present": True, "link": link, "mode": stat.S_IMODE(path.stat().st_mode),
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }


def read_router_key(key_file):
    mode = key_file.stat()
    if not stat.S_ISREG(mode.st_mode) or mode.st_mode & 0o077 or mode.st_uid != os.getuid():
        raise ValueError("the source key must be an owner-only file owned by the current user")
    key = key_file.read_bytes().strip()
    if not key or any(byte <= 32 or byte >= 127 for byte in key):
        raise ValueError("invalid router key file")
    return key


def restore(profile, state, backup, *, legacy_missing_was_absent=False):
    manifest = load_json(backup / "manifest.json")
    if not manifest:
        names = load_json(backup / "changed.json")
        if not isinstance(names, list) or not all(name in FILES for name in names):
            raise ValueError("invalid rollback snapshot")
        if not legacy_missing_was_absent and any(not (backup / name).is_file() for name in names):
            raise ValueError("legacy snapshot has missing entries; verify they were absent before using --legacy-missing-was-absent")
        for name in names:
            previous = backup / name
            target = profile_file(profile, state, name)
            if previous.is_file():
                replace(target, previous.read_bytes(), stat.S_IMODE(target.stat().st_mode) if target.exists() else 0o600)
            elif target.is_symlink():
                raise ValueError(f"refusing to remove a symlink for ambiguous legacy entry {name}")
            else:
                target.unlink(missing_ok=True)
        return

    entries = manifest.get("files")
    if manifest.get("version") != 1 or not isinstance(entries, dict) or not all(name in FILES for name in entries):
        raise ValueError("invalid rollback manifest")
    contents = {}
    for name, entry in entries.items():
        target = profile_file(profile, state, name)
        if describe(target) != entry["after"]:
            raise ValueError(f"{name} changed since installation; restore your newer edits separately")
        before = entry["before"]
        if before["present"]:
            previous = backup / name
            if not previous.is_file():
                raise ValueError(f"rollback snapshot is missing {name}")
            data = previous.read_bytes()
            if hashlib.sha256(data).hexdigest() != before["sha256"]:
                raise ValueError(f"rollback snapshot has a damaged {name}")
            contents[name] = data

    for name, entry in entries.items():
        target = profile_file(profile, state, name)
        before = entry["before"]
        if before["present"]:
            replace(target, contents[name], before["mode"])
        else:
            target.unlink()
    if manifest.get("created_extensions"):
        try:
            (profile / "extensions").rmdir()
        except OSError:
            pass


def install(profile, url, key_file):
    endpoint = urlsplit(url)
    if (endpoint.scheme != "http" or endpoint.path != "/v1" or endpoint.query
            or endpoint.fragment or endpoint.username or not endpoint.port
            or ipaddress.ip_address(endpoint.hostname) not in ipaddress.ip_network("100.64.0.0/10")):
        raise ValueError("use an explicit HTTP Tailscale IPv4 address, port, and /v1")
    key = read_router_key(key_file)
    state = local_state(profile)
    models = load_json(profile / "models.json")
    provider = models.setdefault("providers", {}).setdefault(PROVIDER, {})
    provider.update(baseUrl=url, api="openai-completions",
                    apiKey="!cat -- " + shlex.quote(str(state / KEY_NAME)))
    catalog = provider.setdefault("models", [])
    entry = next((item for item in catalog if item.get("id") == MODEL), None)
    if entry is None:
        entry = {
            "id": MODEL, "name": "Qwen4 router", "reasoning": True,
            "compat": {
                "supportsDeveloperRole": False,
                "thinkingFormat": "qwen-chat-template",
                "maxTokensField": "max_tokens",
            },
        }
        catalog.append(entry)
    entry.update(contextWindow=QWEN4_CONTEXT, maxTokens=QWEN4_OUTPUT)
    settings = load_json(profile / "settings.json")
    settings.update(defaultProvider=PROVIDER, defaultModel=MODEL)
    extension = Path(__file__).with_name("pi-affinity.ts").read_bytes()
    new = dict(zip(FILES, (json_bytes(models), json_bytes(settings), extension, key + b"\n")))
    backup = save_changes(profile, state, new)
    if backup:
        print(f"Pi router defaults installed. Rollback snapshot {backup}")
    else:
        print("Pi router defaults are already installed.")


def update_qwen4_limits(profile):
    models = load_json(profile / "models.json")
    provider = models.get("providers", {}).get(PROVIDER, {})
    catalog = provider.get("models", [])
    entry = next((item for item in catalog if item.get("id") == MODEL), None)
    if entry is None:
        raise ValueError("expected an existing Qwen4 router model")
    entry.update(contextWindow=QWEN4_CONTEXT, maxTokens=QWEN4_OUTPUT)
    backup = save_changes(profile, local_state(profile), {"models.json": json_bytes(models)})
    print(f"Qwen4 context={QWEN4_CONTEXT} output={QWEN4_OUTPUT}")
    if backup:
        print(f"Rollback snapshot {backup}")


def add_model(profile, model, name, context_window, max_tokens, thinking_format):
    if not model or model == MODEL or model.strip() != model:
        raise ValueError("expected a distinct router model handle")
    if context_window < 2 or max_tokens < 1 or max_tokens >= context_window:
        raise ValueError("output cap must fit inside the model context window")
    settings = load_json(profile / "settings.json")
    if (settings.get("defaultProvider"), settings.get("defaultModel")) != (PROVIDER, MODEL):
        raise ValueError("expected an existing Qwen4 router default")
    models = load_json(profile / "models.json")
    provider = models.get("providers", {}).get(PROVIDER, {})
    catalog = provider.get("models")
    if not isinstance(catalog, list) or not any(model.get("id") == MODEL for model in catalog):
        raise ValueError("expected an existing Qwen4 router provider")
    entry = {
        "id": model, "name": name, "reasoning": bool(thinking_format),
        "contextWindow": context_window, "maxTokens": max_tokens,
        "compat": {
            "supportsDeveloperRole": False,
            "maxTokensField": "max_tokens",
        },
    }
    if thinking_format:
        entry["compat"]["thinkingFormat"] = thinking_format
    existing = next((item for item in catalog if item.get("id") == model), None)
    extension = Path(__file__).with_name("pi-affinity.ts").read_bytes()
    new = {"extensions/freehold-router.ts": extension}
    if existing is None:
        catalog.append(entry)
    else:
        compat = {**existing.get("compat", {}), **entry["compat"]}
        if not thinking_format:
            compat.pop("thinkingFormat", None)
        existing.update(entry | {"compat": compat})
    new["models.json"] = json_bytes(models)
    backup = save_changes(profile, local_state(profile), new)
    if backup:
        print(f"Pi router model installed. Rollback snapshot {backup}")
    else:
        print("Pi router model and affinity are already installed.")


def rotate_key(profile, key_file):
    key = read_router_key(key_file)
    state = local_state(profile)
    models = load_json(profile / "models.json")
    provider = models.get("providers", {}).get(PROVIDER)
    if not provider:
        raise ValueError("expected an existing router provider")
    provider["apiKey"] = "!cat -- " + shlex.quote(str(state / KEY_NAME))
    backup = save_changes(profile, state, {"models.json": json_bytes(models), KEY_NAME: key + b"\n"})
    if backup:
        print(f"Pi router credential updated. Rollback snapshot {backup}")
    else:
        print("Pi router already uses the new credential.")


def retire_profile_key(profile, expected_digest):
    path = profile / KEY_NAME
    if path.is_symlink():
        raise ValueError("refusing to remove a symlinked profile credential")
    if not path.exists():
        print("No legacy profile credential found.")
        return
    key = read_router_key(path)
    if hashlib.sha256(key).hexdigest() != expected_digest:
        raise ValueError("legacy profile credential does not match the retired key")
    provider = load_json(profile / "models.json").get("providers", {}).get(PROVIDER, {})
    current = local_state(profile) / KEY_NAME
    if provider.get("apiKey") != "!cat -- " + shlex.quote(str(current)):
        raise ValueError("Pi does not yet use the credential in owner-only local state")
    if hashlib.sha256(read_router_key(current)).hexdigest() == expected_digest:
        raise ValueError("the private credential has not been rotated")
    path.unlink()
    print("Removed the retired profile credential.")


def save_changes(profile, state, new):
    targets = {name: profile_file(profile, state, name) for name in new}
    if KEY_NAME in targets and targets[KEY_NAME].is_symlink():
        raise ValueError("router credential path must not be a symlink")
    before = {name: describe(target) for name, target in targets.items()}
    changed = [name for name, data in new.items() if before[name].get("sha256") != hashlib.sha256(data).hexdigest()
               or (name == KEY_NAME and before[name].get("mode") != 0o600)]
    if not changed:
        return None

    state.mkdir(parents=True, mode=0o700, exist_ok=True)
    if state.stat().st_mode & 0o077:
        raise ValueError("Pi router state directory must be owner-only")
    backups = state / "router-backups"
    backups.mkdir(mode=0o700, exist_ok=True)
    backup = Path(tempfile.mkdtemp(prefix="before-router-", dir=backups))
    entries = {}
    for name in changed:
        prior = before[name]
        if prior["present"]:
            previous = backup / name
            previous.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(targets[name], previous)
        mode = 0o600 if name == KEY_NAME else prior.get("mode", 0o600)
        entries[name] = {"before": prior, "after": {
            "present": True, "link": prior.get("link"), "mode": mode,
            "sha256": hashlib.sha256(new[name]).hexdigest(),
        }}
    created_extensions = "extensions/freehold-router.ts" in changed and not (profile / "extensions").exists()
    manifest = {"version": 1, "files": entries, "created_extensions": created_extensions}
    (backup / "manifest.json").write_bytes(json_bytes(manifest))

    applied = []
    try:
        for name in reversed(changed):
            replace(targets[name], new[name], entries[name]["after"]["mode"])
            applied.append(name)
    except OSError:
        for name in applied:
            if before[name]["present"]:
                replace(targets[name], (backup / name).read_bytes(), before[name]["mode"])
            else:
                targets[name].unlink(missing_ok=True)
        raise
    return backup


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent-dir", type=Path, default=Path(
        os.environ.get("PI_CODING_AGENT_DIR") or Path.home() / ".pi/agent"))
    actions = parser.add_subparsers(dest="action", required=True)
    configure = actions.add_parser("install")
    configure.add_argument("url")
    configure.add_argument("key_file", type=Path)
    actions.add_parser("update-qwen4-limits")
    add = actions.add_parser("add-model")
    add.add_argument("model")
    add.add_argument("--name", required=True)
    add.add_argument("--context-window", type=int, required=True)
    add.add_argument("--max-tokens", type=int, required=True)
    add.add_argument("--thinking-format")
    actions.add_parser("rotate-key").add_argument("key_file", type=Path)
    actions.add_parser("retire-profile-key").add_argument("old_key_sha256")
    rollback = actions.add_parser("rollback")
    rollback.add_argument("backup", type=Path)
    rollback.add_argument("--legacy-missing-was-absent", action="store_true")
    args = parser.parse_args()

    os.umask(0o077)
    profile = args.agent_dir.expanduser().resolve()
    if args.action not in ("rollback", "retire-profile-key") and shutil.which("pi") is None:
        parser.error("Pi is not installed")
    try:
        if args.action == "install":
            install(profile, args.url, args.key_file.expanduser())
        elif args.action == "update-qwen4-limits":
            update_qwen4_limits(profile)
        elif args.action == "add-model":
            add_model(profile, args.model, args.name, args.context_window, args.max_tokens, args.thinking_format)
        elif args.action == "rotate-key":
            rotate_key(profile, args.key_file.expanduser())
        elif args.action == "retire-profile-key":
            retire_profile_key(profile, args.old_key_sha256)
        else:
            backup = args.backup.expanduser().resolve()
            state = local_state(profile, check=False)
            if backup.parent == profile / "router-backups":
                state = profile
            elif backup.parent != state / "router-backups":
                parser.error("select a rollback snapshot from this Pi profile")
            restore(profile, state, backup, legacy_missing_was_absent=args.legacy_missing_was_absent)
            print("Restored the Pi profile from the selected snapshot.")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
