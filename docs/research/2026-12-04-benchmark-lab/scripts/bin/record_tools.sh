#!/bin/bash
# record_tools.sh <arm> <cwd>: run under the arm's PATH (env -i, see bench_run.sh); prints what rein/docker resolve to.
arm=$1; cd "$2" || exit 1
echo "command -v rein:   $(command -v rein)"
echo "command -v docker: $(command -v docker)"
if [ "$arm" = D ]; then
  rein doctor --json 2>&1 | python3 -c '
import json,sys
t=sys.stdin.read()
try:
    d=json.loads(t)
    v=d.get("version") or d.get("rein_version") or next((x for k,x in d.items() if "version" in k.lower()), None)
    print("rein doctor --json version:", v)
except Exception:
    print("rein doctor --json (unparsed):", t[:300].replace("\n", " "))'
else
  echo "rein shim message: $(rein --version 2>&1)"
fi
