# Official prompt audit (`/doctor prompt-audit`, Claude Code 2.1.346, Opus 5.5)

Two passes on this branch, report only. Recommendations were checked against the code before any was taken.

**Pass 1 (project configuration).** `AGENTS.md`/`CLAUDE.md` clean: every path, command and key resolves,
the entry block matches `ENTRY.md`. Its main REIN finding was the installed 3.2.0 plugin contradicting the
new entry (audit "nothing is reused", mandatory `agent-skills:code-reviewer`, Discover's 8 calls / 3
minutes): exactly what this release changes; it resolves when the plugin is updated to 3.3. Findings about
the user's own skills and third-party plugins are outside REIN and were reported to the owner, not applied.

**Pass 2 (plugin source: ENTRY, PROVIDERS, SHIP-WATCH, six skills, `ship.py` prompts).**

| # | Finding | Decision |
| --- | --- | --- |
| 1 | "`APPROVED` tolerates none (D2)": no such D2 in `docs/decisions.md` | Taken |
| 2 | Three lines argue against the removed code-reviewer hand-off | Partly: two removed; "Never ask the gate for a reviewer" kept, it fixes an observed stall (`tests/test_ship.py`) |
| 3 | "Verify ONLY" booster in the re-audit scope | Taken |
| 4–5 | "2 rounds" stated as fixed; `ship.maxAuditRounds` configures it | Taken: "by default 2 rounds" |
| 6 | Reviewer profile "requires the mechanical part green" vs the skill's environment-only red | Taken: "the mechanical evidence stands; a red check your change causes is BLOCKING" |
| 7 | Quick backgrounds its watch unconditionally, unlike Ship's wake rule | Not taken: deliberate for Quick (the owner is present); recorded as a limit |
| 8 | `ASK_WAIT` "end your turn" could parse as an order | Not taken: Orca-tested wording, no observed failure |
| 9 | "handle ALL listed gates" | Not taken: one scoped emphasis on a real requirement |

ENTRY.md: no findings. `/claude-api harness-audit` targets Claude Platform harness code; REIN drives
Claude Code and Codex sessions, so it was not run.
