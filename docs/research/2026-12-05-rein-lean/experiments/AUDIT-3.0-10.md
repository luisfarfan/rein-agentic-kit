# AUDIT-3.0-10 — independent audit of `91e2438` (evidence core, release candidate)

Auditor: independent, read-only. Candidate: `rein-e2e/e4-11/rein` detached at `91e2438`.
Scope: `git diff d9ac58a..91e2438 -- plugins tests docs/reference.md` (new `_where` helper, two hash
updates in `plugins/rein/lib/gate_cache.py:72-111`, one test, one docs phrase).
Scratch: `rein-e2e/e4-11/audit-work/` (HOME, REIN_GATE_LOG_DIR, REIN_CACHE_DIR set there).
Probe: `audit-work/probe.py` (adapted from AUDIT-3.0-9's), outputs `out-local.txt`, `out-tmp.txt`, `out-var.txt`.

## 1. B1 — fixed

`gate_cache.py:96-97` (directory entries) and `:108-110` (file entries) now hash, for every link, its text
AND `_where(realpath, target)`: the fully resolved place, relative to the walked root when inside it,
absolute otherwise. A retarget of any hop (inside or outside) changes the realpath, so it changes the hash
even when the new target is already visited (dir) or the file content is identical.

Reproduced, each under all three `snapshot()` callers (untracked entry link `gate_cache.py:162-169`,
tracked 120000 link `:199-208`, untracked nested repository `:170-178` holding the link):

| case | untracked | tracked | nested |
|---|---|---|---|
| dir link via outside intermediate retargeted (B1) | changed | changed | changed |
| file link via outside intermediate retargeted | changed | changed | changed |
| dir link via inside intermediate in a subdir | changed | changed | changed |
| file link via inside intermediate in a subdir | changed | changed | changed |

## 2. Regression enumeration and stability

The full AUDIT-3.0-9 §1 enumeration (retarget later/earlier-sorting link, add/delete link, retarget outside
with identical content, add/rename empty dir, retarget file link, chain retarget middle, loop add, two paths
to a shared dir edit/remove-first, link-sorts-first edit/delete/replaced-by-copy, mode +x) plus file
edit/rename/remove: 34 cases x 3 callers = 102 checks, all **changed**.

Stability: every case computes `tree_state` twice before mutating: all 102 equal and non-empty. Same run
with the base under `/tmp` (→ `/private/tmp`) and under `$TMPDIR` in `/var/folders` (→ `/private/var`):
102/102 changed and stable each.

Full `rein gate` (repo under `/tmp`, `vendor` → outer by its `/tmp` path, an outside file pointer link):
`tree_state` identical before and after the gate and via `/private/tmp/...`; `rein status --base` shows
`test passed` on the tree; after editing an outer file, `test: no result on this tree` (stale). (Overall
status there is "missing" only because the fixture's commit modifies `flow.config.json`, unrelated.)

## 3. Adversarial pass over `_external_digest`

All **changed** under all three callers:
- 3-link chain h1→h2→h3 outside, middle retargeted to a new chain; same chain fully inside.
- file link through a retargeted directory link (outside and inside).
- directory reached twice (already visited) replaced in place by a different directory with identical
  file names, different content; second path swapped to a same-names directory; outside pointer moved
  from a visited directory to an unvisited same-names one.
- broken link via an outside pointer retargeted between two missing paths.

Bounds: a FIFO in outer and a link to `/dev/zero` return promptly (`_file_digest` gives `<special>`, `:54-55`);
30 parent-loop links (`..`) finish in under 0.4 s (visited set by realpath). No hang found.

I found no remaining missed change. Reasoning: every walked entry contributes its path relative to the
walked root; every link contributes text + final realpath; every walked directory is entered once by
realpath and its files contribute content+exec bit; unwalked (already visited) directories are named by
realpath and their content is hashed where first walked, in the same digest.

## 4. Tests and docs

- Test diff only adds `test_audit9_a_link_is_where_it_resolves_not_only_its_text` (0 removed lines); it
  covers dir and file pointers outside. `test_e4_round4.py`: 33 tests OK.
- Docs `reference.md:999`: "a link with its text and with where it resolves" matches the code.

## 5. Findings

- BLOCKING: none.
- IMPORTANT: none.
- MINOR: none reproduced. (Observation, not a finding: a link resolving outside the walked root is named by
  absolute path, so relocating the whole outer layout changes `tree_state`; this errs toward stale, which is
  safe.)

## 6. Release-candidate judgement

B1 from AUDIT-3.0-9 is closed by code and reproduction; no regression in the earlier enumeration; tree
identity is stable across repeated calls, a full gate, and symlinked-parent paths. The remaining limits are
the documented ones in `docs/reference.md` (outside directory cap 2000 files → no identity / exit 126;
ignored files, environment and toolchains outside identity; local attestation only). Given the chain
AUDIT-3.0-3 … 9 converging to this single fix, the evidence core at `91e2438` is fit as release candidate.

## Verdict: APPROVED
