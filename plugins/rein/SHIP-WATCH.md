# Ship supervision from Claude Code or Codex

The driver owns workers, gates, retries and capacity waits. It needs no supervising
model. `rein watch` only observes: it never consumes worker deliveries, answers
decisions or starts workers. Its 15-second loop is plain code, so one untimed run
waits through normal progress without a model turn.

## Waiting

| Host | What to do |
| --- | --- |
| The shell tool's own description promises to re-invoke this session when a background command exits (some Claude Code sessions) | Run `rein watch <change> --root <root>` once in the background, with no timeout, and end the turn. Read its output when re-invoked |
| No such promise: Codex, headless runs, unknown hosts | Leave the run detached and end the turn. Say that nothing will wake this session. The owner checks with `rein status --change <change>` or `rein answer <change> --root <root>` |
| The owner explicitly asks for attended supervision | Keep one untimed watch and collect it with the longest wait the host allows. Each host yield can cost a model turn, so say so first |

A process id, a UI event or a past notification is not a promise. Claude Code's
public docs do not guarantee that an idle session wakes when a background shell
command ends, and background commands are not restored when a session is resumed.
Time limits can apply in unattended sessions. If a watch dies or the session is
resumed, run a fresh one for the **same root and change**. Its first poll prints
every open, unqueued gate as PENDING, so an unanswered question is not lost. Pass
remembered `--skip` ids only for gates the owner still defers. Never restart Ship
to recover attention. REIN installs no daemon or automation and injects no
terminal input.

`--timeout <seconds>` (positive, at most 300) stays for hosts that cannot hold a long
command, and for existing callers. At its end it prints `WAITING` and exits 0, after
finishing any pending driver liveness check, which can extend the window. `WAITING`
needs no decision. **Never loop on it**: that spends a model turn, and re-reads the
whole context, to learn nothing. `--once` is a single poll and cannot be combined
with `--timeout`.

## What needs reasoning

| State | Who handles it |
| --- | --- |
| Worker or gate running, capacity wait (`status:` lines), bounded retry | Driver only |
| `task_gate`, `repo_gate`, `repo_gate_inconclusive`: the environment or the evidence, not proven code | Owner. `retry` runs the check again; no worker starts unless the answer is `fix` |
| `QUESTION` / `PENDING` | Agent explains it; the owner decides |
| `FINISHED`, `STOPPED` | Agent reports once |

## Decisions

- `QUESTION` / `PENDING`: inspect every listed gate, explain the decision and relay
  the owner's actual answer through `rein answer ... --gate <id>`. Never infer an
  approval from silence, a timeout, a worker's final prose or a missing gate.
- If the owner defers a gate, start the next watch with `--skip <ids>`. Those gates
  stay unanswered.
- If an answer is refused or its gate is gone, read the current state again. Never
  forward an old answer to whichever worker runs next.
- `FINISHED`: report tasks, audit and delivery as they are. `delivery queued` is not
  integrated; `rein status --change <change>` refreshes it. It authorizes no push or
  cleanup.
- `STOPPED`: explain it and get the owner's decision to resume. Never start a
  duplicate driver.
