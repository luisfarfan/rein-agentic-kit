# AUDIT 3.0-6 — delta 63213d1..863e377 (candidate 863e377)

Auditor: independent, read-only. Scratch: `audit-work/` (HOME, REIN_GATE_LOG_DIR, REIN_CACHE_DIR inside it).
Harnesses: `audit-work/h.py` (`affected.hidden_edits` + `gate.required_changes` + `risk.risky_files`),
`audit-work/s.py` (`gate_cache.snapshot`), `audit-work/t.py`, `t2.py` (`gate_run` recognisers).
`python3 -m unittest tests/test_e4_round4.py`: 24 tests OK. No assertion removed or loosened in the delta
(the test diff only adds tests).

## What is fixed (reproduced)

- Non-ASCII hidden name (`src/ñandú.py`, skip-worktree): untouched → not reported; edited → reported. Fixed.
- Real sparse checkouts (3000 excluded of 6001, `git clone --no-checkout` + `sparse-checkout set`), cone and
  non-cone: `hidden_edits` = [] in 0.03-0.04 s; `snapshot` 0.16 s. Previous blocker fixed.
- Risky hidden + edited (`auth/permissions.py`, assume-unchanged) → in files, risky. Hidden + deleted without
  sparse → in `files` and `deleted`, risky. Mode-only change, FIFO, link to `/dev/zero`: reported, no hang.
- Nested untracked repo: edit to tracked file, new untracked file, and an edit in a repo nested in the nested
  repo all change `state`. Ignored files in the nested repo are not hashed (same rule as the outer tree).
  A dir that is not a repo root is never listed as one entry (empty dir: not listed; only-ignored: not listed;
  broken `.git` dir or dangling `.git` file: git lists the files individually, edits change state).
- `gate_run`: 5 MB single lines (spaces, tabs, `ok  \t` repeats, `Ran 1 tests in ` repeats, go coverage, ANSI,
  digits, mocha/vitest/node prefixes) each 0.2-0.4 s; 1000 lines of 999-char `1 a, ` / jest / vitest groups
  0.08 s. Failure after a 5 MB line found; padded pytest failure line (~1000 chars) found. No false green seen.

## Findings

### IMPORTANT-1 — a nested repo git cannot read is hashed as a constant (fail-open tree identity)
`plugins/rein/lib/gate_cache.py:140-141`. When `snapshot()` of the nested repo returns None, the outer state
gets the constant `nested:<unreadable>`, so later edits inside it never change the state. Elsewhere the
module's rule is "no attestation is better than a guess" (`return None`, line ~170).
```
git init c; ...commit; git init c/v; echo v>c/v/v.py; commit in c/v
echo junk > c/v/.git/index        # git -C c/v status -> rc 128
python3 s.py c  -> bd0fd89714e7 [] 0
echo evil>>c/v/v.py; python3 s.py c  -> bd0fd89714e7   (unchanged)
echo evil2>c/v/w.py; python3 s.py c  -> bd0fd89714e7   (unchanged)
```
It needs a nested repo whose own git fails (corrupt index, `safe.directory`/ownership refusal), so a green
gate stays fresh while code the checks may load changes. Fix: `return None` (no attestation) when
`_is_repo_root` is true and the nested snapshot is None, or fall back to `_external_digest(path)`.

### MINOR-1 — `core.sparseCheckout=true` hides the deletion of any skip-worktree file, in-cone or not
`plugins/rein/lib/affected.py:671-679`. Every absent `S`/`s` entry is skipped once the config is true; it does
not check that the sparse patterns actually exclude the path. Also, the docs say "the files a sparse checkout
leaves out", but the code skips every absent skip-worktree file.
```
# synthetic: no sparse-checkout file at all
git config core.sparseCheckout true; git update-index --skip-worktree auth/permissions.py; rm auth/permissions.py
python3 h.py r4 -> hidden [] files [] deleted [] risky []
# real cone checkout (keep/): file inside the cone
git update-index --skip-worktree keep/auth/permissions.py; rm keep/auth/permissions.py
python3 h.py cone -> hidden [] files [] deleted [] risky []
```
How serious: the tree identity still holds. `snapshot` keeps the entry as `flagged` (digest `<gone>`), so the
state differs from the clean tree. The deletion cannot reach a commit: `git commit -a` reports nothing to
commit, and a `git rm` would show in `base...HEAD`, where it is classified and reviewed. The only effect is
that a gate can pass, with no review required, on a working tree where the checks ran without that risky
file, and that tree cannot be committed as is. Not blocking. Fix: skip an absent entry only when
`.git/info/sparse-checkout` exists and its patterns exclude the path (cone: the path is not under a listed
directory; non-cone: match the patterns). Otherwise report it as deleted.

### MINOR-2 — the per-file `ls-files --stage -- <name>` treats the name as a glob pathspec
`plugins/rein/lib/affected.py:681`. With tracked `a-.py` and hidden `a?.py`, the first entry returned is
`a-.py`:
```
untouched a?.py           -> hidden ['a?.py']   (false positive)
a?.py set to a-.py content -> hidden []          (edit missed; snapshot state still changes)
```
Fix: `git --literal-pathspecs` or a `:(literal)` prefix. Better: read `ls-files --stage -z` once into a dict
(this also removes the N subprocesses for N assume-unchanged files).

### MINOR-3 — docs
`docs/reference.md` ~1058: "the files a sparse checkout leaves out are not edits" claims more precision than
the code has (see MINOR-1). The nested-repo paragraph does not say that ignored files inside it are not part
of the identity, or what happens when the nested repo is unreadable (IMPORTANT-1). The line-cap text matches
`_found` (pytest/jest/vitest ≤1000; the rest read the whole output). Verified.

## Verdict

**CHANGES REQUESTED.** The previous BLOCKING (`hidden_edits` names, sparse checkouts, cost) and the E4-6
items P01/P02/P03/P05/P06 are fixed, with no regression in the recognisers. No remaining item is BLOCKING.
IMPORTANT-1 should be fixed before release, but it does not block a release candidate on its own. The minors
do not block.
