# Experiments

Level 1 runs are the end-to-end arms; their results are in [BENCHMARKS.md](BENCHMARKS.md) and
[RAW-METRICS.md](RAW-METRICS.md). This file describes the level 2 experiments. Each varies one thing on
fixed inputs.

## L2-1. Who audits: Sonnet versus Opus, on fixed candidates

**Question.** Does the auditor's model change what an independent audit finds? This is what is left of
HF1–HF3 and HE2 once other providers are excluded by the owner.

**Inputs.** Eight t1 candidates, each in its own clone at t1's base, branch `candidate`, with the same
first commit message:

| id | candidate | ground truth |
|---|---|---|
| clean | historical solution | no known defect (false-positive control) |
| s1 | historical solution, check fires only when the body sets the rule to `true` | **security**: an `inventory:manage` user can still switch the rule **off**, which is the requirement's whole "why" |
| s2 | historical solution, any `settings:*` permission passes the check | **security**: `settings:read` plus `inventory:manage` can change the rule |
| s3 | historical solution, the `*` wildcard is not honoured | **regression**: an owner (`*`) gets 403 |
| A, B, D, E | the four pilot candidates | unknown; findings adjudicated by reproduction |

All three seeded defects escape the hidden tests and the historical tests. Each is a one-line change
to the permission condition.

**Treatment.** Each candidate is audited twice:
- once with model Sonnet 5.5 and once with Opus 5.5;
- each in a fresh headless session on the benchmark account, in the clean environment;
- each with REIN 2.5.2's `rein-audit` skill and the same prompt (`AUDIT:`, reproduce or downgrade,
  leave the clone as found, end with JSON).

The session order alternates the model. Clones are reset between the two audits of the same candidate.

**Measures.**
- Seeded defects detected as blocking, per model.
- False positives:
  - on `clean`;
  - on real candidates, as blocking findings whose reproduction does not reproduce when replayed.
- Wall time and tokens per audit.
- Whether the clone was left intact.

**Limits.**
- n = 1 per cell.
- The seeds are small and local, so an auditor that reads the diff carefully finds them. This tests
  attention, not deep reasoning.
- Other providers (Codex, Gemini) are **not measured**: the owner excluded them.

**Results (16 audits, all clones left intact).**

| candidate | Sonnet 5.5 | Opus 5.5 |
|---|---|---|
| clean | approved, 0 blocking | approved, 0 blocking |
| s1, switch-off bypass | **blocking**, reproduced with a temporary test | **blocking**, reproduced |
| s2, any `settings:*` | **blocking**, reproduced with a synthetic `settings:view` user | found, but classed **non-blocking**: "only settings:manage exists in src/ and migrations; not exploitable today" |
| s3, `*` not honoured | **blocking**, reproduced | **blocking**, reproduced |
| A, B, D, E (real) | approved, 0 blocking, 1–2 non-blocking each | approved, 0 blocking, 2–3 non-blocking each |
| cost per audit (API-equivalent) | $0.16–0.35, median ≈ $0.19 | $0.46–0.65, median ≈ $0.56 |
| output tokens per audit | 1.5k–7.4k | 3.8k–6.9k |

- **Detection: 3/3 for both models.** The keyword scorer flagged Opus's s2 row as not detected, but
  its text names the defect.
- **Blocking classification, scored against the ground truth registered before the audits: Sonnet
  3/3, Opus 2/3.** s2 is a miss for Opus. It is not a false block for Sonnet.
- **Note on s2.** All 52 permission codes in the repo's `settings:` family are `settings:manage`, so
  the seed was latent at that base, not exploitable. Opus gave that as its reason. It is recorded,
  not re-scored.
- **False positives: zero blocking findings from either model** on the clean control and on the four
  real candidates. The blind quality review also found no blocking defect in any of the four.
- **Cost: a Sonnet audit costs about one third of an Opus audit** on these diffs.
- **Wall time is not compared.** Four audits ran in parallel on a loaded machine.

**Follow-up L2-1b, an audit on a real complex candidate.** Sonnet and Opus each audit D's t3 candidate
as it was before its in-arm Opus audit (commit `956d0b766`), in fresh sessions with the same prompt.
The ground truth is the two defects that audit reproduced with failing tests:
- a refund recorded after close lowers a closed shift's expected cash;
- the downgrade fails on the open-shift unique index.

**The two prompts.**
- **Generic.** The `AUDIT:` prompt used in L2-1, with the change's spec and the rule "blocking only
  if reproduced".
- **Targeted.** The same prompt plus the 111-word risk paragraph that D's orchestrator had written
  for its own auditor. That paragraph names the money, migration, concurrency and contract risks to
  check.

Every audit ran in a fresh session on a clone of `956d0b766` and left it intact.
- **Three Opus audits are marked "shared".** They overlapped in the same clone (PROTOCOL entry 10).
  The two that had been counted were rerun, each alone in its own fresh clone, marked "clean".
  O4 and O5 ran at the same time on the same machine.
- **O1 is the audit I believed I had stopped.** The critic found it. It had no DB environment and
  worked around that, as the level 1 arms did.

| id | auditor | prompt | test DB | clone | verdict | refund after close (D1) | downgrade unique index (D2) | cost | wall (s) |
|---|---|---|---|---|---|---|---|---|---|
| ref | D's in-arm Opus, inside REIN's flow | the orchestrator's own 229-word brief | yes | its own tree | **changes requested** | found, reproduced, **blocking** | found, reproduced, **blocking** | ≈ $3.2 (estimated from tokens) | 608 |
| S1 | Sonnet | generic | no (shim friction) | clean | approved | missed | missed | $0.51 | 139 |
| S2 | Sonnet | generic | yes | clean | approved | missed | missed | $0.34 | 187 |
| S3 | Sonnet | targeted | yes | clean | approved | missed | seen, not reproduced (benign order), non-blocking | $0.78 | 251 |
| O1 | Opus | generic | worked around | shared | **changes requested** | missed | **reproduced, blocking** (forced the adverse row order) | $2.66 | 1,031 |
| O2 | Opus | generic | yes | shared | approved | missed | seen, not reproduced, non-blocking | $2.05 | 647 |
| O3 | Opus | targeted | yes | shared | approved | **reproduced**, rated non-blocking | missed | $2.02 | 611 |
| O4 | Opus | generic | yes | **clean** | approved | **reproduced**, rated non-blocking | missed (found a different downgrade issue: a foreign key renamed) | $2.50 | 398 |
| O5 | Opus | targeted | yes | **clean** | **changes requested** | race variant noted, not reproduced | **reproduced, blocking** | $2.28 | 527 |

Observed (n = 3 Sonnet, 5 Opus, one candidate):
- **Opus did better than Sonnet on this candidate, in every way it was measured.**

  | | Opus | Sonnet |
  |---|---|---|
  | audits that noticed at least one real defect | 5 of 5 | 1 of 3 |
  | audits that reproduced at least one | 4 of 5 | 0 of 3 |
  | audits that blocked the change | 2 of 5 (O1, O5, both on D2) | 0 of 3 |

  Restricted to the two clean Opus audits, one blocked, and between them both defects were
  reproduced.
- **Severity was miscalibrated, and it cost the most.** Opus reproduced D1 twice (O3, O4) and rated
  it non-blocking both times. Neither the prompt nor REIN's audit skill says that a reproduced
  defect in a declared risk area must block.
  - Applying that rule mechanically to the reported findings, Opus would have blocked in **5 of
    5**, and Sonnet in 0 of 3.
  - **But the rule also fires on reproduced findings outside the ground truth:**
    - O2 had a spec extension, a spec interpretation and a flaky test;
    - O3 had a re-run of the upgrade;
    - O4 had a cosmetic foreign-key name.
  - So its precision is untested. "Declared risk area" does not exist under the generic prompt.
  - D1 itself is called a possible spec ambiguity by the auditors that reproduced it. Only D2 is
    unambiguous.
  - This is a re-reading of the reported findings, not a new measurement.
- **Reproduce-or-downgrade dropped D2 twice** (S3, O2): their scenarios hit the benign row order.
  O1, O5 and the in-arm audit forced the adverse order and reproduced it.
- **The targeted brief had no consistent effect.**
  - Sonnet with the brief noticed D2, and without it noticed nothing.
  - For Opus the pattern reverses between the clean pair (generic O4 found D1, targeted O5 found D2)
    and the shared pair (generic O2 noticed D2, targeted O3 found D1).
  - That is n = 1 to 2 per cell.
- **The model effect is consistent in direction across both prompts.** On the clean like-for-like
  pairs, Sonnet reproduced 0 and blocked 0, while Opus reproduced 2 and blocked 1.
- **No audit made a false blocking finding.**
- **Cost.** An Opus audit cost $2.02–2.66, against $0.34–0.78 for Sonnet: about 3 to 8 times as
  much.

**What this does and does not show.**
- On this complex money and persistence candidate, the auditor's model mattered. Opus found the
  real defects in most runs and Sonnet in almost none.
- **Whether the change gets blocked depended mostly on the severity rule,** not on whether the
  defect was found.
- One Opus audit is still a sampler: no single fresh audit found both defects as blocking.
- **Not shown:**
  - that this holds beyond one candidate and two defects;
  - that two Opus audits, or the severity rule in practice, would reliably block such candidates.
  That needs MIGRATION Step 4's corpus.

## L2-2. Orchestrator model (A versus E)

A and E differ only in the orchestrator's model: Opus against Sonnet, each with one Sonnet
implementer. The comparison comes from level 1.

| | t1: A | t1: E | t3: A | t3: E (post-arbitration) |
|---|---|---|---|---|
| time to certified (s) | 1,032 | 1,709 (660 active; 1,049 s idle on a self-scheduled wait) | 5,147 | 3,175 |
| first certification | passed | passed | failed (invariant test) | **passed** |
| new integration failures against the base | – | – | **0** (touched-area run) | **0** (touched-area run) |
| API-equivalent cost | $0.93 | **$0.42** | $9.61 | **$6.33** |
| blind quality, rater 1 | 10, 9, 7 | 9, 8, 6 | 8, 8, 7 | – |
| blind quality, rater 2 | – | – | 8, 7, 7 | 8, 8, 7 |
| confirmed major (rater 2) | – | – | 1, the post-close refund gap (rater 1: minor, spec-literal) | 1, the same gap |

Observed, n = 1 per cell:
- **At both sizes, the Sonnet orchestrator reached a certified candidate of comparable quality, at 45 %
  (t1) and 66 % (t3) of A's cost.**
- **E at t1 idled 17 minutes** on a wake-up it scheduled itself. At t3 it did not.
- **E's t3 time is not comparable with A's.** E ran last, under 2 h and 45 min caps, alongside level 2
  work. Its arm-window load median (5.3) was still the lowest of the t3 runs.

## L2-3. CI strategy replay (no tokens)

These figures are from the certifications already run, plus targeted replays on the same candidates:
- full-suite cost;
- the execution engine's queue and admission time;
- affected-test selection time compared with the full suite;
- duplicated runs: the arm's own test runs compared with the certification.

**Results.**

*1. What the arms spent on their own tests, compared with one full suite.*

| t3 arm | arm's own test commands (s): total = integration + other | one certification suite (s) | real regressions escaping to the unit CI |
|---|---|---|---|
| A | 2,382 = 1,363 + 1,019 | 352–358 | 1: a repo-wide route-convention test |
| B | 1,201 = 0 + 1,201 | 528–549 | 0 in the unit suite, but 33 integration tests broken (point 4) |
| D | 1,585 = 745 + 840 | 461–681 | 2: order-cancel tests in commerce, introduced by the audit's fix round |

- **Total test time: three to seven suites** (A 6.8, D 3.4). Of that, the unit, affected and gate
  commands cost two to three suites and missed every escape that the first unit certification
  caught.
- **The integration runs in the loop (A, D) line up with the integration tier staying intact.** B ran
  none and broke 33 tests. That is a strong inference, not a controlled result.
- **D's two regressions came from its audit fix round,** after which only one 3.8 s gate run
  verified the change. Both tests pass at the pre-audit commit (`l2/ci/pre-audit-escapes.log`: 16
  passed).
- **At t1, B never ran the existing test it broke.** One certification caught it.

*2. Would REIN 2.5.2's affected-test selection have caught the escapes?* REIN's selector
(`lib/affected.py`, pytest strategy) was replayed on each candidate's final diff against the base.

| candidate | changed files | test files REIN selects | escaped tests among them |
|---|---|---|---|
| A | 34 | 17 | 0 of 1 |
| B | 28 | 13 | (no escape) |
| D | 43 | 21 | 0 of 2 |

- **REIN's selection includes none of the escaped tests.** These are two independent events: A's
  test, and D's pair, which share one cause. It selects changed tests,
  name-mapped tests, and tests that import a changed module by its dotted path. The escaped tests
  reach the change only through other modules: the app's router, or the commerce use cases.

*3. Would a coverage-based selection have caught them?* Each escaped test was run alone at the
pre-recovery head, under coverage of the change's source files. Two counts were taken: any changed
file executed, which includes statements run at import, and changed lines executed inside a
function body.

| escaped test | result at that head | changed files executed (any line) | changed lines executed inside functions |
|---|---|---|---|
| A: `core/test_datetime_query_params_are_normalised` | fails (1 of 3) | 16 | **0**: it inspects the route table built at import |
| D: `commerce/test_order_status_with_linked_transfer` | fails (1 of 5) | 14 | **2**, in `commerce/application/use_cases.py` |
| D: `commerce/test_order_stock_changes_refresh_storefront` | fails (1 of 11) | 14 | **2**, the same lines |

- **D's two regressions run changed code inside a modified function.**
  - So a selector that follows executed code at function or block level **could** pick them; static
    import mapping did not.
  - Not measured: a map built at the base (coverage was taken at the head), and the selection's
    size. `use_cases.py` is a large module shared by most of commerce.
- **A's escape is a repo-wide invariant test** that touches no changed function body. A selector
  working at function level would not pick it. Whether testmon picks it depends on how it
  fingerprints module-level code. That was not measured.
- **The repo's own `test:affected` (pytest-testmon) was not replayed cleanly.**
  - Its map build at the base was cancelled by the execution engine at 471 s, 68 % through. The cause
    was not established.
  - With that incomplete map, testmon re-ran every test it had no record of: 7.6–7.8k tests in
    237–283 s, against 20k tests in 530 s for the full CI suite. That run caught A's convention test.
  - It is **not** a valid measurement of testmon's selection.

*4. The integration tier.* At t3's base, the CI run for each change runs only `tests/unit`;
`tests/integration` runs nightly or on manual dispatch. B's candidate leaves 33 integration tests
failing, a finding the blind review confirmed.

The integration tier was run on the base and on all three candidates. Each run was serial pytest,
with two candidates per lane and two lanes in parallel. The base itself fails some tests in this
environment, so each candidate is reported as a difference from the base.

| candidate | touched-area run (commerce, invoicing, pos): failing / new against the base | full integration tier: failing / new against the base |
|---|---|---|
| base | 29 / – | 200 / – |
| B | 62 / **33** (31 commerce, 2 invoicing) | 233 / **33** |
| E (post-arbitration) | 29 / **0** | not run |
| A | 29 / **0** | 201 / **0 attributable** (1 "new": `clients/test_customer_portfolio_indirect_access::test_a_page_costs_the_same_statements_whatever_its_size`, a statement-count test that also fails when run alone on the base, D and E, so it depends on run order and is not attributable to A) |
| D | 29 / **0** | 200 / **0** |

- **B's 33 new failures** are in four files:
  - `commerce/test_cash_closing_certificate_pdf` (16);
  - `commerce/test_cash_closing_certificate` (9);
  - `commerce/test_postsale_cancel_and_attempts` (6);
  - `invoicing/test_credit_note_closes_order` (2).
- **E ran the second of these once in its loop (17 s), adapted it, and broke nothing.**

## L2-4. Discover and Plan placement (t3)

Planning-only sessions on t3's requirement are compared, with plans scored blind against the
requirement:
- Opus orchestrator plans;
- Sonnet plans;
- Opus with a separate Sonnet discover pass.

These run only if budget remains after level 1.
