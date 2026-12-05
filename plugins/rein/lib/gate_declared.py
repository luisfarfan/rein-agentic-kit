"""Verification a project declares in `gate.*`, beyond the slots it already has.

Two optional keys (and the shape of `gate.certifier`, which integration_ready reads), both inert when absent:

- `gate.alwaysRun`: commands (invariant tests) that run in every gate, whatever the change.
- `gate.areas`: `{path glob: command(s)}`. An area's commands run, and are required, when a changed
  file (base..tree) matches its glob; when the changed files are not known, every area is.

A malformed value is a configuration error, never an ignored key: `require` raises ConfigError, and
the callers turn it into a setup result (exit 126) that names the key. Pure: reads only what it is given.
"""

from __future__ import annotations

import integration_ready as _ready
import plan as _plan

KEYS = ("alwaysRun", "areas")


class ConfigError(ValueError):
    """`gate.alwaysRun` or `gate.areas` is malformed."""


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
    """`{"alwaysRun": [...], "areas": {glob: [...]}, "errors": [...]}` of a resolved config. Absent keys read as empty."""
    gate = (resolved or {}).get("gate")
    gate = gate if isinstance(gate, dict) else {}
    errors: list = []
    out = {"alwaysRun": [], "areas": {}, "errors": errors}
    errors.extend(_ready.certifier(resolved)["errors"])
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
    """`{glob: [changed files it names]}` for the areas that match, by the same glob rule as a plan's `Paths:`.
    `changed` None (not known) matches every area, with no files named."""
    if changed is None:
        return {glob: [] for glob in areas}
    matched = {}
    for glob in areas:
        files = [f for f in changed if _plan.glob_covers(glob, f)]
        if files:
            matched[glob] = files
    return matched
