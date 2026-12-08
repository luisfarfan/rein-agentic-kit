# AUDIT 3.0-14: independent review of the private-index fix in `rein status`

**Verdict: APPROVED**. Base: `86397d6` (`main`, REIN 3.0.0 as merged). Delta reviewed, before it was committed:
`plugins/rein/lib/status.py` (`read_only_git`) and `tests/test_p0.py` (`test_C7_...`). One bounded review of
this fix by a reviewer that did not write it; not a new audit of the tree identity.

## What was wrong

`rein status` points git at a private copy of `.git/index` so that a read never writes to the repository. The
copy was made with `shutil.copyfile`, so its modification time was the time of the copy. Git trusts the stat
info of an index entry only when the file is older than the index file, and compares the content of a file
written in the same second ("racy git"). With a copy stamped later, a tracked file edited at the same size in
the second the real index was written looked unchanged: `rein status` answered `evidence stands` (exit 0) for
a tree whose content had changed. `rein gate` reads the real index and was not affected.

Found by the publish run of tag `rein--v3.0.0` on Linux, Python 3.9 (run 47978913289):
`test_C6_a_tracked_file_under_dot_rein_is_part_of_the_tree` failed once; the same commit had passed `ci` twice.
The publish job stopped there: nothing was built or uploaded.

## What the reviewer ran (macOS, APFS, git 2.55.0)

- A tracked file rewritten at the same size in the second of `git add`, then `git status --porcelain` with
  `GIT_OPTIONAL_LOCKS=0` and `GIT_INDEX_FILE` set to a copy of the index: copy made with `copyfile` → `M  impl.py`
  (the worktree edit is missed); copy with the index's time restored (`os.utime(ns=...)`) → `MM impl.py`; the
  real index → `MM impl.py`. The fixed copy answers as git does on the real index.
- `test_C7` and `test_C6` three times each on two copies of the repo: with the fix, OK three times; with the
  `status.py` of `86397d6`, `test_C7` fails three times with `AssertionError: 0 == 0` (the false green).
- `core.splitIndex=true` with a shared index: a copied index still reports the edit.
- No other place in `plugins/rein/lib` copies or substitutes an index.

## Findings

| ID | Severity | Finding |
|---|---|---|
| M1 | MINOR | `test_C7` skips, rather than fails, when a machine cannot write two files and an index within one second in five tries. It can never pass wrongly; a skip would only show in the unittest summary. |

## Not verified by the reviewer

Linux (ext4, tmpfs) and Python 3.9 at runtime; a git built with nanosecond comparison (`USE_NSEC`), read from
the code only: `os.utime(ns=...)` copies the full nanosecond time. Sparse index, fsmonitor, the untracked
cache, `core.trustctime` and submodules were not exercised; the fix changes only the copy's time. The
reviewer's own full-suite run was on a copy without `.git` and is not comparable; the full suite on the real
worktree is in section 13 of `REIN-3-FINAL-CERTIFICATION.md`.
