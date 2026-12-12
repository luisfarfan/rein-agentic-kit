"""Quick lane driver: `rein quick "<sentence>"`.

Resolves the repo, picks the implementer by quota, checks the workspace,
launches the agent through Orca and writes the task's record (`record_path`). Every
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
import json
import os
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
import config_keys as _config_keys
import detect as _detect
import gate as _gate
import gate_cache as _gate_cache
import gate_declared as _gate_declared
import gate_env as _gate_env
import gate_log as _gate_log
import gate_run as _gate_run
import integration_ready as _ready
import guard as _guard
import orca_client as oc
import project_brief as _brief
import quick
import risk as _risk
import quota
import ship
import ship_decide
import ship_state as _ship_state
import status as _status
import verify
from orca_client import OrcaClient, OrcaError
from version import VERSION as REIN_VERSION

DEFAULT_MODELS = quota.DEFAULT_MODELS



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


def record_path(workspace: str) -> str:
    """The quick task's record: in the drivers' state folder for this workspace, never inside it. What
    `done` decides from (the base, the audit the driver ran) is not a file the agent's worktree holds."""
    return os.path.join(_ship_state.checkout_dir(workspace), "quick.json")


def report_path(workspace: str) -> str:
    """The agent's report as a file (`rein quick report`), next to the record."""
    return os.path.join(_ship_state.checkout_dir(workspace), "quick-report.md")


def has_record(workspace: str) -> bool:
    return os.path.isfile(record_path(workspace))


def _write_record(workspace: str, record: dict) -> None:
    """Replace the record atomically. Call it under `record_lock`, or through `update_record`."""
    folder = os.path.dirname(record_path(workspace))
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".quick.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({**record, "reinVersion": REIN_VERSION}, fh, indent=2)
            fh.write("\n")
        os.replace(tmp, record_path(workspace))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


@contextlib.contextmanager
def record_lock(workspace: str):
    """Hold the record's lock across processes (the agent's `ask`, the orchestrator's `watch`,
    `answer`, and `done`'s audit) for a whole read-modify-write."""
    fh = None
    if fcntl is not None:
        try:
            os.makedirs(os.path.dirname(record_path(workspace)), exist_ok=True)
            fh = open(record_path(workspace) + ".lock", "a")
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
    if here and has_record(here_path):
        say("%s already has a quick task: one per workspace; close it with `rein quick close %s` "
            "once it is committed" % (here_path, here_path))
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
    if cfg.config_errors:  # a removed or unknown key: nothing is launched
        for line in cfg.config_errors:
            say(line)
        return 126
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
        env_lines = ship.env_eval_lines(repo_name)
    def compose(integration: str, ref: str, source: str) -> str:
        """The agent's first message with the standing project brief of the checkout it will work in."""
        facts = _brief.gather(here_path if here else repo_path, integration, env_lines, ref, source)
        if here:  # the agent works in this very checkout: its uncommitted rule files are there
            for found in facts["rules"]:
                found["reaches"] = True
        return quick.build_brief(sentence, linear, quick.looks_like_bug(sentence), ship.worker_rein("quick"), env_lines,
                                 _guard.declared_paths(allow_config), _brief.render(facts))

    brief = ""
    # The checkouts this task can be blamed for, BEFORE the agent exists: its repo's (guard.watched_checkouts).
    # Every other checkout Orca knows belongs to someone else's session. `done` names what changed there (guard.outside_changes).
    # The workspace itself is not one of them (with --here it is a main checkout).
    outside_before = _guard.outside_snapshot(
        [p for p in _guard.watched_checkouts(repos, [repo_name])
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
                              sentence, linear, now(), allow_config=_guard.declared_paths(allow_config), here=here)
    record["policy_root"] = os.path.abspath(repo_path)  # whose ship.models the audit obeys
    if handle:
        record["terminal"] = handle  # where `rein quick answer` types the owner's answers
    record["outside_before"] = {p: v for p, v in outside_before.items() if p != os.path.realpath(workspace)}
    try:
        with record_lock(workspace):
            _write_record(workspace, record)
    except OSError as error:
        say("the agent started but its record %s could not be written: %s" % (record_path(workspace), error))
        return 126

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
    path = record_path(workspace)
    if not os.path.isfile(path):
        return None, "no quick task for %s; start one with `rein quick`" % workspace
    try:
        with open(path, encoding="utf-8") as fh:
            record = json.load(fh)
    except (OSError, ValueError) as error:
        return None, "cannot read %s: %s" % (path, error)
    if not isinstance(record, dict) or not isinstance(record.get("base_sha"), str):
        return None, "%s has no base_sha: start the task again with `rein quick`" % path
    return record, ""


def _gate_notes(planned: dict, changed: list, cfg, commands: dict) -> list:
    notes = []
    if not commands.get("test"):
        notes.append("sin tests: el repo no define `test`")
    for check in planned.get("covered") or []:
        notes.append("%s: lo cubre la certificación de la integración (gate.certifier), no se corrió aquí" % check)
    for check in planned.get("owed") or []:
        notes.append("OWED: `Verification [full]: %s` no es un comando ejecutable: nada puede darlo por pasado"
                     % check["command"])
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
        self.zero_tests = entry.get("zeroTests") is True and self.outcome == "proves_nothing"


def _findings(workspace: str, change: str) -> list:
    return _gate.check_review(workspace, change).get("findings") or []


def _blocking(findings: list) -> list:
    return ["%s: %s" % (f["severity"], f["text"]) for f in findings if f["severity"] == "BLOCKING"]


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
    confirmed, _detail = ship.stop_and_confirm(client, dispatch_id)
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
           strict: bool = False, gated_tree: str = "") -> int:
    """One audit round over `changed`; the exit code of `done` (0 approved).

    `gated_tree`: the tree identity `done`'s own certification checks just passed on, when they cover
    what the auditor's gate command runs; the brief then says that evidence stands."""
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
    repo = str(record.get("repo") or "")
    # This round's reviewer id, kept in the record (outside the worktree) before the auditor exists:
    # only an episode recorded under it is this audit's verdict.
    token = ship.audit_token()
    update_record(workspace, lambda fresh: fresh.update(audit_token=token, audit={}))
    spec = ship.build_audit_spec(
        {"why": record.get("sentence") or ""}, {workspace: changed}, ship.REVIEWER_PROFILE, workspace, change,
        env_lines={workspace: _gate_env.export_lines(_gate_env.for_worktree(workspace, repo=repo))},
        gate_commands={workspace: ship.audit_gate_command(workspace, repo, task_base=task_base, change=change)},
        owner_decisions=quick.owner_decisions(record), audit_base=str(record.get("base_sha") or ""),
        reviewer=token, gated_trees={workspace: gated_tree} if gated_tree else None)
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

    episode, review, why = ship.audit_verdict(workspace, change, outcome, token, str(record.get("base_sha") or ""))
    if episode is None:
        say(why)
        return 126
    found = str(episode.get("verdict"))
    update_record(workspace, lambda fresh: fresh.update(audit=ship.observed(episode, dispatch_id)))
    problems, pending, broken = _audit_guard(guard_before, workspace, record, accept_outside, say)
    if problems or pending or broken:
        # Kept in the record: a later `done` checks it before any standing approval is reused.
        def keep(fresh):
            fresh["audit_breach"] = guard_before
        try:
            if not guard_before.get("error"):
                update_record(workspace, keep)
        except OSError as error:
            say("cannot update %s: %s" % (record_path(workspace), error))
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
    if found == "APPROVED" and not review.get("ok"):
        say("the auditor recorded APPROVED, but it does not stand on the tree as it is now: %s"
            % (review.get("reason") or "the review is not current"))
        return 126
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
            say("cannot update %s: %s" % (record_path(workspace), error))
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
            say("cannot update %s: %s" % (record_path(workspace), error))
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


def _standing_approval(workspace: str, change: str, record: dict) -> bool:
    """An approval that still counts: the one an audit THIS driver launched recorded (kept in the record
    when its verdict was read), still the latest episode, and still current for the tree by the core's
    rule (gate.check_review). An episode nobody here dispatched -- one the implementer recorded -- is not it."""
    seen = record.get("audit") if isinstance(record.get("audit"), dict) else {}
    episode = _gate.latest_episode(workspace, change) or {}
    return (seen.get("verdict") == "APPROVED" and bool(seen.get("reviewer"))
            and episode.get("reviewer_actor") == seen.get("reviewer")
            and episode.get("reviewed_state_hash") == seen.get("reviewed_state_hash")
            and bool(_gate.check_review(workspace, change, record["base_sha"]).get("ok")))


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


def done_workspace(target: str, cwd: str, client: OrcaClient) -> tuple:
    """`(workspace, "")` for `rein quick done [<path or quick-<slug>>]`, or `("", why)`. With no target it
    is the checkout `cwd` is in."""
    if target and not os.path.isdir(target):
        try:
            listed = [str(w.get("path")) for w in client.worktree_list().get("worktrees") or []
                      if isinstance(w, dict) and w.get("path")]
        except OrcaError as error:
            return "", "orca could not list the worktrees to find %s: %s" % (target, error.message)
        named = [p for p in listed if os.path.basename(p.rstrip("/")) == target]
        if len(named) != 1:
            return "", "%s quick worktree named %s; pass its path" % ("no" if not named else "more than one", target)
        target = named[0]
    code, top = run_git(target or cwd, "rev-parse", "--show-toplevel")
    if code != 0 or not top.strip():
        return "", "%s is not inside a git checkout" % os.path.abspath(target or cwd)
    return top.strip(), ""


def done_quick(*, target: str = "", cwd: str = ".", client: OrcaClient, clock: Callable[[], float] = time.time,
               **options) -> int:
    """`rein quick done`. A green one (exit 0) is written down as `done_at`: a quick closed without it is
    `cancelled` (`rein quick close`)."""
    code = _done_quick(target=target, cwd=cwd, client=client, clock=clock, **options)
    if code == 0:
        workspace, _problem = done_workspace(target, cwd, client)
        if workspace and has_record(workspace):
            update_record(workspace, lambda live: live.update(done_at=clock()) or True)
    return code


def _gate_owes_nothing(workspace: str, change: str, repo: str, tree: str) -> bool:
    """`rein gate --repo <repo>`, run on `workspace` with no `--base`, would require no check that `tree` has
    not passed.

    `done` judges from the base its record keeps; that gate computes its own, and reads the policy and the plan
    there: it can require an area, or a `Verification` the change deleted, that `done` never ran, or have no
    base at all. `rein status` computes those same requirements, so it is the one that says."""
    try:
        found = _status.collect(workspace, change, repo=repo)  # the plan's tasks by the name that gate is given
    except Exception:  # what cannot be told proves nothing: the auditor runs its gate
        return False
    return (bool(found["base"]["sha"]) and found["tree"]["state"] == tree
            and found["verification"]["state"] == "passed")


def _done_quick(*, target: str = "", cwd: str = ".", client: OrcaClient, run=verify.run_one,
                clock: Callable[[], float] = time.time, env: dict = os.environ,
                say: Callable[[str], None] = print, accept_outside: bool = False,
                accept_paths=(), accept_commits=()) -> int:
    # 1. The workspace and its record
    workspace, problem = done_workspace(target, cwd, client)
    if not workspace:
        say(problem)
        return 126
    record, problem = _load_record(workspace)
    if record is None:
        say(problem)
        return 2
    # The verdict on the agent's work is not the agent's to ask for: not from its terminal, not from
    # inside the worktree it was given (a --here task has none of its own: there its terminal decides).
    refusal = _ship_state.worker_refusal(
        "rein quick done", env, cwd, [] if record.get("here") is True else [workspace], [record.get("terminal")])
    if refusal:
        say(refusal + ": `rein quick done %s`" % workspace)
        return 126
    problem = _config_keys.problem(_detect.resolve(workspace, facts=False))
    if problem:  # a removed or unknown key: no check can be chosen from it, and no verdict given
        say(problem)
        return 126
    accept = {"paths": [os.path.abspath(p) for p in accept_paths],
              "commits": [c.lower() for c in accept_commits]} if (accept_paths or accept_commits) else None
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

    # 3. The certification's checks, all of them (gate_run.requirements: the list `rein gate` runs and
    # `rein status` asks for), cheap first and stopping at the first that fails. The evidence is logged as
    # that gate's is, so a green `done` is a tree `rein status` stands for.
    resolved = _detect.resolve(workspace, facts=False)
    cfg = ship_decide.ShipConfig.from_flow_config(resolved)
    # Who may audit is the launching checkout's policy: an untracked config is not in this worktree.
    saved = record.get("policy_root")
    policy = ship.launch_config(saved if isinstance(saved, str) and _has_checkout(saved)
                                else _main_checkout(workspace))
    if policy.config_errors or policy.models_errors:
        for line in policy.config_errors + policy.models_errors:
            say(line)
        return 126
    repo = str(record.get("repo") or "")
    gate_vars = _gate_env.for_worktree(workspace, repo=repo, resolved=resolved)
    commands = resolved.get("commands") or {}
    change = "quick-" + os.path.basename(workspace)
    rounds = int(record.get("audit_rounds") or 0)
    review = _risk.read(_risk.base_config(workspace, record["base_sha"]) or resolved)  # the base's, not the change's
    risky = review["mode"] != "never" and (review["mode"] == "always" or quick.needs_audit(changed, review["extra"]))
    handoff, handoff_why = ((), "a risky change is audited and gated here") if risky else \
        _ready.resolve(workspace, record["base_sha"])
    handoff_base = record["base_sha"] if handoff else ""
    if not risky and not handoff:
        say("integration handoff unavailable (%s)" % handoff_why)
    if not risky and not handoff and record.get("integration_handoff"):
        say("integration handoff pending: the approved handoff is unavailable (%s)" % handoff_why)
        return 126
    needs_review = risky or bool(handoff)
    approved = needs_review and _standing_approval(workspace, change, record)
    pending = needs_review and not approved and rounds < AUDIT_MAX_ROUNDS
    base_cfg = _risk.base_config(workspace, record["base_sha"])
    doc = _gate_run.read_plan(workspace, resolved, change, base_cfg)
    try:
        planned = _gate_run.plan(workspace, resolved, base=record["base_sha"], doc=doc,
                                 repo=repo or _gate_env.repo_name_of(workspace),
                                 covers=_ready.certifier(base_cfg if isinstance(base_cfg, dict) else resolved)["covers"])
    except _gate_declared.ConfigError as error:  # a malformed gate.alwaysRun/areas/certifier: not a verdict
        say("%s (not a verdict on the code: fix flow.config.json and run `rein quick done` again)" % error)
        return 126
    history = repo if _gate_cache.is_git(workspace) else ""

    def budget(slot, configured):
        return _gate_run.step_budget(history, slot, configured, commands, cfg.gate_timeout_seconds)
    report = _gate_run.run_steps(workspace, planned["steps"], budget, env=gate_vars or None, run=run,
                                 history_repo=history, skipped=planned["skipped"],
                                 prepare=_gate_env.prepare_command(resolved, workspace, repo),
                                 resolved=resolved)
    report.update(_gate_run.context(resolved, base_cfg, "", record["base_sha"], doc, gate_vars), tier="full",
                  env=sorted(gate_vars), declared=planned["declared"])
    if planned.get("covered"):
        report["covered"] = planned["covered"]
    results = [_Slot(e) for e in report["results"].values()]
    outputs = {e["slot"]: "\n".join(e.get("errorLines") or []) for e in report["results"].values()}
    outcome = quick.verdict(results)
    notes = _gate_notes(planned, changed, cfg, commands)
    say(quick.summary(results, outputs, notes, audit_pending=pending))
    # The guard: the gate config untouched (unless the task asked for it) and every commit through
    # the repo's commit-msg hook. A breach is red, with its reason.
    problems, broken = _guard.run_guard(_guard.check, workspace, record["base_sha"], resolved,
                                        _guard.declared_paths(record.get("allow_config") or []))
    outside, pending, accepted, broken2 = _outside_verdict(record, accept_outside, say, accept)
    problems += outside
    broken = broken or broken2
    # A rejection of the auditor kept from an earlier `done` is checked before any approval is reused.
    again, again_pending, broken3 = _recheck_breach(workspace, record, accept_outside, say, accept)
    problems += again
    pending = pending + again_pending
    broken = broken or broken3
    for problem in problems:
        say("guard: %s" % problem)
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
    if outcome in ("red", "unproven") or ((problems or pending) and outcome != "setup"):
        verdict_code = 1
    elif outcome == "setup" or broken:
        verdict_code = 126
    else:
        verdict_code = 0
    entry = dict(_gate_log.summarize(report), kind="quick", repo=repo, base=record["base_sha"], exit=verdict_code)
    if problems or pending or broken:
        entry["guard"] = "; ".join(problems + pending + ([broken] if broken else []))[:600]
    if accepted:
        entry["guardAccepted"] = "; ".join(accepted)[:600]  # the owner's explicit answer, kept for audit
    _gate_log.append(_gate_log.root_log_path(workspace), entry)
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
            "run `rein quick done %s` from the orchestrator's Orca terminal, not an Orca chat" % workspace)
        return 126
    try:
        limits = quota.checked_limits({"result": client.account_list()})
    except OrcaError:
        limits = quota.checked_limits({})  # unusable observations cannot authorize an audit
    try:
        options = {"task_base": handoff_base} if handoff_base else {}
        # Only where `done`'s run is all the auditor's gate would ask for: no handoff (the auditor then runs a
        # task tier that ignores the certifier's `covers`), nothing left to a certifier, no render demand, and
        # `rein status` finds nothing missing.
        if (report.get("treeState") and not handoff_base and not planned.get("covered")
                and ship.renders_nothing(workspace)
                and _gate_owes_nothing(workspace, change, repo, report["treeState"])):
            options["gated_tree"] = report["treeState"]
        status = _audit(workspace, record, changed, limits, client, clock, say, accept_outside,
                        brake_percent=cfg.brake_percent, models=policy.models,
                        strict=policy.require_reported_model, **options)
        return _hand_off(workspace, handoff_base, change, say) if status == 0 else status
    except OrcaError as error:
        return _failed(say, error)
    except OSError as error:
        say("cannot update %s: %s" % (record_path(workspace), error))
        return 126
