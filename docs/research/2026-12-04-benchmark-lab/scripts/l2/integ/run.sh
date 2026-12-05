#!/bin/bash
# Integration tier (the base's nightly gate) on the t3 base and each final candidate.
B=/path/to/bench; SB=$HOME/Developer/sandbox/bench; O=$B/l2/integ
base=$(python3 -c "import json;print(json.load(open('$B/tasks/t3/meta.json'))['base'])")
run() { label=$1 dir=$2 ref=$3
  cd "$dir" || return; git checkout -q -f "$ref"; UV_NO_PROGRESS=1 uv sync --frozen -q >/dev/null 2>&1
  export $(cat "$B/tasks/t3/env") $(cat "$B/l2/audit/t3-dbenv") MISE_TRUSTED_CONFIG_PATHS=$SB PROXIMA_TEST_DB=proxima_test_integ_$label
  s=$(date +%s)
  sh scripts/with_test_db.sh uv run pytest tests/integration/ -q --tb=line -p no:cacheprovider --timeout=120 --timeout-method=thread --junitxml="$O/$label.xml" > "$O/$label.log" 2>&1
  echo "$label rc=$? s=$(( $(date +%s)-s )) $(grep -E '[0-9]+ (passed|failed)' "$O/$label.log" | tail -1)" | tee -a "$O/summary.txt"; }
: > "$O/summary.txt"
(run base "$SB/l2ci-t3/proxima-api" "$base"; run k1 "$SB/qr-t3-k1/proxima-api" candidate) &
(run k2 "$SB/qr-t3-k2/proxima-api" candidate; run k3 "$SB/qr-t3-k3/proxima-api" candidate) &
wait
