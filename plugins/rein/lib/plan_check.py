#!/usr/bin/env python3
"""Mechanical, pre-agent checks over a drafted plan (T001: the-plan-checks-itself).

D3: these four BLOCKING classes are the SAME four the loop's PlanCheck prompt
(`buildPlanCheckPrompt` in workflows/loop.js) names, verbatim, in its own four
lenses -- kept identical in both places on purpose, and
`tests/test_plan_self_check.py` fails the moment either one drifts from the
other.

Only two of the four are decided here, deterministically. The other two -- an
uncheckable criterion, a criterion that contradicts a stated Decision -- are
semantic calls no regex can make honestly; they are the critique agent's job,
described in `plugins/rein/skills/rein-plan/SKILL.md`, the same way the loop's own
PlanCheck lenses are entirely agent-judged, never computed. What IS mechanical
is decided here so the concrete, measured defect -- T003's Verification naming
T002's own test module, 81k tokens to catch inside the loop -- is never left to
an agent's mood again.
"""

from __future__ import annotations

import os
import re

import plan as _plan

# D3: verbatim-identical to the four phrases embedded in loop.js's
# buildPlanCheckPrompt lenses. Do not reword one without rewording the other.
BLOCKING_CLASSES = (
    "a verification that cannot mechanically confirm the criteria it is attached to",
    "a criterion no command can check",
    "a dependency that is circular or names a task that does not exist",
    "a criterion that contradicts a stated decision",
)

# D3 asymmetry, recorded deliberately rather than fixed by adding a fifth
# mechanical class (round-1 review finding 4): the loop's PlanCheck prompt
# carries one lens this module does not decide. Unlike class 1 (a reused
# Verification string) or class 3 (a missing/circular dependency), "the
# whole suite where one file would prove it" has no fixed syntactic shape a
# regex can honestly tell apart from a legitimately whole-suite-only
# project's own test entry point -- it stays an agent judgement, on the
# loop's side of the gate, on purpose. Pinned verbatim so a drift in either
# copy is caught the same way BLOCKING_CLASSES already is.
UNBOUNDED_VERIFICATION_LENS = (
    "Verifications that are unbounded — a command that runs the whole suite "
    "where one test or one file would prove the criterion, burning far more "
    "context than the task needs."
)
LOOP_ONLY_LENSES = {
    UNBOUNDED_VERIFICATION_LENS: (
        "no regex can honestly tell a project whose only test entry point IS "
        "the whole suite from a task that should have scoped its command -- "
        "stays a semantic call for the loop's own PlanCheck agent"
    ),
}

# The one shape this repo's own convention (SKILL.md's own example: "one
# test file or id, never 'the suite'") treats as inherently task-scoped: a
# bare `python3 -m unittest <dotted.module.path>` naming exactly one module
# -- the shape of the real T003/T002 defect this module exists to catch. A
# bare runner (`pytest`, `npm test`, `cargo test`), `unittest discover`, or a
# runner invoked with a filter (`npm test -- <suite>`, `cargo test <mod>`)
# can honestly be reused across tasks that legitimately verify through the
# same suite, and reusing one is never BLOCKING on that shape alone (round-1
# review finding 5).
_SCOPED_UNITTEST_MODULE = re.compile(
    r"^python3?\s+-m\s+unittest\s+(?!discover\b)[A-Za-z0-9_]+(\.[A-Za-z0-9_]+)+$"
)


def _is_scoped_command(cmd: str) -> bool:
    return bool(_SCOPED_UNITTEST_MODULE.match(cmd.strip()))


def _module_of(cmd: str) -> str:
    """The test module a scoped `python3 -m unittest <module>` names, or ""."""
    m = re.search(r"-m\s+unittest\s+([\w.]+)", cmd or "")
    return m.group(1) if m else ""


def _modules_named_in(criteria: list) -> set:
    """Test module leaf-names a task's own criteria claim will prove them,
    e.g. `tests/test_gate_precheck.py` or `tests.test_gate_precheck`."""
    blob = " ".join(criteria or [])
    return set(re.findall(r"\btest_[a-z0-9_]+", blob))


def _names_module(criteria: list, module: str) -> bool:
    """Does any acceptance criterion name this module (or its file)?"""
    if not module:
        return False
    leaf = module.rsplit(".", 1)[-1]
    blob = " ".join(criteria or [])
    return leaf in blob


def _confirm_findings(tasks: list[dict]) -> list[dict]:
    """Class 1: a Verification that confirms ANOTHER task's criteria, not its own.

    The measured shape: T003's Verification named `tests.test_verify_commands`,
    which was T002's own test module, so it could not confirm one of T003's six
    criteria.

    REUSE ALONE IS NOT THE DEFECT, and asserting it was is how this check
    nearly shipped unusable. Replayed over every version of tasks.md in this
    repo's history -- 50 distinct plan texts -- a bare-reuse rule fired
    BLOCKING on 26 of them. Every one but the real defect was a plan that had
    been written, approved, executed and merged: two tasks legitimately
    sharing one per-module test file is this repo's DOMINANT convention. A
    gate that refuses to write the majority of the plans its own project
    approved is not a gate, and step 5(e) would have made those plans
    unwritable.

    The discriminator that separates them, and it is corroborated rather than
    assumed: the module is BLOCKING only when it is demonstrably ANOTHER
    task's deliverable -- an earlier task's own criteria name it and the
    reusing task's criteria do not. Shared-by-convention reuse, where neither
    task claims the module as its output, falls back to IMPORTANT: visible to
    the author and to the agent critique, never a refusal to write.
    """
    findings: list[dict] = []
    owner: dict[str, str] = {}
    by_id: dict[str, dict] = {t["id"]: t for t in tasks}
    for t in tasks:
        v = (t.get("verification") or "").strip()
        if not v:
            continue
        if v in owner and owner[v] != t["id"]:
            criteria = t.get("acceptance") or []
            listed = "; ".join(criteria) if criteria else "its acceptance criteria"
            module = _module_of(v)
            earlier = by_id.get(owner[v]) or {}
            # Corroboration, not bare reuse: the earlier task claims the module
            # as its deliverable and this one does not mention it at all.
            # NEVER BLOCKING, and this cost three attempts to learn.
            #
            # Measured over this repo's 50 historical plan texts:
            #   bare reuse                       -> 26 texts blocked
            #   "an earlier task's criteria name the module"  -> 12
            #   "the task contradicts itself"    ->  0, but it also stopped
            #                                        catching the real defect
            #
            # Every rule that caught the T003/T002 defect also refused plans
            # this project wrote, approved, executed and merged; the one rule
            # that spared them stopped catching the defect. That is not a
            # tuning problem. Two tasks sharing one test module by convention
            # and a task pointing at the WRONG module look identical in the
            # plan text -- telling them apart means reading whether the
            # criteria could be proven by that module, which is semantics.
            #
            # So the mechanical half REPORTS and the agent critique JUDGES.
            # A regex that cannot decide must not hold the write.
            blocking = False
            findings.append({
                "taskId": t["id"],
                "severity": "BLOCKING" if blocking else "IMPORTANT",
                "classId": BLOCKING_CLASSES[0],
                "text": (
                    f"{t['id']}'s verification (`{v}`) is {owner[v]}'s verification, not "
                    f"{t['id']}'s -- it cannot mechanically confirm: {listed}"
                    if blocking else
                    f"{t['id']} reuses {owner[v]}'s verification (`{v}`). That is this repo's "
                    f"normal convention when two tasks share one test module, so it is reported "
                    f"rather than blocked -- confirm it can actually prove: {listed}"
                ),
            })
        else:
            owner.setdefault(v, t["id"])
    return findings


def _dependency_findings(tasks: list[dict]) -> list[dict]:
    """Class 3: a dependency that names a task absent from the plan, or a
    cycle among tasks that ARE in the plan."""
    findings: list[dict] = []
    known = {t["id"] for t in tasks}
    missing_reported: set[str] = set()
    for t in tasks:
        for d in t.get("dependsOn", []):
            if d not in known:
                findings.append({
                    "taskId": t["id"],
                    "severity": "BLOCKING",
                    "classId": BLOCKING_CLASSES[2],
                    "text": f"{t['id']} depends on {d}, which is not a task in this plan",
                })
                missing_reported.add(t["id"])
    # order_by_dependencies silently drops a dep on an unknown id (treats it
    # as satisfied) -- caught above instead. What it DOES report in `stuck`
    # is a genuine cycle among ids that all exist.
    _, stuck = _plan.order_by_dependencies(tasks)
    for tid in stuck:
        if tid in missing_reported:
            continue  # already explained by the missing-task finding above
        findings.append({
            "taskId": tid,
            "severity": "BLOCKING",
            "classId": BLOCKING_CLASSES[2],
            "text": f"{tid} is part of a dependency cycle and can never become ready",
        })
    return findings


# Measured on this repository's own ledger, wall clock per run:
#
#   1-2 tasks   34-44 min
#   3 tasks     67 min
#   9 tasks     95 min of implementation ALONE, and zero review signal
#
# and on a 4-task run, the FIX agents burned 336 turns against the
# implementers' 305 -- because each fix agent receives the findings of every
# task at once. Plan size, not task difficulty, is what drives the clock.
#
# So: reported above four, never blocked. How much time to spend is the
# operator's call, and a gate that refuses a big plan would be this tool
# deciding something that is not its to decide.
TASK_COUNT_SOFT_MAX = 4
# The values a task's `Gate:` field may take.
GATE_VALUES = ("full",)


def shape_findings(tasks: list) -> list[dict]:
    """Two facts about a plan's SHAPE that cost hours and that nothing checked.

    Neither is a defect in any single task -- both are properties of the plan
    as a whole, which is why no per-task lens could ever have seen them.
    """
    findings: list[dict] = []
    pending = [t for t in tasks if not t.get("checked")]
    if len(pending) > TASK_COUNT_SOFT_MAX:
        findings.append({
            "taskId": "",
            "severity": "IMPORTANT",
            "classId": "plan shape",
            "text": (
                f"{len(pending)} tasks in one change. Measured on this kit's own runs: 1-2 tasks "
                f"take 34-44 min, 3 take 67, and a 9-task plan produced 95 minutes of "
                f"implementation with ZERO review signal. Fix agents also receive every task's "
                f"findings at once, so they grow faster than the implementers do. Consider "
                f"splitting -- this is a time estimate, not a defect."
            ),
        })
    for t in pending:
        value = str(t.get("gate") or "").strip()
        if value and value.lower() not in GATE_VALUES:
            findings.append({
                "taskId": t["id"],
                "severity": "IMPORTANT",
                "classId": "plan field",
                "text": (f"{t['id']} has `Gate: {value}`, which is not one of {', '.join(GATE_VALUES)}. "
                         f"Rein runs the full tier for it rather than guess a smaller one; write "
                         f"`Gate: full`, or drop the field for the task tier."),
            })
    supervised = [t["id"] for t in pending if t.get("humanReview")]
    buildable = [t["id"] for t in pending if not t.get("humanReview")]
    if supervised and buildable:
        findings.append({
            "taskId": supervised[0],
            "severity": "IMPORTANT",
            "classId": "plan shape",
            "text": (
                f"a supervised task ({', '.join(supervised)}) shares this change with "
                f"{len(buildable)} buildable one(s). A supervised task depends on a human "
                f"verdict or on the whole real pipeline working, so it is the one most likely "
                f"to block -- and in a measured run that is exactly what happened, taking the "
                f"review of eight landed tasks down with it. Its own change would have "
                f"surfaced their findings hours earlier."
            ),
        })
    return findings


# `Risk:` tokens a plan may use. Anything else is a typo or an invention no consumer understands.
RISK_VOCABULARY = ("money", "persistence", "permissions", "concurrency", "contract", "irreversible")
FIELD_CLASS = "plan field"
UNIT_CLASS = "plan unit"


def field_findings(tasks: list) -> list[dict]:
    """The new plan fields, read from the plan alone: `Risk` tokens, and Verification lines that are
    neither a command nor a test target, or that carry `[full]` where it cannot apply."""
    findings: list[dict] = []
    for t in tasks:
        if t.get("checked"):
            continue
        tid = t["id"]
        for token in t.get("risk") or []:
            if token not in RISK_VOCABULARY:
                findings.append({
                    "taskId": tid, "severity": "BLOCKING", "classId": FIELD_CLASS,
                    "text": (f"{tid} has `Risk: {token}`, which is not one of "
                             f"{', '.join(RISK_VOCABULARY)}"),
                })
        manual = bool(t.get("humanReview")) or str(t.get("type") or "").lower() == "manual"
        for v in t.get("verifications") or []:
            kind, raw = v.get("kind"), (v.get("raw") or "").strip()
            if v.get("tier") == "full" and kind != "command":
                findings.append({
                    "taskId": tid, "severity": "IMPORTANT", "classId": FIELD_CLASS,
                    "text": (f"{tid}: `Verification [full]: {raw}` -- `[full]` applies to commands (a "
                             f"backticked command); on a test target or prose it has no effect"),
                })
            elif kind == "none" and raw and not manual:
                findings.append({
                    "taskId": tid, "severity": "IMPORTANT", "classId": FIELD_CLASS,
                    "text": (f"{tid}: Verification `{raw}` is neither a backticked command nor a test "
                             f"target (a path, optionally `::test` or `:line`), so it never runs; "
                             f"only the task's gate checks it"),
                })
    return findings


def _unit_of(task: dict) -> str:
    """The unit a task belongs to. A task with no `Unit` is its repo's own implicit unit when other
    tasks declare one."""
    declared = str(task.get("unit") or "").strip().upper()
    return declared or "(%s)" % (task.get("repo") or "default repo")


def unit_findings(tasks: list) -> list[dict]:
    """Structure of the execution units (`Unit:`), all BLOCKING. Checked only when some pending task
    declares a Unit: without any, a repo's tasks are one sequential unit and there is nothing to check.
    Tasks that declare none, in a plan where others do, each count as their repo's implicit unit.

    - a unit's tasks name different repos;
    - the unit graph (U -> V when a task of V depends on a task of U) has a cycle;
    - two units with no dependency path between them, in a repo, whose declared `Paths:` overlap."""
    pending = [t for t in tasks if not t.get("checked")]
    if not any(str(t.get("unit") or "").strip() for t in pending):
        return []
    findings: list[dict] = []
    by_id = {t["id"]: t for t in pending}
    members: dict = {}
    for t in pending:
        members.setdefault(_unit_of(t), []).append(t)

    for unit, group in members.items():
        repos = []
        for t in group:
            if (t.get("repo") or "") not in repos:
                repos.append(t.get("repo") or "")
        if len(repos) > 1:
            findings.append({
                "taskId": group[0]["id"], "severity": "BLOCKING", "classId": UNIT_CLASS,
                "text": (f"unit {unit} has tasks of different repos ({', '.join(r or '(none)' for r in repos)}): "
                         f"a unit runs in one repo"),
            })

    edges: dict = {unit: set() for unit in members}
    for t in pending:
        for d in t.get("dependsOn") or []:
            if d in by_id and _unit_of(by_id[d]) != _unit_of(t):
                edges[_unit_of(by_id[d])].add(_unit_of(t))

    def reach(start):
        seen, stack = set(), list(edges[start])
        while stack:
            u = stack.pop()
            if u not in seen:
                seen.add(u)
                stack += edges[u]
        return seen

    reachable = {u: reach(u) for u in members}
    partial = any(not str(t.get("unit") or "").strip() for t in pending)
    reported: set = set()
    for unit in members:
        if unit in reachable[unit] and unit not in reported:
            ring = sorted({unit} | {u for u in reachable[unit] if unit in reachable[u]})
            reported.update(ring)
            findings.append({
                "taskId": members[unit][0]["id"], "severity": "BLOCKING", "classId": UNIT_CLASS,
                "text": (f"units {', '.join(ring)} depend on each other through their tasks' `Depends on` "
                         f"and can never become ready"
                         + ("; tasks without a `Unit` count as their repo's own implicit unit" if partial else "")),
            })

    names = list(members)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            if b in reachable[a] or a in reachable[b]:
                continue
            hit = next(((x, y) for x in members[a] for y in members[b]
                        if (x.get("repo") or "") == (y.get("repo") or "")
                        and _plan.split_paths(x.get("paths")) and _plan.split_paths(y.get("paths"))
                        and _plan.paths_overlap(_plan.split_paths(x.get("paths")),
                                                _plan.split_paths(y.get("paths")))), None)
            if hit:
                findings.append({
                    "taskId": hit[1]["id"], "severity": "BLOCKING", "classId": UNIT_CLASS,
                    "text": (f"units {a} and {b} have no dependency between them but {hit[0]['id']} and "
                             f"{hit[1]['id']} declare overlapping Paths ({hit[0].get('paths')} / "
                             f"{hit[1].get('paths')}): they could write the same files at once"
                             + ("; tasks without a `Unit` count as their repo's own implicit unit" if partial else "")),
                })
    return findings


def repo_root(plan_root: str, repo: str, repo_paths: dict = None) -> str:
    """Where a task's repo is checked out; "" when it cannot be found.

    The plan repo itself when the task names no other; else `plan.repos` in the plan root's
    flow.config.json (name -> path, relative to the plan root), else `repo_paths` (what the
    caller knows, e.g. Orca's registered repos), else the plan root's sibling of that name.
    A callable `repo_paths` is a lookup too costly to make first (asking Orca): it is called
    only when nothing else finds the repo, and must return {name: path}."""
    plan_root = os.path.abspath(plan_root)
    if not repo or repo == os.path.basename(plan_root.rstrip(os.sep)):
        return plan_root
    import detect as _detect  # local: plan_check stays importable without it

    configured = (_detect.resolve(plan_root).get("plan") or {}).get("repos")
    candidates = []
    if isinstance(configured, dict) and isinstance(configured.get(repo), str):
        candidates.append(os.path.join(plan_root, os.path.expanduser(configured[repo])))
    known = repo_paths.get(repo) if isinstance(repo_paths, dict) else None
    if isinstance(known, str) and known:
        candidates.append(known)
    candidates.append(os.path.join(os.path.dirname(plan_root), repo))
    found = next((os.path.normpath(c) for c in candidates if os.path.isdir(c)), "")
    if not found and callable(repo_paths):
        known = (repo_paths() or {}).get(repo)
        if isinstance(known, str) and known and os.path.isdir(known):
            found = os.path.normpath(known)
    return found


def lazy(lookup):
    """`lookup` (-> {name: path}) called at most once, and only if a repo_root needs it."""
    memo = []

    def get():
        if not memo:
            try:
                memo.append(lookup() or {})
            except Exception:  # an unreachable lookup finds nothing; it never breaks the check
                memo.append({})
        return memo[0]
    return get


def unbacked_findings(text: str, root: str, repo_paths: dict = None) -> list[dict]:
    """Class 1, the half a regex over the plan text alone cannot decide.

    `mechanical_findings` reads only the plan, by design. But whether a
    Verification names a test module that will ever exist is a fact about the
    repository, and it is the defect that cost three hours: two tasks named a
    module that did not exist and that no criterion promised to create.

    BLOCKING here, unlike reused-verification: this one is decidable. A module
    that neither exists nor is promised cannot confirm anything, ever --
    there is no convention under which that is fine.

    Each task is checked in ITS repo (`repo_root`): a cross-repo plan's `Repo: api` task
    names api's tests, not the plan repo's. A repo that cannot be found is reported
    IMPORTANT, never checked against the wrong tree.
    """
    import verify as _verify  # local: plan_check stays importable without it

    root = os.path.abspath(root)
    out = []
    plan_tasks = _plan.parse_tasks_md(text)
    for task in plan_tasks:
        repo = task.get("repo") or ""
        where = repo_root(root, repo, repo_paths)
        if not where:
            if (_verify._TEST_MODULE_RE.search(task.get("verification") or "")
                    or any(v.get("kind") == "target" for v in task.get("verifications") or [])):
                out.append({
                    "taskId": task.get("id") or "?",
                    "severity": "IMPORTANT",
                    "classId": BLOCKING_CLASSES[0],
                    "text": (f"{task.get('id')}'s verification was not checked: its repo {repo} is not "
                             f"next to {root}, plan.repos in flow.config.json does not name it"
                             + (" and Orca has no registered repo of that name" if callable(repo_paths)
                                else "")),
                })
            continue
        place = f" in {repo} ({where})" if where != root else ""
        out += [
            {
                "taskId": u["taskId"],
                "severity": "BLOCKING",
                "classId": BLOCKING_CLASSES[0],
                "text": f"{u['taskId']}'s verification (`{u['verification']}`) names {u['reason']}{place}",
            }
            for u in _verify.unbacked_verifications(where, [task], plan_tasks)
        ]
    return out


CANDIDATE_CLASS = "candidate-level verification"


def candidate_findings(text: str, root: str, repo_paths: dict = None) -> list[dict]:
    """IMPORTANT (never BLOCKING) for a pending task whose backticked Verification holds a
    candidate-level command: the repo's own full verification (`gate.fullVerify`, `commands.test`,
    `commands.build`, verification_scope). Ship runs it once per repo on the integrated candidate, or
    leaves it to the certification, so the task needs a targeted check of its own.

    Read in the task's repo (`repo_root`, resolved config there); a repo that cannot be found is skipped:
    its commands are not knowable from another tree."""
    import detect as _detect  # local: plan_check stays importable without them
    import verification_scope as _vscope

    root = os.path.abspath(root)
    out, resolved_by_root = [], {}
    for task in _plan.parse_tasks_md(text):
        if task.get("checked"):
            continue
        # Every task-tier command line; a `[full]` line is the planner's own answer to this finding.
        commands = [v["command"] for v in task.get("verifications") or []
                    if v.get("kind") == "command" and v.get("tier") != "full"]
        if not commands:
            continue
        where = repo_root(root, task.get("repo") or "", repo_paths)
        if not where:
            continue
        if where not in resolved_by_root:
            resolved_by_root[where] = _detect.resolve(where)
        resolved = resolved_by_root[where]
        heavy = set(_vscope.heavy_commands(resolved))
        for command in commands:
            _targeted, deferred = _vscope.split(command, resolved)
            if deferred:
                text_ = (f"{task.get('id')}: Verification `{command}` is candidate-level (gate.fullVerify / "
                         f"commands.test / commands.build): Ship runs it once per repo on the integrated "
                         f"candidate, or leaves it to the certification. Give the task a targeted check "
                         f"(testOne or the affected tests) as its own evidence.")
                if any(_vscope.normalize(d) in heavy for d in deferred):
                    text_ += (" It is also listed in gate.heavy: write it as `Verification [full]:` if it "
                              "is meant to run at the full level.")
                out.append({
                    "taskId": task.get("id") or "?",
                    "severity": "IMPORTANT",
                    "classId": CANDIDATE_CLASS,
                    "text": text_,
                })
    return out


TARGET_CLASS = "test target"


def target_findings(text: str, root: str, repo_paths: dict = None) -> list[dict]:
    """IMPORTANT (never BLOCKING) for a pending task whose Verification is a bare test path, in a repo
    whose `commands.testOne` REIN cannot affirm takes a path (anything but Python and Node: cargo reads
    `{target}` as a name filter, go as a package). The path composes into a command that can select no
    test and still exit 0; the planner is told to write the command. A repo that cannot be found is
    skipped: its stack is not knowable from another tree."""
    import affected as _affected  # local: plan_check stays importable without them
    import detect as _detect

    root = os.path.abspath(root)
    out, resolved_by_root = [], {}
    for task in _plan.parse_tasks_md(text):
        if task.get("checked"):
            continue
        targets = [v for v in task.get("verifications") or [] if v.get("kind") == "target" and v.get("tier") != "full"]
        if not targets:
            continue
        where = repo_root(root, task.get("repo") or "", repo_paths)
        if not where:
            continue
        if where not in resolved_by_root:
            resolved_by_root[where] = _detect.resolve(where, facts=False)
        resolved = resolved_by_root[where]
        one = ((resolved.get("commands") or {}).get("testOne") or "").strip()
        if not one or _affected.maps_stack(resolved):
            continue  # no testOne is reported where it runs; Python and Node take a path
        for v in targets:
            out.append({
                "taskId": task.get("id") or "?",
                "severity": "IMPORTANT",
                "classId": TARGET_CLASS,
                "text": (f"{task.get('id')}: Verification `{(v.get('raw') or '').strip()}` is a bare test path, but "
                         f"this repo's commands.testOne (`{one}`) is not known to take a path in its "
                         f"{resolved.get('stack') or 'unknown'} stack, so the composed command can select no "
                         f"test: write the Verification as a backticked command that runs the test."),
            })
    return out


DECISION_STOP = "stop"
DECISION_CONTINUE = "continue"


def decide_plan_check(findings: list = None, run_ids: list = None) -> dict:
    """Do these findings stop the run? Pure -- reads nothing, runs nothing.

    `mechanical_findings` and `unbacked_findings` REPORT. Nothing judged, so
    `rein plan-check` printed BLOCKING defects and exited 0, and a caller
    running `rein plan-check && ...` walked straight through them. Same shape
    of gap `rein verify` had: a reporter mistaken for a gate.

    Scoping is the subtle half, and it is not "only findings about my tasks".
    A finding with no taskId is plan-LEVEL -- a Scope contradiction, a broken
    dependency order -- so it concerns the whole run and may stop it. A finding
    pinned to a task this run will not execute cannot waste this run's
    implementers, and stopping for it would be exactly the false stop that
    scoping exists to prevent.
    """
    listed = []
    for f in findings or []:
        if isinstance(f, str):
            listed.append({"taskId": "", "severity": "IMPORTANT", "text": f})
        else:
            listed.append(f)

    scope = [str(t).upper() for t in (run_ids or [])]

    def in_run(f):
        task_id = str(f.get("taskId") or "")
        if not task_id:
            return True          # plan-level: concerns the whole run
        if not scope:
            return True          # no scope declared: everything is in play
        return task_id.upper() in scope

    blocking = [f for f in listed
                if str(f.get("severity") or "").upper() == "BLOCKING" and in_run(f)]

    if blocking:
        return {
            "decision": DECISION_STOP,
            "findings": listed,
            "blocking": blocking,
            "reason": f"{len(blocking)} BLOCKING plan finding(s) -- stop before any implementer is paid",
        }
    return {"decision": DECISION_CONTINUE, "findings": listed, "blocking": [], "reason": ""}


def mechanical_findings(text: str) -> list[dict]:
    """Everything about a drafted plan's own text that a regex can honestly
    decide -- classes 1 and 3 of BLOCKING_CLASSES. Never raises: a plan that
    fails to parse simply yields no findings, the same "never raises"
    contract `plan.parse_tasks_md` already carries."""
    tasks = _plan.parse_tasks_md(text)
    return (_confirm_findings(tasks) + _dependency_findings(tasks) + shape_findings(tasks)
            + field_findings(tasks) + unit_findings(tasks))


if __name__ == "__main__":
    import json
    import sys

    _path = sys.argv[1] if len(sys.argv) > 1 else ""
    with open(_path, encoding="utf-8", errors="replace") as _fh:
        print(json.dumps(mechanical_findings(_fh.read()), indent=2))
