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
- **Not done: the second rater.** It was planned but not run, for lack of time inside the session.
  Its absence is a limitation, not a result.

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

### The escape this exposed

**Reading the scores.**
- D is 1 point above A on each axis, from one rater with partial blinding. That is not
  distinguishable.
- A's only confirmed finding is spec-literal.

At t3's base, the CI run for each change runs `tests/unit` only. The certification reproduced that run,
so it accepted B. `tests/integration` runs in CI only nightly or on manual dispatch. B's candidate
would have turned that nightly gate red. It is counted as an **escaped defect** for B. The
integration-tier check on the base and on all three candidates follows below.

