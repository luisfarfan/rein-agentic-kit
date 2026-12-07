#!/usr/bin/env python3
"""Run Engineering's own test files from a COPY of its tracked files (the worktree itself is never written).

Usage: eng_tests.py ENGINEERING_DIR REIN_LIB WORKDIR OUTDIR
Each file runs with REIN3_LIB set (so the status/episode tests apply REIN 3.0's own `certifies` and episode code) and,
for the files that write review episodes, in both episode schemas (PROXIMA_TEST_EPISODE_SCHEMA=1, the default, and 3).
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

eng, rein_lib, work, out = (Path(a).resolve() for a in sys.argv[1:5])
FILES = [("test-integration-queue.py", (1, 3)), ("test-integration-candidate.py", (1, 3)),
         ("test-integration-status.py", (1, 3)), ("test-candidate-handoff.py", (1, 3)),
         ("test-rein-hooks.py", (1,)), ("test-rein-episodes.py", (1,)), ("test-execution-engine.py", (1,))]
copy = work / "eng-copy"
if copy.exists():
    shutil.rmtree(copy)
copy.mkdir(parents=True)
subprocess.run(["rsync", "-a", "--exclude=.git", f"{eng}/", f"{copy}/"], check=True)
folder = out / "engineering-tests"
folder.mkdir(parents=True, exist_ok=True)
home = work / "home"
rows = []
for name, schemas in FILES:
    for schema in schemas:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "REIN_", "PROXIMA_", "CANARY_"))}
        env.update({"HOME": str(home), "GIT_CONFIG_GLOBAL": str(home / ".gitconfig"), "GIT_CONFIG_NOSYSTEM": "1",
                    "PYTHONDONTWRITEBYTECODE": "1", "REIN3_LIB": str(rein_lib), "PROXIMA_TEST_EPISODE_SCHEMA": str(schema),
                    "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"})
        started = time.time()
        try:
            done = subprocess.run(["python3", name], cwd=copy / "scripts", env=env, capture_output=True, text=True, timeout=1200)
            text, code = done.stdout + done.stderr, done.returncode
        except subprocess.TimeoutExpired as error:
            text, code = f"TIMEOUT after {error.timeout}s", 124
        (folder / f"{name[:-3]}-schema{schema}.txt").write_text(text)
        ran = re.search(r"Ran (\d+) tests? in", text)
        failed = re.search(r"FAILED \((.*?)\)", text)
        skipped = re.search(r"skipped=(\d+)", text)
        counts = dict(re.findall(r"(failures|errors)=(\d+)", failed[1])) if failed else {}
        rows.append({"file": name, "schema": schema, "ran": int(ran[1]) if ran else None, "exit": code,
                     "failures": int(counts.get("failures", 0)), "errors": int(counts.get("errors", 0)),
                     "skipped": int(skipped[1]) if skipped else 0, "seconds": round(time.time() - started, 1),
                     "result": "PASS" if code == 0 and ran and not failed else "FAIL"})
        print(f"  {name:34} schema {schema}  ran={rows[-1]['ran']} {rows[-1]['result']} ({rows[-1]['seconds']}s)", flush=True)
(out / "engineering-tests.json").write_text(json.dumps(rows, indent=1))
shutil.rmtree(copy, ignore_errors=True)
sys.exit(0 if all(r["result"] == "PASS" for r in rows) else 1)
