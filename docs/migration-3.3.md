# Adopting 3.3 (Minimum Effective Structure)

3.3 changes what REIN tells agents, not what it enforces. No command, flag, exit code, config key, plan
field or record format changed, so a repository on 3.2 needs **no configuration change**. A plan, a
ship state, a review episode or a gate log written by 3.2 is read by 3.3 unchanged, and the reverse.

## What an agent does differently

| Situation | 3.2 | 3.3 |
| --- | --- | --- |
| Ship/Quick auditor, tree unchanged since REIN's pre-audit gate | Runs the same gate again | Told the evidence stands; runs single tests only to confirm a finding |
| Same, tree changed / driver resumed / gate red / render waived | Runs the gate | Runs the gate (unchanged) |
| Quick with a handoff, a `gate.certifier`, or a check `rein status` still finds missing (an area only the integration base reaches, a `Verification` the change deleted, no test command, no base) | Runs the gate | Runs the gate (unchanged): `done`'s run is not the auditor's gate there. 3.3.0 missed the area, deleted-`Verification` and no-base cases; 3.3.1 fixes them |
| Native auditor | Runs every check, "nothing is reused" | Reads `rein status`; runs `rein gate` only for what does not stand |
| Five-axis judgement | Delegated to `agent-skills:code-reviewer`, else inline | The auditor does it; may delegate a specialised investigation |
| Discover | ≤ 8 calls / 3 minutes, no delegation | Proportional; read-only subagents allowed; backstop ~15 min / ~20 calls or the user's limit |
| Plan | `rein plan --gate` + model critique + dry run + confirmation | `rein plan --gate` every time; written when authorized (a request to write it is the authorization) |
| Native subagent model | "Sonnet for searches…, Opus only for…" | Cheapest authorized model the difficulty and risk allow; user choices, `ship.models`, brakes first |
| Ship worker / auditor brief | No time limit stated | States `ship.taskTimeoutMinutes` |

Unchanged guarantees: gates and their exit codes, tree identity (`gate_cache.snapshot`), the gate log
and `rein status`, `gate.certifier` ownership, review binding (`rein review record` / `check`, required vs
reviewed files, base movement, exit 126), independence of the auditor, 2-round audit cap, guard and
worktree isolation, quota brakes and unknown-capacity refusal, `ship.models`, Orca and FORJEN contracts
(`gate.execution`, `REIN_EXEC_*`, runner reports).

## PROXIMA Engineering adoption contract

Engineering vendors REIN at `skills/tools/rein/` from a pinned commit (today `ba8f9a1`, `rein--v3.2.0`)
with hashes in `policy/rein-upstream.json`, and carries its own entry rule in
`packs/proxima/rules/00-rein-entry.md`. Adoption is one change in Engineering, no repo configs:

1. Import `plugins/rein/` from the 3.3.1 release commit (tag `rein--v3.3.1`; not 3.3.0, see the Quick row above) exactly as
   `docs/rein-adoption.md` describes: `git archive` of that commit, symlinks materialized, every file's
   SHA-256 in `policy/rein-upstream.json` (`commit`, `tag`).
2. Update the entry rule to drop the fixed model assignment and state single certification. Proposed
   text for the two paragraphs that change in `00-rein-entry.md`:

   > Estructura mínima efectiva: máxima autonomía, mínimo proceso impuesto, garantías verificables.
   >
   > **Trabaja nativo por defecto**; ni la longitud ni varios repos exigen flujo. Delega lo separable
   > al modelo autorizado más barato que la dificultad y el riesgo permitan, **nombrándolo en cada
   > llamada**; respeta lo que pida el dueño, `ship.models` y los brakes. No sondees.
   >
   > Orden: `rein gate --tier task --base <ref>`, auditoría, certificación, entrega. Certifica una
   > vez: la evidencia que `rein status` da por vigente para este árbol se reutiliza; `gate.certifier`
   > es dueño de lo que cubre; corre sólo lo que falte.

3. Update the user plugin to 3.3.1 on each machine (`rein-maintain`: `rein self update`, then the
   marketplace plugin) so the skills and the CLI agree; Codex links follow the vendored package.
4. Canary: one Quick with a risky path in a repo with `gate.certifier` (API) and one without (a repo that
   runs the full gate locally). Pass criteria: the auditor's brief says the gate stands, the auditor's
   own suite runs are 0 or single tests, the verdict is recorded and `rein review check` holds,
   `rein status` and the certifier still decide delivery. A failure is a rollback to the 3.2 pin.

The harness-sealed pre-push hook applies to the import (it touches `skills/` and
`policy/rein-upstream.json`): publish it the way the owner decides (seal from the main clone, or an
authorized bypass for that push). Rollback is reverting that one Engineering commit.

## Limits

- The reuse is decided when the auditor's brief is written. A tree that changes after that is caught by
  `rein review check` (the approval goes stale), not by the brief.
- A resumed Ship driver does not remember the tree its gate judged (kept in memory only); its auditor
  runs the gate itself. That is the safe default, not a loss of evidence.
- A project that demands a rendered verification (`verify.mode: rendered`, or a detected frontend) never
  reuses the driver's `--no-render` gate: the auditor's gate is where the render happens.
