"""Optional admission runner contract for project verification commands."""
from __future__ import annotations

import json
import os
import re
import shlex
import sys
from dataclasses import dataclass
from pathlib import Path

from affected import expand_target, split_target_template

QUEUE_TIMEOUT = 90.0
WATCHDOG_GRACE = 15.0
QUEUE_EXIT = 75
REPORT_ENV = "REIN_EXEC_REPORT"
FRESH_ENV = "REIN_EXEC_FRESH"
QUEUE_ENV = "REIN_EXEC_QUEUE_TIMEOUT"
RUN_ENV = "REIN_EXEC_RUN_TIMEOUT"
LEGACY_PREFIX = "PROXIMA_EXEC_"  # what runners written before the neutral names still read


def child_env(env: dict | None) -> dict:
    """The whole environment of a check, with each `REIN_EXEC_*` equal to its older name. REIN's
    own value wins, then the project's, then an inherited one (the neutral name first)."""
    own, out = dict(env or {}), {**os.environ, **(env or {})}
    for name in (REPORT_ENV, FRESH_ENV, QUEUE_ENV, RUN_ENV):
        older = name.replace("REIN_EXEC_", LEGACY_PREFIX, 1)
        value = next((src[k] for src in (own, out) for k in (name, older) if k in src), None)
        if value is not None:
            out[name] = out[older] = value
    return out


def exec_env(values: dict) -> dict:
    """`values` under their `REIN_EXEC_*` names and under the older ones too."""
    return {**values, **{k.replace("REIN_EXEC_", LEGACY_PREFIX, 1): v for k, v in values.items()}}
STATE_CODES = {"passed": 0, "queue_timeout": QUEUE_EXIT, "run_timeout": 124, "admission_error": 125}
STATES = {"failed", "cancelled", *STATE_CODES}
SLOTS = {"lint", "typecheck", "build", "test", "testIntegration", "testOne",
         "affected", "prepare", "verification"}


def settings(resolved: dict | None) -> object:
    """The repo's own declaration. A plan root must not change another repo's runner."""
    gate = (resolved or {}).get("gate") or {}
    return gate.get("execution") if isinstance(gate, dict) else None


def mode_for(settings_: object, slot: str) -> str:
    if settings_ is None:
        return ""
    if not isinstance(settings_, dict):
        raise ValueError("gate.execution must be an object")
    slots = settings_.get("slots")
    if not isinstance(slots, dict) or not slots:
        raise ValueError("gate.execution.slots must be a non-empty object")
    for name, profile in slots.items():
        if name not in SLOTS or not isinstance(profile, str) or not re.fullmatch(r"[a-z][a-z0-9-]*", profile):
            raise ValueError("invalid gate.execution.slots entry: %s" % name)
    if slot == "testOne" and "test" in slots and "testOne" not in slots:
        raise ValueError("declare gate.execution.slots.testOne for the targeted test command")
    return slots.get(slot, "")


def queue_timeout(settings_: dict) -> float:
    value = settings_.get("queueTimeoutSeconds", QUEUE_TIMEOUT)
    if type(value) not in (int, float) or not 0 < value <= sys.float_info.max:
        raise ValueError("gate.execution.queueTimeoutSeconds must be a positive number")
    return float(value)


@dataclass(frozen=True)
class Admission:
    runner: tuple[str, ...] | None
    profile: str
    queue_seconds: float

    def invocation(self, command: str, run_seconds: float, report: Path) -> tuple[str | list[str], dict]:
        if self.runner is None:
            # The configured command owns the entry point. It must forward the
            # budgets to a single guarded invocation that writes this report.
            return command, exec_env({REPORT_ENV: str(report), QUEUE_ENV: str(self.queue_seconds),
                                      RUN_ENV: str(run_seconds)})
        return [*self.runner, "--profile", self.profile, "--queue-timeout", str(self.queue_seconds),
                "--run-timeout", str(run_seconds), "--report", str(report),
                "--", "sh", "-c", command], {}


def admission(settings_: object, slot: str) -> Admission | None:
    profile = mode_for(settings_, slot)
    if not profile:
        return None
    budget = queue_timeout(settings_)
    if profile == "report":
        return Admission(None, profile, budget)
    runner = settings_.get("runner")
    if not isinstance(runner, list) or not runner or not all(isinstance(v, str) and v for v in runner):
        raise ValueError("gate.execution.runner must be a non-empty argument list")
    return Admission(tuple(runner), profile, budget)


def affected_slot(settings_: object, commands: dict, configured: str) -> str:
    if configured == commands.get("test"):
        return "test"
    if configured == commands.get("testAffected"):
        profile = mode_for(settings_, "affected")
        if not profile or profile == "iteration":
            raise ValueError("declare a non-iteration gate.execution.slots.affected for commands.testAffected")
        return "affected"
    if commands.get("testAffected") and configured == commands.get("testOne"):
        return "testOne"
    if mode_for(settings_, "affected"):
        return "affected"
    if configured == commands.get("testOne"):
        return "testOne"
    # A generated strategy (e.g. vitest related) bypasses the test wrapper.
    # If the repo governed its tests, require a declaration for that route too.
    if mode_for(settings_, "test") or mode_for(settings_, "testOne"):
        raise ValueError("declare gate.execution.slots.affected for the generated affected-test command")
    return "affected"


def _matches_targets(template: str, command: str) -> bool:
    parts = split_target_template(template)
    if parts is None:
        return False
    prefix, argument_prefix = parts
    if not command.startswith(prefix):
        return False
    try:
        args = shlex.split(command[len(prefix):])
    except ValueError:
        return False
    if not args or not all(arg.startswith(argument_prefix) for arg in args):
        return False
    targets = [arg[len(argument_prefix):] for arg in args]
    return all(targets) and expand_target(template, targets) == command


def verification_slot(settings_: object, commands: dict, command: str) -> str:
    """Forward an exact Verification command through its existing slot contract."""
    if settings_ is None:
        return "verification"
    targets = ("testOne", "testAffected")
    names = [name for name in ("lint", "typecheck", "build", "test", "testIntegration", *targets)
             if (commands.get(name) or "").strip() == command]
    if not names:
        names = [name for name in targets if _matches_targets((commands.get(name) or "").strip(), command)]
    if not names:
        return "verification"
    names = [affected_slot(settings_, commands, commands[name]) if name == "testAffected" else name
             for name in names]
    contracts = [admission(settings_, name) for name in names]
    if any(contract != contracts[0] for contract in contracts[1:]):
        raise ValueError("Verification matches commands with different admission contracts: " + ", ".join(names))
    return names[0] if contracts[0] is not None else "verification"


def overhead(settings_: object, slots: tuple[str, ...]) -> float:
    try:
        return queue_timeout(settings_) + WATCHDOG_GRACE if any(mode_for(settings_, s) for s in slots) else 0
    except ValueError:
        # Invalid declarations fail immediately at the invocation boundary.
        return 0


def read_report(path: Path, status: int) -> dict:
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError("execution runner returned no valid admission report") from exc
    if not isinstance(report, dict):
        raise ValueError("execution runner returned an invalid admission report")
    state = report.get("state")
    code = report.get("exit_code")
    queue = report.get("queue_s")
    run = report.get("run_s")
    if (not isinstance(state, str) or state not in STATES or type(code) is not int
            or code != STATE_CODES.get(state, code) or (state != "passed" and code == 0)
            or code != status):
        raise ValueError("execution runner report disagrees with command exit")
    if any(type(n) not in (int, float) or not 0 <= n <= 2**53 / 1000 for n in (queue, run)):
        raise ValueError("execution runner reported invalid timing")
    if state == "queue_timeout" and run != 0:
        raise ValueError("execution runner reported work after a queue timeout")
    result = {"executionState": state, "queueMs": round(queue * 1000), "runMs": round(run * 1000)}
    key, reused = report.get("evidence_key"), report.get("reused", False)
    if type(reused) is not bool or (reused and (key is None or run != 0)):
        raise ValueError("execution runner reported invalid evidence metadata")
    if key is not None:
        if state != "passed" or not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{64}", key):
            raise ValueError("execution runner reported invalid evidence metadata")
        result.update(evidenceKey=key, reusedEvidence=reused)
    evidence = report.get("evidence")
    if evidence is not None:
        if not isinstance(evidence, dict):
            raise ValueError("execution runner reported invalid evidence diagnostics")
        disposition = evidence.get("result")
        seconds = evidence.get("fingerprint_s")
        recorded = evidence.get("recorded")
        if (disposition not in ("hit", "miss", "output_missing", "input_changed", "unavailable", "fresh", "waiting")
                or type(seconds) not in (int, float) or not 0 <= seconds <= 2**53 / 1000
                or type(recorded) is not bool or (recorded and (key is None or reused))
                or (disposition == "hit") != reused):
            raise ValueError("execution runner reported invalid evidence diagnostics")
        result.update(evidenceResult=disposition, fingerprintMs=round(seconds * 1000),
                      recordedEvidence=recorded)
    return result


def admission_waiting(slots) -> bool:
    return any(slot.get("executionState") == "queue_timeout" for slot in slots)


def queue_detail(slots) -> str:
    """`queue_timeout after Ns in <slot>` for the first slot the engine did not admit; "" when none."""
    for slot in slots or ():
        if isinstance(slot, dict) and slot.get("executionState") == "queue_timeout":
            seconds = (slot.get("queueMs") or 0) / 1000.0
            return "queue_timeout after %gs in %s" % (round(seconds, 1), slot.get("slot") or "a check")
    return ""
