# Architect's proposals, round 1

Each proposal: problem · evidence · alternatives (incl. no change) · benefits/costs/risks · when it
would be worse · experiment. Evidence ids refer to [EVIDENCE.md](EVIDENCE.md) (E1–E7) and to the
experiments X1–X6 (results in the scratchpad until the arbiter accepts them). A proposal marked
**pending** waits for the named experiment.

---

## P1 (A14, A13) — One REIN per project, recorded in every artifact

**Problem.** Fixes and features do not reach real work. Three versions ran at once; the Ship driver
was a global 2.1.3 installed a month earlier; 2.2–2.5 had ~zero production exposure (E1).

**Proposal.** (a) Skills and worker briefs invoke `<plugin-root>/bin/rein` unconditionally (drop the
"only if `rein --version` differs" clause). (b) The global `uv` tool is removed, or replaced by a shim
that execs the project's pinned copy and refuses when there is none. (c) Every state file, event and
gate-log record carries `rein_version`; a driver warns when resuming state written by another
version. (d) Release train: no new minor release while the previous one has fewer than five real runs
in the consumer.

**Alternatives.** 0 — no change (keep relying on the agent noticing a version mismatch). 1 — only a
global install, drop the vendored copy (loses Engineering's hash-pinned governance). 2 — only the
vendored copy (this proposal without the shim).

**Benefits / costs / risks.** Every later decision becomes measurable and attributable; fixes land.
Costs: a few lines in skills/briefs and records; owner uninstalls one tool; slower releases. Risk: a
stale pinned checkout (8 commits behind today) still lags — the sync step must be part of adoption.

**Worse when.** REIN itself is under development and needs to run its working tree: exempt the REIN
repository explicitly.

**Experiment.** After adoption, a 7-day scan of processes and records: 100 % of REIN executions and
records carry the pinned version. Unit test: no skill or brief contains a bare `rein ` command.

---

## P2 (A8) — Task tier bounded by construction; heavy checks once per candidate

**Problem.** Whole suites at task tier are ~30 % of all gate minutes and ~79 % of task-tier test
minutes (E3). Heavy Verification lines pass as "targeted" 95 % of the time because detection is
string equality (E4).

**Proposal.** (a) The task tier runs lint, typecheck, the task's Verification when it is targeted, and
affected tests only when the selection is not the whole suite. A whole-suite selection, a missing
strategy, or a heavy Verification is **recorded as deferred** and run by the candidate's single
certification (the project pipeline when `gate.integrationReady` exists, else one local full gate at
the end of the run). (b) Exception by cost, not by syntax: a whole suite whose measured median is
under a budget (initially 60 s) may run at task tier. (c) Heavy detection by the best detector of X4
instead of equality. (d) `plan-check` reports a Verification that names no test file or id as
IMPORTANT, so the planner fixes it before any worker starts.

**Alternatives.** 0 — no change (2.5.2 already defers whole-suite selections, but only with
`integrationReady`). 1 — extend the equality list with known wrappers. 2 — cost-based only (needs
history; the first run is blind). 3 — plan-time rule only.

**Benefits / costs / risks.** Fewer full-suite executions per task; shorter queues. Cost: regressions
outside the task's tests surface at certification, one fix task later. Risk: in repos without a
pipeline, one red at the end blocks the whole run; a flaky end gate hurts more.

**Worse when.** Escapes (failures only a whole suite sees) are frequent, or the suite is cheap
(then (b) applies).

**Experiment.** X2 (replay three policies over real runs, count escapes and net minutes) and X4
(detector precision/recall). **Pending.**

---

## P3 (A8, A11) — Targeted task checks should not wait in the certification queue

**Problem.** Governed slots spent as long queued as running; a 2.5.0 canary had 16 of 22 gates
capacity-blocked and took ~144 min for two tasks (E2, E3).

**Proposal.** Engineering gives short, targeted task-tier slots a separate priority (or runs them
locally when their median is under the budget of P2), and keeps governed execution for
certification. REIN changes nothing if the runner exposes priority through `REIN_EXEC_*`.

**Alternatives.** 0 — no change. 1 — more runner capacity. 2 — local execution for all task tiers.

**Benefits / costs / risks.** Removes the dominant wait of the 2.5 canaries. Risk: local test load
with many concurrent agents on the workstation (the reason the runner exists).

**Worse when.** Targeted tests share heavy infrastructure (database) and contend locally.

**Experiment.** In Engineering's runner logs: queue time of task-tier slots by size before/after a
priority class; flake rate of local targeted runs under concurrent load. **Hypothesis (H).**

---

## P4 (A4, A3) — Keep one fresh agent per task; keep the current granularity rule

**Problem tested.** Would a persistent session per domain/chain be cheaper than a fresh worker per task?

**Evidence.** X1: orientation is 17 % of a worker's tokens (pooled); 21 % of read targets were read by
an earlier worker of the same run; context grows 1.7–3.8k per turn; a persistent session costs
1.15–1.91× the fresh sessions for k = 2–6 chained tasks, and only wins at k = 2 if ≥72 % of re-reads
were avoided (measured 21 %). Independence of the auditor also requires a separate session.

**Proposal.** Change nothing in the unit of work. The plan rule "split only for parallelism, repos,
risk or recovery" stays.

**Alternatives.** 1 — persistent worker per chain (refuted on cost by X1). 2 — merge chained tasks
into bigger tasks (equivalent to 1 in tokens; saves gates and starts).

**Worse when.** Tasks share a large, expensive-to-load context that is not in files (e.g. a browser
session, a long investigation); then a persistent session may win. Not observed in Ship runs.

**Experiment.** Done (X1, n = 399 workers). Quality effect not measured.

---

## P5 (A9) — Independent audit stays mandatory where it is; measure its false positives

**Problem tested.** Is the audit worth its cost?

**Evidence.** E6: first audits block 25–43 %; 82 % of blocking findings were beyond any existing test,
including every security, concurrency and durable-state finding; repeat blocks come from fix rounds.

**Proposal.** Keep: audit at the end of every Ship run and for risky native changes (ENTRY's list);
Opus for risky/large; at most two fix rounds; re-audit scoped to the earlier findings plus the fix
diff. Add one field per finding — `disposition: fixed | disputed | accepted-risk` — so the
false-positive rate becomes measurable.

**Alternatives.** 0 — no change. 1 — audit optional by risk only (October proposal). 2 — Opus for
every audit.

**Benefits / costs / risks.** Retains the only defence that caught security/concurrency defects.
Cost: ~15–40 min per blocked change. Risk: the new field is noise if nobody fills it — the driver
fills it from the next round's verdict.

**Worse when.** A project's tests already encode those risk classes (none observed).

**Experiment.** 30 days of dispositions: false-positive rate and cost per real defect.

---

## P6 (A10) — A stack is one candidate

**Problem.** Stacked changes are cut from an unintegrated parent; REIN measures diffs against the
integration branch, so affected selection, audit scope and handoff inflate (E3; R5).

**Proposal.** **Pending X5.** Preferred direction, without new machinery: plan a stack as one change
with phased tasks and dependencies (one candidate, one certification). Only if X5 shows that is not
workable: a `Base: <change>` header that sets the diff base for affected selection and audit scope,
and defers certification to the top of the stack.

**Alternatives.** 0 — no change (manual stacks). 1 — full stack support in REIN.

**Worse when.** Changes in the stack need separate human review or separate delivery.

**Experiment.** X5 (deterministic reproduction on 2.5.2 with the real series' sizes).

---

## P7 (A1, A12, A13) — REIN shrinks to policy; mechanics belong to Orca and the providers

**Problem.** REIN governs ~3 % of model work (E5) but carries 24k LOC whose recent history is 59 %
fixes, concentrated where fixes repair earlier fixes (E7). New Ship mechanics shipped faster than they
were used (E1, E2: lanes 2 / 118 runs, run evidence 0, escalation 0).

**Proposal.** (a) Freeze new Ship mechanics until P1 has landed and 2.5.x has real runs. (b) Sunset
rule: a feature with no production use 30 days after adoption (measured from versioned events) is
removed. (c) Move lab tooling (`token-report`, `usage-report`, ~2.4k LOC) out of the runtime package
into the lab. (d) Where X3 shows defects concentrate in mechanics Orca already provides natively,
delegate those mechanics instead of fixing them again. **(d) pending X3.**

**Alternatives.** 0 — keep growing. 1 — big-bang rewrite as a thin plugin over Orca's Run/Task DAG.
2 — this incremental freeze + sunset.

**Benefits / costs / risks.** Fewer modules to keep correct; adoption becomes possible. Risk: removing
something that was unused only because the wrong version ran — hence the clock starts after P1.

**Worse when.** Usage is low for reasons other than value (version skew, missing docs).

**Experiment.** X3 (root causes of fixes); 30-day usage census after P1.

---

## P8 (A1, A2, A6) — The main lever is native-session hygiene, not Ship

**Problem.** ~96 % of tokens are native (interactive + subagents). Opus share fell from 88 % to 55 %
when subagents started naming a model — an instruction/config change, not a runtime feature (E5).
Notification-triggered turns grew to 53 % of main-session tokens and compactions rose 5× (E5).

**Proposal.** Keep native first and model naming. **Pending X6:** if acknowledgement turns are a large
share, the entry instructions ask the main session to collect background results in batches and to
keep supervision out of the context-heavy session.

**Alternatives.** 0 — no change. 1 — route more work through Ship.

**Worse when.** Notification turns are mostly real integration work (then batching only delays).

**Experiment.** X6.

---

## P9 (A7) — Keep deterministic integration

**Evidence.** Lanes merge with `--no-ff` in 0.17 s; overlapping work is redone on the trunk (one more
session); no integrator agent is needed in any observed run. **Proposal:** no change. **Worse when:**
overlap redo becomes frequent once lanes are really used. **Experiment:** conflict-redo rate in the
30-day census.

## P10 (A11) — Recovery, concurrency and quota: no new mechanism

**Evidence.** 58 `retry_exhausted` gates and 75 guard reds (37 plan-file ticks) were produced largely
by the 2.1.3 driver; 2.5.2 fixes the tick case (E2). Escalation was never exercised. **Proposal:** no
new mechanism; re-measure after P1. **Experiment:** the same census.

## P11 (A12) — Provider-native features

Orca already runs worktrees, launches, DAGs and supervision; Claude Code and Codex offer headless,
background and review modes (E7). **Proposal:** no new REIN wrapper over them; prefer native where X3
finds REIN re-implementing mechanics.

## P12 (A10) — Certification pipelines

Certification exists in 3 repos and takes 4–21 min (E3). **Proposal:** Engineering extends
`integrationReady` to the repos with Ship runs before relying on P2's deferral there; until then the
single local full gate per run applies.
