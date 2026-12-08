# AUDIT 3.0-8 -- independent read-only audit of e4c7407

Candidate: worktree `rein-e2e/e4-9/rein`, detached at `e4c7407`. Delta reviewed:
`git diff d378d39..e4c7407 -- plugins tests docs/reference.md`. Scratch: `e4-9/audit-work/` (HOME, REIN_GATE_LOG_DIR,
REIN_CACHE_DIR set there). Scripts: `audit-work/repro.sh`, `audit-work/repro2.sh`.

## Scope check
`--stat -- plugins`: `bin/rein` (+5), `lib/gate_cache.py` (+21/-7), `lib/gate_run.py` (+2), `lib/status.py` (+2/-1).
Every hunk serves F8a, F8b or N2/N3. Tests: +61 lines in `tests/test_e4_round4.py`, zero removed lines, so no
assertion was loosened. `python3 -m unittest discover -s tests -p 'test_e4_round4.py'`: 31 tests OK.

## 1. `_external_digest` (gate_cache.py:72-100)
Reproduced with the module directly (`tree_state`):
- Loop (`o/loop -> o`) plus a link back to the repository root (`o/back -> repo`): terminates, 0.12 s; state stable
  across `git status` and across a full gate (gate 0, status 0). Each real directory is visited once.
- Outside dir containing `root -> /`: returns "" (no identity) in 0.96 s; direct `vendor -> /`: "" in 0.42 s.
  `os.walk` is a generator and the cap check is per file, so it stops at file 2001, not after walking everything.
- Dangling link, FIFO, link to a FIFO, link to `/dev/zero` inside the outside dir: finishes in 0.09 s, no block
  (`_file_digest` lstat/`S_ISREG` guard returns `<gone>`/`<special>`).
- Edit reachable only through a directory link inside the outside dir (`o/l -> e`, edit `e/x`): state changes.
- 2001 files: "" and a full gate exits 126.

## 2. Staged loop (gate_cache.py:187-196)
- 20 000 tracked files: 0.34-0.38 s at e4c7407 vs 0.25 s with the d378d39 `gate_cache.py` (about +0.1 s, one lstat per
  entry). Acceptable.
- Tracked path that is a link to something inside the root (tracked link `al -> auth.py`; tracked file turned into a
  link to an inside directory): not treated as external (commonpath check), inside content is covered by the
  diff/status (`T auth.py`); editing the target changes the state. Correct.

## 3. noIdentity (gate_run.py:579-580, bin/rein:392-396, status.py:84-85)
- Git checkout with an unreadable nested repository: `rein gate --base HEAD~1` exit 126, `SETUP: the tree has no
  identity ...`; `rein status` exit 126 with the same NO_IDENTITY text.
- Directory that is not a checkout: gate 0 (PASS) as before (`is_git` false, no flag).
- `--tier task` on the same no-identity tree: 0 (unchanged, by design: `tier != "task"`).
- Unborn repository: gate 0, status 126 (as specified; snapshot of an unborn repo is not None).
- Override only applies when `checks["exit"] == 0`, so failures keep their own exit code.

## 4. Docs
"Tree identity" paragraph (docs/reference.md:995-1001) matches the code: working-tree-only links, links inside the
outside directory followed each directory once, 2000-file cap -> no identity -> status 126, full gate 126 with the
quoted reason. No mismatch found.

## Findings
- BLOCKING: none.
- IMPORTANT: none.
- MINOR (observation, no defect reproduced): an outside directory that links back into the repository root hashes the
  root again including `.git/` internals (gate_cache.py:84-99). Stable in my runs (git status, full gate), but any
  `.git` write between the two snapshots (e.g. a check that runs `git gc`/`git fetch`) would surface as
  `treeChanged`, which is fail-safe. Optional fix: skip directories whose realpath is inside `real_root` (already
  covered by the main snapshot) when walking an outside target.

## Verdict
APPROVED. F8a, F8b and N2/N3 are fixed and reproduced as fixed; no regressions found in the delta; nothing blocks
`e4c7407` as a release candidate.
