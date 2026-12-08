# AUDIT 3.0-12 — candidate 333a206 (delta c9b09ea..333a206)

**Verdict: CHANGES REQUESTED**

The fix for F12a is correct and nothing regressed. The verdict is CHANGES REQUESTED only because of A1, a collision that was already in c9b09ea. Under the severity rule A1 counts as BLOCKING. It needs file contents built for the purpose, and the delta did not introduce it.

Candidate: `333a206`. Baseline: `c9b09ea`, approved in AUDIT-3.0-11.

## Findings

| # | Severity | Finding | Evidence | Location |
|---|---|---|---|---|
| A1 | BLOCKING (already in c9b09ea; not a regression) | The content of each untracked file is fed into the running hash with no length and no end marker. Two trees with the same names and the same `git status`, but different file contents, can hash to the same identity. So `rein status` can exit 0 on content that differs from what was gated. | On 333a206: `a="A"`, `b="untracked:b\0-\0Z"` mode 755 gives the same state as `a="Auntracked:b\0x\0"`, `b="Z"` mode 644 (`probe2.py`: `True`). On c9b09ea the same shape without the mode bytes collides (`probe3.py`: `True`). The delta only moves the bytes such a file must contain. Fix: hash each file separately and feed a fixed-size digest, e.g. `h.update(sha256(mode+bytes).digest())`, or prefix the length. | plugins/rein/lib/gate_cache.py:159-192 |
| A2 | MINOR | With `core.fileMode=false`, `chmod +x` on an untracked file moves the identity, but on a tracked file it does not (git's diff ignores the mode). The two kinds are inconsistent, and the comment "as git would record it" may not hold under that config (I did not verify what git records on `add`). There is no false staleness while nothing changes. | `probe2.py`: `fileMode=false untracked +x changed: True`. Stable with no change: `probe.py` `fileMode=false stable` OK. | gate_cache.py:189 |

The delta introduced no new traceback and no regression.

## Answers

1. **F12a is closed.** `+x` and `-x` on an untracked file both move the identity, and reverting restores it. The same holds for a file under an untracked directory, a file whose name contains a newline, tab, `$` and `*`, and a file inside an untracked nested repository (the nested `snapshot` uses the same code). With `chmod 000`, `os.stat` succeeds and `open` fails, so the hash gets `-\0<unreadable>`, and 000 to 100 still moves the identity. For a file deleted after the listing (I injected the removal after `ls-files --others`), `os.stat` raises `FileNotFoundError`. The existing `except OSError` (line 193) now covers the stat as well as the open, so the result is `<unreadable>` with no traceback.
2. **Stability.** Repeated calls give the same identity. It is also stable with `core.fileMode=false`. Changing only non-exec bits (644 to 600, 644 to 444) does not move it. Ambiguity: the single `x\0` / `-\0` prefix byte is unambiguous for one file. Across files, the hash is ambiguous (A1).
3. **Consistency.** Every regular-file branch now includes the exec bit, and I confirmed each one by running it. Flagged skip-worktree files go through `_file_digest` and moved. Untracked files in a nested repository moved. Tracked files in a nested repository go through its diff and moved. Files reached through an outside directory link go through `_external_digest` and `_file_digest`, and moved. I found no branch where `chmod +x` leaves the identity unchanged under default config. I did not build a submodule fixture: it reuses the nested `snapshot`, so I reasoned about it rather than ran it.
4. **The new test.** In a copy of c9b09ea with the new test file, it fails at `assertNotEqual`. On 333a206 it passes; `test_e4_round4.py` ran 35 tests, all OK. Its assertion is sound: 644 vs 755, plus the revert check.
5. **docs/reference.md.** Every claim I tested holds. `chmod 444` does not move the identity, on a tracked file or an untracked one (from 644). `touch` (`utime`) on both kinds does not move it. Creating an empty directory does not move it. The "content and the executable bit of every untracked file" claim is true. I did not test ownership or extended attributes empirically. The code never reads them: only `st_mode & 0o111` and the bytes are hashed.
6. **One level further.** The only shape I reproduced outside the documented limits is A1, and it was already there. I found nothing new in this delta.

## What I ran

All runs were in copies extracted with `git archive` under `audit-work/`. I made no writes to the repository and ran no full suite.
- `probe.py` and `probe2.py` were run against both SHAs: a chmod/touch/mkdir/fileMode/flagged/nested/outside-link matrix, a race injected by wrapping `gitcmd.out`, and the crafted collision.
- `probe3.py` reproduced the collision on c9b09ea.
- `python3 -m unittest discover -s tests -p 'test_e4_round4.py'` was run on both copies, and on c9b09ea with the new test file copied in.

## What I did not verify

- End-to-end `rein gate` / `rein status` for A1. I asserted equality of `tree_state` only.
- A submodule fixture.
- Ownership and xattr changes, and Windows / non-POSIX filesystems.
- What git records for the mode on `git add` under `core.fileMode=false`.
