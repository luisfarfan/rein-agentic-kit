# REIN

**English** | [Español](README.es.md)

**From a coding request to a change you can verify.**

REIN gives **Claude Code and Codex** a shared method for inspecting a change,
planning when needed, checking the result, and getting independent review.
Work stays in your current session by default; **Orca** runs delegated workers
when coordination helps.

[![CI](https://github.com/luisfarfan/rein-agentic-kit/actions/workflows/ci.yml/badge.svg)](https://github.com/luisfarfan/rein-agentic-kit/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.9%2B-blue.svg)](pyproject.toml)
[![Runtime dependencies](https://img.shields.io/badge/runtime%20deps-none-success.svg)](pyproject.toml)

[See an example](#one-request-three-different-engineering-decisions) ·
[Try a check](#try-three-controls-without-starting-an-agent) ·
[Get started](#getting-started) · [Reference](docs/reference.md)

```mermaid
flowchart TB
    task["Your task"] --> inspect["Inspect code<br/>and tests"]
    inspect --> native["Current session<br/>default"]
    inspect -->|"delegation helps"| workers["Orca workers<br/>Quick / Ship"]
    native --> verify["Checks + evidence<br/>review when required"]
    workers --> verify
    classDef entry fill:#e0e7ff,stroke:#6366f1,color:#1e1b4b
    classDef local fill:#dcfce7,stroke:#16a34a,color:#14532d
    classDef delegated fill:#fef3c7,stroke:#d97706,color:#78350f
    class task,inspect entry
    class native,verify local
    class workers delegated
```

**Start with the code. Add only the process the change needs.** Discover resolves
questions that could change the solution. Plan organizes requirements and
dependencies. Audit adds an independent reviewer for sensitive changes. Quick
and Ship provide explicit delegation through Orca.

**Minimum Effective Structure.** *Maximize agent autonomy. Minimize imposed
process. Preserve verifiable guarantees.* REIN gives the agent goals, acceptance
criteria and invariants rather than scripted reasoning; a step stays only when it
buys a guarantee or measured value, and the host's own planning, delegation and
context management come first (Native First). What must not depend on judgement
stays deterministic: gates, evidence bound to the tree, independent review of
sensitive changes, worktree isolation and quota brakes. A check that already
passed on the exact tree is reused, not run again. See
[the 3.3 decision](docs/decisions.md#33--minimum-effective-structure).

## What changes in practice

| Problem to solve | What REIN adds | What you can inspect |
| --- | --- | --- |
| A request hides existing behavior or downstream impact | Inspect code, tests, producers, and consumers before choosing a solution | Findings, remaining unknowns, and a scoped change |
| “Done” is hard to define | Tasks with acceptance criteria, dependencies, a repository, and a verification command | A plan with a check for each task |
| A check failed, or never ran | Deterministic gates separate passed checks, failed checks, and setup problems | Exit codes, command output, and gate logs |
| An approval predates the latest edits | Review verdicts are bound to hashes of reviewed files | Approval becomes stale when those files change |
| Delegated work needs coordination | Dependencies, saved run state, bounded retries, and owner decision gates | Recoverable Orca runs and visible pending questions |

## One request, three different engineering decisions

> **“Add EUR support.”**

The same request needs different work depending on the code. In the repository's
[recorded entry-policy evaluation](docs/research/2026-11-01-entry/RESULTS.md), REIN-guided
sessions inspected three development fixtures:

| What inspection found | What the session did | Why it matters |
| --- | --- | --- |
| EUR already worked; configuration disabled it | Changed the configuration and added a persistent regression test | Reused an existing capability |
| Checkout reached a ledger that only stored USD | Kept EUR disabled and added a guard; full support and independent review remained pending | Exposed a monetary invariant before claiming support |
| The actual provider contract was absent | Probed the known boundary and left real EUR support UNKNOWN | Identified the missing evidence needed to proceed |

The report includes the fixture checks and remaining work. The simple native
control also completed its change; these bounded cases demonstrate observed
behavior, without establishing general superiority over an unassisted session.

## Try three controls without starting an agent

From this checkout, with Python 3.9+, run:

```sh
python3 -m unittest -v \
  tests.test_gate_decision.DecideGateTestCase.test_nothing_ran_is_never_green \
  tests.test_gate_decision.DecideGateTestCase.test_uninvocable_test_is_setup_not_red \
  tests.test_gate.TestCheckReview.test_editing_a_reviewed_file_makes_the_approval_stale
```

**Expected: three passing tests.** They demonstrate that an empty gate cannot pass,
a missing test tool is reported as a setup problem, and an edit invalidates an
approval of the previous state. They run in temporary fixtures and require no
model turn or Orca worker.

## How review stays attached to the work

```mermaid
flowchart TB
    reviewed["Independent reviewer<br/>approves a code state"] --> current["Approval is current"]
    current -->|"a reviewed file changes"| stale["Approval is stale"]
    stale -->|"review the new state"| reviewed
    classDef approved fill:#dcfce7,stroke:#16a34a,color:#14532d
    classDef changed fill:#fef3c7,stroke:#d97706,color:#78350f
    class reviewed,current approved
    class stale changed
```

Review is required by the method for changes to security, permissions, money,
persistence, concurrency, or service contracts. A blocking finding needs a
confirmed defect and evidence. The reviewer must be independent of the implementer.
Audits can still miss defects; approval applies to the reviewed state and scope.

## What runs where

| Part | Responsibility |
| --- | --- |
| **Your Claude Code or Codex session** | Inspect the task, reason about impact, select useful skills, and normally implement locally |
| **REIN skills** | Guide investigation, planning, implementation boundaries, review, and delegation |
| **REIN CLI** | Resolve project commands, check plans, run gates, validate evidence freshness, record review state, and coordinate delegated runs |
| **Orca, when delegating** | Run workers and manage their worktrees, terminals, account observations, and decision gates |

Explicit Discover is investigation-only. Plan previews the draft before writing.
Quick delegates a small change when requested. Ship coordinates a plan when
parallel work or recovery justifies it. Answer and Watch surface decisions back
to the initiating session. [Operational details](docs/reference.md).

## Choosing how to run a task

These are options, not phases. A prompt that already carries findings, decisions and
criteria goes straight to a quick check and then implementation.

| Use | When |
| --- | --- |
| **Native** (default) | One session can do the work |
| **Native + delegation** | The main session decides and integrates; native subagents on cheaper models do separable work big enough to repay the coordination (it did not save in [one small, uncontrolled run](docs/research/2026-11-29-native-first/RESULTS.md)) |
| **Discover / Plan** | An open question could change the solution / requirements or dependencies need a checkable plan |
| **Quick** | You want one separate worker for a small change |
| **Ship** | Parallel tasks, several providers, recovery or saved state are worth the coordination |

**Models.** Name the model on every subagent call. In Claude Code, a subagent with no
model in its call or definition and no `CLAUDE_CODE_SUBAGENT_MODEL` runs on the main
session's model. For Quick and Ship, [`ship.models`](docs/reference.md#model-policy)
lists the choices you allow to implement and audit.

**Verification.** The project owns its test policy, certification, integration and
deployment. `flow.config.json` sets the commands. With an eligible
[`gate.certifier`](docs/reference.md#configuration) handoff, Ship runs the
task-tier check and leaves the full one to your pipeline. Without it, the full gate
runs locally. Missing evidence never counts as a pass.

**Long sessions.** Each turn re-reads the session's whole context, and models with a
native 1M window compact at about 967K tokens by default. Start a new session for
unrelated work, or set a lower limit with Claude Code's `/autocompact`.

## Getting started

### 1. Make the skills available to your agent

For Claude Code, install from the marketplace:

```sh
claude plugin marketplace add luisfarfan/rein-agentic-kit
claude plugin install rein@rein-agentic-kit --scope project
```

To update that installation:

```sh
claude plugin marketplace update rein-agentic-kit
claude plugin update rein@rein-agentic-kit
```

You can also load the plugin directly from a local checkout:

```sh
claude --plugin-dir /absolute/path/to/rein/plugins/rein
```

For Codex, this repository exposes the same six skills through
[`.agents/skills`](.agents/skills) and the plugin manifest. To use them in another
project, follow the [local installation and provider guide](docs/native-providers.md).
Both providers share the same core in `plugins/rein`, including the same scope,
verification, and independent-review rules.

### 2. Adopt the project entry guidance

Merge one copy of [`ENTRY.md`](plugins/rein/ENTRY.md) into the project's
`AGENTS.md`, preserving its existing instructions. For Claude, add `@AGENTS.md` to
the neighboring `CLAUDE.md` when needed. Start a fresh session in the correct
checkout or worktree and describe the task normally.

**Installing the plugin exposes the skills; adopting the guidance enables the
shared approach to ordinary tasks.** REIN does not edit those files automatically.
The guidance is an instruction to the agent. Compliance also depends on the
provider and the project's other instructions.

You can invoke a capability directly:

| Skill | Claude Code | Codex |
| --- | --- | --- |
| Investigate | `/rein:rein-discover` | `$rein:rein-discover` |
| Plan | `/rein:rein-plan` | `$rein:rein-plan` |
| Delegate a small change | `/rein:rein-quick` | `$rein:rein-quick` |
| Coordinate a plan and answer its questions | `/rein:rein-ship` | `$rein:rein-ship` |
| Audit | `/rein:rein-audit` | `$rein:rein-audit` |
| Install, update or diagnose REIN itself | `/rein:rein-maintain` | `$rein:rein-maintain` |

Standalone installation may expose names without the prefix. Use the skill picker
to resolve ambiguity.

### 3. Install the CLI and, for delegation, Orca

The CLI requires **Python 3.9 or newer** and has no runtime dependencies. A plugin
cannot put `rein` on a terminal's PATH, so install the CLI with one package manager:

```sh
brew install luisfarfan/tools/rein      # Homebrew (macOS Apple Silicon)
uv tool install rein-agentic-kit        # uv
pipx install rein-agentic-kit           # pipx
```

To install from this checkout in an isolated environment:

```sh
python3 -m venv .venv
.venv/bin/pip install .
.venv/bin/rein context .
```

You can also run the source directly:

```sh
python3 plugins/rein/bin/rein context .
```

Your project's test and build tools are installed separately.

Quick and Ship require **Orca**, its CLI, and repositories registered there.
Ship needs no supervising agent. `rein watch <change> --root <root>` waits without
model turns, and questions stay pending until you answer them. Whether a session
wakes up by itself depends on the host: see [supervision](plugins/rein/SHIP-WATCH.md).
Ship runs inside an Orca terminal; `rein ship <change> --detach` opens that
terminal. Local checks such as `context`, `plan`, and `gate` work without Orca.

## Keeping REIN current

The lifecycle commands print the package manager's own command and never rewrite
REIN's files themselves:

```sh
rein doctor            # version, install method, `rein` on PATH, plugin vs CLI drift (no network)
rein self check        # is a newer release on PyPI? (cached 1 h)
rein self update       # prints e.g. `uv tool upgrade rein-agentic-kit`; --yes runs it
rein self rollback     # the command that returns to the version the last update replaced
```

**The CLI and the plugin update separately.** `rein self update` updates the CLI; the
skills come from the plugin (`claude plugin update rein@rein-agentic-kit`, above).
`rein doctor` warns when their versions differ. `rein self update` refuses (exit 3)
while a `rein ship`, `watch`, `quick` or `gate` is running.

## Configuration and checks

REIN respects this precedence: **`flow.config.json` → project task runner → stack
detection**. It recognizes Python, Node/TypeScript, Rust, and Go, along with
frontend and infrastructure subtypes. Monorepos with multiple candidates require
an explicit subproject selection.

The [example configuration](plugins/rein/flow.config.example.json) and
[operational reference](docs/reference.md#configuration) cover commands,
per-worktree environments, execution limits, and protections.

```sh
rein context .                           # What REIN knows about the project, and how
rein gate .                              # Run checks and decide whether they pass
rein plan --plan tasks.md --gate         # Check a plan mechanically
rein review check                        # Check whether the review is still current
```

`rein gate` returns `0` for a pass, `1` for a failure, and `126` when it cannot
verify the result (a command that cannot run is a setup problem, never a failed test).
See the [command reference](docs/reference.md#cli) for flags and complete workflows.

## Evidence and current limits

The repository includes regression tests, Orca fixtures, and evaluations with
reports and traces. The [entry-policy validation](docs/research/2026-11-01-entry/RESULTS.md)
records bounded cases of native execution and selective investigation in Codex.
The [acceptance matrix](docs/research/2026-11-01-evolution/ACCEPTANCE.md) distinguishes
automated checks from real integrations and retains pending Claude and
cross-provider Quick checks.

A [comparison with native execution](docs/research/2026-11-01-followup/RESULTS.md)
produced the same functional behavior on a small task, with extra process work
when reports and routing were added. The
[planning, audit, and orchestration evaluations](docs/research/2026-10-28-post-sdd/CIERRE-PROVISIONAL-FASE2.md)
inform selective use of those layers. Available evidence does not establish a
general improvement in quality, speed, or savings.

Keep these limits in mind:

- Audits can miss defects. Approval applies to the reviewed state and scope.
- Worktree protections observe watched checkouts through Git. Ignored files and
  changes outside those repositories are outside that detection.
- Ship ends in review. Publishing, opening a PR, merging, and deploying remain
  outside its execution.
- Quota checks depend on usable Orca observations. REIN can resume dispatch when
  valid data arrives, but cannot guarantee that the source refreshes or that
  enough capacity remains to finish a task.

Historical studies are linked from the research documentation.

## Documentation and development

- [Installation, providers, and project adoption](docs/native-providers.md).
- [CLI, configuration, and delegated execution reference](docs/reference.md).
- [Moving from 2.5.2 to 3.0](docs/migration-3.0.md).
- [Shared core structure](plugins/rein/README.md).
- [Project decisions](docs/decisions.md).
- [Evolution and evidence record](docs/research/2026-11-01-evolution/README.md).

Questions or bug reports: [GitHub issues](https://github.com/luisfarfan/rein-agentic-kit/issues).

Run the regression suite from the repository root:

```sh
python3 -m unittest discover -s tests -q
```

[MIT license](LICENSE).
