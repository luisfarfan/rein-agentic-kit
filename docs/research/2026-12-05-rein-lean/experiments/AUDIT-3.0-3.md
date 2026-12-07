# REIN 3.0 release-readiness audit (delta 0763517..ded60ad)

Auditor: independent, read-only. Candidate: ~/Developer/labs/agents/rein-e2e/e4-3/rein @ ded60ad.
Scratch repos: /private/tmp/claude-501/s/031552503818/scratchpad/audit/{b01,b02,h1,c1,cov,fresh} (REIN_* dirs redirected there).

## Verdict: CHANGES REQUESTED

## BLOCKING

**B1. Anyone can hide a committed risky change by naming the first start of work, and REIN never says the base is unverified.**
plugins/rein/lib/gate.py:347-357 (`recordable` when `source == "no-start"`), plugins/rein/bin/rein:277-280, plugins/rein/lib/status.py:351-363.
Scenario (reproduced, /…/audit/b02): one branch, no remote; commit `src/auth.py` (permissions), then commit `notes.txt`; `rein gate . --base HEAD~1` -> records refs/rein/start at HEAD~1, exit 0; `settle_start` then moves the start to HEAD within the same command; `rein status` -> exit 0, "review: not required (no declared risk and no risky path)". The auth.py change is never judged.
- Any caller can do it, including the implementing agent. Nothing checks that it is the owner.
- The only sign is a stderr line, "start of work recorded". After that, status says "base: the start of work recorded in refs/rein/start … REIN did not compute it". It never says the owner named it and nothing verified it, and that line disappears once settle_start moves the start.
- The same unverified naming opens again whenever the recorded start stops being an ancestor of HEAD (amend or rebase of the settled commit: `start_of_work` returns "" and the case goes back to "no-start").
- docs/reference.md:1039-1049 and migration-3.0.md:86-90 do not state the limit "the first naming is the owner's statement and is not verified" at all.
- The brief's rule is that an ambiguous base must never omit relevant changes. This breaks it, so it is an open hole, not a documented limit.
Smallest fix I would accept:
(a) When the start is first recorded from `--base`, do not settle it in the same command, and keep a persistent marker (for example a reflog message or a second ref) so that `rein status` always prints "base named by --base at <sha>, not verified by REIN" until a review whose `base` equals that start is APPROVED.
(b) Or require a review whenever the base came from a first naming. That is a review.required trigger, like the existing rule for flow.config.json changes.
In either case, document it in reference.md.

## IMPORTANT

**I1. Quadratic regexes in the H01 detectors.** gate_run.py:365 `_SUMMARY = r"^\s*…"` with re.MULTILINE: `\s` matches newlines, so every line start inside a whitespace run rescans the rest of the run. Measured (yes): 5k blank lines 0.5 s; 10k 1.9 s; 20k 7.3 s per call. Each test slot makes two calls (`tests_observed` and `reported_failure`), and the output is uncapped. This runs in-process after the command, with no budget, so the gate hangs instead of timing out. It does not fail open. Fix: use `^[ \t]*` (and the same in `_REPORTED_FAILURE`).

**I2. Coloured runner output is not recognised (false negative leading to 126).** The output is not ANSI-stripped. Jest and vitest summaries with colour codes (FORCE_COLOR, common in CI) give `unrecognised` (reproduced with synthetic strings). Fix: strip `\x1b\[[0-9;]*m` before matching.

**I3. A legitimate fresh local repo cannot be full-gated.** One commit plus uncommitted work: `--base HEAD` is refused (gate.py:353), and no older commit exists. Reproduced (/…/audit/fresh). The workaround is to commit or branch. Docs (reference.md:1042-1047) promise that naming once works. Fix: accept `--base HEAD` as the first naming when it is the root commit, or document the workaround.

## MINOR
- M1. `gate.testEvidence` accepts trivially matching patterns ("." or "suite"). This is mitigated: a change to flow.config.json requires a review (verified, /…/audit/h1, status 1 "a change does not write the policy…"). `_COUNTED` also accepts any line "1 passed".
- M2. The H01 rule is not applied to plan `verify#`/`full#` slots or to `gate.alwaysRun`/`areas`. gate_run.py:507 limits it to `TEST_SLOTS`, so a Verification test command printing "0 specs executed" still passes. Document this or extend the rule.
- M3. `rein watch --once` can say STOPPED while a resumed driver is still starting (no ps match yet). The only consequence is a redundant "resume" prompt. Pid reuse is handled by the argv check (ship_watch.py:115-122). reference.md:80 still says "--once … exit 1 if nothing pending" without the STOPPED/0 case (line 66 has it). No consumer in the repo or the skills depends on the exit code; the research pilot scripts only read stdout.
- M4. Duplicated runner list: detect.py:695 `_KNOWN_RUNNER` vs gate_run.py:367 `_COUNTED`.
- M5. `ASK_WAIT` (ship.py:93) tells workers to repeat `ask --resume` and `check` with no upper bound.
- M6. Pre-existing, not part of the delta: `quick.verdict([])` returns "green", so `rein quick done` gives 0 when every check is certifier-covered and the certifier was not asked. The Spanish note says the certifier covers it, but nothing asks the certifier.

## Claim 4, the all-covered gate: recommendation KEEP
The exit 0 is consumed only by:
- The gate log entry. It has zero slots, and `status._usable` ignores it.
- `settle_start`. It requires `status.collect` to be 0, and `_certify` demands that the certifier answers integrated or published and echoes the full head (status.py:142-171). Verified in /…/audit/cov: status is not 0 when the certifier is unreachable.
- Ship. When a certifier command resolves it runs `--tier task` (ship.py:2055-2061), so the all-covered path is not taken.
- Quick. See M6; this predates the delta.
No path treats this exit 0 as local evidence. Its reason text already says nothing ran here.

## Claims verified correct
- B01 repro now gives 126 for gate and status with no start (reproduced, b01). A later or HEAD `--base` is refused once a start exists (reproduced). The start does not move on a failed or missing review, `--only`, task tier or multi-repo: settle needs a full status 0 on a single root, and notJudged gives exit 1. Git errors in `start_of_work` give "" and then 126, so nothing fails open.
- H01: "0 specs executed" -> not_observed -> 126. Real shapes counted: unittest, pytest (-q, warnings, deselected), cargo, go (including cached and coverage), node --test (both forms), jest, vitest, mocha, rspec, phpunit. Rejected as they should be: all-skipped unittest and pytest, cargo with 0 tests, go "no test files". A failure reported over exit 0 is failed.
- Old gate-log entries cannot stand: `policy()` now includes `testEvidence`, so every digest changed.
- Config validation: 6 malformed configs give 126 on gate, status, plan, review check, review record and env. `rein context` exits 0 with CONFIG ERROR, as reference.md:287 documents.
- `is_implementer` is casefold and strip (gate.py:40-43).
- Tests: only 20 test files changed (not ~110). 13 assertions were removed; each one was replaced or rewritten for B01, H01 or a new message (C4 now uses `--base <start>`). No unexplained weakening. Ran test_ship_watch, test_config_shape and test_exit_classes (87 OK) and the test_p0 B01/H01/J0 subset (OK). From the code, the B01 and H01 tests would fail on 0763517, because the removed asserts expected 0.
- Lean: stdlib only, v2.5.2 tag untouched, dead `ship_state_path` removed without leaving callers.

## Not checked
The full suite; Orca orchestration semantics behind ASK_WAIT; external execution-runner evidence reuse (`gate_execution.read_report` reused output); real (not synthetic) jest and vitest output.
