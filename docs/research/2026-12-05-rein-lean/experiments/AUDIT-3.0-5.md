# AUDIT 3.0 — round 5 (delta 2e9b148..63213d1)

Auditor: independent, read-only. Candidate: worktree `rein-e2e/e4-5/rein` at `63213d1`.
Scratch: `rein-e2e/e4-5/audit-work-2/` (HOME, REIN_GATE_LOG_DIR, REIN_CACHE_DIR set there).
Tests run: `tests.test_e4_round4`, `tests.test_p0.ReviewBase` — 28 tests OK (53 s).

## Verdict: CHANGES REQUESTED

One BLOCKING finding (N04 fix, `affected.hidden_edits`). F1, F2, F3, N01, N05, N09, N12 are fixed.

## Findings

### B1 — BLOCKING: `hidden_edits` misparses `git ls-files -v` and treats sparse checkouts as mass deletions
`plugins/rein/lib/affected.py:663-675`, consumed by `affected.changed_files` (`:659`) and `gate.required_changes` (`plugins/rein/lib/gate.py:397-404`).

1. **Quoted paths.** `git ls-files -v` without `-z` C-quotes names with non-ASCII/special bytes
   (`core.quotePath`). `entry[2:]` keeps the quotes and octal escapes, `os.path.lexists` is False, so the
   file is reported as changed AND deleted even when untouched. Review can never cover it: an APPROVED
   review becomes impossible.
   ```
   git init q; printf x > "naïve.txt"; printf y > "a b.txt"; git add -A; git commit -m i
   git update-index --assume-unchanged "naïve.txt" "a b.txt"
   affected.hidden_edits(q)        -> ['"na\\303\\257ve.txt"']     (file unedited)
   git checkout -b feat; add c.py; commit
   rein review record --verdict APPROVED --reviewer codex-auditor --base main --files c.py "naïve.txt"
   -> refused to record: APPROVED does not cover every file changed since the base ...: missing "na\303\257ve.txt"
   ```
2. **Sparse checkout.** Sparse checkout sets skip-worktree on every file outside the cone, and those files
   are absent from disk by design. Every one is now part of the change and listed as deleted.
   ```
   repo with keep/a.txt + big/f1..f3000.txt + "big/naïve file.txt"; git sparse-checkout set keep
   git ls-files -v | grep -c '^S'                  -> 3001
   affected.hidden_edits / changed_files            -> 3001 files, 60 s wall
   gate.required_changes(sp,'main')                 -> 3002 files, 3001 deleted, 28 s
   rein status --base main --json                   -> 67 s (was <1 s)
   ```
   So a sparse checkout is reported as thousands of deleted files: they go to risk classification and to
   review coverage (an APPROVED review has to list all of them; the quoted one can never be listed).
3. **Cost.** Two `git` subprocesses per flagged file (rev-parse + hash-object): about 10-20 ms per file.

Suggested fix: use `git ls-files -v -z` (or `ls-files -z -t` along with `--format`) and split on NUL. Skip
skip-worktree entries that are absent while `core.sparseCheckout` is on, or that `git sparse-checkout`
excludes. Absence under skip-worktree is how sparse checkout works, not a deletion. Batch the content
comparison: `git ls-files -s -z` for the index blobs, one `git hash-object --stdin-paths`, and an
`lstat`/mtime pre-check. Add tests for a non-ASCII name, a sparse checkout (no phantom files) and an
untouched flagged file.

### M1 — MINOR: the 400-char cap can hide a pytest summary padded to the terminal width
`plugins/rein/lib/gate_run.py:415-421`. pytest pads its `=== N failed ... ===` line to the terminal width
(`COLUMNS`). Above 400 columns, the line is dropped. On its own that gives `unrecognised`, which is safe. With a
chain whose exit code is swallowed and a short summary from another runner, it is a false green:
```
out = "Ran 3 tests in 0.1s\n\nOK\n" + "="*250 + " 1 failed, 2 passed in 0.12s " + "="*250
reported_failure(out) -> False ; tests_observed(out) -> 'counted'
```
(Shown on the function: pytest is not installed here. The padding is pytest's documented behaviour.) This
needs a swallowed exit code plus a chain, which the docs already list as uncertified territory. The docs
claim "no runner's summary is longer" is not quite true. Fix: strip leading/trailing `=` padding before
applying the length cap, or cap only the part after the padding.

### M2 — MINOR: N01 false negative with `--nocapture`
`gate_run.py:436-443`. A test that prints a line `running 2 tests` under `--nocapture` raises the
`running` count, and an honest run gives `unrecognised` (reproduced with a synthetic cargo transcript). This
only fails closed. `gate.testEvidence` is the way out, so it can be documented.

## Verified fixed
- **F1**: The cap bounds the backtracking. Adversarial ≤400-char lines of `1 passed, ` groups: 10 MB in 1.9 s, 100 MB in 16 s (linear).
  10 MB made of very long lines: 0.02 s. `gate.testEvidence` still reads the full output (`gate_run.py:454`).
- **F2**: `clear_named_start` was removed and nothing deletes `refs/rein/start-named`. Status shows the note
  whenever the ref exists (`status.py:339-341`). The `test_p0.ReviewBase` assertion now checks that the note
  is present after APPROVED and after the start moves (passes). `reference.md:1080-1083` and
  `migration-3.0.md:92` match the code, and no stale "until a review" wording remains.
- **F3**: `certifies` now rejects an answer that names a change when none was asked for, and accepts a
  change-less answer for any change. Covered by a test.
- **N01**: Doc-tests, `running 0 tests` and bench output (`test result: ok. 0 passed; ... N measured`) are all
  balanced. Getting around it needs a test that writes a forged `test result:` line straight to stderr,
  which falls under the documented "script prints a summary".
- **N05**: `renderWaived` is logged (`bin/rein:408`), and status adds a limit when the latest green run on the
  tree waived the render.
- **N09**: `gate_log.append` returns False, and the gate prints that the run could not be recorded (test passes).
- **N12**: Untracked symlinks are hashed by their target text, and non-regular files as `<special>`. git does
  not list FIFOs or devices as untracked, so `_file_digest` never opens one (checked with `mkfifo`).
- **Unborn repo**: gate exits 0 and status exits 126 by design, as the new test states. No change is needed.
- **Tests**: The only removed assertion is the intended F2 inversion. No assertion was loosened. `canary.py`
  adds a stand-in test command, which a full gate now requires.

Minors alone would not block approval. B1 does.
