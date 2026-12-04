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


def candidate_commands(resolved: dict) -> list:
    """The normalized commands that are the repo's own full verification: `gate.fullVerify`,
    `commands.test` and `commands.build`. A template with a placeholder selects a subset: never one."""
    resolved = resolved or {}
    commands = resolved.get("commands") if isinstance(resolved.get("commands"), dict) else {}
    gate = resolved.get("gate") if isinstance(resolved.get("gate"), dict) else {}
    found = _commands_in(gate.get("fullVerify")) + _commands_in(commands.get("test")) \
        + _commands_in(commands.get("build"))
    out = []
    for command in found:
        if command and not any(p in command for p in PLACEHOLDERS) and command not in out:
            out.append(command)
    return out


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


# Builtins that change what the next part of an `&&` chain runs in (directory, environment, shell
# options). A chain holding one is never split: its candidate part would run elsewhere on its own.
_CONTEXT = {"cd", "pushd", "popd", "source", ".", "export", "unset", "set", "alias", "umask", "ulimit",
            "shopt", "declare", "typeset", "local", "readonly", "eval", "exec", "trap", "hash"}


def _sets_context(part: str) -> bool:
    words = part.split()
    if not words:
        return False
    if words[0] in _CONTEXT:
        return True
    # `NAME=value` with no command after it sets a shell variable for the rest of the chain.
    return all("=" in w and not w.startswith("=") and w.split("=", 1)[0].replace("_", "a").isalnum()
               for w in words)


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
    if any(_sets_context(p) for p in parts):
        return command, []  # kept whole: e.g. `cd pkg && pnpm test` is not the repo's `pnpm test`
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
    return " && ".join(targeted), deferred
