# Level 1 benchmarks: end to end, one run per cell

Every number here comes from [RAW-METRICS.md](RAW-METRICS.md), and the conditions are in
[PROTOCOL.md](PROTOCOL.md).

**Read every comparison as "observed, single run".** There is one run per arm and task. On the same
machine, the unit suite's duration alone varied by 20 % on t1 and 59 % on t3 (the machine index).
The whole certification window varied by up to 93 %.
- The protocol's rule attributes a time difference to the architecture only if it is above 20 %,
  without a load flag, and in the same direction on both tasks.
- Arm order was not counterbalanced. At t3, A ran last, in the quietest window.

## Tasks

| task | change | size of the historical solution | oracle |
|---|---|---|---|
| t1, small | `receipt-rule-permission` (proxima-api, Nov 3 base) | 1 permission check, an error code, the contract, tests | 1 discriminating hidden test of 3, plus contract regeneration |
| t3, complex chain | `com-10-cash-unification` (proxima-api, Nov 27 base) | one cash model over two tables, migration with downgrade, certificate on close, new route | 3 discriminating spec-derived black-box tests plus 1 regression, written blind to the solution |

The medium task (t2) and the multi-repo task were not run; see RESULTS, "not measured".

## t1, small permission fix

| | A: Opus orchestrator + 1 Sonnet implementer | B: native multi-agent | D: REIN Lean | E: Sonnet orchestrator + 1 Sonnet implementer |
|---|---|---|---|---|
| time to certified (s) | **1,032** | 1,107 | 1,334 | 1,709 (660 active) |
| arm wall (s) | 627 | **184** | 939 | 1,244 (1,049 idle) |
| first certification | passed | **failed**: broke an existing test it never ran | passed | passed |
| recovery rounds | 0 | 1 (134 s) | 0 | 0 |
| discriminating tests | 1/1 | 1/1 | 1/1 | 1/1 |
| subagents | 1 Sonnet | none: Opus did everything | 1 Sonnet + 1 Opus audit | 1 Sonnet |
| Opus output tokens | 3.6k | 14.7k | 15.1k | 0 |
| API-equivalent cost | $0.93 | $1.29 | $1.70 | **$0.42** |
| machine index | 1.03 | 1.05 | 1.00 | 1.20 |
| blind quality (coverage, tests, maintainability) | 10, 9, 7 | 10, 9, 7 | 10, 9, 7 | 9, 8, 6 |
| blind review: blocking or major defects | 0 | 0 | 0 | 0 |

Observed:
- **All four were correct.** None has a blocking or major defect. The blind reviewer ranked E slightly
  lower: its check sits in the router, against AGENTS.md, and is stricter than specified for an
  explicit null.
- **B used no subagents and was the fastest arm,** but it shipped a broken existing test. CI caught it
  and one recovery round fixed it.
- **About a third of D's extra arm time was its Opus audit** (105 s of 312 s), which REIN's rule
  triggers for a permission change. The audit found nothing blocking. Most of the rest was one 499 s
  unit-suite run by its implementer.
- **E's orchestrator scheduled a 20-minute wake-up and idled on it.** The work itself ended after
  186 s.
- **A was 302 s (29 %) faster than D.** The difference has the same direction at t3 (25 %), so it
  passes the protocol's distinguishability rule. But at t3 A ran last, in the quietest window, and
  D's t3 time includes a fix-round regression. B against A at t1 (7 %) is not distinguishable.

## t3, complex dependent change

| | A | B | D | E (late run, see note) |
|---|---|---|---|---|
| time to certified (s) | 5,147 | **4,655** measured (≈3,930 under the retry rule) | 6,431 | **3,175** |
| arm wall (s) | 3,899 | **2,852** (553 idle) | 3,607 | 2,765 (0 idle) |
| first certification | failed: a repo-wide route-convention test (real) | failed: one **flaky** test, unrelated | failed: **2 real regressions** in order cancellation, **introduced by the fix round that followed its audit**, plus the same flaky test | **passed** (4/4 hidden, 3/3 discriminating, no new CI failure) |
| CI retry | failed again (real) | not yet in the protocol | failed again (real) | – |
| recovery | 184 s; fixed only its regression | 726 s; also "fixed" 3 known failures, including product billing code | 1,029 s; fixed its regressions and also the known failures, including billing code | none |
| discriminating tests (final) | 3/3 | 3/3 | 3/3 | 3/3 |
| subagents | 1 Sonnet implementer, continued 3 times | Opus wrote the production code itself; 3 Sonnet subagents in parallel wrote one test area each, in the shared tree | 1 Sonnet implementer + 1 Opus audit | Sonnet orchestrator + 1 Sonnet implementer |
| Opus output tokens | **13.9k** | 121.6k | 83.3k | 0 |
| Sonnet output tokens | 142.4k | 41.7k | 122.0k | 150.0k |
| API-equivalent cost | **$9.61** | $12.98 | $13.32 | **$6.33** |
| independent audit inside the arm | none | none | **found 2 reproduced blocking defects** (a refund after close lowered a closed shift's expected cash; the downgrade fails on the open-shift unique index), fixed before delivery | none |
| arm's own test commands (s): integration tests / other tests | 2,382: **1,363** / 1,019 (22 integration commands) | 1,201: **0** / 1,201 | 1,585: **745** / 840 (16 integration commands) | 943: 36 / 907 (3 integration commands) |
| machine index (in the certification window) | 1.00 | 1.59 | 1.31 | 1.18 (arm-window load median 5.3, the lowest of the t3 runs) |
| blind quality, rater 1 (coverage, tests, maintainability) | 8, 8, 7 | 8, 5, 6: **33 existing integration tests fail** (major, confirmed). Its likely source, by inference: B ran no integration tests in the loop | **9, 9, 8** | not rated (finished later) |
| blind quality, rater 2 (post-arbitration) | 8, 7, 7; 1 confirmed major: the post-close refund gap, which rater 1 called minor and spec-literal | 9, 6, 6; 1 confirmed major: 15 commerce integration tests broken | **9, 8, 7**; none confirmed | 8, 8, 7; 1 confirmed major: the same refund gap as A |
| new integration failures against the base (touched-area run) | 0 | **33** | 0 | 0 |

**Note on E at t3.** E ran last, after the critic round, under a 2 h arm cap and a 45 min recovery cap
(neither was reached), concurrently with level 2 audits and two integration-test lanes
(PROTOCOL 9). Its arm-window load median was still the lowest of the t3 runs (5.3), so its time is
not comparable with the others without that caveat. Its cost and its first-try outcome are less
exposed to load than its time, though neither is shown to be independent of it.

Observed:
- **Every arm passed every discriminating test** in the end. A, B and D failed their first
  certification, and **E passed it**:
  - A, for a real repo-wide invariant test its own verification missed;
  - D, for 2 regressions introduced by its audit fix round;
  - B, only for a flaky test.
- **A used about one ninth of B's Opus output and one sixth of D's,** at the lowest cost among the Opus-led arms.
- **E, Sonnet only, was the cheapest ($6.33, 34 % below A), the fastest to certified, and the only arm
  that passed its first certification.**
  - It ran almost no integration tests in the loop: 3 commands, 36 s, on the main touched file. It
    broke none (touched-area run: 0 new failures against the base).
  - Second blind rater: 8, 8, 7. Rater 2 gave A 8, 7, 7, B 9, 6, 6 and D 9, 8, 7. It confirmed in E
    the same post-close refund gap as in A, plus an optional field added to the commerce contract.
  - Its time carries the late-run caveat above.
- **B's arm was the fastest.** Its machine index of 1.59 was measured in the certification window,
  not in the arm's.
  - It spent the most Opus, because its orchestrator wrote the production code itself.
  - It ran no integration tests. A's arm wall minus B's is 1,047 s, close to A's 1,363 s of
    integration-test runs.
- **D's in-arm Opus audit found two reproduced defects.**
  - D2, the downgrade failing on the open-shift unique index, is unambiguous.
  - D1, a refund after close lowering a closed shift's expected cash, is contested as a spec
    ambiguity by the auditors that reproduced it.
  - The fix round for both introduced 2 regressions. The only task-gate run after it took 3.8 s
    and did not select them; the first full suite caught them.
  - The blind review flagged the D1 class in B, unconfirmed.
  - EXPERIMENTS L2-1b re-audits D's pre-audit code with fresh auditors.
- **Test time by tier.**
  - A and D ran integration tests in the loop (1,363 s and 745 s), and B ran none.
  - D's task gate ran 3 times: once for 103 s (19 files) and twice for about 4 s (21 files).
  - A's escape was a repo-wide invariant test, which no change-based selection includes.
  - The replay is in EXPERIMENTS, L2-3.
