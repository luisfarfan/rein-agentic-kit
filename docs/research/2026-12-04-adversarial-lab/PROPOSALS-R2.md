# Architect's proposals, round 2

Revisions after the critic's round 1 and experiments X1–X6. Each entry states what changed and why.
Abandoned proposals stay listed so nobody re-argues them without new evidence.

| R1 | Status in R2 | Reason |
| --- | --- | --- |
| P1 one REIN per project | **revised** (immutable versioned install) | critic: the "pin" is a path into mutable checkouts ✔ |
| P2 defer heavy checks | **split**: P2a kept, P2b replaced | X4 supports detection; X2 + critic refute blanket deferral |
| P3 runner priority | **abandoned** | priority profile exists ✔; REIN is 17 % of runner load |
| P4 fresh agent per task | kept, scope narrowed | X1 (tokens); wall time unmeasured |
| P5 audit | **revised** (cross-model, no circular field) | critic: same-model audits ✔; disposition circular |
| P6 stacks as one change | **reversed** to a `Stacked on:` header | critic + X5: the series could not be one change |
| P7 shrink to policy | **revised**: no automatic sunset; (d) dropped | critic: sunset deletes unconfigured features; X3: 6.7 % native-mappable |
| P8 batching | **abandoned** | X6: ≤0.8 % saving |
| P9–P12 | kept / merged | see below |

---

## P1′ (A14) — An immutable REIN per project version, checked at every entry point

**Problem.** Three versions executed at once (E1). The consumers' "pin" is a symlink into a mutable
checkout: 145 consumers into a local main behind its remote, Engineering itself into a hotfix
worktree (corrections ✔). The global 2.1.3 ran the Ship driver because the skill runs a bare `rein`.

**Proposal.** (a) Each released version is installed once, immutably (e.g. a versioned tool
directory or wheel; never a working tree). (b) The project declares the version it requires (one
key in `flow.config.json`, e.g. `"rein": "2.5.2"`); every entry point — CLI, ship driver, quick
`done`, auditor and worker briefs, `bootstrap`/`doctor` — refuses on mismatch with a one-line fix.
(c) Skill links and briefs target the versioned install, not a checkout. (d) State files, events and
gate logs record the version.

**Alternatives.** 0 — no change. 1 — R1's shim to the vendored copy (refuted: the copy is mutable and
was mid-hotfix). 2 — global install only, no declared version (no protection against skew).

**Benefits / costs / risks.** Removes skew at its source; makes every later census attributable.
Cost: small (version key, one check in the CLI entry, link targets in Engineering's sync). Risk: a
refused run when the owner upgrades one side only — the refusal must name the command that fixes it.

**Worse when.** Rapid local iteration on REIN itself: the REIN repo is exempt.

**Experiment / acceptance.** 7 days after adoption: 0 executions or records with a version other than
the declared one (`ps` scan + record field); 0 skill links into a git working tree.

---

## P2a (A8) — Recognise heavy Verification lines by resolving aliases

**Problem.** 2.5.2's deferral of candidate-level Verification depends on exact string equality and
catches 1 % of heavy lines (E4, X4).

**Proposal.** Replace equality with alias resolution (mise tasks, package scripts, `sh` scripts, one
or two levels): a Verification that runs an un-narrowed test runner, a build, an e2e run, a
`ci`/`verify`/`validate` wrapper over those, or a nested `rein gate` is candidate-level and joins
2.5's existing "once per repo on the candidate" path. `plan-check` reports such a line as IMPORTANT
so the planner narrows it. **No new policy**: this makes 2.5's stated rule true.

**Alternatives.** 0 — no change. 1 — extend the equality list (still blind to drift: the configured
command changed over time). 2 — duration-based (X4: adds nothing, false positives).

**Benefits / costs / risks.** Removes duplicate whole-suite executions inside Verification (544 lines;
inferred 541 min at medians). Risk: a heavy line that checks something the gate does not (a build,
e2e) runs later, once per repo — the same trade 2.5 already made for exact matches.

**Worse when.** A repo's aliases are dynamic (generated scripts) — falls back to "targeted", today's
behaviour.

**Experiment / acceptance.** X4's 9 failing tests pass; precision ≥0.95 and recall ≥0.95 on a fresh
labelled sample from a repo not used in tuning.

## P2b (A8) — Do not defer whole-suite fallbacks by policy; remove their causes

**Problem.** Task-tier whole suites are ~30 % of gate minutes (E3) and 2.5.2 still runs them in every
fallback case (X2 ✔). But X2 shows they catch what targeted checks miss: 31 % of executed whole-suite
task gates found failures the Verification did not, detected a median 50 min later with 3 tasks built
on top if deferred. Part of that is flakiness (28 % vs 11 % red rate). Blanket deferral is refuted.

**Proposal.** Keep whole-suite fallbacks at task tier. Remove their causes instead:
(i) configure an affected strategy wherever one is missing — the largest cause (690 / 994), and the
measured fix (admin: 602 / 604 whole-suite before its strategy, 14 / 45 after);
(ii) stop old REIN versions from running new configs (P1′; 83 min of `unknown strategy 'angular'`);
(iii) Engineering fixes slow affected selection where it costs more than the suite (API `test:impact`
406–472 s vs suite 203–219 s).
A cost-based or invariant-set deferral is **not** recommended until the experiment below separates
real escapes from flakes.

**Alternatives.** 0 — no change. 1 — R1's deferral (refuted by X2). 2 — run repo-wide invariant
specs (contract, migration, scan) at every task and defer the rest (H: 16 / 31 named escapes are of
that class; their cost is unmeasured).

**Worse when.** A repo's whole suite is flaky: then fallbacks waste retries — handled by the flake
classification, not by deferral.

**Experiment.** For the 65 escapes: rerun the failing test on the task's commit and on its parent
(in a lab copy) to split real defects from flakes; measure the cost of an invariant-only slot.

---

## P4′ (A4, A3) — Keep one fresh agent per task; granularity rule unchanged

Unchanged in substance. Narrowed claim: X1 shows a persistent session is more expensive **in worker
tokens** (2 % of all tokens). The wall-time cost of a task boundary (~150 s between sessions + one
gate per task) was not measured; merging chained tasks is not recommended without that measurement.

---

## P5′ (A9) — Independent audit, actually independent

**Problem.** Audits find what tests miss (E6: 82 %). But Engineering's normal audits are Sonnet
reviewing Sonnet, with Codex excluded (✔) — the v2 rule "audit with a different model" is not met.
First-audit block rate is falling (34 / 62 → 11 / 39 → 2 / 8), cause unknown.

**Proposal.** (a) Normal audits use a different model from the implementer: Engineering sets
`ship.models.audit` to `claude/opus` (auditors are ~0.7 % of tokens; median auditor session 0.96 M
tokens, X1) or re-admits Codex. (b) REIN warns when the resolved auditor equals the implementer's
model. (c) No runtime field for false positives: a monthly lab sample of audits is adjudicated by an
independent reviewer (fixed / disputed / accepted-risk), which also measures yield per auditor model.
(d) Keep two fix rounds and the scoped re-audit — the re-audit is what catches fix-round regressions.

**Alternatives.** 0 — no change. 1 — audit optional by risk (refuted for Ship by E6). 2 — R1's
self-filled disposition (circular).

**Worse when.** Opus capacity is braked: then the existing fallback order applies, with the warning.

**Experiment.** 30 days: blocking yield and adjudicated false-positive rate per auditor model.

---

## P6′ (A10) — `Stacked on: <change>` for stacked plans

**Problem.** Stacks are real and could not have been one change (a later change was planned after an
earlier lab ended red; one change is a human sign-off). On 2.5.2 the remaining costs are audit scope
(476 files reviewed vs 116 own; all routed to Opus; brief capped at 50 files), guard false positives on
the parent's declared config, and a handoff that enqueues the cumulative tip (X5).

**Proposal.** One plan header naming the parent change. REIN uses the parent's recorded head as the
diff base for audit scope, risky-routing and guard; it does not hand off a stacked change until its
parent is integrated, and then hands off only the top. No other stack machinery.

**Alternatives.** 0 — no change. 1 — plan stacks as one change (refuted for this series). 2 — full
stack management (rebase automation) — not justified.

**Worse when.** The parent is rewritten after the child starts: the recorded head is stale; the
driver must detect it and ask.

**Experiment.** X5's tests (c), (b4), (e) turn green; the next real stack's audits cover only own files.

---

## P7′ (A13, A12) — Shrink by evidence, not by rule

**Problem.** 24k LOC, 59 % fixes recently, fix-on-fix concentrated in policy heuristics (guard 80 %,
failure classification 74 %), not in mechanics (X3: only 6.7 % of fixes re-implement Orca primitives).

**Proposal.** (a) Freeze new Ship mechanics until P1′ has landed and 2.5.x has real runs.
(b) After P1′, a 30-day versioned census of feature use; the owner decides removals per feature
(no automatic sunset — escalation reads 0 only because it was never configured; Human review was used).
(c) Simplify the two fix-on-fix heuristics only if X7 shows a minimal rule matches real outcomes as
well. (d) Move lab tooling (`token-report`, `usage-report`) out of the runtime package (no behaviour
change). Delegating mechanics to Orca is **not** proposed (X3).

**Experiment.** X7 (guard true/false positives; triage replay vs a minimal rule); the census.

---

## P8′ (A1, A2) — REIN's highest-leverage artifact is its instruction layer

**Problem / evidence.** The largest measured shift in model work coincided with REIN's ENTRY change
adopted on 11-30: plan/discover sessions 17.4 % → 0.7 %, Opus 81.6 % → 54.8 %, subagents naming a
model 97 % (E5; attribution H). Notification batching is abandoned (X6).

**Proposal.** Keep native first as the default modality and treat ENTRY/skills as the primary product
surface: every change to them gets a before/after token census and an outcome check. The outcome
effect of collapsing Discover/Plan is **unmeasured** — measure it (below) before any further cut.

**Experiment.** Changes started before vs after 11-30: first-audit blocking, fix rounds, reverts and
reopenings per change, matched by size and repo.

---

## P9′ (A5, A7) — Deterministic integration stays; lanes stay off in Engineering until measured

Deterministic `--no-ff` integration is kept (no counterexample). Lanes were used only in two canaries;
63 % of runs have no independent tasks; lanes multiply concurrent gates on a shared runner whose queue
was the canaries' main wait. Engineering's remote main sets `lanesPerRepo: 2`: recommend 1 until a
census shows runs with independent tasks and runner headroom.

## P10′ (A11) — Recovery and quota: no new mechanism; record the brake setting

Retries and guard reds predate 2.1.3 (correction), so they are not a version artefact; X7 decides
whether the guard's rejections are worth their dispatches. `brakePercent: 100` makes the quota brake
fire only at exhaustion: an owner decision to record, not a defect.

## P11 / P12 — unchanged

No new wrappers over provider-native features. Certification pipelines: extend `integrationReady`
where Ship runs; stacked handoff handled by P6′.

## New — P13 (A1) Quick is a first-class load and must be governed like Ship

Quick runs used more runner capacity than the canaries in their window and 8 % of runner load since
11-27, yet no proposal covered them. **Pending X7's census:** what tier their `done` gate runs, and
whether it follows the same bounded task tier as Ship.
