# Ship benchmarks: lanes, deferred candidate checks, run evidence

What changed, measured three ways: a deterministic simulation that drives the real decision core,
a replay of 79 real ship runs, and a canary run through Orca. The numbers are a guide to where time
goes, not a promise: every limitation is listed at the end.

## What is compared

| | Before | After |
|---|---|---|
| Tasks of one repo | One at a time (one worktree per repo) | Independent tasks with disjoint `Paths:` at once, in lanes (`ship.lanesPerRepo`) |
| A gate waiting for runner capacity | Holds its whole repo | Holds only itself; independent work goes on |
| Candidate-level Verification (`gate.fullVerify`, `commands.test`, `commands.build`) | Run after every task | Run once per repo on the integrated candidate, or owned by the certification when `gate.integrationReady` hands off |
| The auditor's `rein gate` on the tree Rein's repo gate just passed | Re-runs every slot in repos with `gate.execution` | Reuses that pass (run evidence, same key, this run only) |

## 1. Deterministic scenarios

`python3 tests/bench/ship_sim.py` drives `ship_decide.decide` with a virtual clock. Only the world
is scripted (worker durations, gate results, merge outcomes, the audit's verdict); every decision is
Rein's own. Step costs are rough means of the measured runs below (targeted gate 1.5 min, one
full-suite Verification 2.9 min, repo gate 6 min, audit 12 min). `tests/test_ship_bench.py` holds
the guarantees these numbers rely on: every run ends approved with every task done, no task ever has
two live sessions, after is never slower and spends no extra session except a redo after an overlap,
a restart mid-run loses and duplicates nothing.

| Scenario | Wall min (before → after) | Sessions | Full-suite runs per task | Auditor full gates | Gate min | Max parallel |
|---|---|---|---|---|---|---|
| sequential | 72 → 66 | 5 → 5 | 0 → 0 | 1 → 0 | 18.0 → 12.0 | 1 → 1 |
| independent same repo | 104 → 68 | 6 → 6 | 0 → 0 | 1 → 0 | 19.5 → 13.8 | 1 → 3 |
| partial deps | 75 → 51 | 6 → 6 | 0 → 0 | 1 → 0 | 19.5 → 13.7 | 1 → 2 |
| multi repo | 60 → 42 | 7 → 7 | 0 → 0 | 1 → 0 | 27.0 → 21.2 | 2 → 4 |
| integration conflict | 58 → 46 | 4 → 5 | 0 → 0 | 1 → 0 | 16.5 → 12.2 | 1 → 3 |
| failing targeted test | 72 → 42 | 5 → 5 | 0 → 0 | 1 → 0 | 18.0 → 12.2 | 1 → 3 |
| final certification red | 64 → 46 | 4 → 4 | 0 → 0 | 1 → 0 | 22.5 → 16.6 | 1 → 2 |
| runner no capacity | 58 → 32 | 4 → 4 | 0 → 0 | 1 → 0 | 19.5 → 13.8 | 1 → 3 |
| orchestrator restart | 60 → 42 | 4 → 4 | 0 → 0 | 1 → 0 | 16.5 → 10.6 | 1 → 2 |
| worker interrupted | 66 → 36 | 5 → 5 | 0 → 0 | 1 → 0 | 16.5 → 10.7 | 1 → 3 |
| audit blocking | 82 → 58 | 5 → 5 | 0 → 0 | 2 → 0 | 28.5 → 16.6 | 1 → 2 |
| candidate level verifications | 105 → 57 | 7 → 7 | 3 → 0 | 1 → 0 | 29.7 → 18.3 | 1 → 3 |

The integration-conflict scenario spends one more session: the task whose lane met files merged
since is redone alone on the trunk. That is the price of never merging overlapping work blindly.

## 2. Replay of real runs

113 ship runs of one production user (4 repos, 334 plan tasks, 707 worker dispatches) were read from
their state files and gate logs. Measured, before these changes:

- 17 % of the task phase was a runnable task waiting for its repo (1,023 task-minutes); in single
  runs up to 60 %.
- 249 of 473 task gates fell back to the whole test suite: 154 had no affected strategy, 56 hit a
  bug that took a `requirements.py` module for a pip manifest (fixed), 40 exceeded `affectedMax`.
  Test slots ran 1,015 min, 860 of them as whole suites.
- Capacity waits were 6 min in total; 119 reds were implementation defects, 13 infrastructure.

The 79 runs with complete timing were replayed through the decision core with their real
dependencies and real task durations (gates and audit at zero cost, task phase only). The "before"
model reproduces the measured task phase (5,754 vs 5,750 min), which validates it. The old plans
declare no `Paths:`, so "after" assumes every pair of tasks without a dependency path is disjoint:
an upper bound.

| | Task phase, sum over 79 runs |
|---|---|
| Before (model / measured) | 5,754 / 5,750 min |
| After, `lanesPerRepo: 2` | 5,279 min (−8.3 %) |
| After, `lanesPerRepo: 3` | 5,228 min (−9.1 %) |
| Critical path (no plan can go below) | 5,204 min (−9.6 %) |

Most runs are chains (50 of 113 have no two independent tasks), so lanes help a minority a lot and
the rest not at all. Verification work is where most of the time goes: the affected-strategy fix and
deferred candidate checks remove most per-task whole-suite runs, and run evidence removes the
auditor's repeated repo gate.

## 3. Canary through Orca

A three-task change in a sandbox repo (`lanesPerRepo: 3`, `maxConcurrentWorkers: 2`, an integration
handoff): T001 and T002 independent with disjoint `Paths:`, T002's Verification ending with the
repo's whole suite, T003 depending on both. Observed:

- T001 ran in the trunk worktree and T002 in lane `L1` at the same time (their gates 5 s apart).
- T002 was merged into the trunk by a `--no-ff` merge commit in 0.17 s, its lane head kept under
  `refs/rein/lanes/<change>/T002/…`; T003 started only after that merge.
- The whole suite never ran locally: it was reported "deferred to the certification (not yet
  passed)" by the gate, the summary and the auditor's brief.
- The auditor's `rein gate` reused the repo gate's pass (no second test run).
- The lane worktree was removed through Orca at the end. 3/3 tasks done, audit approved, 18 Sonnet
  turns, no Opus.

## Limitations

- Lanes need `Paths:` in the plan. Disjoint paths are judged by literal prefixes, conservatively; a
  semantic coupling between disjoint files (an import, a shared contract) is caught by the repo gate,
  the certification and the audit, not by the scheduler. Tasks sharing a contract must declare
  `Depends on`.
- Work that reaches files merged since its lane started is redone alone on the trunk: one more session.
- Stacked plans (a base that is not yet in the integration branch) are not eligible for the
  integration handoff; the local full gate runs instead.
- Run evidence is on by default in repos with `gate.execution` (`gate.execution.runEvidence: false`
  turns it off). It reuses a pass only within one run, for the identical tree, command, env and
  execution identity; inputs outside those (an external service's state) are not part of its key.
- The simulation's step costs are means, not distributions; the replay is an upper bound.
