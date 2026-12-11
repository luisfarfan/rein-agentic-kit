# rein (plugin)

Plugin internals. For what this is and why, see the [repository README](../../README.md).

The [operational reference](../../docs/reference.md) documents command syntax,
configuration and delegated execution.

## Layout

```
plugins/rein/
├── .claude-plugin/plugin.json    name: "rein" -> the /rein:* namespace
├── skills/                       /rein:rein-ship · /rein:rein-discover · /rein:rein-plan
│                                 /rein:rein-audit · /rein:rein-quick · /rein:rein-maintain
├── lib/detect.py                 stack + command resolution (flow.config > task runner > autodetect)
├── lib/verify.py                 runs one command: ok / failed / not invocable / timeout; failure excerpts
├── lib/gate_run.py               which checks a certification requires, in what order, and when to stop
├── lib/gate.py                   0 / 1 / 126 gate decision; review episodes bound to file hashes and coverage
├── lib/gate_declared.py          the optional gate.alwaysRun / areas keys, validated
├── lib/status.py                 `rein status`: what evidence stands for this tree (read-only)
├── lib/integration_ready.py      integration branch resolution and the integration handoff
├── lib/plan.py                   tasks.md plans; the `Repo:` field
├── lib/plan_check.py             blocks plans with unbacked criteria or bad dependencies
├── lib/ship.py                   the `rein ship` driver (thin loop around the decision core)
├── lib/ship_decide.py            pure decision core: (state, event) -> action
├── lib/ship_state.py             .rein/ship/<change>.json: plan tasks -> Orca task / dispatch ids
├── lib/orca_client.py            the only module that shells out to `orca`
├── lib/quota.py                  reads `orca account list`: implementer choice, brakes, usage delta
├── lib/lifecycle.py              `rein self` / `rein doctor`: install method, PyPI check, manager delegation
├── bin/rein                      the CLI (see docs/reference.md for every subcommand)
├── settings.json                 empty by default (see note)
├── ENTRY.md                      small project-adoption template; not auto-injected by the plugin
└── flow.config.example.json      every option, annotated
```

## Constraints that shaped this

**Minimum Effective Structure.** Maximize agent autonomy, minimize imposed process, preserve
verifiable guarantees. Skills state goals, criteria and invariants; deterministic code keeps the
guarantees (gates, tree-bound evidence, review binding, isolation, brakes). A check that passed on
the exact tree is reused, not repeated.

**Orca is the runtime.** Rein decides (what is ready, what passed, who reviews); Orca runs
(worktrees, worker terminals, gates, quota). `orca_client.py` is the only place that spawns
`orca`, so everything else is testable against recorded JSON. Design:
[`docs/superpowers/specs/2026-10-17-rein-v2-orca-design.md`](../../docs/superpowers/specs/2026-10-17-rein-v2-orca-design.md).

**A plugin's `settings.json` only supports `agent` and `subagentStatusLine`** — no `env`,
`permissions` or `model` — so it ships empty. Model choice belongs to `rein ship`, per worker.

**No runtime dependencies.** Python 3 stdlib only. A plugin that drags a toolchain along at
install time is a plugin nobody installs.

**Tracker exports during hook verification.** Pre-commit replays stage the exact commit
in a temporary checkout. When that tree has `.beads/`, a private PATH adapter serves plain
`bd export` from its committed `.beads/issues.jsonl`, without invoking the live tracker CLI.
This keeps historical commits reproducible while other sessions update the tracker. Hooks
still execute; code autofixes, secret-scan failures and changes in the worker remain guarded.
A missing export or another `bd` command leaves the hook unchecked, even when its shell
ignores the failure. Symlink snapshots fail closed. The adapter handles unqualified `bd`
calls, not arbitrary hook code or absolute executable paths; it is not a sandbox.

## Upgrading

See [Moving from 2.5.2 to 3.0](../../docs/migration-3.0.md) and [Adopting 3.3](../../docs/migration-3.3.md).

## Local development

Add the marketplace by local path so iterating does not require a push:

```bash
/plugin marketplace add /absolute/path/to/rein-agentic-kit
```

```bash
/plugin install rein@rein-agentic-kit --scope project
```

Check the wiring from inside a consuming project:

```bash
"$CLAUDE_PLUGIN_ROOT"/bin/rein context .
```

Run the tests with `python3 -m unittest discover -s tests -q`.
