"""Which part of a task's Verification is the candidate's, not the task's.

A Verification such as `mise run verify` runs the repo's whole suite. Run after every task it
repeats the same work N times, and the repo gate and the integration's certification run it again.
`split` separates a command into what proves the task (`targeted`) and the commands that are the
candidate's (`deferred`: gate.fullVerify, commands.test, commands.build), which Ship runs once per
repo on the integrated candidate, or leaves to the certification. Pure: it reads only what it is given.
"""

from __future__ import annotations

PLACEHOLDERS = ("{target}", "{files}", "{tests}")


def normalize(command: str) -> str:
    return " ".join((command or "").split())


def _commands_in(value) -> list:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    return [normalize(v) for v in value if isinstance(v, str) and v.strip()]


def _concrete(commands: list) -> list:
    """`commands` without a placeholder template (it selects a subset: never candidate-level), deduplicated."""
    out = []
    for command in commands:
        if command and not any(p in command for p in PLACEHOLDERS) and command not in out:
            out.append(command)
    return out


def heavy_commands(resolved: dict) -> list:
    """The normalized commands the project declares heavy in `gate.heavy` (a string or a list of exact
    commands). Only an exact match counts: there is no heuristic about what looks heavy."""
    gate = (resolved or {}).get("gate")
    return _concrete(_commands_in(gate.get("heavy") if isinstance(gate, dict) else None))


def candidate_commands(resolved: dict) -> list:
    """The normalized commands that are the repo's own full verification: `gate.fullVerify`,
    `commands.test`, `commands.build` and the project's `gate.heavy`. A template with a placeholder
    selects a subset: never one."""
    resolved = resolved or {}
    commands = resolved.get("commands") if isinstance(resolved.get("commands"), dict) else {}
    gate = resolved.get("gate") if isinstance(resolved.get("gate"), dict) else {}
    found = _commands_in(gate.get("fullVerify")) + _commands_in(commands.get("test")) \
        + _commands_in(commands.get("build"))
    return _concrete(found + heavy_commands(resolved))


def _parts(command: str) -> list:
    """The pieces of `command` between top-level `&&`, or `[command]` when it holds any other shell
    control syntax outside quotes (it is then one unit) or an empty piece."""
    text = command or ""
    parts, start, i, quote = [], 0, 0, ""
    while i < len(text):
        ch = text[i]
        if quote == "'":
            if ch == "'":
                quote = ""
        elif quote == '"':
            if ch == "\\":
                i += 1
            elif ch == '"':
                quote = ""
            elif ch == "`" or text.startswith("$(", i):
                return [command]  # a substitution runs even inside double quotes
        elif ch == "\\":
            i += 1
        elif ch in "'\"":
            quote = ch
        elif text.startswith("&&", i):
            parts.append(text[start:i])
            i += 1
            start = i + 1
        elif ch in ";|&()`<>\n\r" or text.startswith("$(", i):
            return [command]
        i += 1
    if quote:
        return [command]  # unbalanced: not understood, so not split
    parts.append(text[start:])
    parts = [p.strip() for p in parts]
    return parts if len(parts) > 1 and all(parts) else [command]


import re

# A part of an `&&` chain that is a check on its own: a test runner, linter or type checker, or one of
# the repo's configured commands. A chain is split only when every part left to the task is one: any
# other part may set the context (`cd pkg`, `nvm use 18`, `source .venv/bin/activate`, `docker compose
# up`) its candidate command depends on, and then the chain is kept whole.
_CHECK = re.compile(
    r"^(?:(?:uv run|poetry run|pipenv run|hatch run|pdm run)\s+)?"
    r"(?:python3?(?:\s+-[BIu]+)*\s+-m\s+(?:pytest|unittest|mypy|ruff|pyright)\b"
    r"|pytest\b|mypy\b|ruff\b|pyright\b|flake8\b|pylint\b"
    r"|(?:npx|bunx|pnpm\s+exec|pnpm\s+dlx|yarn|pnpm|bun)\s+(?:vitest|jest|tsc|eslint|playwright\s+test|ng\s+test)\b"
    r"|(?:vitest|jest|tsc|eslint)\b"
    r"|go\s+(?:test|vet)\b|cargo\s+(?:test|clippy|check)\b"
    r"|(?:mise\s+run|make|just|task|npm\s+run|npm|pnpm\s+run|pnpm|yarn|bun\s+run)\s+"
    r"(?:test|lint|typecheck|type-check|check|verify)[\w:.\-]*\b)")
_ASSIGN = re.compile(r"^(?:[A-Za-z_][A-Za-z0-9_]*=\S*\s+)+")


def _configured_prefixes(resolved: dict) -> list:
    """The literal start of each configured command (before any placeholder)."""
    out = []
    commands = resolved.get("commands") if isinstance(resolved.get("commands"), dict) else {}
    gate = resolved.get("gate") if isinstance(resolved.get("gate"), dict) else {}
    values = list(commands.values()) + [gate.get("affected")]
    for value in values:
        for command in _commands_in(value):
            head = normalize(command.split("{", 1)[0])
            if len(head.split()) >= 2:  # `mise run test:one`, not a bare `mise`
                out.append(head)
    return out


def _is_check(part: str, resolved: dict) -> bool:
    text = _ASSIGN.sub("", normalize(part))  # `CI=1 pytest x`: the assignment is the command's own
    if not text:
        return False
    if _CHECK.match(text):
        return True
    return any(text == p or text.startswith(p + " ") for p in _configured_prefixes(resolved or {}))


def split(command: str, resolved: dict) -> tuple:
    """`(targeted, deferred)`: the parts of `command` that are not candidate-level, re-joined with
    ` && ` ("" when none is left), and the candidate-level ones (deduplicated, in order)."""
    candidates = set(candidate_commands(resolved))
    command = (command or "").strip()
    if not command:
        return "", []
    if normalize(command) in candidates:
        return "", [command]
    parts = _parts(command)
    if len(parts) == 1:
        return ("", [command]) if normalize(parts[0]) in candidates else (command, [])
    targeted, deferred, i = [], [], 0
    while i < len(parts):
        for j in range(len(parts), i, -1):  # the longest run of parts that is one candidate
            run = " && ".join(parts[i:j])
            if normalize(run) in candidates:
                if normalize(run) not in [normalize(d) for d in deferred]:
                    deferred.append(run)
                i = j
                break
        else:
            targeted.append(parts[i])
            i += 1
    if deferred and not all(_is_check(p, resolved) for p in targeted):
        return command, []  # kept whole: e.g. `cd pkg && pnpm test` is not the repo's `pnpm test`
    return " && ".join(targeted), deferred
