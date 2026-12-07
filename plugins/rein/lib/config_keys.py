"""Every key `flow.config.json` may hold, and the 2.x keys it no longer reads.

One table (KEYS) lists what the readers in this plugin consult; one table (REMOVED) says what each key
dropped since 2.5.2 became. `errors` is the one validation: a removed key is an error that names its
replacement, a key that is in neither table is an error that names the key (a typo such as
`review.riskypaths` must not silently switch a policy off). Every command that reads the file refuses to
run on a non-empty `errors` (exit 126); `rein context` prints them.

Keys that begin with `$` are comments, anywhere. An object marked FREE has entries the project names
itself (`commands.<slot>`, `gate.env.<VAR>`, `gate.areas.<glob>`, ...). A Param is a scalar the ship
and quick drivers read, with its type, bounds and default: a value that does not fit is an error here,
like an unknown key. Every other value is checked by its reader. Pure: no I/O.
"""

from __future__ import annotations

import difflib
import os
from typing import NamedTuple

FREE = "free"


class Param(NamedTuple):
    """A numeric or boolean setting: `kind` is "int", "number" or "bool"; `min`..`max` bound a number
    (both inclusive). A value that does not fit is a configuration error (`misfit`), never the default."""
    kind: str
    default: object
    min: float = None
    max: float = None

    def accepts(self, value) -> bool:
        if self.kind == "bool":
            return isinstance(value, bool)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return False
        if self.kind == "int" and not isinstance(value, int):
            return False
        return self.min <= value <= self.max  # false for NaN

    def misfit(self, path: str, value) -> str:
        """Why `value` is refused for `path`; "" when it fits."""
        if self.accepts(value):
            return ""
        if self.kind == "bool":
            return "%s must be true or false, not %r" % (path, value)
        return "%s must be %s from %s to %s, not %r" % (
            path, "an integer" if self.kind == "int" else "a number", self.min, self.max, value)


KEYS = {
    "stack": None,
    "subtypes": None,
    "subproject": None,
    "commands": FREE,
    "plan.path": None,
    "worktree.baseBranch": None,
    "verify.mode": None,
    "verify.url": None,
    "review.required": None,
    "review.riskyPaths": None,
    "gate.env": FREE,
    "gate.affected": FREE,
    "gate.affectedMax": None,
    "gate.areas": FREE,
    "gate.alwaysRun": None,
    "gate.testEvidence": None,
    "gate.fullVerify": None,
    "gate.prepare": None,
    "gate.protected": None,
    "gate.outsideIgnore": None,
    "gate.regenerable": None,
    "gate.integrationBranch": None,
    "gate.certifier.command": None,
    "gate.certifier.covers": None,
    "gate.execution.runner": None,
    "gate.execution.slots": FREE,
    "gate.execution.queueTimeoutSeconds": None,
    "ship.claudeWeeklyThreshold": Param("number", 60, min=0, max=100),
    "ship.brakePercent": Param("number", 90.0, min=1, max=100),
    "ship.maxConcurrentWorkers": Param("int", 3, min=1, max=16),
    "ship.maxRetries": Param("int", 2, min=0, max=10),
    "ship.maxAuditRounds": Param("int", 2, min=0, max=10),
    "ship.taskTimeoutMinutes": Param("number", 45, min=1, max=1440),
    "ship.largeChangeFiles": Param("int", 25, min=0, max=100000),
    "ship.auditExclude": None,
    "ship.requireReportedModel": Param("bool", False),
    "ship.models.implement": None,
    "ship.models.audit": None,
    "ship.models.auditRisky": None,
}

_PLAN_PATH = 'set plan.path instead, e.g. "plan": {"path": "openspec/changes/{change}/tasks.md"}'
_GONE = "delete it: REIN no longer reads it"

# key -> what to write instead. Every key 2.5.2 documented, plus the v1 keys it still resolved.
REMOVED = {
    "plan.source": _PLAN_PATH + ", or delete it (the plan is plan.path, default tasks.md)",
    "plan.repos": "delete it: a task's `Repo:` is looked up as a sibling directory, then among Orca's registered repos",
    "verify.until": "delete it: a verify.mode weaker than the detected one is always ignored",
    "models": "delete it: authorized agents and models are ship.models",
    "limits": "delete it: ship.maxRetries and ship.maxAuditRounds bound retries and audit rounds",
    "tracker": _GONE,
    "retrieval": _GONE,
    "capabilityScope": _GONE,
    "worktree.enabled": "delete it: only worktree.baseBranch is read",
    "worktree.prefix": "delete it: only worktree.baseBranch is read",
    "commands.testAffected": "set gate.affected to your own command template (with {tests} or {files}), or \"full\"",
    "gate.angularIterationMax": "delete it: write your own gate.affected command template (with {tests} or {files})",
    "gate.cleanup": "delete it: REIN no longer runs a command after `rein done`",
    "gate.outsideWatch": "delete it: the checkouts watched are the repos the plan's `Repo:` fields name",
    "gate.evidence": _GONE,
    "gate.integrationReady": 'use gate.certifier: {"command": [...], "covers": [...]}',
    "gate.heavy": "use gate.alwaysRun (a command every gate runs) or gate.areas ({glob: command})",
    "gate.taskTest": "use gate.alwaysRun (a command every gate runs) or gate.areas ({glob: command})",
    "gate.cacheInputs": "delete it: there is no gate result cache, every gate runs its checks",
    "gate.execution.cache": "delete it: there is no gate result cache, every gate runs its checks",
    "gate.execution.runEvidence": "delete it: there is no run evidence",
    "ship.riskyPaths": "use review.riskyPaths (globs added to REIN's built-in risk classes)",
    "ship.launchProfile": "delete it: there is no lean launch profile",
    "ship.stallMinutes": "delete it: a worker with no sign of work is asked about 2 minutes after its brief, then every 10",
    "ship.lanesPerRepo": "delete it: one task per repo at a time; ship.maxConcurrentWorkers bounds the workers",
    "ship.hostMaxWorkers": "use ship.maxConcurrentWorkers",
    "ship.admissionWaitMinutes": "delete it: an engine queue timeout is a blocked check the owner answers",
    "ship.trustProbeSeconds": "delete it: REIN no longer probes a startup dialog",
    "ship.gateTimeoutSeconds": "delete it: the per-command budget is built in (900 s)",
    "ship.reviewDir": "delete it: review evidence is under .rein/review/<change>",
    "ship.models.escalate": "delete it: there is no escalation to a stronger model",
}

# (key, value) -> what to write instead; `*` stands for the project's own entry name in a FREE object.
REMOVED_VALUES = {
    ("gate.affected", "angular"): "write your own command template (with {tests} or {files}), or \"full\"",
    ("gate.affected.*", "angular"): "write your own command template (with {tests} or {files}), or \"full\"",
}


def _prefixes(path: str):
    parts = path.split(".")
    return {".".join(parts[:i]) for i in range(1, len(parts))}


CONTAINERS = frozenset(p for key in KEYS for p in _prefixes(key))


def children(path: str) -> tuple:
    """The names of the known entries directly under `path` (`ship.models` -> implement, audit, auditRisky)."""
    prefix = path + "."
    return tuple(key[len(prefix):] for key in KEYS if key.startswith(prefix) and "." not in key[len(prefix):])


def params(prefix: str) -> dict:
    """`{name: Param}` of the numeric and boolean settings directly under `prefix` (`ship`)."""
    return {key[len(prefix) + 1:]: spec for key, spec in KEYS.items()
            if isinstance(spec, Param) and key.startswith(prefix + ".") and "." not in key[len(prefix) + 1:]}


def _unknown(path: str) -> str:
    near = difflib.get_close_matches(path, list(KEYS) + list(REMOVED), n=1, cutoff=0.8)
    return "%s is not a known key%s" % (path, " (did you mean %s?)" % near[0] if near else "")


def _walk(node: dict, prefix: str, out: list) -> None:
    free = prefix[:-1] in KEYS and KEYS[prefix[:-1]] == FREE
    for key, value in node.items():
        if not isinstance(key, str) or key.startswith("$"):
            continue
        path = prefix + key
        if path in REMOVED:
            out.append("%s was removed: %s" % (path, REMOVED[path]))
        elif isinstance(value, str) and (path, value) in REMOVED_VALUES:
            out.append("%s: %r was removed: %s" % (path, value, REMOVED_VALUES[(path, value)]))
        elif free:
            text = REMOVED_VALUES.get((prefix + "*", value)) if isinstance(value, str) else None
            if text:
                out.append("%s: %r was removed: %s" % (path, value, text))
        elif path in KEYS:
            if isinstance(KEYS[path], Param):
                if KEYS[path].misfit(path, value):
                    out.append(KEYS[path].misfit(path, value))
            elif KEYS[path] == FREE and isinstance(value, dict):
                _walk(value, path + ".", out)  # only to refuse a removed value
        elif path in CONTAINERS:
            if isinstance(value, dict):
                _walk(value, path + ".", out)
        else:
            out.append(_unknown(path))


def errors(cfg) -> list:
    """The problems with the keys of a parsed flow.config.json, one line each; [] when every key is known."""
    out: list = []
    if isinstance(cfg, dict):
        _walk(cfg, "", out)
    return out


def problem(resolved) -> str:
    """The one-line refusal for a resolved config (its `configErrors`); "" when its keys are all fine."""
    found = (resolved or {}).get("configErrors")
    if not found:
        return ""
    where = os.path.join((resolved or {}).get("root") or ".", "flow.config.json")
    return "%s: %s -- fix it, then run again; nothing was done" % (where, "; ".join(found))
