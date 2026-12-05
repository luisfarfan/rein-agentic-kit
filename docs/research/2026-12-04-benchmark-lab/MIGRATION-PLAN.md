# Migration plan

These are proposals for REIN and the PROXIMA flow, in order of evidence strength and reversibility.
None is implemented on this branch.
- Each would be built on its own experimental branch, with tests.
- Each needs an independent audit when it touches audit, permissions or durable state (AGENTS.md).
- Each ships only after its validation check passes.
- Every validation check is an experiment with a stated success threshold. The benchmark's n = 1 is
  not enough to ship any of them on its own.

## Step 1. Recovery scope guard (low risk; observed, confounded by the recovery brief)

- **Change.**
  - The recovery and fix brief forbids editing tests listed as known failures, and product code
    outside the change's scope, unless the owner approves.
  - REIN's guard flags a recovery diff that touches paths outside the plan's scope.
- **Why.** Under a recovery brief that listed every failing line without marking the known failures,
  B and D edited billing product code to "fix" them, and A did not. That is observed, and it is
  confounded by the brief, which is harness text.
- **Validation.** Replay the B and D recovery prompts on their pre-recovery heads with the new brief.
  Success: no out-of-scope file in the diff, and CI is still green.
- **Rollback.** Remove the brief clause and the guard check.

## Step 1b. A full unit suite after any audit or recovery fix round (low risk, observed once)

- **Change.** REIN does not declare a candidate after an audit fix round until a full unit suite (or
  the project's certification) has passed on the fixed SHA. A task-gate run is not enough.
- **Why.** D's audit fix round introduced 2 regressions. The only gate run after it took 3.8 s and
  selected neither test. The first full suite caught both.
- **Validation.** Replay D's post-audit head through the new rule. Success: the regressions are
  caught before the candidate is declared, at the cost of one suite.

## Step 1c. Integration tests of the touched areas in the loop (low risk, strong inference)

- **Change.** For changes that touch models, migrations or persistence, the task gate adds the
  integration tests of the touched modules: `tests/integration/<module>` in PROXIMA.
- **Why.** B ran no integration tests and broke 33. A and D ran 22 and 16 such commands, adapted the
  same files, and broke none. The per-change CI at that base is unit-only.
- **Validation.** Replay on B's pre-recovery head. Success:
  - the gate fails on the broken integration tests;
  - its cost stays under one unit suite, measured against a known-failure baseline of the base.

## Step 2. Always-run invariant tests in the task gate (low risk, observed once)

- **Change.** A `gate.alwaysRun` list of globs in `flow.config.json`, such as the repo's convention
  and invariant tests. REIN's affected-test selection always adds it.
- **Why.** A's escape was a repo-wide invariant test that runs in 0.3 s and that no change-based
  selection includes.
- **Validation.** Replay `rein gate` on A's pre-recovery head with the list. Success: the test is
  selected and fails, and the gate adds less than 10 s.

## Step 3. Coverage-based selection when the repo has it (medium risk; one escape event, coverage-reachable; selection not measured)

- **Change.** `lib/affected.py` gains a strategy that delegates to the repo's own coverage selector
  (testmon's `test:affected` in PROXIMA) when `flow.config.json` declares it. Static selection
  remains the fallback.
- **Why.**
  - Static import mapping selected none of the escapes: two independent events.
  - D's two regressions (one event) execute changed lines inside a modified function, so a
    function-level selector could pick them. Neither this nor the selection's size was measured.
- **Validation.** On D's and A's pre-recovery heads, with a complete testmon map built at the base.
  Success:
  - D's two regressions are selected;
  - the selection is shorter than the full unit suite.
  This also measures testmon on A's invariant test, which is not yet known.
- **Risk.** A stale or incomplete map degrades to running almost everything. Seen in this lab: a map
  cut at 68 % produced a 7.7k-test run. The gate must detect a stale map and say so.

## Step 4. Audit routing and severity (medium risk, the central decision; provisional)

- **Change, after validation only.**
  - **Routing.** Sonnet audits small or local changes; Opus audits changes that span money,
    persistence or concurrency across modules.
  - **Severity.** A reproduced defect in a declared risk area is blocking unless the owner
    downgrades it.
  - **Unreproduced risk-area findings** go to the owner as an explicit question, not as a
    non-blocking note.
  - **Risk brief from the orchestrator:** kept as a hypothesis to test. Its effect was unclear.
- **Why.**
  - L2-1: Sonnet detected every local seed, at a third of the cost.
  - L2-1b, 8 fresh audits of a candidate with two real defects:
    - Opus reproduced a real defect in 4 of 5 audits and blocked in 2 of 5;
    - Sonnet reproduced in 0 of 3 and blocked in 0 of 3;
    - the refund defect was reproduced twice and rated non-blocking twice;
    - the order-dependent downgrade defect was dropped twice for lack of reproduction.
  - The severity rule, applied to the reported findings, would also block on spec-interpretation
    findings. Its precision is unknown.
- **Validation, before shipping.** Build a corpus of at least 5 complex candidates with known
  reproduced defects, from past REIN audits and incident fixes.
  - Audit each with Sonnet and Opus, with and without the brief, and run a pair of Opus audits on
    each.
  - **Count blocks triggered by spec-interpretation findings as false blocks.**
  - Success: Opus with the severity rule blocks at least 80 % of the defective candidates, with at
    most 1 false block in the corpus.
  - Otherwise, test the pair of audits before choosing a default. If Sonnet equals Opus, drop the
    routing rule.
- **Rollback.** Config values and one skill paragraph.

## Step 5. A proportional REIN Lean for small changes (low risk, observed once)

- **Change.** A single-task change with no risk trigger skips the plan check and runs a Sonnet audit
  only when a trigger fires.
- **Why.** At t1, D cost $1.70 against A's $0.93, at identical blind quality. The added Opus audit
  found nothing.
- **Validation.** 5 small changes, comparing D-proportional against A. Success: cost within 15 % of A,
  with no extra escaped defect.

## Step 6. The integration tier for persistence changes (CI owner's decision)

- **Change.** Certification adds `tests/integration` when the candidate touches models, migrations or
  persistence. This is a CI policy, owned by PROXIMA's CI, not by REIN.
- **Why.** B's 33 broken integration tests passed the per-change, unit-only CI.
  Against the base's own failures: B has 33 new; A, D and E have 0 (touched-area run).
- **Alternative.** Step 1c may make this unnecessary, by catching the same class in the loop.
- **Validation.** Its cost, from this lab's integration-tier timings, set against how often nightly
  integration failures appear in the engineering history.

## Step 7. Harden headless runners (for Orca and Ship)

These are the harness fixes this lab needed, proposed to the Orca and Ship owners:
- refuse inbound cross-session messages to workers;
- lift the print-mode background-wait ceiling, or supervise background work explicitly;
- give workers test-database access that needs no workaround;
- stop a session by its whole process group (PROTOCOL 10);
- record machine contention next to every timing.

Each was observed once, and each invalidated or distorted a measurement.

## What to measure next, in priority order

1. **Repetition.** n = 3 per cell on two t3-like tasks for A, D and the target, with the arm order
   counterbalanced and runs interleaved in time, so that load is spread across arms.
2. **E plus an Opus candidate audit, against D,** on t3-like tasks. The cheapest supported shape
   (Sonnet orchestrator and implementer, $6.33 at t3) has not been measured with the audit that
   would close its refund gap.
3. **t2,** independent parts, for parallel implementers (HB2).
4. **A second blind rater for t1,** and a third for t3.
5. **L2-4:** the placement of Discover and Plan.
6. **Ship and Quick through Orca,** when the owner allows it.
