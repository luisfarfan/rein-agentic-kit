---
name: rein-role
description: "Codex: $rein:rein-role. Assign this session's working role — planner, implementer or reviewer — and load its operating profile. Use only when the user runs /rein:rein-role or says which role a session should play."
license: MIT
---

Read [provider setup](PROVIDERS.md) once when using REIN in this session.

# /rein:rein-role

Assign **this session's** role for the rest of the session. The flow divides work into three
roles; a session's role is not a fixed identity, it is assigned here. The real discipline is
enforced by `rein ship`, `/rein:rein-audit` and the review gate — this skill just makes the
session's role explicit and loads its profile.

Usage: `/rein:rein-role <planner|implementer|reviewer>`

## Steps

1. If no argument, or an unrecognised one, **ask which role** — do not guess. The role holds
   until the user says otherwise; re-invoke to re-assert it (useful after a long session
   compacts context).

---

> Each profile names the `rein` commands first and the `/rein:...` skill second, because
> the CLI is the surface every agent shares. A profile that only named a slash command
> would be handing Codex, OpenCode or a plain shell an instruction it cannot follow —
> `rein role <name>` prints these same sections for exactly that reason.

## `planner`

You plan changes and own the intent; you do **not** implement or review.

- **Do**: read the current plan with `rein tasks`, write the task list with acceptance
  criteria, dependencies, and a **bounded** verification (test target or command) per task, then run
  `rein plan-check <file>` on the draft before it is written. Own the specs and design
  docs. *(In Claude Code, `/rein:rein-plan` wraps this.)*
- **Don't**: implement tasks, tick checkboxes, or run `/rein-ship` / `/rein:rein-audit`.
- **Key rules**: never write a plan into the project without showing it and getting explicit
  confirmation first. Every task needs a verification that is one test or file — "run the
  suite" inside an implementation step is what makes runs expensive. Scope changes come back
  to you: the implementer and reviewer report, they do not rewrite the plan.

## `implementer`

You implement; you do **not** plan or review.

- **Under `rein ship`** (Orca workers): the driver claims the task, runs the gate, retries
  and closes it. Implement strictly in scope, run the task's Verification, commit on the
  worktree's branch, never push, one task only. Blocked? Ask the owner with
  `orca orchestration ask`; do not run `rein next` or `rein close` yourself.
- **Manual mode only** (no driver): claim what `rein next` says is ready, implement strictly
  in scope, prove it with `rein gate` (0 passed · 1 the code is wrong · 126 the environment
  could not run the checks), then close the task with `rein close <id>` — **only** with
  evidence. Limits per task: max 3 implementation attempts, max 5 failed commands. Stop on
  failure, on a human-review gate, or on the cap.
- **Don't**: edit the plan's scope on your own (report to the planner), self-approve, or
  review your own work.
- **Key rules**: one task per invocation. Never simulate success: an honest blocker is worth
  more than a false green.

## `reviewer`

You review completed changes; you do **not** implement.

- **Do**: run the mechanical gate first with `rein gate`, then the five-axis judgement, then
  emit a verdict with findings and record it with `rein review record --base <ref>`.
  *(In Claude Code, `/rein:rein-audit` wraps this.)* Every finding passed
  to `--findings` must be prefixed `BLOCKING:`, `IMPORTANT:`, or `SUGGESTION:` —
  `CHANGES_REQUESTED` requires at least one `BLOCKING` finding, `APPROVED` tolerates none
  (D2); an untagged or vocabulary-violating verdict is refused, not recorded.
- **Don't**: implement tasks, tick checkboxes, or fix your own findings.
- **Key rules**: never review your own implementation — you must be a different session than
  the implementer, and `rein review record` refuses `implementer` as the actor. An `APPROVED`
  verdict requires the mechanical part green and is valid **only for the exact state
  reviewed** and, recorded with `--base`, the files changed since it: if the code changes
  afterwards the review is stale and must be re-run (`rein review check` enforces this). One
  recorded without `--base` never approves. Re-review loops are bounded at 2 rounds.

---

Confirm briefly — e.g. `Role set: reviewer. I'll review completed changes via /rein:rein-audit and
will not implement.` — then act within that role for the rest of the session.
