# REIN 3.0 candidate — re-audit of fix round 1

Scope: `git diff 7e69895 e88c907` in `r3-cand` (26 runtime/doc files, +1551/−630) against findings A01–A20 of
AUDIT-1 and the decisions in `FIX-ROUND-1.md`. Scripts are in
`/private/tmp/claude-501/s/216109119386/scratchpad/r3/audit/` (`$A/`). Same isolation as round 1; no Orca worker
launched; the full suite was not run. Targeted runs: `tests/test_p0.py` (66 tests, OK) and
`tests/test_driver_trust.py` (23 tests, OK).

## Verdict: CHANGES_REQUESTED

17 of 20 findings are closed and the declared limits are stated honestly in the docs. Two fixes leave a
reproduced exit-0 bypass each (B01, B02) and one fix covers only half its case (B03).
New findings: **2 BLOCKING, 1 IMPORTANT, 4 NOTE**.

## A01–A20

| # | Status | Repro, before → after |
|---|---|---|
| A01 integrationBranch set by the change | CLOSED | `a02_…sh`: 0 → 1 ("the change modifies flow.config.json (gate.integrationBranch, review.required)") |
| A02 no remote, committed change invisible | **PARTIAL** | `a01_…sh`: 0 → 126 (two branches). One branch + any dirty file: still 0 (B01) |
| A03 `--base HEAD` when no base | CLOSED | `a13_…sh`: 0 → 126 ("--base HEAD names HEAD"); `--base origin/main` prints "base: given by --base" |
| A04 change rewrites its checks | CLOSED | `a03_…sh`: 0 → 1 (review required, names `commands.lint`, `commands.test`, `commands.testIntegration`, `gate.alwaysRun`) |
| A05 change deletes plan Risk / `[full]` | CLOSED | `a04_…sh`: 0 → 1 (Risk on T001 still required, `full#1` still required) |
| A06 templated plan, no `--change` | **PARTIAL** | `a05_…sh`: 0 → 126. A `--change` that names no plan: still 0 (B02) |
| A07 certifier asked by name only | CLOSED | `a09_…sh`: 0 → 1. With a hook that echoes the head: clean tree 0, dirty tree 1 (`b02_…sh`) |
| A08 Quick self-approval | CLOSED (not re-run) | `a14_…py` no longer applies: the record left the worktree. Evidence: `ship.audit_verdict` (ship.py:1080-1102) takes only an episode recorded under the round's `audit-<uuid>` id; `test_driver_trust.py:86, 210-235` pass |
| A09 worker answers owner gates; accept = approved | CLOSED | `ship_state.worker_refusal`, state under `~/.claude/rein/state`; `owner_accepted` at ship_decide.py:1203/1251/1485; `test_driver_trust.py:68-189` pass |
| A10 skip-worktree hides an edit | CLOSED | `a06_…_v2.sh` (remote added): 0 → 1 |
| A11 tracked `.rein/` code | CLOSED | `a07_…_v2.sh`: 0 → 1 |
| A12 forged gate log | ACCEPTED LIMIT, documented | reference.md "Not attested either": log, episodes and `origin/<branch>` refs are local files |
| A13 `echo done` | ACCEPTED LIMIT, documented | same section, "An unrecognised runner" |
| A14 risk vocabulary | CLOSED as decided (C13) | `a10_…py`: oauth, login, password, jwt, security, crypto, sso, stripe, checkout, wallet, CI, Dockerfile, `*.tf`, `flow.config.json` now classed. Still `[]`: `admin.py`, `webhooks.py`, `db/models.py`, `transactions.py`, Cyrillic-`а` `аuth.py` (N1) |
| A15 numeric `ship.*` silent default | CLOSED | `b06_bounds_cli.sh`: `"50"`, 0, 17, 1.5, `true` → gate 126 |
| A16 two drivers, no lock | CLOSED | `ship_state.driver_lock` (flock, dropped by the OS on kill -9); `test_driver_trust.py:288, 311` pass |
| A17 `quick resend` launches | CLOSED | `c25b_claims.sh`: 126 → 2, names the replacement |
| A18 false doc claims | CLOSED | the cited strings are gone from reference.md, rein-audit SKILL.md and ship.py's brief |
| A19 guard blind to `.rein/` | CLOSED | guard.py `_rein_paths`; `test_driver_trust.py:256-276` pass |
| A20 two "approved" rules | CLOSED | the CHANGES_REQUESTED-without-blocking branch is gone; drivers go through `gate.check_review` |

Honesty of the declared limits: reference.md "What the drivers do not protect against" (line 315 on) says workers
are the same OS user, can write the state folder, drop `REIN_WORKER`, call `gate-resolve`, and read the auditor's
reviewer id from Orca's task list. "Not attested either" covers the unrecognised runner, the gate log, episodes
and local refs. `rein status` prints "base: given by --base". These are stated plainly; I do not re-report them.

## New findings

**B01 — BLOCKING. No remote, one branch: a committed risky change plus any uncommitted file exits 0 (C4's
"unless the tree is dirty" exception).** gate.py `_own_base`: `if sha == head and not upstream and not
has_work(root)` — with work in the tree the base stays HEAD, so only the dirty file is "the change".
Repro `$A/b01_dirty_tree_on_local_integration_branch.sh`: `auth.py` → `return True` committed on `main`; clean
tree → 126 (control); add an untracked `notes.txt` → gate PASS, "review: not required (no declared risk and no
risky path)", **exit 0** (expected 126 or 1). One `touch` turns the 126 into a pass.
Fix: with no upstream reference and base == HEAD, say so in the result and never let it stand (126, or exit 1
"committed history not judged") regardless of the working tree; do not infer that dirty means nothing was
committed.

**B02 — BLOCKING. Templated `plan.path` and a `--change` that names no plan: the real plan's Risk is not read
(C3 covers only the missing flag).** Repro `$A/b03_wrong_change_name_hides_plan.sh`: `--change demo` → 1
("the plan declares Risk on T001"); `--change nope` → "not required", **exit 0** (expected 1 or 126).
Fix: when `plan.path` has `{change}` and the resolved file exists neither in the tree nor at the base, exit 126
naming the path.

**B03 — IMPORTANT. A `--change` name hides a CHANGES_REQUESTED of this tree (C12 binds only when no name is
given).** gate.py `check_review`: `bound_episode` is used only with `bound=True`; with a name, `latest_episode`
filters by that name. Repro `$A/b04_other_change_name_hides_changes_requested.sh`: episode recorded as `demo`,
CHANGES_REQUESTED → no `--change`: 1; `--change demo`: 1; `--change other`: "review: not required", **exit 0**
(expected 1). Fix: always consider every episode bound to this change (same base, intersecting files); a
not-approved one blocks whatever name is asked.

**NOTE**
- **N1** Risk classes still miss `admin`, `webhook`, `models`, `transaction`; NFKC casefolding does not fold
  Cyrillic or Greek look-alikes (`аuth.py` → `[]`). Fix: treat a path segment with mixed scripts as risky.
- **N2** `$A/b05_stale_origin_ref_and_detached.sh`: detached HEAD holds (1). Moving the local
  `refs/remotes/origin/main` to HEAD gives exit 0; this is the documented "local refs" limit, listed only so the
  owner sees the one-command cost.
- **N3** `brakePercent: 100` and `maxAuditRounds: 0` are in bounds and accepted (`b06_bounds_cli.sh`): the first
  means the brake fires only at a full window, the second sends the first CHANGES_REQUESTED straight to the
  owner. Both are legal choices; say so in the config table.
- **N4** Not verified by execution (needs Orca): D5–D10, `rein ship <change> --cancel` end to end (code:
  ship_done.py:482 refuses a worker, :509-512 marks `cancelled`, and `rein done` then cleans with its
  lost-work blockers), resume after the state folder moved, shallow clone under C4. The per-round id is
  `"audit-" + uuid4().hex[:16]` (ship.py:1074-1077): not guessable, but readable by the same user, as documented.

## What I checked for the listed fix areas

| Area | Result |
|---|---|
| C1 two-step branch resolution | Holds for the change-declared branch (`a02`); base that declares another branch is recomputed once, inconsistency is 126 (gate.py `_own_base`), read not run |
| C2 union of base and head plan | Holds (`a04`). `plan.path` changed in the same change is a config diff → review required (`a03` shows the mechanism) |
| C4 | `--base HEAD` refused; detached HEAD fine; **dirty tree on the local integration branch: B01** |
| C5 | Head echo required; dirty tree is "changes no certifier has seen" (`b02`) |
| C6 | Holds (`a06_v2`, `a07_v2`) |
| C12 | **B03** |
| D1 | State outside worktrees, round id, worker refusal by env / terminal / cwd (realpath, so a symlinked cwd is resolved); `owner_accepted` never worded as approved (ship_state.py:38-41) |
| D2 | Holds (`b06`) |
| D3 | flock; a killed driver releases it |
