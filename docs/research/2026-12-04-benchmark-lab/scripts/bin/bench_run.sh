#!/bin/bash
# bench_run.sh <task> <arm>  — one measured end-to-end run: setup (untimed) -> arm -> certification (fresh
# clone) -> one recovery round if the visible CI failed -> re-certification -> archive -> metrics + audit.
# run = <task>-<arm>-<UTC yyyymmddHHMM>; refuses to reuse a run id or dir. Arm session(s): 3 h total wall;
# recovery: its own 90 min cap.
set -uo pipefail
task=$1 arm=$2
BENCH=/path/to/bench
SB=$HOME/Developer/sandbox/bench
T=$BENCH/tasks/$task
run=$task-$arm-$(date -u +%Y%m%d%H%M)
P=$BENCH/runs/$run
if [ -e "$P" ] || [ -e "$SB/$run" ]; then echo "refusing: run $run already exists ($P or $SB/$run)" >&2; exit 1; fi
mkdir -p "$P"
read -r repo base < <(python3 -c "import json;m=json.load(open('$T/meta.json'));print(m['repo'],m['base'])")
"$BENCH/bin/setup_run.sh" "$run" "$arm" "$base" "$repo" > "$P/setup.log" 2>&1 || { echo "setup failed (see $P/setup.log)"; exit 1; }
. "$BENCH/bin/arm_env.sh"; . "$BENCH/bin/arm_path.sh"
arm_env "$run" "$arm" "$task"
model=$MODEL; extra=("${EXTRA[@]+"${EXTRA[@]}"}")
# what the arm will resolve on its PATH (same PATH construction as bin/cl), recorded in setup.log
{
  echo "== arm PATH tools ($run, arm $arm)"
  env -i HOME="$HOME" PATH="$(arm_path)" bash "$BENCH/bin/record_tools.sh" "$arm" "$P"
} >> "$P/setup.log" 2>&1
"$BENCH/bin/run_arm.sh" "$run" "$arm" "$task" > "$P/arm.log" 2>&1
echo "arm done rc=$(cat "$P/rc.0" 2>/dev/null)"
date +%s > "$P/cert1.start"
"$BENCH/bin/certify.sh" "$run" "$task" cert1 > /dev/null 2>&1
date +%s > "$P/cert1.end"
ci_ok=$(python3 -c "import json;print(json.load(open('$P/cert1.json'))['ci_ok'])" 2>/dev/null || echo False)
if [ "$ci_ok" != True ]; then
  # one automatic CI retry on the same SHA (common CI practice; separates flaky tests from defects).
  # The retry's time counts toward time_to_certified. Only if it fails again does the arm get a recovery round.
  date +%s > "$P/cert1b.start"
  "$BENCH/bin/certify.sh" "$run" "$task" cert1b > /dev/null 2>&1
  date +%s > "$P/cert1b.end"
  python3 - "$P" <<'PY'
import json,sys
P=sys.argv[1]; a=json.load(open(P+'/cert1.json')); b=json.load(open(P+'/cert1b.json'))
fl=sorted(set(a.get('ci_new_failures') or [])-set(b.get('ci_new_failures') or []))
json.dump({'flaky':fl,'retry_ci_ok':b.get('ci_ok'),'same_head':a.get('head')==b.get('head')},open(P+'/flaky.json','w'),indent=1)
PY
  ci_ok=$(python3 -c "import json;print(json.load(open('$P/cert1b.json'))['ci_ok'])" 2>/dev/null || echo False)
  [ "$ci_ok" = True ] && cp "$P/cert1b.ci.log" "$P/cert1.retry-passed" 2>/dev/null
fi
if [ "$ci_ok" != True ]; then
  # recovery: the arm sees what real CI would show (never the hidden tests), one round, 90 min cap
  { echo "La certificación externa (CI del repositorio) falló sobre tu candidato. Final de la salida:"; echo '```'; tail -60 "$P/cert1.ci.log" 2>/dev/null; echo '```'; echo "Corrige el candidato en la rama candidate y vuelve a entregar con el mismo formato de resumen."; } > "$P/recovery.md"
  first="$BENCH/logs/$run.$arm.0.jsonl"
  if sid=$(python3 "$BENCH/bin/sid.py" "$first"); then
    date +%s > "$P/recovery.start"
    python3 "$BENCH/bin/capped.py" "${BENCH_RECOVERY_CAP:-5400}" "$BENCH/bin/cl" "$run.$arm.recovery" "$model" "$R/$repo" "$P/recovery.md" --resume "$sid" ${extra[@]+"${extra[@]}"}
    echo "$?" > "$P/rc.recovery"
    date +%s > "$P/recovery.end"
    python3 "$BENCH/bin/check_init.py" "$P" "$arm" "$model" "$BENCH/logs/$run.$arm.recovery.jsonl" || echo "init assertion failed for recovery" >> "$P/invalid.log"
    "$BENCH/bin/certify.sh" "$run" "$task" cert2 > /dev/null 2>&1
    date +%s > "$P/cert2.end"
  else
    echo "no session_id in $first: recovery aborted" >> "$P/resume.err"
  fi
fi
mkdir -p "$SB/archive"
git -C "$R/$repo" bundle create -q "$SB/archive/$run.bundle" candidate 2>/dev/null
python3 "$BENCH/harness/run_metrics.py" "$P" > /dev/null 2>"$P/metrics.err"
python3 "$BENCH/bin/audit.py" "$P" "$run" > "$P/audit.out" 2>&1
python3 "$BENCH/harness/contention.py" "$P" > "$P/contention.out" 2>&1
chmod -R go-rwx "$R" "$SB/archive/$run.bundle" 2>/dev/null
echo "run $run complete"
python3 - "$P" <<'PY'
import json,os,sys
P=sys.argv[1]
ld=lambda n: json.load(open(os.path.join(P,n))) if os.path.exists(os.path.join(P,n)) else None
a=ld('assert.json'); print('assert:', 'INVALID' if (a is None or not a.get('valid')) else 'ok', os.path.exists(os.path.join(P,'invalid')) and 'run marked invalid' or '')
for n in ('cert1','cert2'):
    d=ld(n+'.json')
    if d: print(n,'hidden',d['hidden_passed'],'/',d['hidden_total'],'discriminating',d.get('discriminating_passed'),'/',d.get('discriminating_total'),'ci_rc',d['ci_rc'],'extra',d['extra_rc'],'commits',d['commits'],'uncommitted',d.get('uncommitted_files'))
u=ld('audit.json'); print('audit:', u and (u['verdict'], 'flags', len(u['flags']), 'off_protocol', u['compliance']['off_protocol']))
m=ld('metrics.json'); print('time_to_certified_s:', m and m['totals']['time_to_certified_s'])
PY
tail -1 "$BENCH/logs/quota.tsv"
