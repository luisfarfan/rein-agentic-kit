# Independent review: engineering refactor cc664b12

Verdict: APPROVED

- Repository: ~/Developer/products/proxima/worktrees/engineering-rein-3-contract (branch rein-3-contract)
- Commit: cc664b12 ("refactor(rein): bring the 3.0 contract code within the quality gate"), reviewed as `git diff 30455869..cc664b12`
- Reviewer: independent; did not write the change. Read-only (worktree untouched).

## Method
Read the full diff of all 9 files and compared each extracted or moved function with its original body line by line.

## Function-by-function comparison
| Old code | New code | Result |
|---|---|---|
| integration_state.change_view (row filtering) | change_rows (integration_state.py:99) | Same: if there is an entry, filter by the source sha; else if head is set, filter by head and fall back to all rows; else return all rows. |
| change_view (entry branch) | entry_fields (:110) | Same keys and values. The held override still applies only when the state is waiting and hold_until > clock(). published_at is set only when the entry is published. |
| change_view (verifying / published / last branches) | candidate_fields + verifying_fields (:121-:144) | Same if/elif order. In the published branch the proof is still `entry.proof or {}` and is returned (this is the fix for the regression the author mentioned). When there is no entry, last is set and the state is integrated, the proof is still built from last. A verifying entry that is absent from active.sources still falls through to `last`. Run stringification is unchanged. |
| integration-queue.integration_tip / proof_problem / status_report | integration_state.py:182-:233 | Moved verbatim (only type annotations added). A non-SHA head still returns unknown. A proof problem still downgrades to state unknown with published_at None. The exception set is unchanged: (ValueError, SubprocessError). |
| main(): status --change/--head handling | answer_status (integration_state.py:236) | Same: `--head` without `--change` still calls parser.error (exit 2). The whole-queue path still returns False and goes on to the locked-state branch. The function is only reached when command == "status". |
| main(): operate + launchctl kickstart | operations.request_and_wake (integration_operations.py:122) | Same call, condition (state == "requested" and darwin) and output. |
| candidate-handoff.status tail | integrated_report / undelivered_report | Same order of checks, messages and states. The `report["run"]` mutation is preserved. |
| integration-candidate.review_record snapshot path | snapshot_record | Same: exceptions, messages, every equality condition, and the return tuple. |
| review_record episode parse | read_episode | Same messages for Unsupported and Invalid. |
| source_review per-file loop | reviewed_entry + dict comprehension | Same checks and messages, in the same order. |
| source_review deletions | deleted_entries + update | Same. It raises before any merge; on success it overwrites the same keys. |
| source_review hint | coverage_hint | Same text for schema 1 and schema 3; an empty `gone` gives "". |
| integration_reviews.approval_revoked tail | later_review_differs | Expression is identical. |
| verifier_review_problem cover check | review_misses_queued | Expression is identical, and the message is unchanged. |
| rein_episodes.read | valid_path / read_entry / read_deleted | Same validations, messages and Invalid order. Schema-3 modes are now recorded after the digest check instead of before; on failure it raises anyway, so there is no observable change. read_deleted runs the same checks against `digests`. |
| episode_fixtures, execution_engine | annotations / `from __future__` only | No behaviour change. |

## Importers and module state
- integration-queue.py re-exports `change_status` and `status_report` (lines 22-24). test-integration-status.py:77 calls `queue.status_report`, and it passes.
- No other file references integration_tip, proof_problem or change_view outside integration_state.py (checked by grep over scripts/).
- New dependency: integration_state now imports integration_github. integration_github imports only stdlib plus integration-candidate, and integration-candidate does not import integration_state, so there is no import cycle.
- SNAPSHOT_PATHS (install-integration-worker.py:36) already lists integration_state.py and integration_github.py, so the installed snapshot resolves.
- integration_operations.py now imports `sys` and `Path`.
- No test file changed. No `noqa`, `skip` or `xfail` lines were added or removed in the diff.

## Findings
| Severity | Location | Finding |
|---|---|---|
| MINOR | scripts/integration-queue.py:708 | The `--head` help text was shortened, so `status --help` output changed. Flags, parsing, JSON and exit codes are unchanged. This is outside the stated "no output change" only for the help text. |
| MINOR | scripts/integration_state.py:182-233 | proof_problem now resolves integration_tip and candidate inside integration_state. A future test that patches `queue.integration_tip` would silently have no effect. No current test does this. |

There are no BLOCKING or IMPORTANT findings. I found no fail-open change: missing proof, non-SHA head, change or head mismatch, revoked approval, unreadable episode and verifier review problems all keep their original outcomes.

## What I ran
All commands were run from the worktree.

`PROXIMA_TEST_EPISODE_SCHEMA={1,3} python3 scripts/<t>.py`. Every count below is the same under schema 1 and schema 3:

| Suite | Tests | Result |
|---|---|---|
| test-integration-queue | 38 | OK |
| test-integration-candidate | 12 | OK |
| test-integration-status | 16 | OK |
| test-candidate-handoff | 20 | OK |
| test-integration-operations | 28 | OK |
| test-rein-episodes | 27 | OK (3 skipped) |
| test-rein-hooks | 8 | OK |
| test-execution-engine | 52 | OK (1 skipped) |
| test-install-integration-worker | 11 | OK |
| test-integration-cycle | 2 | OK |
| test-integration-profiles | 4 | OK |

Total: 218 tests per schema.

- test-hooks-python39 (schema 3) printed "hooks: 4 start on Python 3.9".
- Quality gate: `echo "refs/heads/rein-3-contract <HEAD> refs/heads/rein-3-contract 000…0" | sh scripts/hooks/quality-pre-push.sh` printed `quality: clean — proxima-engineering a21b872b68..cc664b1280, 18 changed file(s)`.

## Not verified
- test-quality.py: stopped before it finished because it ran for more than 3 minutes; no result.
- test-hooks-python39 under schema 1: no output was captured.
- No empirical old-versus-new comparison on an archived tree: equivalence rests on reading the code plus the suites above.
- Other suites in scripts/ (for example test-execution-control and test-ci-runs) were not run.
