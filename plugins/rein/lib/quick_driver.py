"""Quick lane driver: `rein quick "<sentence>"`.

Resolves the repo, picks the implementer by quota, checks the workspace,
launches the agent through Orca and writes `.rein/quick.json`. Every
decision comes from `quick.py` and `quota.py`; this module owns the side
effects: Orca calls, git and the record. `done_quick` closes the task: the
light gate, the audit of risky changes and the summary.

Exit codes of `start_quick`: 0 started, 1 every provider braked, 2 usage or
refusal, 126 Orca or git could not do it. Of `done_quick`: 0 green, 1 red (or
the owner must decide), 2 no quick task here, 126 not a verdict on the code
(setup, Orca, git, an audit that could not run).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shlex
import signal
import subprocess
import tempfile
import time
from typing import Callable

try:
    import fcntl
except ImportError:  # not POSIX: no lock between processes, only the atomic replace
    fcntl = None

import delivery as _delivery
import detect as _detect
import gate as _gate
import gate_cache as _gate_cache
import gate_declared as _gate_declared
import gate_env as _gate_env
import gate_execution as _execution
import gate_log as _gate_log
import gate_run as _gate_run
import integration_ready as _ready
import guard as _guard
import orca_client as oc
import project_brief as _brief
import quick
import quota
import roles as _roles
import ship
import ship_decide
import verify
from orca_client import OrcaClient, OrcaError
from version import VERSION as REIN_VERSION

DEFAULT_MODELS = quota.DEFAULT_MODELS



def track_new_files(workspace: str, changed: list) -> list:
    """Mark the change's untracked files intent-to-add for the gate; returns them. Best effort.

    `git add -N` records only the path. `untrack_new_files` removes the marks again,
    so the agent's own staging and commit see the checkout exactly as before.
    """
    if not changed:
        return []
    git = ["git", "--literal-pathspecs", "-C", workspace]
    try:
        listed = subprocess.run([*git, "ls-files", "--others", "--exclude-standard", "-z", "--", *changed],
                                capture_output=True, timeout=30, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    new = [os.fsdecode(name) for name in listed.split(b"\0") if name]
    if new and subprocess.run([*git, "add", "-N", "--", *new], capture_output=True, timeout=30).returncode:
        return []
    return new


def untrack_new_files(workspace: str, marked: list) -> None:
    """Undo `track_new_files`: the files become untracked again, their content untouched."""
    if marked:
        subprocess.run(["git", "--literal-pathspecs", "-C", workspace, "reset", "-q", "--", *marked],
                       capture_output=True, timeout=30)

def run_git(path: str, *args: str) -> tuple:
    """`(returncode, stdout)` of `git -C path args`; `(127, "")` when git cannot run."""
    try:
        proc = subprocess.run(["git", "-C", path, *args], capture_output=True, text=True)
    except OSError:
        return 127, ""
    return proc.returncode, proc.stdout


FETCH_TIMEOUT = 60


def run_fetch(path: str, base: str) -> tuple:
    """`(returncode, reason)` of `git fetch origin -- base`; never prompts, never hangs.

    A timeout or an unrunnable git comes back as a non-zero code with a reason.
    """
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    try:
        proc = subprocess.run(["git", "-C", path, "fetch", "--quiet", "origin", "--", base],
                              capture_output=True, text=True, env=env, timeout=FETCH_TIMEOUT)
    except subprocess.TimeoutExpired:
        return 124, "tiempo agotado tras %ds" % FETCH_TIMEOUT
    except OSError as error:
        return 127, "git no se pudo ejecutar: %s" % error
    reason = (proc.stderr or "").strip().splitlines()
    return proc.returncode, (reason[-1] if reason else "git fetch terminó con código %d" % proc.returncode)


def _failed(say, error: OrcaError) -> int:
    say("orca failed: %s" % error.message)
    residual = oc.residual_resources_of(error)
    if residual:
        say("left behind by orca: " + ", ".join(residual))
    return 126


def _resolve_repo(repos: list, name: str, cwd: str):
    if name:
        for repo in repos:
            if repo.get("displayName") == name:
                return repo
        return None
    here = os.path.realpath(cwd)
    best = None
    for repo in repos:
        path = os.path.realpath(str(repo.get("path") or "/nonexistent"))
        if here == path or here.startswith(path.rstrip(os.sep) + os.sep):
            if best is None or len(path) > len(best[0]):
                best = (path, repo)
    return best[1] if best else None


def _checkout_of(git: Callable[..., tuple], cwd: str) -> tuple:
    """`(toplevel, main checkout)` of the git checkout holding `cwd` -- a main checkout or a
    linked worktree; `("", "")` when git cannot tell."""
    code, top = git(cwd, "rev-parse", "--show-toplevel")
    code2, common = git(cwd, "rev-parse", "--git-common-dir")
    if code != 0 or code2 != 0 or not top.strip() or not common.strip():
        return "", ""
    common_dir = os.path.realpath(os.path.join(cwd, common.strip()))
    main = os.path.dirname(common_dir) if os.path.basename(common_dir) == ".git" else ""
    return os.path.realpath(top.strip()), main


def _is_dirty(porcelain: str) -> bool:
    for line in porcelain.splitlines():
        path = line[3:].strip().strip('"')
        if path and not path.startswith(".rein/") and path != ".rein":
            return True
    return False


def _taken_names(branches: str) -> set:
    """`quick-*` branch names; a branch Orca prefixed (`user/quick-x`) counts as `quick-x`."""
    taken = set()
    for line in branches.splitlines():
        name = line.strip().lstrip("*+").strip().rsplit("/", 1)[-1]
        if name.startswith("quick-"):
            taken.add(name)
    return taken


def _braked_lines(limits: dict, threshold: float, max_pct: float, preferred=()) -> list:
    lines, seen = [], set()
    for agent, _model in quota.candidates(limits, threshold, preferred):
        reason = quota.brake_reason(limits, agent, max_pct)
        if reason and reason not in seen:
            seen.add(reason)
            lines.append(reason)
    return lines


def _exclude_file(git: Callable[..., tuple], workspace: str) -> str:
    """The exclude file git reads for `workspace`; in a linked worktree that is the
    common dir's, not `<workspace>/.git/info/exclude` (there `.git` is a file)."""
    code, out = git(workspace, "rev-parse", "--git-path", "info/exclude")
    found = out.strip() if code == 0 else ""
    if not found:
        return "%s/.git/info/exclude" % workspace
    return os.path.join(workspace, found)  # a relative answer is relative to the workspace


def _write_record(workspace: str, record: dict) -> None:
    """Replace the record atomically. Call it under `record_lock`, or through `update_record`."""
    folder = os.path.join(workspace, ".rein")
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".quick.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({**record, "reinVersion": REIN_VERSION}, fh, indent=2)
            fh.write("\n")
        os.replace(tmp, os.path.join(workspace, quick.RECORD))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _lock_path(workspace: str) -> str:
    """The record's lock: in the checkout's git dir (gone with the worktree, never an untracked file
    in the tree that would stop `orca worktree rm`); else in the temp dir, keyed by the path."""
    code, out = run_git(workspace, "rev-parse", "--git-path", "rein-quick.lock")
    found = out.strip() if code == 0 else ""
    if found:
        return found if os.path.isabs(found) else os.path.join(workspace, found)
    digest = hashlib.sha256(os.path.realpath(workspace).encode("utf-8")).hexdigest()[:16]
    return os.path.join(tempfile.gettempdir(), "rein-quick-%s.lock" % digest)


@contextlib.contextmanager
def record_lock(workspace: str):
    """Hold the record's lock across processes (the agent's `ask`, the orchestrator's `watch`,
    `answer`, `resend`, and `done`'s audit) for a whole read-modify-write."""
    fh = None
    if fcntl is not None:
        try:
            fh = open(_lock_path(workspace), "a")
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        except OSError:
            if fh is not None:
                fh.close()
            fh = None
    try:
        yield
    finally:
        if fh is not None:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            fh.close()


def update_record(workspace: str, change: Callable[[dict], object]) -> tuple:
    """Read the record, apply `change` to it and save it, all under `record_lock`: `(record, "")`, or
    `(None, why)` when there is no usable record. `change` returning False saves nothing."""
    with record_lock(workspace):
        record, why = _load_record(workspace)
        if record is None:
            return None, why
        if change(record) is not False:
            _write_record(workspace, record)
        return record, ""


def _ref_exists(git: Callable[..., tuple], repo_path: str, ref: str) -> bool:
    return git(repo_path, "rev-parse", "--verify", "--quiet", ref)[0] == 0


def start_quick(
    sentence: str, *, repo: str, base: str = "", here: bool = False,
    dirty_ok: bool = False, agent: str = "", model: str = "", linear: str = "", allow_config=(),
    cwd: str = ".", client: OrcaClient, git: Callable[..., tuple] = run_git,
    fetch: Callable[[str, str], tuple] = run_fetch,
    now: Callable[[], float] = time.time, say: Callable[[str], None] = print,
) -> int:
    if not sentence.strip():
        say("rein quick needs a sentence describing the task")
        return 2
    if model and not agent:
        say("--model needs --agent")
        return 2

    # 1. Repo
    try:
        listed = client.repo_list().get("repos")
    except OrcaError as error:
        return _failed(say, error)
    repos = [r for r in listed if isinstance(r, dict)] if isinstance(listed, list) else []
    chosen = _resolve_repo(repos, repo, cwd)
    top = main = ""
    if here or (chosen is None and not repo):
        top, main = _checkout_of(git, cwd)
    if chosen is None and not repo and main:
        # cwd is a linked worktree (an Orca workspace) of a repo Orca knows by its main checkout
        chosen = next((r for r in repos if os.path.realpath(str(r.get("path") or "/nonexistent")) == main), None)
    if chosen is None:
        names = ", ".join(sorted(str(r.get("displayName")) for r in repos)) or "none"
        what = "unknown repo %r" % repo if repo else "%s is not inside a repo Orca knows" % cwd
        say("%s; known repos: %s" % (what, names))
        return 2
    repo_name, repo_id = str(chosen.get("displayName")), str(chosen.get("id"))
    repo_path = str(chosen.get("path"))
    # --here works in the checkout it is run from when that is the chosen repo's main checkout or
    # one of its linked worktrees; otherwise (a --repo elsewhere) in the repo's main checkout.
    here_path = top if (top and main == os.path.realpath(repo_path)) else repo_path

    # 2. Refusals (only --here looks at the checkout's state)
    dirty = False
    if here and not base:
        code, porcelain = git(here_path, "status", "--porcelain")
        if code != 0:
            say("cannot read the state of %s: not a git checkout?" % here_path)
            return 126
        dirty = _is_dirty(porcelain)
    refusal = quick.start_refusal(here, bool(base), dirty, dirty_ok)
    if refusal:
        say(refusal)
        return 2
    if here and os.path.exists(os.path.join(here_path, quick.RECORD)):
        record_path = os.path.join(here_path, quick.RECORD)
        say("%s already has %s: one quick task per workspace; "
            "borra %s cuando la tarea anterior esté commiteada"
            % (here_path, quick.RECORD, record_path))
        return 2

    # 3. Implementer. An explicit provider selects the model, not a quota bypass.
    explicit_agent = bool(agent)
    if agent:
        model = model or DEFAULT_MODELS.get(agent, "")
        if not model:
            say("--agent %s needs --model" % agent)
            return 2
    try:
        limits = quota.checked_limits({"result": client.account_list()})
    except OrcaError:
        limits = quota.checked_limits({})
    inside, answer = git(repo_path, "rev-parse", "--is-inside-work-tree")
    if inside == 0 and answer.strip() == "false":
        say("%s has no checkout (a bare repository), so its flow.config.json cannot be read: register a "
            "checkout of it in Orca" % repo_path)
        return 2
    cfg = ship.launch_config(repo_path)
    if cfg.models_errors:
        for line in cfg.models_errors:
            say(line)
        return 2
    if cfg.require_reported_model:
        say("ship.requireReportedModel is on, and Orca does not report which model a Quick implementer runs: "
            "nothing was launched. Work natively, or use `rein ship`")
        return 2
    preferred = cfg.models.get("implement") or ()
    if not agent:
        agent, model = quota.choose_implementer(
            limits, cfg.claude_weekly_threshold, max_pct=cfg.brake_percent, preferred=preferred)
    reason = quota.brake_reason(limits, agent, cfg.brake_percent)
    if reason:
        if explicit_agent:
            say(reason)
            say("selected provider is braked: nothing was launched")
        else:
            for line in _braked_lines(limits, cfg.claude_weekly_threshold, cfg.brake_percent, preferred):
                say(line)
            say("every provider is braked: nothing was launched")
        return 1
    if quota.availability(limits, agent, cfg.brake_percent) == "unknown":
        say("%s quota is unknown: this explicit Quick request starts only one worker" % agent)

    # gate.env: the literal values when the workspace is known (--here), else a `rein env` the agent
    # evaluates in the worktree Orca is about to create (its name is not known yet).
    env_lines = []
    if here:
        env_lines = _gate_env.export_lines(_gate_env.for_worktree(here_path, repo=repo_name))
    elif _gate_env.for_worktree(repo_path, repo=repo_name):
        env_lines = ['eval "$(python3 %s env --repo %s)"' % (shlex.quote(ship.BIN), shlex.quote(repo_name))]
    def compose(integration: str, ref: str, source: str) -> str:
        """The agent's first message with the standing project brief of the checkout it will work in."""
        facts = _brief.gather(here_path if here else repo_path, integration, env_lines, ref, source)
        if here:  # the agent works in this very checkout: its uncommitted rule files are there
            for found in facts["rules"]:
                found["reaches"] = True
        return quick.build_brief(sentence, linear, quick.looks_like_bug(sentence), ship.BIN, env_lines,
                                 _guard.declared_paths(allow_config), _brief.render(facts))

    brief = ""
    # The checkouts this task can be blamed for, BEFORE the agent exists: its repo's, plus the siblings
    # that repo's `gate.outsideWatch` declares (guard.watched_checkouts). Every other checkout Orca
    # knows belongs to someone else's session. `done` names what changed there (guard.outside_changes).
    # The workspace itself is not one of them (with --here it is a main checkout).
    outside_before = _guard.outside_snapshot(
        [p for p in _guard.watched_checkouts(repos, [repo_name], [repo_path])
         if not (here and os.path.realpath(p) == os.path.realpath(here_path))])

    # 4. Placement
    handle = ""
    if here:
        workspace = here_path  # its current branch is the base, local-only or not: no fetch
        code, sha = git(workspace, "rev-parse", "HEAD")
        code2, branch = git(workspace, "rev-parse", "--abbrev-ref", "HEAD")
        if code != 0 or code2 != 0 or not sha.strip():
            say("cannot read HEAD of %s: not a git checkout?" % workspace)
            return 126
        base_sha, base = sha.strip(), branch.strip()
        brief = compose("", "", "")  # the checked-out branch is where it starts, not necessarily the integration branch
        try:
            launched = client.agent_launch("path:" + workspace, agent, model, brief)
        except OrcaError as error:
            return _failed(say, error)
        handle = oc.launch_handle_of(launched)
    else:
        explicit = bool(base)
        if not explicit:
            decided = _ready.resolve_branch(repo_path, git=git, with_ref=False)
            if not decided["name"]:
                say("no sé cuál es la rama de integración de %s: %s; dime la base con --base <rama>"
                    % (repo_name, decided["reason"]))
                return 2
            base = decided["name"]
        _code, branches = git(repo_path, "branch", "--list", "quick-*", "*/quick-*")
        name = "quick-" + quick.slugify(sentence, _taken_names(branches))
        # Branch from the remote tip: the local base may be behind origin.
        fetch_code, reason = fetch(repo_path, base)
        if not explicit and not (
                _ref_exists(git, repo_path, "refs/remotes/origin/" + base)
                or _ref_exists(git, repo_path, "refs/heads/" + base)):
            say("la rama de integración %s no existe en este repo (%s); dime la base con --base <rama>"
                % (base, decided["source"]))
            return 2
        remote_code, _ = git(repo_path, "rev-parse", "--verify", "--quiet",
                             "refs/remotes/origin/" + base)
        start_point = "origin/" + base if remote_code == 0 else base
        if fetch_code != 0:
            using = ("uso origin/%s tal como estaba (puede estar desactualizado)" % base
                     if remote_code == 0 else "uso %s local" % base)
            say("no pude actualizar origin/%s: %s; %s" % (base, reason, using))
        brief = compose(base, start_point, "--base" if explicit else "the repo's default branch")
        try:
            created = client.worktree_create("id:" + repo_id, name, start_point, agent, model,
                                             brief, linear)
        except OrcaError as error:
            return _failed(say, error)
        workspace = oc.created_worktree_path_of(created)
        if not workspace:
            say("orca did not report the new worktree's path; no record written")
            return 126
        handle = oc.launch_handle_of(created)
        code, sha = git(workspace, "rev-parse", "HEAD")
        if code != 0 or not sha.strip():
            say("cannot read HEAD of %s: not a git checkout?" % workspace)
            return 126
        base_sha = sha.strip()

    # 5. Record, only after Orca succeeded
    record = quick.new_record(repo_name, workspace, base, base_sha, agent, model,
                              sentence, linear, now(), allow_config=_guard.declared_paths(allow_config))
    record["policy_root"] = os.path.abspath(repo_path)  # whose ship.models the audit obeys
    if handle:
        record["terminal"] = handle  # where `rein quick answer` types the owner's answers
    record["outside_before"] = {p: v for p, v in outside_before.items() if p != os.path.realpath(workspace)}
    record["brief"] = brief  # what `rein quick resend` types again when a startup dialog swallowed it
    try:
        with record_lock(workspace):
            _write_record(workspace, record)
    except OSError as error:
        say("the agent started but %s could not be written in %s: %s"
            % (quick.RECORD, workspace, error))
        return 126
    code, _ = git(workspace, "check-ignore", "-q", quick.RECORD)
    if code != 0:
        say('add ".rein/" to %s' % _exclude_file(git, workspace))

    # 6. Report
    say("agent: %s" % agent)
    say("model: %s (requested; Orca does not report which one a Quick implementer runs)" % model)
    say("workspace: %s" % workspace)
    if handle:
        say("tab: %s" % handle)
    return 0


# --- close: `rein quick done` ------------------------------------------------

AUDIT_MAX_ROUNDS = 2
AUDIT_WAIT_SECONDS = 20 * 60
_CHECK_MS = 60000


def _load_record(workspace: str):
    """`(record, "")`, or `(None, why)` when it is missing or unusable."""
    path = os.path.join(workspace, quick.RECORD)
    if not os.path.isfile(path):
        return None, ("no quick task here (%s not found); start one with `rein quick`"
                      % quick.RECORD)
    try:
        with open(path, encoding="utf-8") as fh:
            record = json.load(fh)
    except (OSError, ValueError) as error:
        return None, "cannot read %s: %s" % (quick.RECORD, error)
    if not isinstance(record, dict) or not isinstance(record.get("base_sha"), str):
        return None, "%s has no base_sha: start the task again with `rein quick`" % quick.RECORD
    return record, ""


def _gate_notes(planned: dict, full_suite: bool, changed: list, cfg, commands: dict) -> list:
    notes = []
    info = planned.get("affected")
    if full_suite:
        notes.append("suite completa (`test`): el cambio toca rutas de riesgo y pasa a auditoría")
    elif not (commands.get("test") or commands.get("testOne")):
        notes.append("sin tests: el repo no define `test` ni `testOne`")
    elif info is not None and info["mode"] == "none":
        notes.append("sin tests relacionados")
    elif info is not None and info["mode"] == "full":
        if commands.get("test"):
            notes.append("se ejecutó la suite completa (`test`, más lenta): %s" % info["reason"])
        else:
            notes.append("hace falta la suite completa (%s) y el repo no define `test`" % info["reason"])
    elif info is not None:
        notes.append("%d tests afectados" % len(info.get("targets") or []))
    if len(changed) > cfg.large_change_files:
        notes.append("cambio grande (%d archivos, el aviso salta por encima de %d): "
                     "considera hacer un plan la próxima vez" % (len(changed), cfg.large_change_files))
    return notes


class _Slot:
    """A gate_run result entry with the attributes quick.verdict/summary read."""

    def __init__(self, entry: dict):
        self.slot = entry.get("slot") or ""
        self.outcome = entry.get("outcome") or ""
        self.exit_code = entry.get("exitCode")
        self.elapsed_ms = int(entry.get("elapsedMs") or 0)
        self.error = entry.get("error") or ""
        self.cached = bool(entry.get("cached"))
        self.zero_tests = entry.get("zeroTests") is True and self.outcome == "proves_nothing"


def _findings(workspace: str, change: str) -> list:
    return _gate.check_review(workspace, change).get("findings") or []


def _blocking(findings: list) -> list:
    return ["%s: %s" % (f["severity"], f["text"]) for f in findings if f["severity"] == "BLOCKING"]


def _approval_stands(workspace: str, change: str, changed: list, cfg, *, require_all=False) -> bool:
    """Require a current approval that covered the paths this gate depends on.

    `check_review` only re-hashes the files the review listed, so a risky file added after
    the approval would pass it unseen."""
    if not _gate.check_review(workspace, change).get("ok"):
        return False
    episode = _gate.latest_episode(workspace, change) or {}
    reviewed = {os.path.normpath(rel) for rel in (episode.get("reviewed_files") or {})}
    return all(os.path.normpath(path) in reviewed
               for path in changed if require_all or ship_decide.touches_risky([path], cfg.risky_paths))


def _last_blocking(workspace: str, record: dict, change: str) -> list:
    """The BLOCKING findings of the last CHANGES_REQUESTED review.

    Kept in the record when the verdict arrives (a later episode must not hide them); a
    record without them falls back to the latest episode."""
    kept = record.get("last_blocking")
    if isinstance(kept, list) and all(isinstance(line, str) for line in kept):
        return kept
    return _blocking(_findings(workspace, change))


def _wait_for_worker(client: OrcaClient, dispatch_id: str, clock: Callable[[], float]):
    """`(kind, value)`: `("done", outcome)`, `("question", body)` or `("timeout", outcome-or-None)`.

    Messages from other dispatches are acked and ignored. `timeout` carries what
    `worker-show` proves after the 20 minutes (a finished worker whose message
    was missed), or None while it still runs."""
    deadline = clock() + AUDIT_WAIT_SECONDS
    while True:
        res = client.check(wait=True, timeout_ms=_CHECK_MS)
        outcome, question = None, None
        for message in oc.messages_of(res):
            payload = oc.payload_of(message)
            if str(payload.get("dispatchId") or "") != dispatch_id:
                continue
            if message.get("type") == "worker_done":
                outcome = str(payload.get("outcome") or "failed")
            elif message.get("type") in ("question", "escalation") and question is None:
                question = str(message.get("body") or "").strip() or "(sin texto)"
        delivery = oc.delivery_id_of(res)
        if delivery:
            client.check(wait=False, ack=delivery)
        if question is not None and outcome is None:
            return "question", question
        if outcome is not None:
            return "done", outcome
        if clock() >= deadline:
            return "timeout", ship.settled_outcome(client.worker_show(dispatch_id))


def _stop_worker(client: OrcaClient, dispatch_id: str, say: Callable[[str], None]) -> None:
    """Stop the audit worker like `ShipDriver.stop_worker`; release it only once Orca proves it ended."""
    try:
        client.worker_stop(dispatch_id)
    except OrcaError:
        pass  # it may already have exited; the look below decides
    try:
        confirmed = ship.settled_outcome(client.worker_show(dispatch_id)) is not None
    except OrcaError:
        confirmed = False
    if not confirmed:
        say("audit worker %s not confirmed stopped: check it in Orca" % dispatch_id)
        return
    try:
        client.worker_release(dispatch_id)
    except OrcaError as error:
        say("could not release %s: %s" % (dispatch_id, error.message))
    say("audit worker %s stopped" % dispatch_id)


def _stop_on_signal(client: OrcaClient, dispatch_id: str, say: Callable[[str], None]):
    """Handler for SIGTERM/SIGINT while the audit runs: stop the worker like a timeout, exit 126.

    A second signal while the first is still stopping the worker only exits."""
    state = {"stopping": False}

    def handler(signum, _frame):
        if not state["stopping"]:
            state["stopping"] = True
            say("interrupted (signal %d): stopping the audit worker" % signum)
            _stop_worker(client, dispatch_id, say)
        raise SystemExit(126)
    return handler


def _install_handler(handler) -> dict:
    """Install `handler` for SIGTERM and SIGINT; the previous handlers, to give back."""
    previous = {}
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            previous[sig] = signal.signal(sig, handler)
        except (ValueError, OSError):
            pass  # not the main thread: there is nothing to hook
    return previous


def _restore_handlers(previous: dict) -> None:
    for sig, old in previous.items():
        signal.signal(sig, signal.SIG_DFL if old is None else old)


def _audit_guard(before: dict, workspace: str, record: dict, accept_outside: bool, say, accept=None) -> tuple:
    """`(problems, pending, broken)`: what the auditor did that the guard forbids since `before`
    (`_audit_snapshot`): protected config it edited, anything written outside its worktree. The same
    checks as for the agent's own work, with the same exits: `accept` (the owner's `--accept-path` /
    `--accept-commit`, matched against this baseline, whose unmatched names `done`'s own guard reports)
    and `--accept-outside`; reverting also clears it."""
    if before.get("error"):
        return [], [], before["error"]
    problems, broken = _guard.run_guard(_guard.config_drift, before["config"], workspace, record["base_sha"])
    outside, pending, _accepted, broken2 = _outside_verdict(dict(record, outside_before=before["outside"]),
                                                            accept_outside, say, accept, unmatched=False)
    return problems + outside, pending, broken or broken2


def _audit_snapshot(workspace: str, record: dict, resolved: dict) -> dict:
    """Before the auditor starts: the protected config as it is, and the watched checkouts as they are,
    each with exactly the ignores it had when the task started (never another repo's, never widened)."""
    try:
        config = _guard.config_snapshot(workspace, record["base_sha"], resolved)
    except Exception as exc:  # noqa: BLE001 -- a look it cannot take is a guard that could not run
        return {"error": "guard could not run: %s: %s" % (type(exc).__name__, exc)}
    seen = record.get("outside_before") or {}
    frozen = {real: list(snap.get("ignore") or []) for real, snap in seen.items() if isinstance(snap, dict)}
    return {"config": config, "outside": _guard.outside_snapshot(list(seen), ignore_for=frozen)}


def _has_checkout(root: str) -> bool:
    """False for a bare repository's folder: its flow.config.json is in no checkout there."""
    try:
        done = subprocess.run(["git", "rev-parse", "--is-inside-work-tree"], cwd=root,
                              capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0 and done.stdout.strip() == "true"


def _main_checkout(workspace: str) -> str:
    """The checkout a linked worktree belongs to; `workspace` itself when it is not one."""
    try:
        done = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=workspace,
                              capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return workspace
    common = done.stdout.strip()
    main = os.path.dirname(common)
    if done.returncode or os.path.basename(common) != ".git":
        return workspace
    return main if _has_checkout(main) else workspace


def _audit(workspace: str, record: dict, changed: list, limits: dict, client: OrcaClient,
           clock: Callable[[], float], say: Callable[[str], None], accept_outside: bool = False,
           brake_percent: float = 90.0, task_base: str = "", models: dict | None = None,
           strict: bool = False) -> int:
    """One audit round over `changed`; the exit code of `done` (0 approved)."""
    name = os.path.basename(workspace)
    change = "quick-" + name
    rounds = int(record.get("audit_rounds") or 0)
    pick, allowed = quick.reviewer_choice(limits, brake_percent, models)
    if pick is None:
        for provider in ('claude', 'codex'):
            reason = quota.brake_reason(limits, provider, brake_percent)
            if reason:
                say(reason)
        say("reviewer quota is unknown or limited: the audit cannot run; try again later "
            "or ask the owner to review the diff")
        return 126
    profile = _roles.profile("reviewer", ship.PLUGIN)
    if not profile["ok"]:
        say(profile["error"])
        return 126
    repo = str(record.get("repo") or "")
    spec = ship.build_audit_spec(
        {"why": record.get("sentence") or ""}, {workspace: changed}, profile["text"], workspace, change,
        env_lines={workspace: _gate_env.export_lines(_gate_env.for_worktree(workspace, repo=repo))},
        gate_commands={workspace: ship.audit_gate_command(workspace, repo, task_base=task_base)},
        owner_decisions=quick.owner_decisions(record), audit_base=str(record.get("base_sha") or ""))
    baseline = ship._episode_stamp(_gate.latest_episode(workspace, change))
    # The auditor is a reviewer: it must not write outside its worktree or edit protected config.
    # Looked at now, compared when it ends (an APPROVED recorded after a breach is never green).
    guard_before = _audit_snapshot(workspace, record, _detect.resolve(workspace, facts=False))
    client.run_create("rein quick %s" % name)
    task_id = oc.task_id_of(client.task_create(
        spec, "rein quick audit %s round %d" % (name, rounds + 1), []))
    started = client.worker_start(task_id, worktree="path:" + workspace, agent=pick[0], model=pick[1])
    dispatch_id = oc.dispatch_id_of(started)
    launch = oc.effective_launch_of(started)
    agent, model = str(launch.get("agent") or pick[0]), str(launch.get("model") or "")
    if not quota.authorized(allowed or ([pick] if strict else []), agent, model, strict):
        _stop_worker(client, dispatch_id, say)
        say("Orca launched %s/%s for the audit, %s: stopped, and no "
            "verdict is taken" % (agent, model or "?", ship.refusal(strict, model)))
        return 126
    first = next((models[n][0] for n in ("auditRisky", "audit") if (models or {}).get(n)), quota.OPUS)
    say("audit round %d started on %s/%s (%s); %s%s; waiting up to %d minutes"
        % (rounds + 1, agent, model or pick[1], dispatch_id,
           ship.audit_words("risky:%s" % ("preferred" if tuple(pick) == tuple(first) else "alternative")),
           "" if model else "; model not verified: Orca did not report it", AUDIT_WAIT_SECONDS // 60))

    previous = _install_handler(_stop_on_signal(client, dispatch_id, say))
    try:
        kind, value = _wait_for_worker(client, dispatch_id, clock)
    except OrcaError:
        _stop_worker(client, dispatch_id, say)  # never leave the auditor running unattended
        raise
    finally:
        _restore_handlers(previous)
    if kind == "question":
        say("el auditor preguntó: %s" % value)
        _stop_worker(client, dispatch_id, say)
        return 126
    outcome = value
    if outcome is None:  # kind == "timeout" and the worker still runs
        say("the audit did not finish within %d minutes (not a verdict on the code)"
            % (AUDIT_WAIT_SECONDS // 60))
        _stop_worker(client, dispatch_id, say)
        return 126
    try:
        client.worker_release(dispatch_id)
    except OrcaError as error:
        say("could not release %s: %s" % (dispatch_id, error.message))

    episode = _gate.latest_episode(workspace, change)
    if outcome != "succeeded" or episode is None or ship._episode_stamp(episode) == baseline:
        say("the audit worker ended (%s) without recording a review episode in %s"
            % (outcome or "?", workspace))
        return 126
    found = str(episode.get("verdict"))
    problems, pending, broken = _audit_guard(guard_before, workspace, record, accept_outside, say)
    if problems or pending or broken:
        # Kept in the record: a later `done` checks it before any standing approval is reused.
        def keep(fresh):
            fresh["audit_breach"] = guard_before
        try:
            if not guard_before.get("error"):
                update_record(workspace, keep)
        except OSError as error:
            say("cannot update %s in %s: %s" % (quick.RECORD, workspace, error))
        say("the audit recorded %s, but it is not taken: Rein's guard says the auditor broke a rule" % found)
        for problem in problems:
            say("guard: %s" % problem)
        if any("wrote outside its worktree" in p for p in problems):
            say("if that is another session's work, not the auditor's, accept exactly it: "
                "`rein quick done --accept-path <checkout>/<path>` / `--accept-commit <sha>` (repeatable; "
                "each must be a real change there, and is logged); to re-audit instead, revert it first "
                "and run `rein quick done` again")
        if pending:
            say("not green: check that checkout (git log, git diff HEAD~..), revert what the auditor wrote "
                "there, then `rein quick done --accept-outside` to accept it as other activity")
        if broken:
            say("%s (not a verdict: fix the environment and run `rein quick done` again)" % broken)
        _gate_log.append(_gate_log.root_log_path(workspace), {
            "kind": "quick", "repo": str(record.get("repo") or ""), "base": record["base_sha"], "exit": 126 if broken and not (problems or pending) else 1,
            "slots": [], "note": "audit guard", "verdict": found,
            "guard": "; ".join(problems + pending + ([broken] if broken else []))[:600]})
        return 126 if broken and not (problems or pending) else 1
    if found == "APPROVED":
        say("audit: APPROVED")
        return 0
    if found == "CHANGES_REQUESTED":
        say("audit: CHANGES_REQUESTED")
        blocking = _blocking(_findings(workspace, change))
        for line in blocking:
            say(line)
        # Only a verdict of changes spends a round; the findings stay for the cap message. The record
        # is read again: the agent may have asked (or the owner answered) while the audit ran.
        def spend(fresh):
            fresh["audit_rounds"] = rounds + 1
            fresh["last_blocking"] = blocking
        record["audit_rounds"], record["last_blocking"] = rounds + 1, blocking
        try:
            update_record(workspace, spend)
        except OSError as error:
            say("cannot update %s in %s: %s" % (quick.RECORD, workspace, error))
        return 1
    say("the audit recorded an unknown verdict %r" % found)
    return 126


def _recheck_breach(workspace: str, record: dict, accept_outside: bool, say, accept=None) -> tuple:
    """`(problems, pending, broken)` of the auditor's rejection kept in the record (`audit_breach`), checked
    against the baseline taken before that auditor started. Cleared from the record only when clean.
    Run before ANY successful return of `done`: undoing the local work does not settle what the
    auditor did elsewhere."""
    breach = record.get("audit_breach")
    if not isinstance(breach, dict):
        return [], [], ""
    again, pending, broken = _audit_guard(breach, workspace, record, accept_outside, say, accept)
    if not (again or pending or broken):
        try:
            update_record(workspace, lambda fresh: fresh.pop("audit_breach", None) and None)
        except OSError as error:
            say("cannot update %s in %s: %s" % (quick.RECORD, workspace, error))
    return ["(audit) %s" % p for p in again], pending, broken


def _outside_verdict(record: dict, accept_outside: bool, say, accept=None, unmatched: bool = True) -> tuple:
    """`(problems, pending, accepted, broken)` of the other checkouts since this quick started.
    `pending` could hide the agent's write and is red until `accept_outside`; `accepted` is what the
    owner took as other activity, or named by path/commit (`accept`: the changes that really happened
    and are another session's; each must exist now, and is logged with its fingerprint). Warnings are
    told, not returned."""
    doubts, held, named = [], [], []
    problems, broken = _guard.run_guard(_guard.outside_changes, record.get("outside_before") or {},
                                        warnings=doubts, unresolved=held, accept=accept, accepted=named)
    if accept and not broken and unmatched:
        problems += _guard.unmatched_accepts(accept, named)
    for doubt in doubts:  # not provably this agent's: told, not failed
        say("guard warning: %s" % doubt)
    pending, accepted = [], []
    for item in named:
        text = "%s %s in %s%s" % (item["kind"], item["id"][:12] if item["kind"] == "commit" else item["id"],
                                  item["checkout"],
                                  " (%s)" % item["fingerprint"] if item.get("fingerprint") else
                                  (" (%s)" % item["note"] if item.get("note") else ""))
        accepted.append(text)
        say("guard: accepted by the owner, by name: %s" % text)
    for item in held:
        if accept_outside:
            accepted.append(item)
            say("guard: accepted by the owner: %s" % item)
        else:
            pending.append(item)
            say("guard: UNRESOLVED: %s" % item)
    return problems, pending, accepted, broken


def _deliver(workspace: str, state: str, say: Callable[[str], None]) -> None:
    """Record and say where the quick change is (delivery.py); a record that cannot be written
    is said, never a failure of the verdict."""
    try:
        update_record(workspace, lambda live: live.update(delivery=state))
    except OSError as error:
        say("could not record the delivery state: %s" % error)
    say("delivery: %s" % _delivery.label(state))


def _hand_off(workspace: str, base: str, change: str, say: Callable[[str], None]) -> int:
    """After an approval: queue it when there is a handoff; `queued` only once the queue took it."""
    if not _ready.enqueue(workspace, base, change, workspace, say):
        _deliver(workspace, "reviewed", say)
        return 126
    _deliver(workspace, "queued" if base else "reviewed", say)
    return 0


def done_quick(*, cwd: str = ".", client: OrcaClient, run=verify.run_one,
               clock: Callable[[], float] = time.time, env: dict = os.environ,
               say: Callable[[str], None] = print, accept_outside: bool = False,
               accept_paths=(), accept_commits=(), accept_hooks=()) -> int:
    # 1. The workspace and its record
    code, top = run_git(cwd, "rev-parse", "--show-toplevel")
    workspace = top.strip()
    if code != 0 or not workspace:
        say("%s is not inside a git checkout" % os.path.abspath(cwd))
        return 126
    record, problem = _load_record(workspace)
    if record is None:
        say(problem)
        return 2
    accept = {"paths": [os.path.abspath(p) for p in accept_paths],
              "commits": [c.lower() for c in accept_commits]} if (accept_paths or accept_commits) else None
    hooks = [h.lower() for h in accept_hooks]
    # The agent is done, so the worktree's setup is too: its idle "Setup" tab can go.
    oc.close_idle_setup_tabs(client, workspace, say=say)

    # 2. What changed
    try:
        changed = ship.changed_files(workspace, record["base_sha"])
    except RuntimeError as error:
        say("cannot list the changes in %s since %s: %s" % (workspace, record["base_sha"], error))
        return 126
    if not changed:
        # No local diff proves nothing about the other checkouts: the outside guard still speaks.
        problems, pending, accepted, broken = _outside_verdict(record, accept_outside, say, accept)
        again, again_pending, broken3 = _recheck_breach(workspace, record, accept_outside, say, accept)
        problems, pending, broken = problems + again, pending + again_pending, broken or broken3
        code = 126 if broken and not (problems or pending) else (1 if problems or pending else 0)
        for problem in problems:
            say("guard: %s" % problem)
        if problems or pending or accepted or broken:
            entry = {"kind": "quick", "repo": str(record.get("repo") or ""), "base": record["base_sha"],
                     "exit": code, "slots": [], "note": "nothing changed locally"}
            if problems or pending or broken:
                entry["guard"] = "; ".join(problems + pending + ([broken] if broken else []))[:600]
            if accepted:
                entry["guardAccepted"] = "; ".join(accepted)[:600]
            _gate_log.append(_gate_log.root_log_path(workspace), entry)
        if pending:
            say("not green: restoring the local work does not settle what was written outside it; check that "
                "checkout (git log, git diff HEAD~..), revert what the agent wrote there, then "
                "`rein quick done --accept-outside` to accept it as other activity")
        if broken:
            say("%s (not a verdict: fix the environment and run `rein quick done` again)" % broken)
        if code == 0:
            say("nothing changed since the task started")
        return code

    # 3. Light gate: lint, typecheck and the tests the change reaches (gate_run's task tier,
    # the same as a ship task), cheap first and stopping at the first that fails. A change
    # that goes to the audit runs the full suite instead of the affected tests.
    resolved = _detect.resolve(workspace, facts=False)
    cfg = ship_decide.ShipConfig.from_flow_config(resolved)
    # Who may audit is the launching checkout's policy: an untracked config is not in this worktree.
    saved = record.get("policy_root")
    policy = ship.launch_config(saved if isinstance(saved, str) and _has_checkout(saved)
                                else _main_checkout(workspace))
    if policy.models_errors:
        for line in policy.models_errors:
            say(line)
        return 126
    repo = str(record.get("repo") or "")
    gate_vars = _gate_env.for_worktree(workspace, repo=repo, resolved=resolved)
    commands = resolved.get("commands") or {}
    change = "quick-" + os.path.basename(workspace)
    rounds = int(record.get("audit_rounds") or 0)
    risky = quick.needs_audit(changed, cfg)
    handoff, handoff_why = ((), "a risky change is audited and gated here") if risky else \
        _ready.resolve(workspace, record["base_sha"])
    handoff_base = record["base_sha"] if handoff else ""
    if not risky and not handoff:
        say("integration handoff unavailable (%s)" % handoff_why)
    if not risky and not handoff and record.get("integration_handoff"):
        say("integration handoff pending: the approved handoff is unavailable (%s)" % handoff_why)
        return 126
    needs_review = risky or bool(handoff)
    approved = needs_review and _approval_stands(workspace, change, changed, cfg, require_all=bool(handoff))
    pending = needs_review and not approved and rounds < AUDIT_MAX_ROUNDS
    # New files are usually the change itself (a new test is the commonest quick task).
    # Impact planners that refuse untracked inputs, such as proxima-api's Fast CI plan,
    # would otherwise fall back to a full selection. The marks last only for the gate.
    marked = track_new_files(workspace, changed)
    try:
        try:
            planned = _gate_run.plan(workspace, resolved, tier="task", changed=changed, base=record["base_sha"])
        except _gate_declared.ConfigError as error:  # a malformed gate.alwaysRun/areas/taskTest: not a verdict
            say("%s (not a verdict on the code: fix flow.config.json and run `rein quick done` again)" % error)
            return 126
        steps, skipped = list(planned["steps"]), dict(planned["skipped"])
        full_suite = risky and pending and bool(commands.get("test"))
        if full_suite:
            steps = [st for st in steps if st[0] != "test"] + [("test", commands["test"], commands["test"])]
            skipped.pop("test", None)
        history = repo if _gate_cache.is_git(workspace) else ""

        def budget(slot, configured):
            return _gate_run.step_budget(history, slot, configured, commands, cfg.gate_timeout_seconds)
        report = _gate_run.run_steps(workspace, steps, budget, env=gate_vars or None, run=run, cache=True,
                                     history_repo=history, skipped=skipped,
                                     prepare=_gate_env.prepare_command(resolved, workspace, repo),
                                     resolved=resolved)
    finally:
        untrack_new_files(workspace, marked)
    if _execution.admission_waiting(report["results"].values()):
        _gate_log.append(_gate_log.root_log_path(workspace), dict(
            _gate_log.summarize(report), kind="quick", repo=repo, base=record["base_sha"],
            exit=_execution.QUEUE_EXIT))
        say("Waiting for execution capacity. Run `rein quick done` again when capacity is available.")
        return _execution.QUEUE_EXIT
    results = [_Slot(e) for e in report["results"].values()]
    outputs = {e["slot"]: "\n".join(e.get("errorLines") or []) for e in report["results"].values()}
    outcome = quick.verdict(results)
    notes = _gate_notes(planned, full_suite, changed, cfg, commands)
    say(quick.summary(results, outputs, notes, audit_pending=pending))
    # The guard: the gate config untouched (unless the task asked for it) and every commit through
    # the repo's commit-msg hook. A breach is red, with its reason.
    unchecked, hook_accepted = [], []
    problems, broken = _guard.run_guard(_guard.check, workspace, record["base_sha"], resolved,
                                        _guard.declared_paths(record.get("allow_config") or []),
                                        accept_hooks=hooks, unchecked=unchecked, hook_accepted=hook_accepted)
    if hooks and not broken:
        problems += _guard.unmatched_hook_accepts(hooks, hook_accepted)
    outside, pending, accepted, broken2 = _outside_verdict(record, accept_outside, say, accept)
    problems += outside
    broken = broken or broken2
    # A rejection of the auditor kept from an earlier `done` is checked before any approval is reused.
    again, again_pending, broken3 = _recheck_breach(workspace, record, accept_outside, say, accept)
    problems += again
    pending = pending + again_pending
    broken = broken or broken3
    accepted = accepted + ["hook %s in %s (%s)" % (h["id"][:12], h["checkout"], h.get("note", "")) for h in hook_accepted]
    for h in hook_accepted:
        say("guard: accepted by the owner, by name: pre-commit hook of commit %s" % h["id"][:12])
    for item in unchecked:  # not provably wrong, not provably right: the owner ran it by hand or it stays open
        say("guard: UNCHECKED: %s" % item["text"])
    for problem in problems:
        say("guard: %s" % problem)
    if unchecked:
        say("not green: run the repo's pre-commit hook on that commit by hand (in the worktree, with its "
            "dependencies), then `rein quick done --accept-hook <sha>` for each commit you checked")
    if problems and any("wrote outside its worktree" in p for p in problems):
        say("if that is another session's work, not the agent's, accept exactly it: "
            "`rein quick done --accept-path <checkout>/<path>` / `--accept-commit <sha>` (repeatable; "
            "each must be a real change there, and is logged)")
    if pending:
        say("not green: check that checkout (git log, git diff HEAD~..), revert what the agent wrote there, "
            "then `rein quick done --accept-outside` to accept it as other activity")
    if broken:
        say("%s (not a verdict on the code: fix the environment and run `rein quick done` again)" % broken)
    # Logged once the guard has spoken: the line keeps the verdict `done` actually gives.
    if outcome in ("red", "unproven") or ((problems or pending or unchecked) and outcome != "setup"):
        verdict_code = 1
    elif outcome == "setup" or broken:
        verdict_code = 126
    else:
        verdict_code = 0
    entry = dict(_gate_log.summarize(report), kind="quick", repo=repo, tier="task+full-suite" if full_suite else "task",
                 env=sorted(gate_vars), affected=planned.get("affected"), base=record["base_sha"], exit=verdict_code)
    if "declared" in planned:
        entry["declared"] = planned["declared"]
    if problems or pending or broken or unchecked:
        entry["guard"] = "; ".join(problems + pending + [u["text"] for u in unchecked]
                                   + ([broken] if broken else []))[:600]
    if accepted:
        entry["guardAccepted"] = "; ".join(accepted)[:600]  # the owner's explicit answer, kept for audit
    _gate_log.append(_gate_log.root_log_path(workspace), entry, root=workspace)
    if verdict_code:
        return verdict_code

    # 4. Audit when risk or an integration handoff requires independent approval.
    if not needs_review:
        _deliver(workspace, "implemented", say)
        return 0
    if handoff and not record.get("integration_handoff"):
        try:
            saved, reason = update_record(workspace, lambda live: live.update(integration_handoff=True))
        except OSError as error:
            saved, reason = None, str(error)
        if saved is None:
            say(f"integration handoff pending: {reason}")
            return 126
    if approved:  # an APPROVED review that still matches the files: nothing to launch
        say("auditoría vigente: aprobada")
        return _hand_off(workspace, handoff_base, change, say)
    if rounds >= AUDIT_MAX_ROUNDS:
        say("dos rondas de auditoría: decide tú. Último resultado:")
        for line in _last_blocking(workspace, record, change):
            say(line)
        return 1
    if not env.get("ORCA_TERMINAL_HANDLE"):
        say("the audit needs an Orca terminal (ORCA_TERMINAL_HANDLE is not set): "
            "run `rein quick done` from the agent's terminal, not an Orca chat")
        return 126
    try:
        limits = quota.checked_limits({"result": client.account_list()})
    except OrcaError:
        limits = quota.checked_limits({})  # unusable observations cannot authorize an audit
    try:
        options = {"task_base": handoff_base} if handoff_base else {}
        status = _audit(workspace, record, changed, limits, client, clock, say, accept_outside,
                        brake_percent=cfg.brake_percent, models=policy.models,
                        strict=policy.require_reported_model, **options)
        return _hand_off(workspace, handoff_base, change, say) if status == 0 else status
    except OrcaError as error:
        return _failed(say, error)
    except OSError as error:
        say("cannot update %s in %s: %s" % (quick.RECORD, workspace, error))
        return 126
