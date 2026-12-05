---
name: rein-plan
description: "Codex: $rein:rein-plan. Plan a change into verifiable tasks (criteria, Repo, dependencies, a runnable verification each), confirmed before anything is written. Never implements. Use for uncertain or multi-requirement work, when asked to plan or break it down, or on /rein:rein-plan."
license: MIT
---

Read [provider setup](PROVIDERS.md) once when using REIN in this session.

# /rein:rein-plan

The **planner** role. **Never implements, never ticks a checkbox.**

Usage: `/rein:rein-plan <change-name> [description]`

## Steps

1. Resolve the project: `rein context .` (`plan.source`, `plan.path`, `config.commands`).
2. Understand the request with bounded searches; if scope, an interface or a trade-off is
   ambiguous, **ask now**.
3. **`Repo:` is the registered Orca name, never a path.** One repo: write to
   `<repo>/openspec/changes/<c>/`. Several: the plan repo its instructions name (else ask).
   One repo per task.
4. Draft: a short header, then tasks.

   ```markdown
   # Change: add-widget

   ## Why
   The problem, and what happens if it is left.

   ## Scope
   - In: the parser and its tests
   - Out: the CLI surface

   ## Decisions
   - D1 Constraints live in tasks.md

   ---
   - [ ] T001 Parse the config file
     - Repo: my-api
     - Unit: U1
     - Depends on: none
     - Paths: src/config/**, tests/config/**
     - Risk: persistence
     - Verification: tests/config/test_parse.py
     - Acceptance:
       - reads flow.config.json when present

   - [ ] T002 Show it in the CLI
     - Repo: my-api
     - Unit: U1
     - Depends on: T001
     - Paths: src/cli/**, tests/cli/**
     - Verification: tests/cli/test_show.py
     - Verification [full]: `make e2e`
     - Acceptance:
       - `show` prints the parsed values
   ```

   Gate config or test setup changes (flow.config.json, runner files, conftest.py) need
   `Gate config: <path>`. Decisions only where a worker could reverse a choice unnoticed.
5. **Critique the draft before it is shown or written.** UNCONDITIONAL: every invocation, never
   behind a flag, never only when the user asks for it.
   a. If `plan.source` is `openspec` and `command -v openspec` finds it, run
      `openspec validate --strict` and report its output VERBATIM, labeled as openspec's own;
      this skill reimplements none of openspec's structural checks. A missing `openspec` binary
      skips this half silently: not a failure.
   b. Save the draft to a scratch file (`mktemp`) and run `rein plan-check --gate <file> --root <plan root>`.
      Exit 1 means a BLOCKING finding; show `IMPORTANT` ones and any `warnings` to the owner.
   c. Critique every task yourself against the two classes no command can decide:
      a criterion no command can check; a criterion that contradicts a stated decision.
      With (b)'s two, a verification that cannot mechanically confirm the criteria it is attached to
      and a dependency that is circular or names a task that does not exist, these are the ONLY
      four BLOCKING classes. Style and wording are SUGGESTIONS, never a stop.
   d. If the critique cannot run (no critique agent is available, it times out, or its response is
      malformed) do NOT skip it silently and do NOT hard-stop: write the plan anyway, naming the
      failure beside it.
   e. Fix BLOCKING findings first; never dry-run or write with one open.
6. **Dry run.** Tasks in dependency order with `Repo:`, verification, review gate, target path.
7. **Ask for explicit confirmation** unless already given. Never write without it.
8. On confirmation, write it to the step 3 location, then re-parse it from the plan's repo:
   `rein tasks <root> --change <c>`; fix any cycle (`unresolvableDeps`).
9. Stop. Recommend native work, or `/rein-ship <change>` (`/rein:rein-ship` namespaced) if
   coordination pays.

## What makes a task good

- **Runnable** `Verification:` lines (all run, in order), or `Human review: true`. Prefer a **test
  target** (a path, optionally `::test_id`) where `testOne` takes files (Python, JS/TS); elsewhere
  (cargo, go) write a backticked command: a bare path is a plan-check finding. A target the task
  will create must lie inside its `Paths` or a dependency's; plan-check blocks one neither on disk
  nor promised; one that runs no test proves nothing.
- `Verification [full]:` only for what a task-tier check cannot show (build, e2e, whole suite):
  `rein status` exits 1 until a gate passed that exact command.
- `Unit:` groups tasks of one repo that share context: one native implementer, one gate after its
  last task (Ship still starts a worker per task). No `Unit`: the repo is one sequential unit.
- `Risk:` (`money`, `persistence`, `permissions`, `concurrency`, `contract`, `irreversible`) on a
  task that touches one: it needs an independent audit.
- A contract others consume: the producer's Verification is a contract test; with the area's
  integration (`gate.areas`) it unblocks the consumers. `Gate: full` is an explicit exception, not
  the way to mark a dependency.
- Criteria name the **guarantee**, not a proxy a fixture can dodge.
- `Human review: true` only for a product decision or content the owner must sign,
  never for technical work the Verification and the audit already check; at most 2 per change.
- `Paths:` are the globs a task writes. Split only for parallelism, repos, risk or recovery.
