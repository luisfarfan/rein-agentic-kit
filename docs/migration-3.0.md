# Moving from 2.5.2 to 3.0

3.0 removes mechanisms that had no user and shrinks the CLI to what REIN decides:
what the project is (`context`), what the plan says (`plan`), whether checks pass
(`gate`), what evidence stands (`review`, `status`), and the delegated drivers.
Nothing is aliased: an old name is an unknown command.

## Commands

| 2.5.2 | 3.0 |
| --- | --- |
| `rein doctor`, `rein detect`, `rein context` | `rein context [root] [--json]` (3.1 reuses the name `rein doctor` for the installation only: version, install method, plugin drift) |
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
  `gate.certifier` are read from the change's base commit, never from the change itself; a change
  that makes any difference to `flow.config.json` needs a review. The plan's `Verification:` lines of
  the base still count when the change edits the plan.
- A change REIN cannot compare against anything is exit 126, never "no change": a repo with no remote
  and several local branches needs `gate.integrationBranch` in the base or `--base <ref>`.
  `--base HEAD` is refused.
- A repo with no remote and one branch has no base REIN can compute, with or without uncommitted
  work: name the commit the work started from once, `rein gate --base <sha>`. REIN records it
  (`refs/rein/start`), judges everything since it, and moves it forward only to a clean commit whose
  `rein status` is 0. 2.5.2 judged such a repo from HEAD. REIN cannot verify the commit that is named:
  what was committed up to it is not judged, and `rein status` says so (`named with --base ... REIN
  cannot verify`) from then on: no later review covers what came before that commit. With a single commit, commit the work
  first and name the first commit.
- A test command that exits 0 must show that tests ran. REIN reads unittest, pytest, jest, vitest,
  mocha, phpunit, rspec, cargo, go and `node --test`; for any other runner declare
  `gate.testEvidence` (a regular expression its summary matches; a first group is the number of
  tests). Without it the check is `not observed` and `rein gate` / `rein status` exit 126. Only the
  runner's whole summary line counts, and a failure the runner reports under a swallowed exit code is
  a failure. What the runner's own line cannot show (go tests that all skip, a `node --test` filter
  that matches nothing) is listed under "Evidence status" in the reference.
- A full `rein gate` in a project with no test command is exit 126, as `rein status` is: lint or a
  build passing does not show the tests pass.
- `plan.path` with `{change}` needs `--change <name>` on `rein gate`, `rein status`, `rein review` and
  `rein plan` (exit 126 without it; `rein gate --tier task` is exempt).
- A task gate runs the whole test command when a changed source file has no test mapped to it, and is
  exit 126 when it has no command to run. `node --test` and `unittest` runs that ran no test are red.
- `rein gate` also runs each task's plain `Verification:` commands (`verify#<n>`), and `rein status`
  requires them.
- pytest is the detected Python test command only when the project declares it; a detected command
  whose program is not installed is `unavailable` (exit 126), not a red check.
- A review is judged from the base REIN computes; `--base` only overrides it. An episode records
  each file's sha256 and git mode and the deletions it approved (schema 3). Re-record old ones.
- `rein done` refuses to remove anything without a recorded, approved audit result.
- A repo that integrates on `develop` while its host's default branch is another must declare
  `gate.integrationBranch`.
- A corrupt ship state file (`$REIN_STATE_DIR/<plan root>-<hash>/ship/<change>.json`) is not renamed for you: `rein ship` refuses until you move
  it aside.

## Driver

`rein ship` and `rein quick` lost the knobs and commands that only managed their own waiting and
retrying. Every old name is an unknown command, flag or (for a config key) a configuration error.

| 2.5.2 | 3.0 |
| --- | --- |
| `quick resend` | none as a command: `rein quick watch` reports a worker that never acknowledged its brief (STALLED, after 2 minutes); close its tab and start the task again. In `rein ship` it is the stall gate's `retry` |
| `quick allow-config` | `--allow-config <path,...>` when the task starts |
| `ship --status` | `rein watch <change> --once` (the run: tasks, questions, delivery state, and each worktree) + `rein status <worktree>` (the evidence on that tree) |
| `ship --stop-wait` | none (no automatic waits) |
| `accept-outside --hook`, `quick done --accept-hook` | none (pre-commit is no longer re-run; commit-msg still is) |
| `ship.launchProfile` | none |
| `ship.stallMinutes` | fixed: 2 minutes after the brief is sent, then 10 after each `wait` |
| `ship.lanesPerRepo`, `ship.hostMaxWorkers`, `REIN_HOST_MAX_WORKERS` | `ship.maxConcurrentWorkers` (one task per repo) |
| `ship.admissionWaitMinutes` | an engine queue timeout is a blocked check the owner answers |

## PROXIMA Engineering

Per-repo changes, tested against PROXIMA Engineering's tooling (the queue, `candidate-handoff.py`,
the execution engine); repos migrate one by one.

- Config: `plan.source: "openspec"` becomes `plan.path: "openspec/changes/{change}/tasks.md"`;
  `gate.integrationReady: [...]` becomes `gate.certifier: {"command": [...], "covers": ["test"]}` plus
  `gate.integrationBranch: "develop"` where the repo integrates on develop with another default branch;
  `gate.affected: "angular"` becomes your own template (`{tests}`, `{files}`) or `full`;
  `ship.riskyPaths` becomes `review.riskyPaths`. `tracker`, `commands.testAffected`,
  `gate.angularIterationMax` and `worktree.enabled`/`prefix` are deleted. All are configuration
  errors now, so a repo that is not migrated stops with exit 126 and a message naming the fix.
- Angular repos (proxima-admin, proxima-hub and proxima-pos declare `gate.affected: "angular"` today):
  2.5.2 followed the TypeScript and component-resource graph, so editing a service also ran the specs
  of the components that import it. 3.0 with nothing declared runs only the sibling spec of a changed
  file (and the whole `test` command for a template, a stylesheet or a file with no spec): a task gate
  no longer reaches transitive dependents. Certification is not weaker (the full run once per
  integrated candidate is the certifier's), but the iteration loop is. Migrate each of these repos with
  `gate.affected: "full"`, or with its own command that reproduces the graph; do not migrate one on
  the default selection. Measured in `experiments/proxima-canary/RESULTS.md`.
- `gate.certifier`, `gate.integrationBranch` and `review.*` are read from the base commit: a
  migration takes effect once it is merged to the integration branch.
- Certifier hook: `rein status` calls `<gate.certifier.command> status <change> --head <sha>` and counts
  a covered check only when the JSON answer says `integrated`/`published` and carries `"head": "<that
  sha>"`. Engineering's branch `rein-3-contract` implements it in the queue and in `candidate-handoff.py`:
  `head` of the answer is the reviewed commit the queue or the pin recorded, never the argument, and
  `integrated` for an asked commit needs the proof of that exact candidate (a recorded CI run, the
  candidate reachable from origin/develop); the 2.5.2 form `status <change>` answers as before. The
  per-repo hook scripts that pass `--head` are in Engineering's `docs/rein-3/hooks/`, not applied to
  any repo yet. Against a hook that ignores `--head`, a covered check reads `certifier: integrated for
  a change by name`, not observed, exit 1.
- On the integrated head, `rein status` stands: the check is certified, and the review the queue
  required stays valid when what entered the base is the reviewed content itself.
- Execution engine: 3.0 sets only `REIN_EXEC_REPORT`, `REIN_EXEC_FRESH`, `REIN_EXEC_QUEUE_TIMEOUT`
  and `REIN_EXEC_RUN_TIMEOUT` (no `PROXIMA_EXEC_*` mirror). The engine must read `REIN_EXEC_*`.
  Later 3.x adds two labels, additive (the four above, exit codes and the report are unchanged):
  `REIN_EXEC_CHANGE` and `REIN_EXEC_TASK`, always set on an admitted command, `""` when unknown
  (docs/reference.md, `gate.execution`). An engine that ignores them keeps working.
- Review episodes are schema 3 (sha256 and git mode per file, deleted files). The queue on
  Engineering's branch `rein-3-contract` accepts schema 1 and 3, by the episode's `schema` value, so
  repos on either version keep flowing; any other schema is refused.
- `rein context --json` has `missingCommands` at the top level (2.5.2 nested it under `config`).
- Rollback: stay on the pinned 2.5.2. Engineering's branch is backward compatible with it; to undo a
  repo, revert its migration commit and re-record reviews with the version you return to.

## Rolling back

3.0 does not read the records 2.5.2 wrote (a ship state with fields it does not know is
unreadable). To go back, stay on or return to the `2.5.2` tag.
