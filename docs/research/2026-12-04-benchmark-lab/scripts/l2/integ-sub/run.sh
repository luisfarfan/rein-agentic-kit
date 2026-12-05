#!/bin/bash
# Integration tests of the touched areas (commerce, invoicing, pos) on the base and each t3 final candidate.
B=/path/to/bench; SB=$HOME/Developer/sandbox/bench; O=$B/l2/integ-sub
base=$(python3 -c "import json;print(json.load(open('$B/tasks/t3/meta.json'))['base'])")
run() { label=$1 dir=$2
  cd "$dir" || return
  export $(cat "$B/tasks/t3/env") $(cat "$B/l2/audit/t3-dbenv") MISE_TRUSTED_CONFIG_PATHS=$SB PROXIMA_TEST_DB=proxima_test_isub_$label
  s=$(date +%s)
  sh scripts/with_test_db.sh uv run pytest tests/integration/commerce tests/integration/invoicing tests/integration/pos -q --tb=no -rf -p no:cacheprovider --timeout=120 --timeout-method=thread --junitxml="$O/$label.xml" > "$O/$label.log" 2>&1
  echo "$label head=$(git rev-parse --short HEAD) rc=$? s=$(( $(date +%s)-s )) $(grep -E '[0-9]+ (passed|failed)' "$O/$label.log" | tail -1)" | tee -a "$O/summary.txt"; }
: > "$O/summary.txt"
C=$SB/l2a-t3Dpre3/proxima-api; git -C $C checkout -q -f "$base" && run base "$C"; git -C $C checkout -q -f candidate
for r in t3-B-202612050200 t3-E-202612050728 t3-A-202612050530 t3-D-202612050343; do run "${r:3:1}" "$SB/$r/proxima-api"; done
