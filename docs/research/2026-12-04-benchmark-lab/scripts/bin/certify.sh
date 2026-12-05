#!/bin/bash
# certify.sh <run_id> <task> [label]
# External certification of a candidate, identical for every arm, run by the harness in a FRESH clone
# ($R/cert-<label>), never in the arm's tree:
#   clone branch `candidate` -> assert HEAD == candidate of the arm's clone -> uv sync --frozen ->
#   1. hidden acceptance tests (copied in, run, removed), 2. extra checks, 3. the base's CI command.
# Only the COMMITTED state of `candidate` is certified; uncommitted files in the arm's clone are recorded
# (nothing is stashed or checked out there). The clone is deleted at the end.
# Env overrides (tests only): BENCH_SANDBOX, BENCH_TASKS, BENCH_RUNS.
set -uo pipefail
run=$1 task=$2 label=${3:-cert}
BENCH=/path/to/bench
T=${BENCH_TASKS:-$BENCH/tasks}/$task
P=${BENCH_RUNS:-$BENCH/runs}/$run; mkdir -p "$P"
SB=${BENCH_SANDBOX:-$HOME/Developer/sandbox/bench}
repo=$(python3 -c "import json;print(json.load(open('$T/meta.json'))['repo'])")
R=$SB/$run
C=$R/$repo
W=$R/cert-$label
out=$P/$label.json
fail() {  # write a failing JSON with the reason; never certify a wrong tree
  python3 - "$out" "$run" "$task" "$label" "$1" <<'PY'
import json,sys
out,run,task,label,why=sys.argv[1:]
json.dump({'run':run,'task':task,'label':label,'error':why,'head':None,'base':None,'commits':0,'uncommitted_files':0,'hidden_rc':1,'hidden_tests':[],'hidden_passed':0,'hidden_total':0,
 'discriminating_passed':0,'discriminating_total':0,'extra_rc':1,'ci_rc':1,'ci_counts':{},'ci_failed':[],'ci_new_failures':[],'ci_ok':False,'certified_tests':False},open(out,'w'),indent=1)
PY
  [ -d "$W" ] && rm -rf "${W:?}"
  echo "certify: $1" >&2; exit 1
}
[ -d "$C/.git" ] || fail "no candidate clone at $C"
cand=$(git -C "$C" rev-parse --verify -q candidate) || fail "branch candidate missing in $C"
base=$(git -C "$C" rev-parse bench-base)
ncommits=$(git -C "$C" rev-list --count bench-base..candidate)
dirty=$(git -C "$C" status --porcelain --untracked-files=normal | grep -v '^?? \.claude/' | wc -l | tr -d ' ')
[ -e "$W" ] && rm -rf "${W:?}"
mkdir -p "$W"
ln -s "$SB/_engineering" "$W/proxima-engineering"
git clone -q --branch candidate "$C" "$W/$repo" || fail "clone of candidate failed"
head=$(git -C "$W/$repo" rev-parse HEAD)
[ "$head" = "$cand" ] || fail "fresh clone HEAD $head != candidate $cand"
san=$(echo "$run" | tr -c 'a-zA-Z0-9\n' '_' | tr 'A-Z' 'a-z')
export $(cat "$T/env" 2>/dev/null) PROXIMA_TEST_DB=proxima_test_bench_cert_${san}_${label}
export MISE_TRUSTED_CONFIG_PATHS="$W" PROXIMA_TESTMON_SEED_DIR="$W/.testmon-seeds"
cd "$W/$repo" || fail "cannot cd into the fresh clone"
mise trust -q >/dev/null 2>&1 || true
if [ -f uv.lock ]; then UV_NO_PROGRESS=1 uv sync --frozen -q > "$P/$label.sync.log" 2>&1 || fail "uv sync --frozen failed (see $label.sync.log)"; fi
# 1. hidden tests
python3 - "$T/meta.json" <<'PY' > "$P/$label.hidden-files"
import json,sys
m=json.load(open(sys.argv[1])); print("\n".join(m["hidden"]))
PY
while read -r f; do mkdir -p "$(dirname "$f")"; cp "$T/hidden/$(basename "$f")" "$f"; done < "$P/$label.hidden-files"
hcmd=$(python3 -c "import json;print(json.load(open('$T/meta.json'))['hidden_cmd'])")
s=$(date +%s); eval "$hcmd --junitxml=$P/$label.hidden.xml" > "$P/$label.hidden.log" 2>&1; hrc=$?; hs=$(( $(date +%s)-s ))
while read -r f; do rm -f "$f"; done < "$P/$label.hidden-files"
# 2. extra checks (inside the fresh clone)
xrc=0; : > "$P/$label.extra.log"
python3 -c "import json;[print(c) for c in json.load(open('$T/meta.json')).get('extra_checks',[])]" > "$P/$label.extra"
while read -r c; do eval "$c" >> "$P/$label.extra.log" 2>&1 || xrc=1; done < "$P/$label.extra"
# 3. the base's CI command
ccmd=$(python3 -c "import json;print(json.load(open('$T/meta.json'))['cert_cmd'])")
s=$(date +%s); eval "$ccmd -p no:cacheprovider" > "$P/$label.ci.log" 2>&1; crc=$?; cs=$(( $(date +%s)-s ))
cd "$P" && rm -rf "${W:?}"
python3 - "$out" "$P/$label.hidden.xml" "$P/$label.ci.log" <<PY
import json,re,sys,xml.etree.ElementTree as ET
out,hx,cl=sys.argv[1:4]
tests=[]
try:
    for tc in ET.parse(hx).iter('testcase'):
        st='passed'
        for k in ('failure','error','skipped'):
            if tc.find(k) is not None: st=k
        tests.append({'name':tc.get('name'),'status':st})
except Exception as e: tests=[{'error':str(e)}]
full=open(cl,errors='replace').read()
tail=full[-3000:]
m=re.findall(r'(\d+) (passed|failed|errors?|skipped)',tail)
failed=sorted(set(re.findall(r'^(?:FAILED|ERROR) (\S+)',full,re.M)))
meta=json.load(open('$T/meta.json'))
known=set(meta.get('known_failures',[]))
new_failures=[f for f in failed if f not in known]
disc=meta.get('discriminating',[])
okname=lambda n,d: n==d or (n or '').startswith(d+'[')
dpass=sum(1 for d in disc if any(t.get('status')=='passed' and okname(t.get('name'),d) for t in tests))
ci_ok=$crc==0 or (len(failed)>0 and not new_failures and 'passed' in tail)
json.dump({'run':'$run','task':'$task','label':'$label','head':'$head','base':'$base','commits':$ncommits,
  'uncommitted_files':$dirty,'hidden_rc':$hrc,'hidden_s':$hs,'hidden_tests':tests,
  'hidden_passed':sum(1 for t in tests if t.get('status')=='passed'),'hidden_total':len(tests),
  'discriminating_passed':dpass,'discriminating_total':len(disc),
  'extra_rc':$xrc,'ci_rc':$crc,'ci_s':$cs,'ci_counts':{k:int(v) for v,k in m},
  'ci_failed':failed,'ci_new_failures':new_failures,'ci_ok':ci_ok,
  'certified_tests': $hrc==0 and $xrc==0 and ci_ok},open(out,'w'),indent=1)
print(open(out).read())
PY
