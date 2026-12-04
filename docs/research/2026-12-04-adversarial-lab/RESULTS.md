# REIN and PROXIMA Engineering: target architecture (adversarial lab, 2026-12-04)

This is the final document of the first mission: research and isolated experiments only. No REIN runtime
file changed and nothing was released or distributed. It applies the independent
[arbitration](ARBITRATION.md) to the architect's [final proposals](PROPOSALS-R3.md). Method:
[protocol](PROTOCOL.md) · [evidence](EVIDENCE.md) · [debate](DEBATE.md) · [experiments](experiments/).
Grades: **F** fact · **X** experimental result · **H** hypothesis.

## 1. What the evidence says, in five lines

1. **Fixes did not reach real work.** On the same machine, at the same time, a global 2.1.3 ran the Ship
   driver, a 2.4.0 copy ran worker setup and 2.5.x existed only in two canaries. Skill links point
   into mutable checkouts (F).
2. **Verification time is spent on whole suites at task tier:** 56 % of task gates and 30 % of all gate
   minutes. Most of it comes from missing affected strategies and old versions reading new configs, not
   from REIN's policy. 2.5.2 still runs them in every fallback case (F, X).
3. **The independent audit is the defence that works:** 82 % of blocking findings were beyond any
   existing test, including every security, concurrency and durable-state one. But normal audits in
   Engineering are Sonnet reviewing Sonnet (F; the 82 % is a classification inference).
4. **REIN's instability sits in its own heuristics, not in Orca mechanics.** Of the guard's 60 unique
   rejections, 56 were false and 1 incident was real. Only 6.7 % of fixes re-implement an Orca
   primitive (X).
5. **Native work is ~96 % of model work.** The largest measured shift (Opus share 88 → 55 %,
   plan/discover sessions 17 → 0.7 %) coincided with REIN's own instruction change, not with a runtime
   feature (F; the attribution is H).

## 2. Target architecture

```
            ┌──────────── instruction layer (ENTRY, skills) ────────────┐
            │ native first · named models · Discover/Plan when they pay  │
            └────────┬──────────────────┬───────────────────┬───────────┘
               Native session      Quick (one agent)    Ship (unattended,
               (+ subagents)                            multi-task, durable)
                     │                  │                   │
            ┌────────┴────── REIN policy core: ONE immutable, declared version ──┐
            │ plan + plan-check · bounded task gate · one certification per       │
            │ candidate · cross-model audit · guard · versioned records           │
            └────────┬────────────────────────────────────────────────────────────┘
            ┌────────┴────── Orca + providers: mechanics ───────────────────────────┐
            │ worktrees · workers · DAG · supervision · runner · CI certification   │
            └────────────────────────────────────────────────────────────────────────┘
```

The shape is what 2.x intended. What changes is that it becomes **true in operation**: one version
everywhere, task gates that are bounded in practice, audits that are actually independent, Quick
governed like Ship, stacked plans scoped correctly. The work does not add new mechanics.

## 3. Rulings by decision

| Decision | Ruling | Proposal | Basis |
| --- | --- | --- | --- |
| A14 adoption / distribution | **accept** | P1″ one immutable version declared at the plan root; legacy installs removed; versioned records | E1 (F) |
| A8 task-tier whole suites | **accept** | P2b′ keep the fallback; remove its causes (strategies, one version, slow selection); escape check for every new strategy | E3, X2 + corrections (F, X) |
| A8 heavy Verification | **experiment** (plan-time finding) / **reject** (runtime dedupe) | P2a′ | X4 not independent; heavy lines ran 10× in 91 logs, never red |
| A8 blanket deferral of whole suites | **reject for now** | — | X2: 32 residual escapes, 16 repo-wide specs |
| A9 audit | **accept** (b, c, d) / **experiment** (a) | P5″ same-model warning, monthly independent adjudication, keep two fix rounds + scoped re-audit; Opus for normal audits as experiment | E6 (F); yield benefit H |
| A10 stacked plans | **accept, with independent audit** | P6‴ per-worktree base from the parent branch; one handoff at the top | X5 (X), `base_ref` repo-level (F) |
| A10 certification pipelines | **experiment** | P12 | no data supports extending them |
| A4 unit of work | **accept** | P4′ one fresh agent per task | X1 |
| A6 context reuse | **accept** (no mechanism) | — | X1: 21 % re-reads; persistence costlier |
| A5 lanes | **accept** | P9′ code frozen; Engineering `lanesPerRepo: 1` (2 is live now) | E2, runner (F) |
| A7 integration | status quo, unproven | P9′ deterministic | no field data |
| A13 complexity | **accept** (a, b, c′, dead key) / **experiment** (guard) / **reject** (move lab tooling) | P7″ | X3, X7 |
| A12 provider-native | status quo; **reject** delegating mechanics / rewrite | P11 | X3 |
| A1 modalities | status quo + **accept** Quick governance | P13′ | X7 |
| A2 Discover / cognitive distribution | **experiment** | P8″ auditor-independent outcome study | effect unmeasured |
| A3 granularity, A11 recovery / quota | status quo, unproven | P4′, P10′ | quota never examined |

## 4. Keep, modify, freeze, remove

| Keep | Modify | Freeze → census, owner decides | Reject / remove |
| --- | --- | --- | --- |
| Native first and ENTRY · named models · plan + plan-check · fresh agent per task · bounded task gate with whole-suite fallback · one certification per candidate · gate cache · independent audit with 2 fix rounds and scoped re-audit · failure classification as is · deterministic integration · Quick · quota brakes (owner setting) | Distribution (P1″) · audit independence by config + warning (P5″) · stacked base (P6‴) · Quick gate governance and runner tagging (P13′) · Engineering: affected strategies, `lanesPerRepo: 1` | Lanes · run-evidence reuse · escalation · lean launch profile · trust probe · text-based infra classification · Human review | Persistent per-domain sessions (X1) · notification batching (X6) · blanket whole-suite deferral (X2) · runner priority work (exists) · delegating driver mechanics / rewrite (X3) · moving lab tooling (CLI contract) · runtime dedupe of heavy Verification · the dead `retrieval.codegraph` key |

## 5. Comparison with REIN 2.5.x

2.5.x ran in production only in two canaries. The baseline column is therefore **the fleet as
observed** (a mix of 2.1.3, 2.4.0 and 2.5.x) or a replay through 2.5.2's code, as labelled.

| Area | Baseline | Target | Basis |
| --- | --- | --- | --- |
| REIN versions executing at once | 3 (observed) | 1 | F |
| Task-tier whole-suite share, Ship + Quick | 56 % (Dec 3–4: 95 / 169, observed) | ≤45 % (expected 37–43 %) | F + arbiter projection |
| Gate minutes, 91 runs, if whole suites were all deferred | 934.8 (2.5.2 replay) | not adopted: 473.1 would cost 32 residual escapes | X |
| Heavy Verification recall, vs the lab's heuristic labels | ≈0.015 (2.5.2 code) | ≥0.90 on an independent sample, else not shipped | X (not independent) |
| Audit scope over a 5-change stack | 476 files, all routed to Opus (2.5.2) | 116 own files | X (needs P6‴) |
| Guard blocking rejections, historical replay of the gate-config clause | 56 false unique (1 real incident) | 1 false blocking + 2 warnings, real incident kept | X (runner-config clause not replayed) |
| Persistent session vs k fresh workers (k = 2–6) | — | fresh is cheaper: 1.15–1.91× price-weighted, 1.32–2.65× in tokens | X (prices assumed) |
| Wall time | — | **not measured** for any change | — |

## 6. Acceptance criteria (rewritten after arbitration; thresholds fixed before any data)

- **AC1 — one version (P1″).**
  - Source: a `ps` scan at three fixed times a day for 7 days, plus every state, event and gate-log
    record written in the window.
  - Pass: 0 REIN processes outside the immutable install of the declared version; 0 records without a
    version field (a missing field counts as legacy, so it fails); 0 skill links whose target is inside
    a git working tree; the legacy `uv` tool and the global plugin are absent.
- **AC2 — task-tier whole suites (P2b′).**
  - Source: task-tier Ship and Quick gate logs from product repos (REIN's test fixtures excluded).
    Window: 14 days after Phase 0. Minimum n: 150 gates.
  - Pass: every repo with a Ship or Quick run declares a strategy other than `full`, or has a recorded
    owner exception; whole-suite share ≤45 %.
  - Escape check per repo with a new strategy: if failures seen only at the repo or certification gate
    exceed 1 per 10 runs, revert that strategy or add its repo-wide specs.
- **AC3 — heavy Verification (P2a′, experiment).**
  - The labeller has not seen the detector and writes its own rule.
  - n ≥ 150 lines from ≥2 repos not used in tuning.
  - Ship the plan-check finding only if precision ≥0.95 and recall ≥0.90.
- **AC4 — stacks (P6‴).**
  - New deterministic tests through a fake Orca that returns the worktree's own base assert four things:
    the audit file list equals the change's own files; risky routing is judged on own files; the
    parent's declared gate config is not flagged; non-top changes are refused for handoff.
  - X5's current tests are kept as the "before" record. Their cumulative assertions must flip.
  - Real check: the next stack within 60 days, else recorded as "unexercised".
- **AC5 — audit (P5″).**
  - A unit test shows the warning fires when the auditor's model equals the implementer's.
  - Every month an independent reviewer adjudicates ≥20 audits, stratified by auditor model, as fixed,
    disputed or accepted-risk. The first sample includes past Sonnet audits as the baseline.
  - Opus experiment, over 60 days. Keep Opus if adjudicated false positives are ≤20 % and confirmed
    blocking defects per audit are at least the Sonnet baseline. Revert to Sonnet if false positives
    exceed 30 %, or if fix rounds per change rise by more than 50 % without more confirmed defects.

Other experiments, thresholds fixed now:
- **Guard narrowing (P7″c).** Re-measure 30 days of 2.5.x rejections and replay both clauses (gate and
  runner config). Narrow only with 0 true violations missed and after an independent audit. Workers run
  with permission prompts disabled, so the outside-write check stays blocking until worker sandboxing
  is verified active.
- **Outcome study (P8″).** Take the changes from the 30 days before and after 11-30, matched by repo and
  size, and measure reverts, hotfix commits on the change's files within 14 days, red CI on the
  integration branch after merge, and reopened issues. Investigate the Discover/Plan triggers if the
  after-period rate exceeds the before-period rate by more than 5 points.
- **Quick escape check.** A prerequisite to any change to Quick's gate or guard: replay Quick `done`
  gates as X2 did, and label its 19 guard rejections.
- **Census (P7″b).** 30 days after AC1, uses per frozen feature and an owner decision for each. Text-based
  infra classification cannot be measured in PROXIMA, so it is decided on external use.
- **Certification pipelines (P12).** Extend `integrationReady` only where Ship or Quick run at least 4
  times a month and the local full gate's median exceeds 5 min.

## 7. Incremental adoption plan

**Phase 0 — configuration only (owner and Engineering; no release):**
1. List the running REIN drivers and let each finish, or have its owner stop it. Only then remove the
   global `uv` 2.1.3 tool and disable the global plugin. This is the cut-over rule: a 2.1.3 driver was
   still running at 17:35.
2. Point skill links at an immutable copy built from `policy/rein-upstream.json`.
3. Set `ship.models.audit: claude/opus` as the experiment and `lanesPerRepo: 1`.
4. Add affected strategies where none exists (a Python service; catalog) and enrol each one in the
   escape check.
5. Decide on the gate cache. 2.5.2 turns off the global cache in repos with governed execution: opt in
   with declared inputs, or accept the loss and measure it.

**Phase 1 — one small release, after an independent audit (it touches entry points and a permissions
boundary):**
- version records, and a plan-root version check at every entry point;
- invocations without a plan root are refused, except read-only commands;
- skills and briefs without a bare `rein`;
- the same-model audit warning;
- runner job tagging;
- the per-worktree base for stacked changes (P6‴).

**Phase 2 — after 7 days:** verify AC1. Start the census, the guard re-measure, the Quick escape check
and the first audit adjudication. Measure AC2.

**Phase 3 — after 30 to 60 days:** the owner decides each frozen feature. Close the Opus audit, guard,
AC3 and outcome-study experiments against their thresholds. Reconsider whole-suite deferral only with
fresh escape data.

## 8. Risks and limitations

- **Sample.** One owner, one product, one machine. December has 9 Ship runs, and 2.5.x has 2 canary runs.
  Every comparison with 2.5.x is a replay or a simulation, not field data.
- **What the measures mean.** Tokens processed are not quota or cost. Transcript categories, Bash
  read/write parsing, finding classes and guard labels are heuristics or single-rater judgements.
- **Who reviewed.** The architect, the critic and the arbiter are all Opus. Their agreement was treated
  as C and never counted as evidence. Two numbers the architect and the critic agreed on were wrong and
  were corrected by the arbiter: AC2's projection and the X1 label.
- **Side effect during the lab.** A researcher's script called `ship_state.load`, which renames files it
  cannot parse. 16 evidence files in Engineering's adoption worktree were renamed and then renamed back.
  Names and count were verified (no quarantine files left). Contents were not hashed, though a rename
  does not change them. The incident is itself a finding: a read path that
  writes.
- **Adoption costs.** P1″ (2.5.2) loses the gate cache in governed repos unless it is opted into.
  Phase 0 can interrupt in-flight runs unless the cut-over rule is followed.

## 9. Unproven (explicitly)

- Whether deferring whole suites pays off on current configurations; Quick has no escape data at all.
- Whether Opus audits find more than Sonnet ones, and the audits' false-positive rate.
- Whether native first, or dropping Discover/Plan, changes defect outcomes.
- The wall-time effect of task boundaries and of every proposal here.
- Whether the heavy-Verification detector holds on an independent sample.
- Whether narrowing the guard is safe on 2.5.x: n = 10 since October, and the runner-config clause was
  never replayed.
- P6‴ through Orca's real per-worktree base, and how often stacks happen (one series seen).
- The achievable whole-suite share.
- Quota and recovery behaviour on 2.5.x.
- Why Orca refused Codex and Antigravity auditors in 53 of 118 runs, and why Codex use stopped on 12-01.
- X7's dispatch-cost figures; the value of P12; the cost of losing the cache; the robustness of X3's
  single rater.

**Not examined by anyone:**
- owner interruptions (63 free-text worker questions were the largest kind of owner gate);
- fixing Orca's Codex refusals instead of dropping cross-provider audits;
- whether adding an affected strategy to a Python repo quietly defers its repo-wide specs.
