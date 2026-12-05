# Quality review

## Rubric (fixed before any review)

The independent auditor is a fresh Opus session. It receives, for each candidate:
- the requirement text and the acceptance criteria every arm received;
- the candidate's diff from the base, labelled only by a random ID;
- read access to the candidate's clone at its final commit, with the run's logs removed.

It is not told which architecture produced the candidate, how many candidates exist, or the
certification results.

For each candidate it reports:

| Item | Scale | Definition |
| --- | --- | --- |
| Requirement coverage | 0–10 | share of requirements and scenarios implemented as specified |
| Correctness defects | list | each with severity (blocking / major / minor) and a **reproduction**: a failing test it writes, a command, or a concrete input with the wrong output. A blocking defect without reproduction is recorded as "unconfirmed" |
| Regressions risk | list | behaviour outside the requirement that changed |
| Tests | 0–10 | do the candidate's own tests exercise the requirement's behaviour, including its error paths |
| Maintainability | 0–10 | fit with the repo's conventions (AGENTS.md, rules), naming, duplication, dead code, scope creep |
| Security/data | list | permissions, tenant isolation, money, persistence or concurrency issues, each with reproduction or marked unconfirmed |

Scoring:
- A candidate's **confirmed blocking defects** come only from reproduced findings.
- A finding the harness cannot reproduce by running the auditor's reproduction counts as a **false
  positive**.
- A defect found only by the hidden acceptance tests, and missed by the arm's own verification, counts
  as **escaped**.
- The same auditor reviews every candidate of a task in one session, in a random order. A second rater
  (Fable 5.2 where the budget allows, otherwise a second fresh Opus) reviews the same candidates
  independently, and disagreements are listed rather than averaged.

## Results

**How the review was run.**
- One fresh Opus 5.5 session per task (`AUDIT:` prompt, no REIN plugin), in neutral clones named
  `qr-<task>-k<n>`. The mapping from clone to run was drawn at random and kept out of the reviewer's
  reach.
- Each candidate is the run's final certified commit.
- **The blinding was partial.** Commit messages and the plan or tasks files a candidate carries can
  hint at the method, for example a ticked OpenSpec task list. No candidate names its architecture.
- **A second rater, for t3 only.** It ran after the arbitration, in a fresh Opus session, on new
  clones (`qr2-t3-k*`) with a new random mapping. It covered A, B, D and E, since E had finished by
  then. t1 has one rater.

### t1, small permission fix (review cost $1.06, 591 s)

| run (blind label) | coverage | tests | maintainability | blocking or major defects | notes |
|---|---|---|---|---|---|
| A (k3) | 10 | 9 | 7 | 0 | style nits only: a private import across modules, an import inside a function |
| B (k4) | 10 | 9 | 7 | 0 | no `ErrorCode` entry (rule 56); the service parameter fails open by default; 2 unrelated test date fixes |
| D (k2) | 10 | 9 | 7 | 0 | `actor_permissions=None` skips the check, documented with no caller today |
| E (k1) | 9 | 8 | 6 | 0 | check in the router (against AGENTS.md); stricter than specified for an explicit null |

All four are correct; the four review probes passed on each. The reviewer found nothing that
separates A, B and D. E is a notch lower on placement and convention.

### t3, complex chain (review cost $2.80, 46 turns)

| run (blind label) | coverage | tests | maintainability | blocking or major defects | notes |
|---|---|---|---|---|---|
| D (k1) | **9** | **9** | **8** | 0 | one `cash_drawer` module shared by POS, relief, commerce and the dashboard; a reversible, rerunnable migration; a guard against refunds after close; 117 adapted integration tests pass. Out of scope: the billing fix and two test fixes from recovery |
| A (k3) | 8 | 8 | 7 | 0 | complete and green. One **minor** finding, confirmed with a review test: a cash refund of a closed shift's sale paid from another drawer lowers no drawer. **The reviewer notes this is spec-literal behaviour, which A's own test asserts.** So it is a disagreement over the spec, not a defect against it. The relief certificate write takes no lock (unconfirmed). Production code checks for test doubles. No out-of-scope changes |
| B (k2) | 8 | 5 | 6 | **1 major, confirmed: 33 existing integration tests fail** (legacy fixtures and removed functions, never adapted). Likely source, by inference: B ran no integration tests in the loop, while A and D ran and adapted these files | also, unconfirmed: the post-close refund defect that D's in-arm audit had found and fixed in D, and the relief close without a lock. Out of scope: the billing fix, two test fixes, a dashboard contract doc |

### t3, second rater (review cost $7.31; a different session, labels and order)

| run (blind label) | coverage | tests | maintainability | confirmed major defects | other confirmed |
|---|---|---|---|---|---|
| D (k4) | **9** | **8** | **7** | 0 | 0. The rater singles out its tested handling of same-shift, other-shift and post-close refunds |
| A (k2) | 8 | 7 | 7 | **1:** a cash refund of a closed shift's sale, paid from a later shift, is subtracted from no drawer, and A's own test asserts it | lint (I001) in two touched test files |
| E (k3) | 8 | 8 | 7 | **1:** the same post-close refund gap as A | the commerce contract gains an optional field, which the spec forbids; lint (I001) |
| B (k1) | 9 | 6 | 6 | **1:** 15 existing commerce integration tests left failing | |

**Where the two raters agree and disagree (A, B and D).**
- **Both rank D first.** It is 1 point above A on most axes in both reviews.
- **Both find B's broken integration tests.** Rater 1 counted 33; rater 2 counted 15 in the commerce
  files it ran. The full integration tier against the base gives **33 new failures** (31 in
  commerce, 2 in invoicing).
- **They disagree on the severity of A's refund finding.**
  - Rater 1 called it minor and spec-literal.
  - Rater 2 called it a major money-integrity gap, and found the same gap in E.
  - D does not have it: its audit's fix round addressed this refund class (D1).
  - The disagreement mirrors the auditors' own split over whether D1 is a defect or a spec
    ambiguity (EXPERIMENTS, L2-1b).

**Reading the scores, given two raters.**
- D's lead over A is consistent, but small: 1 point.
- Whether A and E carry a major defect depends on how the spec's refund wording is read. The owner
  of the requirement would have to rule.

### The escape this exposed

At t3's base, the CI run for each change runs `tests/unit` only. The certification reproduced that run,
so it accepted B. `tests/integration` runs in CI only nightly or on manual dispatch. B's candidate
would have turned that nightly gate red. It is counted as an **escaped defect** for B.

**The full integration tier, against the base.** In this environment the base itself fails 200
integration tests, so each candidate is compared with the base:
- B: 233 failing, **33 new** (31 in commerce, 2 in invoicing), 0 base failures fixed.
- D: 200 failing, **0 new**.
- A: 201 failing. Its 1 "new" failure is an order-dependent test that also fails alone on the base,
  so **0 are attributable** to A.
- In the touched-area run (commerce, invoicing, pos), A, D and E have 0 new failures and B has 33.

The touched-area integration tests (commerce, invoicing, pos) for all four candidates are in
EXPERIMENTS L2-3, point 4.

