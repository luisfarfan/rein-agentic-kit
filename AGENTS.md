# REIN development

One shared core lives in `plugins/rein`; provider manifests must point at its
existing skills. Keep runtime dependencies empty and preserve CLI contracts.
Use native execution when sufficient; Orca owns delegated execution.

Run `python3 -m unittest discover -s tests -q` for regression validation.
For REIN workflows, load only the requested skill and its provider guide.

<!-- rein-entry:start -->
## REIN task entry

Start from what the prompt already settles. A researched prompt (findings, decisions,
criteria) replaces Discover and Plan: spot-check the claims the change depends on,
investigate only the gaps, then implement. Never re-ask an authorized decision; report
stale assumptions and conflicts. Otherwise inspect relevant code and tests first.
Reuse findings instead of repeating reads.

Work natively by default. Length, file count or several repositories never justify a
workflow. Delegate separable work to native subagents when it saves time or cost:
Sonnet for searches, inventories and defined implementation; Opus only for architecture
or high-risk review. Name the model on every call (the default may inherit this
session's), give a bounded brief, isolate concurrent edits, and take back a short
result. Keep decisions and integration here. Let commands do the waiting; never poll.

- `rein-discover`: an open question could change correctness or scope. Resolve it
  before that implementation. Investigation-only requests stay read-only; at the
  limit, report the missing evidence instead of guessing.
- `rein-plan`: requirements or dependencies need a verifiable plan.
- Quick: requested delegation. Ship: durable state, recovery or cross-provider
  coordination worth its cost.

Run targeted checks while working. Final certification belongs to the project's
pipeline; without one, verify locally. Missing tools, capacity or evidence are never
approval. Changes to security/permissions, money, durable state, concurrency or service
contracts need an independent audit, however small; never approve your own
implementation. Preserve evidence freshness, worktree isolation, authorization and
quota brakes; unknown/unusable capacity cannot authorize new workers.

Load only the selected skill and its provider guide. `rein route` is optional. Iterate
only when requested, with limits and a success check. Reconsider affected conclusions
when code or assumptions change.
<!-- rein-entry:end -->
