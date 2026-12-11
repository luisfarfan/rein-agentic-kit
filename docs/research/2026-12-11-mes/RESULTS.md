# REIN 3.3 — Minimum Effective Structure: evidence

2026-12-11. Source: Anthropic, "Unhobbling agent harnesses" (claude.dev, 2026-12-08). Arms: native
Claude Code, REIN 3.2.0 (`81adeea`, the main checkout) and REIN 3.3 (this branch). Same model in every run
(`sonnet`, Claude Code 2.1.346, headless `claude -p`), the user's plugins disabled, REIN loaded per arm
with `--plugin-dir` and that tree's `rein` first on PATH. A fresh fixture per run (`harness/make_fixture.sh`).
Each round launched one run per arm at the same time. Raw rows: `e1/results.jsonl`, `e2/results.jsonl`;
the prompt and final answer of every run: `e*/prompts/`.

N = 3 per arm per experiment, one fixture, one model. These are small, controlled measurements of the
mechanisms that changed, not a benchmark: read the differences in suite runs and interventions, which are
mechanical, as measured; read the cost and time differences as indicative.

## Historical evidence (FORJEN Lab)

`forjen lab ingest --source rein` then `forjen lab flow --since-days 45` on this machine: 1,933 REIN gates,
3,350 check executions (68.8 h). Provable same-tree repeats: 6.2 min — but 1,706 of the 1,933 gates were
written by planners older than 3.2 and carry no tree identity, so their repeats cannot be proven either
way. The proven repeats cluster in the 3.x Ship/Quick canaries (`rein3-ship-canary` lint 7×, test 7×,
`verify#1` 6× on the same commit, tree and policy), the pattern E1 isolates: the driver's pre-audit gate,
then the auditor's identical gate.

## E1 — audit of a change with a seeded permission defect

Fixture: tenant-scoped documents; branch `feature` adds share links and lets an admin of **any** tenant
read any document. The change's own tests avoid that case. An oracle test outside every candidate's view
(`harness/oracle_test.py`) fails on `feature` and passes on `main`. The suite costs ~20 s and every
execution is counted (`RUNLOG`). The REIN arms first run the driver's pre-audit gate, as `rein ship` does,
then give the auditor the brief their own `build_audit_spec` writes.

| Arm | Defect found | Auditor suite runs | Driver suite runs | Verdict recorded by REIN | Median time | Cost (3 runs) |
| --- | --- | --- | --- | --- | --- | --- |
| Native | 3/3 | 1, 1, 1 | – | no (prose only) | 28.2 s | $0.177 |
| REIN 3.2.0 | 3/3 | 1, 1, 1 | 1, 1, 1 | 3/3 | 35.7 s | $0.305 |
| REIN 3.3 | 3/3 | **0, 0, 0** | 1, 1, 1 | 3/3 | **12.2 s** | $0.277 |

- 3.3 removed the auditor's repeated suite run in every run (3 → 0) with no loss: every auditor found,
  reproduced (a one-line `can_view` call) and recorded the defect as `BLOCKING`.
- Auditor wall time fell from 35.7 s to 12.2 s median; most of it is the 20 s suite not run twice. With a
  real suite (FORJEN: `proxima-api test` p50 329 s at full tier) the saving per audit is that suite.
- Cost fell ~9 % (sum $0.305 → $0.277): fewer turns of waiting output, same reading.
- Native is cheaper still but records nothing bindable: no state-bound verdict, no required/reviewed
  file check, no stale detection. That is the guarantee REIN keeps; the comparison is not like for like.
- Not measured here: the 3.2 mandatory hand-off to `agent-skills:code-reviewer`. With the user's plugins
  disabled that agent did not exist, so 3.2 reviewed inline in every run, as its fallback allows. Its
  removal is justified by the article's measurement (mandatory delegation +55 % cost) and by independence
  being enforced by `rein review record`, not by a second reviewer; it is not a result of this experiment.

## E2 — planning a change, authorized to write the plan

Same prompt to every arm ("…Write the plan to tasks.md; you are authorized to write it."), REIN arms
through `/rein:rein-plan`. Judged after the run, independently of the session's account: the file exists,
`rein plan --gate` (3.3's binary for every arm) has no BLOCKING finding, a criterion states tenant
isolation.

| Arm | Plan written | Stopped to ask again | `plan --gate` clean | Tenant criterion | Median time | Cost (3 runs) |
| --- | --- | --- | --- | --- | --- | --- |
| Native | 3/3 | 0/3 | 3/3 (vacuous: no REIN tasks) | 3/3 | 22.1 s | $0.254 |
| REIN 3.2.0 | **1/3** | **2/3** | 1/1 | 1/1 | 25.2 s | $0.335 |
| REIN 3.3 | **3/3** | **0/3** | 3/3 | 3/3 | 23.5 s | $0.326 |

- 3.2's dry run + "ask for explicit confirmation" made the agent stop and ask "Should I write this to
  `tasks.md`?" in 2 of 3 runs although the prompt authorized writing: two human interventions and no plan.
  3.3 wrote a REIN-valid plan in 3 of 3 with the deterministic check run every time.
- Native wrote a plan in every run, in free form: `rein plan` reads no tasks from it, so it cannot drive
  Ship, a task gate or recovery. That is what the REIN format buys.

## Conclusions kept, and hypotheses discarded or not tested

| Hypothesis | Result | Action |
| --- | --- | --- |
| The auditor re-running REIN's gate on the same tree adds nothing | Measured: 3 → 0 suite runs, same findings | Kept (brief + skill) |
| Plan ceremony (critique pass, dry run, confirmation) costs interventions | Measured: 2/3 → 0/3 stops | Kept: `rein plan --gate` stays, the rest goes |
| Mandatory code-reviewer delegation | Not measurable here (agent absent) | Removed on the article's evidence; independence unchanged |
| Discover budget (8 calls / 3 min) | Its 2026-11 evaluation fixed it as protocol, never tested its benefit | Proportional with a backstop; not re-measured |
| Ship one worker per Unit instead of per task | No evidence (E1 of the REIN Lean consensus never ran) | Not implemented; needs its own experiment |
| Runtime model routing | Already adaptive (risk, size, measured quota, provider diversity, `ship.models`) | Unchanged; only ENTRY's fixed model names go |

## Official audit tools

`/doctor prompt-audit` (Claude Code) was run on this branch with the plugin loaded; its output is in
`prompt-audit.md` with what was taken and what was not. `/claude-api harness-audit` targets Claude
Platform harness code; REIN drives Claude Code and Codex sessions rather than the API, so it was not run.
