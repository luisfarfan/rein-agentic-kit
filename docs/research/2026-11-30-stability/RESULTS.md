# Stability and observability: REIN 2.3.0 (2026-11-30)

Aggregates only, from one machine. **Tokens processed are not quota or billing.** Nothing here supports a
saving, speed or quality claim.

**Corrected in 2.3.1:** the verification figures below are too low. See the [new measures and adoption steps](2.3.1.md).

## Defects in 2.2.0, reproduced and fixed

The same inputs, run on the 2.2.0 code and on this release:

| Input | 2.2.0 | 2.3.0 |
| --- | --- | --- |
| Refused connection in the middle of a long output | code | unclear: the owner is asked |
| `build` with no network | code | infra: only the check runs again, once, then the owner is asked |
| Gate report with no result for the slot it says failed | no evidence, so a Verification could speak for it | unreadable |
| Two different test failures, as in a flaky suite | **Opus** | the same model retries |
| The same defect twice | asked the owner | the authorized stronger model, with measured capacity and within `maxRetries` |

A real `rein gate --json` run gave the expected verdict for long output with infrastructure in the middle,
a build without network, a real type error and a killed process. The
[reference](../../reference.md#what-a-red-check-proves) has the full rules.

## What Orca says about models

The recorded real `worker-start` answer returns as `effective` exactly the alias that was requested
(`haiku`). It shows what Orca configured, not what the provider served. The one past worker that
could be queried reported no model. So REIN says `reported`, `substituted` or `unverified`, and only
transcripts show the model that was served. No live Ship run was made for this release: the only
sandbox registered in Orca had unfinished work and depends on a repository that this work must not
touch, and Orca's CLI can't remove a newly added repository.

## Native Sonnet on a researched prompt

This is the [earlier task, with its hidden checks](../2026-11-29-native-first/RESULTS.md#live-comparison-one-small-task-one-run-per-mode).
It was run once, headless with project settings only, and 5 tool calls were denied.

| | Native Sonnet (now) | Native Opus (earlier run) |
| --- | ---: | ---: |
| Hidden checks passed | 347 of 347 | 347 of 347 |
| Reported duration | 57 s | 60 s |
| API-equivalent cost reported | $0.25 | $0.37 |
| Tokens processed | 422k | 209k |

On this one small task, Sonnet was enough. It processed about twice as many tokens at a lower reported
cost, so tokens alone can't rank models. The runs were on different days, and the allowed tools may
have differed. One run each doesn't support a general claim.

## The baseline (30 days)

`rein token-report --sessions --days 30 --save <file>`, with message ids counted once:

| Measure | Value |
| --- | ---: |
| Tokens processed | 45.1B (98.1% cache reads) |
| Opus | 88.1% |
| Native subagents / interactive / Plan or Discover | 38.8% / 37.4% / 17.3% |
| REIN workers / auditors | 5.8% / 0.7% |
| Tokens in turns with 200k or more of context | 77.0% |
| Opus subagents whose launch named no model | 458 (8.93B tokens) |
| Opus subagents whose launch named one | 58 (0.97B) |
| Opus subagents where it isn't known | 492 (5.88B) |
| Verification commands, repeated without a visible change | 2.0% to 24.6% of about 6,600 |

- **This corrects the November report.** It said transcripts can't show whether a subagent's model was
  chosen. Claude Code's `.meta.json` beside each subagent often can. It's unknown for about half of the
  Opus subagents in this window.
- **The range for repeated checks is deliberate.** Matching exact command text found almost none,
  because what surrounds a check changes each time. Comparing only the check itself gives a low or a
  high figure, depending on which shell commands are treated as edits. REIN reports both and says there
  isn't enough data to conclude.
- A fixed window can't be reproduced once Claude Code deletes old transcripts. The saved file can be compared.
- This host had no Ship events yet. They start with 2.3.0.

## How it was checked

- The full suite passed on the audited commit: 2,456 tests, 27 skipped. Four tests need pnpm, whose
  global version disappeared from this machine during the work. They fail the same way on 2.2.0, and
  pass with the version set only for the test process.
- An independent advanced reviewer audited it six times. It found 13 blocking defects, then 5, 2, 1 and
  1, and approved the sixth round. Many were in the first fixes. The classifier started with patterns for
  errors and ended with a short list of proof that is accepted. Regression tests cover the blocking defects.
- An economical model built the report. Reviewing its work showed that its count of repeated checks
  (zero) was correct but measured the wrong thing, as described above.

## Limits that stay

- **Orca:** it repeats the configured model or reports none, and doesn't report which model a Quick
  implementer runs. Quota depends on its observations, and an account change applies to the whole host.
- **Providers:** only Claude Code transcripts are read. They don't show the account, quota per token, or
  whether native work was correct or integrated.
- **Classifier:** text can't always prove whose fault a failure is. Anything REIN doesn't recognise is
  `unproven`: a worker can retry it, but it never escalates. A setup message nobody has listed can still
  appear beside a recognised finding. A suite that prints connection errors while it passes asks more
  often, and one test that is flaky in the same way twice still counts as the same defect.
- **Certification:** a worker's checks and the driver's can still overlap. That belongs to the
  project's pipeline ([integration points](../../reference.md#configuration)).

## Adopting it in a consumer (a separate, coordinated step)

1. Update the REIN revision. Open runs keep working; an escalation count saved by 2.2.0 doesn't carry over.
2. Before starting, save a baseline: `rein token-report --sessions --days 30 --save <file>`.
3. Automation that answers questions may see fewer `task_gate` ones for infrastructure and more when
   the evidence is incomplete. Their options are the same. Custom gate runners must print the report of
   `rein gate --json`, because a red gate with any other output is now `unreadable`.
4. Leave `ship.requireReportedModel` off unless refusing unreported models is worth losing those launches.
   With it on, Quick launches nothing.
5. Connect certification through the integration points above once the Testing and CI/CD work is finished.
6. After a week of real use, run `--days 7 --compare <file>`, and take at most one finding to
   [the laboratory](../../laboratory.md).
