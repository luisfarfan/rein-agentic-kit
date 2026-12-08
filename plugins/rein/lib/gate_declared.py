"""Verification a project declares in `gate.*`, beyond the slots it already has.

Three optional keys (and the shape of `gate.certifier`, which integration_ready reads), all inert when absent:

- `gate.testEvidence`: a regular expression the output of the project's test command matches when tests ran,
  for a runner REIN does not recognise. A first group, when it has one, is the number of tests and must be
  greater than zero.
- `gate.alwaysRun`: commands (invariant tests) that run in every gate, whatever the change.
- `gate.areas`: `{path glob: command(s)}`. An area's commands run, and are required, when a changed
  file (base..tree) matches its glob; when the changed files are not known, every area is.

A malformed value is a configuration error, never an ignored key: `require` raises ConfigError, and
the callers turn it into a setup result (exit 126) that names the key. Pure: reads only what it is given.
"""

from __future__ import annotations

import re

import integration_ready as _ready
import plan as _plan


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


def _evidence(value, errors: list):
    """`gate.testEvidence` compiled, or None with the reason in `errors`. A pattern that matches the empty
    string would accredit any output, so it is refused."""
    if not isinstance(value, str) or not value.strip():
        errors.append("gate.testEvidence must be a regular expression (a non-empty string), got %r" % (value,))
        return None
    try:
        pattern = re.compile(value, re.MULTILINE)
    except re.error as exc:
        errors.append("gate.testEvidence is not a regular expression: %s" % exc)
        return None
    if pattern.search(""):
        errors.append("gate.testEvidence matches empty output, so it would accredit anything")
        return None
    return pattern


def tests_evidenced(pattern, output: str) -> bool:
    """Whether `output` carries the project's declared evidence that tests ran: a match of `pattern`, with a
    first group (the number of tests), when the pattern has one, greater than zero."""
    for found in pattern.finditer(output or "") if pattern is not None else ():
        if not pattern.groups:
            return True
        digits = re.sub(r"\D", "", found.group(1) or "")
        if digits and int(digits) > 0:
            return True
    return False


def read(resolved: dict) -> dict:
    """`{"alwaysRun": [...], "areas": {glob: [...]}, "testEvidence": pattern or None, "errors": [...]}` of a
    resolved config. Absent keys read as empty."""
    gate = (resolved or {}).get("gate")
    gate = gate if isinstance(gate, dict) else {}
    errors: list = []
    out = {"alwaysRun": [], "areas": {}, "testEvidence": None, "errors": errors}
    errors.extend(_ready.certifier(resolved)["errors"])
    if "testEvidence" in gate:
        out["testEvidence"] = _evidence(gate["testEvidence"], errors)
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
