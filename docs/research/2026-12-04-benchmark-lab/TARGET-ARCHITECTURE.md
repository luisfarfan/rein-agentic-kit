# Target architecture: native first, audit by risk

The arbiter ruled that this architecture **stands only as a set of directions to validate**, and that
its claim of a cost improvement **falls** ([ARBITRATION.md](ARBITRATION.md)).
- It keeps REIN as the **policy** layer: when to audit, with which model, what to test, and what
  recovery may touch.
- Execution is native by default, and Orca owns delegated execution.
- Every element cites its evidence ([RESULTS.md](RESULTS.md)).
- The architecture was not run end to end.

## The flow

| step | who | what | evidence |
|---|---|---|---|
| 1. Brief | Opus orchestrator | reads the requirement and the repo's rules, then writes a short brief (goal, constraints, acceptance criteria, likely files). It does not explore broadly or implement | A at t3: 13.9k Opus output tokens, complete and green, the cheapest arm (observed). The contrast with B is confounded |
| 2. Discover and implement | **one Sonnet implementer per dependent chain**, doing its own Discover | code and tests; continued by the orchestrator, not replaced | A and D at t3 (observed, twice) |
| 2′. Orchestrator model | **a Sonnet orchestrator may replace Opus,** at both sizes measured | | E at t1: $0.42 against $0.93, one blind point lower. (Post-arbitration) E at t3: $6.33 against $9.61, certified first try, 0 new integration failures, second-rater quality in A's band (observed, n = 1, late run) |
| 2″. Independent parts | parallel Sonnet implementers on disjoint files | | **not measured** (t2) |
| 3. Tests in the loop | the implementer | the changed tests and coverage-selected tests, plus the repo's invariant tests on every run, **plus the integration tests of the touched areas whenever the change touches models, migrations or persistence** | B broke 33 integration tests and ran none in the loop; A and D ran 22 and 16 such commands and broke none (strong inference). Static selection missed every escape (L2-3) |
| 4. Integrate | orchestrator, with git | one tree, or worktrees merged by git; no integrator agent | no conflict in any run (observed); conflict-heavy work not tested |
| 5. Certify the candidate | CI or the execution engine | one full unit suite on the integrated candidate, with one automatic retry on the same SHA. **Add the integration tier for persistence changes,** measured against a known-failure baseline of the base | the first unit certification caught 3 of the 4 escape classes, but missed B's integration failures, which only the integration tier catches (observed) |
| 6. Independent audit | a fresh session, not the implementer | one audit per candidate. **Provisional defaults,** to be validated by MIGRATION Step 4: **Sonnet** for small or local changes, **Opus** for multi-module money, persistence or concurrency. A severity rule for reproduced risk-area defects, adopted only after its false-block rate is measured. Unreproduced risk-area findings go to the owner | L2-1: Sonnet detected every local seed, at ⅓ of Opus's cost. L2-1b: across 8 fresh audits, Opus blocked 2 of 5 and Sonnet 0 of 3; Opus reproduced a real defect in 4 of 5 and Sonnet in 0 of 3. The risk brief's effect is unclear (n = 1–2 per cell) |
| 7. Fix round and recovery | the implementer, one round | fix what CI or the audit reproduced. **Re-run the full unit suite after any audit or recovery fix round** before the candidate is declared. The recovery brief marks known failures, and code outside the change's scope is not touched without asking | D's audit fix round introduced 2 regressions, which one 3.8 s gate run did not select (observed). Under a brief that did not mark known failures, B and D edited billing code and A did not (observed, confounded by the brief) |

## Responsibilities

| layer | owns | does not own |
|---|---|---|
| **Instruction layer** (AGENTS.md, the REIN task entry) | native first; the brief's shape; one implementer per chain | execution |
| **REIN policy core** | risk triggers; audit routing and severity; reproduce or escalate; test tiers per step; a full suite after fix rounds; recovery scope; durable evidence | launching workers |
| **Orca** | delegated execution; session isolation; supervision of background work; stops that kill the whole session; quota brakes; caps; test-infrastructure access | when to audit; what to test |
| **CI or the execution engine** | certification of the exact SHA; the flake retry; the integration tier on persistence changes | in-loop selection |

## Expected improvement: none measurable in cost

| comparison (t3-like change) | cost | defect handling | time to certified |
|---|---|---|---|
| D, REIN Lean today | $13.32 | its audit removed D2 (unambiguous) and D1 (contested); its fix round added 2 regressions, which CI caught | 6,431 s |
| A, native today | $9.61 | no audit; 1 spec-literal finding, disputed | 5,147 s (in the quietest window) |
| **Target** = A + in-loop integration tests + one Opus candidate audit + a full suite after its fixes | **≈ $12.8 + a fix round** (A $9.61 + ≈ $3.2 for the audit that caught both defects, estimated from its tokens). **Not distinguishable from D** | where defects get caught: in the loop rather than in CI, and with no regression-carrying fix round reaching certification. **Not measured** | not projected |

What would change this design:
- **(Post-arbitration) E at t3 did match A's quality and outcome, once.** One repeat confirming it
  would make Sonnet orchestration the default for complex chains too. The target would then cost
  ≈ $9.5 + a fix round, roughly 28 % below D (projected).
- **Step 4's corpus showing Sonnet equal to Opus on complex candidates** would remove the routing
  rule. Showing that the severity rule blocks mostly spec-interpretation findings would drop that
  rule.
- **t2 showing a parallel speed-up at equal quality** would add parallel implementers for
  independent parts.
