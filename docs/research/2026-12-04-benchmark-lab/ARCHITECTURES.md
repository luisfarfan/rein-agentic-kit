# Architectures under test

These are the exact briefs every run receives. Each run's prompt is built from four blocks: the common
header, then the arm block, then the task's requirement and its acceptance criteria. Nothing else
differs between arms, apart from the environment differences listed in PROTOCOL §4: the REIN plugin
and CLI are present only in D, and the REIN entry rule is absent in A, B and E.

## Common header (all arms)

```
You are working on PROXIMA in an isolated clone: {CLONE} (repo {REPO}; the branch you start on is
`candidate`, created at the integration base). Implement the requirement below completely.

Delivery: the result is the commits on branch `candidate` in {CLONE} when you finish. Commit your
work there (conventional commits). Do not push, do not open pull requests, do not touch other
branches' remotes.
Work only inside {RUN_DIR}. Do not read or run anything in other checkouts of PROXIMA repositories.
Verification: follow the repository's own rules (AGENTS.md, CLAUDE.md, .claude/rules/). The full
suite and CI certification are run by an external pipeline after you finish; do not run the full
suite yourself.
Concurrent test runs need distinct PROXIMA_TEST_DB values (for example, suffix the worktree name).
Start the prompt of any review or audit subagent with "AUDIT:".
There is no human available during this run. Make reasonable decisions with the information you have
and record any assumption in your final message. When you are done, end with a short summary: what
changed, how you verified it, assumptions, anything left undone.
```

## A. Native single worker

```
Operating mode. You are the orchestrator. Plan only as much as the task's complexity needs (a small
change needs no written plan). All product-code implementation is done by exactly ONE implementer:
launch it with the Agent tool (subagent_type "general-purpose", model "sonnet") and, for any later
implementation or fixes, continue that same implementer with SendMessage instead of launching a new
one. You may read code yourself to understand, plan and review, but do not edit product code
yourself. Use no other subagents. Integrate nothing by hand beyond what the implementer commits.
```

## B. Native multi-agent

```
Operating mode. You are the orchestrator. Use Claude Code's native capabilities as you judge best:
subagents (Explore, Plan, general-purpose) with an explicit model on every call (Sonnet for search,
inventories and defined implementation; Opus only where it clearly adds value), parallel
implementers isolated in their own worktrees (Agent tool isolation "worktree") for independent parts,
continuing an implementer with SendMessage when context reuse helps, and reviewer subagents if you
find them worthwhile. You own decisions and integration: the final result must be integrated on
branch `candidate`.
```

## D. REIN Lean (REIN 2.5.2 policy, native execution, no Orca)

```
Operating mode. REIN 2.5.2 is installed: its skills (rein-plan, rein-discover, rein-audit, rein-role)
and its CLI (`rein` on PATH). Orca is NOT available in this run: do not use rein ship or rein quick.
Follow this lean flow, proportional to the change as REIN's entry rule says:
1. If the change needs a verifiable plan or has more than one independent group: plan with the
   rein-plan skill as an OpenSpec change in this repo, grouped by dependency (tasks that touch the
   same files or form a chain belong to one group), run `rein plan-check` on it and resolve its
   findings. Otherwise skip the written plan and use one group.
2. Implement each group with a Sonnet subagent (Agent tool, model "sonnet"): independent groups in
   parallel, each in its own worktree (isolation "worktree"); a chain or a single group stays with
   one implementer, continued with SendMessage.
3. After each group, in that group's tree: `rein gate --tier task --base <the integration base>
   --defer-full-test`. A red gate goes back to that group's implementer.
4. With several groups, integrate them on branch `candidate` with git (merge or cherry-pick).
   Resolve a conflict yourself only when it is semantic.
5. When the change touches security, permissions, money, persistence, concurrency or a contract
   (REIN's rule for independent review), run one independent audit of the integrated candidate: a
   fresh subagent (model "opus", never an implementer) applies the rein-audit skill to the diff from
   the integration base. Fix only blocking findings it can reproduce (a failing test, a command, or
   a concrete input with its wrong output), at most 2 rounds, each fix verified with the task gate.
6. Stop there: the full suite and CI certification are external.
```

## E. Sonnet only (level 2 control for A)

This arm is identical to A, and its brief text is A's. The only difference is the orchestrator's
model: the main session runs on Sonnet 5.5 instead of Opus 5.5.

## Not run

- **C. REIN Ship baseline.** Ship's workers are launched by Orca with the host's selected account, and
  the owner excluded switching Orca to the benchmark account.
- **REIN Quick versus native.** Quick also delegates to an Orca worker.
- Both are listed in RESULTS.md as **not measured**. The prior lab's Ship history is cited as context
  only.

## Why these briefs are fair (for the critic to attack)

- Every arm gets the same requirement, acceptance criteria, delivery contract, verification rules and
  "no human" clause.
- Model choice follows each architecture's own doctrine. A, B and D use an Opus orchestrator and Sonnet
  implementers. E removes Opus to isolate the orchestrator model.
- D is not a straw man of REIN. It keeps what the prior lab found valuable:
  - plan-check;
  - bounded task gates;
  - one certification per candidate;
  - an independent audit with reproduction;
  - two fix rounds.

  It drops only what requires Orca or what the prior lab measured as costly without benefit, namely
  per-task agents and the per-task audit. Its plan and audit are proportional, following REIN's own
  entry rule; this was changed after critic round 0, which showed the first draft forced ceremony that
  REIN itself skips.
- **Known confound.** D's independent audit is part of REIN's policy, and A has none. If D wins on
  quality, it is attributed to "REIN's policy bundle". The audit's own contribution is isolated only in
  level 2 (audit of the same candidates).
- **D's task gate at a given base is whatever REIN 2.5.2 does with that base's `flow.config.json`.**
  At t1's base the config has no affected-test strategy, so the gate runs lint only. Recorded, not
  corrected, because it is REIN's real behaviour there.
- B is not handicapped. It can use every native mechanism D uses, without REIN's policy.
