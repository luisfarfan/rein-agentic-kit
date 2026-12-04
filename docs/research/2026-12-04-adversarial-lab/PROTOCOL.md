# Adversarial engineering lab: protocol (frozen 2026-12-04, before any proposal)

Scope: REIN 2.5.x (HEAD of this repository is 2.5.2, `6a90aa8`) and its use in PROXIMA
Engineering with Orca 1.4.280, Claude Code 2.1.337 and codex-cli 0.172.0. First mission:
research and isolated experiments only. Nothing in `plugins/rein/` changes, nothing is
released, no consumer is updated.

## Roles

| Role | Who | Writes | Never |
| --- | --- | --- | --- |
| Principal architect | main session (Opus) | proposals, revisions, final architecture | approves its own proposal |
| Adversarial critic | separate Opus agent, sees proposals and evidence files, not the architect's reasoning | counterexamples with evidence, alternatives | generic objections without a record, file or reproducible case |
| Researchers | Sonnet agents R1–R6 | evidence files under the session scratchpad, aggregates here | proposals |
| Experimental engineers | Sonnet agents X1… | experiments, simulations, tests that fail on the current version | change the runtime |
| Arbiter | separate Opus agent that ran nothing and wrote nothing above | verdict per decision | accepts a claim because several models agree |

Cheap models do mechanical work (inventories, parsing, replays, test writing). Opus is used only
for the architect, the critic and the arbiter.

## Decisions under evaluation

A1 modality selection (native first, Quick, Ship) · A2 Discover and distribution of cognitive work ·
A3 plan granularity and task grouping · A4 one agent per task vs persistent session per domain ·
A5 parallelism, lanes and worktrees · A6 context reuse · A7 deterministic integration vs integrator
agents · A8 targeted verification, cache and evidence (incl. full suites in task gates and heavy
commands not recognised) · A9 independent audit · A10 one certification per candidate (incl.
stacked plans) · A11 recovery, concurrency, resources and quota · A12 provider-native capabilities ·
A13 REIN's accidental complexity · A14 adoption in Engineering.

## What a proposal must contain

1. The concrete problem, demonstrated. 2. Its evidence. 3. Alternatives, always including "change
nothing". 4. Benefits, costs and risks. 5. Conditions under which it would be worse. 6. An
experiment that could confirm or refute it.

## Evidence grades

- **F — fact:** read from real records or code with a reproducible command; carries a denominator.
- **X — experimental result:** from a controlled experiment of this lab; carries n and its limits.
- **H — hypothesis:** plausible, not demonstrated.
- **C — opinion or consensus:** never evidence, whatever the number of models agreeing.

A recommendation needs F or X support. An H may be recommended only as an experiment.

## Rounds

At most four adversarial rounds per decision (proposal → critique → revision/abandonment →
…). A round that adds no new evidence ends the debate for that decision; the arbiter rules on what
exists. A refuted proposal is corrected or abandoned, never re-argued without new evidence.

## Stop rule

The research ends when (a) no confirmed blocking objection is pending, (b) every decision has
compared its relevant alternatives including no change, and (c) each recommendation rests on F or
X. Whatever remains unproven is listed explicitly.

## Privacy

Raw evidence (paths, change names, per-run tables) stays in the session scratchpad. Files in this
folder carry aggregates only: no real code, prompts, transcripts or customer data.
