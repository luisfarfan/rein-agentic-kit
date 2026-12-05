"""The resumable record of one `rein ship` run.

Pure data plus load/save: no Orca calls, no decisions. The driver saves after
every mutating call, so a re-run of `rein ship <change>` can continue from
exactly where an interrupted one stopped.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from dataclasses import asdict, dataclass, field, fields
from typing import Optional

import gate_log as _gate_log
import verify as _verify
from version import VERSION


class ShipStateCorrupt(Exception):
    """An existing ship-state file could not be read; it is left where it is, not discarded."""


@dataclass
class TaskState:
    id: str
    repo: str
    deps: list
    human_review: bool
    verification: str
    type: str
    status: str = "pending"
    # The plan's `Gate:` field ("full" runs every slot); "" = the gate its criterion needs.
    gate: str = ""
    # The plan's `Paths:` field: repo-relative globs of where the task writes. With
    # ship.lanesPerRepo > 1, tasks of one repo whose declarations are disjoint may run at once.
    paths: list = field(default_factory=list)
    # The plan declares a `Gate config:` for the task (it may change how every task is judged).
    gate_config: bool = False
    attempts: int = 0
    orca_task_id: str = ""
    dispatch_id: str = ""
    agent: str = ""
    model: str = ""
    started_at: float = 0.0
    last_failure: str = ""
    # failure_triage.signature of the last red: the same one twice in a row asks the owner instead of
    # starting yet another worker.
    failure_sig: str = ""
    # Consecutive reds of the SAME proven code defect, and what the last one is recognised by
    # (failure_triage.defect_ids): what ship.models.escalate counts. Another defect starts again at 1,
    # and a red that proves none at 0.
    code_reds: int = 0
    failing: list = field(default_factory=list)
    # The same code defect came back word for word: only a model of ship.models.escalate may take it next.
    needs_stronger: bool = False
    # That launch was chosen from ship.models.escalate: saved with `requested`, never by a decision
    # alone (a launch may not happen, or an earlier one be adopted instead).
    escalated: bool = False
    # The [agent, model] the last red was judged on, and whether that was an escalation: kept apart
    # from the next launch, which may be decided and never happen.
    failed_on: list = field(default_factory=list)
    failed_escalated: bool = False
    # This attempt's check already ran again by itself after an infrastructure failure (once per attempt).
    rechecked: bool = False
    # Why this task's check could not judge the code (a `task_gate` question is open); "" otherwise.
    # Survives a restart, so a lost question is asked again instead of becoming a new worker.
    check_blocked: str = ""
    # The [agent, model] choices ship.models allows this launch (saved before it); [] = no restriction.
    allowed: list = field(default_factory=list)
    # What the launch asked for ("agent/model", saved before it) and whether Orca reported that model:
    # "reported", "substituted", "unverified" (it named no model) or "refused". "" = not launched.
    requested: str = ""
    identity: str = ""
    # ship.requireReportedModel as it was for this launch.
    strict: bool = False
    # "agent/model" Orca launched outside ship.models: its result is never taken; "" otherwise.
    refused: str = ""
    # Worker starts attempted on this plan task. Every start consumes an Orca task,
    # so a re-dispatch creates a fresh one rather than reusing a spent task.
    dispatches: int = 0
    # The Orca task ids this task's Orca task was created depending on.
    orca_deps: list = field(default_factory=list)
    # The dispatch id whose stop Orca could not confirm; the owner's answer to that gate fences it.
    stop_unconfirmed: str = ""
    # An audit fix task's findings. Kept apart from `last_failure`, which a failed retry overwrites.
    audit_findings: str = ""
    # The Orca task a worker-start was sent for and not yet answered: a kill or a lost answer
    # leaves it set, and the next dispatch or resume looks for that worker before starting another.
    starting: str = ""
    # When the current worker was launched (0.0 = the next Tick stamps it), whether it has shown a
    # sign of work since (a worktree change or a question), and its worktree's HEAD at launch.
    # A worker with no sign for ship.stallMinutes opens a "stalled" gate.
    launched_at: float = 0.0
    active: bool = False
    launch_head: str = ""
    # The worktree HEAD when this task's FIRST worker was launched (kept across retries): the base its
    # task gate selects affected tests from, so earlier tasks' files in the shared worktree are not
    # re-selected. The guard and the repo gate keep the change's base.
    gate_base: str = ""
    # The dispatch whose "stalled" gate the owner answered: Orca's "parked on a prompt" evidence no
    # longer re-asks at once for it, only the stall window does.
    stall_answered: str = ""
    # guard.outside_snapshot of the other checkouts Orca knows, taken when the worker was launched:
    # what changed there by the time its task ends was written outside its worktree.
    outside_before: dict = field(default_factory=dict)
    # The `gate.outsideIgnore` globs of this task's repo and of the plan root as they were when the worker
    # was launched: the ignores the auditor's look at this task's worktree uses, never a config reread.
    own_ignore: list = field(default_factory=list)
    # The repo-relative files this task's attempts changed (each gate adds its attempt's): an audit
    # or gate fix task reuses the Verification of the tasks that touched the files it must fix.
    touched: list = field(default_factory=list)
    # What Orca aborted this task's start on (an agent's startup dialog, as Orca names it); "" when
    # nothing. While set, Rein probes with a fresh start now and then instead of asking again.
    # The launch snapshot of the other checkouts kept while an external write of this task is
    # rejected or unresolved: every retry is judged against it, so a new snapshot never makes that
    # write the baseline. Cleared when the task closes clean or the owner accepts it.
    outside_held: dict = field(default_factory=dict)
    blocked_dialog: str = ""
    # The terminal Rein opened for the owner with the agent in the worktree, to answer that dialog.
    unblock_terminal: str = ""
    # Starts Orca aborted on that dialog (spaces the probes out).
    probes: int = 0
    # The automatic wait of this task's gate for execution capacity (status "waiting"): `since`,
    # `attempts`, `next_at`, `reason` and the `inputs` (head, tree) it started on. Survives restarts.
    admission_wait: dict = field(default_factory=dict)
    # ship.lanesPerRepo > 1: the lane the task works (or last worked) in, "" = the repo's trunk
    # worktree; and the trunk commit that lane was started from for this task, the first commit of
    # what is merged back (`lane_base..lane head`).
    lane: str = ""
    lane_base: str = ""
    # Its lane work could not be merged (another task changed the same files first): it runs again
    # on the trunk, alone, starting from `lane_ref`, the ref that keeps the lane's commits.
    serial: bool = False
    # Its last start was in the trunk worktree: a red attempt there leaves its work in the trunk.
    trunk_attempt: bool = False
    # `{file: content id}` uncommitted in its worktree when that worktree was given to it (lanes only):
    # not the worker's unless changed since. `untracked_where` is that worktree.
    untracked_at_launch: dict = field(default_factory=dict)
    untracked_where: str = ""
    lane_ref: str = ""
    # The merge into the trunk being done (`head`, `trunk`, `ref`), so a driver killed mid-merge can
    # tell whether it happened; `blocked` while the owner decides about a merge that could not be done.
    landing: dict = field(default_factory=dict)
    # The candidate-level commands of this task's Verification (verification_scope.split) its gate
    # did not run: the repo gate runs them once, or the integration's certification owns them.
    # Set by each green gate verdict; never a pass of this task.
    deferred: list = field(default_factory=list)
    # The plan's Verification lines (plan.parse_tasks_md `verifications`) of a task that declares more than
    # one, a bare-path test target or a `[full]` line (verify.uses_verification_list); [] otherwise, and the
    # task is then judged by `verification` alone, as it always was.
    verifications: list = field(default_factory=list)


@dataclass
class ShipState:
    change: str
    plan_path: str
    run_id: str = ""
    tasks: dict = field(default_factory=dict)
    worktrees: dict = field(default_factory=dict)
    worktree_paths: dict = field(default_factory=dict)
    # `{repo: {lane: {"id": Orca worktree id, "path": path}}}`: the extra worktrees of each repo
    # (ship.lanesPerRepo > 1). `worktrees` keeps each repo's trunk, where the change is integrated.
    lanes: dict = field(default_factory=dict)
    # Lane worktrees taken out of use with something in them Rein will not touch: `{repo, lane, path, why}`.
    retired_lanes: list = field(default_factory=list)
    gates: dict = field(default_factory=dict)
    phase: str = "running"
    audit_rounds: int = 0
    audit_dispatch: str = ""
    implementer_agents: list = field(default_factory=list)
    # The agents Orca actually launched for implementation workers (it may swap the requested one).
    launched_agents: list = field(default_factory=list)
    # `ship.launchProfile: lean`: `{worktree path: launch_profile record}` of every worktree Rein put
    # the lean settings in, so it can put the owner's file back before the audit and at the end.
    launch_profiles: dict = field(default_factory=dict)
    forced_implementer: list = field(default_factory=list)
    changed_files: list = field(default_factory=list)
    # Stamped by the first Tick after StartAudit; 0.0 = not started / reset.
    audit_started_at: float = 0.0
    # Newest review episode present when the audit started; a verdict is only
    # accepted from a different (newer) one, so a resume cannot take a stale one.
    audit_baseline: str = ""
    # "", "approved", "rejected", "skipped" or "unapproved" (a task failed, so no audit could approve).
    audit_result: str = ""
    # Owner gates decide asked for that the driver has not yet created in Orca.
    pending_gates: list = field(default_factory=list)
    # The audit worktree: where the auditor records its verdict and where the
    # driver reads it. Never the plan repo's primary checkout.
    audit_root: str = ""
    # The [agent, model] choices ship.models allows the audit being started; [] = no restriction.
    audit_allowed: list = field(default_factory=list)
    # As TaskState.requested / identity / strict, for the audit being run.
    audit_requested: str = ""
    audit_identity: str = ""
    audit_strict: bool = False
    # A verdict of the reviewer `audit_basis` names was taken (not refused, held or skipped).
    audit_reviewed: bool = False
    # `audit_basis` as it was when that audit's start was saved: what adopting it restores.
    audit_start_basis: str = ""
    # Why that reviewer (ship_decide.audit_basis): "risky:preferred", "risky:alternative", "risky:pending"...
    audit_basis: str = ""
    # Exact base of each repo whose full gate is delegated to candidate integration.
    integration_bases: dict = field(default_factory=dict)
    # `{repo: sha}`: the worktree HEAD when the run first launched a worker in that repo -- where the
    # change starts. Kept for the delivery proof: once the change is integrated, the live base ref
    # contains the head, so it can no longer tell the change's commits from its base.
    change_bases: dict = field(default_factory=dict)
    # The guard's look at the worktrees and the other checkouts as the auditor started (see
    # Ship.audit_guard_snapshot). `audit_guard_held` keeps the baseline of an audit the guard
    # flagged, so a re-audit does not absorb the infraction into its "before".
    audit_guard_before: dict = field(default_factory=dict)
    audit_guard_held: dict = field(default_factory=dict)
    # The verdict an audit_guard gate holds: what "accept" turns back into.
    pending_verdict: dict = field(default_factory=dict)
    # The first quota snapshot of the run (`{provider: {window: pct|None}}`); usage deltas are measured from it.
    quota_before: dict = field(default_factory=dict)
    # Set by the brake's "pause": dispatch nothing new, exit once running workers settle.
    paused: bool = False
    # Audits the owner granted beyond maxAuditRounds (the "fix" answer of an exhausted audit).
    extra_audit_rounds: int = 0
    # The verdict that opened an audit_exhausted gate: what a "fix" answer turns into fix tasks.
    pending_findings: list = field(default_factory=list)
    pending_changed_files: list = field(default_factory=list)
    # The BLOCKING findings the latest fix round was started for; the re-audit verifies only these.
    previous_blocking: list = field(default_factory=list)
    # `{repo: HEAD sha}` of each worktree when the latest fix round started; the re-audit lists the commits since.
    fix_round_base: dict = field(default_factory=dict)
    # The Orca task an audit worker-start was sent for and not yet answered (see TaskState.starting).
    audit_starting: str = ""
    # Reviewer agents Orca refused to start for the audit; a retry picks another one.
    audit_excluded: list = field(default_factory=list)
    # The pid of the `rein ship` process that last ran this change: exact liveness for `rein watch`.
    driver_pid: int = 0
    # The full gate of each repo before an audit (phase "verifying"): "running", "passed",
    # "failed" (a GATE fix task is on it), "setup" (the owner is asked) or "skipped" (by the owner).
    repo_gates: dict = field(default_factory=dict)
    # Red full gates per repo in this run: past maxRetries the owner decides.
    repo_gate_fails: dict = field(default_factory=dict)
    # A red full gate whose failing tests are being run alone (RunRepoGate.recheck): kept until
    # the recheck says FAIL or INCONCLUSIVE, the gate passes, or a fix task takes it.
    repo_gate_reds: dict = field(default_factory=dict)
    # Repos whose full gate already ran again by itself after an infrastructure failure.
    repo_rechecked: list = field(default_factory=list)
    # `{repo: wait}` of each full gate waiting for execution capacity (repo_gates "waiting"), as
    # TaskState.admission_wait, plus the `recheck` it re-runs.
    repo_waits: dict = field(default_factory=dict)
    # Why ready tasks are held back: "<ids> waiting for a host worker slot (n/N in use by: ...)"; "" none.
    host_wait: str = ""
    # The audit held for a host worker slot (status, not a question); "" none.
    audit_host_wait: str = ""
    # The owner answered "continue" to an unusable host worker registry: no host cap for this run.
    host_cap_off: bool = False
    # Where the change is (delivery.py): implemented -> reviewed -> queued -> verifying -> integrated
    # -> published; "" before every task is done. `delivery_repos` = {repo: {"state", "detail"}};
    # `delivery_heads` = {repo: the worktree HEAD at the end}, the commits an ancestry proof checks.
    delivery: str = ""
    delivery_repos: dict = field(default_factory=dict)
    delivery_heads: dict = field(default_factory=dict)
    # Every gate the owner resolved: `{gate, kind, task_id, question, answer}`. The auditor reads
    # them as binding, so it never asks the owner again what they already decided.
    owner_decisions: list = field(default_factory=list)
    # `{repo: [command]}`: candidate-level Verification commands nobody ran in this run because
    # the repo's gate is scoped by gate.integrationReady: the certification runs them. Not passed.
    certification_deferred: dict = field(default_factory=dict)
    # Deferred checks of a repo whose gate the owner skipped: never run, never passed.
    deferred_unrun: dict = field(default_factory=dict)


def state_path(repo_root: str, change: str) -> str:
    """One file per change: `<root>/.rein/ship/<change>.json`.

    A second change shipped from the same plan repo must never pick up (or
    overwrite) the first one's Run.
    """
    return _gate_log.ship_state_path(repo_root, change)


# -- the owner's answers: `rein answer` from a terminal Orca fences queues them here ------------

def answers_dir(repo_root: str, change: str) -> str:
    """`<root>/.rein/ship/<change>.answers/`, next to the state file."""
    return state_path(repo_root, change)[: -len(".json")] + ".answers"


def _answer_file(repo_root: str, change: str, gate_id: str) -> str:
    return os.path.join(answers_dir(repo_root, change), re.sub(r"[^A-Za-z0-9._-]", "_", gate_id) + ".json")


# The queued control that stops automatic capacity waits (`rein ship <change> --stop-wait`): its
# resolution is "task:<id>", "repo:<name>" or "all". Not an Orca gate: the driver applies it.
STOP_WAIT = "stop-wait"


def write_answer(repo_root: str, change: str, gate_id: str, resolution: str, now: float) -> str:
    path = _answer_file(repo_root, change, gate_id)
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".answer.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"gate": gate_id, "resolution": resolution, "at": now}, fh)
            fh.write("\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return path


def read_answers(repo_root: str, change: str) -> list:
    """Every well-formed queued answer; anything else is left alone for the owner."""
    directory = answers_dir(repo_root, change)
    try:
        names = sorted(n for n in os.listdir(directory) if n.endswith(".json"))
    except OSError:
        return []
    found = []
    for name in names:
        try:
            with open(os.path.join(directory, name), encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and isinstance(data.get("gate"), str) and data["gate"] \
                and isinstance(data.get("resolution"), str):
            found.append(data)
    return found


def drop_answer(repo_root: str, change: str, gate_id: str) -> None:
    try:
        os.unlink(_answer_file(repo_root, change, gate_id))
    except OSError:
        pass


def parse_paths(value) -> list:
    """The globs of a `Paths:` field: separated by commas or spaces, backticks dropped."""
    if isinstance(value, list):
        items = value
    else:
        # Commas inside braces (`src/{a,b}/**`) belong to the glob.
        items = re.split(r"(?:[,\s]+)(?![^{]*\})", str(value or ""))
    out = []
    for item in items:
        glob = str(item).strip().strip("`").strip()
        if glob and glob.lower() not in ("none", "n/a", "-") and glob not in out:
            out.append(glob)
    return out


def _task_state(task: dict, default_repo: str) -> TaskState:
    return TaskState(
        id=task["id"],
        repo=task.get("repo") or default_repo,
        deps=list(task.get("dependsOn") or []),
        human_review=bool(task.get("humanReview")),
        verification=task.get("verificationRaw") or task.get("verification") or "",
        type=task.get("type") or "",
        status="done" if task.get("checked") else "pending",
        gate=str(task.get("gate") or ""),
        paths=parse_paths(task.get("paths")),
        gate_config=bool(task.get("gateConfig")),
        verifications=_verification_lines(task),
    )


def _verification_lines(task: dict) -> list:
    """The task's Verification lines when execution must read them all (verify.uses_verification_list), else []."""
    entries = task.get("verifications")
    if not isinstance(entries, list) or not _verify.uses_verification_list(entries):
        return []
    return [{k: e.get(k) for k in ("raw", "kind", "command", "targets", "tier")} for e in entries
            if isinstance(e, dict)]


def from_plan(plan: dict, default_repo: str, change: str = "") -> ShipState:
    """`change` is the name the owner asked to ship; it wins over the plan's own header."""
    state = ShipState(change=change or plan.get("change") or "", plan_path=plan.get("path") or "")
    for task in plan.get("tasks") or []:
        state.tasks[task["id"]] = _task_state(task, default_repo)
    return state


def reconcile(state: ShipState, plan: dict, default_repo: str) -> ShipState:
    """Fold the current plan into a saved state, in place, and return it.

    Existing tasks keep their runtime fields (status, dispatch, attempts); a
    task now ticked in the plan becomes `done`; new tasks are added `pending`
    (or `done` when already ticked). Tasks that vanished from the plan are
    kept: their Orca work already exists. Plan-derived fields of tasks not yet
    started are refreshed so an edited plan takes effect.
    """
    state.plan_path = plan.get("path") or state.plan_path
    for task in plan.get("tasks") or []:
        existing = state.tasks.get(task["id"])
        if existing is None:
            state.tasks[task["id"]] = _task_state(task, default_repo)
            continue
        if task.get("checked"):
            existing.status = "done"
        elif existing.status == "pending":
            fresh = _task_state(task, default_repo)
            existing.repo = fresh.repo
            existing.deps = fresh.deps
            existing.human_review = fresh.human_review
            existing.verification = fresh.verification
            existing.verifications = fresh.verifications
            existing.type = fresh.type
            existing.gate = fresh.gate
            existing.paths = fresh.paths
            existing.gate_config = fresh.gate_config
    return state


def save(state: ShipState, path: str) -> None:
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".ship-state.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            # Not a dataclass field: the REIN that last wrote the file. `_known` drops it on load,
            # which is also how an older REIN reads a file that carries it.
            json.dump({**asdict(state), "reinVersion": VERSION}, fh, indent=2, sort_keys=True)
            fh.write("\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _known(cls, data: dict) -> dict:
    names = {f.name for f in fields(cls)}
    return {k: v for k, v in data.items() if k in names}


def load(path: str) -> Optional[ShipState]:
    """The saved state; None only when no file exists. A pure read: it never touches the file.

    An existing file that cannot be parsed raises `ShipStateCorrupt` and stays where it is:
    silently starting fresh would create a second Run and orphan live workers, so a driver
    refuses until the owner repairs it. A read-only analysis once renamed sixteen state files
    through this function; moving one aside is `quarantine`, which only a writer calls.
    """
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        tasks = {
            tid: TaskState(**_known(TaskState, t))
            for tid, t in (data.get("tasks") or {}).items()
        }
        data = _known(ShipState, {**data, "tasks": tasks})
        return ShipState(**data)
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        raise ShipStateCorrupt(
            f"ship state unreadable ({exc}); kept at {path} (move it aside to start the run over)"
        ) from exc


def quarantine(path: str) -> str:
    """Move an unreadable state next to itself as `<name>.corrupt-<epoch>`; returns where it is now
    (`path` itself when it could not be moved). The explicit repair for `ShipStateCorrupt`:
    never call it from a read."""
    moved = f"{path}.corrupt-{int(time.time())}"
    try:
        os.replace(path, moved)
    except OSError:
        return path
    return moved
