# Changelog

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
