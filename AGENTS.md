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

Work natively by default; length, file count or several repositories never justify a
workflow. Delegate separable work to native subagents when it saves time or cost: Sonnet
for searches, inventories and defined implementation, Opus only for architecture or
high-risk review. Name the model on every call, bound the brief, isolate concurrent
edits. Keep decisions and integration here.

- `rein-discover`: an open question could change correctness or scope. Resolve it
  before implementing; investigation-only stays read-only.
- `rein-plan`: requirements or dependencies need a verifiable plan.
- Mechanism is chosen when executing, not in the plan: native while the owner is present
  (one implementer per unit); Quick when delegation is requested; Ship for
  unattended runs, durable state, recovery or cross-provider coordination.

Order: unit gate (`rein gate --tier task --base <ref>`), audit, certification,
delivery. Certify once: a declared certifier (`gate.certifier`) owns the checks it covers,
so never repeat them locally; with none, run it locally after the audit. `rein status`
says what evidence stands for this tree. Missing tools, capacity or evidence never
approve. Security/permissions, money, durable state, concurrency or service contracts
need an independent audit, however small; never approve your own implementation. Preserve
evidence freshness, worktree isolation, authorization and quota brakes; unknown capacity
cannot authorize new workers.

Load only the selected skill and its provider guide. Iterate only when requested, with
limits and a success check. Reconsider affected conclusions when assumptions change.
<!-- rein-entry:end -->
