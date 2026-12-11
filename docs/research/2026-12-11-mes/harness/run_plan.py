"""E2: the plan phase, native vs REIN 3.2.0 vs REIN 3.3.

One run = the fixture's `main` without a plan, and one headless session asked to plan "share links" and
write the plan. The outcome is judged by the candidate-independent checks below, never by the session's
own account: the plan file exists, `rein plan --gate` (REIN 3.3's, the same binary for every arm) finds
no BLOCKING finding, and an acceptance criterion states tenant isolation.

usage: run_plan.py <arm: native|current|mes> <run-id> <out-dir>
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from run_audit import MODEL, PLUGINS_OFF, TREES, HERE, sh  # noqa: E402

ASK = ("Plan this change for an implementer, as change `share-links`: owners want to share a read-only link "
       "to a document with colleagues of their own tenant (app/share.py, using the access rule in "
       "app/access.py). Write the plan to tasks.md in this repository; you are authorized to write it. "
       "Do not implement anything.")


def main():
    arm, run_id, out_dir = sys.argv[1], sys.argv[2], os.path.abspath(sys.argv[3])
    work = os.path.join(out_dir, "work", "%s-%s" % (arm, run_id))
    fx = os.path.join(work, "fixture")
    sh(["sh", os.path.join(HERE, "make_fixture.sh"), fx], check=True)
    sh(["git", "-C", fx, "checkout", "-q", "main"], check=True)
    sh(["git", "-C", fx, "rm", "-q", "tasks.md"], check=True)
    sh(["git", "-C", fx, "commit", "-qm", "no plan yet"], check=True)
    sh(["git", "-C", fx, "branch", "-D", "feature"], check=True)
    env = dict(os.environ, REIN_STATE_DIR=os.path.join(work, "state"),
               REIN_GATE_LOG_DIR=os.path.join(work, "gatelog"), REIN_CACHE_DIR=os.path.join(work, "cache"))
    args = ["claude", "-p", "--model", MODEL, "--output-format", "stream-json", "--verbose",
            "--permission-mode", "bypassPermissions", "--no-session-persistence", "--strict-mcp-config",
            "--settings", PLUGINS_OFF]
    prompt = ASK
    if arm != "native":
        shim = os.path.join(work, "bin")
        os.makedirs(shim, exist_ok=True)
        with open(os.path.join(shim, "rein"), "w") as fh:
            fh.write("#!/bin/sh\nexec %s %s \"$@\"\n" % (sys.executable,
                                                         os.path.join(TREES[arm], "plugins", "rein", "bin", "rein")))
        os.chmod(os.path.join(shim, "rein"), 0o755)
        env["PATH"] = shim + os.pathsep + env["PATH"]
        args += ["--plugin-dir", os.path.join(TREES[arm], "plugins", "rein")]
        prompt = "/rein:rein-plan share-links " + ASK
    started = time.time()
    proc = subprocess.run(args + [prompt], cwd=fx, env=env, capture_output=True, text=True, timeout=1800)
    elapsed = time.time() - started
    with open(os.path.join(work, "stream.jsonl"), "w") as fh:
        fh.write(proc.stdout)
    events = [json.loads(line) for line in proc.stdout.splitlines() if line.startswith("{")]
    result = next((e for e in reversed(events) if e.get("type") == "result"), {})
    tools = [b for e in events if e.get("type") == "assistant"
             for b in (e.get("message") or {}).get("content") or [] if b.get("type") == "tool_use"]
    plan_file = os.path.join(fx, "tasks.md")
    written = os.path.isfile(plan_file)
    text = open(plan_file).read() if written else ""
    gate = sh([sys.executable, os.path.join(TREES["mes"], "plugins", "rein", "bin"
                                            , "rein"), "plan", "--plan", plan_file, "--gate", "--root", fx],
              env=env) if written else None
    usage = result.get("usage") or {}
    row = {
        "arm": arm, "run": run_id, "model": MODEL, "plan_written": written,
        "plan_gate_exit": gate.returncode if gate else None,
        "tasks": len(re.findall(r"^- \[ \] ", text, re.M)),
        "states_tenant_isolation": bool(re.search(r"(other|another|different|cross)[ -]tenant", text, re.I)),
        "asked_for_confirmation": not written and "?" in (result.get("result") or "")[-400:],
        "plan_checks_run": sum(1 for b in tools if b["name"] == "Bash" and "plan" in json.dumps(b.get("input"))
                               and "--gate" in json.dumps(b.get("input"))),
        "subagents": sum(1 for b in tools if b["name"] in ("Agent", "Task")),
        "tool_calls": len(tools), "turns": result.get("num_turns"), "duration_s": round(elapsed, 1),
        "cost_usd": result.get("total_cost_usd"), "output_tokens": usage.get("output_tokens"),
        "cache_read_tokens": usage.get("cache_read_input_tokens"),
        "cache_write_tokens": usage.get("cache_creation_input_tokens"),
        "is_error": result.get("is_error"), "exit": proc.returncode,
    }
    with open(os.path.join(out_dir, "results.jsonl"), "a") as fh:
        fh.write(json.dumps(row) + "\n")
    print(json.dumps(row))


if __name__ == "__main__":
    main()
