# REIN operational reference

Command syntax, configuration, gates and delegated execution details.
For the project overview and getting started, see the [README](../README.md).
For Claude Code and Codex setup, see [native providers](native-providers.md).

This reference covers the CLI and operating details separately from the project
overview. Historical evaluations are linked from the README.

## CLI

`rein <command> --help` (or `-h`, as the first argument after the command: later it is free text, as in `rein quick fix the -h flag`) prints that command's usage, exits 0 and does nothing else: it never runs a command or writes a gate-log entry. Every command below exists in `rein --help`. The help is the command list, **not** a complete flag reference: some flags are parsed but not shown there, and the syntax below is the one the code accepts.

```bash
rein ship <change> [--root <plan repo>] [--agent <id> [--model <m>]] [--dry-run | --detach] [--allow-temp-root]
                 # drive a plan through Orca workers: dispatch, gate each task, audit.
                 # A task's gate: lint, typecheck, the affected tests and its Verification;
                 # the affected tests come from what that task changed since its first worker was
                 # launched (the change's base when that head is unknown or was rewritten; the gate
                 # log says which and why). The guard and the full gates keep the change's base.
                 # The driver's run of a task's Verification is the acceptance check (workers run
                 # targeted checks while iterating). Every check asked for is run: no result is reused.
                 # each repo's full gate (whole suite) runs once, after its tasks, before the
                 # audit and the re-audit. A red full gate is PASS, FAIL (its failing tests still
                 # fail alone: a GATE<n>-<repo> fix task) or INCONCLUSIVE (you decide).
                 # Gates run in the background: the loop keeps handling workers, gates and
                 # answers meanwhile. taskTimeoutMinutes covers a task's gating too.
                 # Resumes from its state file (outside every checkout; see "Where the drivers keep their state"). --dry-run prints every orca call
                 # and runs nothing. Never pushes, merges or deploys.
                 # --agent alone uses that agent's default model; --model needs --agent.
                 # Exit: 0 shipped and approved by an audit this driver ran · 1 failed tasks, a rejected or
                 #       skipped audit, or one the owner accepted without an approving audit (`owner_accepted`)
                 #       2 usage · 126 preflight or environment (e.g. not in an Orca terminal), or another
                 #       `rein ship` already drives this change (one driver per plan root and change)
                 # --detach opens a new Orca tab "rein ship <change>" that runs the loop and
                 # returns; refuses if that tab is already live. Not combinable with --dry-run.
                 # --allow-temp-root: run with a plan root that a reboot would wipe (see below).
                 # --cancel (alone, with --root): the one way to stop a run for good. It stops the
                 # driver (SIGTERM to the pid that holds the run's lock), the live workers and the
                 # auditor, and records `audit_result: cancelled` -- never an approval. Nothing is
                 # removed; `rein done <change>` then archives the state, closes the tab and keeps
                 # every worktree whose work is not integrated. A worker cannot run it (126).
                 # The driver never writes the plan file: a finished task is `done` in the run's
                 # state (`rein watch <change> --once`), its checkbox is the owner's to tick.
                 # Rings the terminal bell when a gate opens and when the run ends, so Orca
                 # notifies you from a background tab. If Orca restarts mid-run (an update),
                 # it waits up to 10 minutes for Orca and resumes by itself, up to 3 times.
                 # A gate the project's execution engine did not admit (gate.execution queue
                 # timeout) is not judged: it opens a question with the diagnostic (retry | skip).
rein answer [<change>] ["<text>"] [--gate <id>] [--root <plan repo>]
                 # No text: list the owner gates a running ship is waiting on (question,
                 # options). With text: resolve one (option gates take one of their options,
                 # case-insensitive). Never touches the ship state; the driver picks it up. From inside
                 # another Orca terminal (which Orca fences) the answer is queued next to the run's
                 # state and the driver applies it within ~15 s.
                 # Exit: 0 ok (listing with nothing pending prints `no questions pending` and is still 0) ·
                 # 1 Orca error, or text given with no question pending · 2 usage (ambiguous or invalid) ·
                 # 126 refused: answering is the owner's, never a worker's or an auditor's of that run
                 # (see "What the drivers do not protect against")
                 # A listing also prints `status:` lines for automatic capacity waits: not questions.
rein watch <change> [--root <plan repo>] [--once | --timeout <seconds>] [--skip <id,id>]
                 # block until the run needs you: prints PENDING <gate> for every open gate
                 # on its first poll, then QUESTION <gate> (full text, options) for new ones,
                 # FINISHED (audit result, task statuses, delivery per repo and the worktree to run
                 # `rein status` on) or STOPPED (driver not running), then exits 0. A question with no
                 # driver alive says so, with the command that resumes it. `--once` with nothing pending
                 # prints RUNNING (phase, tasks, the same per-repo lines) and exits 1; when the driver recorded
                 # its pid and is gone it prints STOPPED and exits 0 instead. A watcher started after the
                 # driver died says STOPPED within two polls (a driver never seen and with no recorded pid
                 # gets a two-minute startup grace). Untimed, the whole wait costs no model turn. Whether its exit
                 # resumes an agent is the host's contract (SHIP-WATCH.md). Nothing is hidden across restarts.
                 # --timeout (0 < seconds <= 300): WAITING/exit 0 after that polling window,
                 # followed by a `status:` line per automatic capacity wait (nothing to answer).
                 # For hosts that cannot hold a long command: never loop on it.
                 # An in-flight Orca/process probe retains its existing subprocess timeout.
                 # An unresolved driver-liveness grace finishes before WAITING, even beyond
                 # the window; restarting windows must not postpone STOPPED indefinitely.
                 # Questions/completion take precedence over WAITING, including at the deadline.
                 # --skip hides deferred gate ids (FINISHED/STOPPED/new gates still wake it).
                 # --once polls once: exit 1 if nothing pending · 0 with STOPPED when the recorded
                 # driver is gone · 126 Orca cannot be asked · 2 usage
rein accept-outside [--root <plan repo>] (--path <abs path> | --commit <sha>)...
                 # ship: record, in the plan repo's state folder, that a change in a watched
                 # checkout is another session's work, so no task of that plan is held for it.
                 # Verified when each task is judged, and logged (see "Writes outside the worktree")
rein done <change> [--root <plan repo>] [--dry-run] [--yes]
                 # close a finished change: remove its Orca worktrees, close the "rein ship" tab,
                 # archive the ship state. Removes NOTHING if any
                 # worktree is dirty, a main checkout, or has commits (HEAD or its branch) not in
                 # origin/<base>. Gitignored files that would be lost are listed and need --yes,
                 # except gate.regenerable ones.
                 # The archived state gains `integrated` {repo: sha}: the commit of origin/<base>'s
                 # first-parent history that brought each worktree in (the merge commit, also through
                 # another branch, or HEAD when fast-forwarded). A repo whose landing commit cannot be
                 # named exactly (a squash, a rebase, nothing beyond its change_bases start, no start
                 # recorded, a worktree already gone) is left out, never guessed.
                 # Ship phase=done is execution completion; explicit unapproved/rejected/skipped
                 # audits block closure.
                 # Exit: 0 closed · 1 blockers · 2 usage · 126 Orca error, or run by a worker of that change
rein quick "<sentence>" [--repo <name>] [--base <branch>] [--here [--dirty-ok]] [--agent <id> [--model <m>]] [--linear <id>] [--allow-config <path,...>]
                 # hand a small change to a cheap agent chosen by quota, in a tab you talk to.
                 # Default: its own worktree off the integration branch (gate.integrationBranch, else the
                 # remote's default branch; refuses when that is ambiguous; --base names one). Prefers origin/<base> after a fetch; if the fetch fails it
                 # uses the stored origin/<base>, or the local branch when there is none, and says so.
                 # --here uses the checkout you are in, on its current branch (--dirty-ok if it has
                 # uncommitted work). --allow-config: the gate config this task may change.
                 # Never pushes or merges. Exit: 0 started · 1 failed · 2 usage · 126 environment
rein quick ask "<question>" [--replaces q1]
                 # run by that agent when it needs the owner: the question goes to the task's record;
                 # it then waits. Start the question with its class, `operational:` · `scope:` ·
                 # `product:` (see "The project brief and worker questions"). --replaces closes its own earlier open question (it must exist and
                 # be open here, else exit 2 and nothing is recorded)
rein quick answer [<path or quick-<slug>>] "<text>" [--id q1]
                 # record the owner's answer and type it into the agent's terminal.
                 # Exit: 0 sent · 1 no open question · 2 usage · 126 recorded, not sent
rein quick resolve [<path or quick-<slug>>] --id q1
                 # close a question WITHOUT telling the agent (answered in its own terminal)
rein quick watch [<path or quick-<slug>>] [--once]
                 # block until a quick task needs the owner: a QUESTION, a REPORT, or STALLED
                 # (no sign of work 2 minutes after its brief, then every 10); prints it, exit 0. --once exits 1
                 # when nothing is pending and lists what was told and is still open as STILL OPEN
rein quick report "<text or file>"
                 # run by that agent when it finishes: its report, kept in the task's record
                 # (and quick-report.md next to it); `rein quick watch` prints it (REPORT)
rein quick done [<path or quick-<slug>>] [--accept-outside] [--accept-path <abs path>]... [--accept-commit <sha>]...
                 # run by the ORCHESTRATOR on "listo", from outside the agent's worktree (with no
                 # argument: the checkout it is run in, for a --here task). The agent's terminal and
                 # its worktree are refused (exit 126). Runs every check the certification requires
                 # (the list `rein gate` runs: lint, typecheck, build, the full test, gate.alwaysRun,
                 # matched gate.areas), stopping at the first failure, with gate.env, and logs it as that
                 # gate's evidence: after a green `done`, `rein status <workspace>` stands for that tree
                 # (a check passed on that exact tree is reused), unless the base REIN computes asks for
                 # more than the task's own start did (a Quick started from a branch): status names what is
                 # missing. A risky path then gets an audit.
                 # Never commits or pushes.
                 # --accept-outside: the owner has checked uncertain activity in another checkout.
                 # --accept-path / --accept-commit (repeatable): the owner's registered exit for a REAL
                 # change in a watched checkout that is another session's.
                 # Exit: 0 green · 1 red or unresolved outside activity · 2 no quick task here ·
                 #       126 setup (not a verdict)
rein quick close [<workspace path or quick-<slug> name>] [--dry-run] [--yes]
                 # remove the worktrees of finished quick tasks (all when no argument) and their
                 # records, only if clean and integrated into origin/<base>; blocked ones are kept
                 # and listed. A --here task only loses its record. Run it from outside the worktree.
                 # Closing a quick that never had a green `rein quick done` cancels it: it says so, and
                 # what the record was is kept as `quick.closed.json` (`state: cancelled | closed`) in
                 # its state folder.
                 # Exit: 0 · 1 blockers · 126 Orca
rein context [root] [--json] [--change <name>]
                 # 🩺 start here: what REIN knows about the project, and how it knows it. Text: the plugin wiring,
                 # stack, the commands (config > task runner > autodetect), the plan, the agent rule files
                 # (AGENTS.md, CLAUDE.md, .claude/rules/ ... with the ones that exist only in this checkout flagged)
                 # and the project's boundary. Each fact is in one of five states: `detected` (inferred from
                 # files), `declared` (flow.config.json), `verified` (REIN ran it green on this machine: the
                 # history `verified` reports), `unknown` (could not be determined; the consequence is said) or
                 # `unavailable` (determined absent). The facts: each command slot, `ci`, `hooks`, `certifier`
                 # (gate.certifier), `integrationBranch`, `testSelector` (gate.affected).
                 # --json: everything it resolves as JSON (`commands`, `commandSources`, `boundary`,
                 # `integrationBranch` {name, source: config | remote-default | current | undeclared | unresolved}, `verified`
                 # per slot, `unknown` {what, consequence}, `states`), plus `plan` (its summary) and `rein`
                 # ({version, pluginRoot}). Read-only: nothing is run.
rein gate        # ✅ did they PASS — 0 green · 1 the code is wrong · 126 the environment could not run them
                 # runs every check the certification requires (`gate_run.requirements`), cheap first, the
                 # first one that does not pass stops it and the rest report `skipped`: lint, typecheck,
                 # build, test, testIntegration (never testOne or custom slots), every `gate.alwaysRun`,
                 # every `gate.areas` entry a file changed since the base matches (all of them when the
                 # changes are not known), and every `Verification [full]:` command of this repo's tasks.
                 # `rein status` judges against the same list. A check the declared `gate.certifier`
                 # covers is not run here; when it covers every check, nothing runs, `rein gate` says so and
                 # exits 0 (it certifies nothing locally: `rein status` asks the certifier). A base REIN
                 # cannot compute in a git checkout (`--base` naming no commit, a `gate.integrationBranch` that
                 # exists nowhere or that only the change declares) is exit 126, as in `rein status`; the
                 # task tier, which certifies nothing, still runs its checks. Nothing is replayed: every run runs. Each slot's timeout is 2x its
                 # slowest recent pass (2-30 min); before it ever passed, --timeout or 900 s.
                 # --tier task --base <ref>: the only other tier: lint, typecheck, only the tests the change
                 # since <ref> reaches (see gate.affected), alwaysRun and the matched areas. A partial run:
                 # it never stands for the repo (`rein status` still requires the rest). Any other --tier is
                 # a usage error (exit 2), and so is any unknown option.
                 # --only a,b runs a subset by check id (`test`, `alwaysRun#1`) or group; a subset never
                 # clears a check it did not run.
                 # The tree is identified after gate.prepare and again after the last check; a check that
                 # edits or generates a file, or an edit by anything else during the run, makes the run
                 # evidence for neither tree: exit 1, naming the files (`treeChanged`).
                 # A test check that exits 0 with no output, or whose recognised runner ran no test, is red.
                 # No render demand with --no-render (a driver with no browser) or at --tier task, unless
                 # --keep-policy keeps it. --require-review also demands a current APPROVED review (--change).
                 # rein gate [root] [--only id,id] [--timeout <seconds>] [--json] [--no-render]
                 #           [--repo <name>] [--env-root <plan repo>] [--change <name>] [--base <ref>]
                 #           [--task <id>]  (labels the run for gate.execution: REIN_EXEC_TASK; selects nothing)
                 #           [--render <evidence.json>] [--browser-tools <t1,t2>] [--url <dev-server url>]
                 # A malformed gate.alwaysRun / gate.areas / gate.certifier / gate.testEvidence, or a value of
                 # the wrong type anywhere in flow.config.json, is exit 126 naming the key (in every command
                 # that reads the file: context prints it and exits 0); nothing runs
rein env [root]  # `export` lines of the worktree's gate.env with its placeholders filled:
                 # `eval "$(rein env)"` gives a shell the env Rein's gates use there
                 # [--repo <name>] [--env-root <plan repo>]
rein plan [root] [--change <name> | --plan <file>] [--check] [--gate] [--root <plan repo>] [--tasks T001,T002]
                 # the plan, parsed, as JSON: `--plan <file>`, else `plan.path` (flow.config.json; `{change}` is
                 # filled from `--change`), else `<root>/tasks.md`.
                 # --check: mechanical findings on that plan's own text, as JSON (a draft works: --plan <scratch>).
                 # Exits 0 whatever it finds (it runs inside the planning skill; 126 only when `plan.path`
                 # holds {change} and neither --change nor --plan says which); `--gate` implies --check and exits 1 on a
                 # BLOCKING finding (126 when the file cannot be read), which is how `rein ship` refuses a bad
                 # plan. `--tasks` scopes it: a finding pinned to a task nobody will execute cannot stop the
                 # run, one with no task id is plan-level and always counts. A task's Verification is looked up
                 # in its Repo: the plan root (--root, else the plan file's checkout), the plan root's sibling
                 # directory of that name, or else the repo registered in Orca
rein review      # record / check a verdict bound to a code state (record|check); record refuses
                 # a BLOCKING that is not confirmed (file:line, expected, observed,
                 # evidence, breaks): a suspicion is IMPORTANT; a red gate is no finding.
                 # `record --base <ref>` binds the verdict to the files that changed since <ref>
                 # (see "Review coverage"); `check [--base <current base>]`: exit 0 current, 1 not,
                 # 126 when the files that need review cannot be determined
rein status [root...] [--change <name>] [--base <ref>] [--json]
                 # what evidence stands for the tree as it is now. Read-only: it runs nothing and writes
                 # nothing (see "Evidence status"). Exit 0 it stands, 1 something is missing, stale or not
                 # observed, 126 it cannot be determined. Several roots are judged together, the weakest
                 # wins; a plan that names a repo no root was given for exits 1 naming it.
rein self check [--json] [--refresh]
                 # is a newer release on PyPI, and how is this REIN installed. One request to
                 # https://pypi.org/pypi/rein-agentic-kit/json (3 s timeout), cached 1 h in
                 # <state home>/self/self-check.json; --refresh asks again. --json: schema
                 # rein.self-check.v1 {schema, tool, installed, latest, update_available, method,
                 # update_command, checked_at, cached, path}. Method, from the real path of the running code:
                 # homebrew (a Cellar), uv (~/.local/share/uv/tools or $UV_TOOL_DIR), pipx
                 # (~/.local/pipx/venvs or $PIPX_HOME), editable (a source checkout, run directly or
                 # `pip install -e`), plugin (the Claude plugin's copy) or unknown.
                 # Exit 0 checked (an update available is still 0) · 2 offline, PyPI unreadable or usage
rein self update [--version X] [--dry-run] [--yes]
                 # delegates to the installer: `uv tool upgrade rein-agentic-kit`, `pipx upgrade
                 # rein-agentic-kit`, `brew upgrade luisfarfan/tools/rein` (--version X: `uv tool install
                 # --force rein-agentic-kit==X` / `pipx install --force ...`; Homebrew cannot, exit 2).
                 # Prints the command; --yes runs it (never with --dry-run) and, when it exits 0, records
                 # {previous, current, at, method} in <state home>/self/history.json. REIN never writes its
                 # own installed files. editable / plugin / unknown: prints how to update them (git pull,
                 # `claude plugin update`, pip) and runs nothing.
                 # Refused while REIN is in use: a held `ship/<change>.lock` or another running
                 # `rein ship|watch|gate|quick|done` process (--dry-run still prints).
                 # Exit: the manager's · 0 up to date or only printed · 2 nothing to delegate to / usage ·
                 # 3 refused: a REIN run is active
rein self rollback [--dry-run] [--yes]
                 # the installer's command for the version the last `self update --yes` replaced
                 # (`uv tool install --force rein-agentic-kit==<previous>`); --yes runs it. Homebrew keeps
                 # no older version: prints `brew uninstall rein && uv tool install rein-agentic-kit==<previous>`.
                 # Exit 0 · 1 no previous version recorded · 3 refused: a REIN run is active · the manager's
rein doctor [--json] [--online]
                 # the installation, not the project (`rein context` is the project): version, Python,
                 # install method and path, the `rein` first on PATH (another installation is a warning),
                 # a uv install from a local directory, and each `rein@*` entry of Claude's
                 # ~/.claude/plugins/installed_plugins.json (read-only) whose version differs from the CLI's.
                 # No network unless --online (adds `self check`). --json: schema rein.doctor.v1.
                 # Exit 0 · 1 a check failed (warnings do not fail) · 2 usage
```

> **The rule that separates them:** if it's a *parse*, a script does it. If it's a *judgement*,
> an agent does it. Deterministic checks complement the agent's judgement.

---

## Configuration

Everything is optional. Drop a `flow.config.json` at your project root (or at the plan root; see "What the plan root passes on" below); what you omit is autodetected, and this
file always wins. [`plugins/rein/flow.config.example.json`](../plugins/rein/flow.config.example.json) annotates most keys
(not `commands.testIntegration`).

**Precedence:** `flow.config.json` › task runner (`justfile` / `Makefile` / `Taskfile` / `mise`) ›
autodetection. A project that already declares how it is built is never second-guessed.

| Key | Default | What it does |
|---|---|---|
| `stack`, `subtypes` | detected | Force the stack (`python`, `node`, …) and its subtypes (frontend frameworks) |
| `subproject` | `""` | Monorepo only: the sub-project every command resolves in. Set it for a monorepo with several candidates (Rein reports them and does not pick); with exactly one sub-project it is resolved for you |
| `commands.test` · `testOne` · `lint` · `typecheck` · `build` | detected | The gate slots. `testOne` takes `{target}` (a test file or id) |
| `commands.testIntegration` | unset | Integration/e2e suite: runs last, and is required like every other slot (the task tier leaves it out; nothing else does) |
| `commands.serve` | `""` | How to start the dev server for rendered verification (always wins over the `package.json` lookup) |
| `plan.path` | `""` | The plan file; may contain `{change}`. Default `<root>/tasks.md`. `--plan <file>` overrides it |
| `worktree.baseBranch` | unset | The integration branch of last resort: used only when the remote's default branch, the config's `gate.integrationBranch` and the checked-out branch cannot say (see "Provider selection and capacity") |
| `verify.mode` | `auto` | `auto` picks `rendered` for frontend subtypes, `plan-only` for infra without a test command, else `unit`. Asking for *less* than detected is ignored: the detected mode applies |
| `verify.url` | detected | Dev-server URL for rendered checks (e.g. an app under a subpath) |
| `ship.claudeWeeklyThreshold` | `60` | Claude weekly usage % above which implementation goes to Codex |
| `ship.brakePercent` | `90` | Session or weekly usage % at which a provider is braked in ship and quick; number from 1 to 100. At `100`, usage below 100% is allowed |
| `ship.maxConcurrentWorkers` | `3` | Live workers at once, in this run (one task per repo worktree at a time); the quota brakes bound every start too |
| `ship.maxRetries` | `2` | Fresh workers a red task gets before the owner is asked (`retry_exhausted`). A worker that fails exactly as the one before it (same failure once ids, shas, timings and temp paths are set aside) asks at once: another worker would meet it again, e.g. the guard's "wrote outside its worktree" about a commit in another checkout. The question says what a worker cannot do (`rein accept-outside` …); the text a retry is given has no colour codes |
| `ship.maxAuditRounds` | `2` | Audit + fix rounds. When it runs out with blocking findings the gate offers `fix` (one more round), `accept` or `reject` |
| `ship.taskTimeoutMinutes` | `45` | Wall time per task (its gating included) before a `timeout` gate opens |
| `ship.largeChangeFiles` | `25` | A ship change touching more files than this gets an Opus audit |
| `review.riskyPaths` | `[]` | Globs ADDED to REIN's built-in risk path classes (see "Risk"): a changed file matching one is risky. They route the audit to Opus and make `rein quick done` run the full suite and an audit; an empty list removes nothing |
| `ship.auditExclude` | `[]` | Provider ids (`claude`, `codex`, `antigravity`) never picked to audit a ship change, for a project that allows only some providers. Excluding `claude` also rules out Opus. Without it the audit prefers a provider that did not implement; with `["codex", "antigravity"]` Claude/Sonnet audits even Claude's own work. Ids are case-insensitive; an entry that names no provider (`claude-code`) excludes nothing and the driver warns about it. It adds to the reviewers Orca refused in this run, and unlike those a `retry` never clears it. When every provider is excluded, a `setup` gate asks the owner (`retry` · `skip`); a `retry` of an audit gate reads `ship.auditExclude` from flow.config.json again. An auditor Orca swaps for an excluded provider is stopped, its verdict never read, and the same gate opens. A value that is not a list of strings is a configuration error |
| `ship.models` | `{}` | Authorized `"agent/model"` choices per responsibility, in order of preference: `ship.models.implement`, `ship.models.audit`, `ship.models.auditRisky` (see "Model policy") |
| `ship.requireReportedModel` | `false` | Refuse a launch whose model Orca does not report, or is not an authorized one (see "Model policy") |
| `gate.env` | `{}` | Per-worktree environment (below) |
| `gate.execution` | unset | Optional host admission runner for selected commands (below): `gate.execution.runner` (argument list), `gate.execution.slots` (`{slot: profile}`), `gate.execution.queueTimeoutSeconds` |
| `gate.certifier` · `gate.integrationBranch` | unset · the remote's default branch; with no remote, the repo's only local branch (several local branches is `undeclared`, a remote without a default is `unresolved`: declare it or pass `--base`) | `certifier: {"command": [<prefix words>], "covers": [<check>...]}` (`gate.certifier.command`, `gate.certifier.covers`): the project's own certification (see "Integration handoff"). `covers` names the checks it certifies instead of this machine, and at least one is required (a certifier that covers nothing certifies nothing): a slot (`lint`, `typecheck`, `build`, `test`, `testIntegration`), a group (`alwaysRun`, `areas`, `full`, `verify`) or one id (`alwaysRun#1`, `full#2`, `verify#3`, `areas:<glob>#1`). A name that can never select a check is a configuration error. A covered check is not run or owed here; `rein status` asks `<command> status <change> --head <sha of HEAD>` and counts the answer only when it says `integrated`/`published` AND echoes that same commit in its JSON field `head` (the full 40-character sha: an abbreviation is not accepted and the message says so); pending, queued, unknown, unreachable, an answer with no `head` or another one, or a working tree with uncommitted changes is `certifier: <state>`, not observed, exit 1. Checks not listed stay local. Declare `integrationBranch` when the project integrates somewhere other than the host's default: with `origin/develop` present and a different default, Rein refuses to guess and says so |
| `review.required` | `risk` | `risk`, `always` or `never`: whether `rein status` demands a review. `risk`: when the plan declares `Risk` on any task, or any file changed since the base (or a plan `Paths:` glob) falls in a risk class (see "Risk"); with no plan read, the changed paths alone decide. `always`: every change. `never`: none, but a review that exists must be current. Read from `flow.config.json` at the BASE of the change, like `review.riskyPaths`, `plan.path`, `gate.integrationBranch` and `gate.certifier`: a change that makes any difference to `flow.config.json` needs a review whatever the new value says (only a `never` already in the base waives it). Any other value is a configuration error (`rein status` exits 126, `rein context` shows `CONFIG ERROR`) |
| `gate.fullVerify` | unset | The repo's full verify command(s): a Verification that is one of them is candidate-level: deferred to one run per repo (see "Deferred verification") |
| `gate.alwaysRun` | unset | Command or list of commands (invariant tests) that `rein gate` runs and `rein status` requires every time, as `alwaysRun#1`, `alwaysRun#2`... A red one is a red gate, named by that id. A command the gate already runs is not run twice |
| `gate.testEvidence` | unset | A regular expression (searched line by line) that the output of the project's test command matches when tests ran, for a runner REIN does not recognise (see "Tests" under `rein status`). A first group, when the expression has one, is the number of tests and must be greater than zero: `"suite finished: (\\d+) specs executed"`. Without it, exit 0 from an unrecognised runner is `not observed` (exit 126), never a pass. An expression that does not compile, or that matches empty output, is a configuration error (exit 126) |
| `gate.areas` | unset | Object `{path glob: command or list of commands}`. The commands of every area a changed file (base..working tree) matches run, and are required, as `areas:<glob>#<n>`; with the changed files unknown every area is. The glob is a plan's `Paths:` glob |
| `gate.affected` · `gate.affectedMax` | detected · `40` | Which tests a task's gate runs (below) |
| `gate.prepare` | unset | Command run in the worktree before the first check of a gate (`rein gate`, ship's task and repo gates, `rein quick done`): e.g. generated API clients before typecheck. `{worktree}`, `{repo}`, `{path}`. Its failure is a setup problem (exit 126), not a red gate |
| `gate.regenerable` | `[]` | Gitignored files a worktree's setup regenerates (repo-relative globs, trailing `/` for a folder): `rein done` / `rein quick close` do not count them as lost and need no `--yes` for them |
| `gate.protected` | `[]` | Globs a task may not change unless its own text names them. `flow.config.json` and the config of every task runner a gate command uses are always protected (see "Guardrails"). A plan root's globs apply to every repo of the change |
| `gate.outsideIgnore` | `[]` | Writes outside the worktree (below) |

**Unknown and removed keys.** The table above is every key REIN reads (`commands.<slot>`, `gate.env.<VAR>`,
`gate.areas.<glob>`, `gate.affected.<language>` and `gate.execution.slots.<slot>` take the names the project
chooses; a key that begins with `$` is a comment). Any other key is a configuration error, so a typo such as
`review.riskypaths` cannot switch a policy off in silence; so is a key 2.x had and 3.0 does not read (for
example `ship.riskyPaths`, now `review.riskyPaths`) and the value `"angular"` of `gate.affected`. The error names
the key and what to write instead. `rein context` shows each as `CONFIG ERROR`; `rein gate`, `plan`, `review`,
`status`, `env`, `done`, `quick` and `ship` print it and exit 126 without doing anything. `docs/migration-3.0.md`
lists the removed keys.

The numeric `ship.*` settings have their type and bounds in one place (`lib/config_keys.py`):
`maxConcurrentWorkers` an integer 1..16; `maxRetries` and `maxAuditRounds` integers 0..10; `largeChangeFiles` an
integer 0..100000; `taskTimeoutMinutes` a number 1..1440; `claudeWeeklyThreshold` a number 0..100; `brakePercent`
a number 1..100; `requireReportedModel` `true` or `false`. A value of another type or outside its bounds is a
configuration error like an unknown key: every command that reads the file exits 126 naming it, and nothing is
launched. There is no silent default.

**The type of every value.** Each key has the JSON type the table above says: a string (`stack`, `subproject`,
`plan.path`, `worktree.baseBranch`, `verify.mode`, `verify.url`, `gate.prepare`, `gate.integrationBranch`, each
`commands.<slot>`, each `gate.affected.<language>`, each `gate.execution.slots.<slot>`), a list of strings
(`subtypes`, `gate.protected`, `gate.outsideIgnore`, `gate.regenerable`, `gate.execution.runner`,
`ship.auditExclude`, each `ship.models.<responsibility>`), a command or a list of commands (`gate.fullVerify`,
`gate.alwaysRun`), a string or a number (each `gate.env.<VAR>`), an integer (`gate.affectedMax`), a number
(`gate.execution.queueTimeoutSeconds`), or an object (every block, `gate.env`, `gate.areas`...; `gate.affected`
may also be one string). The root of the file is an object. A value of another type, `null` included, is a
configuration error that names the key and the shape it expects, never a traceback, and every command that
reads the file refuses with it (exit 126; `rein context` prints `CONFIG ERROR` and exits 0). The same goes for a
malformed `gate.alwaysRun`, `gate.areas`, `gate.testEvidence`, `gate.certifier` or `review.*` value: it is
folded into the same list, so no command exits 0 or 1 where another exits 126. `lib/config_keys.py` holds
the table (`SHAPES`, `ENTRY_SHAPES`).

**What the plan root passes on.** In a ship run the `ship` block is read from the plan root. Of the `gate`
block, a repo being judged also takes from the plan root: `gate.env` (the repo's own value wins),
`gate.regenerable`, `gate.outsideIgnore`
and `gate.protected` (the root's globs are *added* to the repo's own, since
protection is policy). Declare `commands.*`, `gate.prepare`, `gate.affected`,
`gate.affectedMax` and `gate.execution` in the
repository's own `flow.config.json`.

### Plan roots in a temporary directory

A plan root under `/tmp`, `/private/tmp`, `/var/folders` or `$TMPDIR` is deleted on reboot, with the plan
and the path its run is keyed by. `rein ship` refuses such a
root unless you pass `--allow-temp-root`; `rein quick` (from a temp checkout) and
`rein plan --check --root` warn.

### Where the drivers keep their state

Everything `rein ship` and `rein quick` decide from is kept outside every checkout, under
`$REIN_STATE_DIR` (default `~/.claude/rein/state`), in one folder per checkout named
`<folder name>-<hash of its real path>`:

- a plan root: `ship/<change>.json` (the run), `ship/<change>.lock` (held by the running driver: a second
  `rein ship <change>` on the same plan root exits 126 naming that pid; the lock dies with its process), `ship/<change>.answers/` (queued owner answers),
  `ship/<change>.gates.jsonl` (the driver's gate log), `ship/archive/` (closed runs) and
  `outside-accept.json` (`rein accept-outside`);
- a quick workspace: `quick.json` (the record: base commit, questions, the audit the driver ran) and
  `quick-report.md`.

**Who approved.** `audit_result` is `approved` only when an audit round this driver launched recorded
`APPROVED` and the core's rule (`rein review check`, `gate.check_review`: the same one `rein status`
uses) says that review is current for the tree. The driver gives each round a reviewer id of its own,
written only in that round's brief and in the driver's state: a review episode that was already there, or
recorded under any other name (the implementer's, for one), is not the round's verdict. What the driver
read is kept in its state (`audit_observed` in a ship run, `audit` in a quick record: the auditor's
dispatch, reviewer id, verdict, episode and `reviewed_state_hash`). The owner's `accept` on an audit gate
is stored as `owner_accepted` and every summary words it "accepted by the owner without an approving
audit": the run ends with exit 1, its delivery stays `implemented`, nothing is handed to an integration
queue, and `rein done` closes it saying so.

**The owner's commands refuse a worker.** `rein answer <text>`, `rein done`, `rein accept-outside` and
`rein quick done` exit 126 and do nothing when the caller is a worker or an auditor of that run: the
command carries `REIN_WORKER` (every REIN command an auditor's or a quick agent's brief names is written
`REIN_WORKER=<task> <python> <abs>/bin/rein ...`), its Orca terminal is one Orca places in a worker
worktree of the run (or is the quick agent's recorded terminal), or it is run from inside such a
worktree. `rein answer` from a terminal Orca fences without naming it, or when Orca cannot list the
terminals, is refused too rather than queued. Listing gates (`rein answer` with no text) stays open.

### What the drivers do not protect against

Workers run as the same OS user as the driver, in the same home: none of this is a sandbox. A worker
that sets out to forge can still write the driver's state folder directly (the run's JSON, a queued
answer, a quick record), drop `REIN_WORKER`, leave its worktree and unset `ORCA_TERMINAL_HANDLE`, call
`orca orchestration gate-resolve` itself, or read its auditor's reviewer id from Orca's task list and
record a verdict under it. Orca cannot put a variable into the terminals it opens, so `REIN_WORKER`
travels in the commands a brief gives, not in the worker's environment. What the drivers do give: no
REIN channel a worker is handed (its worktree's `.rein/`, `rein review record`, `rein answer`, `rein
quick done`, `rein done`, `rein accept-outside`) approves its own work, an approval names the audit round
the driver launched and observed, and the outside-writes guard reports what changed elsewhere, the
plan root's `.rein/` included. Isolation from a hostile agent needs another OS user or a container.

Nothing under a worktree's or the plan root's `.rein/` is read as driver state. What still lives in a
checkout: review episodes (`.rein/reviews/`, written by `rein review record` in the audit worktree) and the
`human_review` sheets (`<plan root>/.rein/review/<change>/`). Moving or renaming a plan root or a workspace
changes its folder: finish or close its runs first.

### Provider selection and capacity

Without an explicit agent, implementation prefers Claude/Sonnet while its known
weekly usage is below `ship.claudeWeeklyThreshold`, then Codex, then Antigravity
when it has usable capacity observations. Selection also respects
`ship.brakePercent`. An explicit `--agent` selects the provider; `--model` requires
`--agent`. Neither option bypasses the capacity checks.

Dispatch requires a usable Orca observation: unknown usage, a missing or invalid
timestamp, an observation older than 900 seconds, or one more than 60 seconds in
the future cannot authorize a new worker. Unreported windows remain unknown.
Eligibility on a reported window does not guarantee capacity for a whole task.

When no candidate is eligible, Ship asks the owner to retry or pause. Retry can
resume after a new usable observation; retrying the same stale data grants no
capacity. `orca account list` can return cached observations and is not a verified
force-refresh mechanism. See the [observed limits](research/2026-11-01-followup/RESULTS.md).

### Per-worktree environment (`gate.env`)

Worktrees of one repo share whatever their tests reach outside the tree — usually a test
database — and two suites resetting the same schema at once fail each other. Declare the
variables once, in the repo's `flow.config.json` or in the plan root's (it then applies to every
repo of the change; a repo's own value wins):

```json
{ "gate": { "env": { "APP_TEST_DB": "app_test_{worktree}" } } }
```

`{worktree}` is a slug of the worktree's directory name (lowercase, `[a-z0-9_]`, at most 40
characters, the same on every run) and `{repo}` the repo's name. Rein applies the expanded values
to every gate and Verification it runs in that worktree, to `rein quick done`, and — Orca cannot
pass an environment to an agent — writes them as an `export` line at the top of the worker's and
the auditor's brief so their own test runs use the same database. `rein env` prints the same lines.
Without `gate.env` nothing changes. Creating the database on first use is the repo's job (its test
setup).

### Gates

A task's gate runs `lint`, `typecheck`, the tests its change reaches (`gate.affected`) and the
task's own Verification; `test` in full (and `build`, and the optional `testIntegration`) runs
**once per repo**, after all its tasks and before the audit and the re-audit. A red repo gate
is classified before any worker is spent on it, without running the suite again:

- **PASS**: the full gate is green. Nothing else is a pass.
- **FAIL**: a lint, typecheck or build slot is red, or the failing tests (up to 5) still fail when
  each runs alone with `testOne`. It becomes a `GATE<n>-<repo>` fix task, whose worker never edits
  test setup for a failure the change did not cause.
- **INCONCLUSIVE**: the environment failed (a refused or dropped connection, no Docker), the
  failing tests pass alone (intermittent, order-dependent or a race), the suite named no failing
  test, or there is no `testOne` to run them with. No worker starts; a `repo_gate_inconclusive`
  question asks you to retry, fix (send a worker anyway) or skip. A skip is not a pass: the
  auditor is told the gate was inconclusive and asked whether the change can cause it.
`rein gate --tier task --base <ref>` is the task level by hand; plain `rein gate` is the repo gate.
Every run runs: nothing is replayed from an earlier pass.

**Verification levels.** Run a directed project command for iteration. Use
`rein gate --tier task --base <ref>` for the affected tests and lightweight checks, and plain
`rein gate` for everything the certification requires (every slot including `testIntegration`,
`gate.alwaysRun`, the matched `gate.areas`, the plan's `Verification [full]:` commands). There are no
other tiers. CI, render, and independent review requirements come from the project policy and still apply.

**`gate.execution`** opts a repo into a host admission runner:

```json
{
  "gate": {
    "execution": {
      "runner": ["python3", "../proxima-engineering/scripts/execution_engine.py", "run"],
      "queueTimeoutSeconds": 90,
      "slots": {
        "build": "heavy",
        "test": "report",
        "testOne": "report",
        "affected": "iteration",
        "verification": "iteration"
      }
    }
  }
}
```

The runner is an argument list, executed from the repo root. A profile is passed
to the runner as `--profile <name>`, with `--queue-timeout`, `--run-timeout`,
`--report` and then `-- sh -c <command>`. Use `report` only when the configured
command already invokes one managed job and propagates its outcome. REIN then sets
`REIN_EXEC_REPORT`, `REIN_EXEC_QUEUE_TIMEOUT` and
`REIN_EXEC_RUN_TIMEOUT` for that command instead. Choose a profile for
`verification` only when the plan's Verification commands are suitable for
direct admission. Use `report` for this slot if those commands already each run
one managed job. Keep any project-local runner scripts in `gate.protected`.

Every admitted command, in either form, also gets two labels that say what the run
is for. They decide nothing in REIN and are never part of the gate's env evidence
(`env`, `envDigest`); an unadmitted command does not get them. Both are always set,
to `""` when the gate does not know them, so a runner reads them unconditionally
(a value inherited from the caller is replaced):

| Variable | Value |
|---|---|
| `REIN_EXEC_CHANGE` | the plan change: `--change <name>`, else the plan's own `# Change:` header; `""` with neither (never the directory name) |
| `REIN_EXEC_TASK` | the plan task (`T003`): `rein gate --task <id>`, which `rein ship` passes to each task's gate; `""` without it, or when the plan read here has no such task (a note on stderr) |

`--task` must look like a plan task id (`T` and 1-4 digits; exit 2 otherwise). It
selects no check: `--tier task` still chooses what runs. Where no plan is readable
(a worker worktree of another repo), the id the caller gave is passed on.

The runner writes a JSON report with `state`, `exit_code`, `queue_s` and `run_s`, and may add `id`, its
own id for the run (a plain token of at most 120 characters): REIN keeps it as `runId` on that check, in
the gate's report and in the gate log, so the runner's history and REIN's log name the same run. It
decides nothing; an `id` of another shape is left out.
A queue timeout returns `queue_timeout` with exit 75 and zero execution time. A
run timeout returns `run_timeout` and exit 124. Admission failures return
`admission_error` and exit 125. Normal completion reports `passed` or `failed`.
REIN records separate `queueMs` and `runMs` values, includes only execution time
in passing duration history, and treats missing reports and admission failures
as setup failures. A generated affected-test command uses the `affected` slot.
A mapped test using `commands.testOne` uses that slot unless `affected` is declared.
`testOne` and `affected` have separate admission contracts: declare a broad-work profile such as
`heavy` for `affected`, or `report` when the command launches its own managed job.

**Where a project's own certification plugs in.** REIN adds no certification protocol of its own. A
pipeline connects through what already exists: `gate.certifier` (below) takes the checks it `covers` off
this host; `gate.execution` admits each check, with `REIN_EXEC_*` describing the request. A worker's own run
is never trusted evidence.

**Integration handoff.** `gate.certifier.command` is a command prefix the project owns, e.g.
`["sh", "scripts/integration-queue-hook.sh"]`, next to `covers` (the checks it certifies instead of this
machine; see the configuration table). Rein uses it only as it is at the change's exact base,
when that base is already on `origin/<gate.integrationBranch>` (default: the remote's default branch) and the config and
every script it names are unchanged since: `<prefix> eligible <base>` (exit 0) lets the repo's full
gate before the audit run the task tier from that base, the integration verifying the combined
candidate; after an approved audit (ship) or `rein quick done`, `<prefix> enqueue <change> <review root>`
queues it. When the handoff is unavailable, the driver says why (not configured, malformed, a script
or the config changed since the base, the base not yet published, `eligible` refused with its output
tail) and runs the full gate itself; in `finish`, every repo is handed off and reported, even after
one that could not be.

`<prefix> status <change> [--head <sha>]` (optional) prints one JSON object: `{"change", "state": waiting |
held | verifying | integrated | failed | stalled | unknown, "head", "base", "candidate", "run", "diagnostic",
"queued_at", "published_at"}`; exit 78 means the verb is unsupported. `rein status` passes `--head <sha>`,
the commit it is judging: the certifier must answer about THAT commit and repeat it in `head` (the commit
its `integrated`/`published` is true of). An answer without `head`, or with another commit, certifies
nothing here: a change name alone says nothing about this tree. It feeds the **delivery** state
(`implemented → reviewed → queued → verifying → integrated → published`) that the driver's end, `rein
watch` (per repo, with the worktree to run `rein status <worktree> --change <change>` on; `rein done`
prints the same when it refuses) and `rein quick done` report (`rein status` reports no delivery state: it names, per covered check,
what the certifier answered): approved is `reviewed`, a queue
entry is `queued`, and nothing is `integrated` without the queue's word or the ancestry proof. `rein
done` already removes a worktree only once its commits are in `origin/<base>`. Rein has no dependency
between changes (plans' `Depends on:` are within one plan), so a change that needs another's code in
the integration branch waits for that change's `integrated`, by the owner.

**`gate.affected`** maps a change to tests:

```json
{ "gate": { "affected": { "python": "pytest", "node": "vitest" }, "affectedMax": 40 } }
```

- `pytest` — changed test files, `tests/**/test_<module>.py` for each changed module (the
  directory that mirrors the module's wins), and every test that imports the module (a grep of
  its dotted path), run through `commands.testOne` with all of them in `{target}` (a flag glued to
  `{target}` repeats per file, inside `sh -c '…'` too).
- `vitest` / `jest` — the runner's own graph: `vitest related --run <files>`,
  `jest --findRelatedTests <files>`.
- a command with `{tests}` (mapped test files, e.g. sibling `*.spec.ts`) or `{files}` (the changed
  files), e.g. `"npx ng test --watch=false --include {tests}"`. As for `{target}`, a flag glued to the
  placeholder repeats per item (`--include={tests}` becomes one `--include=<spec>` per test), inside
  `sh -c '…'` too.
- `angular` was removed. A project that needs framework-aware selection sets `gate.affected` to its
  own command template (above); a config that still says `"angular"` is a configuration error that says so.
- `testOne` (mapped test files through `commands.testOne`) or `full` (the `test` slot).

**Fallback when it is not configured:** detected from the `test` command (pytest, vitest, jest; a
package script such as `pnpm test` is read from `package.json`), else `testOne` when it takes
`{target}`, else `full`. `vitest related` / `jest --findRelatedTests` are only picked when the `test`
command is exactly ONE direct invocation of that runner (`vitest run`, `npx jest`,
`pnpm exec vitest run`, `pnpm vitest`, `yarn jest`, `bunx vitest`) with plain arguments on one line:
a line break, `;`, `&&`, `||`, `|`, `&`, backticks, `$(`, `<` or `>` anywhere disqualifies it, as do
subshells, env assignments or `cd` (a package invocation and its script's body must meet the same
rule). Anything else uses the repo's `testOne`, else the full suite: a repo tested with `ng test`
gets its `testOne` (detected as `ng test --watch=false --include={target}`). Nothing affected runs no
tests at task level (lint and typecheck still run); more than `affectedMax` files, a change to
dependencies or test configuration, or a strategy that cannot be applied runs the full `test` slot.

"Nothing affected" is an answer only about files the mapper can reason about: Python and JS/TS sources, and
files that are plainly not code (prose, images, fonts, `LICENSE`-like names). Outside Python and Node, such a file inside a `tests/`, `test/`, `fixtures/`, `testdata/`, `__snapshots__/` or `golden*` directory is not "plainly not code": a test reads it, so the whole `test` slot runs. In a stack other than Python or Node
(Rust, Go, a project whose stack is unknown) a changed file outside those, including a manifest, a script or a
config, runs the whole `test` slot, and the report says which files (`affected.reason`): a Rust test committed
red can no longer pass the task gate. `rein context` announces this in its `gate.affected strategy` entry, generated
by the same function that decides it. Python and Node answer exactly as before; see the limit under "Operational limits".

### Guardrails on every worker

Workers and auditors are **told** (in their brief): no writes outside the worktree (next section), no
bypassing the repo's hooks (`--no-verify`, `LEFTHOOK=0`, `SKIP`, `HUSKY=0` …), no change to the
configuration Rein judges with, no edit to global configuration (`~/.claude`, `~/.codex`, shell or git
config). The last one is **only told**: Rein has no sandbox, and nothing checks `~/.claude` or `~/.codex`
(use Claude Code's or Codex's own sandbox where it must be enforced). The rest Rein **checks**, when a
worker's task ends and again when an auditor's verdict is read -- detection, not prevention: a breach
fails the task, it does not stop the write:

- **Gate config and test setup.** `flow.config.json`, a gate command's runner file, the test setup every
  test runs through (`conftest.py`, `pytest.ini`, `tox.ini`, a vitest, jest, playwright or karma config)
  and any `gate.protected` glob change only when the task declares them (`Gate config:`). A repo whose
  test setup lives elsewhere (a `tests/db_setup.py`) lists it in `gate.protected`.

- **Hooks.** Each commit of the change must pass the repo's own `commit-msg` hook, re-run by Rein on the
  commit's message (`git hook run`) with the bypass variables (`LEFTHOOK*`, `HUSKY*`, `SKIP`, …) removed.
  `pre-commit` is not re-run: what it checks (lint, format, tests) is the gate's and the certification's
  to judge, so a `--no-verify` commit is caught there.
  Other hooks (`pre-push`, `post-commit` …) are not re-run.
- **After an auditor.** Before the auditor starts, Rein notes the protected config of the worktrees and
  the state of the watched checkouts; when the verdict is read it compares. If the auditor edited
  protected config or wrote outside its worktree (same rules, same `--accept-*` exits as for workers),
  the verdict is **not taken**, whatever it says. Writes outside cover the watched checkouts and, in
  ship, the ordinary files of the *other* worktrees of the run (only the auditor's own is left out), all
  with the `gate.outsideIgnore` each had **when its task was launched** — never a config read again
  later, which a worker may have edited, and never one repo's ignores applied to another. In
  `rein quick done` the run exits 1 (or 126 when the guard itself could not run) with the reasons and the
  exits below, and the rejection is kept in the quick's record with the baseline taken before that
  auditor: every later `done` re-checks it before it returns success — including the "nothing changed
  since the task started" return after the local work was undone — until the write is reverted or
  accepted; in `rein ship` an `audit_guard` gate opens (below). What an auditor does *inside* its
  worktree beyond protected config and the other worktrees is not checked.

The configuration Rein judges with, and protects from a worker, is `flow.config.json`, the config of a
task runner a gate command comes from or calls (`mise.toml`, `Makefile`, `justfile`,
`Taskfile.yml`, as resolved at the change's base and now), any `gate.protected` glob — unless the task
declares it in its `Gate config: <path>` field (quick: `--allow-config`). A runner no gate command
uses may change.

### Writes outside the worktree (`gate.outsideIgnore`)

**Scope.** When a worker (or quick agent) is launched Rein notes the git state of the other
checkouts **of its task** — for a quick, the checkout of its repo; for ship, those of the repos the
plan's tasks name and the plan root's (found by its real git path). The checkouts of every other repo
Orca knows belong to other sessions and are not watched. A watched checkout's `.rein/` is watched too,
read from the disk (git usually ignores it): a review episode written there is a write outside the
worktree. Only the `human_review` sheets the driver writes (`.rein/review/`) are left out.

**Certain versus uncertain.** By the end of its task, file content that differs in a watched checkout
fails it, with the files named (a file dirty at launch and committed unchanged by someone else is not a
difference). Other sessions work in those checkouts too, so a commit only counts when the worker could
have made it: created in that checkout (its reflog), under the checkout's own `user.email`, and not
already reachable from a ref seen at launch. A fetch, or a fast-forward or merge of work that existed
at launch, is not the worker's. A commit made in that checkout by another identity may have swept in a
file the worker left pending there, which no comparison can then see: it is **unresolved**, never
green. Odder but harmless activity (HEAD switched to unrelated history, work made after launch that
arrived by a merge) is a visible `guard warning`.

- **Unresolved** — `rein quick done` exits 1 ("not green") until the owner checks that checkout and runs
  `rein quick done --accept-outside`; ship holds the task in an `outside` gate (`accept` / `retry` /
  `skip`). `--accept-outside` accepts only this uncertain kind.
- **Certain** (the file really differs) — not the agent's to revert if it is another session's work (a
  legitimate integration, a regenerated file): the owner names it. `rein quick done --accept-path
  /abs/checkout/path --accept-commit <sha>` (repeatable) and, for ship, `rein accept-outside --root
  <plan repo> --path … --commit …` (stored in the plan repo's state folder, applied when each
  task is judged) accept exactly those paths and commits, **only if they are real changes at that
  moment**; anything else named is itself a red verdict, and a commit prefix needs 7+ characters. A
  path's identity is its checkout plus its git entry, without resolving a final symlink: accepting link
  `A` does not accept link `B` to the same target. Every other change still counts.
- **Logged** — each acceptance goes to the gate log as `guardAccepted`, with the path's fingerprint or
  the commit and its subject; the gate log is under `~/.claude/rein/verify/log` (`$REIN_GATE_LOG_DIR`) or next to a ship run's state.

`rein quick done` runs this check even when the worktree itself has no diff (restoring only the local
work settles nothing). In ship, the snapshot a task is judged against is kept through its retries while
a write outside is rejected or unresolved: a retry (the owner's, or the automatic one after a guard
rejection) never makes that write the new baseline; restore the other checkout or accept it.

**Hooks that write elsewhere.** A repo's own git hooks can write in another checkout without the worker
doing anything (a tool that rewrites a tracked folder in the MAIN checkout on every commit made in a
worktree). Leave such paths out with globs relative to the watched repo, in that repo's
`flow.config.json` or in the plan root's (it then applies to every watched repo):

```json
{ "gate": { "outsideIgnore": [".generated/"] } }
```

A pattern excludes exactly what it declares. `dir/` is everything inside that folder, nothing
else: not a file named `dir`, and not a `dir/` deeper in the tree (each of its components is
matched on its own, so `*` there stays inside one name). Any other glob must match the whole
repo-relative path (`*` crosses `/`), and never covers what is under a folder it happens to
match: `.generated/*.json` does not cover `.generated/x.json/CLAUDE.md`. The patterns are read when
the worker is launched, so a config edited later widens nothing, and they never hide a new
commit in the other checkout. Rein checks up to 5000 changed or untracked paths per checkout,
ignored paths not counted; more than that makes the guard fail closed ("guard could not run"),
never pass. Without `gate.outsideIgnore` every change counts.

### Model policy

`ship.models` maps a responsibility to the choices you authorize, in order of preference:

```json
{ "ship": { "models": {
  "implement": ["claude/sonnet", "codex/<model>"],
  "audit": ["codex/<model>", "claude/sonnet"],
  "auditRisky": ["claude/opus"] } } }
```

- A responsibility you leave out keeps the built-in routing. An invalid value, or a
  `flow.config.json` that can't be read, launches nothing: falling back could start a provider you
  left out. REIN saves the list each Ship launch was chosen from. If Orca launches something outside it, REIN
  asks that worker or auditor to stop and doesn't take its result, also when it adopts it after an
  interruption. A Claude alias matches its full id (`opus`, `claude-opus-5-5`); any other model must
  match exactly. An adopted worker whose agent is unknown is refused.
- REIN compares each Ship launch with what Orca answers and says which case it was: **reported** (Orca
  named that model), **substituted** (another one) or **unverified** (Orca named none, so only the agent
  was checked). A requested model is never shown as a confirmed one. Even a reported model is what Orca
  configured: only a transcript shows what the provider served. With
  `ship.requireReportedModel: true`, an unverified launch is refused like an unauthorized one, and so
  is a model other than the one asked for when no list applies. It is off by default, because many
  launches report no model. It is fixed when `rein ship` starts, and any value other than `true` or
  `false` launches nothing. With it on, Quick launches nothing, because Orca doesn't report its implementer.
- Quick checks its auditor the same way, and refuses to launch from a bare repository, where there is
  no `flow.config.json` to read. Quick's implementer launch doesn't report what actually started, so REIN can't check it. An explicit `--agent`/`--model` still wins for
  implementation. Every choice obeys `ship.brakePercent`.
- `implement`: above `ship.claudeWeeklyThreshold`, Claude entries give way to the others, which keeps
  that weekly capacity for advanced work. If the list only has Claude entries, only the brake applies.
- `auditRisky`: changes over `review.riskyPaths` (or a built-in risk class) or `ship.largeChangeFiles`, and quick audits. When none
  of its choices can run, only an explicit `audit` list is used; without one, the owner is asked. A re-audit always uses `audit`. If you set only `audit`,
  it also covers risky changes. In Ship, both prefer a provider that did not implement, and
  `ship.auditExclude` still applies.
- Every audit says why that reviewer ran it, when it starts and in the final summary: a high-risk, normal
  or follow-up audit, **by the preferred reviewer** (the first of its list; built in, Opus for a
  high-risk change, else Sonnet) or **by an authorized alternative** (capacity, or a provider that did not
  implement). If no reviewer can run, it stays pending and you're asked. It's never reported as done.

**Accounts.** Orca reports one active account per provider, plus `inactiveClaudeAccounts` with their
own observations. `orca account select` changes the account for **every** new launch on that host, not
for one worker. REIN reads the active provider observation and never switches accounts. Changing
account is the owner's choice, within the provider's terms.

### What a red check proves

REIN judges each red check from its structured result, and looks for environment failures in its
**whole** output, not only in the excerpt, as a terminal would finally show it: progress text
that was overwritten doesn't count. No model is involved.

| Verdict | Evidence | What happens |
|---|---|---|
| code | an unmet assertion in a test's output or, in `lint`, `typecheck` and `build`, a known tool's finding: tsc, one-line ruff, flake8, pylint, mypy or pyright, an eslint item with its rule, rustc with its code, or a common Go compile error. In `lint`, `typecheck` and `build`, if a known message anywhere in the whole output shows a missing dependency, a tool's own configuration or crash, third-party code or another toolchain version, the check can't be `code`, even if that message is only a warning. A setup message REIN doesn't know can still appear beside a recognised finding | a worker retries |
| infra | only an environment failure (connection, port, DNS, disk, Docker), in any slot, including `build` | the check runs again once, then you're asked |
| unclear | an environment failure beside other errors or elsewhere in the output, a killed or out-of-memory process, a missing tool (exit 127), or no output | you're asked |
| unreadable | the gate's report can't be read, lacks a slot it says failed, or contradicts itself. The checks that can be read don't speak for it | you're asked, unless another check proves the code red |
| unproven | any other failure: an exception, a tool REIN doesn't recognise or a missing dependency. The check rejected the work, but that doesn't prove the code is wrong | a worker retries |

A repository's full gate follows the same rules. If you're asked there, the gate is `repo_gate_inconclusive`.
A suite that prints connection errors while it passes will ask more often.

### Questions and decision gates

A ship run opens an Orca **decision gate** whenever it needs you; answer with `rein answer` (or
`/rein-ship`), and `rein watch` shows them. The kinds and their options:

| Gate | Opens when | Options |
|---|---|---|
| question | a worker asks, unless it is an operational question the project brief states exactly (below) | free text |
| `retry_exhausted` | a task is red after `maxRetries` | `retry` · `skip` |
| `outside` | the guard left something unresolved: activity outside the worktree | `accept` · `retry` · `skip` |
| `timeout` | a worker passed `taskTimeoutMinutes`, or Orca launched one `ship.models` does not authorize (stopped; its result is never taken) | `retry` · `skip` |
| `stalled` | no sign of work 2 minutes after its brief was sent (10 after each `wait`), or Orca reports it parked on a prompt | `wait` · `retry` |
| `setup` | a launch Orca aborted (e.g. on the agent's startup dialog) | `retry` · `skip` |
| `task_gate` | a check gave no verdict on the code: the gate exits 126 or passes `taskTimeoutMinutes`, or no check proved the code red and at least one was blocked, failed on infrastructure, is unclear or left an unreadable or incomplete report (see "What a red check proves"). When infrastructure is all there is, the check first runs again once by itself, with no worker and no retry spent | `retry` (the check again on the same work, no new worker) · `fix` (a worker takes it as a real failure) · `skip` |
| `human_review` | a `Human review` task (below) | `approve` · `reject` |
| `repo_gate` · `repo_gate_red` | a repo's full gate could not run / is red | `retry` · `skip` |
| `repo_gate_inconclusive` | a repo's full gate is red for a reason no worker should be sent to fix | `retry` · `fix` · `skip` |
| `audit_exhausted` | blocking findings after `maxAuditRounds` | `fix` · `accept` (recorded as `owner_accepted`, never `approved`) · `reject` |
| `audit_timeout` · `audit_failed` | the audit timed out / could not run | `retry` · `skip` / `retry-audit` · `accept` · `reject` |
| `audit_guard` | the auditor edited protected config or wrote outside its worktree; its verdict is held | `retry-audit` · `accept` · `reject` |
| `brake` | no eligible provider has verified capacity: a configured percentage limit, unknown usage or an unusable observation (also applies to `--agent` overrides) | `retry` · `pause` |

**After a held audit verdict.** In `rein ship`, `audit_guard` keeps the verdict Rein did not take:
`accept` says the activity was not the auditor's and lets that verdict stand, `retry-audit` audits again
keeping the first look as the baseline (what was not reverted stays red; `rein accept-outside --path/--commit`
names a change that is another session's), `reject` ends the audit rejected. In `rein quick done` the way
out is the one a worker's write has: revert it and run `rein quick done` again (the standing approval
needs no new audit once the kept rejection is clear), or name it with `--accept-path` / `--accept-commit` (`--accept-outside` for the
uncertain kind). The attempt is in the gate log either way.

**Task gate scope.** A task's gate is the task tier (lint, typecheck, the tests its change reaches).
A `Type: verification` task also gets its own backticked Verification run by the driver, and its task
tier keeps the repo's render demand (`rein gate --keep-policy`, which also never passes on "nothing
to check at task level"). When that Verification will not run (prose, refused, no command), the full gate decides
instead, as before. A Verification of any task whose command cannot start (exit 126 or 127: a missing
tool, a script that is not executable) is a blocked check, never dropped and never a pass: the task's
gate is exit 126 and the owner is asked (`task_gate`: retry · fix · skip), as for a queue timeout. The full gate (every slot, `build` and
`testIntegration` included) runs only when the task says `Gate: full`. A Verification that is the repo's
own full verification does not make a task's gate full: it is deferred (see "Deferred verification").
Any other `Gate:` value runs the full gate too (never less) and `rein plan --check` reports it.
`Type: manual` Verifications are never run by the driver.

**Human review.** A task with `Human review: true` and no Verification is decided by you alone: no
worker runs. With a Verification, its gate runs first and, when green, you `approve` or `reject`. The
gate writes a review sheet (`review-<task>.md`: acceptance criteria, Verification, files and commits)
in `.rein/review/<change>/` and the question gives its path.

**Startup dialogs.** A worker with no sign of work (no worktree change, no question) 2 minutes after
its brief was sent — at once when Orca reports it parked on a prompt only a person can answer (`agentWait`) — opens a
`stalled` gate: `wait` asks again 10 minutes later, `retry` stops it and starts a fresh worker. A
launch Orca aborts (e.g. `agent-hooks-review-prompt`) opens one `setup` question naming the dialog, the
repo and the worktree; you answer the dialog there, then `retry` (no retry spent) or `skip`. Rein never
answers a dialog nor edits the agent's trust settings. A quick agent gets the same `STALLED` notice from
`rein quick watch`.

### The project brief and worker questions

Every worker dispatch carries a **project brief**, built by the core (`project_brief.py`) from what the project
already declares: the integration branch (Orca's `worktreeBaseRef`, else `worktree.baseBranch`), the resolved
`commands` (`install`, `test`, `testOne`, `lint`, `typecheck`, `build`, each with where it came from), whether
`gate.env` is declared, and the agent rule files in the repo (`AGENTS.md`, `CLAUDE.md`, `GEMINI.md`,
`.claude/rules/`, ... by name, never inlined). A fact the project does not declare is left out and a project that
declares nothing gets no section, so its brief text is unchanged. At most 40 lines, in a fixed order; a command
too long to show whole is named, never cut. It is in the Ship task spec, in each checkout's lines of the audit spec, and in the first message of a Quick task.

A worker's worktree is a checkout of the base ref, so a rule file that is untracked or ignored in your main
checkout (`CLAUDE.local.md`, local `.claude/rules/`) does not reach it. The brief lists those apart ("Not in your
worktree"), `rein context` flags them (`LOCAL ONLY`), and a Ship run says so once per repo in its log. REIN copies
nothing: commit the rule files workers must follow. Orca's own worktree setup script may copy more; REIN cannot see
that, and only counts what the base ref holds.

**How a Ship worker waits for you.** The ship driver is a program, not an agent, and Orca answers a worker whose
coordinator is not an agent at work with a notice to decide by itself, seconds after it asks. The worker's brief
therefore says that this notice is not your answer and how to wait for it (`orca orchestration ask --resume
<messageId>`, then `orca orchestration check`, until a `Re: Question` arrives); your `rein answer` reaches it as that
reply. A worker that ignores the brief and finishes anyway leaves a question nobody waits for: its gate is dropped
and `rein answer` says there is nothing pending. Observed on Orca 1.4.280; Quick uses REIN's own `quick ask` and is
not affected.

**Question class.** The worker prefixes its question: `orca orchestration ask --question "<class>: <text>"` (Quick:
`rein quick ask "<class>: <text>"`), with `operational` (environment, tooling, how to run something), `scope` (what is
in or out of the task) or `product` (a decision only you can make). `[scope]` and a dash also parse; a missing or
unknown class is *unclassified* and handled exactly as before. The class is recorded: in the `question` event of the
ship events (`class`: `operational`, `scope`, `product` or `unclassified`), in the gate and in the `owner_decisions`
entry of the ship state (`qclass` / `class`, only when the worker gave one), and in the Quick record's question (`class`).

**Answers from the brief.** An `operational` question of a Ship task worker (or a `rein quick ask`) is answered without
asking you only when, once lower-cased and stripped of punctuation, it is exactly one of a few canonical phrasings of a
declared fact (`what is the test command`, `how do I run one test`, `which branch is the integration branch`, `how do I
set the test environment`, ...) and the project declares that fact. Anything else, any `scope` or `product` question,
an auditor's question and an escalation go to you as before. Ship relays the answer with `orca orchestration reply` and
the task stays running; Quick prints it to the agent. Each is logged with its source (the run's log line, an event
`{"event": "question", "class", "auto": true, "fact"}`, and `auto: {source, fact}` on the Quick question) and is never
recorded as a decision of yours: a Quick audit does not list it among your answers.

### Plan fields (`tasks.md`)

Beyond `Type`, `Repo`, `Depends on`, `Paths`, `Gate`, `Human review` and `Acceptance`, a task may carry:

- **`Verification:` lines**, any number, in order. `rein plan` lists each in `verifications`
  (`{raw, kind, command, targets, tier}`). `kind` is `command` (the value begins with one backticked
  command; prose after it is ignored), `target` (no backticks; test paths separated by commas or spaces,
  each optionally `::test_id` or `:line`, e.g. `tests/cash/test_model.py`, `src/app/x.spec.ts`,
  `tests/a.py::test_b`) or `none` (prose or empty). `verification` and `verificationRaw` are unchanged: the
  last task-tier line.
- **`Verification [full]:`** (also `Verify [full]:`): `tier: "full"` instead of `"task"`. It never sets
  `verification`. It applies to commands.
- **`Unit: U1`** (`unit`, `""` when absent): the execution unit the planner proposes. Without `Unit`, a
  repo's tasks are one sequential unit.
- **`Risk: money, persistence`** (`risk`, a list of lowercase tokens): `money`, `persistence`, `permissions`,
  `concurrency`, `contract`, `irreversible`, `pipeline`.

A `Risk:`, `Unit:` or `Verification [full]:` line nested under `Acceptance:` stays a criterion.

**How the drivers run the lines.** A task with a single backticked command (or prose) is run as it always
was. A task with more than one `Verification:` line, a bare-path target or a `[full]` line is run as a list
(`verify.uses_verification_list`; Ship keeps the lines on the task as `verifications`):

- every task-tier line runs in order and all must pass; the first red ends the run and is the reason. The log
  entry has `verifications` (`exit N $ command`) next to `verification` (the last one);
- a bare-path target is composed through `commands.testOne` (`pytest -q {target}` ...). A project with no
  `testOne` that has a `{target}` cannot run it: the gate is exit 126 ("no commands.testOne"), never a pass;
- the refusal rules (`git push`, `deploy`, `prod`, writes outside the worktree...) apply to each line; a
  refused line is not run and the rest are. Prose is not run. A line that cannot be invoked is 126;
- each line is split like a single one (see "Deferred verification"): its candidate-level part is deferred;
- `Verification [full]:` commands do not run at the task tier. `rein gate` runs each once, after the slots, and
  `rein status` requires it; one `gate.certifier` covers is the certifier's. A `[full]` line that is not a
  backticked command can never run: it is OWED forever in `rein status`, and BLOCKING in `plan --gate`;

`rein plan --check` adds, BLOCKING: a `Risk` token outside that vocabulary; a unit whose tasks name different
`Repo`s; a cycle in the unit graph (U to V when a task of V depends on a task of U); two units with no
dependency path between them whose tasks of one repo declare overlapping `Paths` (tasks without `Paths` are not compared); a `target` that does not exist in its `Repo`, is not under the
`Paths` of its task or of a task it depends on (transitively: creation is planned), and is not named by a
criterion. Unit checks run only when some pending task declares `Unit`; the others then each count as their
repo's implicit unit. Also BLOCKING: `[full]` on a target or prose, and the Risk rules above. IMPORTANT: a `none`
Verification (it never runs; not for `Human review` or `Type: manual` tasks).

### Deferred verification

A task's Verification is often the repo's whole verification (`mise run verify`, the full suite, the
build). Run after every task it repeats the same work N times, again at the repo gate and again in the
integration's certification. So Ship splits each backticked Verification (`verification_scope.split`):

- **Candidate-level commands** are the repo's `gate.fullVerify` (a string or a list), `commands.test` and
  `commands.build`, compared whitespace-normalized; a template with `{target}`, `{files}` or `{tests}` is
  never one. A command is split on top-level ` && ` only when it holds no other shell control outside
  quotes (`;`, `||`, `|`, `&`, `$(`, backticks, parentheses, redirections, newlines); otherwise it is one unit.
- **The task gate** runs only the targeted part, if any, then the task tier (lint, typecheck, affected tests),
  which is the task's own evidence. The candidate-level part is not run: it is logged
  (`verificationDeferred`), said ("T003 verification deferred to the candidate: ...") and kept on the task
  (`deferred`) once the task closes green. A `Type: verification` task whose Verification is entirely
  candidate-level gets the task tier plus that deferral; `Gate: full` in the plan still forces the full tier.
  A synthetic fix task whose Verification falls back to the repo's full suite is deferred the same way.
- **The repo gate** (once per repo, after every task is done) is given the deduplicated union of what its done
  tasks deferred. Without an integration handoff, after the local full gate passes each deferred command runs
  once, in order, on the repo's worktree (same execution slot and environment as a task Verification); one the
  full gate just ran on the unchanged tree is not run again. The first red one makes the repo gate red
  (exit 1, with the command's output), a queue timeout or a command that cannot run is
  exit 126. The log has `deferredRun` (`exit N $ command`) and `deferredReused`. With a handoff
  (`gate.certifier`) the repo gate runs the task tier scoped at the base, with `rein gate --tier task
  --defer-full-test`, which skips the test step when the affected selection is the whole suite; the deferred
  commands are not run: they are logged (`certificationOwns`) and kept in the state
  (`certification_deferred`), and the finish summary lists them per repo.
- **Deferred is not passed.** Nothing prints a deferred command as passed: it is either run once by the repo
  gate (the log says so), or listed as "deferred to <repo>'s certification (not yet passed)". A recheck of
  failing tests never touches deferred commands. `rein plan --check` reports a candidate-level Verification as
  IMPORTANT (never blocking): give each task a targeted check (`testOne` or the affected tests) as its own evidence.

### Declared verification

Two optional `gate` keys let a project say what its gates must run, and `gate.certifier` says what it
certifies elsewhere. Each is inert when absent. A value of the wrong type (or the removed
`gate.integrationReady`) is a configuration error, not an ignored key: `rein gate` prints `gate: SETUP --
<path>/flow.config.json: <key> ...` (JSON: `report.configErrors`) and exits 126 before running anything;
so do `rein status`, `env`, `plan`, `review` and `rein quick done`, all with the same exit, and `rein context` shows
each problem once as `CONFIG ERROR`.

- **`gate.alwaysRun`**: required in every gate. **`gate.areas`**: required for the areas a changed file matches
  (base..working tree; every area when the changes are not known; `report.declared.areas.matched`). Both add
  checks named `alwaysRun#<n>` / `areas:<glob>#<n>` to the report and the gate log; a red one is a red gate and
  its name is in the reason. They run under the `gate.execution` slot of the project command they equal, else
  as a plain command.
- **`gate.certifier`** (`{"command": [...], "covers": [...]}`): what it covers is not required to run here;
  `rein status` asks its `status` verb (see the configuration table). The quick and ship drivers' integration
  handoff (`eligible`, `enqueue`) uses the same `command`.

### Risk

One rule, `lib/risk.py`, used by `rein status`, `rein plan --check`, `rein quick done` and Ship. A change is
risky when the plan declares `Risk` on any task, OR a file changed since the base (or a task's `Paths:` glob)
falls in a path class: permissions (`auth`, `authz`, `permission`, `acl`, `session`, `token`, `secret`,
`oauth`, `login`, `password`, `passwd`, `jwt`, `security`, `crypto`, `sso`, `saml`...), money (`payment`,
`billing`, `invoice`, `charge`, `refund`, `price`, `ledger`, `stripe`, `paypal`, `checkout`, `payout`,
`wallet`, `tax`), persistence (`migration`, `schema`, `sql`, `alembic`, `prisma`), concurrency (`lock`,
`mutex`, `queue`, `worker`), contract (`openapi`, `swagger`, `proto`, `graphql`), and pipeline, matched by
the path's shape: `.github/workflows/`, `.gitlab-ci*`, `Jenkinsfile*`, `.circleci/`, `lefthook.*`,
`.lefthook/`, `.pre-commit-config*`, `.husky/`, `flow.config.json`, `Dockerfile*`, `*.dockerfile`, `*.tf`,
`*.tfvars`. The word classes match file names as well as directories, by whole word, on NFKC-casefolded
path segments (`src/authz/policy.py`, `src/permissions.py`, `db/schema.sql`, `SRC/LOGIN.PY` match;
`author.py` and `package-lock.json` do not), and `review.riskyPaths` globs add to them. The classes are a
list of names, not an analysis: a risky file called `admin.py`, `models.py` or `webhooks.py`, or one whose
name uses look-alike letters of another script, falls in none; declare `Risk` in the plan or add the path
to `review.riskyPaths`. `review.required: risk` (the default)
requires a review for a risky change; `always` for every change; `never` for none. With no plan read, the
changed paths alone decide.

`rein plan --gate` is BLOCKING for a task whose `Paths:` fall in a class and declares no `Risk` (`Risk:
none` is the recorded waiver), for a line that looks like `Risk` and is not read as one (`Risks:`, `Risk -`,
`**Risk**:`, `Riesgo:`, or `Risk:` nested under `Acceptance`). `rein status` exits 126 on a plan with such an
unread line; on risky `Paths:` with no `Risk` it requires a review (exit 1 until one is current).

### The quick lane, end to end

`rein quick "<sentence>"` (`/rein-quick`) is the no-plan path for one small change in one repo.

1. **Start.** Picks the implementer by quota (as ship does; `--agent` overrides), resolves the repo
   (`--repo`, else the one you are in), creates a worktree from `origin/<base>` (`gate.integrationBranch`, else the remote's
   default branch; ambiguous, it refuses; `--base` names it). It tries to fetch first;
   if the fetch fails it uses the stored `origin/<base>` as it was, or the local branch when there is no
   remote one, and says so — or, with `--here`,
   uses your checkout on its current branch, even a local-only one (`--dirty-ok` if it has uncommitted
   work) — launches the agent in a tab and writes the task's record (in the state folder, not in the worktree). It snapshots the watched
   checkouts for the guard. Two repos in one sentence: use `/rein:rein-plan` instead.
2. **Talk to it.** The agent asks through `rein quick ask`, never only in its terminal. `rein quick
   watch` (run it in the background) prints what needs you — a **QUESTION**, a **REPORT** (the agent's
   final text from `rein quick report`), **STALLED** (a prompt swallowed the brief: look at its tab) —
   and you reply with `rein quick answer`.
3. **Questions.** A question is announced **once**. Until it is answered, resolved or replaced it is
   open, and `watch --once` lists it under **STILL OPEN** (with what happened since — another question,
   a report, a commit — as a hint, never as proof). Later activity never closes a question. It closes
   only by an explicit `rein quick answer` (also typed into the agent's terminal), `rein quick resolve
   [<quick>] --id qN` (you answered in the terminal; the agent is not told) or the agent's own
   `rein quick ask --replaces qN` (the id must be an open question of that quick, else exit 2 and
   nothing is recorded). `resolve` first settles *which quick* — inside a quick, that one; a name
   matching several quicks is ambiguous and needs the path; with none given outside a quick, it needs
   exactly one — and only then the id. `watch` never rewrites a record that is fine.
4. **Done.** On "listo" the orchestrator runs `rein quick done <workspace>` from outside that worktree
   (the agent commits its work and reports; it cannot ask for the verdict on it: exit 126): every check
   the certification requires (the list `rein gate` runs), with `gate.env` and `gate.prepare`, recorded as
   evidence `rein status <workspace>` reads. Only a change that touches a risky path (see "Risk") then
   gets an audit (a size alone does not). The outside-writes guard runs too. It never commits or
   pushes. Exit 0 green · 1 red or unresolved outside activity · 126 setup.
5. **Close.** Once the work is integrated into `origin/<base>`, `rein quick close` removes the clean,
   integrated worktrees and their records (a `--here` task only loses
   its record; lost gitignored files need `--yes`).

## Which REIN wrote a record

Every record REIN writes names its version, additively: `reinVersion` in the ship state
(the REIN that last saved it), each gate-log line and the quick record;
`rein_version` in a review episode (`.rein/reviews/*/episode.json`, whose other keys are unchanged).
`ship_state.load` only reads: a state it cannot read, including one with a field this REIN does not know, raises
`ShipStateCorrupt` and stays where it is (the driver refuses to start a second Run over it; move it aside to start over).

## Review coverage

A review episode binds two sets. REQUIRED: the files that changed between the base and the working
tree, computed by REIN from git (deleted files included; `.rein/` and untracked agent-tool folders
are not changes). REVIEWED: what the auditor declared in `reviewed_files`, changed files and context
files alike (the contract the change consumes, the model it extends). REIN only compares them and never
adds an entry to `reviewed_files`.

**The base is REIN's:** the merge-base of the integration branch (`gate.integrationBranch`, else the
remote's default branch) and HEAD, to the working tree. `--base <ref>` is only an override for a repo where
REIN cannot compute its own (a linked worktree with no remote; then it is required, and without it the
command exits 126; `rein status` and `rein gate` too exit 126 on a `--base` that names no commit or a base REIN cannot compute). An override that is REIN's base or older is accepted; one newer, equal to HEAD,
or that already contains HEAD (a descendant of it) would hide the change and is refused (exit 126). There is no episode without a base.

`rein review record` refuses an `APPROVED` that leaves a changed file out, naming it, and one with nothing
to approve. A deleted file is declared by name in `--files`; it is stored in `deleted_files`, never in
`reviewed_files`. `rein review check` recomputes REQUIRED every time and reports `coverage` (`covered`,
`incomplete`: a changed file nobody reviewed, stale, or `undeterminable`: missing ref, shallow history at the
merge base, unrelated or ambiguous histories, exit 126, never an approval). If the current base differs from
the recorded one, the files that entered with it are crossed with the reviewed files and the plan's `Paths`:
a hit makes the review stale, no hit leaves it standing with a note. A declared deletion counts only while
the path is still absent. Semantic interactions with code outside both are not detected here.

### Review episode format

`.rein/reviews/<UTC stamp>-<change>/episode.json`, schema 3 (an episode of another schema is ignored):

| Field | Meaning |
|---|---|
| `schema` | `3` |
| `change`, `verdict` (`APPROVED` \| `CHANGES_REQUESTED`), `reviewer_actor`, `agent`, `timestamp_utc`, `rein_version` | who said what, when |
| `findings` | `[{"severity": "BLOCKING" \| "IMPORTANT" \| "NOTE", "text": ...}]` |
| `base`, `head` | the resolved sha REIN judged from, and HEAD |
| `reviewed_files` | `{path: {"sha256": <hex of the file's bytes>, "mode": "100644" \| "100755" \| "120000"}}`, paths relative to the repo root with `/`; a symlink's sha256 is of its link text; `100755` when the owner may execute it |
| `deleted_files` | sorted paths the review approved as deletions (required-set members that no longer exist) |
| `reviewed_state_hash` | `sha256` (hex) of the UTF-8 bytes of `json.dumps({"deleted": sorted(deleted_files), "files": reviewed_files}, sort_keys=True, separators=(",", ":"))` (`gate.state_hash`) |

Content, mode and deletions are all in the hash: a mode-only change after approval makes the review stale,
and so does recreating a path approved as deleted. Context files stay in `reviewed_files` and are re-hashed.

## Evidence status

`rein status` judges the tree as it is now against what the certification requires (`gate_run.requirements`:
the same list `rein gate` runs). Nothing is run and nothing is written (a declared certifier is asked its
`status` verb). The evidence is REIN's own gate log (under `~/.claude/rein/verify/log`, or `$REIN_GATE_LOG_DIR`): per check, its latest
result on this exact tree. The tree stands (exit 0) only if EVERY required check has, on the current tree,
a latest result that is ok (and, for a test check, ran a test). A green subset never clears a red or missing
check it did not run; a check that was red and later green on the identical tree stands and says "passed on
a rerun after a red" (`rerunAfterRed` in `--json`); a red result on this tree for a check that is not
required here still blocks. A `[full]` line that is not a command is OWED and nothing can stand for it.

**Tree identity.** HEAD, `git status`, the tracked diff, the content and the executable bit of every untracked file, the state of
every submodule (recursively), the state of an untracked repository inside the tree, the content of a tracked
file git was told not to look at, where every link in the working tree resolves, and the content behind a symlink that resolves outside the root: a tracked
link, an untracked one, or a tracked path that is a link in the working tree only; every entry
of that outside directory is named (a link with its text and with where it resolves), and links inside it are followed, each
directory read once. An outside directory of more than 2000 files is not read: the tree then has no identity and `rein
status` cannot tell (exit 126), as with an untracked link to a parent of the repository. A full `rein gate` on a tree with no identity
exits 126 too (`the tree has no identity REIN can take`): what ran cannot be bound to a tree. Where `rein status` finds hidden tracked files that differ from the commit it names them: the evidence is
for the working tree, and no commit made from it carries those edits (a hidden deletion included).
`.rein/` is excluded. The gate takes it after `gate.prepare` and again after the last check; if they differ
the run is `treeChanged`, evidence for neither tree, and the gate exits 1 naming the files.

**Context kept with every run.** REIN version, the base ref and resolved sha, the plan path and sha256 when a
plan was read, the exact command per check, a digest of the effective policy (`review.required`,
`review.riskyPaths`, `gate.certifier` as the base has them; `gate.alwaysRun`, `gate.areas`, `gate.testEvidence` as they ran) and a
digest of the expanded `gate.env`. A run whose policy digest differs from the current policy is not
attributable (exit 1: policy changed since the run).

**Tests.** Every check that is a test run (the `test` and `testIntegration` slots, the task tier's selected
tests, and the plan's `Verification` lines) is read for a zero-test summary: cargo (`running 0 tests`), go
(`[no test files]`, `no tests to run`), `node --test` (`# tests 0`), Python unittest (`Ran 0 tests`, `NO TESTS
RAN`), pytest, jest and vitest. Such a run is red. A test slot that exits 0 with no output is red too.

A test slot (`test`, `testIntegration`, the task tier's selected tests) has three outcomes, never two:

- **passed**: it exited 0 and its output says tests ran. Either a runner REIN recognises printed its summary
  (unittest `Ran N tests in`, pytest `N passed in <time>`, jest `Tests: N passed, M total`, vitest `Tests  N
  passed (M)`, mocha `N passing (<time>)`, phpunit `OK (N tests, M assertions)`, rspec `N examples, 0
  failures` with fewer pending than examples, cargo `test result: ok. N passed;`, go's tab-separated `ok
  <package> <time>` line without `[no tests to run]`, `node --test` `# pass N`; each is that runner's whole
  summary line, start to end, so `ok done`, `step 2 passed`, `10 passed validation` or `ok deploy 0.5s` is
  not one; colour codes are ignored), or the output matches the project's own `gate.testEvidence` (status then says `tests observed:
  by gate.testEvidence`);
- **failed**: it exited non-zero, or ran zero tests, or a recognised runner's summary reports failed tests
  while the command exited 0 (`cmd || true`, a Makefile `-cmd`: the runner's word stands, not the shell's;
  that includes unittest's `FAILED (...)` for any reason, cargo's `error: test failed`, a cancelled or
  timed-out `node --test` test, phpunit's `FAILURES!`/`ERRORS!`);
- **not observed**: it exited 0 and nothing says a test ran. `rein gate` exits 126 (`tests not observed`), the
  checks after it do not run, and `rein status` exits 126 (`TESTS NOT OBSERVED`). Where `gate.testEvidence` is
  already declared, the message says that the declared expression did not match (or counted zero tests)
  instead of asking for it. The cure is one line of configuration, `gate.testEvidence`, reviewed like every other change to `flow.config.json`. REIN does not
  try to know every runner; it refuses to certify the ones it cannot read. A unittest run that skipped
  every test (`OK (skipped=N)` for `Ran N tests`) and a `node --test` run with no passed test are not
  observed either. Nor is a `cargo test` run where a test binary announced its tests (`running N tests`) and
  ended without its `test result:` line (a test that calls `process::exit(0)`): what the rest of that binary
  would have said is not known. The same holds for an honest run under `--nocapture` whose
  test prints a line `running N tests` itself: declare `gate.testEvidence`. The pytest, jest and vitest
  summaries are read only from lines of at most 1000 characters (one padded to a terminal wider than that is
  not read); every other recogniser and `gate.testEvidence` read the whole output.

What this reads is the runner's own count, so it is exactly as good as what the runner prints. These are
indistinguishable from real runs and are certified: a go package whose tests call `t.Skip` or skip under
`-short`, whose `TestMain` exits without `m.Run()`, or that is run with `-list` or with benchmarks only (go
prints the same `ok` line and no count); a `node --test` run where a name or skip pattern, `--test-only`, an
empty file or an early `process.exit(0)` leaves no test to run (node counts the file as one passing test);
a unittest run where every test is an `expectedFailure`, or where an `async def` test in a plain `TestCase`
is counted as passed without its body running (unittest only warns); a cargo doc-test or a `harness = false` target that exits 0 before its assertions (cargo itself reports
`ok`); a chain of suites (`a && b`) where one
ran nothing and another printed a real summary; nested go modules or cargo crates the declared command does
not reach (`rein context` lists nested manifests it can see); a failure a swallowed exit code hides in words
not listed above (`could not compile`, a pipe through `grep`); and a script that deliberately prints a
runner's summary line. A change to what the test command runs (a `package.json` script, a `Makefile` target,
a deleted test) is a change to the code like any other: it demands a review only when it falls in a risk
class or the plan declares one, unlike a change to `flow.config.json`. A project that needs more than the runner's word declares `gate.testEvidence` on
output that carries a real count (`go test -v`, `-json`) and keeps its exit code.

A full gate run with `--no-render` on a project that asks for a rendered verification is recorded as such, and
`rein status` on that tree says `ran with --no-render: nothing was rendered`. A gate that cannot write its log
says `this run could not be recorded` and `rein status` finds no evidence of it. A tracked file hidden from git
(`update-index --assume-unchanged` or `--skip-worktree`) is still part of the tree's identity and of the change:
an edit to it (content, mode, or the file replaced by something else) is classified for risk and must be
reviewed like any other; where `core.sparseCheckout` is on, a
skip-worktree file that is absent is taken as left out by the sparse checkout, not as deleted (its absence still
moves the tree's identity, and a committed deletion is classified like any other). An untracked repository inside
the tree (a clone dropped into it, not a submodule) is part of the tree's identity, HEAD and working tree; its
files are not classified for risk, because they are not part of this repository's change, what it ignores is
left out as in the outer tree, and when git cannot read it the tree has no identity (status cannot tell).

**Review.** Required per `review.required` read from the base (see "Risk"): `approved`, `stale`,
`not_approved`, `missing`, `undeterminable` (exit 126). A review that exists must be current whether or not
it was required. A change that edits the policy keys needs a review whatever the new value says.

**Several repos.** `rein status --change X` on a plan that names other repos exits 1 naming the repos it did not
judge, unless each is given as a root (`rein status <root> <root>...`); the weakest result wins.

**A repository with no upstream reference.** With no remote, HEAD on the tip of the only branch (or of the
declared integration branch), git cannot tell the commits that are the change from the history they sit on, and
uncommitted work on top does not change that. REIN does not guess: `rein gate`, `rein status` and `rein review`
exit 126 (`no start of work is recorded`) until the commit the work started from is named once, with
`rein gate --base <sha>`. REIN records it in `refs/rein/start` and judges everything since it, committed or
not; `rein status` says `base: the start of work recorded in refs/rein/start`. A later `--base` (HEAD included)
is refused, because it would hide what lies in between. The start moves forward only when the evidence stands:
after a full `rein gate` passes, or an APPROVED review is recorded, on a clean commit whose `rein status` is
0, that commit becomes the start (it is history now, the way a merged commit is). `rein gate --tier task
--base HEAD` on a dirty tree is still taken: a task gate certifies nothing. Working on a branch off the
integration branch needs none of this.

**What naming the start does not prove.** REIN cannot verify the commit somebody names, or who named it: an
agent can name a commit that comes after its own risky commit, and that commit is then never judged. So the
naming is never silent and never self-serving. The gate that records the start prints `base: the start of work
was named with --base (<sha>). REIN cannot verify who named it or why: nothing committed up to that commit was
judged` and does not move the start in that same run. The named commit is kept in `refs/rein/start-named`, and
every `rein status` repeats that line (`review.namedNote` in `--json`), also after the start has moved and
after any review is approved: a review judges the work after the named commit, never what was committed up to it.
The line stays for as long as that ref exists; deleting it is the repository owner's decision, not REIN's. If the recorded start stops being an ancestor of
HEAD (an amend or a rebase of it), a start has to be named again, with the same note. Whoever decides on a
`rein status` from such a repository reads that line; a remote, or a branch off the integration branch, is what
removes the need for anybody's word.

A repository with a single commit and uncommitted work has no older commit to name, and `--base HEAD` is
refused: commit the work, then name the first commit (`rein gate --base <first sha>`).

### What an attestation does not cover

Everything REIN records is a local attestation: it says what ran here, on this tree, not that a pipeline
certified it. It is bound to the tree identity above and to nothing else: git-ignored files, the process
environment (`SKIP_*`, credentials, `PATH`), installed toolchains and external services (databases, APIs) are
not part of it. REIN does not replay a pass to paper over this: every `rein gate` runs, there is no result
cache, and a pass in the log answers only a `rein status` on the identical tree. A review binds the files it
declares and the changed files; an interaction with code the reviewer did not declare as context and that lies
outside the plan `Paths` is covered only by the certification of the composed candidate.

Not attested either, and stated so nobody reads more into an exit 0:

- **What git itself does not record.** Permission bits other than the executable one, ownership, timestamps,
  extended attributes and empty directories: a `chmod 444`, a `touch` or a `mkdir` of an empty directory leaves
  the tree identity as it was, for a tracked file and for an untracked one alike. With `core.fileMode=false` git
  ignores the executable bit of a tracked file, and so does the identity. On a file system that does not
  tell upper case from lower case (macOS by default, `core.ignorecase=true`), renaming a TRACKED file by case
  only with `mv` (`Helper.py` to `helper.py`) leaves `git status` clean and the identity as it was, although a
  case-checked import of the old name now fails; a commit made from that tree still carries the old name, which
  is what was gated. `git mv` records the rename, and an untracked file renamed this way is seen.
- **REIN's own untracked `.rein/`.** State REIN writes under `<root>/.rein/` (reviews, ship state) is left out
  of the tree identity and REIN does not ignore it for you: until `.rein/` is in the project's `.gitignore` (or
  `.git/info/exclude`) `git status` shows `?? .rein/`. A file under `.rein/` that the project TRACKS is code
  and counts.
- **The gate log, the review episodes and local refs are files of this machine.** The log
  (`~/.claude/rein/verify/log`), `.rein/reviews/*/episode.json` and `origin/<branch>` refs can be written by
  whoever can write the checkout, the agent being judged included: a forged line reads like a real one. REIN
  attests, it does not authenticate. The only authority is a certifier the project declares
  (`gate.certifier`), which is asked about the exact commit.

## Supported stacks

| Stack | Detected by | Verification |
|---|---|---|
| 🐍 Python | `pyproject.toml`, uv / poetry | pytest · ruff · mypy |
| 🟨 Node / TS | `package.json`, pnpm / npm / yarn / bun | vitest or jest · eslint · tsc |
| 🦀 Rust | `Cargo.toml` | cargo test · clippy · check |
| 🐹 Go | `go.mod` | go test · vet |
| 🎨 **Frontend** *(Next, Vite, Astro, SvelteKit, Nuxt, Remix)* | dependencies | **rendered verification** — unit tests alone don't catch "the tests pass but the UI is broken" |
| ☁️ Serverless / infra | `serverless.yml`, `sst.config.ts`, `*.tf` | `plan` / `validate` — **never deploy** |
| 📦 Monorepo | sub-projects one or two levels down, no root manifest | two or more candidates are reported — **it never picks one for you**; exactly one candidate is resolved directly with its path carried (`cd <dir> && ...`) |

> **A resolved command is an inference until something runs it.** `rein gate` executes each one
> and reports what happened, distinguishing *"the binary is missing"* (a **setup** problem, exit 126) from
> *"the suite ran and failed"* (a **code** problem, exit 1) — conflating them sends you to the wrong file.

---

## Operational limits

- **It needs Orca.** REIN's delegated lanes have no runtime of their own: the `rein ship` loop refuses to run outside an Orca terminal (`--detach` opens one; `--dry-run` runs nothing), and `quick`, `done` and `answer` call Orca; `context`, `plan`, `env`, `gate`, `status` and `review` do not. `plan --check` needs no Orca terminal either, but as a last resort, to resolve a task's `Repo:`, it asks Orca for its repo list (`orca repo list`); without Orca that lookup just finds nothing.
- **The audit finds real defects but is no safety net.** In the v1 loop, 8 of 9 runs used all 3
  review rounds and the last round still found a real blocking issue in 4. In 2026-10 it missed a
  platform-scope defect in both audits that saw it, and a single fix round fixed 1 of 3 real defects.
  The evidence format of a BLOCKING is checked; its truth is not.
- **Some guardrails are only told.** Editing `~/.claude` or `~/.codex`, or a repository nobody
  watches, is forbidden in the brief and never checked: Rein has no sandbox. What it checks
  (gate config, test setup, watched checkouts) it detects when the task ends; it does not prevent
  the write.
- **INCONCLUSIVE asks more in JavaScript repos.** Failing tests are read from pytest's summary; a red
  vitest or jest suite cannot be rechecked test by test, so it goes to the owner instead of
  a worker.
- **The outside-writes guard is git-based.** It sees what git sees in the watched checkouts: ignored
  paths, files outside any repo and writes that were reverted before the end of the task are
  invisible, and a commit swept in by another identity is only flagged as unresolved. The rest is the
  owner's judgement.
- **A Python or Node project with a changed file of another language still selects no tests.** The mapper
  answers for Python and JS/TS sources only; a changed `.rs` or `.go` file in such a project selects nothing, as
  before. Declare `gate.affected`, or run plain `rein gate`.
- **A zero-test run is judged per runner output.** The gate records a `test` slot that ran no test (`running 0 tests`
  from cargo, `no test files` from go) as `zeroTests: true`: for cargo and go the gate is red (the exit code never says it), for jest, vitest and pytest (read only from their summary lines, at the start of a line) it stays green; `rein status` does not stand on either. A chained
  command (`pytest && cargo test`) is judged zero-test only if the cargo part reports zero; jest and pytest outputs are
  unchanged. `rein quick done` labels such a run `verdict: unproven` (exit 1), not `setup`.
- **A repo with a remote but no `origin/HEAD` has no integration branch.** It resolves `unresolved`: declare
  `gate.integrationBranch` or run `git remote set-head origin -a`.
- **Help is short.** `rein --help` says in a few lines what each command does and names its main flags; the
  CLI block above has every flag (`gate --only/--timeout/--render/--browser-tools/--url/--change/--no-render ...`).
  `rein <cmd> --help` prints that command's usage and runs nothing.
- **The hook and auditor checks have edges.** Only `commit-msg` is re-run. The auditor is checked for protected config and writes outside its worktree
  (and, in ship, in the run's other worktrees), not for other edits inside its own.

See [project decisions](decisions.md) for why, and the
[v2 design](superpowers/specs/2026-10-17-rein-v2-orca-design.md) for how.
