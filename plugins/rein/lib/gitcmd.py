"""The one way the core asks git a question: `git -C <root> <args>`, never prompting, never raising.

`run` returns `(exit code, stdout)`; a git that cannot run at all is `(127, "")` (`b""` with `text=False`).
Callers that need the failure as an exception wrap it themselves."""

from __future__ import annotations

import os
import subprocess


PRIVATE_INDEX: dict = {}  # realpath(root) -> an index file git may refresh in place of root's own (read-only runs)


def run(root: str, *args: str, timeout: float = 120, text: bool = True, optional_locks: bool = True) -> tuple:
    command = ["git"] + ([] if optional_locks else ["--no-optional-locks"]) + ["-C", str(root), *args]
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    env.pop("GIT_INDEX_FILE", None)  # an index belongs to one repository, never to a submodule or a sibling
    private = PRIVATE_INDEX.get(os.path.realpath(str(root)))
    if private:
        env["GIT_INDEX_FILE"] = private
    try:
        proc = subprocess.run(command, capture_output=True, text=text, timeout=timeout, env=env)
    except (OSError, subprocess.SubprocessError):
        return 127, "" if text else b""
    return proc.returncode, proc.stdout


def out(root: str, *args: str, timeout: float = 120) -> bytes | None:
    """The bytes git printed, or None when it failed."""
    code, data = run(root, *args, timeout=timeout, text=False)
    return data if code == 0 else None
