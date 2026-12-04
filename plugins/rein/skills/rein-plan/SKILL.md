---
name: rein-plan
description: "Codex: $rein:rein-plan. Plan a change into verifiable tasks with acceptance criteria, a Repo, dependencies and a runnable verification each — confirmed before anything is written. Never implements. Use for uncertain or multi-requirement work, when asked to plan or break it down, or on /rein:rein-plan."
license: MIT
---

Read [provider setup](PROVIDERS.md) once when using REIN in this session.

# /rein:rein-plan

The **planner** role. Turns a request into a task list that `/rein-ship` can execute without
re-deriving intent. **Never implements, never ticks a checkbox.**

Usage: `/rein:rein-plan <change-name> [description]`

## Steps

1. Resolve the project: `rein context .` — note `plan.source`, `plan.path`, `config.commands`.
2. Understand the request with bounded searches and offset reads. If scope, an interface or a
   trade-off is ambiguous, **ask now**: a wrong assumption is paid for by every worker after it.
3. **`Repo:` is the registered Orca name, never an absolute path.** One repo: write to `<repo>/openspec/changes/<c>/`. Several:
   the plan repo its instructions name (else ask). One repo per task.
4. Draft: a short header, then tasks.

   ```markdown
   # Change: add-widget

   ## Why
   One or two sentences: the problem, and what happens if it is not solved.

   ## Scope
   - In: the parser and its tests
   - Out: the CLI surface

   ## Decisions
   - D1 Constraints live in tasks.md, not a separate file

   ---
   - [ ] T001 Parse the config file
     - Type: implementation
     - Repo: my-api
     - Depends on: none
     - Paths: src/config/**, tests/test_config.py
     - Human review: false
     - Verification: `python3 -m unittest tests.test_config`
     - Acceptance:
       - reads flow.config.json when present
   ```

   Gate config or test setup changes (flow.config.json, runner files, conftest.py) need
   `Gate config: <path>`. `Gate: full` runs every gate slot (build, e2e) for that task. Short header: `Out` and decision titles ride in every
   worker's prompt. Decisions only where a worker could reverse a choice unnoticed.
5. **Critique the draft before it is shown or written.** UNCONDITIONAL: every invocation, never
   behind a flag, never only when the user asks for it.
   a. If `plan.source` is `openspec` and `command -v openspec` finds it, run
      `openspec validate --strict` and report its output VERBATIM, labeled as openspec's own;
      this skill reimplements none of openspec's structural checks. A missing `openspec` binary
      skips this half silently: not a failure.
   b. Save the draft to a scratch file (`mktemp`) and run `rein plan-check --gate <file> --root <plan root>`.
      Exit 1 means a BLOCKING finding; `IMPORTANT` ones are shown beside the plan. Show the owner
      any `warnings` (a temporary plan root loses `.rein/` on reboot; ship refuses it).
   c. Critique every task yourself against the two classes no command can decide:
      - a criterion no command can check
      - a criterion that contradicts a stated decision

      With (b)'s two, these are the ONLY four BLOCKING classes:
      - a verification that cannot mechanically confirm the criteria it is attached to
      - a dependency that is circular or names a task that does not exist

      Style and wording are SUGGESTIONS, never a stop.
   d. If the critique cannot run (no critique agent is available, it times out, or its
      response is malformed) do NOT skip it silently and do NOT hard-stop: write the plan
      anyway, naming the failure beside it.
   e. Report BLOCKING findings and fix them first; never dry-run or write with one open.
6. **Dry run.** Show tasks in dependency order with each `Repo:`, verification and
   human-review gate, and the target path.
7. **Ask for explicit confirmation** unless already given. Never write without it.
8. On confirmation, write it to the step 3 location, then re-parse it from the plan's repo: `rein tasks <root> --change <c>`.
   Report the order; fix any cycle (`unresolvableDeps`).
9. Stop. Recommend native work, or `/rein-ship <change>` (`/rein:rein-ship` when namespaced) if coordination pays.

## What makes a task good

- Every task has a **runnable** `Verification`: a targeted check (one test file or id), or
  `Human review: true`. Check commands against `config.commands`; say which are missing.
  `rein ship` runs only a field that **starts** with a backticked command, not prose; candidate-level
  ones (`gate.fullVerify`, the suite, the build) are deferred to one run per repo.
- Criteria are checkable and name the **guarantee**, not a proxy a fixture can dodge.
- `Human review: true` only for a product decision or content the owner must sign (labels,
  copy, prices, a go/no-go) — never for technical work the Verification and the audit already
  check; at most 2 per change.
- `Paths:` (globs the task writes) lets ship run tasks of one repo with disjoint paths at once
  (`ship.lanesPerRepo`); a task consuming another's contract `Depends on` it.
- A task fits one worker session; `Depends on` is real and drives the order. Each task
  costs an agent start, gate and handoff: split only for parallelism, repos, risk or recovery.
- If the request is too vague for checkable criteria, ask.
