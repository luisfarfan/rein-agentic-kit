# Results

This version incorporates every ruling of the independent arbiter ([ARBITRATION.md](ARBITRATION.md)) on
the adversarial critic's findings ([DEBATE.md](DEBATE.md)). Four results arrived after the arbiter
ruled, so **they are not arbitrated**, and each is marked "(post-arbitration)":
- E at t3;
- a second blind rater for t3;
- the touched-area integration run;
- the full integration tier.

**How to read this.**
- Every claim is labelled:
  - **observed**: measured once, n = 1;
  - **replicated**: seen in two or more independent measurements;
  - **inference**: reasoning from the evidence, not measured;
  - **not measured**.
- No claim here is statistically significant. These are directions for a decision, sized by what one
  run can show.
- **Two noise figures, both real.**
  - The same unit suite varied 59 % in duration across runs on this machine.
  - The whole certification window (sync, hidden tests, extra checks, suite) varied 93 %.
- **Arm order was not counterbalanced.** A ran last at t3, in the quietest window: load median 8.6
  against 11.5–17.1, and a foreign engine job present during 48 % of the window against 72–91 %.
- **Token cost is not shown to be independent of load.** D was observed polling slow tests over
  extra turns, and each extra turn costs tokens.

## The headline

**At n = 1, A (Opus orchestrator + one Sonnet implementer) and D (REIN Lean) are indistinguishable on
blind quality. The proposed target built on A's shape is not cheaper than D.** Built on E's
Sonnet-only shape (post-arbitration), it projects about 28 % cheaper, but that projection is not
measured. The differences that matter:
1. **B ran no integration tests in the loop and broke 33.** The per-change, unit-only CI did not
   catch it.
2. **D's independent audit removed one unambiguous defect (D2) and one contested one (D1).** Its fix
   round introduced two regressions that only the full suite caught.
3. **On the same complex candidate, fresh Opus audits found real defects; fresh Sonnet audits almost
   never did.** Whether a found defect blocked depended on a severity judgement that REIN does not
   specify.
4. **A was faster than D on both tasks,** by the protocol's own rule (29 % at t1, 25 % at t3). At t3
   A ran in the quietest window, and D's time includes the fix-round regressions.
5. **(Post-arbitration) The Sonnet-only flow E matched A at t3 for about two thirds of A's cost.**
   - It cost $6.33 against A's $9.61 and D's $13.32.
   - It passed its first certification and broke no integration test.
   - The second rater scored it 8, 8, 7, the same band as A. The rater also flagged in E the same
     post-close refund gap as in A, which D's audit had fixed.
   - E ran last, under shorter caps and alongside level 2 work.

## What was measured

| | t1, small permission fix | t3, complex dependent change |
|---|---|---|
| A: Opus orchestrator + exactly 1 Sonnet implementer | ✔ | ✔ |
| B: native multi-agent | ✔ | ✔ |
| D: REIN Lean (REIN 2.5.2 policy, native execution) | ✔ | ✔ |
| E: Sonnet orchestrator + 1 Sonnet implementer | ✔ | ✔ (post-arbitration; run last, under shorter caps, alongside level 2 work: PROTOCOL 9) |
| C: REIN Ship, REIN Quick | not measured: they need Orca, which the owner excluded | |
| t2 (medium, independent parts), multi-repo | not measured: not enough time | |

Level 2:
- **L2-1:** 16 audits on t1, seeded defects plus a clean control.
- **L2-1b:** 8 fresh audits of D's complex candidate before its audit.
- **L2-3:** the test-selection replay and the integration tier.
- **Blind quality review:** one rater for t1; two for t3, the second post-arbitration.
- **L2-4:** not run.

**Total spend.**
- About $90 API-equivalent over 50 headless sessions, and 8 points of the benchmark account's weekly
  quota (27 % → 35 %).
  - Level 1: $49 (t1 $4, t3 $45, including E and one invalid run).
  - Level 2 audits: $19.
  - Blind reviews: $11.
  - Critic and arbiter: $7.
  - Probes: $4.

## Answers to the 12 questions

### 1. When does Native beat REIN?

- **On the small change, A matched D's quality at 45 % lower cost** (observed at t1):
  - A cost $0.93 and D $1.70;
  - the blind scores were identical (10, 9, 7), and both passed their first certification;
  - D's extra arm time (312 s) was a third its audit (105 s), which found nothing; most of the rest
    was one 499 s unit-suite run by its implementer.
- **On the complex change, A was cheapest. D's quality was not distinguishable from A's, and its
  audit removed real defects** (observed at t3):
  - **Cost:** A $9.61, B $12.98, D $13.32.
  - **Blind quality:** D was 1 point higher than A (9, 9, 8 against 8, 8, 7), from one rater with
    partial blinding.
  - **A's only confirmed finding** follows the spec literally, and A's own test asserts it, so it is
    disputed.
  - **D's audit.** It removed D2, the downgrade aborting on a unique index, which is unambiguous
    and was reproduced by three separate audits. It also removed D1, a refund after close, which its
    reproducing auditors call a spec ambiguity. **Its fix round introduced two regressions,** which
    a single 3.8 s task-gate run did not select and the first full suite caught.
  - **B** carries the only major defect: 33 failing integration tests.
- **(Post-arbitration) The native Sonnet-only flow E was the cheapest at both sizes:** $0.42 at t1
  and $6.33 at t3. At t3 it passed its first certification, with second-rater quality in A's band.
- **Answer (inference from two tasks).** Native flows (A, E) beat REIN Lean on cost on both task
  sizes, and A beats it on time by the protocol's rule. REIN's measurable value was its independent audit on a risky change.
  A native flow with that audit would cost roughly what D costs (question 12).

### 2. When do Quick or Ship add value?

**Not measured.** Both delegate to Orca workers, which the owner excluded. Question 9 lists what
this lab learned about running agents headless.

### 3. Who does Discover?

**Not measured** (L2-4 was not run). The only contrast is **confounded**.
- B's orchestrator explored and implemented itself, and B was the lowest in quality.
- But B also ran no integration tests.
- So this does not show whether an exploring Opus orchestrator buys quality.

What was observed: A's thin orchestrator (13.9k Opus output at t3) let one Sonnet implementer do its
own exploration, and the result was complete and green.

### 4. Who plans?

**Not measured** (L2-4). Every arm planned inside its orchestrator. D's REIN plan check passed on its
first try at both tasks.

### 5. How should implementation be distributed?

- **One Sonnet implementer completed each dependent chain** (observed in A, D and E at t3). All three
  passed 3/3 discriminating tests. In E, a Sonnet orchestrator dispatched that implementer once.
- **B's "multi-agent" became "Opus implements, Sonnets write tests"** (observed). Three Sonnet
  subagents each wrote one test area in parallel, in the shared tree, while Opus wrote the production
  code.
  - B's arm was the fastest (2,852 s).
  - B is confounded on quality, because it also skipped integration tests. So "one implementer beats
    several" is **not tested**.
- **Parallel implementers on truly independent parts: not tested** (t2).

### 6. Is an integrator needed?

**No integrator was needed in any run** (observed). No merge conflict occurred, and B's parallel
subagents wrote separate files. A conflict-heavy case was not tested.

### 7. What is the optimal CI strategy?

- **Test time must be read by tier** (observed at t3):

  | arm | integration-test commands in the loop | integration (s) | unit, affected and gate commands (s) | integration tier broken? |
  |---|---|---|---|---|
  | A | 22 | 1,363 | 1,019 | no: 0 new failures |
  | D | 16 | 745 | 840 | no: 0 new failures |
  | B | 0 | 0 | 1,201 | **yes: 33 new failures against the base** (31 commerce, 2 invoicing; full tier and touched-area run agree) |
| E (post-arbitration) | 3 | 36 | 907 | **no: 0 new failures** (touched-area run) |

- **The in-loop unit selections cost two to three unit suites and missed every escape** (observed).
  - Escapes: one in A, a repo-wide invariant test; two in D, introduced by the audit fix round.
  - All of them were caught by the first full unit suite.
- **Running the touched integration files at all is, by strong inference, what kept A, D and E
  clean.** A and D ran, and adapted, the same integration files that fail in B.
  - (Post-arbitration) E ran the main one, `commerce/test_cash_closing_certificate`, once for 17 s,
    adapted it, and broke nothing.
  - So the time spent did not matter. Running the files did.
- **The certification reproduced the base's per-change CI, which runs `tests/integration` only
  nightly.** So it passed B.
  - The full integration tier, against the base: the base itself fails 200 tests in this
    environment. B fails 233, so **33 are new.** D fails 200, so 0 are new. A fails 201: its 1 "new"
    failure is order-dependent, since it also fails alone on the base, D and E.
  - The touched-area run (commerce, invoicing, pos): the base fails 29, B 62 (33 new), and A, D and E
    29 each (**0 new**).
- **REIN 2.5.2's static selection missed all the escapes** (replicated: two independent events, on
  two candidates). The escaped tests reach the change through other modules.
- **D's two regressions execute changed lines inside a modified function,** so a function-level
  coverage selector **could** select them. That was not measured, nor was the selection's size. A's
  escape is an invariant test that no change-based selection includes.
- **Recommended strategy (inference):**
  1. **In the loop:** the changed tests and coverage-selected tests, plus the repo's invariant tests
     on every run, plus the **integration tests of the touched areas** whenever the change touches
     models, migrations or persistence.
  2. **One full unit suite on the integrated candidate,** with one automatic retry on the same SHA
     for flakes. **Re-run it after any audit or recovery fix round.** D's fix round shows why.
  3. **Integration tier:** keep it in the loop for the touched areas, or add it to certification for
     persistence changes, measured against a known-failure baseline of the base.
  4. Do not repeat **unit** selections once certification is coming.

### 8. What is the optimal audit strategy?

- **On small, local changes, Sonnet detected every seeded defect** (observed, L2-1). This tested
  attention, not depth.
  - Scored against the ground truth registered before the audits, Sonnet blocked on 3/3 seeds and
    Opus on 2/3.
  - Opus rated s2 non-blocking because it is latent (not exploitable at that base). That is
    recorded, not re-scored.
  - Neither model made a false blocking finding on the five unseeded candidates.
  - A Sonnet audit cost about a third of an Opus audit.
- **On the complex candidate, Opus found real defects where Sonnet almost never did** (observed,
  L2-1b). There were 8 fresh audits of D's code before its audit: Sonnet 3, Opus 5, of which 2 ran
  on clean clones.

  | | Opus | Sonnet |
  |---|---|---|
  | audits that noticed at least one real defect | 5 of 5 | 1 of 3 |
  | audits that reproduced at least one | 4 of 5 | 0 of 3 |
  | audits that blocked | 2 of 5 | 0 of 3 |

  - On like-for-like clean pairs (same prompt, DB access, own clone), Sonnet reproduced 0 and blocked
    0, while Opus reproduced 2 and blocked 1.
  - D2 was reproduced in 3 of its 5 sightings and dropped for lack of reproduction in 2.
  - D1 was reproduced twice by Opus and rated non-blocking both times.
- **The targeted risk brief had no consistent effect** (n = 1–2 per cell). The in-arm audit, the only
  one that blocked on both defects, had a 229-word brief written in context. The gap between it and
  the fresh audits is confounded:
  - the brief;
  - the inherited environment;
  - about 1.5 times the tokens.
- **Severity, not detection, decided most outcomes.** Applied mechanically to the reported findings,
  a rule of "a reproduced defect blocks" would make Opus block in **5 of 5**. But it would also block
  on findings outside the ground truth, such as spec interpretations, a flaky test or a renamed key.
  So its precision is untested.
- **Recommended (provisional defaults, to be validated by MIGRATION Step 4):**
  - one independent audit of the integrated candidate;
  - **Sonnet** for small, local changes;
  - **Opus** for changes spanning money, persistence or concurrency across modules;
  - a severity rule for reproduced risk-area defects, **with its false-block rate measured before
    adoption**;
  - unreproduced risk-area findings go to the owner, not to the bin;
  - **a full suite after the audit's fix round.**

### 9. What should Orca own?

**Not measured** (Orca was excluded). This lab's harness had to supply each of these to get
trustworthy headless runs, which is evidence of what a runner must own (inference):
- isolation between sessions (a cross-session message reached an arm);
- supervision of background work (print mode stopped a background implementer);
- a stop that kills the whole session (PROTOCOL 10);
- caps and a quota brake;
- test-database access without workarounds (PROTOCOL 8);
- recording of machine contention.

Delegated execution belongs to Orca; policy (when to audit, what to test) does not.

### 10. REIN: what to keep, simplify, modify or remove

| element | verdict | evidence |
|---|---|---|
| Risk-triggered independent audit | **keep** | it removed D2, an unambiguous defect, at t3; 0 false blocking findings in the lab |
| Full suite after the audit's fix round | **add** | D's fix round introduced 2 regressions, which one 3.8 s gate run missed |
| Audit model routing | **modify, provisionally**: Sonnet local, Opus multi-module risk | L2-1, L2-1b; validate in Step 4 |
| Severity of reproduced risk-area findings | **specify**, after measuring false blocks | L2-1b: D1 reproduced twice and rated non-blocking twice |
| Affected-test selection (`lib/affected.py`) | **modify**: always-run invariant tests; coverage strategy where the repo has one | static selection missed every escape |
| Integration tests of touched areas in the loop | **add** to the task gate for persistence changes | B broke 33 without running them; A and D ran them |
| Task gate | **keep**, but it is not a substitute for the full suite | 1 run of 103 s and 2 of 4 s; none selected the escapes |
| Recovery scope | **modify**: the recovery brief marks known failures, and the guard flags out-of-scope edits | under a brief that did not mark known failures, B and D edited billing code and A did not |
| Plan check and audit on small changes | **simplify** | t1: D's extra cost bought no finding |
| Anything to remove | **none demonstrated** | |

### 11. Modality and model per feature type

| feature type | recommended | evidence |
|---|---|---|
| Small, local | **A, or E** when the lower convention score is acceptable. E (Sonnet only) cost $0.42 against A's $0.93, scored one blind point lower, and idled on a self-scheduled wait | t1, observed |
| Complex dependent chain (money, persistence) | **A's or E's shape, plus an Opus audit of the candidate,** with in-loop integration tests of the touched areas and a full suite after the audit's fixes. (Post-arbitration) E, Sonnet only, matched A's quality and outcome at about ⅔ of A's cost. Neither A nor E had an audit, and both carry the refund gap that D's audit fixed | t3, observed, n = 1 |
| Independent parts, multi-repo | not measured | |

### 12. Target architecture and its real improvement

See [TARGET-ARCHITECTURE.md](TARGET-ARCHITECTURE.md). **The target has no cost case over D.**
- **Cost.** A's measured $9.61, plus about $3.2 for the audit that caught both defects (estimated
  from its tokens), gives ≈ $12.8 plus a fix round. That is not distinguishable from D's $13.32. A
  fresh Opus audit costs $2.0–2.7, but it caught at most one of the two defects as blocking.
- **(Post-arbitration, not ruled on) With E's shape instead of A's,** the projection is $6.33 + about
  $3.2 ≈ $9.5 plus a fix round: roughly 28 % below D. This is still a projection from measured
  parts, and E's single run carries the late-run caveats.
- **Its case, if any, is in defect handling,** and none of it was measured as a whole:
  - integration tests of the touched areas in the loop;
  - a full suite after audit fixes;
  - a specified severity rule;
  - a recovery that stays in scope;
  - a cheaper audit on small changes.

## The registered hypotheses

These were registered before measurement ([HYPOTHESES.md](HYPOTHESES.md)), and each is judged by its
own criteria at n = 1.

| hypothesis | verdict | basis |
|---|---|---|
| HA1, Sonnet-only reaches A's certified quality | **supported at t1 and (post-arbitration) at t3,** by its registered criterion | t1: certified, 0 confirmed defects, one blind point lower. t3: certified first try, 0 new integration failures, second-rater scores 8, 8, 7 against A's 8, 7, 7; the same confirmed major refund finding as A; one more confirmed minor (an optional contract field) |
| HA2, HA3 | **not tested** | L2-4 not run |
| HA4, a short brief is enough | **consistent, not tested** | A: 1.9M Opus cache read, against 34.4M for B and 17.3M for D; no controlled contrast |
| HB1, HB2 | **not tested** | no per-task fan-out; t2 not run |
| HB3 | descriptive | B ran 3 parallel test writers while Opus wrote the production code |
| HC1, deterministic integration suffices | **supported, weakly** | no conflict, but no parallel edits of shared files |
| HD1, affected tests plus one certification | **falsified** by its own criterion | certification caught regressions that the in-loop selections missed, in 2 of 3 t3 candidates |
| HD2, a selection costs more than the suite | **not supported as registered** | no single selection run exceeded a suite (the largest: B's `test:affected`, 389 s, against a 509–549 s suite). Cumulative in-loop test time exceeded a suite several times over (descriptive) |
| HD3, repeats | **weak** | one identical repeat (A, t3); the share was not computed |
| HE1, Opus finds more real defects | **refuted as registered** on local seeded defects (3/3 each). **Not tested as registered** on complex changes | L2-1b, one candidate: Opus reproduced a real defect in 4 of 5 audits, Sonnet in 0 of 3 |
| HE2 | **not tested as designed** | there were no per-task audits |
| HE3, reproduce-or-downgrade loses no real defect | **falsified in spirit, not as registered** (D2 is not seeded) | 2 of D2's 5 sightings were dropped for lack of reproduction; 3 forced the adverse order and reproduced it |
| HF1, native B matches D at lower cost | **falsified at t3**; holds at t1 | t3: similar cost, and B has 1 major defect |
| HF2, REIN's policy prevents defects native flows let through | **inconclusive** | against B, supported (B has 1 major defect, but by inference that comes from B skipping integration tests, not from lacking REIN). Against A, it rests on one spec-literal finding |
| HF3 | **untestable** | no arm asked for an intervention |

## What was not demonstrated

- Anything about Ship, Quick or Orca (C).
- t2, multi-repo work, and the placement of Discover and Plan (L2-4).
- Any statistical difference: n = 1 per cell, and the arm order was not counterbalanced.
- **The quality review had one rater,** with partial blinding.
- That a coverage selector (testmon) selects the escapes, or how large its selection is.
- That the severity rule, a second audit or the risk brief improve audits beyond this one
  candidate.
- That the target architecture beats D on anything measurable.
- (Post-arbitration) That E's t3 result holds beyond one late run under shorter caps. It was not
  arbitrated.
- Codex and Gemini: excluded by the owner.
