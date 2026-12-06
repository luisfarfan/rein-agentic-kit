# REIN 3.0 candidate — independent audit 1

Candidate: `r3-cand` @ 7e69895 (version string `3.0.0.dev0`). Baselines: 6a90aa8 (2.5.2), 29f6876 (lean).
Auditor did not write or edit the candidate. All scripts are in
`/private/tmp/claude-501/s/216109119386/scratchpad/r3/audit/` (abbreviated `$A/` below); each isolates
`HOME`, `REIN_GATE_LOG_DIR`, `REIN_CACHE_DIR` in a fresh `run.*` dir and uses the real CLI or the library call a
driver makes (stub Orca). No Orca worker was launched. Driver review and the metrics/inventory were delegated to
two sub-auditors; every BLOCKING below was re-run or re-read by me.

## Verdict: CHANGES_REQUESTED

The 19 original P0 instances are closed and `tests/test_p0.py` covers them; the controls I re-ran hold (rename and
deletion of a risky file, subset never clears a red, silent test red, `treeChanged`, timeout = 126, exit codes
identical in text and `--json`, removed/unknown/unparseable config = 126). But the three P0 classes are still open
through new paths: `rein status` exits 0 for a risky, unreviewed, or untested tree in nine reproduced ways.
Counts: **9 BLOCKING, 11 IMPORTANT, 9 NOTE**.

The common root cause of A01-A06: the *values* of five policy keys are read from the base, but (a) the base itself
is computed from the working tree's config, the local branch or the caller's `--base`, and (b) everything else that
defines the requirement (commands, `gate.alwaysRun/areas`, the plan's text, whether a plan is read at all) still
comes from the change.

## Findings

### BLOCKING

**A01 — A change that sets `gate.integrationBranch` to its own branch waives its own review (P0-3).**
`gate.review_base` calls `integration_ready.resolve_branch(root)` with no config (gate.py:216), which reads the
WORKING TREE's `flow.config.json` (integration_ready.py:100-102). Base becomes HEAD, so `base_config` is the
change's own config, `policy_changes` sees no difference, and `changed` is empty.
Repro `$A/a02_change_sets_integration_branch.sh`: control exit 1 ("required: auth.py (permissions)"); after the
change commits `{"gate":{"integrationBranch":"feat"},"review":{"required":"never"}}` → "review: not required
(review.required: never)", **exit 0** (expected 1). Contradicts reference.md:223 and migration-3.0.md:80-81.
Fix: resolve the integration branch from the remote default / the config at the merge-base found without the
declaration, and treat a `gate.integrationBranch` that differs from that base's as a policy change.

**A02 — In a repo with no remote, every committed change is invisible to the risk rule (P0-3).**
integration_ready.py:128-133: with no remote the integration branch is the checked-out branch, so
merge-base(branch, HEAD) = HEAD. Repro `$A/a01_local_repo_commit_hides_change.sh`: `auth.py` edited to
`return True` uncommitted → exit 1; the same edit committed on `feat` → "not required (no declared risk and no
risky path)", **exit 0** (expected 1). Fix: source `current` must give "no base" (review required / 126) whenever
HEAD has commits not proven published, never base = HEAD.

**A03 — When REIN cannot compute a base, `--base HEAD` is accepted and hides the change (P0-3, caller decision).**
gate.py:227-231 refuses a newer `--base` only when `mine` exists. A remote without `origin/HEAD` (`git remote add`
+ push, documented as `unresolved`) or a linked worktree has none. Repro
`$A/a13_base_head_when_branch_unresolved.sh`: no `--base` → exit 1; `--base origin/main` → exit 1 ("the change
modifies review.required"); `--base HEAD` → "not required (review.required: never)", **exit 0** (expected 1 or
refusal). Fix: with no computable base, an override equal to HEAD (or with zero changed files while HEAD is not on
any remote branch) is undeterminable, and policy is never read from an override the caller chose.

**A04 — A change rewrites the checks it is certified by (P0-1/P0-3).** `rein status` builds the requirement from
the working tree's config (status.py:275, 293); `POLICY_KEYS` (risk.py:27) omits `commands.*`, `gate.alwaysRun`,
`gate.areas`, `gate.prepare`, `gate.fullVerify`, and `flow.config.json` is in no risk class. Repro
`$A/a03_change_removes_required_checks.sh`: base requires lint + test + `alwaysRun#1` + `testIntegration`, all red
→ gate 1, status 1; the change commits `{"commands":{"test":"echo 1 passed"}}` → gate PASS, status
"verification: passed … review: not required", **exit 0** (expected 1). Fix: require every check the BASE config
requires (union with the working tree's), or make any change to `commands`/`gate.*` a policy change that demands
review.

**A05 — A change deletes `Risk:` and `Verification [full]:` from the plan it is judged by (P0-3).**
`gate_run.read_plan` (gate_run.py:109-117) takes only the plan's *path* from the base; its text is the working
tree's. Repro `$A/a04_change_deletes_plan_risk.sh`: base plan has `Risk: concurrency` and a red `[full]` command →
exit 1 ("the plan declares Risk on T001", `full#1 FAILED`); the change commits the plan without those two lines →
**exit 0** (expected 1). Fix: when the plan exists at the base, union its `Risk` and `[full]` lines with the
working tree's (or treat their removal as a policy change).

**A06 — With a templated `plan.path`, omitting `--change` skips the plan and its Risk (P0-3, caller decision).**
Repro `$A/a05_templated_plan_without_change.sh` (`plan.path: plans/{change}/tasks.md`, plan declares
`Risk: irreversible`): `rein status --change demo` → exit 1; `rein status` → "not required (no declared risk and
no risky path)", **exit 0** (expected 1 or 126). Fix: a `{change}` path with no `--change` is undeterminable (126),
or every plan matching the template is read.

**A07 — The certifier is asked by change NAME only; "integrated" certifies any tree (P0-2).**
status.py:135-151 (`_certify`) takes `state in (integrated, published)` and never compares the payload's
`candidate`/head with this tree. Repro `$A/a09_certifier_other_change.sh` (certifier covers `test`, the test is
red on this tree): `--change mine` → "certifier: unknown", exit 1; `--change old-merged` → "test certified",
"evidence stands for this tree", **exit 0** (expected 1). Fix: require the certifier's payload to name a
candidate/commit that contains HEAD (and a clean tree) before a covered check counts.

**A08 — Quick: the implementer approves its own risky change from inside its worktree (P0-3, driver guarantee
"reviewer ≠ implementer").** quick_driver.py:941 reuses any current APPROVED episode for the predictable change
name `quick-<dir>`; the reviewer is a free string (gate.py:302-305) and nothing ties the episode to an audit the
driver dispatched. quick_driver.py:882 trusts `base_sha` from the worker-writable `.rein/quick.json`.
Repro `$A/a14_quick_self_approval.py`: (1) the implementer runs `rein review record --change quick-quick-fix
--verdict APPROVED --reviewer definitely-not-me …` → `rein quick done` says "auditoría vigente: aprobada",
**exit 0, 0 audit workers started**; (2) it commits and sets `base_sha` to HEAD → "nothing changed since the task
started", **exit 0, 0 audit workers**. Expected: an audit is dispatched. Fix: count only an episode written during
an audit dispatch the driver recorded outside the worktree (dispatch id + auditor identity), and keep `base_sha`
where the worker cannot write (or re-derive it from the branch point).

**A09 — Ship: a worker can answer the owner's gates, and an owner `accept` is stored as an audit approval.**
ship_answer.py:140-150: `rein answer` from any terminal that is not the coordinator (a worker's) queues the answer
in `<root>/.rein/ship/<change>.answers/`; ship.py:2456-2481 (`apply_answers`) resolves it as the coordinator with
no check of who wrote it. ship_decide.py:1205/1252 record `accept` as `audit_result="approved"`, the value
`rein done` checks (ship_done.py:350-352). guard.py:245/348 exclude `.rein/`, so the forged file is invisible to
the outside-writes guard. Repro `$A/driver/repro_all.py` sections A, B, E (re-run by me): forged answer returned
by `read_answers`; `human_review`+`approve` → task `done`; `audit_failed`+`accept` → `audit_result approved,
phase done`; `outside_changes` after forging `.rein/ship/*` → `[]`. Present in 2.5.2 too; it fails acceptance item
3 ("can anything a worker can write approve its own work": yes). Fix: accept a queued answer only with proof it
is the owner's (a token outside `.rein`, or refuse when the caller's terminal is a worker of the run); record
`accepted_by_owner` distinct from `approved`.

### IMPORTANT

**A10 — `git update-index --skip-worktree/--assume-unchanged` hides a tracked edit from the tree identity (P0-2).**
gate_cache.py:98-106 trusts `git status`/`git diff HEAD`. Repro `$A/a06_assume_unchanged.sh`: gate green, flag
`src.py`, edit it so the test fails → status still "evidence stands", **exit 0** (expected 1). Fix: refuse
attestation (126) when `git ls-files -v`/`-t` shows `h`/`S` entries, or hash tracked content directly.

**A11 — Tracked files under `.rein/` are outside the tree identity (P0-2).** gate_cache.py:39-40, 101-106.
Repro `$A/a07_tracked_code_under_dot_rein.sh`: a tracked `.rein/impl.py` the tests import is edited after the
gate → **exit 0** (expected 1). Fix: exclude only REIN's own untracked state (`.rein/ship`, `reviews`,
`quick*.json`), never tracked paths.

**A12 — One line appended to the gate log makes an unrun, red project stand; the docs never say so.**
Repro `$A/a08_forged_gate_log.sh` (`lint: false`, `test: false`, nothing run): one JSON line → "verification:
passed", **exit 0** (expected 1). `tests/test_p0.py:286` is named "a log entry forged in the gate log …" but forges
nothing: it runs `gate --only test` and checks lint is still required. "What an attestation does not cover" (reference.md:893-901) lists ignored files, env and toolchains but
not that the log, the review episodes (`.rein/reviews/*/episode.json`) and local refs (`origin/<branch>`) are
writable by the agent being judged. Fix: say it in LIMITS/reference; optionally bind entries to something the
checkout cannot write.

**A13 — A test command that prints anything and runs no test stands.** gate_run.py:328-331, status.py:58-61.
Repro `$A/a11_test_that_runs_nothing.sh`: `echo done`, and an npm-style "no test specified" echo → "test passed
(tests observed: unrecognised runner)", **exit 0** (expected 1/126 per P0-1e's rule "unknown is never full").
Documented, but still fail-open. Fix: `unrecognised` is "not observed" (exit 1) unless the project declares its
runner's pass pattern.

**A14 — The semantic risk classes miss common risky names.** `$A/a10_risk_vocabulary.py`: `[]` for `oauth.py`,
`login.py`, `password_reset.py`, `jwt.py`, `security/policy.py`, `iam/roles.tf`, `admin.py`, `crypto.py`,
`sso/saml.py`, `stripe.py`, `checkout.ts`, `wallet.py`, `transactions.py`, `db/models.py`, `webhooks.py`,
`Dockerfile`, `.github/workflows/deploy.yml`, `infra/terraform/main.tf`, `flow.config.json`, `Paymentgateway.java`,
and a Cyrillic-`а` `аuth.py` (risk.py:31-38, ASCII word split at :48). Fix: extend the classes, add
`flow.config.json` and CI/infra, and treat non-ASCII letters in path words as risky.

**A15 — An out-of-bounds or mistyped numeric `ship.*` value silently keeps the default; not fail-safe.**
config_keys.py:33-44, ship_decide.py:104-106 (`continue`); `config_keys.problem` reports nothing. Repro
`$A/driver/repro_all.py` section D: `brakePercent` `"50"`, `0`, `true` → 90 (looser than asked);
`maxConcurrentWorkers` `0`, `1.5` → 3 (the owner asked for none/one); `taskTimeoutMinutes` 0 → 45; no error
anywhere. `maxConcurrentWorkers: 1000`, `maxRetries: 10^6`, `brakePercent: 100` are accepted (no upper bound on
the only limiter left). Booleans and typos are refused with 126, numbers are not. Fix: a value that does not fit
is a configuration error (126); add `max` to `maxConcurrentWorkers`.

**A16 — Two `rein ship` drivers on one change: no lock.** ship.py:2965-2979 loads the state and overwrites
`driver_pid` without calling `driver_alive` (which `rein done` does use, ship_done.py:355); with leases gone
nothing else arbitrates. Both drivers dispatch into the same worktrees and the last writer wins the state file.
File:line argument only (not run: needs Orca). Fix: refuse when `driver_alive(change)`; `O_EXCL` lock next to the
state.

**A17 — `rein quick resend` (a removed subcommand) is taken as a task sentence and proceeds to launch.**
Repro `$A/c25b_claims.sh` C29: it goes to Orca (exit 126 here only because Orca is absent), where the migration
guide says "every old name is an unknown command". Fix: reserve the removed quick subcommand names (exit 2).

**A18 — Docs state things the code does not do** (details in the claim table): policy keys "never read from the
change" (false for `gate.integrationBranch`, A01); rein-audit SKILL.md:24 and ship.py:357 tell auditors a passed
check "is reused and printed `cached`" (there is no cache); SKILL.md:85-86 "a review recorded without `--base`
never approves" (it approves); reference.md:20-25 "verification reused gate step" and :228 "not answered from the
cache"; migration "`ship --status` → `rein status` (reports delivery …)" and reference.md:385 (`rein status` has no
delivery field; `delivery.repo_delivery` is referenced only by tests); reference.md:923 "Rein v2 has no runtime".

**A19 — The outside-writes guard cannot see `.rein/` in watched checkouts** (guard.py:245, 348): forged ship
state, answers and review episodes are invisible; `rein done` trusts the state file as is (ship_done.py:311-352).
Repro `$A/driver/repro_all.py` E. Fix: snapshot `.rein/ship/<change>*` and reviews separately and flag writes
that are not the driver's.

**A20 — Two rules decide "approved".** gate.py:417 (`check_review`: verdict must be APPROVED) vs
ship_decide.py:1469-1471 (APPROVED, or CHANGES_REQUESTED with `blocking <= 0`). Fix: one function.

### NOTE

- **N1** Dead code in the runtime: `gate_execution.admission_waiting` (:192), `queue_detail` (:196),
  `gate_env.merged` (:89), `ship.note_once` (:1724), `orca_client.terminal_read` (:256); test-only:
  `delivery.repo_delivery` (:53), `gate_cache.tree_state` (:148), `ship_decide.audit_model` (:368),
  `ship_state.quarantine` (:382). Unused params: `affected.compute(base_ref)`, `ship_decide._implementer(state)`,
  `_complete(state)`, `_stall_clock(cfg)`, `_on_worker_activity(cfg)`. Leftovers of removed features:
  `gate_execution.py:167-189` still parses runner `evidence_key/reused` (runEvidence was removed);
  `quick.py:187` prints `(cached)` for an attribute nothing sets; `gate_log.py:36` and `plan.py:146` cite the
  removed `gate-log` / `plan-check` commands; `gate.py:71` accepts old plain-string findings.
- **N2** Unknown capacity does brake: `quota.checked_limits` always marks it unusable (`$A/a15_unknown_quota_launches.py`).
  The "unknown starts one worker" branches (ship_decide.py:900-903, quick_driver.py:354-355) are unreachable.
- **N3** `tests/test_core_boundary.py` proves no CORE→DRIVER import (confirmed by an independent AST graph, lazy
  imports included; bin/rein loads the driver lazily) but never asserts every `lib/*.py` is in one of the lists.
  The core still carries driver knowledge: `gate_log.ship_state_path/ship_log_path`, `integration_ready.enqueue`,
  `project_brief` (briefs for Quick/Ship).
- **N4** One source of truth is not reached for: git invocation (`gitcmd.py` plus private `_git`/`subprocess`
  in guard.py:182-418, quick_driver.py:67-104/645/655, ship.py:403/419, ship_done.py:287); slot lists
  (gate_run.py:42/46, gate.py:520, guard.py:64, gate_execution.py:30/128, detect.py:376/715/1216,
  project_brief.py:30, failure_triage.py:78/110, ship_decide.py:732, bin/rein:661); `origin/<base>` logic
  (integration_ready.py:139, quick_driver.py:411-418, ship_done.py:56/179-217); config keys read by string
  literal in 12 modules while `config_keys` only validates. Risk rule and required checks (gate vs status) are
  single-sourced (`risk.py`, `gate_run.requirements`).
- **N5** `rein gate` exits 0 with an invalid `review.required` while `rein status` exits 126 (C12).
- **N6** The owner's `fix` answer resets `check_retries` (ship_decide.py:1161-1164): retry×3, fix, retry×3 … is
  unbounded, owner-driven only. The bound itself holds: 4th retry is not offered and fails the task; a late
  `retry` on a resolved gate does nothing; exit 126 never becomes a pass (`repro_all.py` C).
- **N7** Removing the pre-commit re-run loses checks that live only in a pre-commit hook when a worker commits
  with `--no-verify`; documented in reference "Operational limits". A 2.5.2 ship state is unreadable in 3.0
  (`repro_all.py` F, fail-closed, documented under "Rolling back"): finish in-flight runs before upgrading.
- **N8** Spanish strings in the English runtime (quick.py:90/181, quick_driver.py:494-498/720/1028/1031);
  version is `3.0.0.dev0`; `rein quick done` answers 2 ("no quick task") before the config check, so the
  migration's "quick exits 126" holds only inside a quick worktree.
- **N9** Not verified by execution (needs Orca): worktree isolation per worker beyond the dispatch path
  (ship_decide.py:907), cancellation end to end, `rein done` data-loss paths, A16.

### Removals judged (item 3)

| Removal | Judgement |
|---|---|
| lanes / worker_leases / host cap | Acceptable only once A15 (upper bound, no silent default) and A16 (single driver) are fixed; "one task per repo" is enforced (ship_decide.py:874-883) |
| admission waits, verification reuse | Justified. Docs and prompts still describe reuse/cache (A18); parser leftovers (N1) |
| guard pre-commit re-run | Partial loss, documented (N7) |
| startup-dialog reading, brief resend, launch profile | Justified (fixed 10-minute stall question). `quick resend` hazard (A17) |
| `ship --status`, `--stop-wait` | Flags are unknown (exit 2). The stated replacement is wrong: `rein status` reports no delivery (A18) |
| retry bound (3) | Holds (N6) |

## 25 documented claims, each run (`$A/c25_claims.sh`, `$A/c25b_claims.sh`, output `$A/c25_out.txt`)

| # | Claim (source) | Result |
|---|---|---|
| C01 | Old commands are unknown: doctor, detect, tasks, plan-check, verify, role, next, close, gate-log, route, migrate-config (migration) | TRUE (all exit 2) |
| C02 | Any `--tier` other than `task` is exit 2 (reference) | TRUE |
| C03 | `--unit-only`, `--no-cache`, `--run-evidence` are usage errors (migration) | TRUE (2) |
| C04 | `rein status` unknown option is exit 2 (reference) | TRUE |
| C05 | Clean gate 0 then status 0 (reference) | TRUE |
| C06 | `status --json` exit equals text exit; carries `limits`, "attested locally" | TRUE |
| C07 | `rein <cmd> --help` exits 0 and runs nothing, all 12 commands | TRUE |
| C08 | `context --json`: `missingCommands` top-level; no `verifyState/schema/configPath/capabilities/agentFiles` (migration) | TRUE |
| C09 | `plan --check` always 0; `--gate` 126 when unreadable (reference) | TRUE |
| C10 | `plan --gate` exits 1 on a `[full]` line that is not a command | TRUE |
| C11 | Removed/unknown keys (9 tried, incl. `plan.source`, `review.riskypaths`, `gate.integrationReady`, `ship.riskyPaths`, `ship.launchProfile`, `gate.affected: angular`) → gate, plan, review, status, env, done, ship exit 126 naming the fix | TRUE (`quick done` gives 2 outside a quick worktree, N8) |
| C12 | Invalid `review.required` → status 126, context shows CONFIG ERROR | TRUE (but gate exits 0, N5) |
| C13 | A config that does not parse is a config error | TRUE (126 everywhere; context prints it) |
| C14 | A test that exits 0 with no output is red | TRUE (gate 1, status 1) |
| C15 | A check that generates a file → exit 1 naming it (`treeChanged`) | TRUE |
| C16 | Timeout is setup: gate 126 text and json, status 126 | TRUE |
| C17 | No test command → gate 126, status 126 | TRUE |
| C18 | `--only` subset never clears a check it did not run | TRUE (only=0, status=1) |
| C19 | A red result on this tree for a check not required here still blocks | TRUE |
| C20 | `review check`: 1 with no episode | TRUE |
| C21 | `rein quick done` exits 2 with no quick task | TRUE |
| C22 | `rein done` refuses without a recorded approved audit (migration) | TRUE (exit 1) |
| C23 | `review.*`, `plan.path`, `gate.integrationBranch`, `gate.certifier` are read from the base, never from the change (reference:223, migration) | **FALSE** (A01; and A03 via `--base`) |
| C24 | A review recorded without `--base` never approves (rein-audit SKILL.md:85) | **FALSE** (recorded, `review check` exit 0) |
| C25 | A check that already passed is reused and printed `cached` (rein-audit SKILL.md:24, ship.py:357 brief) | **FALSE** (no cache; reference.md:899 says so) |
| C26 | "verification reused gate step"; prepare runs for a gate "not answered from the cache" (reference:20-25, :228) | **FALSE** (no such code path) |
| C27 | `ship --status` is replaced by `rein status`, which reports delivery (migration; reference:385) | **FALSE** (no delivery in text or JSON) |
| C28 | Every old name is an unknown command (migration, Driver) | **FALSE** for `quick resend` (A17); true for `ship --status/--stop-wait`, `quick allow-config` |
| C29 | "Rein v2 has no runtime of its own" (reference:923) | **STALE** wording |

Migration guide coverage: config old→new yes; removed commands → replacement yes (two wrong, C27/C28); plan format
yes; evidence/review yes (one wrong, C23); PROXIMA Engineering yes; rollback yes (pin 2.5.2, re-record reviews,
2.5.2 state unreadable). Missing: "finish in-flight ship runs before upgrading" and the A12 limits.
Honesty about limits (item 2): `rein status` always prints `guarantee: attested locally` and both LIMITS notes;
ignored files, process env, toolchains and services are stated (reference.md:893-901, status.py:39-46). Not
stated: A10, A11, A12.

## Metrics (item 6)

| | 6a90aa8 (2.5.2) | 29f6876 (lean) | 7e69895 (candidate) |
|---|---|---|---|
| runtime physical lines (lib + bin) | 24,101 | 26,815 | 17,883 (−26% vs 2.5.2) |
| non-blank, non-comment lines | 19,807 | 22,096 | 14,705 |
| modules in `lib/` | 42 | 47 | 35 |
| commands / subcommands | 27 / 15 | 28 / 15 | 12 / 9 |
| config keys (reference table) | 52 | 56 | 39 (`config_keys.KEYS` 38; 31 removed keys rejected) |
| skills / SKILL.md lines | 7 / 437 | 7 / 463 | 5 / 344 |
| test files / lines | 140 / 35,993 | 156 / 41,378 | 111 / 29,777 |

The simplification is real for the CLI surface (commands −56%, keys −25%) and moderate for code (−26%). The driver
is still 9,265 of 17,883 lines (52%): ship.py 3,004, ship_decide.py 1,516, quick_driver.py 1,053, guard.py 839,
orca_client.py 565.

Complexity I consider unjustified: `gate_execution.py` evidence/reuse parsing and two dead helpers (~40 of 202
lines); four private git runners beside `gitcmd.py` (~60 lines); nine slot lists (N4); `ship.py` as one
3,004-line module with `_Driver` holding dispatch, gates, answers, delivery and finish; `detect.py` 1,302 lines
for resolution that `config_keys` now half-duplicates; the unreachable unknown-quota branches; Quick's and Ship's
separate audit/approval paths (A20, ~150 lines each) that should share one "audit dispatched → verdict taken"
function. Justified: `gate_cache.snapshot` (submodules, external symlinks), `gate_run.requirements` as the single
requirement, `risk.py`, `config_keys.py` rejecting removed keys, `gate.py` review coverage, `status.py`, the
quota freshness checks.
