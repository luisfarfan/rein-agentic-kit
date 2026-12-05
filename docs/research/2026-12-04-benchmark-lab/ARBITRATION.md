# Arbitration: rulings on the critic's round 1

**How it ran.**
- A fresh Opus 5.5 session on the benchmark account, read-only.
- It had the critic's review, every document and the raw data.
- It was told to favour neither side, and to check every number itself rather than trust the
  authors' checks in [DEBATE.md](DEBATE.md).
- It ruled on each finding, then on the six main conclusions.
- **Every correction it required has been applied to the documents.** This file records the
  rulings, condensed.

## State of the pending results when it ruled

- **E at t3 was still running,** so it is not ruled on.
  - PROTOCOL 9 had understated E's contention: five Opus audits, one Sonnet audit and two parallel
    integration lanes overlapped it. **Corrected.**
- **The integration tier was still running.**
  - The base itself already showed failures in this environment.
  - So B's 33 failures must be reported as a difference from the base.
  - The run is two parallel lanes, not "serial". **Corrected.**

## Rulings on the findings

| # | ruling | what the arbiter verified, and what changed |
|---|---|---|
| M1, an audit was left out of L2-1b, and shared clones | **ACCEPT**; one sub-point rejected | Every fact checked, including the eight-audit table, row by row. RESULTS, TARGET and MIGRATION restated as: Opus blocked 2 of 5, Sonnet 0 of 3; Opus reproduced a real defect in 4 of 5, Sonnet in 0 of 3; D2 reproduced in 3 of 5 sightings. **Rejected:** withdrawing HE3's "(twice)". Two audits did drop D2 for lack of reproduction. HE3 now reads "falsified in spirit, not as registered" |
| M2, D's regressions came from the audit fix round | **ACCEPT** | The `git` hunks match. Only a 3.8 s gate run followed the fix. The authors' "16 of 16 pass before the audit" had no artifact, so a log was saved (`l2/ci/pre-audit-escapes.log`). A full suite after audit fixes added to TARGET step 7 and MIGRATION Step 1b |
| M3, the cost projection priced the wrong audit | **ACCEPT** | A per-token price vector fitted to the five fresh Opus audits reproduces their costs exactly, and prices the in-arm audit at **$3.19**. Target ≈ $12.8 + a fix round, against D's $13.32: **no cost case** |
| M4, integration runs, not selections, separated the arms | **ACCEPT**; softened | A ran 22 integration commands (1,363 s), D 16 (745 s), B 0. A and D edited the very integration files that fail in B. "Prevented the only major defect" is labelled **strong inference**. A's 2,382 s of tests is 6.8 suites, not "three to six". TARGET's "caught every escape" contradiction removed |
| M5, the routing rule rests on a post-hoc metric | **PARTIAL** | **Holds:** HE1 is refuted as registered, and the in-arm-versus-fresh gap is confounded (a 229-word in-context brief, the environment, about 1.5× the tokens). **No longer holds,** given the clean reruns: the model effect is consistent across both prompts, and the brief effect is not. The routing becomes a **provisional default** for Step 4. **New problem found by the arbiter:** the severity rule would block 5 of 5 audits, including on spec-interpretation findings, so its precision is untested. And D1 is a contested spec ambiguity; only D2 is unambiguous |
| M6, "D best quality" and HF2 | **PARTIAL** | A's confirmed finding is spec-literal, so HF2 is **inconclusive** against A. **But** D's audit removed a real defect (D2). And the critic's "B's defect comes from skipping integration tests, not from lacking REIN" is itself an inference and is labelled as one |
| m7, the time and noise rules | **PARTIAL** | A was faster than D by 29 % (t1) and 25 % (t3). That **passes** the protocol's distinguishability rule, with the caveats that A ran last at t3 in the quietest window, and D's time includes a fix-round regression. "Cost does not depend on load" is replaced by an observed mechanism: polling turns. The 59 % (suite) and 93 % (window) noise figures are both legitimate and both reported |
| m8, s2 scoring | **ACCEPT** | Scored against the ground truth registered before the audits: Opus 2/3 (s2 a miss), Sonnet 3/3. The re-scoring sentence is deleted |
| m9, gate runs and HD2 | **PARTIAL** | The gate ran 102.8 s, 3.5 s and 3.8 s. **Rejected:** "HD2 supported outright". The long commands cited were the suite or the integration tier, not selections. The largest real selection (389 s) was shorter than its suite. HD2 is **not supported as registered** |
| m10, D's extra time at t1 | **ACCEPT** | The audit was a third of it; one 499 s unit-suite run was most of the rest |
| m11, coverage evidence | **ACCEPT** | Two independent escape events, not three. "Could select, not measured". There is no testmon replay for D |
| m12, recovery brief | **PARTIAL** | The brief did not mark known failures. But A got the same kind of brief and stayed in scope, so the arm difference is observed but confounded |
| m13, the Discover inference | **ACCEPT** | Labelled "confounded" |
| m14, transcription errors | **PARTIAL** | RAW-METRICS re-rendered ($12.98, $13.32; loads to one decimal). PROTOCOL 8 bounds stated as 200–555 s. The change-log header was already fixed |
| m15, missing for a decision-maker | **ACCEPT** | Folded into the headline in RESULTS, with total spend added |

## Rulings on the conclusions

| conclusion | ruling |
|---|---|
| 1. On small changes, native A matches REIN Lean's quality at lower cost | **Stands with caveats.** 45 % lower cost, identical blind scores. One task, one rater, n = 1. D's extra time was mostly one unit-suite run, not REIN's policy |
| 2. On complex money and persistence changes, an independent audit adds real defect removal | **Stands with caveats.** D2 is unambiguous and was reproduced by three audits. One candidate only. A single fresh Opus audit blocked 2 times in 5. The fix round added 2 regressions, so a full suite must follow it. The audit that caught both defects cost ≈ $3.2 |
| 3. Route the audit model by risk | **Stands as a provisional default, not a validated rule.** The model effect is consistent; the brief effect is not. Sonnet-for-local rests on three one-line seeds. Validate the routing and the severity rule in Step 4 |
| 4. Coverage-based selection plus invariant tests, with one full-suite certification | **Stands with caveats.** Coverage selection was never measured. Certification must re-run after fix rounds, and must cover the integration tier for persistence changes, or keep it in the loop. That tier needs a known-failure baseline |
| 5. One Sonnet implementer per chain, with a thin Opus orchestrator | **Stands with caveats.** n = 1 each. The contrast with B is confounded. Whether Opus is needed at all awaits E-t3 |
| 6. The target architecture | **Stands only as directions to validate. Its "expected improvement" claim falls:** ≈ D's cost, with gains, if any, in where defects are caught |

## What a decision-maker still needs to know

The arbiter's list, now reflected in RESULTS:
1. The target saves nothing measurable over D. At n = 1, A and D are indistinguishable on blind
   quality.
2. **The net audit account.** The audit removed one unambiguous defect and one contested one, and its
   fix round added two regressions. A fresh Opus audit blocked 2 times in 5. The severity rule's
   false-block rate is unknown.
3. **The integration tier.** In-loop integration runs, not selections, separated the clean arms from
   the broken one, and certification as drafted is unit-only.
4. **What changed after exclusions and contamination.** L2-1b went from "5 of 5 approved" to "Opus
   blocked 2 of 5".
5. **Total spend** (about $77 API-equivalent at arbitration time and $90 at the end; 8 points of weekly quota) and the uncounterbalanced
   order (A ran last at t3).
