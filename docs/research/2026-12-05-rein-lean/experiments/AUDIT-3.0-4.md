# AUDIT 3.0 round 4: delta ded60ad..2e9b148

Auditor: independent, read-only. Candidate: `~/Developer/labs/agents/rein-e2e/e4-5/rein` @ `2e9b148`.
Scratch work: `~/Developer/labs/agents/rein-e2e/e4-5/audit-work/` (`env.sh`, `b1.sh`, `k.sh`, `ib.sh`,
`k7.py`, `probe.py`, `redos.py`, `dos.sh`). HOME, `REIN_GATE_LOG_DIR`, `REIN_CACHE_DIR` all pointed inside it.

**Verdict: CHANGES REQUESTED** (1 IMPORTANT regression of a claimed fix: I2 / regex linearity; 1 IMPORTANT design gap in B1).

## Findings

### F1 IMPORTANT: the pytest and jest summary recognisers are quadratic, not linear (I2 not fixed)

`plugins/rein/lib/gate_run.py:367-368` (`_PYTEST`, `_JEST`), used at `:371` and `:383-384`; the docstring at `:411`
claims "Every pattern here is linear". `^(?:=+ )?(?:\d+ [a-z]+, )*N passed(?:, \d+ [a-z]+)* in ...`: the leading and
trailing repetitions overlap on `N passed, ` units, so a line of k units backtracks O(k^2). The output is not capped
before matching, and the match runs in-process with no timeout (the command's own timeout has already ended).

Reproduction (`redos.py`, direct):
```
"1 passed, " * 1000  (10 KB)  tests_observed 0.03s
"1 passed, " * 4000  (40 KB)  0.53s
"1 passed, " * 8000  (80 KB)  2.14s
"1 passed, " * 50000 (500 KB) 86.95s
"1 failed, " * 8000            reported_failure 2.15s
"Tests: " + "1 passed, " * 8000  1.13s   (_JEST)
```
End to end (`dos.sh`): a test command `print("1 passed, " * 30000)` (300 KB, one line), `rein gate --base main` ->
126 after **31.3 s** of CPU in the regex. 1 MB of such output is ~5 minutes; a log line of `N word, N word, ...` is
enough (no runner needed). Not a false green, but the audit asked for linear recognisers and the code claims it.

Fix: match per line after a cheap guard (`" in "` / `" total"` present, line length cap, e.g. 512 chars), or make the
repetitions atomic (`(?>...)`/possessive `*+`, Python >= 3.11) or non-overlapping (parse the comma-separated counts
with `split(", ")` instead of a regex). Add a timing regression test with a >=200 KB adversarial line.

### F2 IMPORTANT: the named-start note is cleared by any APPROVED review, whatever it covered (B1 partially fixed)

`plugins/rein/bin/rein:592` (`_gate.clear_named_start(root)  # an independent reviewer has now seen this base`),
`plugins/rein/lib/gate.py:271`. The reviewer sees the change *from* the named start; nothing makes them see what
precedes it. Any approval (any reviewer string, any files) removes `refs/rein/start-named`, after which a risky
commit placed before the named start is silent forever.

Reproduction (`b1.sh`): init; commit `auth.py` -> `return True` (risky); commit `notes.txt`.
```
rein gate --base <risky>            -> 0, "start of work was named with --base ... nothing committed up to that commit was judged"
rein status                         -> 0, namedNote shown (good)
rein review record --verdict APPROVED --reviewer someone --files notes.txt   -> recorded
rein status                         -> 0, "evidence stands", no named note; refs/rein/start-named gone;
                                       auth.py (permissions) never judged, nothing says so
```
This matches the literal contract ("until an APPROVED review") but not the stated goal "a permissions/risky change
committed before the named start cannot pass silently", and the code comment is false (the reviewer did not see the
base). Fix: clear the named ref only when the approved episode's base is the named start's root/first commit or an
ancestor of it, or when the episode explicitly attests the pre-start range (e.g. `review record --accept-start <sha>`
with the files changed up to that commit listed); otherwise keep a permanent limit line in status/JSON.

### F3 MINOR: `certifies()` accepts an answer naming any change when the caller has none

`plugins/rein/lib/integration_ready.py:303`: `(not change or payload.get("change") in (None, change))`.
`certifies({"state":"integrated","head":h,"change":"other"}, h, "")` -> True (`k7.py`). Head equality still binds the
commit, so this is not a false green on another tree; but K10's "same change" is only enforced when status knows the
change. Fix: when `change` is empty, require the payload not to name one, or document it.

### F4 MINOR: phpunit >= 10 non-legacy summaries are not recognised (fails closed)

`gate_run.py` phpunit pattern accepts only `OK (N tests, M assertions)`. `OK, but some tests were skipped!` /
`Tests: 3, Assertions: 3, Skipped: 1.` -> `unrecognised` -> 126. Safe direction; document it or add the pattern.

## Items verified as fixed (reproduced)

1. **B1 / B01**: `gate --base <c>` on a single-branch repo records `refs/rein/start` + `refs/rein/start-named`, prints
   the note, and does not settle the start in the same command; `status` keeps the note across later gates until an
   approval (see F2 for the gap). `gate --base HEAD` with committed risky work -> 126 "names HEAD". The legit local
   flow (test `test_B01_a_local_single_branch_project_works_from_its_recorded_start`) is covered; `status --base <x>`
   without a recorded start prints "given by --base ... not computed by REIN" and exits 1 without evidence.
2. **K01**: `--base` = a commit descending from HEAD -> `gate` 126, `gate --tier task` 126, `status` 126,
   `review check` 126 ("already contains HEAD"). Code: `gate.py` change_base, `merge-base --is-ancestor head chosen`.
3. **H01/K02/K03**: probed real `node --test` (plain and FORCE_COLOR) and unittest output -> counted; canonical
   pytest/jest/vitest (incl. ANSI-coloured), mocha, cargo, go, rspec, phpunit lines -> counted; failure summaries with
   exit 0 (pytest `1 failed, 2 passed`, jest, vitest, go `--- FAIL`, `2 passed, 1 error`) -> reported_failure True;
   zero/skip-only forms (pytest `3 deselected`, `2 xfailed`, `1 warning`, mocha `0 passing`, unittest all-skipped,
   go `[no tests to run]` incl. `-cover` form, which `zero_test_runner` marks `go`) -> not counted. No false positive
   found beyond what K04 documents (`docs/reference.md:1033-1040`, precise: t.Skip, TestMain without m.Run, -list,
   node patterns/--test-only/empty file/early exit, deliberately printed summaries). go and cargo toolchains were not
   runnable in the sandbox (mise/rustup shims), so those were checked against their documented formats only.
4. **K05**: no test command -> `gate` 126 "no test command resolves"; `gate --only lint` -> 0 and `gate --tier task` -> 0
   but `status` stays 126 afterwards (no bypass of certification).
5. **K07**: null for `commands.test`, `gate.testEvidence`, `gate.integrationBranch`, `review.required`,
   `review.riskyPaths`, `gate.certifier`, `gate.env`, `gate.areas`, `gate`, `commands`, `review` -> all refused.
   **K10**: `certifies` requires same head and (when known) same change; see F3.
6. **`_base_holds_reviewed`** (`gate.py:652-667`): exempts an entered file only if the base blob's sha256 and mode equal
   the episode's recorded ones (or the declared deletion is absent from the base); plan-Path files not reviewed have no
   record and stay "moved"; a tree/symlink/mode change fails the check. The current change is still compared with the
   reviewed state elsewhere. No way found to keep a review valid for differing content.
7. **No-commit repo**: `gate` 0, `status` 126 (also with `--json`). **Malformed `gate.integrationBranch`** (int, dict,
   unknown ref, `--output=x`, `""`) -> gate and status 126 in every case.
8. **Tests weakened?** All fixture changes are `"1 passed"` -> `"1 passed in 0.01s"`. The removed lines in
   `test_p0.py` (`status ... == 0`, `"12 passed"`, `"3 passed"` samples) were replaced by stricter equivalents (exit 0
   plus note assertions; samples with full summary lines). Nothing loosened.

## Verdict

CHANGES REQUESTED: F1 (quadratic recognisers, contrary to the I2 fix claim, 31 s on 300 KB of output) and F2
(named-start note cleared by an unrelated approval) must be fixed; F3/F4 optional.
