"""Thin client over the `orca` CLI: argv builders, error envelope, JSON accessors.

This is the only module that shells out to `orca`. Every method appends
`--json`, parses stdout, raises `OrcaError` on a non-zero exit or
`"ok": false`, and returns the envelope's `result`.

The accessors at the bottom hold every JSON path recorded in
tests/fixtures/orca/README.md so the paths live in exactly one place. Several
fields (`messages[].payload`, `task.deps`, `gate.options`) are JSON *strings*
in Orca's output; the accessors decode them and tolerate values that are
already decoded, empty, or absent.
"""

from __future__ import annotations

import datetime
import json
import os
import re
import subprocess
import sys
import time
from typing import Callable, Optional


class OrcaError(Exception):
    def __init__(self, code: str, message: str, argv: Optional[list] = None,
                 envelope: Optional[dict] = None):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.argv = list(argv or [])
        # The whole failure envelope: a failed `worker-start` reports what it
        # left behind (`residualResources`, `failedStage`) alongside the error.
        self.envelope = envelope if isinstance(envelope, dict) else {}


# A subprocess bound on every call, so a hung `orca` (an update holding the socket open) raises
# instead of blocking its caller forever. Generous: Orca's own waits come on top (see `check`).
DEFAULT_TIMEOUT = 300.0
LONG_TIMEOUT = 1800.0  # a call that may run a worktree's setup

# The orchestration verbs that act on one Run and accept `--run`. Without it Orca uses the Run the
# calling terminal coordinates, which is the last one created or resumed there: two drivers started
# from one terminal would create each other's tasks, start each other's workers and read each
# other's messages.
RUN_SCOPED = frozenset(("task-create", "worker-start", "check", "reply", "worker-list", "gate-list"))


def _default_runner(argv: list, timeout: Optional[float] = None) -> tuple:
    """`(exit code, stdout, stderr)`. A custom runner may return just `(code, stdout)`."""
    # Never the caller's stdin: a caller inside a `while read` loop would lose its input to orca.
    proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout,
                          stdin=subprocess.DEVNULL)
    return proc.returncode, proc.stdout, proc.stderr


class OrcaClient:
    def __init__(
        self,
        executable: Optional[str] = None,
        runner: Optional[Callable[[list], tuple]] = None,
    ):
        self.executable = executable or os.environ.get("ORCA_CLI_COMMAND") or "orca"
        self._runner = runner or _default_runner
        # The Run this client coordinates, once it created or resumed one: named on every
        # run-scoped call (RUN_SCOPED), whatever Run the terminal coordinates meanwhile.
        self.run_id = ""

    def _call(self, *args: str, timeout: Optional[float] = None) -> dict:
        # Orca 1.4.247 made orchestration answers a concise view by default; the parsers below read
        # the full record (`task.id`, `run.id`, `gate.id`), which `--full` keeps returning.
        tail = ["--json", "--full"] if args[:1] == ("orchestration",) else ["--json"]
        if self.run_id and args[:1] == ("orchestration",) and len(args) > 1 and args[1] in RUN_SCOPED \
                and "--run" not in args:
            tail = ["--run", self.run_id] + tail
        argv = [self.executable, *args, *tail]
        timeout = timeout or DEFAULT_TIMEOUT
        try:
            # Only the built-in runner can be bounded; a custom runner owns its own limits.
            ran = self._runner(argv, timeout=timeout) if timeout and self._runner is _default_runner \
                else self._runner(argv)
        except subprocess.TimeoutExpired:
            raise OrcaError("unavailable", f"{self.executable} did not answer within {timeout}s", argv)
        except OSError as exc:
            raise OrcaError("unavailable", f"cannot run {self.executable}: {exc}", argv)
        code, out = ran[0], ran[1]
        err_text = ran[2] if len(ran) > 2 else ""
        try:
            envelope = json.loads(out)
        except (ValueError, TypeError):
            envelope = None
        if not isinstance(envelope, dict):
            if code != 0:
                detail = (err_text or "").strip() or (out or "").strip()
                raise OrcaError(f"exit_{code}", detail[:2000], argv)
            raise OrcaError("bad_json", "orca did not return a JSON object", argv)
        if code != 0 or not envelope.get("ok", False):
            err = envelope.get("error")
            err = err if isinstance(err, dict) else {}
            raise OrcaError(
                str(err.get("code") or f"exit_{code}"),
                str(err.get("message") or "orca command failed"),
                argv,
                envelope,
            )
        result = envelope.get("result")
        return result if isinstance(result, dict) else {}

    def call(self, *args: str) -> dict:
        """Run one orca subcommand given as argv tail (without `orca`/`--json`).

        For executing an argv Orca itself proposed (a worker's `nextAction`);
        the caller is responsible for allow-listing what it passes.
        """
        return self._call(*args)

    # -- environment ------------------------------------------------------
    def status(self, timeout: Optional[float] = None) -> dict:
        return self._call("status", timeout=timeout)

    def account_list(self) -> dict:
        return self._call("account", "list")

    def repo_list(self) -> dict:
        return self._call("repo", "list")

    # -- runs and tasks ---------------------------------------------------
    def run_create(self, objective: str) -> dict:
        result = self._call("orchestration", "run-create", "--objective", objective)
        self.run_id = run_id_of(result) or self.run_id
        return result

    def run_use(self, run_id: str) -> dict:
        result = self._call("orchestration", "run-use", "--id", run_id)
        self.run_id = run_id
        return result

    def task_create(self, spec: str, title: str, deps: list) -> dict:
        args = ["orchestration", "task-create", "--task-title", title, "--spec", spec]
        if deps:
            args += ["--deps", json.dumps(list(deps))]
        return self._call(*args)

    # -- workers ----------------------------------------------------------
    def worker_start(
        self,
        task_id: str,
        *,
        worktree: str,
        agent: str,
        model: str,
        repo: str = "",
        name: str = "",
        setup: str = "",
        comment: str = "",
        timeout: Optional[float] = None,
        base_branch: str = "",
    ) -> dict:
        """`base_branch` (a branch or an exact commit) is where a new worktree starts."""
        args = [
            "orchestration", "worker-start", "--task", task_id,
            "--worktree", worktree, "--agent", agent, "--model", model,
        ]
        for flag, value in (
            ("--repo", repo), ("--name", name), ("--setup", setup), ("--comment", comment),
            ("--base-branch", base_branch),
        ):
            if value:
                args += [flag, value]
        return self._call(*args, timeout=timeout or LONG_TIMEOUT)

    def worker_show(self, dispatch_id: str) -> dict:
        return self._call("orchestration", "worker-show", "--dispatch", dispatch_id)

    def worker_list(self, run_id: str = "") -> dict:
        args = ["orchestration", "worker-list"]
        if run_id:
            args += ["--run", run_id]
        return self._call(*args)

    def worker_release(self, dispatch_id: str) -> dict:
        return self._call("orchestration", "worker-release", "--dispatch", dispatch_id)

    def worker_stop(self, dispatch_id: str) -> dict:
        """Ask Orca to stop the worker. Not proof that it exited: confirm with `worker_show`."""
        return self._call("orchestration", "worker-stop", "--dispatch", dispatch_id)

    def worker_abandon(self, dispatch_id: str) -> dict:
        """Fence a worker whose exit cannot be confirmed (the owner checked it is gone)."""
        return self._call("orchestration", "worker-abandon", "--dispatch", dispatch_id)

    # -- inbox ------------------------------------------------------------
    def check(
        self,
        *,
        wait: bool = True,
        types: str = "worker_done,escalation,question",
        timeout_ms: int = 900000,
        ack: str = "",
    ) -> dict:
        args = ["orchestration", "check"]
        if wait:
            args.append("--wait")
        args += ["--types", types, "--timeout-ms", str(timeout_ms)]
        if ack:
            args += ["--ack", ack]
        # Orca's own wait plus the usual bound.
        return self._call(*args, timeout=(timeout_ms / 1000.0 if wait else 0) + DEFAULT_TIMEOUT)

    def reply(self, message_id: str, body: str) -> dict:
        return self._call("orchestration", "reply", "--id", message_id, "--body", body)

    # -- gates ------------------------------------------------------------
    def gate_create(self, task_id: str, question: str, options: list) -> dict:
        args = ["orchestration", "gate-create", "--task", task_id, "--question", question]
        if options:  # a free-text question has no options; an empty array is not a valid choice list
            args += ["--options", json.dumps(list(options))]
        return self._call(*args)

    def gate_list(self, run_id: str = "") -> dict:
        args = ["orchestration", "gate-list"]
        if run_id:  # a caller outside the run's terminal must name the run
            args += ["--run", run_id]
        return self._call(*args)

    def gate_resolve(self, gate_id: str, resolution: str, from_handle: str = "") -> dict:
        """`from_handle` must be the terminal the run is bound to when the caller is not that terminal."""
        args = ["orchestration", "gate-resolve", "--id", gate_id, "--resolution", resolution]
        if from_handle:
            args += ["--from", from_handle]
        return self._call(*args)

    def run_show(self, run_id: str) -> dict:
        return self._call("orchestration", "run-show", "--id", run_id)

    # -- terminals --------------------------------------------------------
    def terminal_create(self, worktree: str, title: str, command: str) -> dict:
        """`worktree` is an Orca selector such as `path:/abs/dir`."""
        return self._call("terminal", "create", "--worktree", worktree, "--title", title,
                          "--command", command)

    def terminal_list(self, worktree: str = "") -> dict:
        args = ["terminal", "list"]
        if worktree:  # an Orca selector such as `path:/abs/dir`
            args += ["--worktree", worktree]
        return self._call(*args)

    def terminal_send(self, handle: str, text: str, enter: bool = True) -> dict:
        """Type `text` into a live terminal (an agent's prompt), then Enter."""
        args = ["terminal", "send", "--terminal", handle, "--text", text]
        if enter:
            args.append("--enter")
        return self._call(*args)

    def terminal_read(self, handle: str, limit: int = 0, screen: bool = False) -> dict:
        """A terminal's recent output (`terminal.tail`, a list of lines); `screen` reads the frame it
        renders now rather than the accumulated stream."""
        args = ["terminal", "read", "--terminal", handle]
        if limit:
            args += ["--limit", str(limit)]
        if screen:
            args.append("--screen")
        return self._call(*args)

    def terminal_show(self, handle: str) -> dict:
        """A terminal's metadata, including the `preview` Orca keeps after it exited."""
        return self._call("terminal", "show", "--terminal", handle)

    def terminal_close(self, handle: str, tab: bool = False) -> dict:
        """Close one terminal by its runtime handle; `tab` closes its whole tab."""
        args = ["terminal", "close", "--terminal", handle]
        if tab:
            args.append("--tab")
        return self._call(*args)

    # -- worktrees --------------------------------------------------------
    def worktree_create(
        self, repo: str, name: str, base: str, agent: str, model: str, prompt: str,
        linear: str = "",
    ) -> dict:
        """Create a worktree and start `agent` in it. `repo` is a selector such as `path:/abs/dir`."""
        args = [
            "worktree", "create", "--repo", repo, "--name", name, "--base-branch", base,
            "--agent", agent, "--model", model, "--prompt", prompt,
            # A chat surface has no terminal handle, so the owner's answers,
            # the "listo" and `rein quick answer` could never reach the agent.
            "--surface", "terminal",
            "--setup", "run", "--activate", "--no-parent",  # a quick task is not the caller's child
        ]
        if linear:
            args += ["--linear-issue", linear]
        return self._with_surface(args, timeout=LONG_TIMEOUT)

    def agent_launch(self, worktree: str, agent: str, model: str, prompt: str) -> dict:
        """Start a fresh agent in an existing worktree (`worktree` is a selector)."""
        return self._with_surface(["agent", "launch", "--worktree", worktree, "--agent", agent,
                                   "--model", model, "--prompt", prompt, "--surface", "terminal", "--focus"])

    def _with_surface(self, args: list, timeout: Optional[float] = None) -> dict:
        """Launch with `--surface terminal`; an Orca without that option launches as before.

        Orca rejects an unknown option before it creates anything, so the retry
        cannot start a second agent.
        """
        try:
            return self._call(*args, timeout=timeout)
        except OrcaError as exc:
            if "--surface" not in exc.message:
                raise
        index = args.index("--surface")
        return self._call(*args[:index], *args[index + 2:], timeout=timeout)

    def worktree_list(self, repo: str = "") -> dict:
        args = ["worktree", "list"]
        if repo:  # an Orca selector such as `path:/abs/dir`
            args += ["--repo", repo]
        return self._call(*args)

    def worktree_rm(self, selector: str) -> dict:
        """Remove a worktree from Orca and git. Never forced: a dirty one is refused by Orca."""
        return self._call("worktree", "rm", "--worktree", selector)

    def worktree_set(
        self, selector: str, *, workspace_status: str = "", comment: str = ""
    ) -> dict:
        """`workspace_status` is a workspace-status id (todo, in-progress, in-review, completed, ...)."""
        args = ["worktree", "set", "--worktree", selector]
        if workspace_status:
            args += ["--workspace-status", workspace_status]
        if comment:
            args += ["--comment", comment]
        return self._call(*args)


# -- accessors: every JSON path from tests/fixtures/orca/README.md -----------

def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _str(value) -> str:
    return value if isinstance(value, str) else ""


def _decode(value):
    """JSON-in-a-string -> value; already-decoded values pass through."""
    if isinstance(value, str):
        if not value.strip():
            return None
        try:
            return json.loads(value)
        except ValueError:
            return None
    return value


def run_id_of(run_create_result: dict) -> str:
    result = _dict(run_create_result)
    return _str(_dict(result.get("run")).get("id")) or _str(result.get("runId"))


def task_id_of(task_create_result: dict) -> str:
    result = _dict(task_create_result)
    return _str(_dict(result.get("task")).get("id")) or _str(result.get("taskId"))


def dispatch_id_of(worker_start_result: dict) -> str:
    return _str(_dict(worker_start_result).get("dispatchId"))


def _effect_id(result: dict, kind: str) -> str:
    for effect in _dict(result).get("effects") or []:
        if isinstance(effect, dict) and effect.get("kind") == kind:
            return _str(effect.get("id"))
    return ""


def worktree_of(result: dict) -> str:
    """Worktree id from a `worker-start` (effects[kind=worktree]) or `worker-show` result."""
    result = _dict(result)
    found = _effect_id(result, "worktree")
    return found or _str(_dict(result.get("worker")).get("worktreeId"))


def worktree_path_of(worktree_id: str) -> str:
    """The filesystem path: the part of the worktree id after `::`."""
    worktree_id = _str(worktree_id)
    if "::" not in worktree_id:
        return ""
    return worktree_id.split("::", 1)[1]


def residual_resources_of(error) -> list:
    """What a failed `worker-start` left behind, as `kind id` strings.

    Orca documents `residualResources[]` for a failed start; where in the error
    envelope it sits is not pinned down by the recorded fixtures, so the usual
    places are all searched.
    """
    envelope = _dict(getattr(error, "envelope", error))
    err = _dict(envelope.get("error"))
    holders = [err, _dict(err.get("details")), _dict(err.get("data")), _dict(envelope.get("result")), envelope]
    for holder in holders:
        found = holder.get("residualResources")
        if isinstance(found, list) and found:
            return [
                " ".join(str(part) for part in (r.get("kind"), r.get("id")) if part) or json.dumps(r, sort_keys=True)
                for r in found if isinstance(r, dict)
            ]
    return []


_STARTUP_PROMPT = re.compile(r"\bagent-[a-z0-9]+(?:-[a-z0-9]+)*-prompt\b")


def startup_blocker_of(error) -> str:
    """The agent dialog Orca says it aborted a launch on, as Orca names it (`agent-hooks-review-prompt`);
    "" when the failure does not name one. The name is looked for in the whole failure envelope and
    message, since where Orca puts it is not pinned down by the recorded fixtures."""
    envelope = _dict(getattr(error, "envelope", None))
    text = " ".join([str(getattr(error, "message", "") or ""), json.dumps(envelope, default=str)])
    found = _STARTUP_PROMPT.search(text)
    return found.group(0) if found else ""


def effective_launch_of(worker_start_result: dict) -> dict:
    """What Orca actually launched: `{agent, model, effort}` (may differ from the request)."""
    launch = _dict(_dict(worker_start_result).get("launch"))
    return dict(_dict(launch.get("effective")))


def messages_of(check_result: dict) -> list:
    msgs = _dict(check_result).get("messages")
    return [m for m in msgs if isinstance(m, dict)] if isinstance(msgs, list) else []


def delivery_id_of(check_result: dict) -> str:
    return _str(_dict(check_result).get("deliveryId"))


def payload_of(message: dict) -> dict:
    decoded = _decode(_dict(message).get("payload"))
    return decoded if isinstance(decoded, dict) else {}


def gate_id_of(gate_create_result: dict) -> str:
    result = _dict(gate_create_result)
    return _str(_dict(result.get("gate")).get("id")) or _str(result.get("gateId"))


def gates_of(gate_list_result: dict) -> list:
    """Each gate with `id, task_id, status, resolution` and `options` decoded to a list."""
    gates = _dict(gate_list_result).get("gates")
    out = []
    for gate in gates if isinstance(gates, list) else []:
        if not isinstance(gate, dict):
            continue
        item = dict(gate)
        options = _decode(gate.get("options"))
        item["options"] = options if isinstance(options, list) else []
        out.append(item)
    return out


def terminal_handle_of(terminal_create_result: dict) -> str:
    return _str(_dict(_dict(terminal_create_result).get("terminal")).get("handle"))


def terminals_of(terminal_list_result: dict) -> list:
    items = _dict(terminal_list_result).get("terminals")
    return [t for t in items if isinstance(t, dict)] if isinstance(items, list) else []


def terminals_in(client: "OrcaClient", worktrees) -> set:
    """The handles of the terminals Orca places in (or under) one of `worktrees`. Raises OrcaError."""
    roots = [os.path.realpath(w).rstrip(os.sep) for w in worktrees if w]
    if not roots:
        return set()
    found = set()
    for row in terminals_of(client.terminal_list()):
        path = os.path.realpath(_str(row.get("worktreePath"))) if row.get("worktreePath") else ""
        if path and row.get("handle") and any(path == r or path.startswith(r + os.sep) for r in roots):
            found.add(_str(row.get("handle")))
    return found


SETUP_TAB_TITLE = "Setup"


def _epoch_seconds(value) -> Optional[float]:
    """`lastOutputAt` as epoch seconds: epoch ms (a number) or an ISO-8601 string; None if unreadable."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value / 1000.0 if value > 1e11 else float(value)  # a small number is already seconds
    if isinstance(value, str) and value.strip():
        text = value.strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.datetime.fromisoformat(text)
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=datetime.timezone.utc)
        return parsed.timestamp()
    return None


def _stderr(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def close_idle_setup_tabs(client: "OrcaClient", worktree_path: str, quiet_seconds: float = 60,
                          *, now: Optional[Callable[[], float]] = None,
                          say: Optional[Callable[[str], None]] = None) -> list:
    """Close the tabs a worktree's setup script left open at an idle prompt; the handles closed.

    Only a tab titled exactly "Setup", in this worktree (realpath compare), whose last output is
    older than `quiet_seconds`: a setup still printing is never killed, and a tab without a
    readable `lastOutputAt` is kept. Call it only once setup is certainly over. Orca errors are
    reported through `say` and ignored: tidying tabs never fails a run.
    """
    if not worktree_path:
        return []
    say = say or _stderr
    target = os.path.realpath(worktree_path)
    current = (now or time.time)()
    try:
        rows = terminals_of(client.terminal_list())
    except (OrcaError, OSError) as exc:
        say("could not list the Setup tabs of %s: %s" % (worktree_path, exc))
        return []
    closed = []
    for row in rows:
        handle, path = _str(row.get("handle")), _str(row.get("worktreePath"))
        if row.get("title") != SETUP_TAB_TITLE or not handle or not path:
            continue
        if os.path.realpath(path) != target:
            continue
        last = _epoch_seconds(row.get("lastOutputAt"))
        if last is None or current - last < quiet_seconds:
            continue
        try:
            client.terminal_close(handle, tab=True)
        except (OrcaError, OSError) as exc:
            say("could not close the Setup tab %s of %s: %s" % (handle, worktree_path, exc))
            continue
        closed.append(handle)
    return closed


def coordinator_of(run_show_result: dict) -> str:
    """The terminal handle a run is bound to: `gate-resolve --from` must be this."""
    return _str(_dict(_dict(run_show_result).get("run")).get("coordinator_handle"))


def created_worktree_path_of(worktree_create_result: dict) -> str:
    """The filesystem path of the worktree a `worktree create` made."""
    return _str(_dict(_dict(worktree_create_result).get("worktree")).get("path"))


def launch_handle_of(result: dict) -> str:
    """The agent terminal handle of a launch; `""` when it opened a chat or nothing.

    Recorded shape (`agent launch`, tests/fixtures/orca/agent_launch.json):
    top-level `outcome.{kind,handle}`. Documented but NOT recorded (per
    `orca worktree create --help`): `worktree create --agent` nests the same
    block under `launch.outcome`, which is read as a fallback.
    """
    result = _dict(result)
    outcome = _dict(result.get("outcome"))
    if not outcome:
        outcome = _dict(_dict(result.get("launch")).get("outcome"))
    if outcome.get("kind") != "terminal":
        return ""
    return _str(outcome.get("handle"))
