"""How `rein gate` runs the project's checks: which slots, in what order, and when to stop.

`verify.verify_commands` answers "can every configured command be invoked" and
so runs all of them. A gate asks a different question -- "did the checks pass" --
and only the gate slots answer it. So a gate:

- runs only `lint`, `typecheck`, `build`, `test` (and `testIntegration` when the
  caller asks for it), never `testOne` against a fake target, `serve`, or a
  custom slot: their result was ignored anyway, after paying for the run;
- runs the cheap slots first and stops at the first one that does not pass,
  reporting the rest as `skipped`, so a lint error is not followed by a
  ten-minute suite whose verdict cannot change the outcome.

The report has the shape `verify_commands` returns, so `gate.decide_gate` and
the ship driver's failure detail read it unchanged.
"""

from __future__ import annotations

import inspect
import time
from typing import Callable

import affected as _affected
import failure_triage as _triage
import gate_cache as _cache
import gate_declared as _declared
import gate_execution as _execution
import verify as _verify

# Cheap first. testIntegration (an e2e/integration suite) is the slowest by nature.
ORDER = ("lint", "typecheck", "build", "test", "testIntegration")
INTEGRATION = "testIntegration"
TIERS = ("", "task", "integration", "release", "full")
# A task's gate runs lightweight whole-repo checks and the tests its change reaches.
TASK_SLOTS = ("lint", "typecheck")


def includes_release(tier: str, unit_only: bool) -> bool:
    return tier in ("release", "full") or (not tier and not unit_only)


def call_with(fn: Callable, *args, **kw):
    """`fn(*args, **kw)` passing only the keywords `fn` accepts: older runners take fewer."""
    try:
        params = inspect.signature(fn).parameters.values()
    except (TypeError, ValueError):
        return fn(*args)
    if any(p.kind == p.VAR_KEYWORD for p in params):
        return fn(*args, **kw)
    names = {p.name for p in params}
    return fn(*args, **{k: v for k, v in kw.items() if k in names})


def gate_slots(commands: dict, only=None, integration: bool = True) -> list:
    """The configured gate slots to run, in run order."""
    out = []
    for slot in ORDER:
        if slot == INTEGRATION and not integration:
            continue
        if only is not None and slot not in only:
            continue
        if (commands.get(slot) or "").strip():
            out.append(slot)
    return out


BUDGET_MIN = 120.0
BUDGET_MAX = 1800.0
BUDGET_FACTOR = 2.0


def slot_budget(repo: str, label: str, command: str, fallback: float) -> float:
    """A slot's timeout: twice its slowest recent pass, within [2 min, 30 min]; `fallback`
    (the project's ship.gateTimeoutSeconds, or --timeout) when it has never passed.

    The slowest of the last few passes, not the last one: a suite slowed by a busy machine
    must not time out because it once ran alone."""
    passes = _cache.recent_passes(repo, label, command) if repo else []
    if not passes:
        return float(fallback)
    return min(max(BUDGET_FACTOR * max(passes), BUDGET_MIN), BUDGET_MAX)


ALWAYS_RUN = "alwaysRun"
AREAS = "areas"


def _declared_steps(declared: dict, steps: list, matched) -> list:
    """The steps `gate.alwaysRun` and the matched `gate.areas` add, named distinctly from the slots
    (`alwaysRun#1`, `areas:<glob>#1`). A command the gate already runs is not run a second time."""
    seen = {" ".join(c.split()) for _s, c, _k in steps}
    out = []
    for slot, command in ([("%s#%d" % (ALWAYS_RUN, i), c) for i, c in enumerate(declared["alwaysRun"], 1)]
                          + [("%s:%s#%d" % (AREAS, glob, i), c) for glob in matched
                             for i, c in enumerate(declared["areas"][glob], 1)]):
        key = " ".join(command.split())
        if key not in seen:
            seen.add(key)
            out.append((slot, command, command))
    return out


def plan(root: str, resolved: dict, tier: str = "", only=None, unit_only: bool = False,
         base: str = "", changed: list = None, defer_full_test: bool = False,
         task_verification: bool = False) -> dict:
    """`{"steps", "affected", "skipped"}` for one gate run.

    tier "task": lint and typecheck, then the tests affected by the change since
    `base` (or `changed`, repo-relative) instead of the `test` slot; no build, no
    integration suite. Nothing affected: no test step (`skipped` says why). `defer_full_test`: when
    the affected selection is the whole suite, that step is skipped (the integration's certification
    runs it), never run here.
    tier "integration": every gate slot except `testIntegration`.
    tiers "release" and legacy "full": every gate slot including `testIntegration`.
    no tier: every gate slot, `testIntegration` unless `unit_only`.

    A project that declares `gate.alwaysRun`, `gate.areas` or `gate.taskTest` (gate_declared) gets
    more, and a malformed declaration raises gate_declared.ConfigError; without them nothing below
    differs. `gate.alwaysRun` adds its commands to every tier; `gate.areas` adds, at the task tier,
    the commands of the areas a changed file matches. `gate.taskTest` acts only at the task tier, on the
    step that would run the whole project suite: `deferred` skips it and records who owns it,
    `affected` leaves it to the task's own Verification when the caller says one will run
    (`task_verification`) and otherwise falls back to running it, with the reason in `declared`."""
    declared = _declared.require(resolved)
    out = _slot_plan(root, resolved, tier, only, unit_only, base, changed, defer_full_test,
                     task_verification, declared)
    if not declared["declared"]:
        return out
    commands = (resolved or {}).get("commands") or {}
    note = out.pop("_declared", {})
    known = note.pop("changed", None)
    run_always = only is None or ALWAYS_RUN in only
    matched, area_why = {}, ""
    if declared["areas"] and tier == "task" and (only is None or AREAS in only):
        if known is None:
            known = changed
        if known is None and base:
            try:
                known = _affected.changed_files(root, base)
            except RuntimeError as exc:
                area_why = "the changes since %s are not known (%s)" % (base, exc)
        elif known is None:
            area_why = "no --base was given, so the changed files are not known"
        if known is not None:
            matched = _declared.match_areas(declared["areas"], known)
        else:  # an unknown change may reach any area: run them all rather than none
            matched = {glob: [] for glob in declared["areas"]}
    extra = _declared_steps(declared if run_always else dict(declared, alwaysRun=[]), out["steps"], matched)
    if extra:
        # After the project's own checks, before the integration suite (the slowest, which stays last).
        at = next((i for i, st in enumerate(out["steps"]) if st[0] == INTEGRATION), len(out["steps"]))
        out["steps"][at:at] = extra
    summary = {"alwaysRun": list(declared["alwaysRun"]),
               "areas": {"declared": sorted(declared["areas"]),
                         "matched": {g: files[:20] for g, files in matched.items()},
                         **({"reason": area_why} if area_why else {})}}
    if declared["taskTest"]:
        summary["taskTest"] = {"mode": declared["taskTest"], **note}
    out["declared"] = summary
    return out


def _slot_plan(root, resolved, tier, only, unit_only, base, changed, defer_full_test, task_verification,
               declared) -> dict:
    """The slots of the project's own commands: `plan` without what `gate_declared` adds."""
    commands = (resolved or {}).get("commands") or {}
    if tier != "task":
        integration = includes_release(tier, unit_only)
        return {"steps": [(s, commands[s], commands[s]) for s in gate_slots(commands, only, integration)],
                "affected": None, "skipped": {}}
    steps = [(s, commands[s], commands[s]) for s in gate_slots(commands, only, integration=False)
             if s in TASK_SLOTS]
    info, skipped = None, {}
    task_test, note = declared["taskTest"], {}
    has_test = bool((commands.get("test") or "").strip())
    if (has_test or (commands.get("testOne") or "").strip()) and (only is None or "test" in only):
        if changed is None:
            if not base:
                info = {"strategy": "", "mode": "full", "targets": [],
                        "reason": "no --base was given, so the changed files are not known"}
            else:
                try:
                    changed = _affected.changed_files(root, base)
                except RuntimeError as exc:
                    info = {"strategy": "", "mode": "full", "targets": [],
                            "reason": "the changes since %s are not known (%s)" % (base, exc)}
        if info is None:
            info = _affected.compute(root, resolved, changed, base_ref=base)
        if info["mode"] == "run":
            steps.append(("test", info["command"], info["configured"]))
        elif info["mode"] == "full" and defer_full_test:
            skipped["test"] = ("deferred to the integration's certification (gate.integrationReady): "
                               "the affected selection is the full suite")
        elif info["mode"] == "full" and has_test and task_test == "deferred":
            who, key = _declared.certifier(resolved)
            why = ("deferred to %s (gate.taskTest: deferred): the affected selection is the full suite, "
                   "which does not run at the task tier" % who)
            skipped["test"] = {"why": why, "deferred": {"command": commands["test"], "to": who, "key": key}}
            note.update(applied=True, deferred={"command": commands["test"], "to": who})
        elif info["mode"] == "full" and has_test and task_test == "affected" and task_verification:
            # The Verification stands for the task, not for the project suite: that is still owed, to the
            # declared certifier or the full gate, and recorded so the log and `rein status` say so.
            who, key = _declared.certifier(resolved)
            why = ("the task's own Verification stands in for the project-wide test command "
                   "(gate.taskTest: affected): the affected selection is the full suite, owed to %s" % who)
            skipped["test"] = {"why": why, "deferred": {"command": commands["test"], "to": who, "key": key}}
            note.update(applied=True, replacedBy="the task's Verification", deferred={"command": commands["test"], "to": who})
        elif info["mode"] == "full" and has_test:
            steps.append(("test", commands["test"], commands["test"]))
            if task_test == "affected":
                note.update(applied=False, fallback="full",
                            why="the task declares no runnable Verification to select tests, so the "
                                "full project suite runs (gate.taskTest: affected)")
        elif info["mode"] == "full":
            skipped["test"] = "the full suite is needed (%s) and the repo defines no `test`" % info["reason"]
        else:
            skipped["test"] = ("no affected tests (%s); the full suite runs once per repo before the audit"
                               % info["reason"])
    out = {"steps": steps, "affected": info, "skipped": skipped}
    if declared["declared"]:
        out["_declared"] = dict(note, changed=changed)
    return out


DEFAULT_GATE_TIMEOUT_SECONDS = 900.0


def gate_timeout_seconds(cfg: dict) -> float:
    """The per-command gate budget of a resolved config: `ship.gateTimeoutSeconds`, else 900 s.
    A value that is not a positive finite number keeps the default rather than failing a gate."""
    block = cfg.get("ship") if isinstance(cfg, dict) else None
    value = block.get("gateTimeoutSeconds") if isinstance(block, dict) else None
    if (isinstance(value, (int, float)) and not isinstance(value, bool)
            and value == value and 0 < value < float("inf")):
        return value
    return DEFAULT_GATE_TIMEOUT_SECONDS


def step_budget(repo: str, slot: str, configured: str, commands: dict, fallback: float) -> float:
    """`slot_budget` of one step. A `test` step that runs a subset (the affected tests) gets at
    least the full suite's budget: its own history may come from a much smaller subset."""
    budget = slot_budget(repo, slot, configured, fallback)
    full = (commands or {}).get(slot) or ""
    if slot == "test" and full and configured != full:
        budget = max(budget, slot_budget(repo, slot, full, fallback))
    return budget


def is_declared_slot(slot: str) -> bool:
    """A step `gate.alwaysRun` or `gate.areas` added (see `plan`), not one of the project's own slots."""
    return slot.startswith((ALWAYS_RUN + "#", AREAS + ":"))


def execution_slot_of(execution: object, commands: dict, slot: str, configured: str) -> str:
    """The `gate.execution` slot a step is admitted under. A declared command goes through the slot
    contract of the project command it equals (as a task's Verification does), else it runs unadmitted."""
    if slot == "test":
        return _execution.affected_slot(execution, commands, configured)
    if is_declared_slot(slot):
        return _execution.verification_slot(execution, commands, configured)
    return slot


def _skipped(slot: str, command: str, why) -> dict:
    """A slot that was not run. `why` is a string, or `{"why", "deferred": {"command", "to", "key"}}` for
    a check left to a named certifier: the entry then says so (`deferred`), so no consumer reads it as a pass."""
    detail = why if isinstance(why, dict) else {"why": why}
    entry = _verify.CommandResult(slot, command, True, _verify.OUTCOME_SKIPPED, None, [], 0,
                                  error=detail["why"]).to_dict()
    if detail.get("deferred"):
        entry["deferred"] = detail["deferred"]
    return entry


def run_steps(root: str, steps: list, timeout_for: Callable[[str, str], float], env: dict = None,
              run: Callable = _verify.run_one, fail_fast: bool = True, cache: bool = False,
              history_repo: str = "", skipped: dict = None, prepare: str = "",
              resolved: dict | None = None, run_evidence: str = "") -> dict:
    """Run `[(slot, command, configured)]` in order; after the first slot that is not ok, skip the rest.

    `timeout_for(slot, configured)` is each slot's budget. A slot whose outcome is anything but
    `ok` (failed, timeout, not invocable) ends the run: what follows is reported
    `skipped`, naming the slot that stopped it. With `cache`, a slot that passed on
    this exact tree state, command and env is reused (`"cached": true`) instead of run,
    and a new pass is stored (gate_cache); nothing else is ever stored. With
    `history_repo`, each pass's duration is recorded for the slot's next budget.

    `prepare` (gate.prepare: generated code, a schema) may change the tree the slots check. So a
    gate with one is answered wholly from the cache (every slot passed on this exact tree, with
    this prepare) or not at all: then prepare runs FIRST, and every slot looks up and stores its
    pass under the tree as prepare left it -- the tree it really checked. When prepare fails,
    every slot is `not_invocable`: the environment could not run the checks, which says nothing
    about the code.

    `run_evidence` (a directory) is one ship run's own store: unless `gate.execution.runEvidence`
    is false, caching is on for this call even where the global cache is off, but only a pass of
    this run (at most RUN_EVIDENCE_MAX_AGE old, same full key) is reused and the global cache is
    neither read nor written."""
    results: dict = {}
    stopped_by = ""
    unprepared = ""  # why gate.prepare failed, once it did

    execution = _execution.settings(resolved)
    evidence = ""
    global_off = execution is not None and not (isinstance(execution, dict) and execution.get("cache") is True)
    # Run evidence stands in where the global cache is off (a repo with `gate.execution`); a repo whose
    # global cache is on keeps it, which outlives the run. `cache` is False under --no-cache: that
    # disables run evidence too.
    if run_evidence and cache and global_off and not (isinstance(execution, dict)
                                                      and execution.get("runEvidence") is False):
        evidence = run_evidence
    if evidence:
        cache = True
    elif global_off:
        # Off unless the repo opts in (`gate.execution.cache: true`): the tree state, command and env
        # cannot attest ignored inputs, wrapped toolchains or external services by themselves.
        cache = False
    versions = {}  # the `gate.cacheInputs.versions` output, once per gate

    def identity(slot, command, configured):
        """Beyond the tree, command and env, in a repo that opted in: the engine, the tools the command
        starts, and its declared `gate.cacheInputs` (ignored files, version commands' output)."""
        if execution is None:
            return ""
        try:
            name = execution_slot_of(execution, (resolved or {}).get("commands") or {}, slot, configured)
            admitted = _execution.admission(execution, name)
        except ValueError:
            return None  # an invalid declaration is never answered from the cache
        if "fingerprint" not in versions:
            versions["fingerprint"] = _cache.version_fingerprint(resolved, root, env)
        inputs = _cache.declared_inputs_fingerprint(resolved, root)
        if versions["fingerprint"] is None or inputs is None:
            return None  # a declared input Rein could not read: never answered from the cache
        return "%s\n%s\n%s\n%s" % (_cache.engine_identity(admitted, root, env),
                                     _cache.tool_fingerprint(command, env, root), inputs, versions["fingerprint"])

    def cache_key(slot, command, configured=None):
        state = _cache.tree_state(root)  # per slot: an earlier slot may have written files
        extra = identity(slot, command, configured if configured is not None else command)
        if not state or extra is None:
            return ""
        keyed = command + ("\n# gate.prepare: " + prepare if prepare else "")
        if slot == "test":
            keyed += "\n# zero-test rule: 1"  # a pass stored before that rule existed must miss, not be reused
        if extra:
            keyed += "\n# execution: " + extra
        return _cache.key(root, state, slot, keyed, env or {})

    def storable(slot, configured, entry):
        """Why a pass may not be stored ("" when it may): a governed slot needs the engine's word."""
        if execution is None:
            return ""
        try:
            name = execution_slot_of(execution, (resolved or {}).get("commands") or {}, slot, configured)
            governed = bool(_execution.mode_for(execution, name))
        except ValueError:
            return "invalid gate.execution"
        return _cache.storable_execution_pass(entry) if governed else ""

    def lookup(slot, command, configured=None):
        k = cache_key(slot, command, configured)
        if evidence:
            hit = _cache.get(root, k, store=evidence, max_age=_cache.RUN_EVIDENCE_MAX_AGE) if k else None
        else:
            hit = _cache.get(root, k) if k else None
        if hit is not None:
            hit.pop("storedAt", None)
        return k, hit

    def invoke(slot, command, configured, budget):
        extra = {}
        if execution is not None:
            try:
                execution_slot = execution_slot_of(execution, (resolved or {}).get("commands") or {}, slot,
                                                   configured)
            except ValueError as exc:
                return _verify.CommandResult(slot, configured, False, _verify.OUTCOME_NOT_INVOCABLE,
                                             None, [], 0, error=str(exc), executed_command=command)
            extra.update(execution=execution, execution_slot=execution_slot)
        return call_with(run, slot, command, root, budget,
                         configured=configured, env=env or None, **extra)

    pending = list(steps)
    if prepare:
        hits = {s: lookup(s, c, k)[1] for s, c, k in steps} if cache else {}
        if steps and cache and all(h is not None for h in hits.values()):
            for slot, hit in hits.items():
                results[slot] = {**hit, "cached": True, **({"runEvidence": True} if evidence else {})}
            pending = []  # every slot is answered for this tree: nothing to prepare
        elif steps:
            pres = invoke("prepare", prepare, prepare, timeout_for("prepare", prepare))
            results["prepare"] = pres.to_dict()
            if pres.outcome != _verify.OUTCOME_OK:
                results["prepare"]["errorLines"] = _verify.failure_lines(pres.output)
                lines = results["prepare"]["errorLines"] or [pres.error or "exit %s" % pres.exit_code]
                unprepared = "gate.prepare failed ($ %s): %s" % (prepare, " | ".join(lines)[-500:])
    for slot, command, configured in pending:
        if stopped_by:
            results[slot] = _skipped(slot, configured, "skipped: %s did not pass first" % stopped_by)
            continue
        k = ""
        if cache and not unprepared:
            k, hit = lookup(slot, command, configured)
            if hit is not None:
                results[slot] = {**hit, "cached": True, **({"runEvidence": True} if evidence else {})}
                continue
        if unprepared:
            results[slot] = _verify.CommandResult(slot, configured, False, _verify.OUTCOME_NOT_INVOCABLE, None,
                                                  [], 0, error=unprepared).to_dict()
            continue
        budget = timeout_for(slot, configured)
        res = invoke(slot, command, configured, budget)
        entry = res.to_dict()
        entry["budgetSeconds"] = budget
        # A test slot that exited 0 and ran no test: the fact is recorded whatever the runner (`rein status`
        # reads it). For cargo and go, whose exit code never says it, it is not a pass either; the phrases of
        # jest, vitest and pytest keep the gate's exit as it always was (`--passWithNoTests` stays green).
        zero = _verify.zero_test_runner(res.output, res.output_head) \
            if slot == "test" and res.outcome == _verify.OUTCOME_OK else ""
        if slot == "test":
            entry["zeroTests"] = bool(zero)  # always written for a test slot that ran: `rein status` needs the key
            if zero:
                entry["zeroRunner"] = zero
        if zero in ("cargo", "go"):
            entry["outcome"] = _verify.OUTCOME_PROVES_NOTHING
            entry["error"] = "the test command ran no tests"
        if entry["outcome"] != _verify.OUTCOME_OK:
            entry["errorLines"] = _verify.failure_lines(res.output)
            entry.update(_triage.capture_evidence(res.output))  # the excerpt may leave it out
            if fail_fast:
                stopped_by = slot
        else:
            refused = storable(slot, configured, entry) if k else ""
            if k and not refused:
                _cache.put(root, k, entry, store=evidence)
            elif k:
                entry["cacheRefused"] = refused
            if history_repo and not entry.get("reusedEvidence"):
                _cache.record_pass(history_repo, slot, configured, entry.get("runMs", res.elapsed_ms) / 1000.0)
        results[slot] = entry
    for slot, why in (skipped or {}).items():
        results[slot] = _skipped(slot, "", why)
    budgets = [timeout_for(s, k) for s, _c, k in steps]
    return {
        "root": root,
        "timeoutSeconds": max(budgets) if budgets else 0,
        "checkedAt": time.time(),
        "results": results,
        "allInvocable": all(r["invocable"] for r in results.values()),
        "order": [s for s, _c, _k in steps],
    }
