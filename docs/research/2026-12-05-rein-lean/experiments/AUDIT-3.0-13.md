# AUDIT 3.0-13: independent review of c9b09ea..16918ba

**Verdict: APPROVED**. Candidate: `16918ba`. Delta reviewed: 333a206 and 16918ba (`plugins/rein/lib/gate_cache.py`, `tests/test_e4_round4.py`, `docs/reference.md`).

A1 from AUDIT-3.0-12 is closed and F12a stays closed. No regression and no new traceback was found. I found no BLOCKING or IMPORTANT finding.

## Findings

| ID | Severity | Finding | Evidence | Location |
|---|---|---|---|---|
| A1 (prior) | closed | Every entry is now `sha256` over length-prefixed parts, and a fixed 32-byte digest of it goes into the outer hash. The prefix sections are fixed size: `head:` plus the 40-hex SHA or `unborn` and `\n`, then `status:` plus a 32-byte digest, then `diff:` plus a 32-byte digest. | Both earlier collision shapes give different states on 16918ba (`probe13.py`: `False`, `False`). On c9b09ea the c9b09ea shape still collides (`True`). | gate_cache.py:78-85, 136-221 |
| M1 | MINOR, pre-existing | Inside `_external_digest` the inner hash is still a NUL-delimited token stream with no lengths. A file named `link:...` or a `link:` digest from a loop link that `realpath` does not resolve could in theory be read as a different token sequence. I did **not** reproduce a collision. NUL cannot appear in names or link text, so building one needs a loop-link digest and crafted names. | Reading only. | gate_cache.py:88-120 |
| M2 | MINOR, pre-existing | git does not list an untracked FIFO, so the FIFO is not in the identity. It is also never opened, and there is no traceback. | `probe13b.py`: `git status` output is empty and the state does not move (same on c9b09ea). | gate_cache.py:144 |
| M3 | MINOR, pre-existing, not a hole | When a nested repository's `.git` is unreadable (chmod 000), git does not return None. It lists the files inside as plain untracked files (`n/f`), and those files are hashed. Their content is still covered. | `probe13b.py`: same on both commits. | gate_cache.py:180-186 |

## Answers

1. **A1 closed.** The prefix sections are each fixed size, and the sections and entries all have fixed length. Inside an entry, the parts are length-prefixed. A marker (`<gone>`, `<dir>`, `<special>`, `<unreadable:x|->`) cannot equal 64-hex. A file whose bytes are the text `<unreadable:->` hashes differently from a file that really is unreadable (`True`). A name containing a newline (`a\nb`) differs from two files `a` and `b` (`True`). The only residual ambiguity is the inner stream of `_external_digest` (M1), which I did not reproduce.
2. **Behaviour preserved.** I ran these cases on both commits with the same result: inside, dangling and loop untracked links give a state; outside-link content changes move the identity; an outside directory over the cap gives None; a readable nested repository gives a state; a file deleted between the listing and the read gives no traceback (it gets `<gone>`); a tracked outside link moves; a worktree-only link plus assume-unchanged moves; an untracked file in a submodule moves. No case went from None to a state or back. `files` keeps its meaning: it was already `_file_digest(path)` for untracked paths, and only the old `<unreadable>` became `<unreadable:x|->`. `changed_between` and `changedDuringRun` only compare values, so their callers are unaffected. `commonpath` gets two absolute realpaths, so it raises no ValueError on POSIX. `readlink` and `realpath` stay inside the same `try/except OSError` as before. `_file_digest` catches the open error itself.
3. **F12a closed:** 644 to 755 moves the identity, and so does 000 to 100 (both `True`; both were `False` on c9b09ea). **F11a closed:** an outside hop retargeted from `A` to `B` inside the tree moves the identity (`True`).
4. **Stable.** Repeated calls give the same identity, `/tmp` and `/private/tmp` give the same identity, and there is no movement when nothing changes.
5. **Tests.** With the new `test_e4_round4.py` on c9b09ea, both new tests FAIL. On 333a206 only `test_audit12_...` fails (on the 333a206 shape). On 16918ba all 36 tests pass. The diff only adds tests; no existing assertion was changed or removed.
6. **Docs are true.** These were checked: under the default config, `chmod +x` on a tracked file moves the identity; with `core.fileMode=false`, `chmod +x` on a tracked file does not move it, but on an untracked file it does (matching the "of a tracked file" wording); `chmod 444` plus `touch` leaves the identity unchanged for a tracked file and for an untracked one; `mkdir` of an empty directory leaves it unchanged.
7. **One level further.** Beyond the documented limits I reproduced nothing new. M2 is the only pre-existing shape I reproduced. A FIFO is not code a check loads as bytes.

## What I ran

All of it ran in the scratch directory `audit13-work/`, on extracted copies of c9b09ea, 333a206 and 16918ba:
- `python3 -m unittest discover -s tests -p 'test_e4_round4.py'` on 16918ba, and on c9b09ea and 333a206 with the new test file copied in.
- `probe13.py`, `probe13b.py` and an inline check of tracked-file permissions, each run with `python3 -I` against 16918ba and c9b09ea.

## Not verified

- An end-to-end `rein gate` / `rein status` run. I compared `snapshot` / `tree_state` only.
- A device file (`<special>` path), behaviour on Linux, and a collision through the inner stream of `_external_digest` (M1).
- The full test suite.
