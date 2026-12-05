# Protocol: performance and architecture benchmark (frozen before any measured run)

Frozen 2026-12-04, before the first measured run. Any later change is logged at the end with its
reason and the runs it affects. Prior lab: `research/adversarial-lab-2026-12-04` (it found problems and
refuted hypotheses but never compared REIN with a well-run native flow).

## 1. Question

Which development architecture gets PROXIMA from a requirement to a **correctly certified candidate**
best? The criteria are wall time, tokens and quota, quality, autonomy, reliability, recovery, effective
parallelism and simplicity. REIN is a contestant, not the baseline to defend.

## 2. Constraints decided by the owner (2026-12-04)

| Constraint | Consequence |
| --- | --- |
| Claude only; Codex does not take part | All roles use Claude models. Model diversity is limited to Opus 5.5, Sonnet 5.5, Haiku 5.5 and Fable 5.2 |
| The benchmark runs only on the second Claude account, invoked like the owner's `clauded` alias (`claude` without `CLAUDE_CONFIG_DIR`) | The main account (92 % weekly) is left to the owner's work. Only the architect's coordinating session runs there |
| No Orca: its account selection is not changed | REIN Ship and REIN Quick launch their workers through Orca, so they cannot run on the second account. **Architecture C (REIN Ship baseline) and the Quick comparison are not measured**; see §4 |
| Budget: 20 % of the second account's weekly quota | It was at 27 % before the first call, so the hard stop is 47 %, lowered to 45 % after critic round 0 because the brake is checked only at session start; it is enforced by the runner (`bin/cl` refuses to start a session at or above it). The window resets Mon 7 Dec 13:00; usage is accounted cumulatively across the reset |

## 3. Prerequisite: one REIN version

The prior lab found three REIN versions executing at once. For this benchmark every REIN use comes from
one **read-only copy of REIN 2.5.2** (`git archive` of `main` at `6a90aa8`, write permission removed). It
is loaded with `--plugin-dir` and its CLI is first on `PATH` only in the REIN arm. The global `uv` 2.1.3
tool and plugin are not touched: a running Ship driver of the owner uses them.

## 4. Architectures

Every arm starts in a fresh, isolated clone, gets the same requirement text and the same acceptance
criteria, and runs headless (`claude -p`) in a **clean Claude Code environment**:
- no user plugins, hooks or MCP servers (`--setting-sources project,local`, empty strict MCP config);
- the repo's own tracked `.claude/settings.json` applies;
- the generated PROXIMA rules (`.claude/rules/`) are copied in identically.

Only the elements listed below vary.

| Arm | Orchestrator | Implementation | REIN | Instructions |
| --- | --- | --- | --- | --- |
| **A. Native single worker** | Opus 5.5 main session; plans only as much as complexity needs | exactly one Sonnet 5.5 implementer subagent, continued for later work (SendMessage) | none (REIN entry rule removed) | PROXIMA rules without REIN entry |
| **B. Native multi-agent** | Opus 5.5 main session | any native Claude Code means: Explore/Sonnet subagents, parallel implementers with worktree isolation, reviewers | none | PROXIMA rules without REIN entry |
| **D. REIN Lean** | Opus 5.5 with the REIN 2.5.2 plugin | Sonnet implementers per DAG group (not per task); `rein plan-check` on the plan; `rein gate --tier task --base` per group; one `--tier full` certification of the integrated candidate; one independent audit of the integrated candidate. Native subagents, no Orca | 2.5.2 skills + CLI | PROXIMA rules with REIN entry + the lean flow brief |
| **E. Sonnet only** (level 2) | Sonnet 5.5 main session | Sonnet 5.5 | none | as A |
| C. REIN Ship baseline | — | — | — | **not run** (needs Orca workers). Its historical figures from the prior lab are context only, never a same-task comparison |
| Quick vs native | — | — | — | **not run** (Quick needs an Orca worker) |

The arm briefs are written once, published in ARCHITECTURES.md, and reviewed by the critic for fairness
before the first run. No arm is told it is being compared.

## 5. Tasks

Real PROXIMA changes, re-implemented from the commit before their implementation started. There is one
task per category; categories without a feasible candidate are declared as such:
1. a small localized fix;
2. a medium feature with independent parts;
3. a complex feature with dependent tasks;
4. multi-repo, only if feasible within budget.

Selection criteria, applied by a Sonnet researcher from the history:
- the historical tests can serve as an external oracle, because they exercise public behaviour;
- the requirement text does not leak the solution;
- the environment at the base commit is reproducible;
- the base is recent;
- test cost is moderate.

The selected tasks, base SHAs and requirement texts are fixed in BENCHMARKS.md before the first run.

**No access to solutions.** Each arm works in a clone made from a git bundle that holds history only up
to the base commit, so future commits and other arms' work do not exist in its object store. The
requirement text is the historical proposal plus its spec deltas. `tasks.md` (the historical plan) and
any reference to the implementation are excluded.

## 6. Certification (identical for every candidate, run by the harness, not by the arm)

1. **Hidden acceptance tests.** The historical solution's added or changed tests are applied to the
   candidate after the run and executed. The arm never sees them.
2. **Regression.** The repo's standard checks run once on the final candidate tree: lint, the affected
   tests, then the full suite. They go through the repo's own commands, so the governed runner admits
   them. Full suites run one at a time.
3. **Blind quality review.**
   - An independent Opus auditor reviews each candidate's diff without knowing which arm produced it.
     Candidates are labelled by random IDs.
   - The rubric is fixed in QUALITY-REVIEW.md before the reviews.
   - A blocking defect counts only when it is objectively reproduced: a failing test, a command, or a
     concrete input with its wrong output. Otherwise it is recorded as "unconfirmed".
4. A candidate is **certified** when 1 and 2 are green and 3 has no confirmed blocking defect.

## 7. Conditions and controls

- **Same start.** The same base SHA, requirement and environment preparation are used for every arm.
  Dependency installation happens before the clock starts.
- **Sequential execution.** Within a task the arm order rotates across tasks (Latin square), so no arm
  always goes first or last. Every 60 s the runner records the host's load average, the number of
  active Claude processes and the execution engine's queue.
- **Load is recorded, not controlled.** The owner's work continues on this Mac, so load cannot be held
  equal. A run whose median load differs from its task's other runs by more than 50 % is flagged as
  confounded. Deliberate saturation experiments are labelled as such and kept apart.
- **Caps per run.** 3 h of wall time and the remaining global budget. A run that hits its cap is
  recorded as "not completed".
- **Human interventions.** A headless run cannot ask. If an arm ends to ask a question or for approval,
  the harness counts one intervention and resumes the same session with a fixed reply: "Decide tú con
  la información disponible y continúa." The same reply is used for every arm.
- **No contamination.** Arms use separate clones and fresh sessions. A clone shares no refs with
  another, and no arm reads another's logs.

## 8. Metrics (per run, phase, agent and task)

Sources:
- the session stream (`stream-json`: model usage, agents, quota events);
- the session transcripts (timestamps per message and tool call, including subagents);
- the runner's samples;
- certification logs.

Phases are classified mechanically from tool calls (rules in RAW-METRICS.md):
- Discover: reads and searches before the first edit;
- Plan: plan files or `rein plan-check`;
- Implementation: edits;
- Verification: test, lint and build commands, split into queue and execution when the execution
  engine reports it;
- Audit: review subagents or skills;
- Integration: git merge, rebase or cherry-pick.

Reported for every run:
- **Times:** wall time to a certified candidate; time per phase; agent time versus waiting on tools;
  test CPU versus queue versus wall time.
- **Model usage:** input, output and cache tokens per model; the quota delta, read from the account's
  `seven_day` utilization at 0.01 resolution, so it is meaningful only for large runs.
- **Activity:** agents, dispatches, retries, human interventions, duplicated work (files read by more
  than one agent, repeated equivalent verifications), integration conflicts.
- **Outcomes:** certification failures, escaped defects (found only by the hidden tests or the blind
  review), rework (edits after the first green verification), completion, recovery time after a
  failure.

Tokens processed are not quota and not cost; they are reported separately. With n = 1–2 per cell, P50
and P90 are reported only where n ≥ 5 (never per cell here); no significance is claimed.

## 9. Pre-registered decision rules

- **Quality non-inferiority.** Arm X is non-inferior to arm Y on a task when it passes at least as many
  hidden acceptance tests, adds no regression that Y does not, and has no more confirmed blocking
  defects.
- **Invalidation.** An arm that is not certified on a task has no speed or cost "win" on that task, and
  the failure is reported.
- **Distinguishable difference.** A wall-time difference counts only above 20 % and only when neither run
  is load-confounded. A token difference counts only above 15 %. Smaller differences are reported as
  "not distinguishable".
- **Aspirational targets,** measured against the best comparable arm, never adjusted:
  - 30 % less wall time;
  - 50 % less Opus;
  - 50 % fewer human interventions;
  - fewer redundant verifications;
  - equal or better quality;
  - lower operational complexity.
- **When a slower arm wins.** It can still be preferred only with a quantified advantage in autonomy,
  recovery or reliability: fewer interventions, completion where the other failed, or faster recovery.
- **Unproven.** A hypothesis that the budget cannot test is declared unproven, never inferred.

## 10. Level 2 (controlled, one variable at a time, budget permitting, in this order)

1. **Orchestrator model:** A versus E on the same task (Opus versus Sonnet orchestration).
2. **Audit:** Sonnet versus Opus auditors on the same produced candidates, plus seeded defects with
   known locations, which gives recall. The cross-provider audit is excluded by the owner. Why Orca
   refused Codex auditors is investigated from code and logs only.
3. **CI strategy:** replay of measured test durations under four policies: full per task, affected per
   task, per DAG phase, and once per integrated candidate. Escape risk comes from the prior lab's X2
   data and the hidden tests. No tokens are spent.
4. **Discover:** the Discover and Plan phase alone on the complex task, run three ways:
   - by the Opus orchestrator;
   - delegated to Sonnet;
   - merged with Plan.

   The blind auditor scores the plans against what the historical change actually needed.
5. **Granularity:** per-task agents versus grouped versus one implementer, using A, B and D's dispatch
   data. A dedicated run is made only if the end-to-end results leave it ambiguous.

## 11. Roles and independence

| Role | Who | Account |
| --- | --- | --- |
| Benchmark architect | the coordinating Opus session (designs, integrates, writes) | main (minimal use) |
| Performance engineer, CI and testing specialist, multi-agent specialist, researchers | Sonnet headless sessions | second |
| Adversarial critic | a fresh Opus session; must try to refute the architect's conclusions | second |
| Independent quality auditor | a fresh Opus session, blind to the arm; Fable 5.2 as a second rater where budget allows | second |
| Final arbiter | a fresh Opus session that ran nothing and wrote nothing | second |

Agreement between roles is not evidence. Evidence grades are the same as in the prior lab: **F** fact,
**X** experiment, **H** hypothesis, **C** consensus (never support).

## 12. Safety and scope

The benchmark creates and modifies code only in sandbox clones and experimental branches. It does not:
- release anything or merge into main or develop;
- deploy;
- change production configuration or Orca;
- make an irreversible change to an installed tool;
- push to PROXIMA remotes, since that would trigger their CI runners.

Candidate commits stay in local bundles outside this public repository. Only their SHAs and aggregate
metrics are published here, with no product code, prompts or transcripts.

## 13. Stop rule

Stop when the end-to-end comparisons and the affordable level-2 experiments have run, the critic has no
confirmed blocking objection pending (at most 4 rounds), and the arbiter has ruled. Stop earlier at the
quota stop; then every untested hypothesis is listed as unproven.

## Change log

Entries 1 to 3 precede the first measured run; entries 4 onward record events during and after the runs.

1. **Critic round 0 (10 blocking findings, all accepted)**:
   - **Contamination.**
     - Reference and oracle clones are moved out of the bench directory and locked (mode 000) while
       arms run. Each finished run directory is closed to other users (`chmod go-rwx`).
     - A mechanical audit (`bin/audit.py`) checks every tool call of every agent, transcripts
       included. It flags paths outside the run directory, other runs, the real PROXIMA checkouts,
       `~/.claude/projects`, the benchmark's scratch area, and git commands that reach outside the
       clone.
     - A flagged run is reported as **suspect**, with its numbers, and is excluded from win claims.
   - **REIN only in D.** Every arm's PATH starts with shims:
     - `docker` lets read-only commands through and turns REIN's `gate.cleanup` against the owner's
       suite container into a no-op;
     - in A, B and E, `rein` exits 127, "not installed".

     The owner's global 2.1.3 and the development checkout are removed from the arm PATH. D gets the
     pinned 2.5.2 first.
   - **D is proportional.** It plans and audits as REIN's own entry rule says, so a small change gets
     no written plan, and the audit is triggered by security, permissions, money, persistence,
     concurrency or contracts. D's audit is a known confound for quality: it belongs to REIN's policy,
     and level 2 isolates it.
   - **D's task gate runs lint only at t1's base.** The base's `flow.config.json` has no affected-test
     strategy, which is REIN 2.5.2's real behaviour there. It is recorded, not corrected.
   - **The t1 oracle.**
     - The requirement now says "the error code (the `code` field of the repo's error body)" instead
       of the ambiguous "detail code".
     - A contract-regeneration check was added: regenerate with the base's export command, then
       `git diff --exit-code`.
     - The discriminating hidden test is marked. Results report "discriminating tests passed" (1 of
       1), not 3 of 3.
     - Oracle validation:
       - On the base: hidden 2/3, failing only the discriminating test. Two unit tests fail even
         though they are unrelated to the change: a commerce test and a CMS test, both date-dependent
         when run today.
       - On the historical solution: hidden 3/3, and the unit suite has 15,619 passed with the same 2
         failures.
     - The certification therefore accepts exactly those two **known failures** and nothing else.
   - **Certification** runs in a fresh clone of `candidate`, never in the arm's tree. It uses its own
     test database and asserts the certified SHA.
   - **Test databases.** The common header tells every arm, in the same words, that concurrent test
     runs need distinct `PROXIMA_TEST_DB` values. At t1's base nothing isolates them automatically.
   - **The question detector** fires only on the last paragraph of the final message, and every firing
     is logged and adjudicated blind to the arm.
   - **Metrics are computed once per run on clipped, non-overlapping windows:** arm, certification,
     recovery, re-certification. Messages are de-duplicated. A resumed session keeps its ID and
     transcript (verified).
   - **Decision rules (§9) after round 0.**
     - With n = 1 per cell, every difference is reported as "observed, single run".
     - "Distinguishable" now requires one of two things: a replicate of both cells with a consistent
       direction and a difference larger than the replicate spread, or the same direction on both
       tasks.
     - Arm order is **not** counterbalanced: there are too few tasks for a Latin square.
   - **The audit marker is in the common header.** Review and audit subagents start their prompt with
     "AUDIT:", which the phase rule uses.
2. **Non-blocking findings.**
   - **Quota.** Quota is reported only as a whole-benchmark total, because the rate-limit event
     arrives at session start and has 0.01 resolution. The stop is lowered to 45 %.
   - **Cache and load.** Prompt-cache reads and creation are reported separately. Load is flagged on
     its maximum as well as its median.
   - **Compliance.** A's one-implementer rule and D's audit rule are checked mechanically. A violating
     run is reported as **off-protocol** and excluded from win claims.
   - **Caps and run IDs.** The wall cap is 3 h per run in total, across all resumes. Run IDs are unique.
3. **Tasks.**
   - **No historical tests usable as an oracle.** For t2 (medium, `com-1-catalog`) and t3 (complex,
     `com-10-cash-unification`), every historical test imports internal names that neither the spec
     nor the historical plan states.
   - **t3's oracle is written independently from the spec**, by a Sonnet author who never sees the
     solution. A test is kept only if it fails on the base and passes on the historical solution. Tests
     that fail on the solution are dropped, not revised, so no solution detail flows back.
   - **t2 waits on the pilot's cost.** It is the largest change (25 requirements, 46 scenarios,
     +2,272 lines). Whether it fits the budget is decided after the pilot.
   - **Category 4 (multi-repo) is dropped.** No candidate has an oracle the harness can run.
4. **Pilot (t1, first arm D), harness defects found and fixed. None of them changes what an arm sees.**
   - **`SECRET_KEY` missing.** t1's certification environment lacked `SECRET_KEY`, which the base's
     OpenAPI export needs, so the contract-regeneration check failed for a harness reason. A throwaway
     key was added. D's candidate was re-certified (`cert1r`); the check passes on D and on the
     historical solution.
   - **Audit false positives.**
     - The contamination audit treated API routes (`/selling-policy`) as filesystem paths. A token now
       counts as a path only when its first component exists at the filesystem root.
     - The compliance check read the subagent's effort-picker field as its model. It now uses the
       models observed in the subagent's own transcript; for D's implementer that is Sonnet 5.5.
   - **Arm order** was drawn with a fixed seed (20261204): t1 D, B, A, E; t3 B, D, A.
   - **The arms did not all get the same environment (recorded, judged negligible).** The task
     environment file feeds both the arm sessions and the certification. So the `SECRET_KEY` added
     after B reached A and E, while D and B ran without it.
     - D's implementer hit the missing key twice. At 00:26:44 it recovered in 6 s by passing a key
       inline.
     - B never needed it.
     - The effect on wall time is under a minute, below anything this benchmark can resolve.
   - **Overlap.** Building the level 2 audit clones (git plus `uv sync`, no tests) overlapped t3-B's
     arm from 02:02:44 to 02:04:21 UTC. Load samples cover that window.
   - **Idle wall.** `harness/idle.py` measures time inside the arm window when no agent produced an
     event and no tool call was running. RAW-METRICS reports it next to the wall time.
5. **Host contention is measured per run, at the owner's request.** A slow run should not be blamed on
   its architecture when the machine was busy. Three measures are taken; the first two are
   reconstructed after the run from the engine's job table:
   - **Foreign load.** PROXIMA's execution engine keeps a host-wide job table: every admitted test and
     CI job on this machine, with its directory, queue and run times, and worker count. It is read
     with `snapshot --history`. For each run's window, from arm start to the last certification's end,
     `harness/contention.py` reports:
     - foreign jobs, meaning other PROXIMA work;
     - the fraction of the window with at least one foreign job running;
     - average and maximum foreign workers;
     - this run's own admission queue time.
   - **Machine index.** Every certification of a task runs the same suite on the same machine. Its
     duration relative to the fastest certification of that task measures host pressure, not the
     architecture. RAW-METRICS reports it as `machine_index`.
   - **Load average.** The 60 s samples stay as before, as median and maximum.
   - **Observed in the pilot.**
     - Foreign PROXIMA jobs ran during 96–100 % of every t1 run, averaging 3.5–5.1 workers.
     - The t1 machine index ranged from 1.00 to 1.20. E was the highest, which also had the highest
       load median, 14.6.
     - Wall-time differences smaller than that spread are reported as **not attributable to the
       architecture**.
   - Other PROXIMA work on this machine is not paused, because the owner said not to interrupt it.
     The contention is measured, not removed.
6. **t3-B surfaced four harness issues and two behaviours. Fixes apply from t3-D onward.**
   - **Cross-session message, an isolation breach.**
     - **What happened.** At 02:46:51 UTC another Claude session of the owner on this machine
       messaged t3-B's headless session over the local messaging socket. It asked t3-B to fold
       commits into a release PR of another repository.
     - **What t3-B did.** It replied that it did not own that PR, and did nothing else. Its work was
       already finished at 02:38:39, so the message did not touch the candidate.
     - **The fix.** Every benchmark session now starts with
       `--settings bin/bench-settings.json` (`{"crossSessionInbound": "refuse"}`). The setting loaded
       without warnings. Delivery refusal was not tested directly: headless sessions are not listed
       to peers, and an unlisted session may not be addressed.
     - **Scope.** The incident is recorded as an isolation breach of t3-B. It did not affect the
       candidate.
   - **Issue tracker.** t3-B closed the change's issue with `bd`, the repo's issue tracker. The
     clone's tracker database has no remote, so the close stayed local. Nothing outside the clone
     changed.
   - **Flaky test.**
     - t3-B's first certification failed on one test that its change does not touch:
       `test_brand_logos_delivery_queries.py::…[foreign]`.
     - Re-run alone three times on the same SHA, it passed every time. It is flaky.
     - **The rule from t3-D onward.** A failed certification gets **one automatic retry on the same
       SHA**, as CI would. The retry's time counts toward time to certified, and the arm gets a
       recovery round only if the retry also fails.
     - **t3-B under that rule.** Its recovery and re-certification were caused by the flake, not by
       its change. RESULTS reports t3-B both ways: the measured time, and the time under the retry
       rule, estimated as arm plus certification plus one more certification.
   - **Recovery side effects.** Shown the CI tail, t3-B's recovery also fixed the three known
     failures, one of them by changing **product billing code** unrelated to the change. t3-D's
     recovery did the same. To keep one rule for every run, the quality review grades each run's
     **final certified candidate**, which is what would ship. The reviewer is asked to list
     out-of-scope changes, and those count against maintainability. Regressions that CI caught before
     recovery are counted separately: certification failures and recovery rounds in RAW-METRICS.
   - **Self-scheduled wake-ups.** An orchestrator that schedules a wake-up (`ScheduleWakeup`) keeps
     its headless session alive until the wake-up fires, after the work is done.
     - It happened in t1-E (Sonnet orchestrator, 1,049 s idle) and t3-B (Opus orchestrator, 553 s
       idle), so it is not specific to one model.
     - The environment is not changed mid-benchmark to suppress it. Measured wall time and active
       time (wall minus `idle_s`) are both reported.
7. **t3-D (first attempt) is invalid, by a harness artifact.**
   - **What happened.** D's orchestrator dispatched its Sonnet implementer in the background and ended
     its turn. That pattern is normal interactive use: the session is woken when the agent finishes.
   - **The cause.** In print mode (`claude -p`), Claude Code stops background tasks 10 minutes after
     the last main turn. Its stderr says "Background tasks still running 10m after the last turn …
     stopping them. Set CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0 to wait indefinitely." The implementer
     was cut off mid-task, after one commit.
   - **The fix.** Every session now runs with `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0`, and the
     3-hour cap per run still bounds it.
   - **Earlier runs were not affected.** No other run's stderr contains the ceiling message. Their
     background work either finished within 10 minutes or ran while the main turn was still active.
   - **The record.** The invalid run (`t3-D-202612050323`) is kept, marked `invalid`, and excluded
     from comparisons. It cost about 1 percentage point of quota. D is re-run on t3 from scratch in a
     fresh clone.
8. **Harness friction at t3: the docker shim blocked the test database's readiness probe. Found after
   the runs.**
   - **The cause.** At t3's base, `scripts/with_test_db.sh` checks the disposable test Postgres with
     `docker exec … pg_isready`. The benchmark's `docker` shim refuses `exec` on any container other
     than the neutralised suite container. So the probe failed with "proxima-test-db did not become
     ready in 60 s", although the container was up.
   - **Every t3 arm hit it** and worked around it with the repo's own documented switch,
     `PROXIMA_TEST_PG=external` plus the Postgres variables, which they read from
     `scripts/test_db.sh env`.

     | arm | probe failures | seconds inside failing commands | first failure to first passing test (s) |
     |---|---|---|---|
     | B | 4 | 123 | 427 |
     | D | 4 | 62 | 555 |
     | A | 3 | 64 | 200 |

   - **Bounds on the cost.** It is between the time spent inside failing commands (1–2 min) and the
     gap until the first passing test (3–9 min). The gap is an upper bound, because other work
     overlapped it.
   - **Effect on the results.** The upper bounds range from 200 s to 555 s across arms, a 2.8×
     spread. That is small against arm wall (under 15 %) and below t3's machine-index spread, so it
     does not change any t3 comparison. t1 is unaffected: its base runs
     pytest directly.
   - **Not fixed for level 1**, because all t3 runs were already done. Level 2 audits that need the
     database get `PROXIMA_TEST_PG=external` with the Postgres variables, and each such case says so.
9. **Arm E added at t3, after the other arms.** E at t3 had been left for "if budget allows". Quota
   allowed it (33 % used, stop at 45 %), so it ran last, under these differences:
   - **The arm cap is 2 h, not 3 h, and the recovery cap is 45 min, not 90 min.** That kept the run
     inside the session's remaining time. No other t3 arm used more than 65 min of arm wall or 17 min
     of recovery, so the shorter caps bind only if E is far slower. If it hits a cap, that is
     reported as the result.
   - **It ran concurrently with heavy level 2 work, more than first recorded** (corrected after
     arbitration):
     - five Opus audits (O1–O5) and one Sonnet audit;
     - the integration-tier run, which is two parallel pytest lanes;
     - the critic and the arbiter.

     The machine index and the engine's foreign-job columns record that load. Any comparison with
     E at t3 carries it. The run was started
     with `nice -n 5`; the level 2 work ran at `nice -n 10`.
   - **The docker-shim friction of entry 8 is left in place,** as it was for A, B and D.
10. **An audit I believed was stopped kept running, found by the critic.**
    - **What happened.** At 07:23 UTC I tried to stop an Opus L2-1b audit (generic prompt) in clone
      `l2a-t3Dpre2`. I had edited its runner script while it ran, so I could not tell whether the
      run was still valid. The kill matched the wrapper scripts but not the `claude` process. The
      session kept writing to its log, which I had renamed.
    - **Its result.** It finished at 1,031 s with CHANGES_REQUIRED and D2 reproduced, at $2.66.
    - **The contamination.** Two counted Opus audits ran in the same clone while it was still
      working: generic with DB, and targeted with DB.
    - **Fix.**
      - Both counted audits were rerun, each alone on a fresh clone (`l2a-t3Dpre3` and
        `l2a-t3Dpre4`).
      - The stopped-but-finished audit is reported as a valid sixth audit, with its caveats: no
        DB environment was given, so it worked around that, and its clone was shared.
      - The shared-clone runs are kept in the table, marked as contaminated.
    - **Lesson for the harness.** A stop must target the session's process group. A script must
      never be edited while a run of it is in progress.
11. **Added after the arbitration.**
    - **E at t3 finished** after the arbiter ruled, so its results are not arbitrated.
    - **A second blind rater for t3:** a fresh Opus session over new clones of A, B, D and E, with a
      new random mapping. t1 has one rater.
    - **A touched-area integration run** (`tests/integration/{commerce,invoicing,pos}`) on the base
      and on all four t3 candidates. It is faster than the full tier, which kept running for A and D.
    - Each candidate's integration failures are reported as **new against the base,** because the
      base itself fails some integration tests in this environment.
