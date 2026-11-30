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
_BLOCK = re.compile(r"^(task verification|\w+) \[([\w ]+)\] exit=", re.M)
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


def _block_kind(header, body: str) -> str:
    """code | infra | unclear | blocked | timeout: what one failed check says."""
    slot, outcome = header.group(1), header.group(2)
    if outcome != "failed":
        return "timeout" if outcome == "timeout" else "blocked"
    if "timed out after" in body and slot == "task verification":
        return "timeout"
    if slot in ("lint", "typecheck", "build") or not _INFRA.search(body):
        return "code"
    rest = "\n".join(line for line in body.splitlines() if not _INFRA.search(line))
    return "unclear" if _ERROR.search(rest) else "infra"


def _blocks(text: str) -> list:
    t = clean(text)
    heads = list(_BLOCK.finditer(t))
    ends = [h.start() for h in heads[1:]] + [len(t)]
    return [_block_kind(h, t[h.end():end]) for h, end in zip(heads, ends)]


def _policy(text: str) -> bool:
    return kind(text) in ("outside", "hook") or "Rein's guard rejected" in clean(text)


def is_blocked(text: str) -> bool:
    """No check proved the code red and at least one could not judge it (infrastructure, not run, or
    unclear): the owner is asked. A timeout alone stays red, as `rein gate` decides."""
    if _policy(text):
        return False
    found = _blocks(text)
    if not found:
        return kind(text) == "infra"
    return "code" not in found and any(k in found for k in ("infra", "unclear", "blocked"))


def is_code(text: str) -> bool:
    """A check that ran (a gate slot or the task's Verification) proved the code red."""
    return not _policy(text) and "code" in _blocks(text)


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
