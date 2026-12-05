#!/bin/bash
# qr_setup.sh <task> <run>... : neutral clones for the blind quality review. Each final certified candidate
# goes to ~/Developer/sandbox/bench/qr-<task>-<code> (code random, mapping in l2/qr/mapping-<task>.json).
set -euo pipefail
B=/path/to/bench; SB=$HOME/Developer/sandbox/bench
task=$1; shift; P=${QR_PREFIX:-qr}; TAG=""; [ "$P" = qr ] || TAG="$P-"
base=$(python3 -c "import json;print(json.load(open('$B/tasks/$task/meta.json'))['base'])")
map="$B/l2/qr/mapping-$TAG$task.json"; echo '{}' > "$map"
codes=$(python3 -c "import random,sys;r=random.Random(sys.argv[1]);c=['k1','k2','k3','k4','k5'][:int(sys.argv[2])];r.shuffle(c);print(' '.join(c))" "$P-$task-20261205" "$#")
set -- "$@"; i=0
for code in $codes; do
  i=$((i+1)); run=${!i}
  "$B/bin/setup_run.sh" "$P-$task-$code" X "$base" proxima-api > "$B/l2/qr/setup-$P-$task-$code.log" 2>&1
  C=$SB/$P-$task-$code/proxima-api; cd "$C"
  git fetch -q "$SB/archive/$run.bundle" candidate:refs/heads/cand-src
  git checkout -q candidate && git reset -q --hard cand-src && git branch -q -D cand-src
  python3 - "$map" "$code" "$run" "$(git rev-parse HEAD)" <<'PY'
import json,sys
p,code,run,head=sys.argv[1:]; m=json.load(open(p)); m[code]={'run':run,'head':head}; json.dump(m,open(p,'w'),indent=1)
PY
done
chmod 600 "$map"; echo "done $task: $(python3 -c "import json;print(len(json.load(open('$map'))))") clones"
