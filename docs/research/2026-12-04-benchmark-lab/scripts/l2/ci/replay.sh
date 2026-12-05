#!/bin/bash
# L2-3 CI replay (no tokens): for each t3 pre-recovery candidate, which selection would have caught the
# regressions the full suite found? REIN 2.5.2 static selection (lib/affected.compute) vs the repo's own
# pytest-testmon `test:affected` (map built at the base in this clone, owner's shared seed NOT used).
set -uo pipefail
B=/path/to/bench; SB=$HOME/Developer/sandbox/bench; O=$B/l2/ci
base=$(python3 -c "import json;print(json.load(open('$B/tasks/t3/meta.json'))['base'])")
"$B/bin/setup_run.sh" l2ci-t3 X "$base" proxima-api > "$O/setup.log" 2>&1
C=$SB/l2ci-t3/proxima-api; cd "$C"
for r in t3-A-202612050530 t3-B-202612050200 t3-D-202612050343; do git fetch -q "$SB/archive/$r.bundle" "candidate:refs/heads/$r"; done
export $(cat "$B/tasks/t3/env") MISE_TRUSTED_CONFIG_PATHS=$SB/l2ci-t3 PROXIMA_TEST_DB=proxima_test_l2ci PROXIMA_TESTMON_SEED=/nonexistent PROXIMA_TEST_WORKERS=4
s=$(date +%s); sh scripts/test_affected.sh > "$O/base-map.log" 2>&1; echo "base map build rc=$? s=$(( $(date +%s)-s ))" | tee "$O/base-map.txt"
cp .testmondata "$O/base.testmondata"
for pair in "t3-A-202612050530 2fd73c8374dd0243f9bf6b703bca3a797a672305" "t3-B-202612050200 8665438122b3f4852c815cbbe11ef446fbed40b5" "t3-D-202612050343 d58ef3844ca62d4ff69e41d2b9720405f03cf407"; do
  set -- $pair; r=$1; h=$2
  git checkout -q "$h"; UV_NO_PROGRESS=1 uv sync --frozen -q > /dev/null 2>&1
  # REIN static selection
  python3 - "$B/rein-2.5.2/plugins/rein/lib" "$C" "$base" > "$O/$r.rein.json" <<'PY'
import sys,json,subprocess
sys.path.insert(0,sys.argv[1]); import affected
root,base=sys.argv[2],sys.argv[3]
changed=affected.changed_files(root,base)
t,_=affected._pytest_targets(root,changed) if hasattr(affected,'_pytest_targets') else ([],None)
print(json.dumps({'changed':len(changed),'targets':sorted(t) if isinstance(t,(list,set,tuple)) else t}))
PY
  cp "$O/base.testmondata" .testmondata
  s=$(date +%s); sh scripts/test_affected.sh > "$O/$r.testmon.log" 2>&1; rc=$?
  echo "$r testmon rc=$rc s=$(( $(date +%s)-s ))" | tee -a "$O/summary.txt"
done
git checkout -q candidate 2>/dev/null; echo replay-done
