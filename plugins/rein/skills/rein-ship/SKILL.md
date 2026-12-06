---
name: rein-ship
description: "Codex: $rein:rein-ship. Implement a planned change: opens a detached Orca tab that runs `rein ship CHANGE` (workers, task gates, an audit), and answers the questions it is waiting on. Use only when orchestration pays (parallel tasks, several repos, dependencies to recover, a long run needing saved state), not for a sequential plan one session can do; when the user says ship, lánzalo, implementa el plan, or /rein-ship; or to answer a running ship: qué me pregunta rein, responde a rein, responde al gate, answer the gate, pending questions."
license: MIT
---

Read [provider setup](PROVIDERS.md) once when using REIN in this session.

# /rein-ship

Starts `rein ship` in its own Orca tab (`/rein:rein-ship` when namespaced); keeps supervision here
and relays the owner's words to its open gates. The owner never types Orca commands.
**Never edits code, pushes, merges or opens a PR, and never invents an answer the user did not give.**

Usage: `/rein-ship <change> [--root <plan repo>]`. "con codex" → `--agent codex`;
"con antigravity" → `--agent antigravity`; "con sonnet/claude" → `--agent claude`.
Pass `--model` only if named.

## Steps

1. Check `rein plan <root> --change <change>` (default root `.`).
   No plan: stop, suggest `/rein:rein-plan`.
2. Run `rein ship <change> --root <root> --detach` with the mapped flags. On refusal,
   show the output; never retry, never run the loop in this session. Only the owner may
   accept a temporary plan root: then add `--allow-temp-root`.
3. Wait with **one** untimed command, `rein watch <change> --root <root>`, never a polling loop.
   The driver needs no supervisor. Choose once (`<plugin-root>/SHIP-WATCH.md`):
   - Your shell tool **itself promises** to re-invoke you when a BACKGROUND command exits: run the
     watch that way and end the turn.
   - Otherwise (including Codex): don't watch. Say the run continues unattended, nothing will wake
     this session, questions stay pending, and "¿qué me pregunta rein?" lists them. End the turn.
   Never claim a wake the tool does not promise; never duplicate a running watcher.
4. Handle the complete output:
   - **QUESTION** / **PENDING** (handle ALL listed gates, one by one): read each question in
     full; inspect relevant evidence read-only. Explain the decision gate, options and recommendation.
     Wait for the owner; never invent approval. Run
     `rein answer <change> "<text>" --gate <id> --root <root>` (listed options only).
     Option gates (retry/skip, approve/reject): map the owner's words to exactly one listed option
     and confirm it back before running; ambiguous, ask again. Question gates take the owner's own
     words, verbatim. On exit 2, re-show options; on stale/refused answers, re-read state. After
     answering, return to step 3; use `--skip <ids>` for questions awaiting/deferred by the owner.
     They can return with "¿qué me pregunta rein?": run `rein answer <change> --root <root>`
     (no text) and explain each pending gate plainly, in their language; none: say so. Keep
     collecting other events.
   - **FINISHED**: summarise tasks, audit result and where the work is. An audit other than
     `approved` comes first; `owner_accepted` is the owner's accept, never an approval: say
     "accepted by the owner without an approving audit". Offer pushing to the integration branch only with the owner's yes
     (delivery order follows the plan's dependencies, respecting hooks), then `rein done <change> --root <root>` (`--dry-run` previews).
     Show blockers and stop.
     Listed gitignored losses need explicit acceptance before `--yes`. Do not restart the watcher.
   - **STOPPED**: tell the owner and offer to resume it in the Orca tab "rein ship <change>";
     then return to step 3.
   To stop a run for good, only on the owner's word: `rein ship <change> --root <root> --cancel`.
