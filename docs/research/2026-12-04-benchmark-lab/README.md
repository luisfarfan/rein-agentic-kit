# REIN performance and architecture benchmark lab (2026-12-04/05)

**Goal.** Find, by experiment, the most efficient AI-assisted development architecture for PROXIMA,
without favouring REIN. Native flows were run against REIN 2.5.2's policy on real PROXIMA changes,
with hidden tests, fresh-clone certification, a blind quality review and controlled audit
experiments.

**Status.** This is research only. Nothing here changes REIN or any product repo. This branch is never
merged.

## Read in this order

1. [RESULTS.md](RESULTS.md): the answers to the 12 questions, each labelled observed, replicated,
   inference or not measured.
2. [TARGET-ARCHITECTURE.md](TARGET-ARCHITECTURE.md) and [MIGRATION-PLAN.md](MIGRATION-PLAN.md): what to
   change, and how to validate each change first.
3. [BENCHMARKS.md](BENCHMARKS.md): the level 1 end-to-end runs. [EXPERIMENTS.md](EXPERIMENTS.md): the
   level 2 controlled experiments. [QUALITY-REVIEW.md](QUALITY-REVIEW.md): the blind review.
4. [DEBATE.md](DEBATE.md) and [ARBITRATION.md](ARBITRATION.md): an adversarial critic attacked the
   results, and an independent arbiter ruled.
5. [PROTOCOL.md](PROTOCOL.md): the method, plus the change log of every deviation and harness defect.
   Also [ARCHITECTURES.md](ARCHITECTURES.md) (the arm briefs), [HYPOTHESES.md](HYPOTHESES.md)
   (registered before measurement) and [RAW-METRICS.md](RAW-METRICS.md) (every number).
6. `scripts/`: the harness, sanitized. Paths are placeholders, and there are no prompts with product
   content and no transcripts.

## The headline, with its limits

**Every cell is n = 1.** This headline was rewritten after an adversarial critic and an independent
arbiter checked the results against the raw data.

- **A and D are indistinguishable on blind quality, and the proposed target is not cheaper than
  D.** A is native, an Opus orchestrator with one Sonnet implementer; D is REIN Lean.
- **Small change (t1).** A matched D's quality at 45 % lower cost.
- **Complex change (t3).**
  - D's independent Opus audit removed one unambiguous defect and one contested one. Its fix round
    introduced two regressions that only the full suite caught.
  - On the same code, fresh Opus audits reproduced a real defect in 4 of 5 runs, and fresh Sonnet
    audits in 0 of 3. Whether a found defect blocked depended on a severity judgement that REIN
    does not specify.
- **Testing.**
  - The arm that ran no integration tests in the loop (B) broke 33, invisible to per-change CI.
  - The arms that ran them (A, D) did not.
  - REIN's static test selection missed every escape.
- **Time.** A was faster than D on both tasks, by the protocol's own rule. At t3, A also ran in the
  quietest window.
- **(Post-arbitration) The Sonnet-only flow (E) matched A at t3 for about two thirds of A's cost.**
  - It cost $6.33 against A's $9.61 and D's $13.32.
  - It passed its first certification and broke no integration test.
  - The second rater scored its quality in A's band, and flagged the same refund gap that D's audit
    had fixed.
  - It is one late run under shorter caps.
- **Directions to validate.**
  - Native first, one Sonnet implementer per dependent chain, under an Opus or (per E) a Sonnet
    orchestrator.
  - Integration tests of the touched areas in the loop.
  - A full suite after any audit fix round.
  - An independent audit routed by risk: Sonnet for local changes, Opus for multi-module money,
    persistence or concurrency. It needs a severity rule whose false-block rate is measured first.
  - A recovery that stays in scope.

## Not measured

- REIN Ship and Quick, or anything else that needs Orca: excluded by the owner.
- Codex and Gemini: excluded by the owner.
- The medium task with independent parts, multi-repo work, and the placement of Discover and Plan.
- A second quality rater for t1. t3 has two.

## Data handling

The repo is public:
- The only candidate identifiers published are commit SHAs.
- No product code, hidden tests, prompts or transcripts are published, and the requirements appear
  only as one-line summaries.
- The aggregates in RAW-METRICS are computed from local logs that stay on the owner's machine.
