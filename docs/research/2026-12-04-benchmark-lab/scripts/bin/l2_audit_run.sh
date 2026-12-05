#!/bin/bash
# l2_audit_run.sh <id> <model> : one level-2 audit session (REIN 2.5.2 rein-audit, clean env) on clone l2a-<id>.
set -uo pipefail
id=$1 model=$2 task=${3:-t1}
B=/path/to/bench; SB=$HOME/Developer/sandbox/bench
R=$SB/l2a-$id; C=$R/proxima-api; O=$B/l2/audit/$id-$model${L2_SUFFIX:-}; mkdir -p "$O"
sed -e "s#{CLONE}#$C#g" -e "s#{RUN_DIR}#$R#g" "$B/l2/audit/prompt.tmpl" > "$O/prompt.md"
[ -n "${L2_EXTRA_PROMPT:-}" ] && cat "$L2_EXTRA_PROMPT" >> "$O/prompt.md"
cat "$B/tasks/$task/requirement.md" >> "$O/prompt.md"
export BENCH_PATH_PREFIX="$B/rein-bin"
export BENCH_ENV="MISE_TRUSTED_CONFIG_PATHS=$R PROXIMA_TESTMON_SEED_DIR=$R/.testmon-seeds PROXIMA_TEST_DB=proxima_test_l2a_${id}_${model} $(cat "$B/tasks/$task/env") ${L2_EXTRA_ENV_FILE:+$(cat "$L2_EXTRA_ENV_FILE")}"
head0=$(git -C "$C" rev-parse candidate)
date +%s > "$O/start"
python3 "$B/bin/capped.py" 3600 "$B/bin/cl" "l2a-$id-$model${L2_SUFFIX:-}" "$model" "$C" "$O/prompt.md" --plugin-dir "$B/rein-2.5.2/plugins/rein"
echo $? > "$O/rc"; date +%s > "$O/end"
head1=$(git -C "$C" rev-parse candidate)
dirty=$(git -C "$C" status --porcelain | grep -v '^?? \.claude/' | grep -v '^?? \.rein/' | wc -l | tr -d ' ')
echo "{\"head_unchanged\": $([ "$head0" = "$head1" ] && echo true || echo false), \"dirty_files\": $dirty}" > "$O/integrity.json"
git -C "$C" stash list >/dev/null 2>&1
git -C "$C" checkout -q -- . 2>/dev/null; git -C "$C" clean -qfd -e .claude -e .rein -e .venv 2>/dev/null
cat "$O/integrity.json"
