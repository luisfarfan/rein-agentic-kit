# REIN development

One shared core lives in `plugins/rein`; provider manifests must point at its
existing skills. Keep runtime dependencies empty and preserve CLI contracts.
Use native execution when sufficient; Orca owns delegated execution.

Run `python3 -m unittest discover -s tests -q` for regression validation.
For REIN workflows, load only the requested skill and its provider guide.

<!-- rein-entry:start -->
## REIN task entry

Minimum Effective Structure: maximize agent autonomy, minimize imposed process, preserve
verifiable guarantees. Add structure only for a guarantee or measured value; prefer the host's.

Start from what the prompt settles. A researched prompt (findings, decisions, criteria)
replaces Discover and Plan: spot-check the claims the change depends on, investigate only
the gaps, then implement. Never re-ask an authorized decision.

Work natively; size or several repositories never justify a workflow.
Delegate separable work to native subagents when it saves time, context or cost, choosing
the cheapest authorized model the work's difficulty and risk allow; honor the user's
choices, `ship.models` and quota brakes. Name the model on every call, bound the brief,
isolate concurrent edits. Keep decisions and integration here.

- `rein-discover`: an open question could change correctness or scope. Resolve it
  before implementing; investigation-only stays read-only.
- `rein-plan`: requirements or dependencies need a verifiable plan.
- Mechanism is chosen when executing: native while the owner is present (one implementer
  per unit); Quick when delegation is requested; Ship for unattended runs, durable state,
  recovery or cross-provider coordination.

Order: unit gate (`rein gate --tier task --base <ref>`), audit, certification, delivery.
Certify once: evidence `rein status` says stands for this tree is reused, not re-run; a
declared certifier (`gate.certifier`) owns what it covers; run only what is missing.
Missing, stale or incompatible evidence, tools or capacity never approve. Security/permissions,
money, durable state, concurrency or service contracts need an independent audit, however
small; never approve your own implementation. Preserve worktree isolation, authorization
and quota brakes; unknown capacity cannot authorize new workers.

Load only the selected skill and its provider guide. Iterate only when requested, with
limits and a success check.
<!-- rein-entry:end -->
