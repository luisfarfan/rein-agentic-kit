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
import itertools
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


# What the environment said, not the code: a dropped or refused connection, a busy port, no Docker,
# no name resolution, a full disk.
_INFRA = re.compile(r"rejected SSL upgrade|ConnectionRefusedError|Connection refused|[Cc]onnection reset|"
                    r"connection was closed in the middle|too many clients|could not connect to server|"
                    r"Cannot connect to the Docker daemon|address already in use|"
                    r"\b(?:ECONNREFUSED|ECONNRESET|ETIMEDOUT|ENOTFOUND|EAI_AGAIN|ENOSPC|EMFILE|EADDRINUSE)\b|"
                    r"name resolution|Could not resolve host|TLS handshake timeout|i/o timeout|"
                    r"No space left on device|Too many open files|Read-only file system|no such host|"
                    r"nodename nor servname|Can't reach database server|DockerException|docker daemon|"
                    r"certificate verify failed|SSLCertVerificationError|NoCredentialsError|"
                    r"Unable to locate credentials|fetch failed|HTTP\w*Error:? 50[234]")
# The check did not finish judging: out of memory (the host's or the code's fault, nobody can say).
_STARVED = re.compile(r"heap out of memory|Cannot allocate memory|\bENOMEM\b|\bMemoryError\b")
_KILLED = (127, 134, 137, 139, 143)  # the tool is missing, or a signal ended it (negative codes too)
INFRA_LINES = 3
# A pytest summary line: `FAILED tests/x.py::test_y - AssertionError` or `ERROR tests/x.py`.
_FAILED_TEST = re.compile(r"^(?:FAILED|ERROR) ((?!\()\S+)", re.M)  # never unittest's `FAILED (failures=1)`
# One failing test as its runner names it: never a count, a package or a whole file, which two
# different failures share. Matches stay on one line.
_NAMED_TEST = re.compile(r"^(?:FAILED|ERROR)[ \t]+(\S+::\S+)|^(?:FAIL|ERROR):[ \t]+(\S+[ \t]+\([^)\s]+\))|"
                         r"^[ \t]*--- FAIL:[ \t]+(\S+)|"
                         r"^[ \t]*(?:FAIL|[\u00d7\u2717\u2715\u25cf])[ \t]+(\S.*(?: > | \u203a )\S.*?)"
                         r"(?:[ \t]+\(?[\d.]+ ?m?s\)?)?[ \t]*$", re.M)
# Positive evidence that the code is wrong, and nothing else is: an unmet expectation as a runner
# prints it, or an exception only a mistake in code raises. Any other exception may be the setup's.
_DEFECT = re.compile(
    r"\b(?:AssertionError|TypeError|AttributeError|NameError|UnboundLocalError|IndexError|ZeroDivisionError|"
    r"SyntaxError|IndentationError|ReferenceError|RangeError|NullPointerException|ClassCastException|"
    r"ComparisonFailure)\b|^(?:E\s+)?assert\b|^\s*[-+]?\s*(?:Expected|Received)\b[^:\n]{0,60}:|"
    r"^\s*[-+] (?:Expected|Received)\s*$|\bgot\b.*\bwant\b|\bwant\b.*\bgot\b|\bexpected:? ?<.*but was|"
    r"\bassertion\b.{0,200}\bfailed\b", re.M)
# What else is left of an infrastructure failure once its own lines are set aside.
_ERROR = re.compile(r"\b[A-Z]\w*(?:Error|Exception)\b|^E\s+assert\b", re.M)
STATIC = ("lint", "typecheck", "build")  # only a diagnostic about a source line proves these red
_EXT = (r"\.(?:py|[cm]?[jt]sx?|vue|svelte|go|rs|java|kts?|rb|php|cc?|cpp|h|hpp|cs|swift|scala|html?|s?css|json|"
        r"ya?ml|toml|sql|sh)")
# `file:line[:col]: message`, `file(line,col): message`, rustc's and ruff's `--> file:line:col`, an
# eslint item. A location with no message is a stack frame or a runtime's crash header.
_DIAGNOSTIC = re.compile(r"^\s*\S+%s(?::\d+(?::\d+)?:?\s+(?:-\s+)?\S|:\d+(?::\d+)?:\S|\(\d+,\d+\):\s*\S)|"
                         r"^\s*-->\s+\S+%s:\d+:\d+|^\s+\d+:\d+\s+error\b" % (_EXT, _EXT))
# Located, but about fetching or installing a dependency, someone else's code, or a warning: no proof.
_NO_PROOF = re.compile(r"node_modules|\b[Ww]arn|dial tcp|no such host|proxyconnect|Get \"https?:|i/o timeout|"
                       r"TLS handshake|Cannot find (?:module|package) ['\"][^./]|Cannot find implementation|"
                       r"no required module provides|ERR_MODULE_NOT_FOUND|ModuleNotFoundError")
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


def failing_names(text: str) -> set:
    """The failing tests any known runner names: to compare two failures, never to run them."""
    names = {next(g for g in m if g) for m in _NAMED_TEST.findall(clean(text))}
    return {n for n in names if not any(o.startswith(n + "/") for o in names)}  # Go names a subtest's parents too


def defect_ids(slot: str, error_lines, output_head=()) -> list:
    """What one check that proved the code red is recognised by next time: the tests it names, and
    its own failure. Never read from another check's output."""
    errors, head = ("\n".join(str(x) for x in lines or ()) for lines in (error_lines, output_head))
    body = errors if errors.strip() else head
    return sorted("%s %s" % (slot, name) for name in failing_names(body)) + ["%s =%s" % (slot, signature(body))]


def infra_lines(text: str) -> list:
    """The first lines of a WHOLE capture that show an environment failure: an excerpt may leave them out."""
    found = (line.strip()[:200] for line in clean(text or "").splitlines()
             if _INFRA.search(line) or _STARVED.search(line))
    return list(itertools.islice(found, INFRA_LINES))


def check_kind(slot: str, outcome: str, error_lines, output_head=(), infra_seen=(), exit_code=None) -> str:
    """code | infra | unclear | blocked | timeout | unproven | unreadable: what one red check says.

    Every argument comes from that check's structured result, so its output can only show an
    environment failure inside it, never stand for another check. `infra_seen` is `infra_lines` of its
    whole output. `code` needs positive evidence, in any slot; `unproven` is a red check whose cause
    nobody can read (a worker may look at it, but it proves no defect). An environment failure beside
    other errors or outside the failure's own lines, a killed check and one that says nothing are
    `unclear`: only the owner can tell."""
    if outcome != "failed":
        return {"timeout": "timeout", "not_invocable": "blocked", "inconclusive": "blocked",
                "proves_nothing": "unproven"}.get(outcome, "unreadable")
    errors, head, seen = (clean("\n".join(str(x) for x in lines or ()))
                          for lines in (error_lines, output_head, infra_seen))
    body = errors if errors.strip() else head
    if not body.strip() or isinstance(exit_code, int) and (exit_code < 0 or exit_code in _KILLED):
        return "unclear"
    lines = body.splitlines()
    proof = [x for x in lines if slot in STATIC and _DIAGNOSTIC.search(x) and not _NO_PROOF.search(x)]
    # A diagnostic may quote anything ('"ECONNREFUSED"'): only the other lines show the environment.
    others = [x for x in lines if x not in proof]
    if any(_STARVED.search(x) for x in others):
        return "unclear"
    if not any(_INFRA.search(x) for x in others):
        if proof:
            return "code"  # no connection or disk failure elsewhere makes a compiler name a wrong line
        if _INFRA.search(head) or seen.strip():
            return "unclear"
        return "code" if slot not in STATIC and _DEFECT.search(body) else "unproven"
    rest = "\n".join(x for x in others if not _INFRA.search(x))
    return "unclear" if proof or _ERROR.search(rest) or _DEFECT.search(rest) else "infra"


NO_VERDICT = ("infra", "unclear", "blocked", "unreadable")


def is_blocked(reason: str, checks=None) -> bool:
    """No check proved the code red and at least one could not judge it: no worker is started.

    `checks` are the `check_kind`s of the verdict, plus "policy" when the guard rejected the
    change. None (a verdict saved or built without them) is judged by its text. A Verification that
    timed out or proved nothing stays red; a gate slot that timed out is a setup problem (exit 126),
    which asks the owner anyway."""
    if checks is None:
        return kind(reason) == "infra" and "Rein's guard rejected" not in clean(reason)
    return not {"policy", "code"} & set(checks) and bool(set(NO_VERDICT) & set(checks))


def is_infra(checks=None) -> bool:
    """Every red check failed on the environment alone: running them again is all there is to do."""
    return bool(checks) and set(checks) == {"infra"}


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
