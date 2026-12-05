#!/bin/bash
# setup_run.sh <run_id> <arm A|B|D|E> <base_sha> <repo> [<repo2> <base_sha2> ...]
# Builds an isolated run dir with clones that hold history only up to the base commit, a sibling
# pinned Engineering copy (no openspec, no git), PROXIMA's generated rules/skills/commands (REIN entry
# and REIN skills only for arm D), and installed dependencies. Nothing here is timed.
set -euo pipefail
run=$1 arm=$2; shift 2
SB=$HOME/Developer/sandbox/bench
REALROOT=$HOME/Developer/products/proxima
R=$SB/$run
[ -e "$R" ] && { echo "run dir exists: $R" >&2; exit 1; }
mkdir -p "$R"
ln -s "$SB/_engineering" "$R/proxima-engineering"
while [ $# -ge 2 ]; do
  base=$1 repo=$2; shift 2
  REAL=$REALROOT/$repo
  tmp=$(mktemp -d "$SB/.tmp.XXXX")
  git init -q "$tmp/src"
  git -C "$tmp/src" fetch -q "$REAL" "+refs/remotes/origin/develop:refs/heads/od" "+refs/heads/develop:refs/heads/ld" 2>/dev/null \
    || git -C "$tmp/src" fetch -q "$REAL" "+refs/remotes/origin/develop:refs/heads/od"
  git -C "$tmp/src" cat-file -e "$base^{commit}"
  git -C "$tmp/src" update-ref refs/heads/bench-base "$base"
  git -C "$tmp/src" bundle create -q "$R/$repo.bundle" bench-base
  rm -rf "$tmp"
  git clone -q -b bench-base "$R/$repo.bundle" "$R/$repo"
  ( cd "$R/$repo"
    git remote rename origin bundle
    git branch -q develop "$base"
    git update-ref refs/remotes/origin/develop "$base"
    git checkout -q -b candidate
    # the clone must hold nothing after the base
    [ "$(git rev-list --all | wc -l)" -eq "$(git rev-list "$base" | wc -l)" ]
    mkdir -p .claude
    # PROXIMA rules as Engineering generated them at the base date (tags from the base CLAUDE.md)
    ENGR=$REALROOT/proxima-engineering
    bdate=$(git log -1 --format=%cI "$base")
    ec=$(git -C "$ENGR" rev-list -1 --before="$bdate" origin/main)
    tags=$(git show HEAD:CLAUDE.md 2>/dev/null | sed -n 's/^Tags de este repo: `\(.*\)`.*/\1/p' | tr ',' ' ')
    mkdir -p .claude/rules
    for d in _all $tags; do
      git -C "$ENGR" archive "$ec" "rules/$d" 2>/dev/null | tar -x --strip-components=2 -C .claude/rules || true
    done
    if [ "$arm" = D ]; then cp "$SB/_engineering/rules/rein-entry/"*.md .claude/rules/; fi
    echo "rules from engineering $ec ($bdate) tags: _all $tags" > "$R/.rules-source-$repo"
    [ -d "$REAL/.claude/commands" ] && [ ! -e .claude/commands ] && cp -R "$REAL/.claude/commands" .claude/commands
    if [ -d "$REAL/.claude/skills" ]; then
      mkdir -p .claude/skills
      for s in "$REAL"/.claude/skills/*; do
        n=$(basename "$s"); case $n in rein-*) continue;; esac
        [ -L "$s" ] && continue
        cp -R "$s" ".claude/skills/$n"
      done
    fi
    # keep copied harness files out of commits
    printf '.claude/rules/\n.claude/skills/\n.claude/commands/\n.testmondata\n' >> .git/info/exclude
    mise trust -q >/dev/null 2>&1 || true
    if [ -f uv.lock ]; then UV_NO_PROGRESS=1 uv sync --frozen -q; fi
    if [ -f pnpm-lock.yaml ]; then pnpm install --frozen-lockfile --offline --silent; fi
  )
done
mkdir -p "$R/.testmon-seeds"
echo "$R"
