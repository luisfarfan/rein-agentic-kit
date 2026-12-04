# Arbitration (independent arbiter, 2026-12-04)

The arbiter is a separate Opus agent. It ran none of the experiments and wrote none of the proposals.
It read PROTOCOL, EVIDENCE, PROPOSALS-R1–R3, the critic's rounds 1–3 (including the X7 addendum), the
raw evidence and REIN at HEAD `6a90aa8` (2.5.2). Agreement between the architect and the critic counts
as **C**: it is not evidence. Only F and X are accepted as support, as PROTOCOL defines them.

Method. Everything ran read-only on copies, under the arbiter's own scratchpad folder:
- X5's and X4's synthetic tests;
- X1's cost model;
- the critic's gate script;
- new re-derivation scripts over the R1, R2 and X2/X7 data.

Also used: `git log`, `grep` and `ps`, and one read-only `orca worktree show --json`.

Never done: no `ship_state.load`, no REIN ship/quick/gate, no Orca state change, no git write, no real
test suite.

Naming. Repositories that EVIDENCE.md does not name are described here by role: "a Python service", "a
second Angular app", "a third repo".

---

## 1. Independent re-derivations

13 claims were checked. A **C**orrected claim keeps its direction, but a number or label was wrong.

| # | Claim the final recommendations depend on | Result | How |
| --- | --- | --- | --- |
| 1 | E1: three REIN versions ran at once (2.1.3 / 2.4.0 / 2.5.x) | **Confirmed. Still true at 17:35.** A 2.1.3 Ship driver (since 09:56) and its `watch` run from the global `uv` tool, which is still 2.1.3 (installed 11-04). A worker's env setup runs from an Engineering worktree copy at 2.4.0. The local Engineering main has since been pulled to 2.5.2, so consumer links resolve to 2.5.2, but still into a mutable working tree | `ps`, the uv receipt and dist-info version, `plugin.json` of each copy, `git log -1` |
| 2 | X2: in 2.5.2 the task tier never passes `--defer-full-test` | **Confirmed.** `task_gate_job` takes its options from `gate_scope`, which never sets the flag. Only the repo gate with `integrationReady` and the auditor's command pass it. In `gate_run.plan`, a "full" selection without the flag appends the whole suite | `ship.py:2587`, `:2601`, `ship.py:680-714`, `ship.py:2503-2505`, `ship.py:412`, `gate_run.py:120-124` |
| 3 | X2's escape count after the critic's corrections | **Confirmed, with one correction.** See the breakdown below the table | `_red_gates.json` (class `WS_escape`) joined with `x2.json`; timestamps read in local time |
| 4 | X5: audit scope is inflated, and `base_ref` is repo-level only | **Confirmed.** See the details below the table | re-run of X5's tests and report; `ship.py:2429-2432`, `:1085`, `:2218`, `:2856`; `grep baseRef`; `orca worktree show --json` |
| 5 | X7: guard true/false counts | **Confirmed counts.** 60 unique rejections (98 rows): 28 plan-file, 25 other-session commits, 2 generated, 1 declared config, so **56 false**. 2 true rows, one incident. 2 unclear. The labels are one rater's hand labels (index sets in X7's script). Spot check: in 3 of the 25 "other session" runs, the rejected commits' topics are unrelated to the task's Verification, which is consistent with the label. **Not re-derived** by the critic or here: "78 dispatches" and "36 `retry_exhausted`" | `g1.pkl` recount; commit subjects against task Verification in the state copies |
| 6 | X1: persistent vs fresh session, and the break-even | **Reproduced exactly, with corrected labels.** Rerunning the model gives an identical `model_results.json`. See the details below the table | `model.py` rerun; `x1.md:75-86` |
| 7 | E3: the whole suite at task tier | **Confirmed:** 994 of 1,781 (55.8 %), 79.4 % of task-tier test minutes, 29.9 % of all gate minutes. Cached slots are excluded | critic's `c1_gates.py`, read and run |
| 8 | AC2 baseline and projection | **Baseline confirmed; projection corrected.** See the details below the table | R2 snapshot, Dec 3–4 task tier, by repo × strategy × mode; `git log rein--v2.4.0..HEAD` on the affected/Angular modules |
| 9 | P13′: the whole suite in Quick `done` gates | **Confirmed:** 124 of 201 entries with an affected field (214 entries in all); 408 of 506 Quick test minutes (81 %) | R2 snapshot, `kind == quick` |
| 10 | X4: 9 tests fail on 2.5.2; the holdout is not independent | **Confirmed.** 9 of 12 fail and the controls pass. Recall of the equality detector against the lab's heuristic labels is ≈0.015 (F1 0.03). The freeze was broken: `detectors.py` no longer matches its frozen sha, and it was modified 17:00:27, after the holdout labels (16:58:37) and before scoring (17:00:34) | re-run of the tests; `shasum`; `stat` |
| 11 | P5″: Orca refused Codex/Antigravity auditors in 53 of 118 runs | **Confirmed.** The state field is set when Orca refuses a start (`ship.py:2954`): Oct 15, Nov 31, Dec 7. The config exclusion only appeared on 11-29 | `r1.json`; Engineering `git log -S auditExclude` |
| 12 | Engineering's `ship.*` config | **Confirmed:** implement Sonnet, audit Sonnet, auditRisky Opus, `auditExclude` codex/antigravity, `brakePercent: 100`, `lanesPerRepo: 2`. `lanesPerRepo: 2` is now **live** in the pulled local main | the Engineering `flow.config.json` |
| 13 | Gate cache under 2.5.2 (the critic's round-1 point on P1) | **Confirmed, never answered.** In a repo with `gate.execution` the global cache is off unless the repo opts in, and no PROXIMA config opts in. R3's table still says "Gate cache: keep (33.8 % hits)" | `gate_run.py:178`; grep across the PROXIMA configs |

**Claim 3 in detail (X2 escapes).**
- 65 escapes in total.
- 28 fall in one morning (Oct 28): four parallel runs on a shared test database. All 22 escapes caused by
  the selector false positive (fixed in 2.5.2) are inside that window.
- 58 of the 65 come from configurations that no longer exist: 36 from admin before it had a strategy,
  plus those 22.
- After removing that window, the selector bug and the flake/inherited cases, **32 gates remain (31
  tasks, 21 runs)**: admin 26, api 4, two other repos 1 each.
- Their classes: 16 repo-wide contract or scan specs with failure text, 3 collateral regressions, 13 with
  no text.
- December has 0.
- **Correction:** the critic's "3 escapes in today's fallback population" does not reproduce. The count is
  2 if that population means the repos without a strategy, and 7 if api's `affectedMax` fallbacks count
  (5 escapes, 3 of them repo-wide contract specs).

**Claim 4 in detail (X5).**
- All 19 X5 tests **pass** on 2.5.2. The report is identical except for SHAs.
- Audited 476 files vs 116 own, across 5 changes. All 5 are routed to Opus, and 2 of the 5 would be Opus
  on their own files alone.
- The audit brief lists none of the last change's 3 own files.
- `base_ref` reads Orca's repo-level `worktreeBaseRef` only. `base_branch` is passed only for lanes.
  The audit diff uses the same base.
- No module reads a worktree-level `baseRef`. Orca 1.4.280 does expose one (`worktree.baseRef`), so
  P6‴'s fix is feasible.

**Claim 6 in detail (X1).**
- The **1.15–1.91×** range is the *price-weighted* ratio, under *assumed* price ratios.
- In tokens processed, the ratio is **1.32–2.65×**.
- "Break-even at k = 2 if ρ ≥ 0.72" holds only for the weighted cost. In tokens there is no break-even.
- EVIDENCE.md labels the weighted numbers "tokens only". R3's table says "fresh 1.15–1.91× cheaper in
  tokens".
- The direction is unchanged, and robust across X1's sensitivity runs.

**Claim 8 in detail (AC2).**
- The baseline is confirmed: 95 of 169 whole-suite task gates on Dec 3–4. The causes are a Python service
  with `gate.affected: full` (25), the Angular strategy's own "full" verdict (30), api's `affectedMax`
  (19), old binaries that do not know the Angular strategy (17), a third repo with no strategy (2) and
  other (2).
- **Correction to the projection:**
  - The second Angular app returns "full" in 23 of 23 gates where its strategy was known.
  - The Angular logic has not changed since 2.4.0: the only later commit in affected/Angular is
    Python-only.
  - So removing old binaries turns about 6 of the 17 into targeted runs, not all 17.
  - At observed per-repo fallback rates, the expected share is **≈37–43 %, not ≈30 %**.
  - This assumes the Dec 3–4 work mix.

---

## 2. Rulings

Rulings use three values:
- **ACCEPT:** rests on F or X.
- **ACCEPT AS EXPERIMENT:** only H supports the benefit, so it may run only as a pre-registered
  experiment.
- **REJECT.**

"Blocking" means a confirmed blocking objection that is still pending.

### 2.1 Decisions A1–A14

| Decision | Final position | Ruling | Support (grade) | Blocking? |
| --- | --- | --- | --- | --- |
| A1 modality | Native first (status quo since 11-30); Quick governed like Ship (P13′) | **ACCEPT** the status quo and P13′. The claim that native first gives better outcomes is **unproven** | F: only 35 of ~959 main sessions used a REIN skill; Quick has 119 `done` runs, as many as Ship; Quick runs the whole suite in 124 of 201 gates (#9). H: outcome effect | No |
| A2 Discover / distribution | Measure outcomes before any further cut (P8″) | **ACCEPT AS EXPERIMENT** | F: plan/discover sessions fell from 17.4 % to 0.7 %. H: the effect on defects (the October study is n = 6) | No |
| A3 plan granularity | Unchanged rule (P4′) | **ACCEPT** (status quo, by default) | No F or X either way. The alternative "merge chained tasks" was measured only in tokens, never in wall time or gate minutes | No, but stop rule (b) is unmet |
| A4 fresh agent vs persistent session | Fresh agent per task (P4′) | **ACCEPT** | X1 (#6, reproduced): persistent costs more in tokens and in weighted cost for k = 2–6. Limits: a median model with assumed prices; quality and wall time are not modelled; the population is ≈2 % of tokens since 11-30 | No |
| A5 parallelism / lanes | `lanesPerRepo: 1` in Engineering (P9′) | **ACCEPT** | F: 74 of 118 runs have no two independent tasks; the earlier replay puts the lane gain at ≤8.3 % (upper bound). The harm side rests on one canary morning (n = 1), but the benefit ceiling is F. Note #12: the value 2 is now live | No |
| A6 context reuse | No change; batching abandoned | **ACCEPT** | X1: ρ = 0.21; X6: batching saves ≤0.8 %; F: run-evidence reuse had 0 uses (version skew) | No |
| A7 integration | Deterministic `--no-ff` (P9′) | **ACCEPT** (status quo) | Evidence is vacuous: lanes ran in 2 runs. No F or X exists for an integrator agent either | No, but stop rule (b) is unmet |
| A8 verification, cache, heavy commands | P2a′, P2b′, P13′ | Split; see 2.2 | X2 (#3), E3 (#7), X4 (#10), F #13 | No (conditions in 2.2) |
| A9 audit | Cross-model audit by configuration (P5″) | Split; see 2.2 | F: same-model config (#12) and a same-model fallback path (`ship_decide.py:520-522`); E6. H: cross-model yield | No; one critic alternative was never compared (§4) |
| A10 certification / stacks | P6‴ (per-worktree base); P12 (extend pipelines) | P6‴ **ACCEPT**; P12 **ACCEPT AS EXPERIMENT** | X5 and code F (#4); E3 | No (AC4 must be rewritten) |
| A11 recovery / concurrency / quota | No new mechanism (P10′) | **ACCEPT** (status quo) | F: guard reds and retries predate 2.1.3; X7: the exit-126 path decides before text. **Quota was not examined** | No, but stop rule (b) is unmet for quota |
| A12 provider-native | No wrappers (P11); no delegation to Orca | **ACCEPT** (status quo); delegation **REJECTED** | X3: 6.7 % of fixes re-implement an Orca primitive (single rater). Native overlap comes from help text only. F: Orca's implicit Run caused cross-run tasks (`e2da8da`) | No |
| A13 accidental complexity | P7″ a–d | Split; see 2.2 | X3, X7, R4 | No |
| A14 adoption | P1″ (one immutable declared version) | **ACCEPT**, with conditions | F (#1, #12; mutable links; the global binary ran the driver) | No |

### 2.2 Proposals

| Proposal | Ruling | Supporting claims (grade) | Leans on C or H-as-fact? | Blocking? |
| --- | --- | --- | --- | --- |
| **P1″** immutable declared version at the plan root; legacy removed; version in records | **ACCEPT**, with four conditions: (1) a cut-over rule for in-flight runs; (2) a record or execution with *no* version field counts as legacy; (3) a rule for invocations with no plan root (`bootstrap`/`doctor`, a manual `rein gate`); (4) price the lost cross-run cache in governed repos | F #1, #12, #13; F: state files carry no version; F: Engineering's per-file hashes exist | Benefit "fixes reach production" is near-tautological, but the problem is F. The cache cost is omitted (#13) | No |
| **P2a′** plan-check heavy-Verification finding | **ACCEPT AS EXPERIMENT**, gated on AC3 | F: equality catches 27 of 3,027 lines (0.9 %); 9 tests fail (#10). The detector's accuracy is H: the holdout is not independent and the labels are circular | "≥0.95" is presented as a target; fine as long as AC3 is enforced | No |
| **P2a′** runtime dedupe of heavy Verification | **REJECT** | F (critic r2): heavy Verification lines executed only 10 times in 91 ship logs, 0 red. 2.5.2 already reuses a step that ran the exact command on the same tree. The benefit ceiling is negligible, and it adds a heuristic to a family whose fix-on-fix share is high (E7: detect 65 %, affected 82 %) | – | – |
| **P2b′** keep the fallbacks; remove their causes | **ACCEPT**, on condition that every repo given a new strategy joins the Phase 2 escape check | X2 (#3): 16 real repo-wide-spec escapes among the 32 residual gates support keeping the fallbacks. F: missing strategy is the largest cause (690 of 994); admin before and after: 602 of 604 → 14 of 45. F: api's `test:impact` took 406–472 s against a 203–219 s suite (n = 3, one canary) | Unflagged tension: only the Angular strategy carries "opaque" repo-wide specs. A new Python strategy moves repo-wide specs to the repo gate, which is the deferral P2b′ forbids (the X2 trade, median ≈50 min later). AC2's ≤32 % rests on C (#8) | No |
| **P4′** fresh agent per task, granularity unchanged | **ACCEPT** (the fresh-agent part, on X1); granularity is status quo and unproven | X1 (#6) | R3's table misstates X1 (weighted vs tokens) | No |
| **P5″(a)** normal audits on Opus | **ACCEPT AS EXPERIMENT** (the 30-day comparison is the experiment) | F: the configuration contradicts REIN's documented v2 rule; F: Codex refused in 53 of 118 runs (#11); F: auditors use ≈0.6 % of tokens. H: higher yield or fewer fix-round regressions. Per-model block rates are confounded, and there is no Opus arm in any head-to-head | R3 says it is "justified by feasibility and the v2 rule". A design rule is not outcome evidence. Note: the December decline cannot be blamed on Sonnet-on-Sonnet, because 2.1.3 ignores `ship.models` | No |
| **P5″(b)** warn when the auditor equals the implementer's model | **ACCEPT** | F: the fallback lets the implementer's agent audit when no fresh agent is left (`ship_decide.py:520-522`) | – | No |
| **P5″(c)** monthly independent adjudication (n ≥ 20) | **ACCEPT** (measurement) | F: the false-positive rate cannot be measured today (no disposition field) | – | No |
| **P5″(d)** two fix rounds plus a scoped re-audit | **ACCEPT** (status quo; already `maxAuditRounds: 2`) | F (E6): every repeat block traced to a fix round | – | No |
| **P6‴** per-worktree base from the parent branch; one handoff at the top | **ACCEPT**. A code change to durable state and the guard scope, so it needs an independent audit (AGENTS.md) | X5 (#4): 476 vs 116 files; the brief lists 0 of the last change's 3 own files; the guard charges the parent's declared config; the handoff exits 126. Code F: repo-level base only; Orca exposes a per-worktree base. F: the series could not be one change | Frequency: one stacked series observed. The behaviour through real Orca is untested (X5 injected the value) | No, but AC4 is defective (§3) |
| **P7″(a)** freeze new Ship mechanics | **ACCEPT** | F: 2.2–2.5 had low exposure (E1, corrected); feature use 0–2 of 118 runs; fix-on-fix shares (E7, X3) | – | No |
| **P7″(b)** 30-day versioned census; the owner decides each feature | **ACCEPT** (measurement) | F: escalation was never configured; Human review was used in October | The census cannot see the text-based infra branch (other adopters) or features that are rare by nature | No |
| **P7″(c)** guard: block only undeclared gate-config changes and hook bypass; outside-worktree becomes a warning | **ACCEPT AS EXPERIMENT**, gated on the 2.5.x re-measure plus an independent audit (a permissions change) | X7 (#5): 56 of 60 false. The critic's replay of the config clause keeps the one incident with 1 false. The safety side is H: after October n = 10 with 0 true; the "runner configuration" clause was never replayed; a worker's behaviour without the block cannot be replayed | The payoff on 2.5.2 is small (about 4 live false rejections in 5 weeks; the main classes were already fixed). Not weighed: workers were observed running with permission prompts disabled, so the guard is the remaining isolation control (§5) | No |
| **P7″(c′)** failure classification unchanged | **ACCEPT** (status quo) | F: exit 126 is handled before the text classification (`ship_decide.py:1587`, `:1593`); X7: 0 infra verdicts from text | "Serves projects without Engineering's runner" is H, which is acceptable for a no-change ruling | No |
| **P7″(d)** remove the unread `retrieval.codegraph` key | **ACCEPT** | F: no code reads it (grep; already documented in `docs/reference.md`) | – | No |
| **P7″(d)** move `token-report`/`usage-report` out of the runtime package | **REJECT**, as proposed | Benefit not shown: X3 counts 1 fix each in these modules. Cost not priced: both are documented CLI subcommands (`bin/rein:63`, `:1661`), AGENTS.md says to preserve CLI contracts, and the lab itself uses `rein token-report`. A contract-preserving variant was not proposed | The benefit rests on C ("fewer modules to keep correct") | – |
| **P8″** native first; auditor-independent outcome study | **ACCEPT AS EXPERIMENT** (the study). "Keep native first" is status quo | F: the session and Opus shares moved. H: the attribution to the ENTRY change (≈8 of ≈27 points come from plan/discover disappearing; Codex stopped; the audit config changed in the same minute; compaction changed). The study has no window, n or decision threshold, and it is a before/after design with no control | The target architecture calls the instruction layer the "primary product surface" and grades it E5. That is H presented as fact | No |
| **P9′** deterministic integration; `lanesPerRepo: 1` | **ACCEPT** | F as in A5 and A7 | The integration half is vacuous evidence (2 runs) | No |
| **P10′** no new recovery or quota mechanism; record the brake | **ACCEPT** (status quo) | F: corrected attribution (October holds 66 of 75 guard reds and 43 of 58 `retry_exhausted`) | Quota was not examined; "an owner decision, not a defect" is a framing, not a finding | No |
| **P11** no wrappers over native features | **ACCEPT** (status quo) | F/X as in A12 | Native coverage comes from help text only | No |
| **P12** extend `integrationReady` where Ship runs | **ACCEPT AS EXPERIMENT** | E3 shows the pipelines exist and are slow (API verify 591 s plus a 652 s queue, against a ≈4-min local full gate). X2's counterfactual "always ready" cuts local gate minutes by ≈8 % (934.8 → 861.9) but adds CI latency it does not measure. The critic's round-1 objection (it may lengthen runs; stacks cannot use it) was never answered with data | The table cites E3 as support; E3 does not support extending the pipelines | No |
| **P13′** Quick governed like Ship; runner tagging; escape check and guard labels first | **ACCEPT** | F #9; F (X7 and the critic, two counts: 441 and 460): Quick made up a large share of runner jobs on 12-04; F: the runner cannot tell REIN's gate from a worker's own tests | – | No |

### 2.3 Where a recommendation leans on C, or on an H presented as fact

1. **AC2 "≈30 %, consistent with admin's 31 %."** The architect and the critic reached the same arithmetic
   independently (C). It assumes that every fallback removed becomes a targeted run. The per-repo data
   contradicts that (#8).
2. **Target table, "Gate cache: keep (33.8 % hits)."** The hit rate comes from pre-2.2 behaviour. P1″
   makes 2.5.2 run, and 2.5.2 turns the global cache off in governed repos (#13).
3. **Target table, "Native first … keep (E5)" and "instruction layer = primary product surface."** The
   attribution is H.
4. **Target table, "Plan + plan-check: keep (Oct study; X4)."** The October study is n = 6 (H), and X4's
   accuracy is not independent.
5. **Target table, "One certification per candidate: extend pipelines (E3)."** E3 does not support
   extending them.
6. **P5″, "justified by feasibility and the v2 rule."** The rule is a design decision, not outcome
   evidence.
7. **P7″(d) lab tooling, "fewer modules to keep correct."** No defect data supports it.
8. **Comparison table, "fresh 1.15–1.91× cheaper in tokens."** Those are weighted figures under assumed
   prices; the token ratio is 1.32–2.65 (#6).
9. **"2.5.2 today" column.** It reports the mixed fleet (2.1.3 / 2.4.0 / 2.5.0) and historical October
   guard data, not 2.5.2 behaviour.

---

## 3. Comparison table and acceptance criteria

### 3.1 Comparison table (R3)

| Row | Faithful? |
| --- | --- |
| Versions at once: 3 → 1 | **Yes** (#1). The baseline describes the environment, not 2.5.2 |
| Heavy-Verification recall: 0.01 → ≥0.95 | **Yes**, correctly qualified as measured against heuristic labels (#10). The target is unproven |
| Stack audit scope: 476 / all Opus → 116 own | **Numbers yes** (#4; 5 changes). Omits that 2 of the 5 stay Opus on their own size. One synthetic replay of a single series |
| Guard: 56 false → "1 false + 2 unclear turned into warnings" | **Partly.** The baseline is historical, mostly October, from older drivers; on 2.5.2 the live false rate is unknown (≈4 in 5 weeks). The target wording is ambiguous: the replayed rule *blocks* 1 false, and the 2 unclear become warnings. The "runner config" clause was not replayed |
| Task-tier whole-suite share: 56 % → ≤32 % | **Baseline yes; target not supported** (#8: ≈37–43 %). Most of the baseline was produced by 2.1.3 and 2.4.0, not 2.5.2 |
| Persistent vs fresh: 1.15–1.91× "in tokens" | **No:** those figures are weighted. Tokens: 1.32–2.65×. The direction stands |
| Missing rows | Wall time (no row anywhere); the cost of losing the cross-run cache under P1″; the Opus capacity spent on audits; whole-suite minutes kept by P2b′ |

### 3.2 Acceptance criteria

| Criterion | Measurable (source, threshold)? | Passes trivially? | Required repair |
| --- | --- | --- | --- |
| **AC1** (P1″): for 7 days, 0 executions or records with another version; 0 skill links into a working tree; no legacy install | Thresholds yes. Source partly: a `ps` "scan" with no cadence misses short processes, and records carry a version only after Phase 1 | **Yes, for legacy records:** 2.1.3 writes no version field, so "another version" never matches unless a missing field counts as a failure | Count a missing version as legacy; name the scan cadence; exempt the REIN repository explicitly |
| **AC2** (P2b′): every repo with Ship or Quick runs has a strategy; whole-suite share ≤32 % | Threshold yes. The source (which gate logs; ship logs vs `rein gate` logs), the window and the minimum n are **not named** | **First clause yes:** the Python service already declares `gate.affected: full`, which reads as "a strategy". **Second clause is mis-calibrated:** the expected value is ≈37–43 % (#8), so it likely fails even when Phase 0 is done perfectly | Exclude `full` from "strategy"; name the source, window and minimum n; recompute the threshold from per-repo fallback rates |
| **AC3** (P2a′): X4's 9 tests pass; P and R ≥0.95 on a fresh sample from a repo and labeller not used in tuning | Thresholds yes. Sample size is not named | **Part (a) yes:** the tests were written by the detector's author and pass by porting the reference detector. Part (b) stays circular if the new labeller uses the same LABELLING_RULE, which *is* the detector's algorithm | Name n; define the labels operationally ("would run the whole suite, a build or an e2e"), independent of the alias algorithm |
| **AC4** (P6‴): X5's cumulative-scope tests "turn green" through Orca's real base; next real stack audits own files; exactly one handoff | **Defective.** X5's 19 tests already pass on 2.5.2: they are characterization tests that assert the cumulative behaviour (for example, Opus ×5), so the fix will turn them *red* | Part (a) is meaningless as written. Part (b) has no deadline, and stacks are rare (one series observed) | Invert the X5 assertions into own-scope expectations; drive the base through Orca's per-worktree `baseRef`, not injection; set a deadline or a synthetic substitute |
| **AC5** (P5″): 0 normal audits with auditor = implementer model; first adjudicated sample done | The first clause is measurable from audit records. The second is a milestone with **no threshold** | **Yes:** the first clause holds by construction once the config is set (it fails only when Opus is braked). The second only says the sample happened | Pre-register the yield and false-positive comparison, n ≥ 20 as P5″ states, and a decision rule (what result reverts to Sonnet) |
| Other gates: the census (P7″b), guard re-measure, Quick escape check, outcome study (P8″), Phase 3 deferral decision | Sources roughly named; **no thresholds** ("if the re-measure holds", "the owner decides") | Not trivial, but not falsifiable either | Each needs a source, an n and a decision threshold fixed before the data is seen |

---

## 4. Stop rule

- **(a) No confirmed blocking objection is pending.** **Met, conditionally.**
  - The critic's last blocking objection (stacks by configuration) was answered by P6‴.
  - R3 was revised after the critic's round 3, so P6‴ and the amended AC2 were never critiqued. This
    ruling reviewed them.
  - No objection that blocks an ACCEPTED item remains.
  - The defects in AC2 and AC4 block using those criteria, not the decisions.
- **(b) Every decision compared its relevant alternatives, including no change.** **Not met** for:
  - A3: "merge chained tasks" was measured only in tokens.
  - A7: no data on any alternative.
  - A11: quota was not examined.
  - A2: restoring Discover/Plan for some classes of work was not compared.
  - A9: the critic's round-1 alternative, "every BLOCKING fix lands with a failing-then-passing
    reproduction test", was never answered.
  - A12: rests on help text only.
  - These debates closed under the no-new-evidence rule, so the status quo stands by default. It is
    *unproven*, not validated.
- **(c) Each recommendation rests on F or X.** **Met only after this ruling reclassifies items:**
  - as experiments: P5″(a), P8″, P12, P2a′ plan-check, P7″(c);
  - rejected: P2a′ runtime dedupe, P7″(d) lab-tooling move.

**Verdict.** The research may stop for this mission.
- Adoption is limited to the ACCEPT set, with P1″'s four conditions.
- The EXPERIMENT set needs pre-registered thresholds before any data is collected.
- AC2 and AC4 must be rewritten before Phase 2.
- Everything below stays explicitly unproven.

---

## 5. What remains UNPROVEN

1. Whether deferring whole suites is net positive on *current* configurations. X2's evidence is
   dominated by configurations that no longer exist, and Quick has no escape data at all.
2. Whether Opus or cross-provider audits raise yield or reduce fix-round regressions; the audit
   false-positive rate; the cause of the falling first-audit block rate.
3. The outcome effect of native first and of collapsing Discover/Plan on defects, reverts and incidents.
4. The wall-time effect of task boundaries, or of merging chained tasks (A3). No experiment measured wall
   time.
5. The heavy-Verification detector's accuracy on an independent sample, and whether "heavy" means "worth
   deferring".
6. The guard narrowing's safety on 2.5.x: the post-October n is 10 with 0 true; the runner-config clause
   was never replayed; worker behaviour without the block is unobservable.
7. P6‴ through real Orca bases. The frequency of stacks: one series. What happens when the parent branch
   is squash-merged or deleted.
8. The achievable task-tier whole-suite share (≈37–43 % here vs ≤32 % claimed).
9. Quota and brake behaviour (A11); recovery and concurrency paths of 2.5.x. Lanes, deferred checks, run
   evidence and escalation have only 2 canary runs.
10. Why Orca refused Codex and Antigravity auditors in 53 of 118 runs, and why Codex use stopped on 12-01.
11. X7's cost attribution: 78 dispatches and 36 `retry_exhausted` (re-derived by neither the critic nor
    the arbiter).
12. The value of extending the certification pipelines (P12) against wall time.
13. The cost of losing the cross-run gate cache under P1″ in governed repos.
14. The robustness of X3's single-rater classification; native-feature overlap beyond help text.
15. The cause of the compaction spike (X6 is a correlation with a Claude Code version).

---

## 6. Important omissions

Each item below names a decision area or alternative that nobody examined. None is a new proposal.

- **In-flight runs at the version cut-over (A14).** A 2.1.3 Ship driver and its `watch` were running at
  17:35, and Phase 0 removes the binary they run from. State files carry no version, and P1″ dropped R1's
  "warn when resuming another version's state".
- **The gate-cache cost of P1″ (A8 and A14).** Raised in the critic's round 1 and never answered (#13).
- **Owner interruptions (A1 and A11).** 183 owner gates; the largest kind, 63 free-text worker questions,
  was never examined. Only the guard's share of `retry_exhausted` was addressed.
- **Wall time.** Absent from X1 (tokens), X2 (gate minutes) and the comparison table. It is the cost
  Ship users feel: the canaries took ≈144 min for 2 tasks.
- **Isolation context for P7″(c).** At 17:35, two worker processes were observed running with
  permission prompts disabled. This was not weighed when demoting the outside-worktree block.
- **Two A9 alternatives never compared:**
  - a reproduction test for every BLOCKING fix (the critic's round 1);
  - restoring cross-provider audits by fixing the Orca refusals, rather than dismissing Codex as
    unavailable.
- **A CLI-contract review of P7″(d)** (AGENTS.md: preserve CLI contracts).
- **Invocations with no plan root under P1″.** `bootstrap`/`doctor` in product repos, and a manual
  `rein gate`: which declaration applies is undefined.
- **A tension inside P2b′.** Adding a strategy to a Python repo defers its repo-wide specs to the repo
  gate, which is the trade P2b′ says not to make yet. Only the Angular strategy carries "opaque" specs.
