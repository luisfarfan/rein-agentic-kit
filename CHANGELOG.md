# Changelog

## 3.3.1

Adopt this instead of 3.3.0. No CLI command, flag, exit code, config key or record format changes.

### Fixed

- **Quick told its auditor the gate stood when the auditor's gate asked for more.** `rein quick done` judges
  from the base its record keeps; `rein gate` computes its own and reads the policy and the plan there. In a
  Quick started from a branch (`--base feature/x`, `--here`) a `gate.areas` check of the earlier commits,
  even a red one, was never run and the brief said not to; the same for a `Verification [full]` the change
  deleted from the plan, and for a checkout whose base cannot be computed (that gate is exit 126). `done` now
  says the evidence stands only when `rein status`, which computes the gate's own requirements, finds none
  missing. Ship was not affected: its gate and its auditor's are the same command.

## 3.3.0

Minimum Effective Structure: *maximize agent autonomy, minimize imposed process, preserve verifiable
guarantees.* Less instruction, no repeated proof; every deterministic guarantee unchanged. No CLI command,
flag, exit code, config key or record format changes. Evidence: `docs/research/2026-12-11-mes/`.
Adoption: `docs/migration-3.3.md`.

### Changed

- **Certify once.** A Ship or Quick auditor whose checkout is still exactly the tree REIN's own pre-audit
  gate just passed on (same `gate_cache.snapshot`) is told the evidence stands and is not asked to run the
  same gate again; any change to the tree, a resumed driver, a red gate or a project that demands a
  rendered verification the driver waived keeps the old instruction. Quick reuses its own run only
  where it is exactly the auditor's gate: no integration handoff, nothing covered by `gate.certifier`, a
  `commands.test`. A native auditor reads `rein status`
  first and runs `rein gate` only for what does not stand. `rein-audit` no longer says "every check is
  run each time: nothing is reused", which contradicted ENTRY's single certification.
- **The auditor judges the five axes itself.** The mandatory hand-off to an external
  `agent-skills:code-reviewer` agent is gone (skill, brief and reviewer profile). Independence from the
  implementer is unchanged and still enforced by `rein review record`; a specialised investigation may
  be delegated when it pays.
- **Discover** scales with what could change the decision instead of a fixed eight calls / three
  minutes, may hand separable read-only searches to native subagents, and keeps a backstop (the user's
  limit, else report before ~15 minutes or ~20 calls).
- **Plan** keeps the deterministic `rein plan --gate` check on every invocation and the four BLOCKING
  classes; the separate model critique pass, the dry run and the second confirmation are gone. A request
  that already asks for the plan to be written authorizes it. Native work that needs no durable plan
  uses the host's own planning.
- **Routing in ENTRY** names no fixed models: delegate to the cheapest authorized model the difficulty and
  risk allow, honoring the user's choices, `ship.models` and quota brakes. The driver's routing (risk,
  size, measured quota, provider diversity, `ship.models`) is unchanged.
- **Resource signal.** Ship workers and auditors are told the real time limit the driver applies
  (`ship.taskTimeoutMinutes`).
- Prompt clean-up: boosters (UNCONDITIONAL, bold imperatives) and a duplicated "Never push" removed;
  ENTRY, README and the plugin README state Minimum Effective Structure.

### Fixed

- The test suite writes its gates to a temporary gate log of its own (`REIN_GATE_LOG_DIR`, set by
  `tests/_state.py` beside `REIN_STATE_DIR`), never to `~/.claude/rein/verify/log`. Before this, one run
  left 23 fixture logs there (checkouts called `proj`, `p` and `Feature-WT`), read as real gates by
  `rein status` and FORJEN's `lab ingest --source rein`. 14,264 had built up on one machine. Run alone,
  `test_gate_cli`, `test_gate_run` and `test_gate_env` leaked too: they now import `_state`. Nothing
  installed changes.

## 3.2.0

Two labels for what follows a change past REIN: which run of the execution runner a check was, and
which commit a closed change landed in. Neither decides anything in REIN.

### Added

- `runId` on a check admitted through `gate.execution`: the runner's own `id` for the run, when its
  report gives one (a plain token of at most 120 characters; any other shape is left out). It is kept
  in the gate report's result and in the gate log's slot, so the runner's history and REIN's log name
  the same run, and a reader can count it once.
- `integrated` in the state `rein done` archives: `{repo: sha}`, the commit of `origin/<base>`'s
  first-parent history that brought each worktree in: the merge commit (also when the change arrived
  through another branch merged later), or the worktree's HEAD when it was fast-forwarded. A repo whose
  landing commit cannot be named exactly is left out rather than guessed: squashed or rebased, nothing
  of its own beyond where the run first launched a worker there (`change_bases`), no such start
  recorded, or a worktree already gone when `rein done` ran. The archive is written from the state as
  it is on disk, to a temporary file renamed into place, and the original is removed only after.

## 3.1.0

The binary's own lifecycle, and a release whose provenance can be verified.

### Added

- `rein self check [--json] [--refresh]`: asks PyPI whether a newer release exists (one request,
  3 s timeout, cached 1 h under the state home) and names how this REIN is installed: `homebrew`,
  `uv`, `pipx`, `editable`, `plugin` or `unknown`. JSON schema `rein.self-check.v1`.
- `rein self update [--version X] [--dry-run] [--yes]`: prints the installer's own command
  (`uv tool upgrade rein-agentic-kit`, `pipx upgrade rein-agentic-kit`,
  `brew upgrade luisfarfan/tools/rein`) and runs it only with `--yes`. REIN never writes its own
  installed files. Refused (exit 3) while a `rein ship`, `watch`, `quick`, `gate` or `done` is running.
- `rein self rollback [--dry-run] [--yes]`: the installer's command for the version the last update
  replaced (recorded in `<state home>/self/history.json`). Homebrew has no rollback; it says so.
- `rein doctor [--json] [--online]`: the installation only (version, Python, install method, the
  `rein` first on PATH, Claude plugin version vs CLI version). No network unless `--online`.
  The name was retired in 3.0, when its project facts moved to `rein context`; it now covers the
  machine side that 3.0 deliberately split away, so the two never mix again.
- Skill `rein-maintain`: a thin guide to installing (`brew install luisfarfan/tools/rein`,
  `uv tool install rein-agentic-kit`), checking, updating and rolling back REIN, and to keeping the
  CLI and the Claude plugin on the same version.

### Changed

- Release workflow: every action is pinned to a full commit SHA, each job has its own minimal
  `permissions`, PyPI uploads carry PEP 740 attestations, and a tag push creates a GitHub Release
  with the sdist, the wheel, `SHA256SUMS` and a build-provenance attestation
  (`gh attestation verify <file> --repo luisfarfan/rein-agentic-kit`).
- CI: actions pinned to commit SHAs; `contents: read` only.
- README: install with Homebrew, uv or pipx; the lifecycle commands; the skill count is six.

## 3.0.0

See [Moving from 2.5.2 to 3.0](docs/migration-3.0.md).
