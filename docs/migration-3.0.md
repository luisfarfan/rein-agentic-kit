# Moving from 2.5.2 to 3.0

3.0 removes mechanisms that had no user and shrinks the CLI to what REIN decides:
what the project is (`context`), what the plan says (`plan`), whether checks pass
(`gate`), what evidence stands (`review`, `status`), and the delegated drivers.
Nothing is aliased: an old name is an unknown command.

## Commands

| 2.5.2 | 3.0 |
| --- | --- |
| `rein doctor`, `rein detect`, `rein context` | `rein context [root] [--json]` |
| `rein tasks` | `rein plan` (`--change <name>` or `--plan <file>`) |
| `rein plan-check <file>` | `rein plan --plan <file> --check` |
| `rein plan-check --gate <file>` | `rein plan --plan <file> --gate` |
| `rein done <change> --push` | `rein done <change>`; push the plan yourself |
| `rein migrate-config` | removed: edit `flow.config.json` by hand |
| `rein role`, `next`, `close`, `gate-log` | removed (the manual-mode loop) |
| `rein route`, `discover-check`, `impact`, `evidence` | removed (the advisory layer) |
| `rein token-report`, `baseline`, `benchmark`, `ledger` | removed: Claude Code and Orca already expose usage |
| `rein serve-probe` | removed (`commands.serve` still feeds the render gate) |
| `rein verify` | `rein gate`: the only runner. "Could these commands be invoked" is no longer a separate question: a command that cannot run is a `SETUP` result (exit 126) of the gate. `rein verify --plan` is gone; `rein plan --check` reads the plan's text and the driver runs each task's Verification |
| `rein done --native` | removed: native work closes with `rein gate`, `rein review record`, `rein status` |

Unchanged: `gate`, `review`, `status`, `env`, `quick`, `ship`, `answer`, `watch`, `done`,
`accept-outside`.

`rein context --json` no longer carries `verifyState`, `schema`, `configPath`, `capabilities`
or `agentFiles`: `verified` comes from the gate's duration history, and the rule files are
the `rule files` line of the text output.

Skills `rein-role` and `rein-answer` are gone (answering is part of `rein-ship`).

## Configuration

| 2.5.2 key | 3.0 |
| --- | --- |
| `plan.source` | removed, and a config that sets it is an error naming what to write: `plan.path`, e.g. `"openspec/changes/{change}/tasks.md"` |
| `plan.path` | the plan file; may contain `{change}`; default `tasks.md`. `--plan <file>` overrides it |
| `plan.repos`, `verify.until` | removed |
| `models`, `limits`, `tracker` (v1 keys) | removed |
| `worktree.enabled`, `worktree.prefix` | removed (`worktree.baseBranch` stays) |
| `gate.cleanup` | removed |
| `gate.outsideWatch` | removed: the checkouts watched are the repos the plan's `Repo:` fields name |
| `gate.affected: "angular"`, `gate.angularIterationMax`, `commands.testAffected` | removed; `"angular"` is a config error: use your own command template (`{tests}` or `{files}`) or `full` |
| `ship.models.escalate` | removed (no escalation to a stronger model after repeated reds) |
| `ship.reviewDir` | removed: review evidence is under `.rein/review/<change>` |
| `ship.trustProbeSeconds`, `ship.gateTimeoutSeconds` | removed: built in (30 s, 900 s) |
| `PROXIMA_EXEC_*` environment mirror | removed |
| `tracker`, `retrieval`, `capabilityScope`, `plan.repos`, `verify.until`, `gate.evidence` | removed: REIN read none of them any more (a plan task's `Repo:` is a sibling directory or a repo Orca registered) |
| `gate.heavy`, `gate.taskTest` | removed: `gate.alwaysRun` or `gate.areas` |
| `gate.execution.runEvidence` | removed with the evidence cache |
| `ship.launchProfile`, `ship.stallMinutes`, `ship.lanesPerRepo`, `ship.hostMaxWorkers`, `ship.admissionWaitMinutes` | removed; see "Driver" below |

Every key REIN reads is in `docs/reference.md` (Configuration). A key that was removed, or that is not
known, is a configuration error that names it and what replaces it: `rein context` prints it and
`gate`, `plan`, `review`, `status`, `env`, `done`, `quick` and `ship` exit 126 without doing anything. A
typo (`review.riskypaths`) is refused the same way, so no policy is switched off in silence.

## Plan format

The task grammar is unchanged. What changed is where a plan lives and what is read
from it:

- A repository is no longer recognised as OpenSpec by its `openspec/changes/` directory. Set `plan.path`.
- `rein plan` no longer reports `source`, `artifacts` or `availableChanges`.
- `rein done` no longer archives the plan or commits to the plan repository.

## Evidence and review

One evidence model: `rein gate` runs everything the certification requires and `rein status`
judges the tree against the same list (reference, "Evidence status").

- `--tier` is `task` or nothing. `--unit-only`, `--no-cache`, `--run-evidence`, the gate result
  cache, `gate.taskTest`, `gate.heavy`, `gate.cacheInputs` and `gate.execution.cache` are gone,
  and an unknown option or `--tier` value is a usage error (exit 2).
- `gate.integrationReady` is now `gate.certifier: {"command": [...], "covers": [...]}`. The old key
  is a configuration error that names the new one.
- `ship.riskyPaths` is now `review.riskyPaths` (the old key is a configuration error); it adds to REIN's built-in risk classes instead of
  replacing them. `review.required`, `review.riskyPaths`, `plan.path`, `gate.integrationBranch` and
  `gate.certifier` are read from the change's base commit, never from the change itself.
- A review is judged from the base REIN computes; `--base` only overrides it. An episode records
  each file's sha256 and git mode and the deletions it approved (schema 3). Re-record old ones.
- `rein done` refuses to remove anything without a recorded, approved audit result.
- A repo that integrates on `develop` while its host's default branch is another must declare
  `gate.integrationBranch`.
- A corrupt `.rein/ship/<change>.json` is not renamed for you: `rein ship` refuses until you move
  it aside.

## Rolling back

3.0 does not read the records 2.5.2 wrote (a ship state with fields it does not know is
unreadable). To go back, stay on or return to the `2.5.2` tag.
