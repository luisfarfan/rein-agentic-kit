# The laboratory: from real use to a better REIN

REIN can recommend an experiment. It never changes its own code, instructions or policies, and never
approves a change to itself.

1. **Find a pattern.** Run `rein token-report --sessions --days 7`. If a finding says
   `insufficient-data`, do what its `measure` line says first.
2. **Open a case.** `--case <finding-id>` prints a template with the anonymous evidence. Write the
   hypothesis, and what result would prove it wrong.
3. **Reproduce it in isolation.** Build a small invented project. Never copy real code, prompts,
   transcripts, names or paths.
   - If REIN's own logic decides it (a check verdict, a retry, escalation, recovery, quota), write a unit
     test that fails on the current version. No model is needed: see
     [`tests/test_run_stability.py`](../tests/test_run_stability.py) (decisions, and the whole driver on
     a fake Orca) and [`tests/test_check_evidence.py`](../tests/test_check_evidence.py) (real pytest output).
   - If it depends on how a model behaves, reuse the
     [fixture](research/2026-11-29-native-first/live/fixture.py) and its
     [hidden checks](research/2026-11-29-native-first/live/check.py), or write another pair like them.
4. **Compare it with the current version.** Keep the same task, acceptance checks, permissions and
   settings, and change one thing. Run each arm more than once before saying anything general. Judge
   correctness and rework first, then time to a verifiable result, then tokens by model. Using fewer
   tokens is no improvement if the result is wrong or needs more rework.
5. **Get an independent review** from someone who ran neither arm and didn't write the change.
6. **A person decides.** Merge the change with its test, or record why not. Put the case and its result in
   `docs/research/<date>-<topic>/`, using totals only. After real use, compare a new window with the saved baseline.

Questions worth testing: native Sonnet or native Opus; Opus alone or with selective delegation;
native or Ship for work that really is parallel; context size; how finely to split tasks; recovery
from failures; reusing verification results; and the cost of starting an agent.
