# Architect's proposals, round 3 (final revision before arbitration)

Changes after the critic's round 2 and X7. Closed without new evidence in round 2: P4′ (one fresh
agent per task), P10′ (no new recovery/quota mechanism), P11 (no wrappers over native features),
P12 (extend certification where Ship runs).

| R2 | R3 | Why |
| --- | --- | --- |
| P1′ declared version per repo | **P1″** declared at the plan root, passed to child commands; legacy binaries removed by the owner | critic: per-repo declaration makes every upgrade a ~20-repo train and refuses multi-repo runs; old 2.1.3 cannot refuse |
| P2a runtime deferral of heavy Verification | **P2a′** plan-time finding + runtime dedupe only | critic: X4 holdout not independent; heavy lines ran 10× in 91 runs, never red; deferring them where the gate ran a subset is the deferral P2b rejects |
| P2b keep fallbacks, remove causes | **P2b′** same, with today's priorities | critic: 58 / 65 escapes come from configs that no longer exist, 28 from one flaky morning; today's fallback population: 3 escapes in 91 runs |
| P5′ Opus or Codex | **P5″** Opus | critic: Orca refused Codex auditors in 53 / 118 runs; no Codex sessions after 12-01 |
| P6′ `Stacked on:` header | **P6‴** per-worktree base from the parent branch (small code change) + one handoff at the top | critic r2: "no handoff until parent integrated" contradicts the series' plan; critic r3 ✔: configuration alone cannot work, REIN reads only the repo-wide base |
| P7′(c) simplify guard and triage | **P7″(c)** narrow the guard's blocking rule; leave triage | X7 + critic: guard 56 false / 1 real incident; a "block only undeclared gate-config changes" rule keeps the real one with 1 false; the exit-126 rule is already first in the code |
| P8′ before/after outcomes | **P8″** auditor-independent outcomes | critic: ENTRY change, Sonnet audits and compaction change coincide |
| P13 provisional | **P13′** accepted + runner tagging + Quick escape check | X7 + critic |

---

## P1″ (A14) — One immutable REIN per declared version

- **Install:** each released version once, immutably, built from Engineering's existing per-file
  hashes (`policy/rein-upstream.json`); never a working tree.
- **Declaration:** the plan root (Engineering) declares the version; Ship, Quick, gates, auditor and
  worker briefs receive it and refuse a mismatch with the command that fixes it. Product repos do not
  declare it (avoids the upgrade train; multi-repo runs keep working; canaries remain possible by
  declaring a different version in a canary plan root).
- **Legacy:** the owner removes the global `uv` 2.1.3 tool and disables the global 2.1.3 plugin
  (still enabled in 4 Orca worktrees): old binaries have no check to refuse with.
- **Records:** state, events and gate logs carry the version.
- **Worse when:** iterating on REIN itself — the REIN repo is exempt.
- **Acceptance AC1:** for 7 days, 0 REIN executions or records with another version; 0 skill links
  into a git working tree; neither legacy install present.

## P2a′ (A8) — Heavy Verification: catch it when the plan is written

- `plan-check` resolves aliases (mise tasks, package scripts, `sh` scripts) and reports an un-narrowed
  runner, build, e2e, `ci`/`verify`/`validate` wrapper or nested gate as IMPORTANT; the planner
  narrows it.
- Runtime: a heavy Verification is skipped at task tier **only** when the task's gate already ran the
  equivalent whole suite on the same tree (pure duplication); otherwise it runs as today.
- Value is modest (heavy lines rarely executed in Ship); the point is that 2.5's documented rule
  becomes true and plans stop carrying 519 mislabelled lines.
- **Acceptance AC3:** X4's 9 failing tests pass; precision and recall ≥0.95 on a freshly labelled
  sample from a repo and labeller not used in tuning.

## P2b′ (A8) — Whole-suite fallbacks stay; their causes go

- Interim default unchanged: when the affected selection says "full", the task tier runs the suite.
- Priorities: (1) affected strategies for the repos where fallbacks happen today (intelligence-v2,
  builder-v2, and every repo Quick or Ship touched in the last 30 days); (2) P1″ removes old versions
  reading new configs; (3) Engineering fixes affected selection that is slower than the suite (API
  `test:impact`).
- No deferral policy until escapes are re-measured on current configurations (Ship and Quick).
- **Acceptance AC2 (amended):** every repo with Ship/Quick runs in the window has an affected
  strategy; the task-tier whole-suite share (Ship + Quick) falls from 56 % (Dec 3–4: 95 / 169) to
  ≤32 %. Phase 0 + P1″ remove ~44 of the 95 fallbacks (no strategy in intelligence-v2 25 and catalog 2;
  old binaries not knowing `angular` 17), leaving ~30 %, consistent with admin's measured 31 %. Going
  lower means changing the Angular strategy's own "full" verdict (30) or the API's `affectedMax` (19) —
  exactly where X2's remaining escapes sit, so not without a new escape check.

## P5″ (A9) — Cross-model audit by configuration

- Engineering sets normal audits to `claude/opus` (auditors are ~0.6 % of tokens since 11-30). Codex
  is not a feasible default (refused in 53 / 118 runs, unused since 12-01).
- REIN warns when the resolved auditor equals the implementer's model.
- A monthly lab sample (n ≥ 20) is adjudicated by an independent reviewer: fixed / disputed /
  accepted-risk; the 30-day check counts fix rounds too (they produced every repeat block).
- Justified by feasibility and the v2 rule, **not** by unconfounded quality data.
- **Acceptance AC5:** 0 normal audits with auditor = implementer model; first adjudicated sample done.

## P6‴ (A10) — Stacked plans: a per-worktree base (amended after the critic's round 3)

The configuration-only version is **withdrawn**: REIN's `base_ref` reads only the repo-wide
`worktreeBaseRef` from `repo_list` (`ship.py` `base_ref`, `_context`), and Ship passes
`--base-branch` only for lanes (verified ✔). A worktree cut from the parent branch is still judged
against the integration branch, and changing the repo-wide setting would move every concurrent
worktree of that repo. X5 c4 injected the value into the driver; it did not test Orca.

- Small code change (Phase 1, independent audit): `base_ref` prefers the worktree's own Orca base;
  Ship passes `--base-branch <parent branch>` when the plan names a parent change (`Stacked on:`).
  The parent is named by **branch**, never a recorded SHA (stale after rebase or landing).
- The stack reaches the integration branch once, from its top: a documented manual handoff first; a
  REIN "top of stack" marker only if that procedure proves error-prone.
- **Acceptance AC4:** X5's cumulative-scope tests turn green through Orca's real per-worktree base;
  next real stack: each audit's file list = its own files; exactly one queue handoff.

## P7″ (A13) — Shrink by evidence

- (a) Freeze new Ship mechanics until AC1 holds and 2.5.x has real runs.
- (b) 30-day versioned census after AC1; the owner decides each frozen feature (run-evidence reuse,
  escalation, lanes, lean launch profile, trust probe, text-based infra classification, Human review).
- (c) Guard: block only undeclared changes to gate configuration and hook bypass; the
  outside-worktree check and "changed during the hook check" cases become recorded warnings. Replayed
  only for the gate-config clause (keeps the one real incident, 1 false); the runner-config clause was
  not replayed. This is a permissions change → independent audit; re-measure on 2.5.x runs first
  (after October: 10 rejections, none true).
- (c′) Failure classification: no change (exit 126 already decides first; the text branch serves
  projects without Engineering's runner).
- (d) Move lab tooling (`token-report`, `usage-report`) out of the runtime package; remove the one
  documented key no code reads (`retrieval.codegraph`).
- Delegating mechanics to Orca: not proposed (X3: 6.7 % of fixes).

## P8″ (A1, A2) — Native first; measure outcomes independently of the auditor

- Keep native first and the instruction layer as REIN's primary product surface.
- Outcome study before any further cut to Discover/Plan: per change, reverts, hotfix commits, red CI on
  the integration branch after merge, and reopened issues — not audit verdicts.

## P9′ (A5, A7) — unchanged (accepted)

Deterministic integration; Engineering keeps `lanesPerRepo: 1` until the census shows independent
tasks and runner headroom.

## P13′ (A1) — Quick governed like Ship

- Same task-tier rules and P2b′ fixes for Quick's `done` gate (124 / 214 whole-suite, ~81 % of Quick
  test minutes); Quick carries today's multi-repo work.
- REIN tags its gate jobs to the runner so REIN gates and agents' own test runs can be separated.
- Before any change to Quick's gate or guard: an escape check for Quick and labelling of its 19 guard
  rejections (12 false, 1 true, 6 unclear).

---

# Target architecture (for arbitration)

```
            ┌──────────────── instruction layer (ENTRY, skills) ────────────────┐
            │ native first · named models · Discover/Plan only when they pay     │
            └──────────────┬─────────────────────┬──────────────────────┬───────┘
                           │                     │                      │
                     Native session         Quick (one agent)     Ship (unattended,
                     (+ subagents)                                 multi-task, durable)
                           │                     │                      │
            ┌──────────────┴──── REIN policy core (one immutable version) ┴───────┐
            │ plan + plan-check · bounded task gate · one certification per        │
            │ candidate · cross-model audit · narrow guard · versioned records     │
            └──────────────┬───────────────────────────────────────────────────────┘
                           │
            ┌──────────────┴──── Orca + providers (mechanics) ─────────────────────┐
            │ worktrees · workers · DAG · supervision · runner · CI certification   │
            └───────────────────────────────────────────────────────────────────────┘
```

| Capability | Decision | Evidence |
| --- | --- | --- |
| Native first, ENTRY, named models | keep | E5, P8″ |
| Plan + plan-check | keep; add heavy-Verification finding | Oct study; X4 |
| One fresh agent per task | keep | X1 |
| Bounded task gate (lint, typecheck, affected, targeted) | keep; remove fallback causes by config | E3, X2, critic |
| Whole-suite fallback at task tier | keep (interim) | X2 + critic |
| One certification per candidate | keep; extend pipelines | E3 |
| Gate cache | keep | E3 (33.8 % hits) |
| Independent audit, 2 fix rounds, scoped re-audit | keep; make cross-model | E6, P5″ |
| Guard | modify: block only undeclared gate config / hook bypass | X7 |
| Failure classification | keep as is | X7 + critic |
| Deterministic integration | keep | P9′ |
| Lanes | keep code, off in Engineering, frozen | E2, critic |
| Run evidence, escalation, lean profile, trust probe | freeze → census | E2 (0 uses, version skew) |
| Stacks | modify: per-worktree base from the parent branch (small change) | X5, critic r3 ✔ |
| Distribution | modify: one immutable declared version | E1 |
| Lab tooling | move out of runtime | P7″(d) |
| Persistent per-domain sessions | reject | X1 |
| Notification batching | reject | X6 |
| Blanket deferral of whole suites | reject (for now) | X2 + critic |
| Delegating driver mechanics to Orca / rewrite | reject | X3 |

# Comparison with 2.5.1/2.5.2 (what each change moves, measured or replayed)

| Area | 2.5.2 today | Target | Basis |
| --- | --- | --- | --- |
| Versions executing at once | 3 (2.1.3 / 2.4.0 / 2.5.x) | 1 | E1 (F) |
| Heavy Verification recall (vs the lab's heuristic labels) | 0.01 | ≥0.95 (to be shown on an independent sample) | X4 |
| Stack audit scope (5-change replay) | 476 files reviewed, all Opus | 116 own files (needs P6‴'s code change) | X5 |
| Guard false blocking rejections (historical replay, gate-config clause only) | 56 unique (1 real incident) | 1 false + 2 unclear turned into warnings (real incident kept) | X7 + critic replay |
| Task-tier whole-suite share | 56 % (Dec 3–4: 95 / 169) | ≤32 % via strategies and one version | E3; critic r3; admin before/after |
| Persistent session vs fresh | — | fresh 1.15–1.91× cheaper in tokens | X1 |

# Adoption plan

- **Phase 0, configuration only (no release):** remove the global 2.1.3 tool and plugin; update the
  local Engineering checkout and point skill links at an immutable copy; `ship.models.audit:
  claude/opus`; `lanesPerRepo: 1`; affected strategies for intelligence-v2 and catalog.
- **Phase 1, one small release (after independent audit):** version records and plan-root version
  check at every entry point; skills/briefs without bare `rein`; plan-check heavy-Verification
  finding; same-model audit warning; runner job tagging; per-worktree base for stacked changes
  (P6‴).
- **Phase 2, 7 days later:** verify AC1; start the census; guard re-measure on 2.5.x runs; Quick escape
  check; first audit adjudication.
- **Phase 3, 30 days later:** owner decisions per frozen feature; guard narrowing (with audit) if the
  re-measure holds; decide on deferral with fresh escape data; move lab tooling.
