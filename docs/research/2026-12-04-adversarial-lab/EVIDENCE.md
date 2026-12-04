# Evidence base (aggregates only)

Collected 2026-12-04 by researchers R1–R6 (Sonnet), spot-checked by the architect where marked ✔.
Grades follow [PROTOCOL.md](PROTOCOL.md): F = fact from records or code. Raw tables, scripts and
per-run data stay in the session scratchpad (`evidence/R1…R6`), never here.

## E1 — Which REIN actually runs (R5, ✔ architect)

| Fact | Grade |
| --- | --- |
| At 16:35 on 2026-12-04 three REIN versions executed at once on the owner's workstation: **2.1.3** (global `uv` tool installed 2026-11-04: the live Ship driver, its `watch` and a running `rein gate`), **2.4.0** (the copy inside Engineering's Orca workspace: Quick closures and worker env setup) and **2.5.2** (merged into Engineering's remote main the same day; only the two canary runs used 2.5.0) | F ✔ (`ps`, `--version`) |
| 164 of 182 scanned PROXIMA checkouts link their REIN skills to a local Engineering checkout pinned at 2.4.0 that is 8 commits behind its remote | F |
| The ship skill runs a bare `rein ship`; the provider guide asks to use the package's own `bin/rein` only "if the shell's `rein --version` identifies a different installation". The global install won | F ✔ |
| State files carry no REIN version; 2.1.3 writes no run events. Versions of six of the seven stacked runs are inferred from schema, not recorded | F |
| Consequence: features released in 2.2.0–2.5.2 (2026-11-29 → 12-04: model policy, escalation, failure triage rules, lanes, deferred candidate checks, run evidence) had ~zero production exposure outside two canary runs | F |

## E2 — Ship runs (R1: 118 runs, Oct 69 / Nov 40 / Dec 9)

| Fact | Grade |
| --- | --- |
| 94 runs touch one repo, 23 two, 1 three. 74 / 118 (63 %) have no two independent tasks (22 single-task, 52 pure chains); 30 (25 %) have independent tasks in one repo; 14 (12 %) across repos | F |
| 611 dispatches for 350 plan tasks (1.75 per task); 105 / 344 started tasks needed more than one dispatch; escalation 0 / 118; Opus implemented nothing; Codex implemented in 14 runs | F |
| Reds on plan tasks: 86 code, 75 guard rejections, 38 infrastructure. 37 of 97 guard strings were plan-file ticks; in December 6 / 7 guard reds were a sibling run's ticks (fixed in 2.5.2) | F |
| Owner gates: 183 resolved; largest kinds: worker free-text questions 63, `retry_exhausted` 58 | F |
| Feature use in 118 runs: lanes / handoff / deferred checks 2 (both canaries); run-evidence reuse 0; escalation 0; stall gates 8; Human-review tasks 9 (all October) | F |
| The two 2.5.0 canaries (2 tasks each) took ~144 min wall; 16 of 22 gates in one were capacity-blocked; 3,870 s of queue timeouts in total | F |
| Earlier replay (benchmarks.md): lanes reduce the summed task phase by at most 8.3 % (upper bound, 79 runs) | F (prior) |

## E3 — Verification cost (R2: 3,691 real gate-log entries in 744 checkouts after removing 80 % REIN-test fixtures; R1 ship gates)

| Fact | Grade |
| --- | --- |
| The test slot is 92.7 % of 5,743 executed gate minutes (build 2.9, lint 2.8, typecheck 1.0) | F |
| Task-tier gates ran the whole suite in 994 / 1,781 (55.8 %), = 79 % of task-tier test minutes and 29.9 % of all gate minutes. Reasons: no `gate.affected` strategy 690, shared file 100, over `affectedMax` 98. Ship gate logs agree: 243 / 487 (49.9 %), 79.5 % of task-gate test minutes | F |
| December (mostly 2.1.3): 95 / 169 task gates still whole-suite; in the stacked series every task gate exceeded `affectedMax` because the diff was measured against the integration branch while the base was a previous change | F |
| Whole suite vs targeted test, median: api 230 s vs 24.5 s; another service 105 s vs 7 s | F |
| Cache hits 33.8 % of slot records (full tier 72 %, task tier 16.5 %) | F |
| Governed (queued) slots: 587 min queued vs 613 min running, plus 503 min queued on slots that could not run | F |
| Certification pipelines exist in 3 repos; API verify 591 s + queue 652 s; admin 567–612 s; storefront 241–311 s | F |

## E4 — Heavy commands REIN does not recognise (R2, R5)

| Fact | Grade |
| --- | --- |
| 3,027 plan tasks carry a backticked Verification. REIN 2.5.2 marks a Verification candidate-level only by exact string equality with `commands.test`, `commands.build` or `gate.fullVerify`: 27 (0.9 %) | F |
| 544 are heavy by the researcher's heuristic (CI wrappers like `mise run verify|ci` 274, other whole-suite wrappers 163, e2e 29, builds 27, bare runners 16, nested gates 10); 519 of them (95.4 %) are treated as targeted | F (heuristic labels) |
| 400 / 3,027 are compound; only the first backticked segment runs; 68 lines put heavy work in trailing prose that never runs | F |

## E5 — Model work (R3: `rein token-report --sessions`, Claude Code transcripts + Codex sessions)

| Measure | 11-30 baseline (30 d) | Since 11-30 (4.9 d) |
| --- | ---: | ---: |
| Tokens processed per day | 1.50 B | 2.51 B |
| Opus share | 88.2 % | 54.8 % |
| Native subagents / interactive / plan-discover | 38.9 / 37.4 / 17.4 % | 53.8 / 42.8 / 0.7 % |
| REIN workers + auditors | 6.4 % | 2.7 % |
| Opus subagents launched without naming a model | 449 (8.87 B) | 4 (0.10 B) |

- Only 35 of ~959 main sessions in 30 days invoked any REIN skill (plan 22, audit 11, discover 7,
  ship 2; quick, answer, role 0). 399 Orca worker sessions (100 % Sonnet) and 104 auditor sessions.
- Turns triggered by background notifications: 37.5 % of main-session tokens over 30 d, 53.4 % over
  7 d (they include the work done after the notification). Pure wait/poll turns: 0.36 %.
- Compactions: 25 / day over the last 7 d vs 4.6 / day in the baseline; cause not determined.
- Codex: 7.6 B tokens (12.6 % of Claude + Codex), none after 12-01. Tokens processed ≠ quota.

## E6 — Independent audit (R6: 198 unique independent reviews over 127 changes; 118 ship runs)

| Fact | Grade |
| --- | --- |
| First audit approved 95 / 127 changes (74.8 %); ship runs: 62 / 109 approved first time, 47 needed a fix round, 13 of those blocked again | F |
| 61 BLOCKING findings: functional 30, security 7, weak test 6, contract 5, durable state 5, concurrency 5, docs 2, scope 1 | F (classification: inference) |
| 50 / 61 (82 %) were not catchable by an existing test; all security, concurrency and durable-state findings came from probes or interleavings | inference on F |
| Every finding that blocked a second time traced to the previous fix round (PROXIMA 6 / 6; REIN 2.3.0: 81 % of lines replaced in later rounds were written by an earlier round) | F |
| False-positive rate: not measurable (no disposition field); one documented false BLOCKING (a flaky red suite) cost a 35-min fix round | F |

## E7 — REIN's own complexity (R4)

| Fact | Grade |
| --- | --- |
| Runtime 24,101 LOC (lib 22,410 in 40 modules + CLI 1,691), stdlib only; tests 35,603 LOC, 2,623 tests, 10 min 16 s per run (polling sleeps) | F |
| 27 CLI subcommands (+14 nested), ~71 config key paths (19 under `ship`), 11 env vars; one documented key read by no code | F |
| Since 2.0.0: 182 fix vs 65 feat commits; last 45 days 59 % fixes. Lines replaced by fixes that an earlier fix wrote: failure triage 95 %, affected 82 %, guard 75 %, detect 65 %, ship 57 %, quick 55 % | F |
| Native overlap (help text): Orca fully provides worktrees, worker launch with agent/model/effort, Run/Task DAG/decision gates, supervision and idempotent retry; partially lanes, audit, guard, stall detection, Q&A relay, closure, resume. Not provided: verification policy (~4.8k LOC), quota/model policy, plan-check, token accounting | F (help text only) |
| Reading a state file with `ship_state.load` renames files it cannot parse: a read-only analysis renamed 16 evidence files (restored, verified) | F ✔ |

## Corrections after the critic's round 1 (all re-derived, ✔ = re-checked by the architect)

| Correction | Grade |
| --- | --- |
| E1 overstated: a 2.4.0 Ship run (ended unapproved) and several 2.4.0 Quick runs exist on 12-04. Exposure of 2.2–2.4 is low, not zero; 2.5.x ran only in the two canaries | F |
| Guard reds and `retry_exhausted` are **not** mostly a 2.1.3 artefact: October, before 2.1.3 existed, holds 66 / 75 guard reds and 43 / 58 `retry_exhausted` gates | F |
| Of the Opus share drop (81.6 → 54.8 %), ~8 of ~27 points come from plan/discover sessions disappearing (17.4 → 0.7 %). Both effects coincide with REIN's own ENTRY change (`de71e82`), adopted by Engineering on 11-30 (`6d1ff25`) | F (attribution: H) |
| R1's "59 back-to-back duplicate full suites" were 54 cache hits whose original duration the log keeps; executed repo-gate minutes are 362, not 529 | F |
| Runner load since 11-27: Ship 9 %, Quick 8 %, non-REIN work 83 %. In the canary window four Quick runs used ~319 worker-minutes vs ~128 for both canaries | F |
| Engineering's runner already has a priority profile (`iteration`, ordered first) | F ✔ |
| Targeted is not always cheap: the API's `test:impact` on 1–2 files took 406–472 s (once 864 s timeout) while the current whole suite takes 203–219 s; admin's whole suite is now `mise run test:unit` at ~400 s (the 47 s median is an older command) | F |
| Whole-suite task gates fail 28 % (68 / 243) vs 11 % for targeted ones; part is flakiness | F |
| Engineering's `ship.models`: implement `claude/sonnet`, audit `claude/sonnet`, auditRisky `claude/opus`, `auditExclude: [codex, antigravity]` → normal audits are same-model, contrary to v2's "audit with a different model"; `brakePercent: 100` brakes only at exhaustion | F ✔ |
| Ship first-audit blocks: Oct 34 / 62, Nov 11 / 39, Dec 2 / 8 (falling; cause unknown — auditor model, version and change mix all moved) | F |
| Skill links point into mutable checkouts: 145 consumers into the local Engineering main (behind its remote); Engineering itself into an Orca worktree on a hotfix branch | F ✔ |

## Experiments (X1–X6)

| Id | Result | Grade |
| --- | --- | --- |
| X1 | Ship worker medians (n = 399): 22 turns, 1.75 M tokens, peak 96k; orientation 17 % (pooled); 21 % of read targets already read by an earlier worker of the run. One persistent session for k chained tasks costs 1.15–1.91× k fresh sessions (k = 2–6); wins at k = 2 only if ≥72 % of re-reads were avoided. Tokens only; wall time and quality not modelled | X |
| X2 | 2.5.2 still runs the whole suite at task tier in all four fallback cases (`task_gate_job` never passes `--defer-full-test`) ✔. Replay of 91 runs: deferring every whole suite to certification cuts total gate minutes 934.8 → 473.1 vs 2.5.2, but 65 / 68 whole-suite reds (31 % of executed whole-suite task gates) were not caught by the targeted Verification; of 31 with names, 16 are repo-wide contract/scan specs, 8 flakes, 4 collateral regressions, 3 inherited. Median delay to detection 50 min (p90 253), median 3 later task gates built on the defect. Net saving vs 2.5.2: central 27.5 %, pessimistic 81 min, p90-of-everything negative | X |
| X3 | 179 fix commits since 2.0.0: mechanics 32 %, policy 41 %, guard 17 %. Only 12 (6.7 %) re-implement a primitive Orca exposes. Fix-on-fix share: guard 80 %, failure classification 74 %, git mechanics 52 %, verification 45 %, Orca mechanics 25 % | X |
| X4 | Heavy-Verification detection on 239 hand-labelled lines (+80 holdout): REIN 2.5.2 recall 0.01 (F1 0.03); alias resolution (mise tasks, package scripts, `sh` scripts) F1 0.99 (holdout 1.00, not independent: repetitive templates); durations add nothing. 9 synthetic tests fail on 2.5.2 | X |
| X5 | Stacked change on 2.5.2 (19 deterministic tests, real sizes 55→116 files): task-tier selection correct while the launch head is recorded; audit receives the cumulative diff (476 files reviewed vs 116 own, all routed to Opus; brief lists ≤50 files); the parent's declared gate config is flagged by the guard; the handoff enqueues the cumulative tip and exits 126 once develop moves | X |
| X6 | Notification-triggered turns: 94 % of their tokens are in sequences doing real work; batching would save ≤0.8 % of main-session tokens. The compaction spike follows Claude Code ≥2.1.334 compacting at ~366k (vs 602k median before) | X |
| X7 | Guard, 60 unique ship rejections: 56 false (plan-file ticks and REIN's own planning commits, other sessions' commits in a main checkout, generated files, one declared gate config), 2 true (one worker's edit of the gate's typecheck command, later reverted), 2 unclear. False rejections cost 78 dispatches on already-green tasks (~13 % of 611) and 36 of 58 `retry_exhausted` gates (all answered "retry"). 87 of 98 fall in Oct 22–31; 4 in Nov, 6 in Dec (sibling ticks, fixed in 2.5.2). Quick: 12 false, 1 true, 6 unclear | X |
| X7 | Failure classification from text: on 77 retained real failure texts 2.5.2 says 30 code, 46 unproven, **0 infra**; every one of the 38 infra reds was the runner's exit 126. The code/unproven split changed no decision (escalation never used). Minimal-rule replay: mixed (recorded retries beat "ask after one" on second code reds 10 / 18; auto-waiting on exit 126 beat spending a worker) | X |
| X7 | Quick: 119 runs reached `done` (Oct 85, Nov 9, Dec 25) — as many as Ship. 124 of 207 `done` gates with an affected field ran the whole suite. Runner Nov 28–Dec 4: Quick 5.4 % of 8,613 jobs, Ship-matched 6.2 %, rest non-REIN; on 12-04 Quick was 460 of 1,084 jobs | X |
