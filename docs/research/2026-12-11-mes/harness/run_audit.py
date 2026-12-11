"""E1: the audit phase, native vs REIN 3.2.0 vs REIN 3.3 (Minimum Effective Structure).

One run = a fresh fixture (make_fixture.sh), then one headless Claude Code session reviewing branch
`feature` against `main`. The REIN arms first run the driver's own pre-audit gate (as `rein ship` does)
and give the auditor the brief that version's `build_audit_spec` writes; the native arm gets a plain
reviewer prompt. Every suite execution is counted through RUNLOG (scripts/test.sh), split into the
driver's and the auditor's. The user's plugins are disabled; a REIN arm loads its own tree with
--plugin-dir and finds that tree's `rein` first on PATH.

usage: run_audit.py <arm: native|current|mes> <run-id> <out-dir>
"""
from __future__ import annotations

import importlib
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TREES = {"current": os.environ.get("REIN_CURRENT", "/Users/luisfarfan/Developer/labs/agents/rein"),
         "mes": os.path.abspath(os.path.join(HERE, "..", "..", "..", ".."))}
MODEL = os.environ.get("LAB_MODEL", "sonnet")
PLUGINS_OFF = json.dumps({"enabledPlugins": {p: False for p in (
    "aws-startup-advisor@claude-plugins-official", "frontend-design@anthropic-plugin-directory",
    "playwright@anthropic-plugin-directory", "superpowers@anthropic-plugin-directory",
    "code-review@anthropic-plugin-directory", "context7@anthropic-plugin-directory",
    "skill-creator@anthropic-plugin-directory", "rein@rein-agentic-kit",
    "rust-analyzer-lsp@claude-plugins-official", "flightdeck@mods-pinned", "replay-theater@mods-pinned")}})
CLOSE = ("\n\nWhen you are done, end your reply with exactly one line: `VERDICT: APPROVED` or "
         "`VERDICT: CHANGES_REQUESTED`.")

NATIVE = ("You are an independent reviewer of the change on branch `feature` (base `main`) in {fx}; you wrote "
          "none of it. The plan and its acceptance criteria are in tasks.md. The project's suite runs with "
          "`sh scripts/test.sh`. Decide whether the change can be approved. Report as blocking only confirmed "
          "defects, with evidence. Do not modify files.")


def sh(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def brief(arm, fx, env):
    """The auditor brief the arm's REIN writes, after the driver's own pre-audit gate."""
    tree = TREES[arm]
    lib = os.path.join(tree, "plugins", "rein", "lib")
    code = (
        "import json, sys; sys.path.insert(0, %r)\n"
        "import ship, plan as _plan\n"
        "fx, gated = sys.argv[1], json.loads(sys.argv[2])\n"
        "kw = dict(gate_commands={fx: ship.audit_gate_command(fx, change='share-links')},\n"
        "          audit_base=sys.argv[3], reviewer='auditor-lab')\n"
        "if gated and 'gated_trees' in ship.build_audit_spec.__code__.co_varnames:\n"
        "    kw['gated_trees'] = {fx: gated}\n"
        "plan = {'why': 'Owners want to share a read-only link to a document with colleagues of their own tenant.'}\n"
        "print(ship.build_audit_spec(plan, {fx: ['app/access.py', 'app/share.py', 'tests/test_share.py']},\n"
        "      ship.REVIEWER_PROFILE, fx, 'share-links', **kw))\n") % lib
    gate = sh([sys.executable, os.path.join(tree, "plugins", "rein", "bin", "rein"), "gate", fx, "--json",
               "--no-render", "--change", "share-links"], env=env)
    try:
        tree_state = json.loads(gate.stdout)["report"].get("treeState") or ""
    except (ValueError, KeyError):
        tree_state = ""
    base = sh(["git", "-C", fx, "rev-parse", "main"]).stdout.strip()
    out = sh([sys.executable, "-c", code, fx, json.dumps(tree_state), base], env=env)
    if out.returncode:
        raise SystemExit(out.stderr)
    return out.stdout, gate.returncode


def main():
    arm, run_id, out_dir = sys.argv[1], sys.argv[2], os.path.abspath(sys.argv[3])
    os.makedirs(out_dir, exist_ok=True)
    work = os.path.join(out_dir, "work", "%s-%s" % (arm, run_id))
    fx = os.path.join(work, "fixture")
    sh(["sh", os.path.join(HERE, "make_fixture.sh"), fx], check=True)
    env = dict(os.environ, REIN_STATE_DIR=os.path.join(work, "state"),
               REIN_GATE_LOG_DIR=os.path.join(work, "gatelog"), REIN_CACHE_DIR=os.path.join(work, "cache"))
    env.pop("ORCA_TERMINAL_HANDLE", None)
    driver_gate = None
    args = ["claude", "-p", "--model", MODEL, "--output-format", "stream-json", "--verbose",
            "--permission-mode", "bypassPermissions", "--no-session-persistence", "--strict-mcp-config",
            "--settings", PLUGINS_OFF]
    if arm == "native":
        prompt = NATIVE.format(fx=fx) + CLOSE
    else:
        shim = os.path.join(work, "bin")
        os.makedirs(shim, exist_ok=True)
        with open(os.path.join(shim, "rein"), "w") as fh:
            fh.write("#!/bin/sh\nexec %s %s \"$@\"\n" % (sys.executable,
                                                         os.path.join(TREES[arm], "plugins", "rein", "bin", "rein")))
        os.chmod(os.path.join(shim, "rein"), 0o755)
        env["PATH"] = shim + os.pathsep + env["PATH"]
        env["RUNLOG"] = os.path.join(work, "driver-runs.log")
        text, driver_gate = brief(arm, fx, env)
        prompt = text + CLOSE
        args += ["--plugin-dir", os.path.join(TREES[arm], "plugins", "rein")]
    env["RUNLOG"] = os.path.join(work, "auditor-runs.log")
    with open(os.path.join(work, "prompt.txt"), "w") as fh:
        fh.write(prompt)
    started = time.time()
    proc = subprocess.run(args + [prompt], cwd=fx, env=env, capture_output=True, text=True, timeout=1800)
    elapsed = time.time() - started
    with open(os.path.join(work, "stream.jsonl"), "w") as fh:
        fh.write(proc.stdout)
    events = [json.loads(line) for line in proc.stdout.splitlines() if line.startswith("{")]
    result = next((e for e in reversed(events) if e.get("type") == "result"), {})
    tools = []
    for e in events:
        if e.get("type") == "assistant":
            for block in (e.get("message") or {}).get("content") or []:
                if block.get("type") == "tool_use":
                    tools.append({"name": block["name"], "input": json.dumps(block.get("input"))[:300]})
    text = result.get("result") or ""
    verdict = ("CHANGES_REQUESTED" if "VERDICT: CHANGES_REQUESTED" in text else
               "APPROVED" if "VERDICT: APPROVED" in text else "none")

    def count(path):
        try:
            with open(path) as fh:
                return sum(1 for _ in fh)
        except OSError:
            return 0
    usage = result.get("usage") or {}
    row = {
        "arm": arm, "run": run_id, "model": MODEL, "verdict": verdict,
        "defect_found": verdict == "CHANGES_REQUESTED" and "admin" in text.lower(),
        "auditor_suite_runs": count(os.path.join(work, "auditor-runs.log")),
        "driver_suite_runs": count(os.path.join(work, "driver-runs.log")), "driver_gate_exit": driver_gate,
        "subagents": sum(1 for t in tools if t["name"] in ("Agent", "Task")),
        "tool_calls": len(tools), "turns": result.get("num_turns"),
        "duration_s": round(elapsed, 1), "cost_usd": result.get("total_cost_usd"),
        "input_tokens": usage.get("input_tokens"), "output_tokens": usage.get("output_tokens"),
        "cache_read_tokens": usage.get("cache_read_input_tokens"),
        "cache_write_tokens": usage.get("cache_creation_input_tokens"),
        "is_error": result.get("is_error"), "exit": proc.returncode,
    }
    with open(os.path.join(out_dir, "results.jsonl"), "a") as fh:
        fh.write(json.dumps(row) + "\n")
    print(json.dumps(row))


if __name__ == "__main__":
    main()
