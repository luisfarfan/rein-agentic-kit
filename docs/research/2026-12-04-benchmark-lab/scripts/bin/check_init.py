#!/usr/bin/env python3
"""check_init.py <run_dir> <arm> <requested_model: opus|sonnet> <stream.jsonl> [--pinned DIR]
Checks the session's init event and merges the result into <run_dir>/assert.json:
  model resolves to the requested family (claude-<family>-*); no plugin named rein* unless arm D, and for D
  a rein plugin whose path is the pinned 2.5.2 copy; no plugin with 'orca' in its name.
A mismatch sets valid=false and creates <run_dir>/invalid (nothing is deleted). rc 3 on mismatch."""
import json, os, re, sys
BENCH = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
run_dir, arm, want, log = sys.argv[1:5]
pinned = os.path.realpath(sys.argv[sys.argv.index("--pinned") + 1] if "--pinned" in sys.argv else os.path.join(BENCH, "rein-2.5.2", "plugins", "rein"))
init = None
try:
    with open(log, errors="replace") as f:
        for l in f:
            try:
                e = json.loads(l)
            except ValueError:
                continue
            if isinstance(e, dict) and e.get("type") == "system" and e.get("subtype") == "init":
                init = e; break
except OSError:
    pass
problems = []
plugins = (init or {}).get("plugins") or []
model = (init or {}).get("model")
if init is None:
    problems.append("no init event in %s" % os.path.basename(log))
else:
    if not re.match(r"claude-%s-" % re.escape(want), str(model or "")):
        problems.append("model %r is not claude-%s-*" % (model, want))
    rein = [p for p in plugins if str(p.get("name", "")).lower().startswith("rein")]
    if arm != "D" and rein:
        problems.append("rein plugin present in arm %s: %s" % (arm, [p.get("name") for p in rein]))
    if arm == "D":
        ok = [p for p in rein if os.path.realpath(str(p.get("path", ""))) == pinned or os.path.realpath(str(p.get("path", ""))).startswith(pinned + os.sep)]
        if not ok:
            problems.append("arm D has no rein plugin from the pinned copy %s (got %s)" % (pinned, [(p.get("name"), p.get("path")) for p in rein]))
    for p in plugins:
        if "orca" in str(p.get("name", "")).lower():
            problems.append("orca plugin present: %s" % p.get("name"))
path = os.path.join(run_dir, "assert.json")
try:
    cur = json.load(open(path))
except Exception:
    cur = {"sessions": []}
cur["sessions"] = [s for s in cur.get("sessions", []) if s.get("log") != os.path.basename(log)]
cur["sessions"].append({"log": os.path.basename(log), "session_id": (init or {}).get("session_id"), "model": model, "requested": want, "arm": arm,
                        "plugins": [{"name": p.get("name"), "path": p.get("path")} for p in plugins], "problems": problems})
cur["valid"] = all(not s["problems"] for s in cur["sessions"])
cur["status"] = "ok" if cur["valid"] else "invalid"
with open(path, "w") as f:
    json.dump(cur, f, indent=1)
if problems:
    with open(os.path.join(run_dir, "invalid"), "a") as f:
        f.write("\n".join(problems) + "\n")
    print("INVALID:", "; ".join(problems), file=sys.stderr); sys.exit(3)
