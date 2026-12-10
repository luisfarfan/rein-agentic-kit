---
name: rein-maintain
description: "Codex: $rein:rein-maintain. Install, check, update, roll back or diagnose REIN itself: the `rein` CLI and the Claude plugin. Use when asked to install or update rein, which version is installed, whether a newer one exists, why the skills and the CLI disagree, actualiza rein, instala rein, or on /rein:rein-maintain. Not for a project's own dependencies."
license: MIT
---

Read [provider setup](PROVIDERS.md) once when using REIN in this session.

# /rein-maintain

REIN ships in two channels. They update separately and must stay on the same version:

- **CLI** (`rein` in a terminal; Ship, Quick and the gates run it): a package-manager install.
- **Plugin / skills** (what the agent reads): the Claude Code marketplace plugin, or `.agents/skills`
  for Codex. Updating one never updates the other.

Run the commands; never edit installed files, `~/.claude/plugins` or REIN's state by hand.

## Steps

1. Diagnose first: `rein doctor` (add `--online` to compare with PyPI; `--json` for a script). It names
   the install method (uv, pipx, homebrew, editable, plugin, unknown), the `rein` on PATH, Python, and
   whether the Claude plugin's version differs from the CLI's. Not on PATH: go to 2.
2. Install the CLI, one of (ask which manager the owner uses; macOS default: Homebrew):
   `brew install luisfarfan/tools/rein` · `uv tool install rein-agentic-kit` · `pipx install rein-agentic-kit`.
3. Check: `rein self check` (exit 0 even with an update; exit 2 offline: say so, never guess a version).
4. Update the CLI: `rein self update` prints the manager's command. Run `rein self update --yes` only on
   the owner's yes. Exit 3: a REIN run (ship, watch, quick, gate) is active; report it, never stop it.
   A source checkout or the plugin-only copy is not updated by `self update`; relay what it prints.
5. Update the Claude plugin (skills), on the owner's yes:
   `claude plugin marketplace update rein-agentic-kit && claude plugin update rein@rein-agentic-kit`,
   then a new session loads them. Codex: update the checkout `.agents/skills` points into.
6. Roll back the CLI: `rein self rollback` prints the command for the version the last update replaced
   (`--yes` runs it, on the owner's yes). Homebrew has no rollback: relay its guidance.
7. Finish with `rein doctor` again and report version, method and any remaining drift.
