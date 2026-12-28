#!/usr/bin/env python3
import argparse
import importlib.util
import json
import os
import signal
import subprocess
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]
spec = importlib.util.spec_from_file_location("evaluate", PROJECT / "benchmarks/repo-eval/evaluate.py")
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)
ev.BASE_COMMITS = json.loads((HERE / "base-commits-upstream.json").read_text())

ENGINES = {
    "omlx": {"base": "http://127.0.0.1:18080/v1", "key": os.environ.get("FREEHOLD_OMLX_API_KEY", "freehold-local"), "id": "Qwen4-35B-A3B-oQ4e-mtp"},
    "local-code": {"base": "http://127.0.0.1:18080/v1", "key": os.environ.get("FREEHOLD_OMLX_API_KEY", "freehold-local"), "id": "Qwen4-35B-A3B-oQ4e-mtp"},
    "ds4": {"base": "http://127.0.0.1:18100/v1", "key": "ds4-local", "id": "qwen4-35b-a3b-reasoner"},
}


def killgroup(p, sig):
    try:
        os.killpg(p.pid, sig)
    except (ProcessLookupError, PermissionError):
        pass


def pi_agent_dir(out, engine, model_id):
    cfg = ENGINES[engine]
    d = out / "pi-agent"
    d.mkdir(parents=True, exist_ok=True)
    models = {
        "providers": {
            "local": {
                "baseUrl": cfg["base"],
                "api": "openai-completions",
                "apiKey": cfg["key"],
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
                        "name": model_id,
                        "reasoning": True,
                        "thinkingLevelMap": {"minimal": "low", "low": "low", "medium": "high", "high": "high", "xhigh": "xhigh"},
                        "input": ["text"],
                        "contextWindow": 32768,
                        "maxTokens": 8192,
                        "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0},
                    }
                ],
            }
        }
    }
    (d / "models.json").write_text(json.dumps(models, indent=2))
    (d / "settings.json").write_text(json.dumps({"defaultProvider": "local", "defaultModel": model_id}))
    return d


def run(task, label, engine, model_id, wall):
    repo = ev.ROOT / "repos" / task["instance_id"]
    out = HERE / "results" / "repo-eval" / label / task["instance_id"]
    if (out / "result.json").exists():
        return
    out.mkdir(parents=True, exist_ok=True)
    ev.clean(repo)
    prompt = ev.POLICY + task["problem_statement"]
    (out / "prompt.txt").write_text(prompt)
    env = ev.environment(task, out)
    env["PI_CODING_AGENT_DIR"] = str(pi_agent_dir(out, engine, model_id))
    if engine == "local-code":
        cmd = [str(PROJECT / "local-code"), str(repo), "-p", "--no-session", "--mode", "json", prompt]
    else:
        cmd = [
            "pi", "-p", "--model", f"local/{model_id}", "--thinking", "high", "--no-session",
            "--no-extensions", "--no-skills", "--no-context-files", "--no-mcp", "--mode", "json", prompt,
        ]
    start = time.monotonic()
    stop = "completed"
    with (out / "agent.jsonl").open("w") as log, (out / "agent.err").open("w") as err:
        p = subprocess.Popen(
            cmd, cwd=repo, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=err, start_new_session=True
        )
        try:
            rc = p.wait(timeout=wall)
        except subprocess.TimeoutExpired:
            stop = "wall_budget"
            killgroup(p, signal.SIGTERM)
            try:
                rc = p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                killgroup(p, signal.SIGKILL)
                rc = p.wait()
    elapsed = time.monotonic() - start
    finish(task, repo, out, label, rc, stop, elapsed, cmd[:-1])


def finish(task, repo, out, label, rc, stop, elapsed, cmd):
    ev.command(["git", "add", "--intent-to-add", "."], repo)
    base = ev.BASE_COMMITS[repo.name]
    (out / "agent.patch").write_bytes(subprocess.check_output(["git", "diff", base, "--binary"], cwd=repo))
    changed = subprocess.check_output(["git", "diff", base, "--name-only"], cwd=repo).decode().splitlines()
    source = [f for f in changed if f.startswith("src/") and not f.endswith("_version.py")]
    source_patch = subprocess.check_output(["git", "diff", base, "--binary", "--", *source], cwd=repo) if source else b""
    (out / "source.patch").write_bytes(source_patch)
    ev.clean(repo)
    if source_patch:
        ev.apply(repo, source_patch.decode())
    ev.apply(repo, task["test_patch"])
    grading = ev.grade(task, repo, out, "agent-final")
    ev.clean(repo)
    jsonl = out / "agent.jsonl"
    events = [l for l in jsonl.read_text().splitlines() if l.startswith("{")] if jsonl.exists() else []
    result = {
        "label": label,
        "instance_id": task["instance_id"],
        "seconds": round(elapsed, 1),
        "agent_returncode": rc,
        "stop_reason": stop,
        "source_files": source,
        "all_modified_files": changed,
        "grading": grading,
        "resolved": bool(source) and grading["returncode"] == 0 and grading["skipped"] == 0,
        "events": len(events),
        "command": cmd,
    }
    (out / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result), flush=True)


def run_native(task, label, mtp, wall):
    repo = ev.ROOT / "repos" / task["instance_id"]
    out = HERE / "results" / "repo-eval" / label / task["instance_id"]
    if (out / "result.json").exists():
        return
    out.mkdir(parents=True, exist_ok=True)
    ev.clean(repo)
    prompt = ev.POLICY + task["problem_statement"]
    (out / "prompt.txt").write_text(prompt)
    trace = out / "trace.log"
    cmd = [
        str(PROJECT / "ds4/ds4-agent"), "-m", str(PROJECT / "ds4/gguf/Qwen4-35B-A3B-Q4_K-Routed-BF16.gguf"),
        "--metal", "--ctx", "32768", "--think", "--temp", "1", "--top-p", "0.95", "--min-p", "0",
        "--seed", "42", "--tokens", "8192", "--non-interactive", "--chdir", str(repo),
        "--prompt-file", str(out / "prompt.txt"), "--trace", str(trace),
    ]
    if mtp:
        cmd.append("--mtp-timing")
    start = time.monotonic()
    stop = "completed"
    token_budget, round_budget = 12000, 40
    with (out / "agent.log").open("w") as log:
        p = subprocess.Popen(
            cmd, cwd=PROJECT / "ds4", env=ev.environment(task, out), stdin=subprocess.DEVNULL,
            stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
        )
        try:
            while p.poll() is None:
                time.sleep(1)
                text = trace.read_text(errors="replace") if trace.exists() else ""
                done = [int(x) for x in ev.re.findall(r"generation finished tool_round=\d+ generated=(\d+)", text)]
                rounds = [int(x) for x in ev.re.findall(r"prefill tool_round=(\d+)", text)]
                if sum(done) >= token_budget:
                    stop = "generation_budget_between_rounds"
                elif rounds and max(rounds) >= round_budget:
                    stop = "tool_round_budget"
                elif time.monotonic() - start >= wall:
                    stop = "wall_budget"
                else:
                    continue
                killgroup(p, signal.SIGTERM)
                try:
                    p.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    killgroup(p, signal.SIGKILL)
                    p.wait()
                break
            rc = p.wait()
        finally:
            if p.poll() is None:
                killgroup(p, signal.SIGKILL)
                p.wait()
    finish(task, repo, out, label, rc, stop, time.monotonic() - start, cmd)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["preflight", "run"])
    ap.add_argument("--label")
    ap.add_argument("--engine", choices=[*ENGINES, "ds4-native", "ds4-native-mtp"])
    ap.add_argument("--model-id")
    ap.add_argument("--wall", type=int, default=900)
    ap.add_argument("--task")
    a = ap.parse_args()
    for task in ev.TASKS:
        if a.task and task["instance_id"] != a.task:
            continue
        if a.action == "preflight":
            ev.preflight(task)
        else:
            if a.engine.startswith("ds4-native"):
                run_native(task, a.label, a.engine.endswith("mtp"), a.wall)
            else:
                run(task, a.label, a.engine, a.model_id or ENGINES[a.engine]["id"], a.wall)


if __name__ == "__main__":
    main()
