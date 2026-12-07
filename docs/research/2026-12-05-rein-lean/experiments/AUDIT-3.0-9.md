# AUDIT 3.0-9 — independent read-only audit of `d9ac58a`

Scope: `git diff e4c7407..d9ac58a -- plugins tests docs/reference.md` (+ the whole `_external_digest` and its three callers in `snapshot()`).
Probe: `audit-work/probe.py` (calls `gate_cache.tree_state` on a scratch repo whose untracked `vendor` links to `outer/`).
`test_e4_round4.py`: 32 tests OK. Diff adds only one test; no assertion loosened.

## 1. F9a — fixed
Every subdirectory entry is now hashed by relative name and, for a link, its link text, whether or not it is walked
(`gate_cache.py:85-91`). Reproduced as changing identity: retarget/delete/add of a link to a later sibling, an earlier
sibling, a directory outside `outer` (same content), add/rename of an empty directory, retarget of a file link, a
middle link of an inner chain, a link in a subdirectory used as a chain hop, adding a loop, `outer/{a,b -> ../shared}`
edit under `shared` and removal of `a`, `outer/{z_real, a_link -> z_real}` edit under `z_real`, delete of `a_link`,
`a_link` replaced by a real copy, file mode `+x` (`_file_digest` hashes the x bit). 30 parent loops: 0.12 s, no hang.

## 2. Findings

### BLOCKING B1 — a link whose text is unchanged but whose resolution changes through a hop OUTSIDE `outer` is missed when its new target is already visited
`gate_cache.py:89-94`. The skipped link is identified by its *link text*, not by where it resolves. If the text
points at an intermediate link outside the walked directory, retargeting that intermediate changes what the path
loads, but neither the text nor any walked content changes.

Repro (both MISSED in probe):
```
outer/a1/dep.py  "V=a1"
outer/a2/dep.py  "V=a2"
W/ptr -> W/outer/a1          # outside outer
outer/latest -> W/ptr
repo/vendor -> W/outer       # untracked link
s1 = tree_state(repo); ln -sfn W/outer/a2 W/ptr; s2 = tree_state(repo)   # s1 == s2
```
`vendor/latest/dep.py` changes from `V=a1` to `V=a2` with identical identity. Same function serves the tracked
120000 / worktree-link caller (`:198`) and nested repositories, so all three paths are affected.
Fix: for every link entry (dirs at `:90` and files at `:102`) also hash where it resolves, e.g.
`os.path.relpath(real, target)` when inside `target`, else `real` (the absolute realpath); or simply hash `real`.
Add the repro above as a test.

No IMPORTANT or MINOR findings reproduced.

## 3. Docs / tests
`docs/reference.md` "Tree identity": "every entry of that outside directory is named (a link with where it leads)".
"Where it leads" is true only for the link text; B1 shows the resolved place is not named. Once fixed, the
sentence matches. No assertion loosened.

## 4. Verdict
F9a is fixed, but B1 is a reproduced missed change of reachable content in the same function.

**CHANGES REQUESTED**
