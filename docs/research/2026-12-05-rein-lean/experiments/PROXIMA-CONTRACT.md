# REIN 3.0 <-> PROXIMA Engineering contract

Tested against the rein-3 worktree (started on `b147145`; it moved under the work, final checks on `ff375d6`,
3.0.0.dev0). Everything ran in clones under `/private/tmp/claude-501/s/216109119386/scratchpad/r3/proxima/`; no
real project, REIN checkout or remote was written. Two things were stubbed: a `gh` that answers "no CI run", and
the origin check of `candidate-handoff.py` (needs a GitHub PROXIMA origin).

## 1. Review episode (schema 3) and how Engineering reads it
`.rein/reviews/<UTC stamp>-<change>/episode.json`. Fields PROXIMA reads: `schema` (3), `change`, `verdict`
(APPROVED), `reviewer_actor` (not `implementer`), `findings[].severity` (no BLOCKING), `reviewed_files`
`{path: {sha256, mode}}` (mode 100644/100755/120000; paths relative to the review root), `deleted_files`
(sorted paths), `reviewed_state_hash` = sha256 hex of UTF-8
`json.dumps({"deleted": sorted(deleted_files), "files": reviewed_files}, sort_keys=True, separators=(",", ":"))`.
Schema 1 (2.5.2): `reviewed_files {path: sha256}`, hash of `json.dumps(reviewed_files, sort_keys, compact)`, no mode,
no deletions. Any other schema is refused: `review episode schema N is not supported (supported: 1, 3); re-record the review`.

**Decision: both schemas, by the `schema` value** (`scripts/rein_episodes.py`). The queue serves repos on both
versions while they migrate one by one (api worker, and `candidate-handoff.py` for admin/storefront-v2, all run from
Engineering's code), and queue entries already persisted carry a schema 1 snapshot (a snapshot without `schema` reads
as 1). The newest episode wins whatever its schema, so an unreadable newer verdict withdraws an older approval.
`integration-candidate.py` no longer imports the vendored REIN (3.0's `gate.latest_episode` ignores schema 1 and its
`state_hash` differs); the worker snapshot ships `rein_episodes.py` instead of `skills/tools/rein/lib`.
Checks in `source_review`: hash recomputed; committed bytes == sha256; committed git mode == `mode` (schema 3);
every changed path covered; each `deleted_files` path must be absent from the reviewed commit and stays absent in the
composed candidate; a deletion not declared is refused (`must be declared in the review`); schema 1 keeps its message.
Not supported (as before): 120000 entries (`unsupported reviewed file mode`).

## 2. Certifier hook (`gate.certifier: {"command": [...], "covers": [...]}`)
`lib/integration_ready.py` calls `<command> <verb> ...`, cwd = checkout. Used only if the config and every
command word containing `/` are byte-equal to the base commit, and the base is an ancestor of
`origin/<gate.integrationBranch>` (`git ls-remote`).
| verb | args | exit / output |
|---|---|---|
| `eligible` | `<base sha>` | 0 = usable. Anything else = unavailable, stderr/stdout tail goes into the reason (78 by convention). 30 s |
| `enqueue` | `<change> <review_root>` | 0 = queued (stdout free), else `handoff pending: <tail>`. 120 s |
| `status` | `<change>` | exit 0 and ONE JSON object `{"state": waiting\|held\|verifying\|integrated\|failed\|stalled\|unknown\|published, change, base, candidate, run, diagnostic, queued_at, published_at}`; 78 = unsupported. 30 s |
`rein status` counts a `covers` check only when the certifier says `integrated`/`published`. The three PROXIMA hooks
already speak exactly this (states, 78, one JSON): `api/scripts/integration-queue-hook.sh`,
`admin|storefront-v2/scripts/integration-handoff.sh` -> `candidate-handoff.py`. No script change was needed; only the
key moved. Unconfigured clone: all three verbs exit 78 (checked). `covers: ["test"]` keeps 2.5.2's behaviour (the full
suite is the CI's; lint/typecheck/build stay local). A repo that integrates on develop with default branch main MUST add
`gate.integrationBranch: "develop"` (reproduced: without it `rein context` says `unknown ... both main and develop exist`).

## 3. Commands PROXIMA calls
`rein gate . --tier task [--only test] --base <ref>` (4 mise tasks; the only valid tier is `task`): 0 pass, 1 code red,
126 environment/config (`not_invocable`, malformed `gate.*`), 2 usage (`--tier full`, `--no-cache`, `--unit-only`, any unknown
option). `rein status [--change X] [--base R]`: 0 stands, 1 missing/stale, 126 undeterminable. `rein context [root] [--json]`:
always 0 (bootstrap.sh now uses `--json`; 2.5 nests `missingCommands` under `config`, 3.0 at top level; a broken config shows
in `plan.error`). `rein doctor`/`tasks`/`plan-check` -> exit 2 unknown subcommand. `rein plan --change X --check`: exit 0 always;
`--gate` 1 on BLOCKING, 126 unreadable. `rein review record --root . --change X --verdict APPROVED --reviewer R
--files a,b[,deleted] [--base ref]` (files comma-separated, a deleted path is listed by name). `rein review check`: 0/1/126.
The 86 admin and 103 api plans give identical BLOCKING sets under 2.5.2 `plan-check` and 3.0 `plan --check`.
Env: `REIN_GATE_LOG_DIR`, `REIN_CACHE_DIR`, `HOME`; for a `gate.execution` runner REIN 3.0 sets only
`REIN_EXEC_REPORT|FRESH|QUEUE_TIMEOUT|RUN_TIMEOUT` (no `PROXIMA_EXEC_*` mirror); PROXIMA's `PROXIMA_REIN_PATH` (mise),
`PROXIMA_HANDOFF_PATH`, `PROXIMA_EXECUTION_ENGINE_PATH`; tests: `PROXIMA_TEST_EPISODE_SCHEMA=1|3`, `REIN3_BIN`.

## 4. Per-repo config migration (old -> new)
| 2.5.2 | 3.0 | repos |
|---|---|---|
| `plan.source: "openspec"` | `plan.path: "openspec/changes/{change}/tasks.md"` (error otherwise) | 17 |
| `gate.integrationReady: [..]` | `gate.certifier: {command: [..], covers: ["test"]}` + `gate.integrationBranch: "develop"` | admin, api, storefront-v2 |
| `gate.affected: "angular"` | own template: `{tests}` (mapped specs) / `{files}` / `full` (error otherwise) | admin, auth, builder-v2, hub, pos |
| `ship.riskyPaths` | `review.riskyPaths` (the old key is IGNORED, no error) | admin, api, engineering |
| `tracker`, `commands.testAffected`, `gate.angularIterationMax`, `worktree.*` | delete (ignored) | 13 / 1 / 1 / 3 |
Real diff, `proxima-admin/flow.config.json` (clone `admin`, branch `rein-3-migration`, `fde16917f`):
```
  "commands": {  -    "testAffected": "mise run test:affected:heavy -- --include={target}",
  "plan":     {  -    "source": "openspec"            +    "path": "openspec/changes/{change}/tasks.md"
  (removed)       -  "tracker": {"kind": "none"},
  "gate": {      -    "integrationReady": ["sh", "scripts/integration-handoff.sh"],
                 +    "certifier": {"command": ["sh", "scripts/integration-handoff.sh"], "covers": ["test"]},
                 +    "integrationBranch": "develop",
                 -    "affected": "angular",   +    "affected": "sh scripts/test-affected.sh {tests}",
                 -    "angularIterationMax": 16,
  "ship": {...,  -    "riskyPaths": [...]  ->  +  "review": {"riskyPaths": [...]}   (own top-level block)
```
(`scripts/test-affected.sh`, new, 13 lines: turns the mapped specs into `--include=` arguments of `test:affected:heavy`.)
Semantic loss to decide on: 2.5.2's `angular` strategy did an import-graph impact analysis; `{tests}` maps only sibling
`*.spec.ts` (a changed service selects its own spec, not its dependants). The CI still certifies everything through `covers`.
Alternative: `gate.affected: "full"`. `gate.integrationBranch` and every `review.*`/`gate.certifier` key are read from the
BASE commit: the migration only takes effect once merged to develop.

## 5. Engineering branch `rein-3-contract` (local, 4 commits on `5d69f455`)
`a43e5584` bootstrap.sh: `rein context . --json` (works on 2.5 and 3.0, flags a config 3.0 rejects).
`8268bd78` rein_episodes.py (new), integration-candidate.py, integration_reviews.py, integration-queue.py, install-integration-worker.py
(snapshot list), episode_fixtures.py + test-rein-episodes.py (new), 3 test files adapted, harness.yml runs the suites with schema 3.
`966bc7e6` clearer message for a reviewed file gone from the commit. `0dbbf978` execution_engine.py reads `REIN_EXEC_*` when
`PROXIMA_EXEC_*` is unset (+test, +docs/development-execution.md). 15 files, +608/-67.
Repos: `admin` `fde16917f`, `api` `a1f973aba`, `catalog` `9c36853` (branch `rein-3-migration`).

## 6. Executed vs not
Executed: Engineering suites candidate/handoff/queue with schema 1 and 3 (38+14+12 tests each), episodes (13), operations (28),
execution-engine (51), execution-control (24), install-worker (11, runs the worker from a snapshot), profiles; syntax lint over scripts.
A real 3.0 episode (deletion + 100755 file) validated by the adapted code, in a synthetic repo and in `catalog-review` (a clone of the
catalog clone with a real src change + a real deletion): accepted; negative controls rejected: mode change, content change, recreated
deleted file, unreviewed file, reviewed file removed, edited hash, schema 2 and 4. Synthetic e2e (`e2e/run.sh`): `eligible`, `review record`,
`enqueue` (verification/x pushed to a local bare origin), `status` waiting -> integrated, `rein status` "certified". Context/plan on admin, api, catalog.
Catalog `rein gate --tier task --base origin/develop` (real lint + 225-test suite through Engineering's engine, offline, 315 s): PASS exit 0 with the patched engine, exit 126 `not_invocable` with the unpatched one (item 1 below). `rein status` right after: exit 1 "no result on this tree", as documented (a task-tier run never stands for the repo; the full-tier gate, ~5 more min, was not run).
NOT executed: gate/status of admin and api (pnpm/Postgres/Docker/network); the real queue worker (launchd) and GitHub CI;
`candidate-handoff` origin validation against a real origin; the 17 other repos; vendoring 3.0 into `skills/tools/rein`
(`policy/capabilities.json`, `policy/rein-upstream.json` still list skills `rein-role`/`rein-answer`; `docs/rein-adoption.md` still documents `integrationReady`).

## 7. Incompatibilities and REIN 3.0 defects
1. (PROXIMA, fixed) Engineering's runner reads only `PROXIMA_EXEC_*`; 3.0 sets `REIN_EXEC_*`. A `report` slot gets no report: tests pass, gate exits 126.
   Repro: `cd e2e && sh report-mode.sh before` (126 `not_invocable`) / `sh report-mode.sh after` (0).
2. (REIN) That failure prints only `[not_invocable]`; the cause ("execution runner returned no valid admission report") is not in the human output.
3. (REIN) `{tests}`/`{files}` do not repeat a glued flag per file, `{target}` does. `affected.compute` with `gate.affected: "mise run t -- --include={tests}"`
   on two specs gives `--include=a.spec.ts b.spec.ts`; `{target}` gives `--include=a --include=b`. Admin needs a wrapper script.
4. (REIN) Removed 2.x keys other than `plan.source`, `gate.integrationReady` and `gate.affected: "angular"` are silently ignored: `ship.riskyPaths` with a risky file changed -> `rein status: review not required`
   (repro: `e2e` synthetic repo with `ship.riskyPaths: ["**/zorblax/**"]`). `plan.source` is "an error" but `rein gate` exits 0 PASS and `rein plan --check` exits 0, `decision: continue`.
5. (REIN) `gate.affected: "angular"` is not flagged by `rein context` (only `rein gate` exits 126); `commands.testAffected` still prints as a declared command.
6. (REIN, fixed in the live worktree during the session) `rein context` told to "declare gate.integrationReady"; now `gate.certifier`.
7. (Process) a repo without `.rein/` in `.gitignore` or `info/exclude` is never a "clean worktree" for the snapshot-less path (same as 2.5.2).

## 8. Rollback
Stay on 2.5.2: PROXIMA still vendors it (`skills/tools/rein`, pinned `6a90aa8`) and nothing here changes that. Engineering's branch is
backward compatible with 2.5.2 (schema 1, `PROXIMA_EXEC_*` first, `rein context --json` exists in 2.5). To undo a repo: revert its
`rein-3-migration` commit. 3.0 does not read 2.5.2 ship state or schema 1 episodes, and the 2.5.2-era integration-candidate.py refused schema != 1: re-record reviews with the version you return to.
