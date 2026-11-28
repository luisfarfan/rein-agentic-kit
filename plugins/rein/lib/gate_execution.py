"""Optional admission runner contract for project verification commands."""
from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

QUEUE_TIMEOUT = 90.0
WATCHDOG_GRACE = 15.0
REPORT_ENV = "PROXIMA_EXEC_REPORT"
QUEUE_ENV = "PROXIMA_EXEC_QUEUE_TIMEOUT"
RUN_ENV = "PROXIMA_EXEC_RUN_TIMEOUT"
STATE_CODES = {"passed": 0, "queue_timeout": 75, "run_timeout": 124, "admission_error": 125}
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
            return command, {REPORT_ENV: str(report), QUEUE_ENV: str(self.queue_seconds),
                             RUN_ENV: str(run_seconds)}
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
    if mode_for(settings_, "affected"):
        return "affected"
    if configured == commands.get("testOne"):
        return "testOne"
    # A generated strategy (e.g. vitest related) bypasses the test wrapper.
    # If the repo governed its tests, require a declaration for that route too.
    if mode_for(settings_, "test") or mode_for(settings_, "testOne"):
        raise ValueError("declare gate.execution.slots.affected for the generated affected-test command")
    return "affected"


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
    return {"executionState": state, "queueMs": round(queue * 1000), "runMs": round(run * 1000)}
