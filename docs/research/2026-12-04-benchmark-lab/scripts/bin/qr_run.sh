#!/bin/bash
# qr_run.sh <task> <model> : one blind quality review session over every qr-<task>-* clone.
set -uo pipefail
task=$1 model=$2; P=${QR_PREFIX:-qr}; TAG=""; [ "$P" = qr ] || TAG="$P-"
B=/path/to/bench; SB=$HOME/Developer/sandbox/bench
O=$B/l2/qr/$TAG$task-$model; mkdir -p "$O"
order=$(python3 -c "import json,random;m=json.load(open('$B/l2/qr/mapping-$TAG$task.json'));k=sorted(m);random.Random('$P-$task-$model').shuffle(k);print(' '.join(k))")
cands=""; for c in $order; do cands="$cands- $c: $SB/$P-$task-$c/proxima-api"$'\n'; done
python3 - "$B/l2/qr/prompt.tmpl" "$cands" "$B/tasks/$task/requirement.md" > "$O/prompt.md" <<'PY'
import sys
t,c,r=sys.argv[1:]; print(open(t).read().replace('{CANDIDATES}',c.rstrip())+open(r).read())
PY
# the session's cwd is the first clone; every other clone is added as a working directory
first=$(echo $order | awk '{print $1}'); adds=()
for c in $order; do adds+=(--add-dir "$SB/$P-$task-$c"); done
export BENCH_ENV="MISE_TRUSTED_CONFIG_PATHS=$SB PROXIMA_TEST_DB=proxima_test_${P}_$task $(cat "$B/tasks/$task/env")"
date +%s > "$O/start"
python3 "$B/bin/capped.py" 5400 "$B/bin/cl" "$P-$task-$model" "$model" "$SB/$P-$task-$first/proxima-api" "$O/prompt.md" "${adds[@]}"
echo $? > "$O/rc"; date +%s > "$O/end"
