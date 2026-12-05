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
| `rein done --native` | removed: native work closes with `rein gate`, `rein review record`, `rein status` |

Unchanged: `gate`, `verify`, `review`, `status`, `env`, `quick`, `ship`, `answer`,
`watch`, `done`, `accept-outside`.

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

## Plan format

The task grammar is unchanged. What changed is where a plan lives and what is read
from it:

- A repository is no longer recognised as OpenSpec by its `openspec/changes/` directory. Set `plan.path`.
- `rein plan` no longer reports `source`, `artifacts` or `availableChanges`.
- `rein done` no longer archives the plan or commits to the plan repository.

## Evidence and review

(Filled in with the evidence-core change.)

## Rolling back

3.0 does not read the records 2.5.2 wrote (a ship state with fields it does not know is
unreadable). To go back, stay on or return to the `2.5.2` tag.
