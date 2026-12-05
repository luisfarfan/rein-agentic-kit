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
                 # targeted checks while iterating). When it is exactly a command the task gate just
                 # ran for real (no cache hit, no reused evidence) on the same tree state and gate
                 # env, that step's result is reused ("verification reused gate step <slot>");
                 # every rejection of a candidate step is logged.
                 # each repo's full gate (whole suite) runs once, after its tasks, before the
                 # audit and the re-audit. A red full gate is PASS, FAIL (its failing tests still
                 # fail alone: a GATE<n>-<repo> fix task) or INCONCLUSIVE (you decide).
                 # Gates run in the background: the loop keeps handling workers, gates and
                 # answers meanwhile. taskTimeoutMinutes covers a task's gating too.
                 # Resumes from <root>/.rein/ship/<change>.json. --dry-run prints every orca call
                 # and runs nothing. Never pushes, merges or deploys.
                 # --agent alone uses that agent's default model; --model needs --agent.
                 # Exit: 0 shipped and approved · 1 failed tasks or rejected audit
                 #       2 usage · 126 preflight or environment (e.g. not in an Orca terminal)
                 # --detach opens a new Orca tab "rein ship <change>" that runs the loop and
                 # returns; refuses if that tab is already live. Not combinable with --dry-run.
                 # --allow-temp-root: run with a plan root that a reboot would wipe (see below).
                 # Rings the terminal bell when a gate opens and when the run ends, so Orca
                 # notifies you from a background tab. If Orca restarts mid-run (an update),
                 # it waits up to 10 minutes for Orca and resumes by itself, up to 3 times.
                 # A gate the project's execution engine did not admit (gate.execution queue
                 # timeout) waits and re-runs by itself: same worker attempt, no retry spent,
                 # 30 s doubling to 5 min, within ship.admissionWaitMinutes; then an `admission`
                 # gate asks you with the diagnostic. The wait survives a driver restart.
rein ship <change> --status [--root <plan repo>]
                 # where the change is: implemented → reviewed → queued → verifying → integrated
                 # (→ published, only when the project's queue reports it), per repo and overall
                 # (the least advanced repo). Asks `<gate.integrationReady> status <change>`; when the
                 # queue cannot say (exit 78) or there was no handoff, only the change's commits being
                 # in origin/<gate.integrationBranch> prove `integrated`: the head the run ended with
                 # (never the worktree's HEAD now, never one equal to the change's base). Updates the ship state when
                 # no driver runs it. The driver's end and `rein watch`'s FINISHED say the same.
rein ship <change> --stop-wait [--task <id> | --repo <name>] [--root <plan repo>]
                 # stop the automatic capacity waits of a running driver (all, one task's, or one
                 # repo's full gate): each becomes an `admission` gate at once (a task's: retry |
                 # skip; a repo full gate's: retry only).
rein answer [<change>] ["<text>"] [--gate <id>] [--root <plan repo>]
                 # No text: list the owner gates a running ship is waiting on (question,
                 # options). With text: resolve one (option gates take one of their options,
                 # case-insensitive). Never touches the ship state; the driver picks it up. From inside
                 # another Orca terminal (which Orca fences) the answer is queued under
                 # .rein/ship/<change>.answers/ and the driver applies it within ~15 s.
                 # Exit: 0 ok (listing with nothing pending prints `no questions pending` and is still 0) ·
                 # 1 Orca error, or text given with no question pending · 2 usage (ambiguous or invalid)
                 # A listing also prints `status:` lines for automatic capacity waits: not questions.
rein watch <change> [--root <plan repo>] [--once | --timeout <seconds>] [--skip <id,id>]
                 # block until the run needs you: prints PENDING <gate> for every open gate
                 # on its first poll, then QUESTION <gate> (full text, options) for new ones,
                 # FINISHED (audit result, task statuses) or STOPPED (driver not running), then
                 # exits 0. Untimed, the whole wait costs no model turn. Whether its exit
                 # resumes an agent is the host's contract (SHIP-WATCH.md). Nothing is hidden across restarts.
                 # --timeout (0 < seconds <= 300): WAITING/exit 0 after that polling window,
                 # followed by a `status:` line per automatic capacity wait (nothing to answer).
                 # For hosts that cannot hold a long command: never loop on it.
                 # An in-flight Orca/process probe retains its existing subprocess timeout.
                 # An unresolved driver-liveness grace finishes before WAITING, even beyond
                 # the window; restarting windows must not postpone STOPPED indefinitely.
                 # Questions/completion take precedence over WAITING, including at the deadline.
                 # --skip hides deferred gate ids (FINISHED/STOPPED/new gates still wake it).
                 # --once polls once: exit 1 if nothing pending · 126 Orca cannot be asked · 2 usage
rein accept-outside [--root <plan repo>] (--path <abs path> | --commit <sha> | --hook <sha>)...
                 # ship: record, in <plan repo>/.rein/outside-accept.json, that a change in a watched
                 # checkout is another session's work, so no task of that plan is held for it.
                 # Verified when each task is judged, and logged (see "Writes outside the worktree")
rein done <change> [--root <plan repo>] [--native <manifest.json>] [--dry-run] [--yes] [--push]
                 # --native: explicit native/multirepo closure without Ship state. Reuses checks
                 # and current registered review/evidence; no QA rerun. No --push. See native-closure.md.
                 # close a finished change: remove its Orca worktrees, close the "rein ship" tab,
                 # archive the openspec plan (local commit on the plan repo's current branch; its
                 # folder must be committed), archive the ship state. Removes NOTHING if any
                 # worktree is dirty, a main checkout, or has commits (HEAD or its branch) not in
                 # origin/<base>. Gitignored files that would be lost are listed and need --yes,
                 # except gate.regenerable ones. Each removed worktree then runs gate.cleanup.
                 # Ship phase=done is execution completion; explicit unapproved/rejected/skipped
                 # audits block closure. Legacy states without audit_result report approval unknown.
                 # --push (opt-in) pushes ONLY the archive commit, from the plan repo, to the branch
                 # of the same name (hooks run). It is a blocker, found before anything is removed,
                 # when the upstream has another name, there is no remote branch, or other local
                 # commits are ahead. It NEVER pushes main, master or qa, in any repo: there the
                 # change still closes and the exact
                 # `git -C <repo> push <remote> <sha>:refs/heads/<branch>` is printed.
                 # Exit: 0 closed · 1 blockers · 2 usage · 126 Orca error or a rejected --push
rein quick "<sentence>" [--repo <name>] [--base <branch>] [--here [--dirty-ok]] [--agent <id> [--model <m>]] [--linear <id>] [--allow-config <path,...>]
                 # hand a small change to a cheap agent chosen by quota, in a tab you talk to.
                 # Default: its own worktree off the integration branch (gate.integrationBranch, else the
                 # remote's default branch; refuses when that is ambiguous; --base names one). Prefers origin/<base> after a fetch; if the fetch fails it
                 # uses the stored origin/<base>, or the local branch when there is none, and says so.
                 # --here uses the checkout you are in, on its current branch (--dirty-ok if it has
                 # uncommitted work). --allow-config: the gate config this task may change.
                 # Never pushes or merges. Exit: 0 started · 1 failed · 2 usage · 126 environment
rein quick ask "<question>" [--replaces q1]
                 # run by that agent when it needs the owner: the question goes to .rein/quick.json;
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
                 # (no sign of work ship.stallMinutes after launch); prints it, exit 0. --once exits 1
                 # when nothing is pending and lists what was told and is still open as STILL OPEN
rein quick report "<text or file>"
                 # run by that agent when it finishes: its report, kept in .rein/quick.json
                 # (and .rein/quick-report.md); `rein quick watch` prints it (REPORT)
rein quick allow-config <path or quick-<slug>> <path,...>
                 # grant --allow-config to a quick already running and tell the agent. Exit: 0 · 1 no
                 # task · 2 usage · 126 recorded, agent not reached
rein quick resend [<path or quick-<slug>>] [--terminal <handle>]
                 # type the task's brief into the agent's terminal again (e.g. after a startup dialog
                 # swallowed it). Exit: 0 sent · 1 no quick task · 2 ambiguous · 126 Orca
rein quick done [--accept-outside] [--accept-path <abs path>]... [--accept-commit <sha>]... [--accept-hook <sha>]...
                 # run by that agent on "listo": lint/typecheck plus the tests the change reaches
                 # (gate.affected), stopping at the first failure, with gate.env and the gate cache;
                 # a risky path runs the full suite instead, then an audit. Never commits or pushes.
                 # --accept-outside: the owner has checked uncertain activity in another checkout.
                 # --accept-path / --accept-commit (repeatable): the owner's registered exit for a REAL
                 # change in a watched checkout that is another session's.
                 # --accept-hook <sha> (repeatable, 7+ chars): the commit's pre-commit hook could not be
                 # re-run by Rein (see "Guardrails") and you ran it by hand. Logged by commit.
                 # Exit: 0 green · 1 red or unresolved outside activity · 2 no quick task here ·
                 #       126 setup (not a verdict)
rein quick close [<workspace path or quick-<slug> name>] [--dry-run] [--yes]
                 # remove the worktrees of finished quick tasks (all when no argument) and their
                 # records, only if clean and integrated into origin/<base>; blocked ones are kept
                 # and listed. A --here task only loses its record. Run it from outside the worktree.
                 # Exit: 0 · 1 blockers · 126 Orca
rein migrate-config [root] [--write]
                 # v1 -> v2 flow.config.json: drop models/limits/worktree, add `ship`.
                 # Prints a diff; writes only with --write
rein doctor [root] # 🩺 start here: stack, resolved commands, and the source of each
                 # --json: {"version", "pluginRoot", "project", "plan", "verifyState", "ledger"}
                 # text mode also lists the agent rule files (AGENTS.md, CLAUDE.md, .claude/rules/ ...) and
                 # flags the ones that exist only in this checkout (not committed at HEAD)
rein detect      # resolved stack + commands as JSON (config > task runner > autodetect), plus what the
                 # project has around REIN (`boundary`: CI, hooks, queue; `agentFiles`), the
                 # `integrationBranch` ({name, source: config | remote-default | current | ambiguous}),
                 # what was `verified` per command slot and an `unknown` list ({what, consequence}),
                 # e.g. nested manifests the test command does not reach. Read-only: nothing is run.
                 # `capabilityScope` separates tools on this machine from what this repo has. No `graphify`,
                 # `serena` or `codegraph` probes.
rein tasks       # the plan, parsed (--change <name> for openspec, --source, --path)
rein route assessment.json --agent codex  # evidence-backed advice; no dispatch
rein discover-check report.json --root .  # check cited evidence; read-only
rein context     # detect + plan in ONE round-trip
rein verify      # actually RUN each resolved command and report the truth — an inference is not a fact
                 # exit 0 when every command could be INVOKED, even if a suite ran and failed
                 # rein verify [root] [--plan] [--change <name>] [--repo <name>] [--only slot,slot]
                 #             [--timeout <seconds>] [--json]
                 # --plan: run each TASK's own Verification before implementers are paid. A task with
                 # several lines, a test target or a `[full]` line runs every task-tier line (`parts`);
                 # `[full]` lines are listed (`full`), not run
                 # Failing is fine (the work does not exist yet); proving NOTHING is not —
                 # a missing test module or a selector matching zero tests exits non-zero.
                 # --change <name> picks the change exactly as `rein tasks --change` does; an unknown
                 # change (or none named in an openspec tree) is an error, exit 2 — never an empty green
rein gate        # ✅ did they PASS — 0 green · 1 the code is wrong · 126 the environment could not run them
                 # runs only lint, typecheck, build, test (never testOne or custom slots), cheap
                 # first; the first slot that does not pass stops it, the rest report `skipped`.
                 # An optional `testIntegration` command (integration/e2e suite) runs last;
                 # --unit-only leaves it out and drops the browser-render demand -- unless
                 # --tier full is also given: then full wins and testIntegration runs.
                 # A slot that passed on the same tree state (HEAD, git status, diff, untracked
                 # files), command and gate.env is reused and printed `cached` (--no-cache: run
                 # anyway); failures, timeouts and setup problems are never stored. Cache:
                 # $REIN_CACHE_DIR or ~/.cache/rein. Each slot's timeout is 2x its slowest recent
                 # pass (2-30 min); before it ever passed, --timeout or ship.gateTimeoutSeconds.
                 # --tier task --base <ref>: lint, typecheck and only the tests the change since
                 # <ref> reaches (see gate.affected); --tier full: every gate slot plus
                 # testIntegration. Both are command gates (no browser-render demand), unless
                 # --keep-policy (a verification task's task tier) keeps it. --json also reports
                 # `envDigest`, a digest binding the report to the gate env without its values.
                 # --require-review also demands a current APPROVED review episode (--change).
                 # rein gate [root] [--only slot,slot] [--timeout <seconds>] [--json] [--no-cache]
                 #           [--run-evidence <dir>]
                 #           [--repo <name>] [--env-root <plan repo>] [--change <name>]
                 #           [--render <evidence.json>] [--browser-tools <t1,t2>] [--url <dev-server url>]
                 # (--only, --timeout, --json, --change, --render, --browser-tools, --url are not in --help)
                 # --task-verification (ship passes it): the caller runs the task's own Verification, which
                 # gate.taskTest: affected lets stand in for the whole-suite test step (see "Declared verification")
                 # A malformed gate.alwaysRun / gate.areas / gate.taskTest is exit 126 naming the key; nothing runs
                 # --run-evidence <dir> (ship passes it): a repo whose global cache is off reuses a pass
                 # kept in <dir> for at most 6 h; --no-cache disables it too (see "Run evidence")
rein gate-log <change> [--root <plan repo>] | --path <checkout>  [--json]
                 # every gate a ship run (task and repo gates) ran: tier, slots, time, cached, budget,
                 # gate.env names; kept next to its state, archived by `rein done`.
                 # `--path <checkout>`: the gates `rein gate` / `rein quick done` ran there
                 # (~/.claude/rein/verify/log, or $REIN_GATE_LOG_DIR). Exit 1 when there is no log
rein env [root]  # `export` lines of the worktree's gate.env with its placeholders filled:
                 # `eval "$(rein env)"` gives a shell the env Rein's gates use there
                 # [--repo <name>] [--env-root <plan repo>]
rein plan-check <plan-file> [--root <plan repo>] [--gate] [--tasks T001,T002]
                 # mechanical findings on a drafted plan's own text, as JSON. Always exits 0 (it runs
                 # inside the planning skill); `--gate` exits 1 on a BLOCKING finding (126 when the
                 # file cannot be read), which is how `rein ship` refuses a bad plan. `--tasks` scopes
                 # it: a finding pinned to a task nobody will execute cannot stop the run, one with no
                 # task id is plan-level and always counts. A task's Verification is looked up in its
                 # Repo: the plan root (--root, else the plan file's checkout), plan.repos, the plan
                 # root's sibling directory of that name, or else the repo registered in Orca
rein role <name> # ✅ one role's operating profile (planner|implementer|reviewer) as markdown
rein next        # ✅ the gate: is there a task to claim, and may it be
rein close T001  # tick a checkbox deterministically — no agent hand-edits the plan
rein review      # record / check a verdict bound to a code state (record|check); record refuses
                 # a BLOCKING that is not confirmed (file:line, expected, observed,
                 # evidence, breaks): a suspicion is IMPORTANT; a red gate is no finding.
                 # `record --base <ref>` binds the verdict to the files that changed since <ref>
                 # (see "Review coverage"); `check [--base <current base>]`: exit 0 current, 1 not,
                 # 126 when the files that need review cannot be determined
rein status [root] [--change <name>] [--base <ref>] [--json]
                 # what evidence stands for the tree as it is now, and its provenance. Read-only: it
                 # runs nothing and writes nothing (see "Evidence status"). Exit 0 it stands, 1 something
                 # is missing or stale (a plan's `Verification [full]:` command no gate attested on this
                 # tree is named and exits 1), 126 it cannot be determined
rein token-report # what a run really cost, per agent and per model
rein token-report --sessions [--days N | --since ISO] [--json] [--findings-only] [--save F] [--compare F] [--case ID]
                 # how REIN and native sessions were used, with findings (see "Usage measurement")
rein token-report --prune DAYS [--yes]  # count (or delete) REIN's own records older than DAYS
rein ledger      # history across projects, with deltas vs a marked baseline (--json: {"runs": [...]},
                 # {"runs": []} when there is none yet; without --json an empty ledger is a text line, exit 0)
rein baseline    # mark the run everything is compared against (mark|show|clear)
rein benchmark startup [--profile default|lean|both] [--source <dir>] [--model <m>] [--max-tokens <n>] [--json]
                 # what a fresh Claude worker loads before its brief, per ship.launchProfile: one `claude -p`
                 # reply per profile (Haiku, on your subscription). Exit 0 · 1 over --max-tokens (30000, lean) · 126
```

`rein serve-probe` (start a dev server, wait for its URL, tear it down) is
an available helper for preparing a rendered verification (`--start --pidfile <p>` / `--stop --pidfile <p>`,
`--command <c> --url <u> [--timeout N] [--cwd <dir>]`); no gate or skill calls it automatically today (the
gate reads evidence from `--render`), and it is not listed in `rein --help`.

> **The rule that separates them:** if it's a *parse*, a script does it. If it's a *judgement*,
> an agent does it. Deterministic checks complement the agent's judgement.

---

## Configuration

Everything is optional. Drop a `flow.config.json` at your project root (or at the plan root; see "What the plan root passes on" below); what you omit is autodetected, and this
file always wins. [`plugins/rein/flow.config.example.json`](../plugins/rein/flow.config.example.json) annotates most keys
(not `commands.testIntegration`). `rein migrate-config` rewrites a v1 file.

**Precedence:** `flow.config.json` › task runner (`justfile` / `Makefile` / `Taskfile` / `mise`) ›
autodetection. A project that already declares how it is built is never second-guessed.

| Key | Default | What it does |
|---|---|---|
| `stack`, `subtypes` | detected | Force the stack (`python`, `node`, …) and its subtypes (frontend frameworks) |
| `subproject` | `""` | Monorepo only: the sub-project every command resolves in. Set it for a monorepo with several candidates (Rein reports them and does not pick); with exactly one sub-project it is resolved for you |
| `commands.test` · `testOne` · `lint` · `typecheck` · `build` | detected | The gate slots. `testOne` takes `{target}` (a test file or id) |
| `commands.testIntegration` | unset | Integration/e2e suite: runs last in a full gate; left out by `--unit-only` (unless `--tier full` is also given) and by task gates |
| `commands.serve` | `""` | How to start the dev server for rendered verification (always wins over the `package.json` lookup) |
| `plan.source` · `plan.path` | detected · `""` | `openspec` (`openspec/changes/<change>/`) or `tasks-md` (a plain `tasks.md`) |
| `plan.repos` | `{}` | Cross-repo plans: where each task's `Repo:` is checked out (name → path, relative to the file). Used by `rein plan-check`; unset: the sibling directory, else the repo registered in Orca |
| `tracker.kind` | `none` | Reported by `rein doctor`; the plan's checkboxes are the state (Rein does not sync an external tracker) |
| `verify.mode` | `auto` | `auto` picks `rendered` for frontend subtypes, `plan-only` for infra without a test command, else `unit`. Asking for *less* than detected needs `verify.until: "YYYY-MM-DD"` and stops applying after it |
| `verify.url` | detected | Dev-server URL for rendered checks (e.g. an app under a subpath) |
| `ship.claudeWeeklyThreshold` | `60` | Claude weekly usage % above which implementation goes to Codex |
| `ship.brakePercent` | `90` | Session or weekly usage % at which a provider is braked in ship and quick; number >0 and <=100. At `100`, usage below 100% is allowed. Invalid values keep the default |
| `ship.maxConcurrentWorkers` | `3` | Live workers at once, in this run |
| `ship.hostMaxWorkers` | `4` | Live agent workers (implementers and auditors) at once on this host, across every `rein ship` run: each holds a lease in `$REIN_STATE_DIR/workers` (else `${XDG_STATE_HOME:-~/.local/state}/rein/workers`). A driver is alive while it holds the `flock` of its own owner file there (released by the kernel however the process ends, so a reused pid never keeps a dead lease); a dead driver's leases are reclaimed at once, even while the Orca agents it started still run, until that run is resumed and records them again. A registry Rein cannot use opens a `host_registry` gate (`continue` without the cap for this run, or `stop`). A task with no free slot stays pending, with `status: ... waiting for a host worker slot (n/N in use by: ...)` in the driver output, `rein answer` and `rein watch`: no question, no attempt spent. The env `REIN_HOST_MAX_WORKERS` overrides it; `0` = unlimited. Gates and suites are not counted (the execution engine admits those). `rein quick` launches its agent through Orca directly and holds no lease |
| `ship.lanesPerRepo` | `1` | Worktrees per repo a run may use at once (1–8). `1`: one task of a repo at a time, as always. Above 1, a task whose plan declares `Paths:` may start in an extra worktree (a *lane*) while other tasks of its repo run, when every task in flight there also declares `Paths:` and none overlaps (globs compared by their literal prefix: any doubt is an overlap). Verification, Human review, `Gate config:`, audit/gate fix tasks and tasks without `Paths:` always run alone on the repo's own worktree (the *trunk*), where the change is integrated, repo-gated and audited. A lane starts at the trunk's exact HEAD; once its gate is green and the trunk is quiet (no worker, no gate there), Rein merges it deterministically (`--ff-only`, else `--no-ff`), after keeping the lane head under `refs/rein/lanes/<change>/<task>/…`. A dependent starts only after the merge. Work that changed the same files as something merged since is never merged automatically: the task runs again alone on the trunk, starting from those kept commits (no retry spent). Uncommitted lane changes are a red of the task. A merge git refuses opens a `landing` gate (`retry` · `skip`). With lanes, the brief's gate env is evaluated where the worker runs, so a `{worktree}` placeholder (a per-worktree test database) differs per lane. At the end, idle lanes are removed through Orca (never forced); one with uncommitted files is left as it is and reported. `maxConcurrentWorkers`, `hostMaxWorkers` and the quota brakes still bound every start |
| `ship.maxRetries` | `2` | Fresh workers a red task gets before the owner is asked (`retry_exhausted`). A worker that fails exactly as the one before it (same failure once ids, shas, timings and temp paths are set aside) asks at once: another worker would meet it again, e.g. the guard's "wrote outside its worktree" about a commit in another checkout. The question says what a worker cannot do (`rein accept-outside` …); the text a retry is given has no colour codes |
| `ship.maxAuditRounds` | `2` | Audit + fix rounds. When it runs out with blocking findings the gate offers `fix` (one more round), `accept` or `reject` |
| `ship.taskTimeoutMinutes` | `45` | Wall time per task (its gating included) before a `timeout` gate opens |
| `ship.admissionWaitMinutes` | `120` | How long a task or repo gate the execution engine did not admit (queue timeout, exit 75) keeps re-running by itself (30 s doubling to 5 min, same worker attempt, no retry spent, no worker slot held) before an `admission` gate asks you with the diagnostic; `0` = ask at once |
| `ship.stallMinutes` | `10` | A worker or quick agent with no sign of work (no commit, edit or question) that long after launch asks the owner; `0` = never |
| `ship.trustProbeSeconds` | `30` | Startup dialogs, below. Must be positive: `0` or a bad value keeps the default |
| `ship.launchProfile` | `default` | `lean`: before a Claude **implementer** starts in an existing worktree, Rein puts a `.claude/settings.local.json` there that turns your user plugins off and denies the tools a worker never uses (Agent, Artifact, Workflow, Skill …; never ToolSearch). Measured: 59.0k → 21.2k tokens of startup context, re-read on every turn. Only where git ignores the file; the owner's own file is put back before the audit (auditors always run on the default) and when the run stops. The first worker of a repo starts on the default (Orca creates its worktree at launch). Check it with `rein benchmark startup` |
| `ship.reviewDir` | `""` | Where a `Human review` task's `review-<task>.md` goes, relative to the plan root. Default: `openspec/changes/<change>/`, else `.rein/review/<change>/` |
| `ship.gateTimeoutSeconds` | `900` | A gate slot's timeout until that slot has passed in the repo; after that, twice its slowest of the last five passes, between 2 and 30 minutes. Raise it for a slow suite |
| `ship.largeChangeFiles` | `25` | A ship change touching more files than this gets an Opus audit |
| `ship.riskyPaths` | `["**/auth/**", "**/payments/**", "**/migrations/**"]` | Globs that route the audit to Opus; in `rein quick done` they are what makes it run the full suite and an audit |
| `ship.auditExclude` | `[]` | Provider ids (`claude`, `codex`, `antigravity`) never picked to audit a ship change, for a project that allows only some providers. Excluding `claude` also rules out Opus. Without it the audit prefers a provider that did not implement; with `["codex", "antigravity"]` Claude/Sonnet audits even Claude's own work. Ids are case-insensitive; an entry that names no provider (`claude-code`) excludes nothing and the driver warns about it. It adds to the reviewers Orca refused in this run, and unlike those a `retry` never clears it. When every provider is excluded, a `setup` gate asks the owner (`retry` · `skip`); a `retry` of an audit gate reads `ship.auditExclude` from flow.config.json again. An auditor Orca swaps for an excluded provider is stopped, its verdict never read, and the same gate opens. A value that is not a list keeps the default |
| `ship.models` | `{}` | Authorized `"agent/model"` choices per responsibility, in order of preference: `implement`, `escalate`, `audit`, `auditRisky` (see "Model policy") |
| `ship.requireReportedModel` | `false` | Refuse a launch whose model Orca does not report, or is not an authorized one (see "Model policy") |
| `gate.env` | `{}` | Per-worktree environment (below) |
| `gate.execution` | unset | Optional host admission runner for selected commands (below) |
| `gate.integrationReady` · `gate.integrationBranch` | unset · the remote's default branch; the current branch only when the repo has no remote and is not a linked worktree (a remote without a default, or a worktree, is `unresolved`: declare it) | Hand an independently approved change to the project's integration queue (see "Integration handoff"). Declare `integrationBranch` when the project integrates somewhere other than the host's default: with `origin/develop` present and a different default, Rein refuses to guess and says so |
| `gate.execution.cache` · `gate.cacheInputs` | `false` · unset | Opt in to the gate cache in a repo with an admission runner, and declare the ignored inputs and version commands its key hashes (see `gate.execution`) |
| `review.required` | `risk` | `risk`, `always` or `never`: whether `rein status` demands a review. `risk`: only when the change's plan declares `Risk` on some task (a plan was read and declares none: a missing review is shown as "not required (no declared risk)" and does not fail status; with no plan read the risk is unknown, so the review is required). A review that exists must be current whatever the setting. Read by `rein status` only: `gate --require-review` and the drivers enforce what they always did. Any other value is a configuration error (`rein status` exits 126, `rein doctor` shows `CONFIG ERROR`) |
| `gate.fullVerify` | unset | The repo's full verify command(s): a Verification that is one of them is candidate-level: deferred to one run per repo (see "Deferred verification") |
| `gate.heavy` | unset | List of exact commands (whitespace-normalized) the project declares heavy. Like `gate.fullVerify`, a task-tier Verification equal to one is candidate-level; `rein plan-check` suggests `Verification [full]:` for it. No heuristic decides what is heavy. A value that is not a command or a list of commands is a configuration error (exit 126), like the keys of "Declared verification" |
| `gate.alwaysRun` | unset | Command or list of commands (invariant tests) that run in every gate, after the project's own slots and before `testIntegration`, as `alwaysRun#1`, `alwaysRun#2`... A red one is a red gate, named by that slot. A command the gate already runs is not run twice. `--only alwaysRun` selects them (see "Declared verification") |
| `gate.areas` | unset | Object `{path glob: command or list of commands}`. At the task tier (`--tier task`), the commands of every area a changed file (`--base`..HEAD, as the affected tests) matches run as `areas:<glob>#<n>`; no match, nothing extra. With the changed files unknown (no `--base`), every area runs and the report says so. The glob is a plan's `Paths:` glob |
| `gate.taskTest` | unset | `affected`, `full` or `deferred`; acts only at the task tier, on the step that would run the whole project suite. Absent or `full`: as before. See "Declared verification" |
| `gate.affected` · `gate.affectedMax` | detected · `40` | Which tests a task's gate runs (below) |
| `gate.angularIterationMax` | `40` with `commands.testAffected` | Largest Angular selection routed to `commands.testOne` when the repo opts in |
| `gate.prepare` | unset | Command run in the worktree before the first check of a gate that is not answered from the cache (`rein gate`, ship's task and repo gates, `rein quick done`): e.g. generated API clients before typecheck. `{worktree}`, `{repo}`, `{path}`. Its failure is a setup problem (exit 126), not a red gate |
| `gate.cleanup` | unset | Command run once per worktree after `rein done` / `rein quick close` removed it, from the repo's main checkout, with the worktree's `gate.env`: drop what the gates created outside the tree (a test database). Same placeholders. A failure is reported, never undoes the close |
| `gate.regenerable` | `[]` | Gitignored files a worktree's setup regenerates (repo-relative globs, trailing `/` for a folder): `rein done` / `rein quick close` do not count them as lost and need no `--yes` for them |
| `gate.protected` | `[]` | Globs a task may not change unless its own text names them. `flow.config.json` and the config of every task runner a gate command uses are always protected (see "Guardrails"). A plan root's globs apply to every repo of the change |
| `gate.outsideIgnore` · `gate.outsideWatch` | `[]` · `[]` | Writes outside the worktree (below) |

**What the plan root passes on.** In a ship run the `ship` block is read from the plan root. Of the `gate`
block, a repo being judged also takes from the plan root: `gate.env` (the repo's own value wins),
`gate.cleanup` (the repo's own, else the root's), `gate.regenerable`, `gate.outsideIgnore`,
`gate.outsideWatch` and `gate.protected` (the root's globs are *added* to the repo's own, since
protection is policy). Declare `commands.*`, `gate.prepare`, `gate.affected`,
`gate.affectedMax`, `gate.angularIterationMax` and `gate.execution` in the
repository's own `flow.config.json`.

### Plan roots in a temporary directory

`rein ship` keeps its state, gate log and answers in `<root>/.rein/`; a root under `/tmp`,
`/private/tmp`, `/var/folders` or `$TMPDIR` loses all of it on reboot. `rein ship` refuses such a
root unless you pass `--allow-temp-root`; `rein quick` (from a temp checkout) and
`rein plan-check --root` warn.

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
force-refresh mechanism. See the [quota guidance](../plugins/rein/IMPACT.md) and
[observed limits](research/2026-11-01-followup/RESULTS.md).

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
setup); dropping it is `gate.cleanup`'s.

### Tiered gates and the cache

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
  auditor is told the gate was inconclusive and asked whether the change can cause it. `rein gate --tier task --base <ref>` and `--tier full` are the
same two levels by hand. A slot that passed on the same tree state, command and `gate.env` is
reused (`cached`); a failure, a timeout or a setup problem is never cached.

**Verification levels.** Run a directed project command for iteration. Use
`rein gate --tier task --base <ref>` for the affected tests and lightweight checks.
`rein gate --tier integration` runs the configured lint, typecheck, build and full
test commands. `rein gate --tier release` also runs `testIntegration` when configured.
Legacy `--tier full` retains the same coverage as release. Ship still uses its existing
per-task and pre-audit gates. CI, render, and independent review requirements come
from the project policy and still apply.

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
`REIN_EXEC_RUN_TIMEOUT` for that command instead (the older `PROXIMA_EXEC_*` names are still set too). Choose a profile for
`verification` only when the plan's Verification commands are suitable for
direct admission. Use `report` for this slot if those commands already each run
one managed job. Keep any project-local runner scripts in `gate.protected`.

The runner writes a JSON report with `state`, `exit_code`, `queue_s` and `run_s`.
A queue timeout returns `queue_timeout` with exit 75 and zero execution time. A
run timeout returns `run_timeout` and exit 124. Admission failures return
`admission_error` and exit 125. Normal completion reports `passed` or `failed`.
REIN records separate `queueMs` and `runMs` values, includes only execution time
in passing duration history, and treats missing reports and admission failures
as setup failures. A generated affected-test command uses the `affected` slot.
A mapped test using `commands.testOne` uses that slot unless `affected` is declared.
When `commands.testAffected` is configured, `testOne` and `affected` have separate
admission contracts. Declare a broad-work profile such as `heavy` for `affected`, or
`report` when the broad command launches its own managed job.

In a repo with an admission runner the gate cache is **off** unless the repo opts in with
`gate.execution.cache: true`. Then its key also binds what the working tree cannot attest: the
engine each slot runs under (runner argv, its executable by path and mtime, the scripts it names by
content, profile, queue budget), the tools each command starts (path, size and mtime on the gate
env's PATH) and the repo's declared `gate.cacheInputs`:

```json
{ "gate": { "cacheInputs": { "files": [".env.test", "node_modules/.modules.yaml"],
                             "versions": ["node --version", "mise ls --current"] } } }
```

`files` are repo-relative globs of git-ignored inputs (hashed: path, size, mtime, content up to
1 MiB); `versions` are commands whose output is hashed (a failing one disables reuse). A governed
pass is stored only when the runner's report says `passed` with exit 0 and it is not a reuse of
unknown provenance; queue timeouts, failures and admission errors never are (the log keeps
`cacheRefused`). **What it still cannot attest:** ignored inputs nobody declared (other `.env*`,
`node_modules`, `.venv`, generated code), the toolchain behind a wrapper such as `mise run` or
`pnpm` unless a `versions` command shows it, the modules the runner script imports, and the state
of external services (databases, APIs). Opt in only when those are fixed or declared. Reuse of
admitted work by the runner itself (its evidence) is unchanged.

**Run evidence.** In a repo with `gate.execution` and no `cache: true`, `rein ship` still avoids
re-running a check on a tree it has just passed: the driver's gates and the auditor's `rein gate`
get `--run-evidence <state>.evidence`, a directory beside the ship state. A pass is stored there and
reused (`"cached": true, "runEvidence": true`) under the same full key as the cache above (tree
state, command, env, engine, tool fingerprint, `gate.cacheInputs`; a governed pass needs the
engine's own `passed` report), only by a `rein gate` given that directory, for at most 6 hours. The
global cache is neither read nor written for it. It attests no more than the cache does (ignored
inputs nobody declared, wrapped toolchains, external services), and nothing outlives the run. Passes
only: a failure, timeout or setup problem is always seen again. `--no-cache` disables it, and so does
`gate.execution.runEvidence: false`. A repo whose global cache is on keeps using it.

**Where a project's own certification plugs in.** REIN adds no cache or certification protocol of its
own. A pipeline connects through what already exists: `gate.integrationReady` (below) takes the full
certification off this host; `gate.execution` admits each check and may reuse its evidence, with
`REIN_EXEC_*` describing the request; `gate.cacheInputs` says what makes a pass reusable. A worker's own
run is never trusted evidence, so to avoid running it again here, give both runs the same runner and let it
decide whether the earlier evidence still holds.

**Integration handoff.** `gate.integrationReady` is a command prefix the project owns, e.g.
`["sh", "scripts/integration-queue-hook.sh"]`. Rein uses it only as it is at the change's exact base,
when that base is already on `origin/<gate.integrationBranch>` (default: the remote's default branch) and the config and
every script it names are unchanged since: `<prefix> eligible <base>` (exit 0) lets the repo's full
gate before the audit run the task tier from that base, the integration verifying the combined
candidate; after an approved audit (ship) or `rein quick done`, `<prefix> enqueue <change> <review root>`
queues it. When the handoff is unavailable, the driver says why (not configured, malformed, a script
or the config changed since the base, the base not yet published, `eligible` refused with its output
tail) and runs the full gate itself; in `finish`, every repo is handed off and reported, even after
one that could not be.

`<prefix> status <change>` (optional) prints one JSON object: `{"change", "state": waiting | held |
verifying | integrated | failed | stalled | unknown, "base", "candidate", "run", "diagnostic",
"queued_at", "published_at"}`; exit 78 means the verb is unsupported. It feeds the **delivery** state
(`implemented → reviewed → queued → verifying → integrated → published`) that `rein ship <change>
--status`, the driver's end, `rein watch` and `rein quick done` report: approved is `reviewed`, a queue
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
  files), e.g. `"npx ng test --watch=false --include {tests}"`.
- `angular` opts a single-project Angular workspace into analyzed source impact. REIN uses the
  installed TypeScript compiler to resolve imports, re-exports, configured aliases and test mocks.
  It traces local component templates and styles to the specs that exercise their owners.
  It also includes specs that read arbitrary files or launch processes. Run the result through
  `commands.testOne` with the Angular builder's `--include={target}`.
  Literal relative imports of regular, non-symlink JSON files in `public/i18n/` are
  data edges. Editing a translation under that directory requires the full suite.
  A missing comparison base, shared setup, provider change, unsupported Angular build options,
  dynamic application dependencies, unresolved inputs or an unmapped source trigger the full suite.
  File isolation must be explicit. Set `test.options.isolate: true` in Angular 22.
  With Angular 21, set `test.options.runnerConfig` to a local `.mjs` containing only
  `export default { test: { isolate: true } };`. REIN requests the full suite when it cannot
  establish isolation. `gate.affectedMax` limits the selected specs. The existing task diff limit
  applies before analysis.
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
red can no longer pass the task gate. `rein detect` announces this in its `gate.affected strategy` entry, generated
by the same function that decides it. Python and Node answer exactly as before; see the limit under "Operational limits".

An Angular repo can send larger affected selections to a different scheduler profile.
For example, with the following configuration, REIN uses `testOne` up to 16 specs and
`testAffected` from 17 through 320. Both commands receive the complete selection.

```json
{
  "commands": {
    "test": "mise run test",
    "testOne": "mise run test:one -- --include={target}",
    "testAffected": "mise run test:affected:heavy -- --include={target}"
  },
  "gate": {
    "affected": "angular",
    "affectedMax": 320,
    "angularIterationMax": 16,
    "execution": {
      "slots": {"test": "report", "testOne": "report", "affected": "report"}
    }
  }
}
```

The example's mise tasks each launch one managed job and propagate its admission report.
The broader command is a single invocation ending in the target placeholder. The heavy task
must forward every `--include` argument to Angular. Above `affectedMax`,
or when the broader command is required but missing, REIN uses `commands.test`.
Integration and release gates use `commands.test` for the full unit suite.
`rein verify` skips `testAffected` because its synthetic test target cannot exercise
the broader command. Verify it with a task gate that selects a real batch.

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

- **Hooks.** Each commit of the change must pass the repo's own `commit-msg` hook and its `pre-commit`
  hook, both re-run by Rein with the bypass variables removed. `commit-msg` runs on the commit's message.
  `pre-commit` runs in a temporary detached checkout of the commit's parent with the commit's tree staged
  on top. The worker's gitignored folders (`node_modules`, `.venv` …) are given to that checkout as
  **copy-on-write clones** (APFS `cp -c`, or `--reflink` on Linux), so a hook such as lefthook's
  `pnpm exec eslint {staged_files}` finds the tools the worktree has. Nothing the hook writes can reach
  the worker: a write into a clone stays in the clone, and one anywhere else lands in the temporary
  checkout, where it counts as a change (below). After cloning, Rein walks the symlinks of the cloned
  folders (without following them): one whose target, absolute or relative, resolves inside the worker's
  worktree is moved to the same path of the temporary checkout (a clone preserves an absolute link, and a
  hook writing through it would write to the worker); if one cannot be moved safely the hook is
  unchecked. As a last defence Rein fingerprints the worker's worktree (`git status` plus a digest of
  every path it lists) before and after the re-run. If it changed meanwhile, Rein cannot know who changed
  it — the hook through a path it missed, the worker, you, another session — so that commit's hook result
  is **void** (red): "el worktree del worker cambió durante la comprobación del hook (paths…); Rein no
  puede saber quién lo cambió y no tocó nada; revisa esas rutas y vuelve a ejecutar done". It is blamed
  on nobody, and **Rein never restores, overwrites or deletes anything in the worker** — your edits,
  staged changes and new files, large ones included, stay byte for byte as they are. Costs, on APFS: cloning a medium `node_modules`
  (25 000 files, 195 MB) took about 2.6 s; a real pnpm one (17 257 files, 387 MB, 1 298 symlinks) cloned in
  3.0 s and its symlinks were walked in 0.14 s — once per re-run commit. If the filesystem cannot clone
  (another volume, no reflink) Rein does not copy the folders for real: the hook is **unchecked**, and the
  message says why. Three results, never mixed:
  - **red**: the hook ran on the commit's tree and rejected it (the message carries its error lines and
    the path of its full output) — a linter's rejection signal (`1:1 error …`, `file:line:col …`,
    `N problems`) always wins, whatever else the output says — **or** it left the tree changed (an
    autofix such as lint-staged, or any write into the checkout): the commit as made does not pass its
    hook, and the message shows the diff of what the hook would have fixed (amend the commit; Rein
    changes nothing). That includes `Cannot find module`, `ModuleNotFoundError` and `No such file or
    directory`: they are as often the code's own bad import as a missing dependency, and the worker's
    dependencies are already in the clone, so a module that is still missing there is, in almost every
    case, the code's error. The accepted cost: if a Python or Node module is genuinely absent even from
    the cloned dependencies, it shows as red, with its output and log;
  - **green**: it ran and left the tree as it found it;
  - **unchecked**: it could not be run reliably, and only because its tool is unambiguously missing —
    exit 126/127, or a line that is exactly `sh: x: command not found` / `sh: 1: x: not found`, or pnpm's
    `Command "x" not found` (pnpm's `ERR_PNPM_RECURSIVE_EXEC_FIRST_FAIL` alone is not a signal: it also
    prefixes `Command failed with exit code N`, a tool that ran and rejected, which is red) — or because the re-run itself could not
    be made: a timeout (120 s), a root commit, a commit past the newest 25, a git too old for `git hook`
    (< 2.36), no copy-on-write clone, or a symlink that cannot be relocated. Unchecked is never a pass and
    never a red: `rein quick done` exits 1 naming each commit, and the owner, having run the hook by hand,
    answers `--accept-hook <sha>` (logged by commit); ship holds the task in the `outside` gate
    (`accept` · `retry` · `skip`, no retry is spent on it) or `rein accept-outside --hook <sha>`
    remembers the answer for the run. Nothing retries it by itself, and an accept never turns a red green.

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

### Writes outside the worktree (`gate.outsideIgnore`, `gate.outsideWatch`)

**Scope.** When a worker (or quick agent) is launched Rein notes the git state of the other
checkouts **of its task** — for a quick, the checkout of its repo; for ship, those of the repos the
plan's tasks name and the plan root's (found by its real git path). The checkouts of every other repo
Orca knows belong to other sessions and are not watched. A sibling repo a task may really write into
(an update script that reaches into it) is declared with `gate.outsideWatch`, in the task repo's
`flow.config.json` or the plan root's:

```json
{ "gate": { "outsideWatch": ["sibling-repo"] } }
```

(Orca repo names, or absolute directories.)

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
  <plan repo> --path … --commit …` (stored in `<plan repo>/.rein/outside-accept.json`, applied when each
  task is judged) accept exactly those paths and commits, **only if they are real changes at that
  moment**; anything else named is itself a red verdict, and a commit prefix needs 7+ characters. A
  path's identity is its checkout plus its git entry, without resolving a final symlink: accepting link
  `A` does not accept link `B` to the same target. Every other change still counts.
- **Logged** — each acceptance goes to the gate log as `guardAccepted`, with the path's fingerprint or
  the commit and its subject; `rein gate-log` shows it.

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
  "escalate": ["claude/opus"],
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
  configured: only a transcript shows what the provider served (`rein token-report --sessions`). With
  `ship.requireReportedModel: true`, an unverified launch is refused like an unauthorized one, and so
  is a model other than the one asked for when no list applies. It is off by default, because many
  launches report no model. It is fixed when `rein ship` starts, and any value other than `true` or
  `false` launches nothing. With it on, Quick launches nothing, because Orca doesn't report its implementer.
- Quick checks its auditor the same way, and refuses to launch from a bare repository, where there is
  no `flow.config.json` to read. Quick's implementer launch doesn't report what actually started, so REIN can't check it. An explicit `--agent`/`--model` still wins for
  implementation. Every choice obeys `ship.brakePercent`.
- `implement`: above `ship.claudeWeeklyThreshold`, Claude entries give way to the others, which keeps
  that weekly capacity for advanced work. If the list only has Claude entries, only the brake applies.
- `escalate`: when the **same code defect** comes back after a worker tried to fix it, the next worker
  uses this list, but only with measured capacity and within `ship.maxRetries`. The same defect means an
  identical failure in the same check, or a pytest test whose summary line shows its unmet assertion both times; a different one starts the count again, so two
  different flaky tests don't escalate. Infrastructure, hooks, the guard, capacity waits, timeouts and
  failures with no readable cause never count. An identical failure otherwise asks you, as it does
  without this list, when no listed model has measured capacity, when the only ones listed are the one
  that failed, or when the escalated worker meets it too. The worktree and the last failure carry over.
  One test that is flaky in the same way twice still counts.
- `auditRisky`: changes over `ship.riskyPaths` or `ship.largeChangeFiles`, and quick audits. When none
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
| code | an unmet assertion in a test's output or, in `lint`, `typecheck` and `build`, a known tool's finding: tsc, one-line ruff, flake8, pylint, mypy or pyright, an eslint item with its rule, rustc with its code, or a common Go compile error. In `lint`, `typecheck` and `build`, if a known message anywhere in the whole output shows a missing dependency, a tool's own configuration or crash, third-party code or another toolchain version, the check can't be `code`, even if that message is only a warning. A setup message REIN doesn't know can still appear beside a recognised finding | a worker retries, and it counts towards `escalate` |
| infra | only an environment failure (connection, port, DNS, disk, Docker), in any slot, including `build` | the check runs again once, then you're asked |
| unclear | an environment failure beside other errors or elsewhere in the output, a killed or out-of-memory process, a missing tool (exit 127), or no output | you're asked |
| unreadable | the gate's report can't be read, lacks a slot it says failed, or contradicts itself. The checks that can be read don't speak for it | you're asked, unless another check proves the code red |
| unproven | any other failure: an exception, a tool REIN doesn't recognise or a missing dependency. The check rejected the work, but that doesn't prove the code is wrong | a worker retries, but it never counts towards `escalate` |

A repository's full gate follows the same rules. If you're asked there, the gate is `repo_gate_inconclusive`.
A suite that prints connection errors while it passes will ask more often.

### Questions and decision gates

A ship run opens an Orca **decision gate** whenever it needs you; answer with `rein answer` (or
`/rein-answer`), and `rein watch` shows them. The kinds and their options:

| Gate | Opens when | Options |
|---|---|---|
| question | a worker asks, unless it is an operational question the project brief states exactly (below) | free text |
| `retry_exhausted` | a task is red after `maxRetries` | `retry` · `skip` |
| `outside` | the guard left something unresolved: activity outside the worktree, or a `pre-commit` hook it could not re-run | `accept` · `retry` · `skip` |
| `timeout` | a worker passed `taskTimeoutMinutes`, or Orca launched one `ship.models` does not authorize (stopped; its result is never taken) | `retry` · `skip` |
| `stalled` | no sign of work `stallMinutes` after launch | `wait` · `resend` · `retry` |
| `setup` | a worker failed or was aborted on a startup dialog | `retry` · `skip` |
| `task_gate` | a check gave no verdict on the code: the gate exits 126 or passes `taskTimeoutMinutes`, or no check proved the code red and at least one was blocked, failed on infrastructure, is unclear or left an unreadable or incomplete report (see "What a red check proves"). When infrastructure is all there is, the check first runs again once by itself, with no worker and no retry spent | `retry` (the check again on the same work, no new worker) · `fix` (a worker takes it as a real failure) · `skip` |
| `human_review` | a `Human review` task (below) | `approve` · `reject` |
| `repo_gate` · `repo_gate_red` | a repo's full gate could not run / is red | `retry` · `skip` |
| `repo_gate_inconclusive` | a repo's full gate is red for a reason no worker should be sent to fix | `retry` · `fix` · `skip` |
| `audit_exhausted` | blocking findings after `maxAuditRounds` | `fix` · `accept` · `reject` |
| `audit_timeout` · `audit_failed` | the audit timed out / could not run | `retry` · `skip` / `retry-audit` · `accept` · `reject` |
| `audit_guard` | the auditor edited protected config or wrote outside its worktree; its verdict is held | `retry-audit` · `accept` · `reject` |
| `admission` | a gate the execution engine did not admit kept waiting past `admissionWaitMinutes`, or you ran `rein ship <change> --stop-wait` (until then it is a status, not a question) | task: `retry` (wait again, a run now) · `skip` (the task fails); a repo's full gate: `retry` only (never skipped for capacity: the audit needs it) |
| `host_registry` | the host worker registry (`ship.hostMaxWorkers`) cannot be read or written | `continue` (no host cap for this run) · `stop` (nothing new starts) |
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
to check at task level"). When that Verification will not run (prose, refused, no command) or cannot
be invoked outside admission, the full gate decides instead, as before. The full gate (every slot, `build` and
`testIntegration` included) runs only when the task says `Gate: full`. A Verification that is the repo's
own full verification does not make a task's gate full: it is deferred (see "Deferred verification").
Any other `Gate:` value runs the full gate too (never less) and `rein plan-check` reports it.
`Type: manual` Verifications are never run by the driver.

**Human review.** A task with `Human review: true` and no Verification is decided by you alone: no
worker runs. With a Verification, its gate runs first and, when green, you `approve` or `reject`. The
gate writes a review sheet (`review-<task>.md`: acceptance criteria, Verification, files and commits)
in `ship.reviewDir` and the question gives its path.

**Startup dialogs.** A worker with no sign of work `stallMinutes` after launch — at once when Orca
reports it parked on a prompt only a person can answer, or its terminal shows its agent's startup
dialog (Codex's "Hooks need review", a folder-trust prompt) — opens a `stalled` gate that names it.
A worker that fails, or a launch Orca aborts, on such a dialog opens one `setup` question instead of
spending retries against it. When Orca aborts the start (e.g. `agent-hooks-review-prompt`) the question
names the dialog, the repo and the worktree path, and Rein opens a terminal of yours with the task's
agent in that worktree (`orca terminal create --worktree path:<wt> --command <agent>`; Orca does not
close it) where you answer it. Meanwhile Rein probes with a fresh start after `trustProbeSeconds` (30,
doubling up to 16x); the first start that is no longer aborted carries on by itself, with no retry
spent and no second bell. Rein never answers the dialog nor edits the agent's trust settings: the
owner does. A quick agent gets the same `STALLED` notice from `rein quick watch`.

### The project brief and worker questions

Every worker dispatch carries a **project brief**, built by the core (`project_brief.py`) from what the project
already declares: the integration branch (Orca's `worktreeBaseRef`, else `worktree.baseBranch`), the resolved
`commands` (`install`, `test`, `testOne`, `lint`, `typecheck`, `build`, each with where it came from), whether
`gate.env` is declared, and the agent rule files in the repo (`AGENTS.md`, `CLAUDE.md`, `GEMINI.md`,
`.claude/rules/`, ... by name, never inlined). A fact the project does not declare is left out and a project that
declares nothing gets no section, so its brief text is unchanged. At most 40 lines, in a fixed order; a command
too long to show whole is named, never cut. It is in the Ship task spec (also when the brief is typed again after a
startup dialog), in each checkout's lines of the audit spec, and in the first message of a Quick task.

A worker's worktree is a checkout of the base ref, so a rule file that is untracked or ignored in your main
checkout (`CLAUDE.local.md`, local `.claude/rules/`) does not reach it. The brief lists those apart ("Not in your
worktree"), `rein doctor` flags them (`LOCAL ONLY`), and a Ship run says so once per repo in its log. REIN copies
nothing: commit the rule files workers must follow. Orca's own worktree setup script may copy more; REIN cannot see
that, and only counts what the base ref holds.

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

- **`Verification:` lines**, any number, in order. `rein tasks` lists each in `verifications`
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
  `concurrency`, `contract`, `irreversible`.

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
- `Verification [full]:` commands do not run at the task tier: they join the task's `deferred` commands, so the
  repo gate runs each once (after its full gate) or, with `gate.integrationReady`, the certification owns them;
- `rein verify --plan` runs every task-tier line and lists the `[full]` ones; `rein status` reports each
  `[full]` command (see "Evidence status").

`rein plan-check` adds, BLOCKING: a `Risk` token outside that vocabulary; a unit whose tasks name different
`Repo`s; a cycle in the unit graph (U to V when a task of V depends on a task of U); two units with no
dependency path between them whose tasks of one repo declare overlapping `Paths` (same comparison as lanes;
tasks without `Paths` are not compared); a `target` that does not exist in its `Repo`, is not under the
`Paths` of its task or of a task it depends on (transitively: creation is planned), and is not named by a
criterion. Unit checks run only when some pending task declares `Unit`; the others then each count as their
repo's implicit unit. IMPORTANT: a `none` Verification (it never runs; not for `Human review` or
`Type: manual` tasks), `[full]` on a target or prose, and a task-tier command in `gate.heavy`.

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
  full gate just ran uncached on the unchanged tree is not run again. The first red one makes the repo gate red
  (exit 1, with the command's output), a queue timeout waits like the gate, and a command that cannot run is
  exit 126. The log has `deferredRun` (`exit N $ command`) and `deferredReused`. With a handoff
  (`gate.integrationReady`) the repo gate runs the task tier scoped at the base, with `rein gate --tier task
  --defer-full-test`, which skips the test step when the affected selection is the whole suite; the deferred
  commands are not run: they are logged (`certificationOwns`) and kept in the state
  (`certification_deferred`), and the finish summary lists them per repo.
- **Deferred is not passed.** Nothing prints a deferred command as passed: it is either run once by the repo
  gate (the log says so), or listed as "deferred to <repo>'s certification (not yet passed)". A recheck of
  failing tests never touches deferred commands. `rein plan-check` reports a candidate-level Verification as
  IMPORTANT (never blocking): give each task a targeted check (`testOne` or the affected tests) as its own evidence.

### Declared verification

Three optional `gate` keys let a project say what its gates must run. Each is inert when absent (a project
without them gets the same gate, report and log as before). A value of the wrong type or a `taskTest` outside
the three words is a configuration error, not an ignored key: `rein gate` prints `gate: SETUP -- invalid gate
configuration: ...` (JSON: `report.configErrors`) and exits 126 before running anything, `rein doctor` shows
`CONFIG ERROR`, and `rein quick done` stops with 126.

- **`gate.alwaysRun`**: runs in every tier. **`gate.areas`**: runs at `--tier task` for the areas a changed
  file matches (`report.declared.areas.matched`). Both add steps named `alwaysRun#<n>` / `areas:<glob>#<n>` to
  the report and the gate log; they count as gate slots, so a red one is a red gate and its name is in the
  reason. They run under the `gate.execution` slot of the project command they equal, else as a plain command.
- **`gate.taskTest`** acts at the task tier on the step that would run the whole `commands.test` (the affected
  selection says "full"); a selection of specific tests keeps running. `full` (or absent) changes nothing.
  `deferred`: that step is not run locally. The `test` slot is `skipped` with `deferred: {command, to, key}`:
  to `gate.integrationReady` (logged as `certificationOwns`) when the project declares it, else to the full
  gate (`verificationDeferred`), which runs the suite once before the audit. `rein gate` prints `DEFERRED to
  ...`, and `rein status` reports the verification as `deferred`, never `passed`. `affected`: when the task's
  own Verification will run (Ship passes `--task-verification`), it stands in for the whole-suite step
  (`report.declared.taskTest.replacedBy`), which stays owed: the `test` slot is `skipped` with a `deferred` record
  (to `gate.integrationReady`, else the full gate), so `rein status` shows `deferred` until a full-tier pass covers it; with none to run, the whole suite runs and
  `report.declared.taskTest` says why (`applied: false`). The kit does not apply either unless declared.

### The quick lane, end to end

`rein quick "<sentence>"` (`/rein-quick`) is the no-plan path for one small change in one repo.

1. **Start.** Picks the implementer by quota (as ship does; `--agent` overrides), resolves the repo
   (`--repo`, else the one you are in), creates a worktree from `origin/<base>` (`gate.integrationBranch`, else the remote's
   default branch; ambiguous, it refuses; `--base` names it). It tries to fetch first;
   if the fetch fails it uses the stored `origin/<base>` as it was, or the local branch when there is no
   remote one, and says so — or, with `--here`,
   uses your checkout on its current branch, even a local-only one (`--dirty-ok` if it has uncommitted
   work) — launches the agent in a tab and writes `.rein/quick.json`. It snapshots the watched
   checkouts for the guard. Two repos in one sentence: use `/rein:rein-plan` instead.
2. **Talk to it.** The agent asks through `rein quick ask`, never only in its terminal. `rein quick
   watch` (run it in the background) prints what needs you — a **QUESTION**, a **REPORT** (the agent's
   final text from `rein quick report`), **STALLED** (a startup dialog swallowed the brief) — and you
   reply with `rein quick answer`. `rein quick resend` types the brief again; `rein quick allow-config`
   lets a running quick change a gate config file.
3. **Questions.** A question is announced **once**. Until it is answered, resolved or replaced it is
   open, and `watch --once` lists it under **STILL OPEN** (with what happened since — another question,
   a report, a commit — as a hint, never as proof). Later activity never closes a question. It closes
   only by an explicit `rein quick answer` (also typed into the agent's terminal), `rein quick resolve
   [<quick>] --id qN` (you answered in the terminal; the agent is not told) or the agent's own
   `rein quick ask --replaces qN` (the id must be an open question of that quick, else exit 2 and
   nothing is recorded). `resolve` first settles *which quick* — inside a quick, that one; a name
   matching several quicks is ambiguous and needs the path; with none given outside a quick, it needs
   exactly one — and only then the id. `watch` never rewrites a record that is fine.
4. **Done.** On "listo" the agent runs `rein quick done`: lint, typecheck and the affected tests with
   `gate.env`, `gate.prepare` and the cache. Only a change that touches `riskyPaths` runs the full suite
   and then an audit (a size alone does not). The outside-writes guard runs too. It never commits or
   pushes. Exit 0 green · 1 red or unresolved outside activity · 126 setup.
5. **Close.** Once the work is integrated into `origin/<base>`, `rein quick close` removes the clean,
   integrated worktrees and their records (`gate.cleanup` runs per worktree; a `--here` task only loses
   its record; lost gitignored files need `--yes`).

## Which REIN wrote a record

Every record REIN writes names its version, additively: `reinVersion` in the ship state
(`.rein/ship/<change>.json`, the REIN that last saved it), each gate-log line and `.rein/quick.json`;
`rein_version` in a review episode (`.rein/reviews/*/episode.json`, whose other keys are unchanged).
A record without the field (written before) loads as always, and an older REIN ignores it.
`ship_state.load` only reads: an unreadable state raises `ShipStateCorrupt` and stays where it is
(the driver refuses to start a second Run over it; move it aside to start over).

## Review coverage

A review episode binds two sets. REQUIRED: the files that changed between the base and the working
tree, computed by REIN from git (deleted files included; `.rein/` and untracked agent-tool folders
are not changes). REVIEWED: what the auditor declared in `reviewed_files`, changed files and context
files alike (the contract the change consumes, the model it extends). REIN only compares them and never
adds an entry to `reviewed_files`.

`rein review record --base <ref>` adds `base` (the resolved sha), `head` and `deleted_files` to the
episode, and refuses an `APPROVED` that leaves a changed file out, naming it. A deleted file is declared
by name in `--files`; it is stored in `deleted_files`, never in `reviewed_files`. Every other key keeps
its name, type and hash (`reviewed_state_hash` is over `reviewed_files` only), and `schema` stays 1.
**`deleted_files` is provisional**: its name and shape are not yet agreed with the PROXIMA Engineering
queue, which still rejects a change that deletes a file.

`rein review check` recomputes REQUIRED every time (against `--base <ref>` when given, else the base the
episode recorded) and reports `coverage`: `covered`, `incomplete` (a changed file nobody reviewed: stale),
`unverified` (an episode from REIN 2.5.2: no base and no `rein_version`, so nothing was compared; the old
check still applies) or `undeterminable` (missing ref, shallow history at the merge base, unrelated or ambiguous histories: exit
126, never an approval). If the current base differs from the recorded one, the files that entered
with it are crossed with the reviewed files and the plan's `Paths`: a hit makes the review stale, no hit
leaves it standing with a note. Callers that know the current base pass it (`rein review check --base`,
`rein gate --require-review --base`); without it the recorded base is used, so a branch rebased onto a moved
base reads as having changed everything that came in with the rebase (fails closed). `rein ship` and
`rein quick` read only findings or the recorded base and do not pass one; `rein done` is judged after
integration, when the integration ref contains the change, so it does not either.
An episode this REIN wrote **without** `--base` (it carries `rein_version`) never approves: `check` says
"recorded without --base: re-record with --base <ref>" and exits 1. `record` without `--base` stays accepted
but warns on stderr. A declared deletion counts only while the path is still absent; a recreated path is
uncovered. Known gap: a change of file mode alone is not detected (`reviewed_state_hash` is over content).
Semantic interactions with code outside both are not detected here.

## Evidence status

`rein status` looks at the tree as it is now: verification = gate-log entries whose `treeState` equals
`gate_cache.tree_state` of the checkout (entries now carry `treeState` and `head`; older entries are
"not attributable" and never match); review = `check_review`. Each item reports provenance: `engine` (a
slot carries the execution engine's state), `local` (REIN's own gate or driver ran it; for a review, an
episode stamped with `rein_version`), `unknown` otherwise. Pipeline certification is not observed (that
would run the project's command), so the guarantee is stated as "attested locally". Verification states:
`passed` (tests ran at a full level: any tier but `task`, with the `test` slot `ok`), `partial` (a `task`-tier pass: shown as
`task-tier only`, the tier is printed), `no_tests` (a pass whose `test` slot was skipped, absent or ran no test: shown as `no tests ran`; every test slot that ran carries the boolean `zeroTests`, and `zeroRunner` names cargo, go or other),
`not_attributable` (a green entry whose test slot has no `zeroTests`: written before it was recorded, exit 1, re-run the gate),
`deferred` (left to a certifier), `failed`, `stale`, `missing`, `undeterminable`; only `passed` stands. A later task gate on the
same tree does not hide an earlier full pass, and a later red always counts. With no resolvable `commands.test` the status
is `undeterminable` (exit 126, what `rein detect` announces). `rein status` rejects an unknown option or a flag without its
value with exit 2; `--root`, `--change`, `--base` and `--json` are its options. Review states:
`approved`, `unverified`, `no_base`, `stale`, `not_approved`, `missing`, `undeterminable`. A `missing` review
fails status only when `review.required` demands one (config table). Exit 1 also covers
an `unverified` review and a `deferred` verification: neither is called standing. `--change` also reads the
change's ship log under `<root>/.rein/ship/`.

When the plan has `Verification [full]:` commands (for this repo), status adds `fullVerification`: each
command is `covered` (a gate slot, or a deferred command the repo gate ran, passed on exactly this tree:
the command is compared whitespace-normalized), `deferred` (not covered, and `gate.integrationReady` is
declared: left to it, not observed) or `owed`. Anything but all `covered` is exit 1 and names the command.
Plans with no `[full]` line get the output they always got.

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

> **A resolved command is an inference until something runs it.** `rein verify` executes each one
> and reports what happened, distinguishing *"the binary is missing"* (a **setup** problem) from
> *"the suite ran and failed"* (a **code** problem) — conflating them sends you to the wrong file.

## Usage measurement

```bash
rein token-report && rein ledger
```

Reads Claude Code's own JSONL transcripts (including `cache_read`) and breaks a run down per
agent and **per model**. A run is summarized into `~/.claude/rein/runs.jsonl` by `rein token-report`; `rein ship`
appends a row per repo it worked in when Claude transcripts for it exist (otherwise it prints that it has
none and goes on; a Codex-only run leaves no row) and prints the usage delta per provider when it finishes.

### How you use REIN, and what to change

```bash
rein token-report --sessions --days 7                  # tables, usage, findings, what can't be seen
rein token-report --sessions --days 7 --findings-only
rein token-report --sessions --since 2026-12-01 --save ~/rein-baseline.json    # a baseline
rein token-report --sessions --days 7 --compare ~/rein-baseline.json           # two windows, per day
rein token-report --sessions --days 7 --case long-context-turns > case.md      # start an experiment
```

It runs only when you ask, spends no model turns, sends nothing and writes only the `--save` file, which it
never overwrites. It reads:

| Source | What it gives |
|---|---|
| Claude Code transcripts (`$CLAUDE_CONFIG_DIR/projects`, else `~/.claude/projects`; `--projects-dir` for another), including native sessions | tokens and the model observed in each turn, context size, compactions, subagents, API errors, verification commands and repeated reads |
| Each subagent's `.meta.json`, written by Claude Code | whether its launch **named** a model. Some launches record only a resolved model, so they stay unknown |
| Ship events (`~/.claude/rein/ship-events/`) | launches and their model identity, checks and what followed, questions, waiting time, audits, plan size and delivery |
| Gate logs (`~/.claude/rein/verify/log/`) | time, cache, failures and queue per slot. They cover the whole host, including temporary checkouts |

Every section is labelled **observed** or **inferred**, and what's missing is listed as **not
observable**, never as 0. Execution mode, verification commands and repeated work are inferred.
Repeated checks are a range, because the text of a shell command only hints at whether it changed files.

- **Verification commands** are recognised by name: common test, lint, typecheck and build tools, and mise
  tasks whose name starts with `test`, `lint`, `verify`, `ci` or a similar word (`mise run test:unit`,
  `mise exec -- pytest`). `test:watch`, `lint:fix` or `ci:deploy` don't count, and neither does a task with
  another name, even if it runs checks. Two different commands are never treated as the same check.
- **Subagent tokens** go to the model that processed each turn. A launch counts once, under the known
  model with most turns. `several_models` counts the subagents that used more than one, `unknown` is a
  turn with no recorded model, and a launch differs from its request only if that model never ran.
- **Plan size** says whether two tasks could overlap: different repos, and neither depends on the other.
  That's what the plan allows. How many workers really ran at once isn't recorded.

**Findings** come from fixed thresholds in `usage_report.py`, each with a minimum sample. Each one gives
its evidence, a recommendation and what to measure next, plus:

- its origin: `workflow`, `rein`, `provider`, `environment` or `unknown`. Nothing here can show that
  your harness caused something, so no finding blames it;
- its certainty: `demonstrated` (that event was recorded), `correlation`, `hypothesis` or
  `insufficient-data`.

They're advice, not rules, and never claim savings, quality or a cause. Tokens processed aren't quota or billing.

**Comparing windows.** `--save` keeps the aggregate, so a baseline outlives the transcripts Claude Code
deletes. `--compare` refuses a report counted differently or with other definitions (2.3.1 changed them:
`report_schema` 2, so save a new baseline), warns when windows overlap or differ in
length, and never calls a change better or worse. `rein baseline` is different: it marks one run in the ledger.

**Improving REIN from it:** see [the laboratory](laboratory.md).

**Privacy and retention.** Ship events are REIN's only new record. They hold numbers, model names, words
from REIN's own vocabulary and hashed ids, never projects, paths, prompts, output, answers or accounts.
Only significant changes are recorded, never a poll. `REIN_EVENTS=0` turns them off, and
`REIN_EVENTS_DIR` moves them. The `--save` file and `--json` hold anonymous totals, so they're also the
export to share. The ledger and gate logs do name local projects and paths, so don't share those. Nothing
expires by itself: `--prune DAYS` counts the events and gate logs that old, and `--yes`
deletes them. It never touches the ledger (`rein baseline` compares with its rows; delete the file yourself
to clear it), transcripts, gate caches, baselines or saved reports.

**On the word "savings":** this measures *consumption*. A saving needs a baseline. Mark one with
`rein baseline mark` and every later run in that project gets a signed delta.

---

## Operational limits

- **It needs Orca.** Rein v2 has no runtime of its own; the `rein ship` loop refuses to run outside an Orca terminal (`--detach` opens one; `--dry-run` runs nothing), and `quick`, `done` and `answer` call Orca; `detect`, `doctor`, `env`, `gate`, `verify` and the other local commands do not. `plan-check` needs no Orca terminal either, but as a last resort, to resolve a task's `Repo:`, it asks Orca for its repo list (`orca repo list`); without Orca that lookup just finds nothing.
- **The audit finds real defects but is no safety net.** In the v1 loop, 8 of 9 runs used all 3
  review rounds and the last round still found a real blocking issue in 4. In 2026-10 it missed a
  platform-scope defect in both audits that saw it, and a single fix round fixed 1 of 3 real defects.
  The evidence format of a BLOCKING is checked; its truth is not.
- **Some guardrails are only told.** Editing `~/.claude` or `~/.codex`, or a repository nobody
  watches, is forbidden in the brief and never checked: Rein has no sandbox. What it checks
  (gate config, test setup, watched checkouts) it detects when the task ends; it does not prevent
  the write.
- **INCONCLUSIVE asks more in JavaScript repos.** Failing tests are read from pytest's summary; a red
  vitest, jest or Angular suite cannot be rechecked test by test, so it goes to the owner instead of
  a worker.
- **The outside-writes guard is git-based.** It sees what git sees in the watched checkouts: ignored
  paths, files outside any repo and writes that were reverted before the end of the task are
  invisible, and a commit swept in by another identity is only flagged as unresolved. Declare the
  siblings a task really writes into (`gate.outsideWatch`); the rest is the owner's judgement.
- **Config keys that do nothing yet.** `tracker.kind` is only displayed by `rein doctor` (no Beads sync).
- **A Python or Node project with a changed file of another language still selects no tests.** The mapper
  answers for Python and JS/TS sources only; a changed `.rs` or `.go` file in such a project selects nothing, as
  before. Kept for compatibility: declare `gate.affected` or run `--tier full`.
- **A zero-test run is judged per runner output.** The gate records a `test` slot that ran no test (`running 0 tests`
  from cargo, `no test files` from go) as `zeroTests: true`: for cargo and go the gate is red (the exit code never says it), for jest, vitest and pytest (read only from their summary lines, at the start of a line) it stays green; `rein status` does not stand on either. A chained
  command (`pytest && cargo test`) is judged zero-test only if the cargo part reports zero; jest and pytest outputs are
  unchanged. `rein quick done` labels such a run `verdict: unproven` (exit 1), not `setup`.
- **A repo with a remote but no `origin/HEAD` has no integration branch.** It resolves `unresolved`: declare
  `gate.integrationBranch` or run `git remote set-head origin -a`.
- **Help is incomplete.** `rein --help` omits flags the parsers accept (`gate --only/--timeout/--json/--render/
  --browser-tools/--url/--change`, `verify --plan`) and the `serve-probe` command; the CLI block above has them.
  `rein <cmd> --help` prints that command's usage and runs nothing.
- **The hook and auditor checks have edges.** Only `commit-msg` and `pre-commit` are re-run. The
  `pre-commit` re-run has the worker's ignored folders (cloned) but not its whole environment, and each
  re-run costs a clone and a hook run (up to 25 commits): a hook that needs something else it has only in
  the worktree can fail in the clean checkout, and Rein calls that red unless it is exit 126/127 or an
  exact missing-tool line (shell or pnpm). The auditor is checked for protected config and writes outside its worktree
  (and, in ship, in the run's other worktrees), not for other edits inside its own.

See [project decisions](decisions.md) for why, and the
[v2 design](superpowers/specs/2026-10-17-rein-v2-orca-design.md) for how.
