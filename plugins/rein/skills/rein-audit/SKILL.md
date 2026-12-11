---
name: rein-audit
description: "Codex: $rein:rein-audit. Independent review of a completed change — the third role, distinct from planner and implementer. Reuses mechanical evidence that stands for the reviewed tree (runs the gate only when it does not), judges the five axes itself, and records a state-bound verdict. Never implements. Use when the change touches permissions, security, concurrency or durable state, or contracts between services, or when the user asks to review a change or audit a branch before merge, or invokes /rein:rein-audit."
license: MIT
---

Read [provider setup](PROVIDERS.md) once when using REIN in this session.

# /rein:rein-audit

The **reviewer** role: no agent approves its own implementation. The goal is a verdict that is
correct for the exact code reviewed, recorded so REIN can check it later.

Usage: `/rein:rein-audit [change-name]`

## Steps

1. Load the plan (`rein plan <root> --change <name>`) and the real diff: `git diff <base>...<branch>`.
2. **Mechanical evidence.** Certify once: a deterministic check that already passed on this exact
   tree proves nothing new when run again. Under `rein ship` or `rein quick`, your brief says whether
   REIN's gate passed on this tree; if it did, do not re-run it. Otherwise read `rein status --json`:
   `verification.state` `passed` (without `renderWaived`) means every required check stands for the
   current tree and policy. Anything else (missing, stale, failed, undeterminable, a check `covered` by `gate.certifier` that is
   not yet observed) is not a pass: run `rein gate <worktree>` (under Ship or Quick, the exact command
   your brief gives), never the raw test, lint or typecheck commands, never with a shorter `--timeout`.
   A red slot is not a finding by itself: run each failing test alone. One your change causes is a
   `BLOCKING` finding with that test as its reproduction; one that passes alone, or fails the same way
   on the base, is the environment or a flaky suite: report it, not as a finding. `SETUP` is not a
   verdict on the code. An unconfigured slot is absent; do not substitute one.
3. **Judgement.** Review the five axes yourself: correctness, readability, architecture, security,
   performance. Delegate a specialised investigation (a race, a permission model) only when it pays.
   Look at the change as a whole: coherence defects between tasks are
   the ones nobody else sees. Say for each of these whether it was checked or is not applicable:
   permissions and scopes (tenant boundaries), security, concurrency and idempotency, contracts
   between services or repos. A plan Decision that grants more access than the criteria need is a
   finding.
4. **Intent.** Judge the work against the plan's `Why`, not only its criteria. Work in `Scope: Out`
   is a finding even if it is good: it was excluded on purpose.
5. **Coverage.** Check each task's acceptance criteria against the guarantee, not the wording. The
   recurring failure is a criterion met in letter by a test whose fixture avoids the case it claims to
   cover: if you can construct an input where the guarantee still fails, the criterion is not met.
6. **Declare what you reviewed.** Take changed files from git, not memory:
   `git diff --name-status --no-renames $(git merge-base <base> HEAD)` plus
   `git ls-files --others --exclude-standard` (skip `.rein/`). Declare every one, a deleted file too, and
   the context files you relied on (the contract consumed, the model extended, the permission invoked;
   the plan's `Paths` and dependencies are candidates, not a list to copy). A context file that later
   changes makes the review stale. An `APPROVED` that leaves a changed file out is refused by name.
7. **Record the verdict.** REIN computes the base the change is judged from; pass `--base` when your
   brief gives one, exactly as given.

   ```bash
   rein review record --change <name> --base <ref the change started from> \
     --verdict APPROVED|CHANGES_REQUESTED --files <comma-separated> --reviewer <who-you-are> \
     --findings "BLOCKING: ...|IMPORTANT: ...|SUGGESTION: ..."
   ```

   Severities: `BLOCKING` is a confirmed defect, written `BLOCKING: <file:line> expected: ... observed:
   ... evidence: ... breaks: ...` (evidence: a test or command you ran, or for a race the interleaving;
   breaks: the criterion, contract or invariant); `rein review record` refuses one missing any part.
   An unconfirmed suspicion is `IMPORTANT` (does not block `APPROVED`); `SUGGESTION` never costs a
   round. `CHANGES_REQUESTED` needs at least one `BLOCKING`; `APPROVED` tolerates none. Empty
   file lists, a missing reviewer and `implementer` as the actor are refused.
8. Report the verdict; with `CHANGES_REQUESTED`, findings precise enough to act on without asking you
   (file, what is wrong, what is missing). Stop.

## Approval is bound to a state

`rein review check --change <name> [--base <current base>]` re-hashes the declared files: an `APPROVED`
is valid only for the exact code reviewed. It fails for a file changed since the base and never
reviewed, or when a moved base touched a reviewed file or the plan's `Paths`. An episode with no base
never approves ("the episode records no base ... re-record it"). Run it before merging or archiving. **Exit 126** means the files that need review cannot
be determined (unknown ref, shallow history, several merge bases): neither stale nor approved; fix the
ref and re-run, and report no approval meanwhile. Do not modify product code during a review: it would
make your own verdict stale.

This skill does not fix its findings (the implementer does; a new invocation re-reviews), tick
checkboxes, merge or archive.

## Bounded re-review

`CHANGES_REQUESTED` → fix → a new invocation, episode and verdict. A fix to a reproducible defect or a
`BLOCKING` finding brings a test that fails without it (red on the commit before, green on the fix);
without one the fix is `IMPORTANT`, `BLOCKING` if the defect still reproduces. Review only the fix, but
declare every changed file again. Rounds are bounded: by default 2 rounds (one fix round, then one
final audit); `rein ship` owns the count (`ship.maxAuditRounds`), or the user when auditing by hand. At the limit without `APPROVED`, escalate to a human
and say what is unresolved; never simulate approval. A judgement only the user can give is reported as
their decision (which task, what to judge), not spent as a round.

## Limits

One change, one verdict, one episode per invocation. A green mechanical part never approves alone:
the judgement is always done. Never approve your own implementation or a change you edited; ask for
another session. Never report a check you did not run or evidence you did not read.
