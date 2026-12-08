---
name: rein-quick
description: "Codex: $rein:rein-quick. Delegate a small change through Orca when the user explicitly requests Quick or a separate worker. Ordinary tarea rápida, arréglalo rápido, cambio rápido or quick task requests stay native when sufficient; /rein-quick selects delegation."
license: MIT
---

Read [provider setup](PROVIDERS.md) once when using REIN in this session.

# /rein-quick

Starts a small change with `rein quick`; a cheap agent does it and the owner talks to it. Never edits code.

## Steps

1. Map the owner's words to flags: a repo name → `--repo <name>`; "en main" → `--base main`;
   "aquí mismo" / "en el checkout" → `--here`; "con codex" → `--agent codex`, "con antigravity" → `--agent antigravity`, "con sonnet" / "con claude" → `--agent claude` (`--model` only if they name one); a
   tracker issue id (e.g. `ABC-123`) → `--linear <id>`.
2. A sentence naming two repos: stop. Suggest `/rein:rein-plan`, then `/rein-ship`.
3. Run once: `rein quick "<sentence>" [flags]`.
4. Report the agent, workspace and tab. Then run `rein quick watch <workspace>` in the background:
   a QUESTION is the agent asking the owner; relay it, answer with
   `rein quick answer <workspace> "<their words>"`, watch again.
   REPORT: the agent's final report, as text; relay it.
   STALLED: the agent never started (a prompt swallowed its brief); tell the owner to look at its tab.
5. On "listo": YOU run `rein quick done <workspace>` from here, never inside that worktree (an audit
   can take 30 minutes: background it). The agent's terminal and worktree are refused (126): an
   implementer never certifies its own work. `--accept-*` flags only on the owner's words.
6. Exit 2 (e.g. a dirty checkout with "aquí mismo"): ask the owner before re-running with `--dirty-ok`.
7. Exit 1 or 126: show the output; never retry.
8. After a passing `rein quick done`, once it is on the integration branch ("está done"): offer `rein quick close <workspace>`, run it from outside that worktree on their yes ("ciérrala" is one); show blockers and stop. Add `--yes` for a lost-files WARNING only after the owner's yes.
