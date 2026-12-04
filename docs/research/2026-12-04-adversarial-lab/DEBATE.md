# Debate log (rounds per decision)

Three critique rounds were used out of a maximum of four. Proposals: [R1](PROPOSALS-R1.md),
[R2](PROPOSALS-R2.md), [R3](PROPOSALS-R3.md). The critic's full rounds stay in the session scratchpad
(they cite paths and run ids); what changed the outcome is summarised here.

| Decision | R1 (architect) | Critic | Evidence that settled it | Final |
| --- | --- | --- | --- | --- |
| A14 distribution | shim to the vendored copy | non-blocking: the "pin" is a mutable checkout (one on a hotfix branch); per-repo declaration = upgrade train; old binaries cannot refuse | E1 ✔, links ✔ | P1″ immutable install, plan-root declaration, owner removes legacy installs |
| A8 task-tier whole suites | defer all to certification | **blocking**: "bounded by construction" false (targeted 406–472 s > suite 203–219 s); stale medians; flakiness | X2: 65 / 68 whole-suite reds not seen by the Verification; critic: 58 of those from configs that no longer exist, 28 from one flaky morning; today 3 escapes in 91 runs | P2b′ keep fallbacks, remove causes (strategies, one version); target ≤32 % |
| A8 heavy commands | runtime deferral with a better detector | non-blocking: holdout not independent; heavy lines ran 10× in Ship, never red | X4: recall 0.01 → F1 0.99 (heuristic labels) | P2a′ plan-time finding + runtime dedupe only |
| A8 / A11 queue | priority class for task slots | **blocking**: the priority profile exists; REIN is ~17 % of runner load; local runs failed before on shared Postgres | runner DB ✔ | P3 abandoned |
| A4 / A3 unit of work | keep fresh agent per task | non-blocking: tokens only; wall time of task boundaries unmeasured | X1: persistent 1.15–1.91× costlier | P4′ unchanged, claim narrowed (closed r2) |
| A9 audit | keep + self-filled disposition | non-blocking: disposition circular; audits are same-model; yield falling | E6, config ✔; Orca refused Codex auditors 53 / 118 | P5″ Opus for normal audits, warning, adjudicated monthly sample |
| A10 stacks | plan a stack as one change | **blocking** (r1): series could not be one change; **blocking** (r2): handoff clause contradicts plan; **blocking** (r3): configuration alone cannot work | X5 (19 tests); `base_ref` reads only the repo-wide base ✔ | P6‴ per-worktree base from the parent branch (small code change) + one handoff at the top |
| A13 complexity | freeze, automatic sunset, delegate mechanics | **blocking** on sunset: deletes unconfigured or seasonal features | X3: 6.7 % of fixes re-implement Orca primitives; X7: guard 56 false / 1 real incident; triage text branch already secondary | P7″ freeze, census with owner decisions, narrow guard (with audit), triage unchanged, lab tooling out |
| A1 / A2 / A6 native | batching of notification turns | non-blocking: wait turns are 0.36 %; Codex stop confounds | X6: 94 % real work, ≤0.8 % saving; compaction change is Claude Code's | P8″ native first; auditor-independent outcome study |
| A5 / A7 lanes, integration | keep deterministic integration | accept; lanes add runner contention | E2, runner ✔ | P9′ keep; lanes off in Engineering |
| A11 recovery / quota | no new mechanism; retries blamed on 2.1.3 | non-blocking: October (pre-2.1.3) holds most guard reds and retries | correction ✔ | P10′ no new mechanism (closed r2) |
| A1 Quick | — (omitted) | gap: Quick is as much load as Ship | X7: 119 Quick runs, 124 / 214 whole-suite `done` gates | P13′ govern Quick like Ship; tag runner jobs; Quick escape check first |

Errors the critic caught in the evidence (all corrected in [EVIDENCE.md](EVIDENCE.md)): cache hits
counted as executed suites; 2.2–2.4 exposure stated as zero; retries and guard reds attributed to
2.1.3; the Opus drop attributed only to subagent model naming; canary queue attributed to
certification instead of concurrent Quick runs and the canaries' own lanes; a configuration-only fix for
stacks that the code cannot honour.
