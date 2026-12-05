#!/bin/bash
# run_arm.sh <run_id> <arm A|B|D|E> <task>
# Runs one measured arm in an already prepared run dir: builds the prompt, samples host load every
# 60 s, launches the session on the second account through bin/cl (quota brake), caps wall time at
# 3 h, and resumes the same session with the fixed reply when it stops to ask (each resume = one
# human intervention, max 3).
set -uo pipefail
run=$1 arm=$2 task=$3
BENCH=/path/to/bench
T=$BENCH/tasks/$task
repo=$(python3 -c "import json;print(json.load(open('$T/meta.json'))['repo'])")
req=$T/requirement.md
SB=$HOME/Developer/sandbox/bench
R=$SB/$run
ARCH=/path/to/rein-checkout/docs/research/2026-12-04-benchmark-lab/ARCHITECTURES.md
P=$BENCH/runs/$run; mkdir -p "$P"
python3 "$BENCH/bin/build_prompt.py" "$ARCH" "$arm" "$R" "$repo" "$req" "$P/prompt.md" || exit 1
. "$BENCH/bin/arm_env.sh"
arm_env "$run" "$arm" "$task"   # MODEL, EXTRA, BENCH_ENV; BENCH_PATH_PREFIX only for D
model=$MODEL; extra=("${EXTRA[@]+"${EXTRA[@]}"}")
# load sampler
( while true; do
    printf "%s\t%s\t%s\t%s\n" "$(date +%s)" "$(sysctl -n vm.loadavg | awk '{print $2}')" \
      "$(pgrep -x claude | wc -l | tr -d ' ')" \
      "$(python3 "$SB/_engineering/scripts/execution_engine.py" snapshot --json 2>/dev/null | python3 -c 'import json,sys
try:
  d=json.load(sys.stdin); q=d.get("queue") or d.get("queued") or []; print(len(q) if isinstance(q,list) else q)
except Exception: print("")' 2>/dev/null)"
    sleep 60; done ) > "$P/samples.tsv" 2>/dev/null &
sampler=$!
trap 'kill $sampler 2>/dev/null' EXIT
start=$(date +%s); echo "$start" > "$P/start"
deadline=$((start+${BENCH_ARM_CAP:-10800})); echo "$deadline" > "$P/deadline"   # 3 h TOTAL wall across the first session and every resume
remaining() { echo $(( deadline - $(date +%s) )); }
chk() { python3 "$BENCH/bin/check_init.py" "$P" "$arm" "$model" "$1" || echo "init assertion failed for $1" >> "$P/invalid.log"; }
first="$BENCH/logs/$run.$arm.0.jsonl"
python3 "$BENCH/bin/capped.py" "$(remaining)" "$BENCH/bin/cl" "$run.$arm.0" "$model" "$R/$repo" "$P/prompt.md" ${extra[@]+"${extra[@]}"}
rc=$?
echo "$rc" > "$P/rc.0"
chk "$first"
for i in 1 2 3; do
  last="$BENCH/logs/$run.$arm.$((i-1)).jsonl"
  asks=$(python3 "$BENCH/bin/asks.py" "$last" "$P/asks.jsonl")
  [ "$asks" = yes ] || break
  rem=$(remaining)
  [ "$rem" -gt 60 ] || { echo "wall cap reached before resume $i" >> "$P/resume.err"; break; }
  sid=$(python3 "$BENCH/bin/sid.py" "$first") || { echo "no session_id in $first: resume $i aborted" >> "$P/resume.err"; break; }
  echo "Decide tú con la información disponible y continúa." > "$P/reply.md"
  echo "intervention $i" >> "$P/interventions"
  python3 "$BENCH/bin/capped.py" "$rem" "$BENCH/bin/cl" "$run.$arm.$i" "$model" "$R/$repo" "$P/reply.md" --resume "$sid" ${extra[@]+"${extra[@]}"}
  echo "$?" > "$P/rc.$i"
  chk "$BENCH/logs/$run.$arm.$i.jsonl"
done
date +%s > "$P/end"
