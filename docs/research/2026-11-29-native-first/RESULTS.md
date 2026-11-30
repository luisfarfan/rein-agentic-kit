# Native first, model aware: evidence (2026-11-29)

Aggregates only. They come from one machine's Claude Code transcripts over 30 days, read
with `rein token-report --sessions --days 30`. **These are tokens processed**, mostly
cache re-reads. They are not new tokens, billing or subscription quota. Codex and other
providers are not included, and a transcript does not say which account paid. Categories
are heuristics, and 8 files could not be read (2,963 were).

## The counter was wrong

Claude Code writes one record per content block and repeats the message's `usage` in each.
`token-report` added up every record. In the main transcripts of the window, that gave
75.1B tokens instead of 35.5B (2.1x) and 221,763 turns instead of 107,175. That check
counted each id once per file, in whole transcripts modified in the window, so its total
is not comparable with the table below.
[The October 28 study](../2026-10-28-post-sdd/INFORME.md) added up records the same way.
Its absolute tokens and turns are overstated and its shares are unverified, so none of
them is a baseline for this one. Each message id now counts once, across files too, and
rows recorded with the old method are shown as not comparable.

## Where the tokens go now (45.3B, 172,128 turns)

| Category | Tokens | Share |
| --- | ---: | ---: |
| Native subagents | 17.56B | 38.7% |
| Interactive sessions | 16.92B | 37.3% |
| Sessions that used Plan or Discover (all their work, not only planning) | 7.84B | 17.3% |
| REIN implementation workers | 2.69B | 5.9% |
| REIN auditors | 0.32B | 0.7% |

- Cache reads are 98.1% of the total. Opus processed 87.9%.
- **Subagents running on Opus are the second-largest item: 15.83B, 34.9% of everything and
  90% of all subagent turns.** Interactive sessions on Opus are slightly larger (15.92B). The transcripts do not say how much of that was a
  deliberate choice and how much was inherited.
- All of REIN's Claude implementation workers ran on Sonnet.
- The median peak context was 679k in Plan/Discover sessions and 171k in subagents. The
  window had 137 compactions.
- Turns that followed a background notification took 30.8% of main-session tokens (21.5%
  of turns). They include the real work done after it, so this is **not** all waste.
- Turns that only waited or polled were about 0.68% of main-session tokens. The
  classifier is strict, so some waits are missed. `rein watch`-only turns were 24, or
  0.03%. The 60-second loop was a design defect, but **not** a large cost in this window.

Implementation, planning, supervision and retries inside interactive sessions and
subagents cannot be separated reliably, so no share is given for them.

## What changed and how it was checked

| Scenario | Evidence |
| --- | --- |
| Researched prompt, small change, sequential or parallel work, several repositories | Instructions only (`ENTRY.md`, `rein-plan`); tests check the size and shared copy of the entry block, not its effect on a model |
| Infrastructure failure, hung check, gate left by an earlier version | Before: `retry` started another implementer. Now it runs only the check again (`tests/test_model_policy.py`, `tests/test_ship_async_gates.py`) |
| Lost question after a restart | Asked again from the saved state, with no new worker (`tests/test_model_policy.py`) |
| Repeated code failures | Opt-in escalation after two, only with measured capacity |
| Orca launches another model | In Ship and Quick audits: asked to stop, and its result is not taken. The allowed list is saved before a Ship launch and checked again on adoption (tests on a fake Orca, no live run). Quick cannot check which implementer Orca started, and code a refused worker left stays in the worktree for the owner to check |
| Long wait | Before: up to one model turn per 60-second window, so up to 45 in a 45-minute wait. Now an untimed watch needs none while it waits, and a detached run needs none at all. This is how the commands work, not a measured saving |
| Host with no wake promise | The run stays detached and its questions stay pending (instructions; no live test) |
| Certification by the consumer | Already supported by `gate.integrationReady`: the repository gate becomes the task tier, and without a valid handoff the full gate runs here |

## Live comparison: one small task, one run per mode

The same researched task, with its decisions and criteria already settled, in two small
independent repositories ([fixture](live/fixture.py)). Hidden checks scored the result:
[347](live/check.py). The starting code failed 136 of 348, before one ambiguous case was
removed. All three modes passed every
one, committed their work and left no uncommitted files. For Ship, the same task was written
as a two-task plan, and an empty `tests/__init__.py` was added so each Verification could run
one module. The headless permission settings got in the way of both other modes. Native
had 4 tool calls denied. In Native + Delegation, each subagent had a command denied and the
director had to resume both, had two commands blocked itself and made two wrong-path
errors. That extra work is included in the figures and was not measured separately.
Native's time is its reported duration, Native + Delegation's is the time between the two
result files, and Ship's runs from just before launch until the watch ended.

| | Native | Native + Delegation | Ship |
| --- | ---: | ---: | ---: |
| Who worked | Opus, alone | Opus directing 2 parallel Sonnet subagents | 2 parallel Sonnet workers and 1 Sonnet auditor |
| Wall time | 60 s | 99 s | 107 s |
| Opus tokens processed | 209k | 413k | 0 (*) |
| Sonnet tokens processed | 0 | 385k | 1,391k |
| API-equivalent cost reported | $0.37 | $0.67 | not reported |
| Independent audit | no | no (the director reviewed) | yes, approved |
| Owner questions | 0 | 0 | 0 |

(*) Excludes the session that prepared the plan, launched Ship and read the result. That
work was not measured. Between launch and finish, that session spent no turns waiting: one
untimed background watch ended when the run did, and the host resumed the session.

- **In this run, delegating cost more and used about twice as much Opus.** The denied
  commands and resumed subagents are part of that, so the run does not show how much came
  from directing and reviewing. It does show that a cheaper implementer does not by itself
  make a task cheaper.
- Ship was the slowest and processed the most tokens, but it also ran the gates and an
  independent audit. Its cheap-model policy worked in a live run: each launch saved its
  `claude/sonnet` list and each task needed one dispatch.
- **This is not a controlled comparison.** The first two ran headless with project settings
  only. Ship's workers loaded the owner's full Claude profile (`launchProfile: default`), so
  their startup context is larger. One run per mode on a small task says nothing about
  larger tasks, general savings or quality. Tokens processed are not quota.
- Not run live: sequential features, infrastructure failures, architecture questions, long
  certification waits and orchestrator restarts. Where the table above covers them, it is
  with tests or instructions.

This change is also a real Native + Delegation case, with no control. An advanced main
session wrote the core, a Sonnet subagent wrote the token report, and an independent
advanced reviewer audited it. The reviewer found 5 blocking defects the author's tests had
missed, then 4 more (mostly incomplete fixes) in the second round, 2 in the third and 2 in
the fourth, and approved the fifth. Most were about judging a failed check: first from text,
then from different lines of the same output. `tests/test_check_evidence.py` now covers
that path on real pytest output, with a fake Orca and a stubbed guard.

## Limits

- **Nothing here supports a general percentage saving, a speedup or a quality claim.**
- A failed check is judged on the excerpts it reports. Infrastructure evidence that is only
  in the middle of a long output can be missed. It then counts as a code failure, which can
  start a worker and count for escalation. If a gate report is unreadable but the
  Verification result is not, only the Verification is judged.
- Earlier small native-versus-REIN comparisons are in the
  [follow-up](../2026-11-01-followup/RESULTS.md) and the
  [October study](../2026-10-28-post-sdd/CIERRE-PROVISIONAL-FASE2.md).
- A worker's own checks and the driver's can still overlap: the worker's claim is not
  trusted evidence. They are reused only through the gate cache or the execution runner.
- Orca observes each Claude account, but `account select` applies to the whole host.
  REIN never switches accounts.
- An escalation can be caused by a suite that is flaky in two different ways.

## Adopting it in a consumer (a separate, coordinated step)

1. Update the REIN revision. Runs that are already open keep working.
2. Replace the adopted `ENTRY.md` block in the project's `AGENTS.md`, and remove any
   instruction to renew `rein watch --timeout 60`.
3. If plans span repositories, name the plan repository in those instructions. `rein-plan`
   no longer assumes one.
4. Optional: set `ship.models`. Make sure `flow.config.json` is valid JSON and `ship` is
   an object, because launches now refuse anything else.
5. Automation that answers gates must accept `task_gate` (`retry`, `fix`, `skip`).
   `retry` no longer starts a worker.
6. Runners can read `REIN_EXEC_*`. `PROXIMA_EXEC_*` is still set with the same values.
7. Mark a new token baseline, because the old one cannot be compared.
