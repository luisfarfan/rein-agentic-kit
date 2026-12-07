# AUDIT-3.0-7 — independent audit of `863e377..d378d39`

Auditor: independent, read-only. Candidate: `e4-8/rein` detached at `d378d39`. Scratch: `e4-8/audit-work/`
(HOME, REIN_GATE_LOG_DIR, REIN_CACHE_DIR set there). `tests.test_e4_round4`: 28 tests OK (full suite not run).

## 1. `gate_cache.snapshot` (gate_cache.py:134-152)

Fixed:
- AUDIT-6 IMPORTANT-1: an untracked nested repository git cannot read now returns `None` (gate_cache.py:146-148).
  Test `test_audit6_a_nested_repository_git_cannot_read_gives_no_identity` corrupts the nested index → `""`.
- E4-7 F1: an untracked symlink resolving outside the root adds `external:<_external_digest(target)>`; `""`
  (cap) returns `None` (gate_cache.py:137-142). Reproduced: an edit behind the link moves the identity.

Reproduced edge cases (`tree_state`, wall time):

| case | result | time |
|---|---|---|
| `ln -s loop loop`, `b->c->b` loops | stable hash (realpath stays inside the root, link text hashed) | 0.09 s |
| link to `/dev/zero` | `<missing>` constant; no content to hide; no hang | 0.10 s |
| link to an outside FIFO / FIFO inside an outside dir | no hang (`_file_digest` lstat → `<special>`) | 0.09 s |
| link to missing target | `<missing>`; creating the target changes it | 0.12 s |
| link to `/` | cap hit → `None` | 3.0 s |
| outside dir containing a self-loop link | stable (os.walk does not follow links) | 0.11 s |
| `ln -s .. up`, small parent | stable across reads; edits in the parent move it | 0.10 s |
| `ln -s .. up`, parent with >2000 files | `None` on every call | — |

No hang, no time explosion, no constant that hides an edit.

### MINOR-1 — an untracked link to an ancestor of the root makes the identity self-referential
gate_cache.py:137-142. With `up -> ..` the walk of the parent includes the root's own `.git/` and `.rein/`.
Reproduction (`audit-work/up/repo`): `tree_state` = 9f03… → write `.rein/reviews/y.json` → d191… →
`git update-ref refs/rein/foo2 HEAD` → 53b2… → `touch a.py; git status` (index refresh) → 9017…. The control
repo without the link is unchanged by the `.rein/` write. So recording a review, the gate's own
`refs/rein/start` update, or an index refresh moves the tree: evidence goes stale. With a large parent the
result is `None` forever and `rein status` says "git cannot give the tree state here (not a git checkout?)"
(status.py:84), which is misleading. Fail-closed (never hides an edit), rare, and the tracked-link path
(gate_cache.py:174-180) already behaved this way before this delta. Not blocking.
Fix: when the external target is an ancestor of the root (`commonpath([target, root]) == target`), return
`None` with a specific reason, or exclude the root's subtree from the walk; make status's `None` message say
"tree identity undeterminable (unreadable nested repository or symlink target too large)".

### MINOR-2 — external-directory cap undocumented
`EXTERNAL_DIR_CAP = 2000` (gate_cache.py:31) makes the tree identity unavailable; docs/reference.md
"Tree identity" (≈line 995) does not say so. Fix: one sentence.

## 2. `affected.hidden_edits` (affected.py:673-697)
Index read once (`ls-files --stage -z`, no pathspec) into a dict keyed by exact name; `hash-object -- ./name`.
Reproduced via CLI: `b[1].py` and `-x.py` assume-unchanged and edited → both named; the unedited `b1.py`
is not. Sparse carve-out applies only with `core.sparseCheckout=true`, tags `S`/`s`, file absent — as documented.
No finding.

## 3. `status.py` HIDDEN note (status.py:76-77, 353-356, 365)
Exit code identical with and without the note (126 → 126 in the reproduction). Non-repo, unborn repo and a
corrupt `.git/index`: `rein status` exits 126 with no traceback (RuntimeError caught). Cosmetic: the note says
"differ from the commit" while the comparison is with the index; >10 names are truncated without "and N more".
Not reported as findings.

## 4. Docs and tests
"Tree identity" paragraph and the paragraph after the recogniser limits match the behaviour reproduced above
(except MINOR-2). Test delta adds four tests only; no assertion removed or loosened.

## 5. Release-candidate judgement
AUDIT-3.0-6 IMPORTANT-1, MINOR-2 (glob pathspec) and MINOR-3 (docs) are fixed; MINOR-1 (sparse) is documented.
E4-7 F1/F2/F3 fixed, F4 now surfaced by status and documented. Across AUDIT-3.0-3…6 and the documented limits
I found no known BLOCKING or IMPORTANT defect left unfixed and undocumented. Remaining items are two MINORs,
both fail-closed.

## Verdict
**APPROVED.** Nothing blocks a release candidate. MINOR-1 and MINOR-2 are recommended follow-ups.
