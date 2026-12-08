#!/bin/sh
# PROXIMA canary: REIN 3.0 (consumer) against PROXIMA Engineering (certifier), end to end, offline.
#
#   run.sh REIN_BIN ENGINEERING_DIR [SCENARIO_IDS]
#
# Builds throwaway repositories under ./tmp/run-<timestamp> (removed at the end; CANARY_KEEP=1 keeps them), serves
# `git@github.com:luisfarfan/proxima-*.git` from local bare repositories (lib/bin/canary-ssh), answers GitHub Actions
# from files (lib/bin/gh), and runs the real commands of both sides. HOME, git config, REIN_GATE_LOG_DIR and
# REIN_STATE_DIR are isolated. Nothing is pushed anywhere and nothing reaches the network. Neither codebase is written.
# Raw command output of every scenario: out/<id>-<queue|handoff>.txt. Exit 1 if any row (or Engineering test file) fails.
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
REIN_BIN=${1:?usage: run.sh REIN_BIN ENGINEERING_DIR [SCENARIO_IDS]}
ENG=${2:?usage: run.sh REIN_BIN ENGINEERING_DIR [SCENARIO_IDS]}
ONLY=${3:-}
REIN_BIN=$(cd "$(dirname "$REIN_BIN")" && pwd)/$(basename "$REIN_BIN")
ENG=$(cd "$ENG" && pwd)
REIN_WT=$(cd "$(dirname "$REIN_BIN")/../../.." && pwd)
STAMP=$(date +%Y%m%d-%H%M%S)
WORK="$HERE/tmp/run-$STAMP"
OUT="$HERE/out"
rm -rf "$OUT" && mkdir -p "$WORK" "$OUT"
export PYTHONDONTWRITEBYTECODE=1

# Both codebases are used as committed HEAD, exported read-only (git archive) into the run's temp dir: another
# session committing to a worktree mid-run cannot move the target, and nothing here can write into either checkout.
REIN_SHA=$(git -C "$REIN_WT" rev-parse HEAD); ENG_SHA=$(git -C "$ENG" rev-parse HEAD)
REL=${REIN_BIN#"$REIN_WT"/}
mkdir -p "$WORK/rein-src" "$WORK/eng-src"
git -C "$REIN_WT" archive --format=tar HEAD | tar -x -C "$WORK/rein-src"
git -C "$ENG" archive --format=tar HEAD | tar -x -C "$WORK/eng-src"
[ -z "$(git -C "$REIN_WT" status --porcelain)" ] || echo "note: the REIN worktree has uncommitted changes; the canary uses HEAD $REIN_SHA"
[ -z "$(git -C "$ENG" status --porcelain)" ] || echo "note: the Engineering worktree has uncommitted changes; the canary uses HEAD $ENG_SHA"
printf 'REIN %s\nEngineering %s\n' "$REIN_SHA" "$ENG_SHA" > "$OUT/commits.txt"
REIN_REAL=$REIN_BIN
REIN_BIN="$WORK/rein-src/$REL"
ENG_REAL=$ENG
ENG="$WORK/eng-src"

fingerprint() { # HEAD + every tracked/untracked/ignored path state: a run must leave both codebases as it found them
  printf '%s\n' "$(git -C "$1" rev-parse HEAD)"; git -C "$1" status --porcelain=v1 --ignored | cksum
}
BEFORE_ENG=$(fingerprint "$ENG_REAL"); BEFORE_REIN=$(fingerprint "$REIN_WT")

# REIN 2.5.2 for the compatibility column: vendored by Engineering, else a detached worktree of tag 6a90aa8.
V252="$ENG/skills/tools/rein"
if [ ! -f "$V252/bin/rein" ]; then
  git -C "$REIN_WT" worktree add --detach -q "$WORK/rein-252" 6a90aa8 && V252="$WORK/rein-252/plugins/rein"
  ADDED_252=1
fi
[ -f "$V252/bin/rein" ] || { echo "run.sh: REIN 2.5.2 not found" >&2; exit 2; }
echo "REIN 2.5.2 (compatibility): $V252" >> "$OUT/commits.txt"
export CANARY_REIN252="$V252" CANARY_ENG_GIT="$ENG_REAL"

echo "== canary: scenarios (REIN $REIN_SHA, Engineering $ENG_SHA)"
python3 "$HERE/lib/canary.py" "$REIN_BIN" "$ENG" "$WORK" "$OUT" "$ONLY"
CANARY_STATUS=$?

TESTS_STATUS=0
if [ -z "$ONLY" ]; then
  echo "== Engineering's own tests (from a copy)"
  python3 "$HERE/lib/eng_tests.py" "$ENG" "$(dirname "$REIN_BIN")/../lib" "$WORK" "$OUT"
  TESTS_STATUS=$?
  echo "== REIN 3.0 test selection for an Angular-shaped repo (read-only probe)"
  python3 "$HERE/lib/angular_probe.py" "$(dirname "$REIN_BIN")/../lib" "$WORK" > "$OUT/angular-selection.txt" 2>&1
  cat "$OUT/angular-selection.txt" | head -12
fi

# evidence that nothing left the machine: every git remote operation went through the local shim
SSH=$(cat "$WORK"/*/ssh.log 2>/dev/null | wc -l | tr -d ' ')
echo "== git operations served by lib/bin/canary-ssh (local bare repositories): $SSH; real ssh or network: none by construction"

AFTER_ENG=$(fingerprint "$ENG_REAL"); AFTER_REIN=$(fingerprint "$REIN_WT")
[ "$BEFORE_ENG" = "$AFTER_ENG" ] && echo "== Engineering worktree unchanged by this run" || echo "== WARNING: Engineering worktree CHANGED during the run"
[ "$BEFORE_REIN" = "$AFTER_REIN" ] && echo "== REIN worktree unchanged by this run" || echo "== WARNING: REIN worktree CHANGED during the run"

[ "${ADDED_252:-}" = 1 ] && git -C "$REIN_WT" worktree remove --force "$WORK/rein-252"
if [ -z "$ONLY" ]; then
  python3 "$HERE/lib/report.py" "$OUT"
  REPORT_STATUS=$?
else
  python3 "$HERE/lib/report.py" "$OUT"; REPORT_STATUS=$?
fi
[ "${CANARY_KEEP:-}" = 1 ] || rm -rf "$WORK"
[ "$CANARY_STATUS" = 0 ] && [ "$REPORT_STATUS" = 0 ] && [ "$TESTS_STATUS" = 0 ] && exit 0
exit 1
