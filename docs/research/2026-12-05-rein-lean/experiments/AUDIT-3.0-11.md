# AUDIT 3.0-11 — F11a fix (tree identity records where every link resolves)

**Verdict: APPROVED**

Candidate: `c9b09ea` (delta `91e2438..c9b09ea`). Reviewer did not write the code; no repository file was edited.

## Findings

| # | Severity | Finding | Evidence | Location |
|---|----------|---------|----------|----------|
| 1 | MINOR | The regression test's `tracked=True` subtest never reaches its assertion on 91e2438: cleanup (`shutil.rmtree(root)`) is not in a `finally`, so after the `tracked=False` failure the second subtest dies with `FileExistsError` in `self.local()`. The test still fails on the old code (good), but it does not prove the tracked branch was broken before, and it covers only H1 (absolute, directory). My shape matrix (below) covers the tracked branch and H1c/H2/H3/H5 instead. | run of test module on 91e2438: `FAIL (tracked=False)` + `ERROR (tracked=True) FileExistsError .../p0-*/local` | tests/test_e4_round4.py:422-442 |
| 2 | MINOR | When an in-tree link is retargeted during a run, `treeChanged` is set but `changedDuringRun` names nothing: the new `to:` bytes go into `state` only, not into `files` (`files[name]` stays `link:<text>` or is unset for in-tree tracked targets). This is a diagnostic issue only. The run is still not certified. | code read | gate_cache.py:167,192,207-213; gate_run.py:584 |
| 3 | MINOR (pre-existing, not in delta) | A link to untracked content under `.rein/` (`cur -> .rein/x`) keeps its identity when that content changes, because REIN's own untracked state is excluded on purpose. This is the same class as the accepted git-ignored exclusion, and a check would have to load code from REIN's state directory. | matrix row `.rein target track=False changed=False` on both SHAs | gate_cache.py:133-135,157 |
| 4 | MINOR | The commit also deletes `docs/research/.../proxima-canary/rerun-d378d39.log` (463 lines). The brief does not mention this. It does not affect the code. | `git diff --stat 91e2438..c9b09ea` | — |

No BLOCKING or IMPORTANT finding.

## Answers

1. **F11a closed.** Each shape was tested both untracked and tracked (mode 120000). The worktree-only shape (a tracked regular file replaced by a link) was tested separately. On 91e2438 every F11a shape keeps its identity. On c9b09ea every one changes:
   - H1 (absolute, directory)
   - H1c (relative text)
   - H2 (file link)
   - H3 (chain with the middle retargeted)
   - H5 (in-tree → in-tree link → outside link → in-tree)
   - worktree-only link at a tracked path (91e2438 `changed=False`, c9b09ea `changed=True`)

   In both branches, `_where(realpath(path), real_root)` is hashed for every link, whether or not the final target is inside the root.
2. **No false staleness observed.** The identity is the same across two calls, and on c9b09ea nothing changes it when nothing on disk changes, for:
   - a dangling link
   - a two-link loop
   - a link to itself
   - a link to `/dev/null`
   - a repository under `/tmp` (logical `/tmp/...` and physical `/private/tmp/...` give the same identity)

   The test module itself runs under `/var/folders` → `/private/var/folders`.

   `_where` takes both arguments as realpaths, so how `root` is spelled does not matter. When the target is inside the root it is hashed as a relative path. A dangling link whose target later appears does change the identity, which is correct.

   **Hash delimiters:**
   - Untracked branch: `untracked:<rel>\0link:<text>\0to:<where>\0`
   - Tracked branch: `to:<raw>\0<where>\0`

   POSIX paths and link texts cannot contain NUL, so link text cannot forge the `to:` field. The fields cannot run into each other.
3. **No new crash path.** `os.path.realpath` (non-strict) and `os.path.relpath` on two absolute paths do not raise for loops, dangling links or special files. The matrix shows no exception for any of these on either SHA. The new tracked-branch line is outside the `try` block, but nothing on it raises in these cases.
4. **Regression test.** The module passes on c9b09ea (34 tests OK) and fails on 91e2438 with the new test file copied in. The assertion is the right one: identity stable before the change, different after retargeting the outside link. Caveat: see finding 1.
5. **Docs.** "where every link in the working tree resolves" in docs/reference.md is accurate. It covers untracked links, tracked links and tracked paths that are links only in the working tree. Git-ignored links are excluded, as stated elsewhere.
6. **One level further.** I tried links that pass through an outside directory and come back into the tree:
   - a dangling link whose target appears later: caught
   - devices and loops: stable
   - `.rein/`-targeted links: finding 3, pre-existing, same class as the accepted exclusions

   I found no new zero-config shape in which content loaded through a link changes while the identity stays the same.

## What I ran

- `git archive` of c9b09ea and 91e2438 into `audit-work/`. Ran `python3 -m unittest discover -s tests -p 'test_e4_round4.py'` in each copy (91e2438 with the new test file copied in).
- `audit-work/shapes.py`: the shape and stability matrix above, run against `gate_cache.tree_state` on both SHAs.
- Read `snapshot`, `_where`, `_external_digest`, `_file_digest`, `changed_between`, and the caller in gate_run.py.

## Not verified

- End-to-end `rein status` exit codes. I tested `tree_state` / `snapshot` directly.
- The full test suite.
- Linux behaviour.
- Bind mounts or volume swaps.
- Very deep link chains (ELOOP behaviour of realpath beyond the cases above).
