"""What a red task's failure says before Rein spends another worker on it. Pure: no I/O.

Measured on 53 real `rein ship` runs (docs/research/2026-10-26-arquitectura): a fresh worker met
exactly the failure its predecessor had met 26 times in a row -- mostly the guard's "wrote outside
its worktree" about a commit in another checkout, which no new worker can undo -- and one task took
18 dispatches. The failure text a retry was given carried ANSI colour codes in 74% of test failures.

`clean` is the text a worker or the owner reads; `signature` is what two failures are compared by
(the same failure, whatever the run-specific ids, shas, timings and temp paths in it); `hint` is
the one line that tells the owner what a fresh worker cannot do about it.
"""

from __future__ import annotations

import hashlib
import re

_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-_]")
# What changes between two runs of the same failure and says nothing about it.
_VOLATILE = [
    (re.compile(r"(?:/private)?/var/folders/\S+|/tmp/\S+"), "<tmp>"),
    (re.compile(r"\b(?:ctx|task|run|msg|delivery|term|gate)_[0-9a-f-]{6,}\b"), "<id>"),
    (re.compile(r"\b[0-9a-f]{7,40}\b"), "<sha>"),
    (re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?Z?\b"), "<time>"),
    (re.compile(r"\b\d+(?:\.\d+)?\s*(?:ms|s|sec|seconds|min)\b"), "<dur>"),
    (re.compile(r"\(\d+:\d{2}:\d{2}\)"), "<dur>"),
]


def clean(text: str) -> str:
    """`text` without terminal escape sequences or carriage-return redraws."""
    out = _ANSI.sub("", text or "")
    # A progress line redrawn with \r keeps only what it last showed.
    return "\n".join(line.rsplit("\r", 1)[-1] for line in out.split("\n"))


def normalize(text: str) -> str:
    out = clean(text)
    for rx, token in _VOLATILE:
        out = rx.sub(token, out)
    return "\n".join(" ".join(line.split()) for line in out.splitlines() if line.strip())


def signature(text: str) -> str:
    """Equal for two failures that only differ in ids, shas, timings or temp paths; "" for none."""
    norm = normalize(text)
    return hashlib.sha1(norm.encode("utf-8")).hexdigest()[:16] if norm else ""


# What the environment said, not the code: a dropped or refused connection, a busy port, no Docker.
_INFRA = re.compile(r"rejected SSL upgrade|ConnectionRefusedError|Connection refused|connection reset|"
                    r"connection was closed in the middle|too many clients|could not connect to server|"
                    r"Cannot connect to the Docker daemon|address already in use|ECONNREFUSED|ETIMEDOUT")
# A pytest summary line: `FAILED tests/x.py::test_y - AssertionError` or `ERROR tests/x.py`.
_FAILED_TEST = re.compile(r"^(?:FAILED|ERROR) (\S+)", re.M)
# What is left of an infrastructure failure once its own lines are set aside, if it may be the code.
_ERROR = re.compile(r"\b[A-Z]\w*(?:Error|Exception)\b|^E\s+assert\b", re.M)
_RED_SLOT = re.compile(r"^(\w+) \[failed\]", re.M)


def kind(text: str) -> str:
    """outside | hook | infra | test | other: which part of Rein said no."""
    t = clean(text)
    if "wrote outside its worktree" in t:
        return "outside"
    if "pre-commit hook only after the hook rewrites" in t or "commit-msg hook" in t:
        return "hook"
    if _INFRA.search(t):
        return "infra"
    if re.search(r"^(?:test|testIntegration|lint|typecheck|build) \[", t, re.M):
        return "test"
    return "other"


def failing_tests(text: str) -> list:
    """The test ids a pytest summary names as failed or errored, sorted; [] when it names none."""
    return sorted(set(_FAILED_TEST.findall(clean(text))))


def red_slots(text: str) -> set:
    """The gate slots a gate report names as failed: `lint [failed] exit=1 $ ...` -> {"lint"}."""
    return set(_RED_SLOT.findall(clean(text)))


def check_kind(slot: str, outcome: str, error_lines, output_head=()) -> str:
    """code | infra | unclear | blocked | timeout | unproven: what one red check says.

    Every argument comes from that check's structured result, so its output can only show an
    environment failure inside it, never stand for another check. An environment failure that
    only the first lines show may be startup noise: unclear, so the owner is asked."""
    if outcome != "failed":
        return {"timeout": "timeout", "not_invocable": "blocked", "inconclusive": "blocked"}.get(outcome, "unproven")
    errors, head = (clean("\n".join(str(x) for x in lines or ())) for lines in (error_lines, output_head))
    body = errors if errors.strip() else head
    if slot in ("lint", "typecheck", "build"):
        return "code"
    if not _INFRA.search(body):
        return "unclear" if _INFRA.search(head) else "code"
    rest = "\n".join(line for line in body.splitlines() if not _INFRA.search(line))
    return "unclear" if _ERROR.search(rest) else "infra"


def is_blocked(reason: str, checks=None) -> bool:
    """No check proved the code red and at least one could not judge it: the owner is asked.

    `checks` are the `check_kind`s of the verdict, plus "policy" when the guard rejected the
    change. Only a verdict with no structured result at all (None: a crash, an unreadable report)
    is judged by its text. A Verification that timed out or proved nothing stays red; a gate slot
    that timed out is a setup problem (exit 126), which asks the owner anyway."""
    if checks is None:
        return kind(reason) == "infra" and "Rein's guard rejected" not in clean(reason)
    return not {"policy", "code"} & set(checks) and bool({"infra", "unclear", "blocked"} & set(checks))


def is_code(checks=None) -> bool:
    """A structured result proved the code red, and the guard did not reject the change."""
    checks = checks or ()
    return "code" in checks and "policy" not in checks


def hint(text: str) -> str:
    """What the owner can do that a fresh worker cannot, for the kind of `text`."""
    k = kind(text)
    if k == "outside":
        return ("A new worker cannot undo a change in another checkout. If it is your own or another "
                "session's work, `rein accept-outside --path <abs path>` or `--commit <sha>` records that, "
                "then retry; if a worker wrote it, revert it there yourself, then retry.")
    if k == "hook":
        return ("The repo's own git hook rewrites files on commit; check that hook, or let the next worker "
                "amend its commit with the hook's fix (retry).")
    if k == "infra":
        return "The environment failed (a connection, a port, Docker), not the change: fix it, then retry."
    if k == "test":
        return "Two workers in a row could not make this check pass the same way; look at the failure before retrying."
    return "Look at the failure before retrying."
