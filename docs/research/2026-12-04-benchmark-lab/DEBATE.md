# Debate: the adversarial critic's attack on the results

**How it ran.**
- A fresh Opus 5.5 session on the benchmark account, in the clean headless environment, read-only.
- It read every results document and checked numbers against the raw run files, the level 2 logs
  and the sandbox clones (`git`).
- It had no stake in REIN and no instructions to defend anything. Its brief was to find
  overclaiming, misread numbers, confounds and missing caveats.

**Round 1** attacked the drafts written before E at t3, the clean Opus re-audits and the
integration tier had finished. It raised **6 major and 9 minor findings**.

The "author's check" column is the authors' own verification, done before arbitration. The rulings
are in [ARBITRATION.md](ARBITRATION.md).

## Major findings

| # | finding (critic) | author's check |
|---|---|---|
| M1 | **L2-1b left out a sixth fresh audit, which blocked the change.** An Opus audit with the generic prompt, which the authors believed they had stopped, kept running. It ended CHANGES_REQUIRED with D2 reproduced, and its log was set aside. It also shared its clone with two of the counted Opus audits while they ran | **Confirmed.** The stop command matched the wrapper scripts but not the `claude` process, which kept writing to the renamed log. Result: $2.66, 1,031 s, D2 reproduced with alembic after it forced the adverse row order. Both counted Opus audits overlapped it in the same clone. They were rerun, each alone on a fresh clone (EXPERIMENTS, L2-1b) |
| M2 | **D's two "escaped regressions" came from the audit's own fix round,** not from the original implementation | **Confirmed.** The recovery commit `2b8bfbcc4` edits exactly the lines that the audit fix `d58ef3844` added to `use_cases.py`. Both tests pass at `956d0b766`, before the audit (16 of 16; the log `l2/ci/pre-audit-escapes.log` was saved after the arbiter asked for it). The audit's fix round was verified only by REIN's task gate, which did not select them |
| M3 | **The target's cost projection priced an audit that approved the flawed candidate.** The audit that caught the defects used about 1.5 times the tokens, an estimated ≈ $3.2, so the target's saving against D is ≈ 0 | **Confirmed in direction.** The token ratio is in `runs/t3-D-202612050343/metrics.json`. The dollar figure is the critic's estimate |
| M4 | **The arms' "own test time" was mostly what kept them clean.** A spent 1,363 s and D 745 s on **integration** tests in the loop. B ran none, and B alone broke 33 integration tests | **Confirmed.** In `checked_commands`, A ran 22 integration-test commands (1,363 s), D ran 16 (745 s), B ran 0. Unit, affected and gate commands: A 1,019 s, B 1,201 s, D 840 s |
| M5 | **The audit routing rule rests on a criterion invented after the fact** ("noticed") and on confounded cells: different prompts, a run without a DB, shared clones, a richer in-arm brief | **Accepted in substance.** HE1 was registered on seeded recall, and the L2-1b cells are n = 1 per prompt and model |
| M6 | **"D best quality" and HF2 are not supported at this resolution.** A's only confirmed defect is behaviour that follows the spec literally, and A's own test asserts it. The gap is 1 point from one rater, with partial blinding | **Confirmed.** The reviewer's own reproduction note on k3-d1 says "spec-literal behaviour, asserted by k3's own test" |

## Minor findings

| # | finding | author's check |
|---|---|---|
| m7 | The time and noise rule is inconsistent: A against D at t1 is 302 s, or 29 %. Certification windows vary 93 %, not 59 %. A ran last at t3, in the quietest window. Load affects tokens through polling turns. The machine index is measured in the certification window, not the arm window | confirmed: 1,334 − 1,032 = 302 |
| m8 | If Opus's non-blocking verdict on s2 is "correct", Sonnet's blocking verdict on s2 is an over-classification | a judgement call, left to the arbiter |
| m9 | D's gate ran 103 s, 4 s and 4 s, not "about 100 s each". HD2 is supported outright: single commands of 462, 387 and 499 s exceeded a suite | gate timings confirmed. **The arbiter rejected the HD2 half:** the long commands cited were not selections |
| m10 | D's extra time at t1 was a 499 s test command more than the 105 s audit | confirmed |
| m11 | The coverage evidence: D's two escapes are one event; coverage at the head is not a map at the base; selection size and testmon were not measured | accepted |
| m12 | The recovery prompts listed every failing line, known failures included, without marking them as known. So the out-of-scope "fixes" are partly the harness's doing | **Confirmed.** The recovery brief is harness text. The behaviour is attributed to it |
| m13 | The Discover inference drawn from B is confounded by B skipping integration tests | accepted |
| m14 | RAW-METRICS rounds costs to "13"; load medians are rounded inconsistently; PROTOCOL's change-log header says every entry precedes the runs; the docker-shim bounds are not "similar" | confirmed; the cost format was already fixed in the renderer |
| m15 | Missing for a decision-maker: the cheapest equally supported option is never priced; the net value of the audit; which results changed after exclusions; total spend; an honest headline | accepted |
