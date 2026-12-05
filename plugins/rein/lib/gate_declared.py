"""Verification a project declares in `gate.*`, beyond the slots it already has.

Three optional keys (and a validated fourth, `gate.heavy`), all inert when absent (a project without them behaves exactly as before):

- `gate.alwaysRun`: commands (invariant tests) that run in every gate, whatever the change.
- `gate.areas`: `{path glob: command(s)}`. A task-tier gate runs an area's commands when a changed
  file (base..head) matches its glob. No match, nothing extra.
- `gate.taskTest`: `affected` | `full` | `deferred`, how the task tier treats the project-wide test
  command (see gate_run.plan). `full` is today's behaviour.

A malformed value is a configuration error, never an ignored key: `require` raises ConfigError, and
the callers turn it into a setup result (exit 126) that names the key. Pure: reads only what it is given.
"""

from __future__ import annotations

import plan as _plan

TASK_TEST_MODES = ("affected", "full", "deferred")
KEYS = ("alwaysRun", "areas", "taskTest")


class ConfigError(ValueError):
    """`gate.alwaysRun`, `gate.areas` or `gate.taskTest` is malformed."""


def _commands(value, key: str, errors: list) -> list:
    """The commands of `value` (one string or a list of strings), each stripped; a malformed entry is
    recorded in `errors` and skipped."""
    items = [value] if isinstance(value, str) else value
    if not isinstance(items, list):
        errors.append("%s must be a command or a list of commands, got %s" % (key, type(value).__name__))
        return []
    out = []
    for i, item in enumerate(items):
        if not isinstance(item, str) or not item.strip():
            errors.append("%s[%d] must be a non-empty command string, got %r" % (key, i, item))
        else:
            out.append(item.strip())
    return out


def read(resolved: dict) -> dict:
    """`{"alwaysRun": [...], "areas": {glob: [...]}, "taskTest": "", "errors": [...], "declared": bool}`
    of a resolved config. Absent keys read as empty; `declared` is whether any of the three is present."""
    gate = (resolved or {}).get("gate")
    gate = gate if isinstance(gate, dict) else {}
    errors: list = []
    out = {"alwaysRun": [], "areas": {}, "taskTest": "", "errors": errors,
           "declared": any(k in gate for k in KEYS)}
    if "alwaysRun" in gate:
        out["alwaysRun"] = _commands(gate["alwaysRun"], "gate.alwaysRun", errors)
    if "areas" in gate:
        areas = gate["areas"]
        if not isinstance(areas, dict):
            errors.append("gate.areas must be an object {path glob: command(s)}, got %s" % type(areas).__name__)
        else:
            for glob, value in areas.items():
                if not isinstance(glob, str) or not glob.strip():
                    errors.append("gate.areas has an empty path glob")
                    continue
                found = _commands(value, "gate.areas[%s]" % glob, errors)
                if found:
                    out["areas"][glob.strip()] = found
                elif not any(e.startswith("gate.areas[%s]" % glob) for e in errors):
                    errors.append("gate.areas[%s] declares no command" % glob)
    if "heavy" in gate:
        # A key `gate_declared` validates but does not count as "declared": verification_scope reads it,
        # and a malformed value used to be dropped silently.
        _commands(gate["heavy"], "gate.heavy", errors)
    if "taskTest" in gate:
        mode = gate["taskTest"]
        if mode in TASK_TEST_MODES:
            out["taskTest"] = mode
        else:
            errors.append("gate.taskTest must be one of %s, got %r" % (", ".join(TASK_TEST_MODES), mode))
    return out


def errors(resolved: dict) -> list:
    return read(resolved)["errors"]


def require(resolved: dict) -> dict:
    """`read`, or ConfigError naming every malformed key."""
    declared = read(resolved)
    if declared["errors"]:
        raise ConfigError("invalid gate configuration: " + "; ".join(declared["errors"]))
    return declared


def match_areas(areas: dict, changed) -> dict:
    """`{glob: [changed files it names]}` for the areas that match, by the same glob rule as a plan's `Paths:`."""
    matched = {}
    for glob in areas:
        files = [f for f in changed or () if _plan.glob_covers(glob, f)]
        if files:
            matched[glob] = files
    return matched


def certifier(resolved: dict) -> tuple:
    """`(who, key)` that owns what a task gate defers: the declared integration handoff
    (`gate.integrationReady`, recorded as `certificationOwns`) or else the repo's full gate, which runs it once
    before the audit (`verificationDeferred`): the two representations a gate-log entry already has."""
    gate = (resolved or {}).get("gate")
    if isinstance(gate, dict) and gate.get("integrationReady"):
        return "gate.integrationReady", "certificationOwns"
    return "the full gate", "verificationDeferred"
