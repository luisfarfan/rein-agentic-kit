#!/usr/bin/env python3
"""Verify that resolved commands actually run -- D2 made concrete.

`detect.resolve()` produces an INFERENCE: "this project probably runs `pytest
-q`". Nobody has actually run it. This module is the thing that runs it, once,
and reports the truth -- never repairing, never installing, never fixing
anything itself (D2). Verification happens where it is cheap (D3): here, at
`rein verify`, before an implementer or reviewer is ever paid for work that
was always going to hit a broken gate.

QUALIFIED, not absolute, on writes: THIS module never writes to the repo --
`run_one` only executes and captures output, `verify_commands` only reports.
But the resolved commands it runs are the PROJECT'S OWN real `test`/`lint`/
`typecheck` (etc.), and those routinely write whatever they normally write --
`.pytest_cache`, `__pycache__`, coverage output, tsc build info, node caches.
`rein verify` on a project's main checkout can leave it dirtier than it found
it; that is a property of the commands being verified, not a promise this
module breaks.

The one distinction the whole task exists to preserve: a command that could
not be INVOKED at all (missing binary, a typo, a shell that cannot resolve
it -- a SETUP problem) is not the same thing as a command that ran and
reported failure (a CODE problem, and the ordinary state of a repo mid
change). Conflating the two sends whoever reads the report chasing the wrong
kind of fix. POSIX gives this distinction for free: a shell that cannot find
or exec a command exits 126 (found, not executable) or 127 (not found) --
codes no well-behaved test runner uses for its own failures -- so those two
exit codes are read as "not invocable" and everything else that actually ran
is read on its own merits.

A command can also neither pass nor fail: it can run out the clock. A timeout
is reported as `outcome: "timeout"`, its own third thing -- not a failure
(the command never got to report one) and not a pass.

LIMITATION: the exit-code heuristic only catches a missing OUTER binary --
the shell itself failing to exec `command`. It is blind to a wrapper runner
(`poetry run`, `uv run`, `npm run`) that invokes CLEANLY and then exits with
an ordinary non-zero code (1, 2 -- not 126/127) because the thing it was
asked to run is missing from ITS world: `poetry run pytest` with pytest
absent from the venv, `uv run pytest` with nothing to run, `npm run test`
with no "test" script. Each of these is a SETUP problem read as `failed` (a
CODE problem) by exit code alone -- precisely the misdirection this module
exists to remove, for precisely the wrapper-runner commands `detect` prefers.
`_setup_failure_signal()` is a second, narrower signal that greps the first
lines of output for a short list of well-known wrapper phrasings ("command
not found", "missing script:", "failed to spawn", ...) before a non-126/127
non-zero exit is accepted as a genuine CODE failure. It is deliberately
narrow -- catching known wrapper wording, not second-guessing every
non-zero exit -- so it stays a signal, not a new source of misdiagnosis.
"""

from __future__ import annotations

import contextlib
import glob
import hashlib
import json
import math
import os
import re
import shlex
import signal
import subprocess
import tempfile
import time
from pathlib import Path

import gate_execution as _execution
import plan as _plan

DEFAULT_TIMEOUT = 120.0

# POSIX shell convention, not a guess: 126 = command found but not executable,
# 127 = command not found. No test runner in ordinary use exits with either on
# its OWN behalf, which is what makes them safe to read as "the shell could
# not invoke this at all" rather than "the command ran and failed".
NOT_INVOCABLE_EXIT_CODES = (126, 127)

# A second, narrower signal (module docstring's LIMITATION section) for a
# wrapper runner that exits cleanly-but-nonzero because the thing IT was
# asked to run is missing -- not the exit code the shell uses for "I could
# not exec this at all". Matched against the command's own first lines of
# output, case-insensitively.
_SETUP_FAILURE_PATTERNS = (
    ("failed to spawn", re.compile(r"failed to spawn", re.IGNORECASE)),  # `uv run <missing>`
    ("command not found", re.compile(r"\bcommand not found\b", re.IGNORECASE)),  # `poetry run <missing>`
    ("missing script", re.compile(r"missing script", re.IGNORECASE)),  # `npm run <missing-script>`
    ("script not found", re.compile(r'command ".*?" not found', re.IGNORECASE)),  # `yarn <missing-script>`
)


def _setup_failure_signal(text: str) -> str:
    """Name of the matched wrapper-runner phrasing, or "" when none matched."""
    for name, pattern in _SETUP_FAILURE_PATTERNS:
        if pattern.search(text):
            return name
    return ""


OUTCOME_OK = "ok"
OUTCOME_FAILED = "failed"
OUTCOME_NOT_INVOCABLE = "not_invocable"
OUTCOME_TIMEOUT = "timeout"
OUTCOME_SKIPPED = "skipped"
# `testOne`'s cheap `{target}` is a real, existing file, but it is a synthetic
# `.tmp` path no runner's own test suite owns -- most runners report "found
# nothing to run" for it (pytest: "not found: <path>"; jest/vitest: "no test
# files found"), which is a fact about the SYNTHETIC target, not about
# whether the operator's configured testOne command works. Reporting that as
# `failed` (a CODE problem) is the exact misdirection this module exists to
# remove, so it gets its own outcome instead.
OUTCOME_INCONCLUSIVE = "inconclusive"

OUTPUT_HEAD_LINES = 20

ERROR_LINES_CAP = 40
_CONTEXT = 2
_LINE_MAX = 400  # one pathological line must not flood the summary
_ERROR_RE = re.compile(r"error|fail|\u2717|\u00d7|AssertionError", re.IGNORECASE)


def error_lines(text: str, cap: int = ERROR_LINES_CAP) -> list:
    """Lines matching error/FAIL/marks with two lines of context each, at most `cap`.

    Tolerates anything: not a string, megabytes of output, replacement characters."""
    if not isinstance(text, str) or not text:
        return []
    lines = text.splitlines()
    chosen = set()
    for i, line in enumerate(lines):
        if _ERROR_RE.search(line):
            chosen.update(range(max(0, i - _CONTEXT), min(len(lines), i + _CONTEXT + 1)))
            if len(chosen) >= cap:
                break
    return [lines[i][:_LINE_MAX] for i in sorted(chosen)[:cap]]

# Matched against `testOne`'s output ONLY when it ran against the synthetic
# `_cheap_target()` and exited non-zero: known "found nothing to run" phrasing
# from mainstream test runners, distinct from `_SETUP_FAILURE_PATTERNS`
# (which says the RUNNER itself is missing, not that it ran and found nothing).
_NO_REAL_TARGET_PATTERNS = (
    re.compile(r"no tests? (?:ran|found|collected)", re.IGNORECASE),  # jest/vitest "no tests found"
    re.compile(r"no test files found", re.IGNORECASE),  # vitest
    re.compile(r"collected 0 items", re.IGNORECASE),  # pytest, with a valid-looking but empty file
    re.compile(r"not found: ", re.IGNORECASE),  # pytest usage error naming the bogus path
)


def _looks_like_synthetic_target_noise(text: str) -> bool:
    return any(p.search(text) for p in _NO_REAL_TARGET_PATTERNS)


# Zero-test outcomes of runners whose exit code stays 0. Read over the WHOLE output (cargo prints
# `running 0 tests` after pages of `Compiling` lines), and only through line-anchored runner
# summaries, which a test's own name or output cannot imitate by accident.
_CARGO_RUNNING = re.compile(r"^running (\d+) tests?\s*$", re.MULTILINE)
_CARGO_RESULT = re.compile(r"^test result: \w+\. (\d+) passed; (\d+) failed;", re.MULTILINE)
_GO_PACKAGE = re.compile(r"^(?:ok|FAIL|\?)[ \t]+\S+[ \t]+.*$", re.MULTILINE)
_GO_NOTHING = ("[no test files]", "[no tests to run]")
_GO_FILTER_WARNING = "testing: warning: no tests to run"


def _zero_runner(output) -> str:
    """"cargo" or "go" when `output` is that runner's own zero-test summary, else ""."""
    if not isinstance(output, str) or not output:
        return ""
    results = _CARGO_RESULT.findall(output)
    if results:
        return "cargo" if all(int(passed) + int(failed) == 0 for passed, failed in results) else ""
    running = _CARGO_RUNNING.findall(output)
    if running:
        return "cargo" if all(int(n) == 0 for n in running) else ""
    packages = _GO_PACKAGE.findall(output)
    if packages:
        return "go" if all(any(marker in line for marker in _GO_NOTHING) for line in packages) else ""
    return "go" if _GO_FILTER_WARNING in output and "--- " not in output else ""


def selected_no_tests(output) -> bool:
    """Whether a run that exited 0 selected no test at all, by what cargo (libtest) or go prints.

    cargo: every `test result:` line (one per test binary and doctest run) counts no passed or failed
    test (`0 passed; 0 failed`, a filter that matched nothing or only `#[ignore]`d tests); without a
    result line, every `running N tests`. go: every package line is `[no test files]` or
    `[no tests to run]` (a `-run` filter that matched nothing). Anything else, an unknown runner
    included, is not judged here. Chained commands (`pytest && cargo test`) are judged by the cargo
    summary lines alone."""
    return bool(_zero_runner(output))


# The summary lines of jest, vitest and pytest for a run that selected nothing. Anchored to the start of a
# line: a warning that merely says "not found" or "no tests found for module x" is not one. (`verify --plan`
# keeps reading `_NO_REAL_TARGET_PATTERNS`, which is looser on purpose: it only looks at a synthetic target.)
_SUMMARY_ZERO = (
    re.compile(r"^\s*=*\s*collected 0 items\b", re.IGNORECASE | re.MULTILINE),     # pytest
    re.compile(r"^\s*=+\s*no tests ran\b", re.IGNORECASE | re.MULTILINE),          # pytest, the closing banner
    re.compile(r"^\s*No tests found, exiting with code\b", re.MULTILINE),           # jest
    re.compile(r"^\s*No test files found\b", re.MULTILINE),                        # vitest
)


def zero_test_runner(output, head=()) -> str:
    """Which signal says a run that exited 0 ran no test: "cargo" or "go" (line-anchored summaries over the
    whole output), "other" (the summary lines of jest, vitest and pytest in the first lines), or ""."""
    runner = _zero_runner(output)
    if runner:
        return runner
    text = "\n".join(head or ())
    return "other" if any(p.search(text) for p in _SUMMARY_ZERO) else ""


# `serve` is a long-running dev server, not a run-to-completion command --
# running it here would just burn the whole timeout every time. `rein
# serve-probe` already verifies it (TCP-ready polling), so `verify` reports it
# as skipped rather than pretending a hang is a timeout.
_NOT_RUN_TO_COMPLETION = ("serve",)

STATE_DIR = os.path.expanduser("~/.claude/rein/verify")


class CommandResult:
    """Outcome of actually invoking one resolved command.

    Carries both the CONFIGURED command (what `detect.resolve()` produced --
    still has `{target}` literal for `testOne`) and the EXECUTED one (what
    actually ran, after substitution). `doctor` compares the persisted
    `configuredCommand` against the currently-resolved command to decide
    whether a report is still current -- comparing against the executed
    command would never match for `testOne`, whose target is a fresh temp
    path every run, and would report every `testOne` verification as stale
    forever.
    """

    def __init__(
        self,
        slot: str,
        command: str,
        invocable: bool,
        outcome: str,
        exit_code: int | None,
        output_head: list[str],
        elapsed_ms: int,
        error: str = "",
        executed_command: str | None = None,
        output: str = "",
        execution: dict | None = None,
    ):
        self.slot = slot
        self.command = command
        self.executed_command = command if executed_command is None else executed_command
        self.invocable = invocable
        self.outcome = outcome
        self.exit_code = exit_code
        self.output_head = output_head
        self.elapsed_ms = elapsed_ms
        self.error = error
        # The whole decoded capture; `output_head` is its first lines. Kept off
        # `to_dict` so persisted reports do not grow. For callers that read errors.
        self.output = output
        self.execution = execution or {}

    def to_dict(self) -> dict:
        return {
            "slot": self.slot,
            "command": self.command,
            "executedCommand": self.executed_command,
            "invocable": self.invocable,
            "outcome": self.outcome,
            "exitCode": self.exit_code,
            "outputHead": self.output_head,
            "elapsedMs": self.elapsed_ms,
            "error": self.error,
            **self.execution,
        }


FAILURE_LINES_CAP = 60      # non-blank lines `failure_lines` keeps from one capture
FAILURE_CHARS_CAP = 5000    # and characters: under ship's 6000-char failure cap, with room for a header

_STRONG_RE = re.compile(
    r"\bFAIL(?:ED|URES?)?\b|\bERROR\b|\w*Error:|AssertionError|\u2717|\u00d7"
    r"|^=+ .*\b(?:failed|FAILURES)\b"
    r"|^E\s"                                           # pytest: the explained assertion
    r"|^>\s"                                           # pytest: the failing source line
    r"|^\s*[-+]?\s*(?:Expected|Received)\b"            # jest/vitest diff header
    r"|[\w./\\-]+\.\w+(?::\d+){1,2}\b|\.\w+\(\d+,\d+\)"  # file:line[:col], tsc file(l,c)
    r"|\b\d+ (?:failed|errors?)\b|\bTests?\b.*\bfailed\b"  # runner summaries
    r"|^\s+\d+:\d+\s+error\b"                          # eslint stylish: under its file's line
)
# Opens an assertion block whose explanation (diff, location, code frame) follows it.
_BLOCK_RE = re.compile(r"^\s*FAIL\b|AssertionError|^\s*\w*Error:|^_{3,} .* _{3,}$")
_BLOCK_AFTER = 12
# A passing test is never failure evidence, whatever its name says. Anchored to where runners
# print the verdict, so a failure message that merely ends in "ok" or mentions PASSED still counts.
_PASSING_RE = re.compile(r"\u2713|\u2714|^\s*PASS\s|\sPASSED(?:\s+\[\s*\d+%\])?\s*$|\.\.\. ok$|^ok\s")
# eslint's stylish format names the file once, unindented, above its indented `line:col  error` lines.
_ESLINT_ITEM_RE = re.compile(r"^\s+\d+:\d+\s+(?:error|warning)\b")
_SUMMARY_TAIL = 3  # the last non-blank lines: where a runner prints its summary


def failure_lines(text: str, cap: int = FAILURE_LINES_CAP, max_chars: int = FAILURE_CHARS_CAP) -> list:
    """The lines that explain a failure in a capture: at most `cap` non-blank lines, `max_chars` characters.

    A capture that fits is returned whole: filtering a short report only loses
    the assertion detail. Otherwise real failure evidence wins: FAIL/ERROR
    markers, `XError:`, pytest `E`/`>` lines, expected/received diffs,
    file:line locations and the runner summary (its last lines), each with
    context, and an assertion block with what follows it. Over the budget the
    LAST lines win: a runner reports its failures last. Plain `error`/`fail`
    mentions only fill what is left, and a passing test never counts."""
    if not isinstance(text, str) or not text:
        return []
    lines = [line[:_LINE_MAX] for line in text.splitlines()]
    while lines and not lines[-1].strip():
        lines.pop()
    while lines and not lines[0].strip():
        lines.pop(0)
    if (sum(1 for x in lines if x.strip()) <= cap
            and sum(len(x) + 1 for x in lines) <= max_chars):
        return lines

    def span(i, after=_CONTEXT):
        return range(max(0, i - _CONTEXT), min(len(lines), i + after + 1))

    strong, weak = set(), set()
    for i, line in enumerate(lines):
        if _PASSING_RE.search(line):
            continue
        if _STRONG_RE.search(line):
            strong.update(span(i, _BLOCK_AFTER if _BLOCK_RE.search(line) else _CONTEXT))
        elif _ERROR_RE.search(line):
            weak.update(span(i))
    tail = [i for i in range(len(lines)) if lines[i].strip()][-_SUMMARY_TAIL:]
    strong.update(tail)
    strong = {i for i in strong if not _PASSING_RE.search(lines[i])}
    weak = {i for i in weak - strong if not _PASSING_RE.search(lines[i])}

    def owner(i):
        """The file line an eslint item belongs to, or None."""
        if not _ESLINT_ITEM_RE.search(lines[i]):
            return None
        for k in range(i - 1, -1, -1):
            if lines[k].strip() and not lines[k][0].isspace():
                return k
        return None

    chosen, used, chars = set(), 0, 0
    for pool in (strong, weak):
        for i in sorted(pool, reverse=True):  # the tail first
            if i in chosen:
                continue
            extra = [i] + [k for k in (owner(i),) if k is not None and k not in chosen]
            cost = sum(1 for k in extra if lines[k].strip())
            size = sum(len(lines[k]) + 1 for k in extra)
            if used + cost > cap:
                break
            if chars + size > max_chars:
                continue  # one oversized line must not starve the smaller evidence before it
            chosen.update(extra)
            used, chars = used + cost, chars + size
    picked = sorted(chosen)
    while picked and not lines[picked[0]].strip():
        picked.pop(0)
    return [lines[i] for i in picked]


def _first_lines(text: str, n: int = OUTPUT_HEAD_LINES) -> list[str]:
    return text.splitlines()[:n]


def _kill_group(proc: subprocess.Popen) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.killpg(proc.pid, signal.SIGKILL)


# Commands `run_one` is running right now. Each runs in its own session, so killing the
# process that started it does not reach it: `kill_running` does (a gate being stopped).
_LIVE: set = set()


def kill_running() -> None:
    """Kill the process group of every command `run_one` is running in this process."""
    for proc in list(_LIVE):
        _kill_group(proc)


class _Cancelled(Exception):
    pass


def _communicate(proc, timeout, cancel):
    if cancel is None:
        return proc.communicate(timeout=timeout)
    deadline = time.monotonic() + timeout
    while True:
        if cancel.is_set():
            raise _Cancelled()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired(proc.args, timeout)
        try:
            return proc.communicate(timeout=min(0.25, remaining))
        except subprocess.TimeoutExpired:
            continue


def run_one(
    slot: str, command: str, cwd: str, timeout: float = DEFAULT_TIMEOUT, configured: str | None = None,
    env: dict | None = None, execution: object = None, execution_slot: str = "", cancel=None,
    fresh: bool = False,
) -> CommandResult:
    """Actually invoke `command` in `cwd` via the shell, once, with a hard timeout.

    `command` is what actually EXECUTES (already `{target}`-substituted, if
    applicable). `configured` is the pre-substitution command as resolved by
    `detect.resolve()` -- defaults to `command` when the caller has no
    substitution to report (the common case). Both travel into the
    `CommandResult` (see its docstring for why the distinction matters).

    `start_new_session=True` puts the shell in its own process group so a
    timeout can kill the whole group -- a compound command (`a && b`) forks a
    real child process for each part, and killing only the shell's own pid
    would leave that child running past the timeout this function promised.

    `env`, when given, is laid over this process's environment (a worktree's
    `gate.env`, see gate_env); without it the command inherits it unchanged.
    """
    configured_cmd = command if configured is None else configured
    started = time.monotonic()

    def setup_error(message, *, output="", code=None, timing=None):
        return CommandResult(slot, configured_cmd, False, OUTCOME_NOT_INVOCABLE, code,
                             _first_lines(output), int((time.monotonic() - started) * 1000),
                             error=str(message), executed_command=command, output=output,
                             execution=timing)

    try:
        admitted = _execution.admission(execution, execution_slot or slot)
        if admitted and (not math.isfinite(timeout) or timeout <= 0):
            raise ValueError("execution timeout must be a positive number")
        with contextlib.ExitStack() as resources:
            if fresh:
                env = {**(env or {}), **_execution.exec_env({_execution.FRESH_ENV: "1"})}
            invocation = command
            report = None
            watchdog = timeout
            if admitted:
                folder = resources.enter_context(tempfile.TemporaryDirectory(prefix="rein-execution-"))
                report = Path(folder) / "result.json"
                invocation, budget_env = admitted.invocation(command, timeout, report)
                env = {**(env or {}), **budget_env}
                watchdog += admitted.queue_seconds + _execution.WATCHDOG_GRACE

            if cancel is not None and cancel.is_set():
                return setup_error("verification cancelled before launch")
            proc = subprocess.Popen(
                invocation, shell=isinstance(invocation, str), cwd=cwd,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True,
                env=_execution.child_env(env),
            )
            _LIVE.add(proc)
            try:
                raw_stdout, _ = _communicate(proc, watchdog, cancel)
            except (subprocess.TimeoutExpired, _Cancelled) as exc:
                _kill_group(proc)
                partial = b""
                with contextlib.suppress(Exception):
                    partial, _ = proc.communicate(timeout=5)
                output = (partial or b"").decode("utf-8", errors="replace")
                if isinstance(exc, _Cancelled):
                    return setup_error("verification cancelled", output=output)
                if admitted:
                    return setup_error(f"execution runner exceeded its {watchdog:g}s outer watchdog", output=output)
                return CommandResult(
                    slot, configured_cmd, True, OUTCOME_TIMEOUT, None, [],
                    int((time.monotonic() - started) * 1000),
                    error=f"timed out after {timeout}s -- the whole process group was killed",
                    executed_command=command, output=output,
                )
            finally:
                _LIVE.discard(proc)

            text = (raw_stdout or b"").decode("utf-8", errors="replace")
            code = proc.returncode
            timing = {}
            if report is not None:
                try:
                    timing = _execution.read_report(report, code)
                except ValueError as exc:
                    return setup_error(exc, output=text, code=code)
                if fresh and timing.get("reusedEvidence"):
                    return setup_error("fresh runner output is required for this verification",
                                       output=text, code=code, timing=timing)
                state = timing["executionState"]
                if state in ("queue_timeout", "admission_error", "cancelled"):
                    return setup_error("execution runner: " + state, output=text, code=code, timing=timing)
    except (OSError, ValueError) as exc:
        return setup_error(exc)

    elapsed_ms = int((time.monotonic() - started) * 1000)
    lines = _first_lines(text)
    if timing.get("executionState") == "run_timeout":
        return CommandResult(
            slot, configured_cmd, True, OUTCOME_TIMEOUT, code, lines, elapsed_ms,
            error=f"execution timed out after {timeout:g}s", executed_command=command,
            output=text, execution=timing,
        )

    if code in NOT_INVOCABLE_EXIT_CODES:
        return CommandResult(
            slot, configured_cmd, False, OUTCOME_NOT_INVOCABLE, code, lines, elapsed_ms,
            error=f"shell exit {code}: command not found or not executable",
            executed_command=command, output=text, execution=timing,
        )
    if code == 0:
        return CommandResult(
            slot, configured_cmd, True, OUTCOME_OK, code, lines, elapsed_ms, executed_command=command, output=text, execution=timing
        )

    # Matched against `lines`, NOT the whole capture: a wrapper runner that
    # cannot find its target says so and stops, on the first line. The same
    # phrasing appearing DEEP in a long run belongs to something the suite
    # itself shelled out to -- a suite that ran and reported failures, which
    # is a CODE problem. Grepping the whole capture turned that into a SETUP
    # problem and stopped the run. And `lines` is the only output the operator
    # is ever shown, so matching anything else cites evidence they cannot see.
    setup_signal = _setup_failure_signal("\n".join(lines))
    if setup_signal:
        # A wrapper runner (poetry/uv/npm/yarn) exited cleanly-but-nonzero
        # because ITS target was missing -- a SETUP problem the 126/127
        # exit-code check alone cannot see (module docstring's LIMITATION).
        return CommandResult(
            slot, configured_cmd, False, OUTCOME_NOT_INVOCABLE, code, lines, elapsed_ms,
            error=f"exit {code}, output matched a known wrapper-runner {setup_signal!r} message",
            executed_command=command, output=text, execution=timing,
        )
    return CommandResult(
        slot, configured_cmd, True, OUTCOME_FAILED, code, lines, elapsed_ms, executed_command=command,
        output=text, execution=timing,
    )


def _cheap_target() -> str:
    """A path guaranteed to exist and be cheap -- OUTSIDE the repo.

    `testOne`'s whole point is bounded verification: one file, never the
    suite. Substituting `{target}` with anything that lives inside the repo
    (even a file we create and remove) would risk a project's own test runner
    picking it up as a fixture, and would put a write inside the tree verify
    promises never to touch (D2). A file in the system temp dir is real,
    trivially fast for any runner to open-and-skip, and never inside `root`.
    """
    fd, path = tempfile.mkstemp(prefix="rein-verify-target-", suffix=".tmp")
    os.close(fd)
    return path


def verify_commands(resolved: dict, timeout: float = DEFAULT_TIMEOUT, only: set[str] | None = None,
                    env: dict | None = None) -> dict:
    """Run every resolved command slot for real and report per-slot outcome.

    This function itself never repairs, installs, or writes anything -- it
    only executes and reports. But the commands it runs are the PROJECT'S
    OWN real test/lint/typecheck etc., in the caller's actual `root`, and
    those may write whatever they normally write (caches, build info,
    coverage files). That is not this function's write, but it is a real
    effect of calling it against a project's main checkout.

    Takes the dict `detect.resolve()` produces (or anything with the same
    `root` / `commands` shape) rather than a root path + calling resolve()
    itself, so callers that already resolved once do not pay for it twice.

    `only`, when given, restricts execution to that set of slots. The loop's
    Prepare precheck (`decideGatePrecheck`) reads only test/lint/typecheck --
    without this, `rein verify` also ran `build` (and the whole test suite
    again via `test`) inside the operator's MAIN checkout before Isolate even
    started, for information the precheck never consults (finding 3).
    """
    root = resolved["root"]
    commands = resolved.get("commands") or {}
    execution = _execution.settings(resolved)
    results: dict[str, dict] = {}
    tmp_target: str | None = None
    try:
        for slot in sorted(commands):
            if only is not None and slot not in only:
                continue
            cmd = (commands.get(slot) or "").strip()
            if not cmd:
                continue
            if slot == "testAffected":
                results[slot] = CommandResult(
                    slot, cmd, True, OUTCOME_SKIPPED, None, [], 0,
                    error="a large Angular test selection needs real targets from a task gate",
                ).to_dict()
                continue
            if slot in _NOT_RUN_TO_COMPLETION:
                results[slot] = CommandResult(
                    slot, cmd, True, OUTCOME_SKIPPED, None, [], 0,
                    error="a long-running server -- use `rein serve-probe` instead",
                ).to_dict()
                continue
            actual_cmd = cmd
            used_synthetic_target = "{target}" in cmd
            if used_synthetic_target:
                if tmp_target is None:
                    tmp_target = _cheap_target()
                actual_cmd = cmd.replace("{target}", shlex.quote(tmp_target))
            result = run_one(slot, actual_cmd, root, timeout, configured=cmd, env=env, execution=execution,
                             fresh=used_synthetic_target)
            if used_synthetic_target and (
                (result.outcome == OUTCOME_FAILED
                 and _looks_like_synthetic_target_noise("\n".join(result.output_head)))
                # cargo and go exit 0 for a target that selects nothing: that is no pass either.
                or (result.outcome == OUTCOME_OK and selected_no_tests(result.output))
            ):
                # The runner ran fine and reported, in its own well-known
                # words, that the SYNTHETIC target had nothing to run -- that
                # is not evidence the configured testOne command is broken.
                result = CommandResult(
                    result.slot, result.command, result.invocable, OUTCOME_INCONCLUSIVE, result.exit_code,
                    result.output_head, result.elapsed_ms,
                    error="testOne ran against the synthetic {target} placeholder, which no real test "
                          "suite owns -- the runner reported nothing to run for it, which says nothing "
                          "about whether the CONFIGURED testOne command works on a real target",
                    executed_command=result.executed_command, output=result.output, execution=result.execution,
                )
            entry = result.to_dict()
            if result.outcome != OUTCOME_OK:
                # `outputHead` is only the first lines; the failing assertion of
                # a long suite is far past them.
                entry["errorLines"] = failure_lines(result.output)
            results[slot] = entry
    finally:
        if tmp_target and os.path.exists(tmp_target):
            with contextlib.suppress(OSError):
                os.remove(tmp_target)

    all_invocable = all(r["invocable"] for r in results.values())
    return {
        "root": root,
        "timeoutSeconds": timeout,
        "checkedAt": time.time(),
        "results": results,
        "allInvocable": all_invocable,
    }


# ------------------------------------------------------------------- state --
# Persisted OUTSIDE the repo (same convention as token_report's ledger under
# ~/.claude/rein/) so `rein doctor` can report the last-known verification
# state without running anything itself -- and so `verify` writing this file
# is never mistaken for "this module never touches `root` itself" (D2):
# nothing in THIS module ever writes under `root` -- the resolved commands it
# executes may, per their own project's normal behaviour (see verify_commands'
# docstring above).


# A plan's per-task `Verification` is the command that will be asked to prove
# that task's criteria. Nobody ran them before implementers were paid, and it
# cost three hours: two tasks in a real plan named a test module that did not
# exist, with `-k` filters that selected nothing, so they "passed" against
# `no tests collected` and the defect surfaced two hours later, at review.
OUTCOME_PROVES_NOTHING = "proves_nothing"


_TEST_MODULE_RE = re.compile(r"\btest_[a-z0-9_]+")
_MODULE_DIRS = ("tests", "tests/unit", "tests/integration", "test", "")


def _creation_planned(task: dict, path: str, by_id: dict) -> bool:
    """Whether `path` falls under the `Paths:` globs of `task` or of a task it depends on (transitively):
    the plan declares that this work writes it."""
    seen, stack = set(), [task]
    while stack:
        t = stack.pop()
        if t.get("id") in seen:
            continue
        seen.add(t.get("id"))
        if any(_plan.glob_covers(g, path) for g in _plan.split_paths(t.get("paths"))):
            return True
        stack += [by_id[d] for d in t.get("dependsOn") or [] if d in by_id]
    return False


def _target_exists(root: str, path: str) -> bool:
    full = os.path.join(root, path)
    if re.search(r"[*?\[{]", path):
        return bool(glob.glob(full, recursive=True))
    if os.path.exists(full):
        return True
    stem, ext = os.path.splitext(os.path.basename(path))
    # A bare `test_x.py`: the same places a bare module name has always been looked for.
    return ext == ".py" and stem.startswith("test_") and any(
        os.path.exists(os.path.join(root, d, f"{stem}.py")) for d in _MODULE_DIRS)


def unbacked_verifications(root: str, tasks: list, plan_tasks: list = None) -> list:
    """Verifications naming a test module that neither EXISTS nor is PROMISED.

    Running a plan's verifications cannot gate a run: before the work exists,
    a task whose test module is part of its own deliverable reports "proves
    nothing" and is perfectly legitimate. Measured -- a plan reading `a new
    tests/test_x.py covers the case` is flagged by execution alone.

    Neither half of the rule works by itself, and both were measured over the
    63 plan texts in this repo's history:

      "the module does not exist"                    -> flags every new test
      "no criterion of this task names the module"   -> flagged 46 of 63

    Together they flag 0 of 63, and still catch the real defect: a plan whose
    verification named `tests/unit/test_tech_video_rubric.py`, a module that
    did not exist and that no criterion promised to create. That one cost
    three hours.

    A Verification written as test targets (`kind: "target"`, no backticks) is checked by its path
    instead: it also passes when the plan plans its creation, i.e. the path falls under the `Paths:` of
    the task or of a task it depends on. `plan_tasks` is the whole plan (default: `tasks`), where those
    dependencies are looked up.
    """
    root = os.path.abspath(root)
    by_id = {t.get("id"): t for t in (plan_tasks if plan_tasks is not None else tasks) or []}
    out = []
    for task in tasks or []:
        entries = task.get("verifications")
        task_tier = [e for e in entries or [] if e.get("tier") != "full"]
        # A last Verification that is a list of targets is judged by path below, not by module name.
        by_path = bool(task_tier) and task_tier[-1].get("kind") == "target"
        match = None if by_path else _TEST_MODULE_RE.search(task.get("verification") or "")
        if match:
            module = match.group(0)
            exists = any(
                os.path.exists(os.path.join(root, d, f"{module}.py")) for d in _MODULE_DIRS
            )
            promised = module in " ".join(task.get("acceptance") or [])
            if not exists and not promised:
                out.append({
                    "taskId": task.get("id") or "?",
                    "module": module,
                    "verification": (task.get("verification") or "").strip(),
                    "reason": (
                        f"{module} does not exist and no criterion of this task says it will be "
                        f"created -- this verification can never confirm anything"
                    ),
                })
        criteria = " ".join(task.get("acceptance") or [])
        seen = set()
        for entry in entries or []:
            if entry.get("kind") != "target":
                continue
            for token in entry.get("targets") or []:
                path = _plan.target_path(token)
                if not path or path in seen:
                    continue
                seen.add(path)
                name = os.path.basename(path)
                stem = os.path.splitext(name)[0]
                promised = name in criteria or (_TEST_MODULE_RE.fullmatch(stem) and stem in criteria)
                if _target_exists(root, path) or _creation_planned(task, path, by_id) or promised:
                    continue
                out.append({
                    "taskId": task.get("id") or "?",
                    "module": path,
                    "verification": (entry.get("raw") or "").strip(),
                    "reason": (
                        f"{path}, which does not exist, is not under the Paths of this task or of a task "
                        f"it depends on, and no criterion of this task says it will be created -- this "
                        f"verification can never confirm anything"
                    ),
                })
    return out


# A Verification is usually prose for a person. The driver runs only a field that BEGINS with one
# backticked command, and never one that reaches outside the worktree or the machine.
REFUSED_IN_VERIFICATION = ("--profile", "deploy", "git push", "push ", "rm -rf", "sudo", "curl ",
                           "wget ", "aws ", "cdk ", "terraform", "kubectl", "docker push", "npm publish",
                           "pnpm publish", "> /")
# "prod" as its own word (proxima-prod, --env prod, prod.yml), never inside "products".
_PROD_WORD = re.compile(r"(?<![a-z0-9])prod(?![a-z0-9])")
_REDIRECT_TARGET = re.compile(r">>?\|?\s*([^\s;&|<>()]+)")
_TEE_TARGET = re.compile(r"\btee\b((?:\s+-\S+)*)\s+([^\s;&|<>()]+)")


def _writes_outside(cmd: str) -> str:
    targets = [m.group(1) for m in _REDIRECT_TARGET.finditer(cmd)]
    targets += [m.group(2) for m in _TEE_TARGET.finditer(cmd)]
    for target in targets:
        if target.startswith("&") or target == "/dev/null":
            continue  # a descriptor duplication, or nowhere
        if target.startswith(("/", "~", "$")) or ".." in target.split("/"):
            return target
    return ""


def verification_refusal(cmd: str) -> str:
    """Why the driver must not run `cmd` on its own, or "" when it may."""
    low = cmd.lower()
    for bad in REFUSED_IN_VERIFICATION:
        if bad in low:
            return "it contains %r" % bad.strip()
    if _PROD_WORD.search(low):
        return "it contains 'prod'"
    outside = _writes_outside(cmd)
    if outside:
        return "it writes outside the worktree (%s)" % outside
    return ""


def task_verification_command(field: str) -> tuple:
    """`(command, "")` when the field begins with one backticked command the driver may run
    (the prose after it is ignored), else `("", why it is not run)`: the gate alone decides."""
    text = (field or "").strip()
    if not text.startswith("`") or text.startswith("``"):
        return "", "it is not a backticked command"
    end = text.find("`", 1)
    command = text[1:end].strip() if end > 0 else ""
    if not command:
        return "", "it is not a backticked command"
    refused = verification_refusal(command)
    if refused:
        return "", "refused: %s" % refused
    return command, ""


def uses_verification_list(verifications) -> bool:
    """Whether a task's Verification must be read as the list of its lines, not as the last one alone:
    it has more than one line, a bare-path test target, or a `[full]` line. A single backticked command
    (or prose) is the form the drivers have always run, and stays on that path."""
    entries = [e for e in verifications or [] if isinstance(e, dict)]
    return len(entries) > 1 or any(e.get("kind") == "target" or e.get("tier") == "full" for e in entries)


def expand_verifications(verifications, commands: dict | None = None) -> dict:
    """What a task's Verification lines run, in order.

    `{"run": [{"command", "raw", "kind"}], "full": [{"command", "raw"}], "notRun": [{"raw", "why"}], "error"}`.
    `run`: the task-tier lines. A backticked command is itself (its prose ignored); a bare-path target is
    composed through the project's `commands.testOne`. `full`: the `[full]` command lines, which do not
    run at the task tier: they are owed at the full gate. `notRun`: a line the driver must not run on its
    own (`verification_refusal`, applied to each line), prose, or a `[full]` line that is not a command.
    `error` is set (and `run` empty) when a target cannot be composed -- the project has no `testOne` with
    a `{target}` -- because a verification that cannot run is never a pass."""
    import affected as _affected  # local: verify is imported by tools that never compose a target
    template = ((commands or {}).get("testOne") or "").strip()
    out = {"run": [], "full": [], "notRun": [], "error": ""}
    for entry in verifications or []:
        if not isinstance(entry, dict):
            continue
        raw, kind = str(entry.get("raw") or "").strip(), entry.get("kind")
        if entry.get("tier") == "full":
            command = str(entry.get("command") or "").strip()
            refused = verification_refusal(command) if command else ""
            if kind != "command" or not command:
                out["notRun"].append({"raw": raw, "why": "a [full] line must be a backticked command"})
            elif refused:
                out["notRun"].append({"raw": raw, "why": "refused: %s" % refused})
            else:
                out["full"].append({"command": command, "raw": raw})
        elif kind == "command":
            command = str(entry.get("command") or "").strip()
            refused = verification_refusal(command)
            if refused:
                out["notRun"].append({"raw": raw, "why": "refused: %s" % refused})
            else:
                out["run"].append({"command": command, "raw": raw, "kind": "command"})
        elif kind == "target":
            targets = [t for t in entry.get("targets") or [] if isinstance(t, str) and t]
            if "{target}" not in template:
                out["error"] = ("Verification names test target(s) %s, but the project has no commands.testOne "
                                "with a {target} to run them through: set it in flow.config.json or write the "
                                "Verification as a backticked command" % ", ".join(targets))
                out["run"] = []
                return out
            command = _affected.expand_target(template, targets)
            refused = verification_refusal(command)
            if refused:
                out["notRun"].append({"raw": raw, "why": "refused: %s" % refused})
            else:
                out["run"].append({"command": command, "raw": raw, "kind": "target"})
        elif raw:
            out["notRun"].append({"raw": raw, "why": "it is not a backticked command or a test target"})
    return out


def verify_plan(root: str, tasks: list, timeout: float = DEFAULT_TIMEOUT, env: dict | None = None,
                execution: object = None, commands: dict | None = None, target=None) -> dict:
    """Run each task's own Verification command and report what it can prove.

    The outcome that matters is not pass/fail -- a plan's verification is
    EXPECTED to fail before the work exists. What must never happen is a
    command that cannot prove anything at all: a missing test module, a `-k`
    that selects nothing, a path that does not exist. Those exit as if they
    were fine (pytest exits 5 on "no tests ran"), so an implementer "passes"
    verification without a single criterion being confirmed.

    So `failed` is FINE here and `proves_nothing` is not. This function never
    repairs and never writes -- it runs and reports, like `verify_commands`.
    """
    root = os.path.abspath(root)
    results = {}

    def check(tid, task, cmd):
        """Run `cmd` for `task`; the result entry `verify_plan` reports for it."""
        where = ""
        try:
            where, task_env, task_execution, task_commands = (target(task) if target else
                                                               (root, env, execution, commands or {}))
            slot = _execution.verification_slot(task_execution, task_commands, cmd)
        except (OSError, ValueError) as exc:
            res = CommandResult(tid, cmd, False, OUTCOME_NOT_INVOCABLE, None, [], 0, error=str(exc))
        else:
            res = run_one(tid, cmd, where, timeout=timeout, env=task_env or None,
                          execution=task_execution, execution_slot=slot, fresh=True)
        text = "\n".join(res.output_head)
        # Ran, but selected nothing: the one state that makes a green
        # verification meaningless.
        #
        # Two signals, because one is not enough. The phrase match reads the
        # REPORTED head only (matching the whole capture is how a suite that
        # ran and failed gets misread as a broken runner -- fixed once
        # already), and a real pytest run buries "no tests ran" under plugin
        # warnings far past those 20 lines. So the decisive signal is pytest's
        # own documented exit code 5, EXIT_NOTESTSCOLLECTED, which it uses for
        # exactly this and nothing else. Scoped to commands that name pytest,
        # since 5 means something different in every other runner.
        looks_like_pytest = "pytest" in cmd
        proves_nothing = res.outcome != OUTCOME_NOT_INVOCABLE and (
            _looks_like_synthetic_target_noise(text)
            or (looks_like_pytest and res.exit_code == 5)
            # cargo and go exit 0 when nothing was selected: read the whole capture, passes only.
            or (res.outcome == OUTCOME_OK and selected_no_tests(res.output))
        )
        outcome = OUTCOME_PROVES_NOTHING if proves_nothing else res.outcome
        return {
            "command": cmd,
            "root": where,
            "outcome": outcome,
            "provesNothing": proves_nothing,
            "exitCode": res.exit_code,
            "outputHead": res.output_head,
            **res.execution,
            "reason": (
                "ran but selected no tests -- it cannot confirm a single criterion"
                if proves_nothing else (res.error or "")
            ),
        }

    for task in tasks or []:
        tid = task.get("id") or "?"
        entries = task.get("verifications")
        if uses_verification_list(entries):
            results[tid] = _verify_lines(tid, task, entries, check, target, root, commands)
            continue
        # Same rule as the ship driver: only a field that BEGINS with one backticked command runs,
        # and only that command; prose (and anything refused as outward-facing) is never executed.
        field = task.get("verificationRaw") or task.get("verification") or ""
        cmd, why = task_verification_command(field)
        if not cmd:
            results[tid] = {
                "command": "", "outcome": OUTCOME_SKIPPED,
                "provesNothing": False,
                "reason": ("the task declares no verification command" if not field.strip()
                           else "not run: %s" % why),
            }
            continue
        results[tid] = check(tid, task, cmd)
    waiting = [t for t, r in results.items() if r.get("executionState") == "queue_timeout"]
    unusable = [t for t, r in results.items()
                if r["outcome"] in (OUTCOME_PROVES_NOTHING, OUTCOME_NOT_INVOCABLE) and t not in waiting]
    return {
        "root": root,
        "results": results,
        "unusable": unusable,
        "waiting": waiting,
        # `failed` is deliberately NOT here: a plan's verification failing
        # before the work exists is the normal state of a plan.
        "allUsable": not (unusable or waiting),
    }


_WORST_FIRST = (OUTCOME_NOT_INVOCABLE, OUTCOME_PROVES_NOTHING)


def _verify_lines(tid: str, task: dict, entries: list, check, target, root: str, commands) -> dict:
    """`verify_plan`'s entry for a task whose Verification is a list of lines: every task-tier line is
    run (none stops the others: this is a precheck of what each can prove) and the entry is the worst
    of them. The `[full]` lines are owed at the full gate and are not run."""
    try:
        task_commands = target(task)[3] if target else (commands or {})
    except (OSError, ValueError) as exc:
        return {"command": "", "outcome": OUTCOME_NOT_INVOCABLE, "provesNothing": False, "reason": str(exc)}
    plan_ = expand_verifications(entries, task_commands)
    if plan_["error"]:
        return {"command": "", "outcome": OUTCOME_NOT_INVOCABLE, "provesNothing": False, "reason": plan_["error"],
                "full": [f["command"] for f in plan_["full"]]}
    if not plan_["run"]:
        why = "; ".join("%s (%s)" % (n["raw"], n["why"]) for n in plan_["notRun"])
        return {"command": "", "outcome": OUTCOME_SKIPPED, "provesNothing": False,
                "reason": "no task-tier verification runs" + (": " + why if why else
                                                              " (only [full] lines, owed at the full gate)"),
                "full": [f["command"] for f in plan_["full"]]}
    parts = [check(tid, task, item["command"]) for item in plan_["run"]]
    worst = next((p for name in _WORST_FIRST for p in parts if p["outcome"] == name), None)
    first_bad = next((p for p in parts if p["outcome"] != OUTCOME_OK), None)
    chosen = worst or first_bad or parts[-1]
    entry = dict(chosen, command=" && ".join(p["command"] for p in parts), parts=parts,
                 provesNothing=any(p["provesNothing"] for p in parts))
    if plan_["full"]:
        entry["full"] = [f["command"] for f in plan_["full"]]
    return entry


def _state_path(root: str) -> str:
    abs_root = os.path.abspath(root)
    digest = hashlib.sha256(abs_root.encode("utf-8")).hexdigest()[:16]
    base = os.path.basename(abs_root.rstrip(os.sep)) or "root"
    safe_base = "".join(c if c.isalnum() or c in "-_." else "-" for c in base)
    return os.path.join(STATE_DIR, f"{safe_base}-{digest}.json")


def write_state(root: str, report: dict) -> str:
    os.makedirs(STATE_DIR, exist_ok=True)
    path = _state_path(root)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2)
    return path


def read_state(root: str) -> dict | None:
    path = _state_path(root)
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError):
        return None


if __name__ == "__main__":
    import sys

    HERE = os.path.dirname(os.path.abspath(os.path.realpath(__file__)))
    sys.path.insert(0, HERE)
    import detect as _detect  # noqa: E402

    _root = sys.argv[1] if len(sys.argv) > 1 else "."
    _report = verify_commands(_detect.resolve(_root))
    print(json.dumps(_report, indent=2))
