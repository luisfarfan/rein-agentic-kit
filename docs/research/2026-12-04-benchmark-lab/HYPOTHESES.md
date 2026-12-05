# Hypotheses (registered before measurement)

Each hypothesis states what would support it and what would refute it, so a result cannot be
reinterpreted afterwards. "Test" names the experiment from PROTOCOL §10, or the end-to-end runs (L1).
Hypotheses that the budget cannot reach are marked as such in RESULTS.md, never inferred.

## A. Reasoning distribution

| # | Hypothesis | Test | Supported if | Refuted if |
| --- | --- | --- | --- | --- |
| HA1 | Opus orchestration is not needed for small and medium tasks: a Sonnet-only session reaches the same certified quality | A vs E (L2-1) | E is certified wherever A is, with no more confirmed defects | E fails certification, or has more confirmed blocking defects, on a task A passes |
| HA2 | Discover delegated to Sonnet yields a plan as good as Opus's for less Opus | L2-4 | blind plan scores within 1 point (0–10) of each other; Opus tokens ≥ 50 % lower | Sonnet's plan misses a requirement or dependency that Opus's catches |
| HA3 | On small and medium changes, merging Discover and Plan loses nothing | L2-4 | merged plan scores ≥ separate plan − 1 | it misses a dependency the separate flow finds |
| HA4 | What the orchestrator needs back from Discover is a short brief (findings + file list), not file dumps | L1 metrics: orchestrator context growth vs plan quality | arms that delegate Discover keep orchestrator input tokens ≥ 30 % lower with no quality loss | quality drops when the orchestrator does not read code itself |

## B. Granularity and execution

| # | Hypothesis | Test | Supported if | Refuted if |
| --- | --- | --- | --- | --- |
| HB1 | One agent per task costs more than grouping by dependency, without speed gains, when tasks share files or form a chain | L1: A (1 implementer) vs B vs D (groups) on the medium and complex tasks | per-task fan-out shows ≥ 15 % more tokens and no wall-time gain > 20 % | per-task fan-out is > 20 % faster at equal quality |
| HB2 | Parallel implementers pay off only for truly independent parts | L1 medium task (independent parts) vs complex (chain) | B's speed-up appears on the medium task but not on the complex one | B is faster on the chain too, or slower on the independent task |
| HB3 | Agent count is not effective parallelism | L1 metrics: max concurrent agents vs wall time | wall time does not fall in proportion to agents launched | — (descriptive) |

## C. Integration

| # | Hypothesis | Test | Supported if | Refuted if |
| --- | --- | --- | --- | --- |
| HC1 | Deterministic integration (git) suffices; an integrator agent is needed only for semantic conflicts | L1: conflicts recorded in B and D; their resolution | no semantic conflict arises, or the orchestrator resolves each in < 5 min without a dedicated agent | a conflict needs a dedicated agent, or deterministic integration ships a broken merge |

## D. Testing and CI

| # | Hypothesis | Test | Supported if | Refuted if |
| --- | --- | --- | --- | --- |
| HD1 | Affected tests per change plus one certification of the integrated candidate minimise time to a certified candidate without more late failures | L1 certification results + L2-3 replay | candidates verified only with affected tests do not fail certification more often than those that ran more | certification catches regressions that per-task affected tests missed in ≥ 1 of 3 candidates |
| HD2 | Some test selection costs more than the suite it replaces | measured durations in L1 (`test:impact` rebuilds, selections) | at least one selection run is longer than the corresponding full unit suite | — (descriptive; the prior lab saw 406–472 s selections vs 203–219 s suites) |
| HD3 | Equivalent verifications repeat on unchanged trees | L1 metrics (identical command, no edit between) | repeats ≥ 10 % of verification time in some arm | — (descriptive) |

## E. Audit

| # | Hypothesis | Test | Supported if | Refuted if |
| --- | --- | --- | --- | --- |
| HE1 | An Opus auditor finds more real defects than a Sonnet auditor on Sonnet code, at an acceptable false-positive rate | L2-2 (same candidates + seeded defects) | Opus recall on seeded defects ≥ Sonnet + 20 points, confirmed-finding precision ≥ 70 % | Sonnet's recall is equal or better, or Opus precision < 50 % |
| HE2 | One audit of the integrated candidate catches what per-task audits catch | L2-2 on D's candidate vs per-group audits (seeded defects across groups) | the candidate audit finds ≥ 90 % of seeded defects | it misses cross-group defects that per-task audits find, or vice versa |
| HE3 | Requiring reproduction of blocking findings removes false positives without losing real defects | L2-2: findings with vs without reproduction | ≥ 1 unreproducible finding is dropped and no seeded defect is lost | a seeded defect would be dropped for lack of reproduction |

## F. Orchestration and complexity

| # | Hypothesis | Test | Supported if | Refuted if |
| --- | --- | --- | --- | --- |
| HF1 | A well-orchestrated native flow matches REIN Lean's quality at lower time and tokens | L1: B vs D | B is certified wherever D is, with ≤ the same confirmed defects, and ≥ 20 % faster or ≥ 15 % fewer tokens | D is certified where B is not, or has fewer confirmed defects at similar cost |
| HF2 | REIN's policy core (plan-check, bounded gates, one audit with reproduction) prevents defects that native flows let through | L1: confirmed defects and hidden-test failures, D vs A/B | D has fewer confirmed defects or hidden-test failures than A and B on at least one task | no difference, or D has more |
| HF3 | Human interventions come from the flow, not from the task | L1: interventions per arm | interventions differ by arm on the same task | — (descriptive) |

## Explicitly outside this benchmark

These cannot be tested without Orca:
- REIN Ship's durable recovery;
- cross-provider coordination;
- Quick's value against native.

They remain as the prior lab left them.
