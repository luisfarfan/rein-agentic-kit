# Adversarial engineering lab (2026-12-04)

A first mission: research and isolated experiments on REIN 2.5.x and its use in PROXIMA Engineering. No
runtime change, release or distribution.

| Read | For |
| --- | --- |
| [RESULTS.md](RESULTS.md) | the target architecture, rulings, keep/modify/freeze/remove, comparison with 2.5.x, acceptance criteria, adoption plan, unproven list |
| [ARBITRATION.md](ARBITRATION.md) | the independent arbiter's re-derivations and rulings (published unchanged) |
| [DEBATE.md](DEBATE.md) | what each critique round changed, per decision |
| [EVIDENCE.md](EVIDENCE.md) | facts (R1–R6), corrections and experiments (X1–X7), aggregates only |
| [PROTOCOL.md](PROTOCOL.md) | roles, decisions A1–A14, evidence grades, round limit, stop rule (frozen before any proposal) |
| [PROPOSALS-R1.md](PROPOSALS-R1.md) · [R2](PROPOSALS-R2.md) · [R3](PROPOSALS-R3.md) | the architect's proposals, round by round |
| [experiments/](experiments/) | synthetic, reproducible tests (below) |

## Reproducing the experiments

Run from the repository root. Neither suite is part of `tests/`, so the regression suite stays green.

```sh
# X4: heavy Verification lines REIN 2.5.2 treats as targeted.
# 9 Rein252* tests FAIL by design (they are the finding); 3 controls/references pass.
python3 -B -m unittest discover -s docs/research/2026-12-04-adversarial-lab/experiments/x4_heavy_verification/tests

# X5: what 2.5.2 does with a stacked change (19 tests, temporary git repos, ~20 s).
# They PASS today because they assert the current cumulative behaviour; P6‴ must flip them (AC4).
python3 -B -m unittest discover -s docs/research/2026-12-04-adversarial-lab/experiments/x5_stacked_plan -p 'test_*.py'
```

The researchers' and engineers' raw tables, per-run data and scripts that read real records stayed in
the session scratchpad: they name real paths and runs, so they are not committed here.
