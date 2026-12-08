"""How `rein gate` runs the project's checks: which, in what order, and when to stop.

A gate asks "did the checks pass", and only the gate checks answer it. So a gate:

- runs only `lint`, `typecheck`, `build`, `test`, `testIntegration`, the project's declared checks and
  the plan's `Verification:` commands (task-tier and `[full]`), never `testOne` against a fake target, `serve`, or a
  custom slot: their result was ignored anyway, after paying for the run;
- runs the cheap checks first and stops at the first one that does not pass,
  reporting the rest as `skipped`, so a lint error is not followed by a
  ten-minute suite whose verdict cannot change the outcome.

`requirements` is the one definition of what a certification requires; `rein gate` runs it and
`rein status` judges against it. Two tiers: the default runs all of it, `task` a declared subset
(lint, typecheck, the tests the change reaches, `gate.alwaysRun`, the matched `gate.areas`).

The report is `{root, results: {slot: CommandResult.to_dict()}, order, ...}`, which `gate.decide_gate` and
the ship driver's failure detail read.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import os
import re
import sys
import time
from typing import Callable

import affected as _affected
import config_keys as _config_keys
import failure_triage as _triage
import gate as _gate
import gate_cache as _cache
import gate_declared as _declared
import gate_execution as _execution
import gitcmd as _gitcmd
import integration_ready as _ready
import plan as _plan
import risk as _risk
import verify as _verify

# Cheap first. testIntegration (an e2e/integration suite) is the slowest by nature.
ORDER = ("lint", "typecheck", "build", "test", "testIntegration")
INTEGRATION = "testIntegration"
TIERS = ("", "task")
# A task's gate runs lightweight whole-repo checks and the tests its change reaches.
TASK_SLOTS = ("lint", "typecheck")
# Checks that must show tests ran: a silent exit 0 proves nothing.
TEST_SLOTS = ("test", INTEGRATION)
ALWAYS_RUN = "alwaysRun"
AREAS = "areas"
FULL = "full"
VERIFY = "verify"  # a plan's task-tier `Verification:` command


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


def normalized(command) -> str:
    return " ".join(str(command or "").split())


def selected(only, check_id: str) -> bool:
    """Whether `--only` (check ids, or a group name: `alwaysRun`, `areas`, `full`, `verify`) names this check."""
    return only is None or check_id in only or re.split(r"[#:]", check_id)[0] in only


def gate_slots(commands: dict, only=None) -> list:
    """The configured gate slots to run, in run order."""
    return [s for s in ORDER if selected(only, s) and (commands.get(s) or "").strip()]


BUDGET_MIN = 120.0
BUDGET_MAX = 1800.0
BUDGET_FACTOR = 2.0


def slot_budget(repo: str, label: str, command: str, fallback: float) -> float:
    """A slot's timeout: twice its slowest recent pass, within [2 min, 30 min]; `fallback`
    (--timeout, else 900 s) when it has never passed.

    The slowest of the last few passes, not the last one: a suite slowed by a busy machine
    must not time out because it once ran alone."""
    passes = _cache.recent_passes(repo, label, command) if repo else []
    if not passes:
        return float(fallback)
    return min(max(BUDGET_FACTOR * max(passes), BUDGET_MIN), BUDGET_MAX)


# ----------------------------------------------------------- requirements --


def changed_since(root: str, base: str = ""):
    """The files changed since `base` (REIN's own, `gate.review_base`, when none is given) as `(files, why)`;
    `(None, why not)` when they are not known: an unknown change may reach anything."""
    try:
        return _affected.changed_files(root, base or _gate.review_base(root)), ""
    except (RuntimeError, _gate.Undeterminable) as exc:
        return None, "the changes since the base are not known (%s)" % exc


def read_plan(root: str, resolved: dict, change: str = "", base_cfg=None, base: str = "") -> dict:
    """The change's plan, as the requirement reads it. Where it is (`plan.path`) comes from the base's config
    when there is one: a change does not get to point the requirement at a plan of its own choosing. Nor to
    thin it: when the file exists at the commit `base`, each task's `Risk` and `Verification` lines there
    still count (`with_base_plan`)."""
    configured = ((resolved or {}).get("plan") or {}).get("path", "")
    if isinstance(base_cfg, dict):
        configured = ((base_cfg.get("plan") or {}).get("path") or "") if isinstance(base_cfg.get("plan"), dict) else ""
        configured = configured if isinstance(configured, str) else ""  # a base that was not valid says no plan
    if _config_keys.problem(resolved):
        return _plan.no_plan(change, "", _config_keys.problem(resolved))
    doc = _plan.read_plan(root, change=change, configured=configured)
    return with_base_plan(root, doc, base) if base and doc["path"] else doc


def run_labels(doc: dict, change: str = "", task: str = "") -> dict:
    """What an admitted check is told the run is for (gate_execution.labels). The change: the one named
    (`--change`), else the plan's own `# Change:` header; never a guess such as the directory name. The
    task: the one named (`--task`), unless the plan read here has no such task, which leaves it ""."""
    doc = doc or {}
    if not change and doc.get("exists"):
        try:
            with open(doc["path"], encoding="utf-8", errors="replace") as fh:
                change = _plan.change_name_from_text(fh.read())
        except OSError:
            change = ""
    if task and doc.get("exists") and task not in {t.get("id") for t in doc.get("tasks") or []}:
        print("gate: the plan at %s has no task %s: REIN_EXEC_TASK is left empty" % (doc["path"], task),
              file=sys.stderr)
        task = ""
    return _execution.labels(change, task)


def with_base_plan(root: str, doc: dict, base: str) -> dict:
    """`doc` with the plan file as commit `base` has it merged in: a task keeps the union of its `Risk` tokens
    and of its `Verification` lines, and a task only the base has stays (marked `fromBase`). Deleting a
    `Risk:` or a `Verification [full]:` in the change removes nothing from what the change is judged by."""
    rel = os.path.relpath(doc["path"], os.path.abspath(root))
    if rel.startswith(".."):
        return doc
    code, text = _gitcmd.run(root, "show", "%s:./%s" % (base, rel.replace(os.sep, "/")))
    if code != 0:
        return doc  # the base has no such file
    mine = {t["id"]: t for t in doc["tasks"]}
    tasks = list(doc["tasks"])
    for old in _plan.parse_tasks_md(text):
        task = mine.get(old["id"])
        if task is None:
            tasks.append(dict(old, fromBase=True))
            continue
        merged = dict(task, risk=sorted(set(task.get("risk") or []) | set(old.get("risk") or [])))
        have = {(v["tier"], normalized(v["raw"])) for v in task.get("verifications") or []}
        merged["verifications"] = list(task.get("verifications") or []) + [
            v for v in old.get("verifications") or [] if (v["tier"], normalized(v["raw"])) not in have]
        tasks[tasks.index(task)] = merged
    return dict(doc, tasks=tasks)


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def policy(resolved: dict, base_cfg) -> dict:
    """The policy a certification is judged under: `review.required`, the risky paths and the certifier from
    the BASE's config (the working tree's when there is no base), and `gate.alwaysRun` / `gate.areas` as the
    checks ran them. A change does not get to write the policy it is judged by."""
    source = base_cfg if isinstance(base_cfg, dict) else resolved
    review, cert = _risk.read(source), _ready.certifier(source)
    gate = (resolved or {}).get("gate") if isinstance((resolved or {}).get("gate"), dict) else {}
    return {"review": {"required": review["mode"], "riskyPaths": review["extra"]},
            "certifier": {"command": cert["command"], "covers": cert["covers"]},
            "alwaysRun": gate.get("alwaysRun"), "areas": gate.get("areas"),
            "testEvidence": gate.get("testEvidence")}


def policy_digest(resolved: dict, base_cfg) -> str:
    return digest(policy(resolved, base_cfg))


def context(resolved: dict, base_cfg, base_ref: str, base_sha: str, doc: dict, env: dict) -> dict:
    """What a gate run's evidence needs besides the tree: the base (ref and sha), the plan read (path and
    sha256), a digest of the policy (`policy`) and a digest of the expanded `gate.env`."""
    out = {"baseSha": base_sha, "policyDigest": policy_digest(resolved, base_cfg), "envDigest": digest(env or {})}
    if base_ref:
        out["baseRef"] = base_ref
    if (doc or {}).get("exists"):
        try:
            with open(doc["path"], "rb") as fh:
                out["plan"] = {"path": doc["path"], "sha256": hashlib.sha256(fh.read()).hexdigest()}
        except OSError:
            out["plan"] = {"path": doc["path"], "sha256": ""}
    return out


def requirements(root: str, resolved: dict, base: str = "", changed=None, doc: dict = None, repo: str = "",
                 covers=()) -> list:
    """The ordered checks a certification of this tree requires, each `{"id", "command", "kind"}`:

    every configured slot (`lint`, `typecheck`, `build`, `test`, `testIntegration`); every `gate.alwaysRun#n`;
    every `gate.areas` entry a file changed since `base` matches (all of them when the change is not known);
    every `Verification:` line of the plan's tasks for `repo` that is a command (`verify#n`, or `full#n` for
    a `[full]` line). A command already required by an earlier check is not required twice: a `[full]` line
    says `sameAs` that check. A `[full]` line that is not a
    runnable command is `kind: "owed"`: nothing can run it, so nothing can ever stand for it.
    A check the declared certifier `covers` is `covered`: not run here, not owed, and `rein status` asks the
    certifier about it. Raises gate_declared.ConfigError."""
    declared = _declared.require(resolved)
    commands = (resolved or {}).get("commands") or {}
    checks = [{"id": s, "command": commands[s], "kind": "slot"} for s in ORDER
              if s != INTEGRATION and (commands.get(s) or "").strip()]
    seen = {normalized(c["command"]): c["id"] for c in checks}

    def add(check_id, command, kind, **extra):
        key = normalized(command)
        if key in seen:
            if kind == FULL:
                checks.append({"id": check_id, "command": command, "kind": kind, "sameAs": seen[key]})
            return
        seen[key] = check_id
        checks.append({"id": check_id, "command": command, "kind": kind, **extra})

    for i, command in enumerate(declared["alwaysRun"], 1):
        add("%s#%d" % (ALWAYS_RUN, i), command, ALWAYS_RUN)
    if declared["areas"]:
        known = changed if changed is not None else changed_since(root, base)[0]
        for glob, found in _declared.match_areas(declared["areas"], known).items():
            for i, command in enumerate(declared["areas"][glob], 1):
                add("%s:%s#%d" % (AREAS, glob, i), command, AREAS, files=found[:20])
    n = m = 0
    for task in (doc or {}).get("tasks") or []:
        if repo and task.get("repo") and task["repo"] != repo:
            continue
        for line in task.get("verifications") or []:
            command = normalized(line.get("command")) if line.get("kind") == "command" else ""
            if line.get("tier") != "full":
                # A task's own Verification: a command is required like any other check; a test path or id
                # is a target of the test command, which the `test` check already runs whole.
                if command:
                    m += 1
                    add("%s#%d" % (VERIFY, m), command, VERIFY, task=task.get("id"))
                continue
            n += 1
            if command:
                add("%s#%d" % (FULL, n), command, FULL, task=task.get("id"))
            else:
                checks.append({"id": "%s#%d" % (FULL, n), "command": (line.get("raw") or "").strip(),
                               "kind": "owed", "task": task.get("id")})
    if (commands.get(INTEGRATION) or "").strip():
        checks.append({"id": INTEGRATION, "command": commands[INTEGRATION], "kind": "slot"})
    for c in checks:
        if covers and selected(covers, c["id"]):
            c["covered"] = True
    return checks


def plan(root: str, resolved: dict, tier: str = "", only=None, base: str = "", changed: list = None,
         defer_full_test: bool = False, doc: dict = None, repo: str = "", covers=()) -> dict:
    """`{"steps", "affected", "skipped", "declared", "owed"}` for one gate run; `steps` are
    `(slot, command, configured)`. A malformed `gate.alwaysRun` / `gate.areas` raises gate_declared.ConfigError.

    The default tier runs `requirements`. Tier "task": lint and typecheck, then the tests the change since
    `base` (or `changed`, repo-relative) reaches instead of the `test` slot, then `gate.alwaysRun` and the
    matched `gate.areas`; no build, no integration suite, no `[full]` line. Nothing affected: no test step
    (`skipped` says why). `defer_full_test`: when the affected selection is the whole suite, that step is
    skipped (the integration's certification runs it), never run here."""
    if tier != "task":
        wanted = requirements(root, resolved, base, changed, doc, repo, covers)
        return {"steps": [(c["id"], c["command"], c["command"]) for c in wanted
                          if c["kind"] != "owed" and "sameAs" not in c and not c.get("covered")
                          and selected(only, c["id"])],
                "affected": None, "skipped": {}, "declared": _declared_summary(wanted),
                "owed": [c for c in wanted if c["kind"] == "owed" and not c.get("covered")],
                "covered": [c["id"] for c in wanted if c.get("covered")]}
    declared = _declared.require(resolved)
    commands = (resolved or {}).get("commands") or {}
    steps = [(s, commands[s], commands[s]) for s in gate_slots(commands, only) if s in TASK_SLOTS]
    info, skipped = None, {}
    has_test = bool((commands.get("test") or "").strip())
    if (has_test or (commands.get("testOne") or "").strip()) and selected(only, "test"):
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
            skipped["test"] = ("deferred to the integration's certification (gate.certifier): "
                               "the affected selection is the full suite")
        elif info["mode"] == "full" and has_test:
            steps.append(("test", commands["test"], commands["test"]))
        elif info["mode"] == "full":
            skipped["test"] = "the full suite is needed (%s) and the repo defines no `test`" % info["reason"]
        else:
            skipped["test"] = ("no affected tests (%s); the full suite runs once per repo before the audit"
                               % info["reason"])
    known = changed
    if known is None and base and declared["areas"]:
        known = changed_since(root, base)[0]
    seen = {normalized(c) for _s, c, _k in steps}
    extra = [("%s#%d" % (ALWAYS_RUN, i), c) for i, c in enumerate(declared["alwaysRun"], 1) if selected(only, ALWAYS_RUN)]
    extra += [("%s:%s#%d" % (AREAS, glob, i), c) for glob in _declared.match_areas(declared["areas"], known)
              for i, c in enumerate(declared["areas"][glob], 1) if selected(only, AREAS)]
    for slot, command in extra:
        if normalized(command) not in seen:
            seen.add(normalized(command))
            steps.append((slot, command, command))
    summary = {"alwaysRun": list(declared["alwaysRun"]),
               "areas": {"declared": sorted(declared["areas"]),
                         "matched": {g: files[:20] for g, files in _declared.match_areas(declared["areas"], known).items()}}}
    return {"steps": steps, "affected": info, "skipped": skipped, "declared": summary, "owed": []}


def _declared_summary(wanted: list) -> dict:
    return {"alwaysRun": [c["command"] for c in wanted if c["kind"] == ALWAYS_RUN],
            "areas": {"matched": {c["id"].split("#")[0][len(AREAS) + 1:]: c.get("files", [])
                                  for c in wanted if c["kind"] == AREAS}},
            "full": [c["command"] for c in wanted if c["kind"] in (FULL, "owed")]}


DEFAULT_GATE_TIMEOUT_SECONDS = 900.0


def step_budget(repo: str, slot: str, configured: str, commands: dict, fallback: float) -> float:
    """`slot_budget` of one step. A `test` step that runs a subset (the affected tests) gets at
    least the full suite's budget: its own history may come from a much smaller subset."""
    budget = slot_budget(repo, slot, configured, fallback)
    full = (commands or {}).get(slot) or ""
    if slot == "test" and full and configured != full:
        budget = max(budget, slot_budget(repo, slot, full, fallback))
    return budget


def is_test_run(slot: str) -> bool:
    """A check whose pass must show tests ran: the test slots (the task tier's selected tests run as `test`)
    and the plan's `Verification` lines."""
    return slot in TEST_SLOTS or slot.startswith((FULL + "#", VERIFY + "#"))


def is_declared_slot(slot: str) -> bool:
    """A step `gate.alwaysRun`, `gate.areas` or a plan's `Verification` line added, not one of the project's
    own slots."""
    return slot.startswith((ALWAYS_RUN + "#", AREAS + ":", FULL + "#", VERIFY + "#"))


def execution_slot_of(execution: object, commands: dict, slot: str, configured: str) -> str:
    """The `gate.execution` slot a step is admitted under. A declared command goes through the slot
    contract of the project command it equals (as a task's Verification does), else it runs unadmitted."""
    if slot == "test":
        return _execution.affected_slot(execution, commands, configured)
    if is_declared_slot(slot):
        return _execution.verification_slot(execution, commands, configured)
    return slot


def _skipped(slot: str, command: str, why: str) -> dict:
    """A slot that was not run."""
    return _verify.CommandResult(slot, command, True, _verify.OUTCOME_SKIPPED, None, [], 0, error=why).to_dict()


# What a recognised runner prints when tests ran: unittest, pytest, jest, vitest, mocha, phpunit, rspec, cargo,
# go, node --test. Every pattern is a runner's own summary LINE, whole: its start, its count and what that
# runner prints after the count. "10 passed validation" or "ok deploy 0.5s" is nobody's summary. For any other
# runner the project declares its own evidence (`gate.testEvidence`); output that is neither is
# "unrecognised": the run exited 0 and nothing says a test ran, so it certifies no test.
_N, _MORE = r"[1-9]\d*", r"(?:\d+ [a-z]+, )*"
_PYTEST = r"^(?:=+ )?" + _MORE + r"%s(?:, \d+ [a-z]+)* in \d[\d.]*s\b"  # `== 1 skipped, 3 passed in 0.1s ==`
_JEST = r"^Tests:[ \t]+" + _MORE + r"%s, (?:\d+ [a-z]+, )*\d+ total\b"   # `Tests:  3 passed, 3 total`
_VITEST = r"^[ \t]*Tests[ \t]+(?:\d+ [a-z]+ \| )*%s(?: \| \d+ [a-z]+)*[ \t]*\(\d+\)"  # `Tests  3 passed (3)`
_COUNTED = tuple(re.compile(p, re.MULTILINE) for p in (
    r"^Ran " + _N + r" tests? in ",                                    # unittest
    _PYTEST % (_N + " passed"), _JEST % (_N + " passed"), _VITEST % (_N + " passed"),
    r"^[ \t]*" + _N + r" passing \(\d",                                # mocha `3 passing (10ms)`
    r"^OK \(" + _N + r" tests?, \d+ assertions?\)",                    # phpunit
    r"^test result: ok\. " + _N + r" passed; ",                        # cargo
    r"^ok  \t\S+\t(?:\(cached\)|\d+\.\d+s)(?:\tcoverage: [^\n]*)?$",   # go: ok <pkg> <time>, tabs and all
    r"^(?:#|ℹ) pass " + _N + r"[ \t]*$",                          # node --test: tests that passed
))
_RSPEC = re.compile(r"^(\d+) examples?, 0 failures(?:, (\d+) pending)?[ \t]*$", re.MULTILINE)
# The same runners saying a test failed. A command that exits 0 over such a summary swallowed the exit code
# (`cmd || true`, a Makefile `-cmd`): the runner's word stands, not the shell's.
_REPORTED_FAILURE = tuple(re.compile(p, re.MULTILINE) for p in (
    r"^FAILED \(",                                                     # unittest: failures, errors, unexpected successes
    _PYTEST % (_N + " (?:failed|errors?)"), _JEST % (_N + " failed"),
    r"^[ \t]*Tests[ \t]+(?:\d+ [a-z]+ \| )*" + _N + r" failed\b",      # vitest
    r"^[ \t]*" + _N + r" failing\b",                                   # mocha
    r"^(?:FAILURES|ERRORS)!",                                          # phpunit
    r"^\d+ examples?, " + _N + r" failures?",                          # rspec
    r"^test result: FAILED\.", r"^error: test failed, to rerun pass",  # cargo (a test binary that aborted too)
    r"^(?:--- FAIL:|FAIL[ \t]+\S+)",                                   # go
    r"^(?:#|ℹ) (?:fail|cancelled) " + _N + r"[ \t]*$",            # node --test (a timed-out test is cancelled)
))
_UNITTEST_RAN = re.compile(r"^Ran (\d+) tests? in ", re.MULTILINE)
_UNITTEST_SKIPPED = re.compile(r"^OK \(skipped=(\d+)\)[ \t]*$", re.MULTILINE)

OUTCOME_NOT_OBSERVED = "not_observed"
NOT_OBSERVED = ("the test command exited 0, but nothing in its output says a test ran (a runner REIN does not "
                "recognise, or one that skipped every test): for another runner declare gate.testEvidence, a "
                "regular expression its summary of the tests it ran matches")
NOT_OBSERVED_DECLARED = ("the test command exited 0, but the declared gate.testEvidence did not match its output "
                         "(or counted zero tests): nothing says a test ran -- fix the expression, or what the "
                         "runner prints")
REPORTED_FAILURE = "the runner reported failed tests, and the command exited 0 anyway (its exit code is swallowed)"


_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def _plain(output) -> str:
    """The output as a person reads it: no colour codes (a runner colours its summary when CI forces it),
    no carriage returns."""
    return _ANSI.sub("", output).replace("\r", "") if isinstance(output, str) else ""


SUMMARY_LINE_MAX = 1000  # pytest pads its summary to the terminal width


def _summaries(output) -> str:
    """The lines short enough to be a runner's summary. The counted patterns backtrack over a line's repeated
    `N word, ` groups, so the time they take grows with the square of the line: a bounded line bounds it."""
    return "\n".join(line for line in _plain(output).split("\n") if len(line) <= SUMMARY_LINE_MAX)


def _found(patterns, output) -> bool:
    """Whether any pattern matches. The patterns with repeated `N word, ` groups (pytest, jest, vitest) read
    only the bounded lines; the others are linear and read everything (a go line lists every covered package)."""
    whole, short = _plain(output), _summaries(output)
    return any(p.search(short if r"(?:\d+ [a-z]+" in p.pattern else whole) for p in patterns)


def reported_failure(output) -> bool:
    """Whether a recognised runner's own summary says a test failed."""
    return _found(_REPORTED_FAILURE, output)


def _all_skipped(text: str) -> bool:
    """unittest ran N tests and skipped N: it executed none."""
    ran, skipped = _UNITTEST_RAN.findall(text), _UNITTEST_SKIPPED.findall(text)
    return bool(ran) and len(ran) == len(skipped) and all(int(a) == int(b) for a, b in zip(ran, skipped))


_CARGO_RUNNING = re.compile(r"^running \d+ tests?$", re.MULTILINE)
_CARGO_RESULT = re.compile(r"^test result: ", re.MULTILINE)


def _cargo_cut_short(text: str) -> bool:
    """A cargo test binary announced its tests and never printed their result: it ended early (a test that
    calls `process::exit(0)`), and what its other tests would have said is not known."""
    return len(_CARGO_RUNNING.findall(text)) > len(_CARGO_RESULT.findall(text))


def tests_observed(output, evidence=None) -> str:
    """`counted` when a recognised runner's summary says tests ran, `declared` when the project's own
    `gate.testEvidence` matches, else `unrecognised`."""
    text = _plain(output)
    counted = _found(_COUNTED, output) or any(  # rspec: examples that ran, not pending ones
        int(m.group(1)) > int(m.group(2) or 0) for m in _RSPEC.finditer(text))
    if counted and not _all_skipped(text) and not _cargo_cut_short(text):
        return "counted"
    return "declared" if _declared.tests_evidenced(evidence, text) else "unrecognised"


CAUSE_TAIL_LINES = 4
CAUSE_CHARS = 600


def cause_of(entry: dict) -> str:
    """Why a check could not run, for the person who has to fix the machine: the reason REIN (or the
    execution engine) gave, then the last lines the runner printed, which is where a runner states its cause."""
    tail = [line.strip()[:200] for line in entry.get("errorLines") or [] if line.strip()][-CAUSE_TAIL_LINES:]
    text = "; ".join(part for part in (str(entry.get("error") or "").strip(),
                                       "output ends: " + " | ".join(tail) if tail else "") if part)
    return text[:CAUSE_CHARS] or "exit %s, no output" % entry.get("exitCode")


def run_steps(root: str, steps: list, timeout_for: Callable[[str, str], float], env: dict = None,
              run: Callable = _verify.run_one, history_repo: str = "",
              skipped: dict = None, prepare: str = "", resolved: dict | None = None,
              labels: dict | None = None) -> dict:
    """Run `[(slot, command, configured)]` in order; after the first slot that is not ok, skip the rest.

    `timeout_for(slot, configured)` is each slot's budget. A slot whose outcome is anything but
    `ok` (failed, timeout, not invocable) ends the run: what follows is reported
    `skipped`, naming the slot that stopped it. Every step runs: there is no result cache. With
    `history_repo`, each pass's duration is recorded for the slot's next budget.

    `prepare` (gate.prepare: generated code, a schema) may change the tree the slots check, so it runs
    FIRST; when it fails, every slot is `not_invocable`: the environment could not run the checks, which
    says nothing about the code.

    The tree is identified after `prepare` and again after the last check. The report carries
    `treeState` and `head` when they are the same; when they are not it carries `treeChanged` and the
    files that changed during the run, and no `treeState`: the run is evidence for neither tree.

    `labels` (gate_execution.labels) go to each admitted check, never into `env`: they name the run, and
    the evidence (`envDigest`) does not depend on them."""
    results: dict = {}
    stopped_by = ""
    unprepared = ""  # why gate.prepare failed, once it did
    execution = _execution.settings(resolved)
    evidence = _declared.read(resolved)["testEvidence"]

    def invoke(slot, command, configured, budget):
        extra = {}
        if execution is not None:
            try:
                execution_slot = execution_slot_of(execution, (resolved or {}).get("commands") or {}, slot,
                                                   configured)
            except ValueError as exc:
                return _verify.CommandResult(slot, configured, False, _verify.OUTCOME_NOT_INVOCABLE,
                                             None, [], 0, error=str(exc), executed_command=command)
            extra.update(execution=execution, execution_slot=execution_slot,
                         labels=labels or _execution.labels())
        return call_with(run, slot, command, root, budget,
                         configured=configured, env=env or None, **extra)

    if prepare and steps:
        pres = invoke("prepare", prepare, prepare, timeout_for("prepare", prepare))
        results["prepare"] = pres.to_dict()
        if pres.outcome != _verify.OUTCOME_OK:
            results["prepare"]["errorLines"] = _verify.failure_lines(pres.output)
            lines = results["prepare"]["errorLines"] or [pres.error or "exit %s" % pres.exit_code]
            unprepared = "gate.prepare failed ($ %s): %s" % (prepare, " | ".join(lines)[-500:])
    before = _cache.snapshot(root)
    for slot, command, configured in steps:
        if stopped_by:
            results[slot] = _skipped(slot, configured, "skipped: %s did not pass first" % stopped_by)
            continue
        if unprepared:
            results[slot] = _verify.CommandResult(slot, configured, False, _verify.OUTCOME_NOT_INVOCABLE, None,
                                                  [], 0, error=unprepared).to_dict()
            continue
        budget = timeout_for(slot, configured)
        res = invoke(slot, command, configured, budget)
        entry = res.to_dict()
        entry["budgetSeconds"] = budget
        if is_test_run(slot) and res.outcome == _verify.OUTCOME_OK:
            # A test run that exited 0 and ran no test: the fact is recorded whatever the runner (`rein
            # status` reads it). A silent test slot, and cargo, go, node --test and unittest (whose exit code
            # never says it), are not a pass either; the phrases of jest, vitest and pytest keep the gate's
            # exit of a test SLOT as it always was (`--passWithNoTests` stays green here, and does not stand
            # in `rein status`). A plan's Verification line that selects no test proves nothing, whoever ran it.
            # A test slot whose output neither a known runner nor the project's `gate.testEvidence` accounts
            # for is not observed: neither a pass nor a failure, and the checks after it do not run.
            if reported_failure(res.output):
                entry["outcome"] = _verify.OUTCOME_FAILED
                entry["error"] = REPORTED_FAILURE
            zero = _verify.zero_test_runner(res.output, res.output_head)
            if slot in TEST_SLOTS and not (res.output or "").strip():
                zero = "silent"
            entry["zeroTests"] = bool(zero)  # always written for a test run: `rein status` needs the key
            if zero:
                entry["zeroRunner"] = zero
            elif slot in TEST_SLOTS and entry["outcome"] == _verify.OUTCOME_OK:
                entry["testsObserved"] = tests_observed(res.output, evidence)
                if entry["testsObserved"] == "unrecognised":
                    entry["outcome"] = OUTCOME_NOT_OBSERVED
                    entry["evidenceDeclared"] = evidence is not None
                    entry["error"] = NOT_OBSERVED_DECLARED if evidence is not None else NOT_OBSERVED
            if zero and (zero != "other" or slot not in TEST_SLOTS):
                entry["outcome"] = _verify.OUTCOME_PROVES_NOTHING
                entry["error"] = ("the test command printed nothing: it proves no test ran" if zero == "silent"
                                  else "the test command ran no tests")
        if entry["outcome"] != _verify.OUTCOME_OK:
            entry["errorLines"] = _verify.failure_lines(res.output)
            if entry["outcome"] in (_verify.OUTCOME_NOT_INVOCABLE, _verify.OUTCOME_TIMEOUT) or not entry["invocable"]:
                entry["cause"] = cause_of(entry)
            entry.update(_triage.capture_evidence(res.output))  # the excerpt may leave it out
            stopped_by = slot
        elif history_repo and not entry.get("reusedEvidence"):
            _cache.record_pass(history_repo, slot, configured, entry.get("runMs", res.elapsed_ms) / 1000.0)
        results[slot] = entry
    for slot, why in (skipped or {}).items():
        results[slot] = _skipped(slot, "", why)
    after = _cache.snapshot(root) if before else None
    report = {
        "root": root,
        "timeoutSeconds": max([timeout_for(s, k) for s, _c, k in steps] or [0]),
        "checkedAt": time.time(),
        "results": results,
        "allInvocable": all(r["invocable"] for r in results.values()),
        "order": [s for s, _c, _k in steps],
    }
    if before is None and _cache.is_git(root):
        report["noIdentity"] = True
    if before and after and before["state"] == after["state"]:
        report.update(treeState=before["state"], head=before["head"])
    elif before:
        report.update(treeChanged=True, changedDuringRun=_cache.changed_between(before, after)[:50]
                      if after else ["(git could not say what the tree is after the run)"])
    return report
