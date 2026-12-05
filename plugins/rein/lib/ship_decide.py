"""The pure decision core of `rein ship`.

`decide(state, event, cfg)` answers one question: given the ship state and one
thing that just happened, what must the driver do next? It returns a new state
and a list of actions. It performs no I/O, reads no clock (time arrives as
`Tick.now`), uses no randomness and never mutates the state it is given, so
every rule is testable with a hand-built `ShipState`.

The driver owns everything with a side effect or an identifier it must obtain
from Orca: dispatch ids, Orca task ids, worktree ids and gate ids. It writes
those into the state it gets back (`dispatch_id`, `orca_task_id`, `worktrees`,
`worktree_paths`, `gates[gate_id] = {"task_id", "kind", "message_id"}`) before
the next event.
"""

from __future__ import annotations

import copy
import re
import time as _time
from dataclasses import dataclass, field
from fnmatch import fnmatch

import failure_triage as triage
import gate_run as _gate_run
import quota
import verification_scope as _vscope
from ship_state import ShipState, TaskState

_DEFAULT_RISKY = ["**/auth/**", "**/payments/**", "**/migrations/**"]
GATE_FAILURE_CAP = 6000  # a failed gate's detail: the real error lines, not a 2000-char tail
RECHECK_CAP = 5  # failing tests a red full gate reruns alone before it is called FAIL or INCONCLUSIVE
QUESTION_DETAIL = 1200   # how much of a failure an owner question quotes (Orca takes 2000)
_BUSY = ("running", "gating", "gated")  # statuses that hold a maxConcurrentWorkers slot
# A task waiting for execution capacity keeps its repo's worktree but no worker slot: nothing runs.
WAITING = "waiting"
# A lane task whose gate passed and whose commits wait to be merged into the repo's trunk worktree
# (ship.lanesPerRepo > 1). It is not done: its dependents wait until the merge has happened.
LANDING = "landing"
_HOLDS_REPO = _BUSY + (WAITING, LANDING)
# The most worktrees one repo may work in at once (its trunk and its lanes).
MAX_LANES = 8
# A gate the project's execution engine did not admit in time is re-run on its own: first after
# WAIT_FIRST_SECONDS, doubling up to WAIT_MAX_SECONDS, within ship.admissionWaitMinutes.
WAIT_FIRST_SECONDS = 30.0
WAIT_MAX_SECONDS = 300.0
_FIX_PREFIX = "AUDIT"
_GATE_FIX_PREFIX = "GATE"  # a fix task for a repo whose full gate was red before the audit
# Task-less owner gates that hold the audit: no audit may start behind one.
AUDIT_HOLDS = ("audit_failed", "audit_timeout", "audit_exhausted", "audit_guard", "setup")


# --- configuration ----------------------------------------------------------

def _positive_number(value) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and value == value and 0 < value < float("inf"))


@dataclass
class ShipConfig:
    claude_weekly_threshold: float = 60
    brake_percent: float = 90.0
    max_concurrent_workers: int = 3
    max_retries: int = 2
    max_audit_rounds: int = 2
    task_timeout_minutes: float = 45
    gate_timeout_seconds: float = _gate_run.DEFAULT_GATE_TIMEOUT_SECONDS
    large_change_files: int = 25
    stall_minutes: float = 10  # no sign of work this long after a launch asks the owner; 0 = never
    # How long a gate the execution engine did not admit is re-run automatically before the owner is
    # asked (with the diagnostic); 0 = ask at once.
    admission_wait_minutes: float = 120
    # Live agent workers on this host across every ship run (worker_leases.py); 0 = unlimited.
    # REIN_HOST_MAX_WORKERS overrides it.
    host_max_workers: int = 4
    # Seconds before the first fresh start that probes whether the owner has answered the dialog Orca
    # aborted a launch on; each further probe waits twice as long, up to 16 times this.
    trust_probe_seconds: float = 30
    # Where a human_review gate's review artifact goes, relative to the plan root ("" = the plan's own
    # change folder: openspec/changes/<change>/, else .rein/review/<change>/).
    review_dir: str = ""
    # What a Claude implementer worker's session loads: "default" (everything the owner's Claude has)
    # or "lean" (launch_profile.py: no user plugins, no tools a worker never uses). Auditors always
    # run on the default.
    launch_profile: str = "default"
    risky_paths: list = field(default_factory=lambda: list(_DEFAULT_RISKY))
    # Provider ids ("claude", "codex", "antigravity") never picked to audit: a project that allows only
    # some providers. Permanent, unlike the run's `audit_excluded` (Orca refusals), which a retry clears.
    audit_exclude: list = field(default_factory=list)
    # The `ship.auditExclude` entries that name no known provider (a typo excludes nothing): the
    # driver warns about them.
    audit_exclude_ignored: list = field(default_factory=list)
    # `ship.models`: authorized (agent, model) choices per responsibility, in order of preference; a
    # responsibility it leaves out keeps the built-in routing. With `models_errors`, nothing launches.
    models: dict = field(default_factory=dict)
    models_errors: list = field(default_factory=list)
    # `ship.requireReportedModel`: refuse a launch whose model Orca does not report, or is not the one
    # asked for (or listed). Off by default: Orca often names no model.
    require_reported_model: bool = False
    # `ship.lanesPerRepo`: how many worktrees of one repo may hold work at once -- its trunk (where
    # the change is integrated, gated and audited) plus lanes for tasks that declare disjoint
    # `Paths:`. 1 (the default) = one task at a time per repo, exactly as before.
    lanes_per_repo: int = 1
    override: tuple | None = None

    @classmethod
    def from_flow_config(cls, cfg: dict) -> "ShipConfig":
        """Read the `ship` block of flow.config.json; absent keys keep their defaults."""
        block = cfg.get("ship") if isinstance(cfg, dict) else None
        if not isinstance(block, dict):
            block = {}
        names = {
            "claudeWeeklyThreshold": "claude_weekly_threshold",
            "brakePercent": "brake_percent",
            "maxConcurrentWorkers": "max_concurrent_workers",
            "maxRetries": "max_retries",
            "maxAuditRounds": "max_audit_rounds",
            "taskTimeoutMinutes": "task_timeout_minutes",
            "largeChangeFiles": "large_change_files",
            "stallMinutes": "stall_minutes",
            "admissionWaitMinutes": "admission_wait_minutes",
            "hostMaxWorkers": "host_max_workers",
            "trustProbeSeconds": "trust_probe_seconds",
            "reviewDir": "review_dir",
            "launchProfile": "launch_profile",
            "riskyPaths": "risky_paths",
            "auditExclude": "audit_exclude",
            "lanesPerRepo": "lanes_per_repo",
        }
        kwargs = {"gate_timeout_seconds": _gate_run.gate_timeout_seconds(cfg)}  # one rule, shared with `rein gate`
        kwargs["models"], kwargs["models_errors"] = quota.parse_models(block.get("models"))
        strict = block.get("requireReportedModel", False)
        if isinstance(strict, bool):
            kwargs["require_reported_model"] = strict
        else:  # a restriction too: never read as off
            kwargs["models_errors"].append("ship.requireReportedModel must be true or false")
        for key, attr in names.items():
            value = block.get(key)
            if value is None:
                continue
            if attr == "brake_percent" and not (_positive_number(value) and value <= 100):
                continue
            if attr in ("stall_minutes", "admission_wait_minutes") and not (
                    (value == 0 and not isinstance(value, bool)) or _positive_number(value)):
                continue
            if attr == "trust_probe_seconds" and not _positive_number(value):
                continue
            if attr == "host_max_workers" and not (isinstance(value, int) and not isinstance(value, bool)
                                                   and value >= 0):
                continue
            if attr == "review_dir" and not (isinstance(value, str) and value.strip()):
                continue
            if attr == "launch_profile" and value not in ("default", "lean"):
                continue
            if attr == "lanes_per_repo" and not (isinstance(value, int) and not isinstance(value, bool)
                                                 and 1 <= value <= MAX_LANES):
                continue  # a bad value keeps one task per repo: never more parallelism than was meant
            if attr == "audit_exclude":
                value, kwargs["audit_exclude_ignored"] = parse_audit_exclude(value)
            kwargs[attr] = list(value) if attr == "risky_paths" else value
        return cls(**kwargs)


# The providers an audit can run on: what `ship.auditExclude` may name.
AUDIT_PROVIDERS = tuple(dict.fromkeys(m[0] for m in (quota.SONNET, quota.OPUS, quota.CODEX, quota.ANTIGRAVITY)))


def parse_audit_exclude(value) -> tuple:
    """`(excluded, ignored)` of a `ship.auditExclude` value: the known provider ids it names (lower-cased,
    in order, once each), and every entry that names none -- a typo must not pass for an exclusion."""
    if not isinstance(value, list):
        return [], [repr(value)]
    excluded, ignored = [], []
    for item in value:
        name = item.strip().lower() if isinstance(item, str) else ""
        if name in AUDIT_PROVIDERS:
            if name not in excluded:
                excluded.append(name)
        else:
            ignored.append(item if isinstance(item, str) else repr(item))
    return excluded, ignored


# --- events -----------------------------------------------------------------

@dataclass
class Tick:
    now: float
    limits: dict
    # Host worker slots free for this run (worker_leases.py); None = no host cap. `host_note` says
    # who holds them, for the status line of the tasks held back.
    host_free: object = None
    host_note: str = ""


@dataclass
class WorkerDone:
    dispatch_id: str
    outcome: str
    # What the worker's terminal shows it was waiting for when it failed (a startup dialog only a
    # person can answer, startup_dialog.py); "" when nothing was recognised.
    dialog: str = ""


@dataclass
class GateVerdict:
    task_id: str
    exit_code: int
    reason: str
    # The worker attempt the gate judged: a verdict for an earlier attempt (its gate ran on after
    # a timeout gate and a retry) must not judge the new one. "" = unknown, accepted.
    dispatch_id: str = ""
    # The repo-relative files the judged attempt changed (since its launch), whatever the verdict.
    touched: list = field(default_factory=list)
    # What the guard saw outside the worktree that could hide the worker's write but cannot be told
    # from other sessions' activity. A green verdict with any is held for the owner, never closed.
    unresolved: list = field(default_factory=list)
    # The guard rejected a write outside the worktree, or left one unresolved: the task keeps the
    # snapshot it was judged against (TaskState.outside_held) through its retries.
    outside_flagged: bool = False
    admission_waiting: bool = False
    # What the judged run saw of the worktree (`{"head", "tree"}`): an admission wait re-runs the same
    # gate later and says whether these changed meanwhile.
    inputs: dict = field(default_factory=dict)
    # failure_triage.check_kind of every red check, from the structured results (never parsed back
    # out of `reason`), plus "policy" when the guard rejected the change. None = no structured result.
    checks: list | None = None
    # failure_triage.defect_ids of the checks that proved the code red, and of no other.
    defects: list = field(default_factory=list)
    seconds: float | None = None  # how long the job took (run_events.py)
    # The candidate-level commands of the task's Verification the gate left out
    # (verification_scope.split): the repo gate runs them once, or the certification does.
    deferred: list = field(default_factory=list)


@dataclass
class Question:
    dispatch_id: str
    message_id: str
    text: str
    # The class the worker prefixed ("operational", "scope", "product"; "" = it gave none), and, for
    # an operational question the project brief answers exactly, that answer and where it came from.
    qclass: str = ""
    auto_reply: str = ""
    auto_source: str = ""
    auto_fact: str = ""


@dataclass
class GateResolved:
    gate_id: str
    resolution: str


@dataclass
class RepoGateVerdict:
    """The full gate of one repo (every gate slot, the whole suite) before the audit; or, with
    `recheck`, those failing tests run alone (0: every one passed alone, 1: some still fail)."""
    repo: str
    exit_code: int
    reason: str
    recheck: tuple = ()
    admission_waiting: bool = False
    inputs: dict = field(default_factory=dict)
    checks: list | None = None  # as GateVerdict.checks; None for a recheck
    seconds: float | None = None
    # Candidate-level commands this green gate did NOT run because the integration's certification
    # (gate.integrationReady) owns them. Recorded in ShipState.certification_deferred: not passed.
    deferred_to_certification: list = field(default_factory=list)


@dataclass
class WaitCancelled:
    """The owner stopped an automatic capacity wait (`rein ship <change> --stop-wait`): a task's
    (`task_id`) or a repo gate's (`repo`); both empty = every wait of the run."""
    task_id: str = ""
    repo: str = ""


@dataclass
class WorkerActivity:
    """What the driver saw of a running worker that has not shown a sign of work yet: `active` when
    its worktree changed; `waiting` is Orca's evidence that it is parked on a prompt only a person
    can answer (a trust or hooks-review dialog), "" when there is none."""
    dispatch_id: str
    active: bool
    waiting: str = ""
    # A startup dialog recognised on the worker's terminal (startup_dialog.py), in the owner's words.
    dialog: str = ""


@dataclass
class ChangesComputed:
    changed_files: list
    limits: dict = field(default_factory=dict)  # live quota, so the audit avoids a braked reviewer


@dataclass
class WorkerStopped:
    """The driver asked Orca to stop a worker and looked again.

    `confirmed` is true only when Orca reports the worker settled: a stop that
    was merely accepted is not proof that the worker exited.
    """
    task_id: str
    resolution: str
    confirmed: bool
    detail: str = ""


@dataclass
class ChangesFailed:
    """The driver could not list the changed files (a git failure), so nothing may be audited."""
    error: str


@dataclass
class Landed:
    """The driver tried to merge a lane task's commits into its repo's trunk worktree.

    `outcome`: "merged" (the lane head is now an ancestor of the trunk HEAD), "overlap" (work merged
    since the lane started changed the same files: not merged), "conflict" (git could not merge it:
    aborted, trunk untouched) or "blocked" (it could not be tried or verified: the owner decides).
    `ref` keeps the lane's commits whatever happens."""
    task_id: str
    outcome: str
    detail: str = ""
    ref: str = ""


@dataclass
class AuditVerdict:
    verdict: str
    blocking: int
    changed_files: list
    findings: list = field(default_factory=list)
    # What Rein's guard found the auditor did (wrote outside its worktree, edited protected config):
    # a verdict with any of it is never taken as given.
    guard: list = field(default_factory=list)


# --- actions ----------------------------------------------------------------

@dataclass
class Dispatch:
    task_id: str
    repo: str
    worktree: str  # "new-top-level" or "id:<worktree id>"
    agent: str
    model: str
    # The [agent, model] choices this launch was chosen from ([] = no restriction). The driver saves
    # them with the launch: an earlier start still to be adopted keeps its own.
    allowed: list = field(default_factory=list)
    escalated: bool = False  # `model` comes from ship.models.escalate
    # ship.lanesPerRepo > 1: the lane ("L1", ...) the task works in, "" = the repo's trunk worktree.
    # The driver creates the lane from the trunk's HEAD, or reuses it (reset to that HEAD unless the
    # task continues its own earlier attempt there).
    lane: str = ""


@dataclass
class RunGate:
    task_id: str
    unit_only: bool


@dataclass
class RunRepoGate:
    """Run the full gate of `repo`'s worktree and answer with RepoGateVerdict. With `recheck`, run
    only those failing tests, each alone (the project's testOne), instead of the whole suite."""
    repo: str
    recheck: tuple = ()
    # The deduplicated candidate-level commands the repo's done tasks deferred: run once after a
    # green local full gate, or left to the certification when the gate is scoped by the handoff.
    deferred: tuple = ()


@dataclass
class CloseTask:
    task_id: str


@dataclass
class Release:
    dispatch_id: str


@dataclass
class OpenGate:
    """Informational: decide asked for an owner gate.

    The durable channel is `state.pending_gates`, which `decide` fills in the
    same step; the driver creates each queued request in Orca and retries it
    until it exists. Executing this action does nothing.
    """
    task_id: str | None
    question: str
    options: list
    kind: str
    message_id: str = ""


@dataclass
class StopWorker:
    """Stop the task's worker and report back with `WorkerStopped(task_id, resolution, ...)`."""
    task_id: str
    dispatch_id: str
    resolution: str


@dataclass
class AbandonWorker:
    """Fence a worker whose exit Rein could not confirm, after the owner said they checked."""
    task_id: str
    dispatch_id: str


@dataclass
class ResendBrief:
    """Type the task's brief into its worker's terminal again (a startup dialog swallowed it)."""
    task_id: str
    dispatch_id: str


@dataclass
class Relay:
    message_id: str
    body: str


@dataclass
class Land:
    """Merge the lane task's commits into its repo's trunk worktree and answer with `Landed`."""
    task_id: str


@dataclass
class ComputeChanges:
    pass


@dataclass
class StartAudit:
    agent: str
    model: str
    allowed: list = field(default_factory=list)  # as in Dispatch


@dataclass
class Brake:
    reason: str


@dataclass
class Finish:
    pass


@dataclass
class Say:
    """A status line for the driver's output (an automatic wait, never a question)."""
    text: str


# --- audit model ------------------------------------------------------------

def _matches(path: str, pattern: str) -> bool:
    # "**/auth/**" must also catch a repo-relative "auth/x.py".
    return fnmatch(path, pattern) or fnmatch("/" + path, pattern)


def touches_risky(files: list, patterns: list) -> bool:
    """True when any of `files` matches any of the risky `patterns`."""
    return any(_matches(f, p) for f in files for p in patterns)


def _claude_usable(limits: dict, cfg: ShipConfig) -> bool:
    """Claude may review: its usage is under the brake and, when it was read at all, known.

    Unknown usage (Orca could not say) never routes work onto Claude. A caller that
    passes no limits at all gets the routing without any quota check."""
    if "claude" in limits and (limits.get("claude") or {}).get("weekly") is None:
        return False
    return not quota.brake_reason(limits, "claude", cfg.brake_percent)


def audit_model(changed_files: list, implementer_agents: list, cfg: ShipConfig,
                limits: dict | None = None, reaudit: bool = False, exclude=()) -> tuple:
    """The `(agent, model)` of `audit_choice`."""
    return audit_choice(changed_files, implementer_agents, cfg, limits, reaudit, exclude)[0]


def audit_choice(changed_files: list, implementer_agents: list, cfg: ShipConfig,
                 limits: dict | None = None, reaudit: bool = False, exclude=()) -> tuple:
    """Opus for risky or large changes; otherwise a reviewer under the brake, preferring
    a provider that did not implement. A re-audit (after a fix round) is never Opus: it
    only verifies the earlier findings. Opus obeys the brake like any reviewer, and Claude is
    never picked on unknown usage. When every reviewer is braked, the first one, so the
    caller can see the brake and ask the owner. `ship.models.audit` / `.auditRisky` replace those choices. Returns `((agent, model), the list it was chosen
    from)`, [] for the built-in choices; `("", "")` when no reviewer may run. `exclude`
    (the run's Orca refusals) adds to `cfg.audit_exclude` (ship.auditExclude), never replaces it."""
    limits = limits or {}
    exclude = set(exclude) | set(cfg.audit_exclude)
    claude = _claude_usable(limits, cfg) and "claude" not in exclude
    used = set(implementer_agents)
    demanding = _demanding(changed_files, cfg, reaudit)
    if demanding and cfg.models.get("auditRisky"):
        able = [m for m in cfg.models["auditRisky"] if m[0] not in exclude and (m[0] != "claude" or claude)
                and quota.availability(limits, m[0], cfg.brake_percent) == "available"]
        if able:
            return next((m for m in able if m[0] not in used), able[0]), cfg.models["auditRisky"]
        if not cfg.models.get("audit"):
            return ("", ""), []  # the list is a restriction: never the built-in reviewers
    elif demanding and claude and not cfg.models.get("audit"):
        return quota.OPUS, []
    preferred = cfg.models.get("audit")
    pool = [m for m in (preferred or (quota.SONNET, quota.CODEX)) if m[0] != "claude" or claude]
    if not preferred and (limits.get("antigravity") or {}).get("weekly") is not None and quota.ANTIGRAVITY[0] not in used:
        pool.append(quota.ANTIGRAVITY)  # a last resort, never reviewing its own work
    pool = [m for m in pool if m[0] not in exclude]  # Orca refused to start these
    if not pool:
        return ("", ""), []
    fresh = [m for m in pool if m[0] not in used]
    choices = fresh + [m for m in pool if m not in fresh]
    return quota.first_unbraked(choices, limits, cfg.brake_percent), preferred or []


def _demanding(changed_files: list, cfg: ShipConfig, reaudit: bool) -> bool:
    return not reaudit and (len(changed_files) > cfg.large_change_files
                            or touches_risky(changed_files, cfg.risky_paths))


def audit_basis(choice: tuple, changed_files: list, cfg: ShipConfig, reaudit: bool = False) -> str:
    """`"<risky|normal|reaudit>:<preferred|alternative|pending>"`: which audit this is, and whether
    `choice` is the first reviewer of its policy, another one it authorizes, or none at all."""
    demanding = _demanding(changed_files, cfg, reaudit)
    if demanding:
        first = (cfg.models.get("auditRisky") or cfg.models.get("audit") or [quota.OPUS])[0]
    else:
        first = (cfg.models.get("audit") or [quota.SONNET])[0]
    return "%s:%s" % ("risky" if demanding else "reaudit" if reaudit else "normal",
                      "pending" if not choice[0] else "preferred" if quota.authorized([first], *choice, strict=True)
                      else "alternative")


# --- helpers ----------------------------------------------------------------

def _implementer(state: ShipState, limits: dict, cfg: ShipConfig) -> tuple:
    if state.forced_implementer:
        return tuple(state.forced_implementer)
    return quota.choose_implementer(limits, cfg.claude_weekly_threshold, cfg.override, cfg.brake_percent,
                                    cfg.models.get("implement") or ())


ESCALATE_AFTER = 2  # consecutive reds of the same code defect: a worker already tried to fix it


def _stronger(state: ShipState, task: TaskState, cfg: ShipConfig) -> list:
    """The `ship.models.escalate` choices that would change something for `task`: never over the
    owner's `--agent`, nor the model that just failed (unless it was the escalation itself)."""
    if cfg.override is not None or state.forced_implementer:
        return []
    return [m for m in cfg.models.get("escalate") or ()
            if task.failed_escalated or not (task.failed_on and task.failed_on[0]  # no model known: all of that agent's
                                             and quota.authorized([m], *task.failed_on))]


def _escalated(state: ShipState, task: TaskState, limits: dict, cfg: ShipConfig):
    """The `ship.models.escalate` choice for a task whose same code defect survived a repair, else None.

    Opt-in, and only with measured capacity; the retry keeps the worktree and the last failure, so
    the stronger model continues the work."""
    if task.code_reds < ESCALATE_AFTER or not task.failing:  # an earlier REIN counted unrelated reds
        return None
    return next((m for m in _stronger(state, task, cfg)
                 if quota.availability(limits, m[0], cfg.brake_percent) == "available"), None)


def _worktree(state: ShipState, repo: str) -> str:
    wt = state.worktrees.get(repo)
    return "id:%s" % wt if wt else "new-top-level"


def _lane_worktree(state: ShipState, repo: str, lane: str) -> str:
    """A lane's Orca worktree, or "new-lane": the driver creates it from the trunk's HEAD."""
    wt = ((state.lanes or {}).get(repo) or {}).get(lane, {}).get("id")
    return "id:%s" % wt if wt else "new-lane"


def _holder(state: ShipState, dispatch_id: str):
    if not dispatch_id:
        return None
    for task in state.tasks.values():
        if task.dispatch_id == dispatch_id:
            return task
    return None


def _is_fix(task: TaskState) -> bool:
    return task.id.startswith(_FIX_PREFIX)


def _is_synthetic(task: TaskState) -> bool:
    """A task Rein made (an audit or full-gate fix): it has no checkbox in the plan."""
    return task.id.startswith((_FIX_PREFIX, _GATE_FIX_PREFIX))


def is_gate_fix(task: TaskState) -> bool:
    return task.id.startswith(_GATE_FIX_PREFIX)


def skipped_fix_tasks(state: ShipState) -> list:
    """Audit-fix tasks the owner skipped (a fix task only fails through the owner's skip)."""
    return [t for t in state.tasks.values() if _is_fix(t) and t.status == "failed"]


def _deps_done(state: ShipState, task: TaskState) -> bool:
    return all(
        d in state.tasks and state.tasks[d].status == "done" for d in task.deps
    )


def _ready(state: ShipState, task: TaskState) -> bool:
    return task.status == "pending" and _deps_done(state, task)


# --- lanes: independent tasks of one repo in parallel worktrees ---------------

_WILD = re.compile(r"[*?\[\]{}!]")


def _scope_prefix(glob: str) -> tuple:
    """The literal leading segments of a `Paths:` glob: everything it can match lies below them.
    Compared without case (a case-insensitive filesystem names one file two ways); anything but a
    plain name (a wildcard, braces, `..`) ends the literal part."""
    parts = []
    for seg in glob.strip().strip("/").split("/"):
        if seg == ".":
            continue
        if seg == "..":
            if parts:
                parts.pop()  # `src/a/../b` names `src/b`
                continue
            break  # above the repo root: nothing literal is known
        if not seg or _WILD.search(seg):
            break
        parts.append(seg.lower())
    return tuple(parts)


def paths_overlap(a: list, b: list) -> bool:
    """Whether two `Paths:` declarations may name a common file. Conservative: any wildcard makes
    its glob cover the whole folder it starts in, and an empty declaration overlaps everything."""
    if not a or not b:
        return True
    for x in a:
        px = _scope_prefix(x)
        for y in b:
            py = _scope_prefix(y)
            n = min(len(px), len(py))
            if px[:n] == py[:n]:
                return True
    return False


def lane_eligible(task: TaskState) -> bool:
    """A task that may share its repo with other work in flight: it declares where it writes, and
    nothing about it needs the whole change (a verification, a person's review, the gate's own
    config, a fix of the integrated change, a re-do after its lane could not be merged)."""
    return bool(task.paths) and not (task.type == "verification" or task.human_review or task.gate_config
                                     or _is_synthetic(task) or task.serial)


def _lane_held(task: TaskState) -> bool:
    """The task keeps its lane: work may be there (in flight, waiting to merge, or left by an attempt
    a retry continues). A failed task gives it back; its commits survive in their backup ref."""
    return bool(task.lane) and task.status not in ("done", "failed")


def _in_flight(state: ShipState, repo: str, exclude: str = "") -> list:
    """The tasks of `repo` whose work is in one of its worktrees and not yet in the trunk's history."""
    return [t for t in state.tasks.values() if t.repo == repo and t.id != exclude and not _direct_review(t) and (
        t.status in _HOLDS_REPO or _lane_held(t))]


def _trunk_work(task: TaskState) -> bool:
    """A task whose unfinished work is in its repo's trunk worktree: in flight there, held by an
    owner's question (its worker or gate may still be there), or red and waiting for a retry that
    continues it. Nothing else may be merged into, or started from, a trunk in that state."""
    if task.lane or _direct_review(task) or task.status in ("done", "failed", LANDING):
        return False
    if task.status == "pending":
        # Only an attempt that ran in the trunk left work there (not one in a lane, nor a start that
        # never happened): its retry continues it.
        return task.trunk_attempt and bool(task.attempts or task.gate_base or task.dispatch_id)
    return True


def trunk_quiet(state: ShipState, repo: str) -> bool:
    """Nothing is unfinished in `repo`'s trunk worktree: no worker, no gate (running, waiting to run
    again, or held by a question), no red attempt waiting for its retry."""
    return not any(t.repo == repo and (_trunk_work(t) or (not t.lane and holds_live_agent(state, t)))
                   for t in state.tasks.values())


def _placement(state: ShipState, task: TaskState, cfg: ShipConfig, planned: list):
    """Where `task` may start now: "" (the repo's trunk), a lane name, or None (not now).
    `planned` holds the `(task, lane)` already placed in this tick.

    With one worktree per repo (the default) a task starts only when nothing else of its repo is in
    flight, exactly as before lanes existed. With lanes, every task in flight in the repo and this
    one must be lane-eligible with disjoint `Paths:`; the trunk is used when it is free, else a lane."""
    mine = [(t, lane) for t, lane in planned if t.repo == task.repo]
    if cfg.lanes_per_repo <= 1:
        busy = [t for t in state.tasks.values() if t.repo == task.repo and t.status in _BUSY + (WAITING,)
                and not _direct_review(t)]
        if busy or mine:
            return None
        # lanesPerRepo lowered across a restart: a retry still continues the work in its own lane.
        return task.lane if _lane_held(task) else ""
    if not _lane_held(task) and any(t.repo == task.repo and t.id != task.id and t.status in ("pending", "gated")
                                    and _trunk_work(t) for t in state.tasks.values()):
        # Unfinished work in the trunk resumes before anything new starts in the repo. A retry that
        # continues in its own lane is not new: it touches no trunk, and waiting for it could deadlock.
        return None
    others = _in_flight(state, task.repo, exclude=task.id) + [t for t, _lane in mine]
    if _trunk_work(task):
        # Its red attempt is in the trunk: the retry continues there. Work waiting to be merged is
        # no obstacle (it merges after this task, and a merge that meets its files is redone).
        active = [t for t in others if t.status not in (LANDING, "pending")]  # not lane retries waiting either
        if any(not t.lane for t in active) or any(lane == "" for _t, lane in mine):
            return None
        if active and (not lane_eligible(task) or any(not lane_eligible(t) or paths_overlap(t.paths, task.paths)
                                                      for t in active)):
            return None
        return ""
    if not others:
        return task.lane or ""  # alone in its repo: a retry still continues in its own lane
    if not lane_eligible(task) or any(not lane_eligible(t) or paths_overlap(t.paths, task.paths) for t in others):
        return None
    used = {t.lane for t in others if t.lane} | {lane for _t, lane in mine if lane}
    if task.lane and task.lane not in used:  # a retry continues the work its earlier attempt left there
        return task.lane
    trunk_taken = (not trunk_quiet(state, task.repo)
                   or any(t.repo == task.repo and not t.lane and t.status == "gated" and not _direct_review(t)
                          for t in state.tasks.values())
                   or any(lane == "" for _t, lane in mine))
    if not trunk_taken:
        return ""
    if len(used) >= cfg.lanes_per_repo - 1:
        return None
    known = list((state.lanes or {}).get(task.repo) or {})
    free = [name for name in known if name not in used]
    if free:
        return free[0]
    n = 1
    while "L%d" % n in used or "L%d" % n in known:
        n += 1
    return "L%d" % n


def _schedule_landings(state: ShipState, actions: list) -> None:
    """Merge every lane task waiting to land into its repo's trunk, once that trunk is quiet. The
    driver's merge is idempotent (an already merged lane head is reported merged), so a Land the
    driver never got to is simply asked again later."""
    asked = {a.task_id for a in actions if isinstance(a, Land)}
    for task in state.tasks.values():
        if task.status != LANDING or (task.landing or {}).get("blocked") or task.id in asked:
            continue
        if trunk_quiet(state, task.repo):
            actions.append(Land(task.id))


def _complete(state: ShipState, task: TaskState, actions: list) -> None:
    """The task's work is accepted. A trunk task is done now; a lane task once it is merged."""
    if task.lane:
        task.status = LANDING
        task.landing = {}
        return
    if not _is_synthetic(task):  # synthetic fix tasks have no checkbox in the plan
        actions.append(CloseTask(task.id))
    task.status = "done"


def _on_landed(state: ShipState, event: Landed, cfg: ShipConfig, actions: list) -> None:
    task = state.tasks.get(event.task_id)
    if task is None or task.status != LANDING:
        return
    if event.outcome == "merged":
        if not _is_synthetic(task):
            actions.append(CloseTask(task.id))
        task.status, task.landing = "done", {}
        task.lane_ref = event.ref or task.lane_ref
        actions.append(Say("%s merged into the %s trunk" % (task.id, task.repo)))
        _settle(state, actions)
        return
    if event.outcome in ("overlap", "conflict"):
        # Not a defect of the task: another task's work reached the same code first. One worker
        # re-applies it on the trunk, alone, with the lane's commits to start from (no retry spent).
        task.status, task.landing, task.serial = "pending", {}, True
        task.lane, task.lane_ref, task.trunk_attempt = "", event.ref, False
        task.lane_base = task.gate_base = ""  # its trunk launch sets them again
        task.started_at = 0.0
        task.last_failure = ("Your earlier attempt was done in a parallel lane and could not be merged into the "
                             "change (%s): %s. Its commits are kept at %s: re-apply them on this worktree "
                             "(`git cherry-pick` them, or redo the change), keeping what is already here."
                             % (event.outcome, event.detail[:QUESTION_DETAIL], event.ref or "(no ref)"))
        actions.append(Say("%s could not be merged (%s); it runs again on the trunk, alone" % (task.id, event.outcome)))
        _settle(state, actions)
        return
    if event.outcome == "uncommitted":
        # The gate judged edits the worker never committed: only commits are merged, so that work
        # would be lost. A red like any other: a worker continues in the same lane and commits.
        task.landing = {}
        task.status = "gating"  # what `_red` judges
        _red(state, task, "%s Commit all of your work." % event.detail, cfg, actions)
        _settle(state, actions)
        return
    task.landing = {"blocked": event.detail[:QUESTION_DETAIL] or "no reason given"}
    _open(state, actions, task.id,
          "Task %s passed its gate in lane %s, but Rein could not merge it into the %s trunk: %s. Its commits "
          "are kept at %s. retry = try the merge again (fix what blocks it first); skip = fail the task."
          % (task.id, task.lane, task.repo, event.detail[:QUESTION_DETAIL], event.ref or "(no ref)"),
          ["retry", "skip"], "landing")


def _all_done(state: ShipState) -> bool:
    return bool(state.tasks) and all(t.status == "done" for t in state.tasks.values())


def _record_agent(state: ShipState, agent: str) -> None:
    if agent not in state.implementer_agents:
        state.implementer_agents.append(agent)


def _open(state: ShipState, actions: list, task_id, question: str, options: list,
          kind: str, message_id: str = "", audit: str = "", qclass: str = "") -> None:
    """Ask the owner. The driver creates the gate in Orca; until it has, the
    request waits in `state.pending_gates`, so a failed or interrupted
    gate-create is retried instead of lost."""
    actions.append(OpenGate(task_id, question, options, kind, message_id))
    entry = {"task_id": task_id, "question": question, "options": list(options),
             "kind": kind, "message_id": message_id, "audit": audit}
    if qclass:
        entry["qclass"] = qclass  # additive: only a question the worker classified carries it
    state.pending_gates.append(entry)


def _owner_gate_open(state: ShipState, *kinds: str) -> bool:
    """A task-less gate of one of these kinds is open in Orca or queued for it."""
    return any(g.get("kind") in kinds and g.get("task_id") is None
               for g in list(state.gates.values()) + state.pending_gates)


def _direct_review(task: TaskState) -> bool:
    """Human review with nothing to run: the owner decides, no worker is involved."""
    return task.human_review and not task.verification.strip()


def _task_gate_open(state: ShipState, task_id: str, kind: str) -> bool:
    return any(g.get("kind") == kind and g.get("task_id") == task_id
               for g in list(state.gates.values()) + state.pending_gates)


def holds_question(state: ShipState, task: TaskState) -> bool:
    """The task is gated on a question for its still-held worker (open in Orca or queued)."""
    return bool(task.status == "gated" and task.dispatch_id and _task_gate_open(state, task.id, "question"))


def _drop_task_gate(state: ShipState, task_id: str, kind: str) -> None:
    keep = lambda g: not (g.get("kind") == kind and g.get("task_id") == task_id)  # noqa: E731
    state.gates = {k: g for k, g in state.gates.items() if keep(g)}
    state.pending_gates = [g for g in state.pending_gates if keep(g)]


def _live_workers(state: ShipState) -> bool:
    """A worker may still be running: executing, being gated, or waiting on a question/timeout answer."""
    for task in state.tasks.values():
        if task.status in ("running", "gating", WAITING):  # a waiting gate still runs again by itself
            return True
        if (task.status == "gated" and task.dispatch_id
                and (_task_gate_open(state, task.id, "question") or _task_gate_open(state, task.id, "timeout"))):
            return True
    return False


def holds_live_agent(state: ShipState, task: TaskState) -> bool:
    """The task has an agent worker that may still be alive: launched and running, or held on a
    question, a timeout or a stall the owner has not answered. A task gating or waiting for capacity
    has none (its worker finished)."""
    if task.status == "running":
        return True
    return bool(task.status == "gated" and task.dispatch_id and any(
        _task_gate_open(state, task.id, kind) for kind in ("question", "timeout", "stalled")))


def _release_held(task: TaskState, actions: list) -> None:
    if task.dispatch_id:
        actions.append(Release(task.dispatch_id))
        task.dispatch_id = ""


def _settle(state: ShipState, actions: list) -> None:
    """Move the run forward once nothing more can happen for the tasks.

    Everything done starts the audit. A failed task blocks the audit: once
    nothing is in flight, nothing is ready and no gate is open, the run ends.
    """
    if state.phase not in ("running", "fixing"):
        return
    _schedule_landings(state, actions)
    if _all_done(state):
        if state.paused:
            return  # the owner paused the run; the audit starts on the next one
        _verify_repos(state, actions)
        return
    if not any(t.status == "failed" for t in state.tasks.values()):
        return
    if state.gates or state.pending_gates:
        return
    if any(t.status in _HOLDS_REPO for t in state.tasks.values()):
        return
    if any(_ready(state, t) for t in state.tasks.values()):
        return
    if state.phase == "fixing" and all(t.status in ("done", "failed") for t in state.tasks.values()):
        # A fix task the owner skipped leaves its findings unverified: the scoped re-audit still
        # runs and reports them, so the run never ends "done" without a verdict.
        if state.paused:
            return
        _verify_repos(state, actions)
        return
    state.phase = "done"
    if not state.audit_result:
        state.audit_result = "unapproved"  # a task failed, so no audit could approve the change
    actions.append(Finish())


def _start_audit(state: ShipState, actions: list) -> None:
    state.phase = "auditing"
    state.changed_files = []
    # The diff is I/O: the driver computes it and answers with ChangesComputed,
    # which picks the auditor (risky or large changes go to Opus).
    state.audit_reviewed, state.audit_basis = False, ""  # the last round's reviewer is not this one's
    actions.append(ComputeChanges())


def repo_deferred(state: ShipState, repo: str) -> tuple:
    """The candidate-level Verification commands the done tasks of `repo` deferred, deduplicated
    (whitespace-normalized) in task order: what the repo's gate runs once, or leaves to the certification."""
    out, seen = [], set()
    for task in state.tasks.values():
        if task.repo != repo or task.status != "done":
            continue
        for command in getattr(task, "deferred", None) or ():
            key = _vscope.normalize(command)
            if key and key not in seen:
                seen.add(key)
                out.append(command)
    return tuple(out)


def _unrun_note(state: ShipState, repo: str) -> str:
    """For a question whose `skip` would leave the tasks' deferred checks of `repo` never run."""
    unrun = repo_deferred(state, repo)
    return (" Skipping also leaves these deferred checks NOT run: %s." % " ; ".join(unrun)) if unrun else ""


def _run_repo_gate(state: ShipState, repo: str) -> RunRepoGate:
    """The repo's whole gate (not a recheck), carrying what its tasks deferred."""
    return RunRepoGate(repo, deferred=repo_deferred(state, repo))


def _verify_repos(state: ShipState, actions: list) -> None:
    """Every task is settled: run each repo's full gate once, then the audit.

    The full suite is the authoritative gate; a task's own gate only ran the tests its
    change reaches. A repo whose code did not change since its last pass costs nothing
    (the gate cache). No worktree means nothing was built here: straight to the audit."""
    if not state.delivery:
        state.delivery = "implemented"  # every task is done (delivery.py)
    repos = list(state.worktrees)
    if not repos:
        _start_audit(state, actions)
        return
    state.phase = "verifying"
    state.repo_gates = {r: "running" for r in repos}
    state.repo_waits = {}
    state.certification_deferred = {}  # decided again by each gate that passes
    state.deferred_unrun = {}
    for repo in repos:
        actions.append(_run_repo_gate(state, repo))


def _after_repo_gates(state: ShipState, actions: list) -> None:
    if state.phase != "verifying":
        return
    if all(v in ("passed", "skipped") for v in state.repo_gates.values()):
        _start_audit(state, actions)


def _gate_fix_task(state: ShipState, repo: str, reason: str) -> None:
    n = 1
    while "%s%d-%s" % (_GATE_FIX_PREFIX, n, repo) in state.tasks:
        n += 1
    fix_id = "%s%d-%s" % (_GATE_FIX_PREFIX, n, repo)
    state.tasks[fix_id] = TaskState(id=fix_id, repo=repo, deps=[], human_review=False, verification="",
                                    type="implementation", last_failure=reason[:GATE_FAILURE_CAP])
    state.repo_gates[repo] = "failed"
    state.repo_gate_reds.pop(repo, None)  # after the fix, a red is classified again
    state.repo_rechecked = [r for r in state.repo_rechecked if r != repo]
    if state.phase == "verifying":
        state.phase = "fixing" if state.audit_rounds > 0 else "running"


def _inconclusive(state: ShipState, actions: list, repo: str, why: str, reason: str) -> None:
    """A red full gate no worker should be sent to fix, and no one may read as passed: the owner decides."""
    state.repo_gates[repo] = "inconclusive"
    _open(state, actions, None,
          "The full gate of %s is INCONCLUSIVE (%s): %s. Retry the gate, fix (a worker takes it as a real "
          "failure), or skip (the audit starts and is asked whether the change can cause it)?%s"
          % (repo, why, reason[:QUESTION_DETAIL], _unrun_note(state, repo)), ["retry", "fix", "skip"],
          "repo_gate_inconclusive")
    state.pending_gates[-1]["repo"] = repo
    state.pending_gates[-1]["reason"] = reason[:GATE_FAILURE_CAP]


def _repo_gate_failed(state: ShipState, actions: list, cfg: ShipConfig, repo: str, reason: str) -> None:
    """A red full gate the change causes: a fix task, past maxRetries the owner."""
    fails = state.repo_gate_fails.get(repo, 0) + 1
    state.repo_gate_fails[repo] = fails
    if fails <= cfg.max_retries:
        _gate_fix_task(state, repo, reason)
        return
    state.repo_gates[repo] = "red"
    _open(state, actions, None,
          "The full gate of %s is still red after %d fix task(s): %s. Retry (one more fix task), or skip "
          "it (the audit starts without it)?%s" % (repo, fails - 1, reason[:QUESTION_DETAIL], _unrun_note(state, repo)),
          ["retry", "skip"], "repo_gate_red")
    state.pending_gates[-1]["repo"] = repo
    state.pending_gates[-1]["reason"] = reason[:GATE_FAILURE_CAP]


def _on_repo_gate_verdict(state: ShipState, event: RepoGateVerdict, cfg: ShipConfig, actions: list) -> None:
    """PASS, FAIL or INCONCLUSIVE, before any worker is spent. A red full gate is PASS only when it is
    green; FAIL (a fix task) when its failing tests still fail run alone, or a deterministic slot
    (lint, typecheck, build) is red; INCONCLUSIVE (the owner) when the environment failed (twice, if
    that is all it shows), the evidence is incomplete or the failing tests pass alone. Only the failing tests are run again, never the whole suite."""
    repo = event.repo
    if state.repo_gates.get(repo) != "running":
        return  # nobody is waiting for this one
    original = state.repo_gate_reds.get(repo, "")
    if event.admission_waiting:
        # Ordinary contention: the same gate runs again by itself (the wait clock), no fix, no owner.
        wait = _note_wait(dict(state.repo_waits.get(repo) or {}), event.reason, event.inputs)
        wait["recheck"] = list(event.recheck)
        state.repo_waits[repo] = wait
        state.repo_gates[repo] = WAITING
        return
    state.repo_waits.pop(repo, None)
    if event.recheck:
        if event.exit_code == 0:
            _inconclusive(state, actions, repo, "its failing tests pass when run alone: intermittent, "
                          "order-dependent or a race", original or event.reason)
        elif event.exit_code == 126:
            _inconclusive(state, actions, repo, "its failing tests could not be run alone: %s"
                          % event.reason[:200], original)
        else:
            _repo_gate_failed(state, actions, cfg, repo, "%s\n%s" % (event.reason, original))
        return
    if event.exit_code == 0:
        state.repo_gates[repo] = "passed"
        state.repo_gate_reds.pop(repo, None)
        state.repo_rechecked = [r for r in state.repo_rechecked if r != repo]
        if event.deferred_to_certification:
            state.certification_deferred[repo] = list(event.deferred_to_certification)
        else:
            state.certification_deferred.pop(repo, None)
        _after_repo_gates(state, actions)
    elif event.exit_code == 126:
        state.repo_gates[repo] = "setup"
        _open(state, actions, None,
              "The full gate of %s could not run before the audit: %s. Retry it, or skip it (the audit "
              "starts without it)?%s" % (repo, event.reason[:QUESTION_DETAIL], _unrun_note(state, repo)),
              ["retry", "skip"], "repo_gate")
        state.pending_gates[-1]["repo"] = repo
    elif triage.is_infra(event.checks) and repo not in state.repo_rechecked:
        state.repo_rechecked.append(repo)
        actions.append(Say("%s: the environment failed, not the code; running the full gate again" % repo))
        actions.append(_run_repo_gate(state, repo))
    elif triage.is_blocked(event.reason, event.checks):
        _inconclusive(state, actions, repo, "the environment failed" if event.checks is None or "infra" in event.checks
                      else "its evidence is incomplete or unclear", event.reason)
    elif triage.failing_tests(event.reason):
        state.repo_gate_reds[repo] = event.reason[:GATE_FAILURE_CAP]
        actions.append(RunRepoGate(repo, tuple(triage.failing_tests(event.reason)[:RECHECK_CAP])))
    elif triage.red_slots(event.reason) & {"lint", "typecheck", "build"}:
        _repo_gate_failed(state, actions, cfg, repo, event.reason)  # deterministic: no rerun needed
    else:
        _inconclusive(state, actions, repo, "the suite failed without naming a failing test", event.reason)


# --- decide -----------------------------------------------------------------

def decide(state: ShipState, event, cfg: ShipConfig) -> tuple:
    """Fold one event into the state. Returns `(new_state, actions)`; the input is untouched."""
    state = copy.deepcopy(state)
    actions: list = []
    if isinstance(event, Tick):
        _on_tick(state, event, cfg, actions)
    elif isinstance(event, WorkerDone):
        _on_worker_done(state, event, cfg, actions)
    elif isinstance(event, GateVerdict):
        _on_gate_verdict(state, event, cfg, actions)
    elif isinstance(event, Question):
        _on_question(state, event, actions)
    elif isinstance(event, GateResolved):
        _on_gate_resolved(state, event, cfg, actions)
    elif isinstance(event, RepoGateVerdict):
        _on_repo_gate_verdict(state, event, cfg, actions)
    elif isinstance(event, ChangesComputed):
        _on_changes_computed(state, event, cfg, actions)
    elif isinstance(event, ChangesFailed):
        _on_changes_failed(state, event, actions)
    elif isinstance(event, WorkerStopped):
        _on_worker_stopped(state, event, actions)
    elif isinstance(event, AuditVerdict):
        _on_audit_verdict(state, event, cfg, actions)
    elif isinstance(event, WorkerActivity):
        _on_worker_activity(state, event, cfg, actions)
    elif isinstance(event, WaitCancelled):
        _on_wait_cancelled(state, event, cfg, actions)
    elif isinstance(event, Landed):
        _on_landed(state, event, cfg, actions)
    return state, actions


def wait_backoff(attempts: int) -> float:
    """Seconds before the next automatic run after `attempts` runs that met no capacity."""
    return min(WAIT_FIRST_SECONDS * 2 ** max(int(attempts or 1) - 1, 0), WAIT_MAX_SECONDS)


def _note_wait(wait: dict, reason: str, inputs: dict) -> dict:
    """One more run that the execution engine did not admit. The next Tick schedules the next run
    (`next_at` 0); `since` is stamped by the first Tick and kept across runs and driver restarts."""
    wait["attempts"] = int(wait.get("attempts") or 0) + 1
    wait["reason"] = " ".join(str(reason or "no capacity").split())[:300]
    wait["next_at"] = 0.0
    wait.setdefault("since", 0.0)
    if inputs and not wait.get("inputs"):
        wait["inputs"] = dict(inputs)  # what the wait started on: each re-run is compared with it
    return wait


def wait_status(wait: dict, now: float, budget_minutes=None) -> str:
    """`waiting for capacity: <reason>; retry k at HH:MM:SS, budget left M min` (status, not a question)."""
    wait = wait or {}
    since = float(wait.get("since") or 0) or now
    if budget_minutes is None:
        budget_minutes = float(wait.get("budget_minutes") or ShipConfig.admission_wait_minutes)
    left = max(0.0, budget_minutes * 60 - (now - since))
    nxt = float(wait.get("next_at") or 0)
    when = _time.strftime("%H:%M:%S", _time.localtime(nxt)) if nxt else "the next tick"
    return "waiting for capacity: %s (waited %ds); retry %d at %s, budget left %d min" % (
        wait.get("reason") or "no capacity", int(now - since), int(wait.get("attempts") or 0) + 1, when,
        int(left // 60))


def _schedule(wait: dict, now: float, cfg: ShipConfig) -> str:
    """Stamp a wait's clock. "due" when its next run is now, "exhausted" when its budget is spent,
    "scheduled" when a run was just put on the clock, "" while it sleeps."""
    if not wait.get("since"):
        wait["since"] = now
    wait["budget_minutes"] = cfg.admission_wait_minutes  # what `rein watch` / `rein answer` report
    budget = cfg.admission_wait_minutes * 60
    if not wait.get("next_at"):
        if now - wait["since"] >= budget:
            return "exhausted"
        wait["next_at"] = min(now + wait_backoff(wait.get("attempts") or 1), wait["since"] + budget)
        return "scheduled"
    if now >= wait["next_at"]:
        wait["next_at"] = 0.0
        return "due"
    return ""


def _exhausted_question(what: str, wait: dict, cfg: ShipConfig, why: str, skip: bool = True) -> str:
    return ("%s found no execution capacity %s: %s, %d automatic run(s) since it started waiting. Retry "
            "(wait again, %g more minutes, starting with a run now)%s"
            % (what, why, wait.get("reason") or "no capacity", int(wait.get("attempts") or 0),
               cfg.admission_wait_minutes,
               " or skip (the task fails)?" if skip else
               ". The full gate is not skipped for capacity: the audit needs it."))


def _wait_clock(state: ShipState, now: float, cfg: ShipConfig, actions: list) -> None:
    """Re-run every gate waiting for execution capacity when its backoff is over; past
    ship.admissionWaitMinutes the owner is asked, with what the wait saw."""
    for task in state.tasks.values():
        if task.status != WAITING:
            continue
        wait = task.admission_wait = dict(task.admission_wait or {})
        step = _schedule(wait, now, cfg)
        if step == "exhausted":
            task.status = "gated"
            wait["gate"] = "admission"  # a lost owner gate is restored as this wait (requeue_orphans)
            _open(state, actions, task.id, _exhausted_question(
                "The check for task %s" % task.id, wait, cfg,
                "within ship.admissionWaitMinutes (%g)" % cfg.admission_wait_minutes), ["retry", "skip"], "admission")
        elif step == "scheduled":
            actions.append(Say("%s %s" % (task.id, wait_status(wait, now, cfg.admission_wait_minutes))))
        elif step == "due":
            wait.pop("gate", None)
            task.status, task.started_at = "gating", 0.0
            actions.append(Say("%s: capacity retry %d of the same gate (no new worker, no retry spent)"
                               % (task.id, int(wait.get("attempts") or 0) + 1)))
            actions.append(RunGate(task.id, task.type != "verification"))
    for repo, status in list(state.repo_gates.items()):
        if status != WAITING:
            continue
        wait = state.repo_waits[repo] = dict(state.repo_waits.get(repo) or {})
        step = _schedule(wait, now, cfg)
        if step == "exhausted":
            state.repo_gates[repo] = "admission"
            _open(state, actions, None, _exhausted_question(
                "The full gate of %s" % repo, wait, cfg,
                "within ship.admissionWaitMinutes (%g)" % cfg.admission_wait_minutes, skip=False), ["retry"],
                "admission")
            state.pending_gates[-1].update(repo=repo, recheck=list(wait.get("recheck") or ()))
        elif step == "scheduled":
            actions.append(Say("%s full gate %s" % (repo, wait_status(wait, now, cfg.admission_wait_minutes))))
        elif step == "due":
            state.repo_gates[repo] = "running"
            actions.append(Say("%s: capacity retry %d of the full gate" % (repo, int(wait.get("attempts") or 0) + 1)))
            recheck = tuple(wait.get("recheck") or ())
            actions.append(RunRepoGate(repo, recheck) if recheck else _run_repo_gate(state, repo))


def _on_wait_cancelled(state: ShipState, event: WaitCancelled, cfg: ShipConfig, actions: list) -> None:
    """The owner stopped automatic waiting: each wait it names becomes the owner's admission gate now."""
    for task in state.tasks.values():
        if task.status != WAITING or (event.task_id and task.id != event.task_id) or event.repo:
            continue
        task.status = "gated"
        task.admission_wait = dict(task.admission_wait or {}, gate="admission")
        _open(state, actions, task.id, _exhausted_question(
            "The check for task %s" % task.id, task.admission_wait, cfg,
            "and the owner stopped the automatic wait"), ["retry", "skip"], "admission")
    for repo, status in list(state.repo_gates.items()):
        if status != WAITING or (event.repo and repo != event.repo) or event.task_id:
            continue
        wait = state.repo_waits.get(repo) or {}
        state.repo_gates[repo] = "admission"
        _open(state, actions, None, _exhausted_question(
            "The full gate of %s" % repo, wait, cfg, "and the owner stopped the automatic wait", skip=False),
            ["retry"], "admission")
        state.pending_gates[-1].update(repo=repo, recheck=list(wait.get("recheck") or ()))


STALL_OPTIONS = ["wait", "resend", "retry"]


def _ask_stalled(state: ShipState, task: TaskState, actions: list, why: str) -> None:
    """Ask the owner about a worker that shows no sign of work; once per open question."""
    if _task_gate_open(state, task.id, "stalled"):
        return
    _open(state, actions, task.id,
          "Task %s's worker (%s/%s) %s. It may be stuck on a startup dialog (a trust or hooks-review "
          "prompt) that swallowed its brief. Look at its tab, then answer: wait (ask again later), resend "
          "(type the task's brief into it again) or retry (stop it and start a fresh worker)."
          % (task.id, task.agent or "?", task.model or "?", why), list(STALL_OPTIONS), "stalled")
    state.pending_gates[-1]["dispatch"] = task.dispatch_id


def _stall_clock(state: ShipState, now: float, cfg: ShipConfig, actions: list) -> None:
    for task in state.tasks.values():
        if task.status != "running" or not task.dispatch_id or task.active:
            continue
        if not task.launched_at:
            task.launched_at = now  # launched before this was tracked, or re-armed by "wait"
        elif cfg.stall_minutes > 0 and now - task.launched_at > cfg.stall_minutes * 60:
            _ask_stalled(state, task, actions, "has shown no sign of work for %g minutes since it was "
                                               "launched: no change in its worktree and no question"
                         % cfg.stall_minutes)


def _on_worker_activity(state: ShipState, event: WorkerActivity, cfg: ShipConfig, actions: list) -> None:
    task = _holder(state, event.dispatch_id)
    if task is None or task.status != "running":
        return
    if event.active:
        task.active = True
        _drop_task_gate(state, task.id, "stalled")  # it started after all: nothing to decide
    elif event.dialog and cfg.stall_minutes > 0 and task.stall_answered != task.dispatch_id:
        _ask_stalled(state, task, actions, "is stuck on a startup dialog: %s. Answer it yourself in its "
                     "Orca terminal (Rein never changes an agent's trust settings), then resend the brief"
                     % event.dialog[:300])
    elif event.waiting and cfg.stall_minutes > 0 and task.stall_answered != task.dispatch_id:
        _ask_stalled(state, task, actions, "is waiting on a prompt only a person can answer (Orca: %s)"
                     % event.waiting[:300])


def _audit_clock(state: ShipState, event: Tick, cfg: ShipConfig, actions: list) -> None:
    if not state.audit_dispatch:
        return
    if state.audit_started_at == 0.0:
        state.audit_started_at = event.now
        return
    if (event.now - state.audit_started_at > cfg.task_timeout_minutes * 60
            and not _owner_gate_open(state, "audit_timeout")
            and not _owner_gate_open(state, "question")):
        _open(state, actions, None,
              "The audit has run for more than %g minutes. Retry it, or skip it?" % cfg.task_timeout_minutes,
              ["retry", "skip"], "audit_timeout", audit=state.audit_dispatch)


def _on_tick(state: ShipState, event: Tick, cfg: ShipConfig, actions: list) -> None:
    if state.phase == "auditing":
        _audit_clock(state, event, cfg, actions)
        return
    if state.phase in ("running", "fixing", "verifying"):
        _wait_clock(state, event.now, cfg, actions)
    if state.phase not in ("running", "fixing"):
        return
    now = event.now

    # A task re-dispatched by a verdict, or one that just entered (or resumed) its gate, has no
    # clock yet; start it now. The gate gets its own full budget, never the worker's leftover.
    for task in state.tasks.values():
        if task.status in ("running", "gating") and task.started_at == 0.0:
            task.started_at = now

    for task in state.tasks.values():
        # The clock covers the gate too: a task stuck in `gating` is bounded like a running one.
        if (task.status in ("running", "gating") and task.started_at
                and now - task.started_at > cfg.task_timeout_minutes * 60):
            gating = task.status == "gating"
            task.status = "gated"
            if gating:  # its worker has finished: only the check hangs, so only the check is run again
                task.check_blocked = "it ran for more than %g minutes" % cfg.task_timeout_minutes
                _open(state, actions, task.id, check_blocked_question(task), CHECK_OPTIONS, "task_gate")
                continue
            _open(state, actions, task.id,
                  "Task %s has run for more than %g minutes. Retry it, or skip it?"
                  % (task.id, cfg.task_timeout_minutes),
                  ["retry", "skip"], "timeout")

    _stall_clock(state, now, cfg, actions)

    for task in state.tasks.values():
        if _direct_review(task) and _ready(state, task):
            task.status = "gated"
            _open(state, actions, task.id,
                  "Task %s needs human review before it can be closed." % task.id,
                  ["approve", "reject"], "human_review")

    settled = len(actions)
    _settle(state, actions)
    if len(actions) > settled or state.phase == "done":
        return

    if state.paused:  # no new work; leave once every running worker has settled
        if not _live_workers(state):
            state.paused = False
            actions.append(Finish())
        return

    active = [t for t in state.tasks.values() if t.status in _BUSY and not _direct_review(t)]
    # A task waiting for capacity (or to be merged) has no live agent and no worker slot, but keeps
    # its worktree: `_placement` decides what else may start in that repo.
    slots = cfg.max_concurrent_workers - len(active)
    planned = []  # (task, lane) placed in this tick
    for task in state.tasks.values():
        if slots <= 0:
            break
        if _direct_review(task) or not _ready(state, task):
            continue
        lane = _placement(state, task, cfg, planned)
        if lane is None:
            continue
        planned.append((task, lane))
        slots -= 1
    batch = [t for t, _lane in planned]
    lanes = {t.id: lane for t, lane in planned}
    host_wait = ""
    if event.host_free is not None and len(batch) > max(int(event.host_free), 0):
        held = batch[max(int(event.host_free), 0):]
        batch = batch[:max(int(event.host_free), 0)]
        # Not a question and no attempt spent: they stay pending until a host slot frees up.
        host_wait = "%s waiting for a host worker slot (%s)" % (
            ", ".join(t.id for t in held), event.host_note or "every slot is in use")
    if host_wait != state.host_wait:
        state.host_wait = host_wait
        if host_wait:
            actions.append(Say(host_wait))
    if not batch:
        return

    agent, model = _implementer(state, event.limits, cfg)
    reason = quota.brake_reason(event.limits, agent, cfg.brake_percent)
    if reason:
        if not state.forced_implementer and cfg.override is None:
            # every candidate is braked: say so, or the owner would chase a provider that is also full
            reason = "; ".join(quota.brake_reason(event.limits, c[0], cfg.brake_percent) for c in
                               quota.candidates(event.limits, cfg.claude_weekly_threshold,
                                                cfg.models.get("implement") or ()))
        state.phase = "braked"
        actions.append(Brake(reason))
        _open(state, actions, None, reason, ["retry", "pause"], "brake")
        return

    if quota.availability(event.limits, agent, cfg.brake_percent) == "unknown":
        # Legacy explicit Ship can make progress with an unavailable quota source,
        # but unknown capacity never authorizes a parallel burst.
        batch = batch[:max(0, 1 - len(active))]
    chosen = (agent, model)
    for task in batch:
        stronger = _escalated(state, task, event.limits, cfg)
        if task.needs_stronger and not stronger:
            _ask_repeated(state, task, actions, "No model of ship.models.escalate has measured capacity. ")
            continue
        # needs_stronger stays until this attempt is judged: a start that never happens keeps the brake.
        task.rechecked = False
        agent, model = stronger or chosen
        free = cfg.override is not None or state.forced_implementer  # the owner's own choice
        allowed = [list(m) for m in cfg.models.get("escalate" if stronger else "implement") or () if not free]
        lane = lanes.get(task.id, "")
        actions.append(Dispatch(task.id, task.repo, _lane_worktree(state, task.repo, lane) if lane
                                else _worktree(state, task.repo), agent, model, allowed, bool(stronger), lane))
        task.lane, task.trunk_attempt = lane, not lane
        task.status = "running"
        task.agent, task.model = agent, model
        task.started_at = now
        task.launched_at, task.active, task.launch_head = now, False, ""
        _record_agent(state, agent)


def _ask_repeated(state: ShipState, task: TaskState, actions: list, why: str = "") -> None:
    task.status, task.needs_stronger = "failed", False
    _open(state, actions, task.id,
          "Task %s failed the same way twice in a row, so Rein started no other worker: %s %s%s"
          % (task.id, task.last_failure[:QUESTION_DETAIL], why, triage.hint(task.last_failure)),
          ["retry", "skip"], "retry_exhausted")


def _forget_defect(task: TaskState) -> None:
    task.code_reds, task.failing, task.needs_stronger = 0, [], False


def _red(state: ShipState, task: TaskState, reason: str, cfg: ShipConfig, actions: list, checks=None,
         defects=()) -> None:
    task.last_failure = triage.clean(reason)[:GATE_FAILURE_CAP]
    sig = triage.signature(reason)
    repeated = bool(sig) and sig == task.failure_sig
    task.failure_sig = sig
    task.needs_stronger, task.failed_escalated = False, task.escalated
    task.failed_on = [task.agent, task.model]
    if not task.model and task.identity == "unverified" and task.requested:
        task.failed_on = list(task.requested.partition("/")[::2])  # the best that is known
    if triage.is_code(checks) and defects:
        # Two different failures may be one flaky suite: only the same defect twice says a repair failed.
        same = bool(set(defects) & set(task.failing))
        task.code_reds, task.failing = task.code_reds + 1 if same else 1, list(defects)
    else:
        _forget_defect(task)  # the latest red proves no defect: nothing to escalate on
    if repeated:
        # A fresh worker met exactly what the last one met: the same model would very likely meet it
        # too. Only a stronger one, when the owner authorized it, is worth one of the retries left.
        task.needs_stronger = (task.code_reds >= ESCALATE_AFTER and not task.escalated
                               and task.attempts < cfg.max_retries and bool(_stronger(state, task, cfg)))
        if not task.needs_stronger:
            _ask_repeated(state, task, actions)
            return
    if task.attempts < cfg.max_retries:
        # Back to pending: the next Tick re-dispatches it, so a retry meets the
        # same brake, caps, one-worker-per-repo rule and implementer choice as
        # any other dispatch.
        _release_held(task, actions)
        task.attempts += 1
        task.status = "pending"
        task.started_at = 0.0
        return
    task.status = "failed"
    _open(state, actions, task.id,
          "Task %s failed after %d retries: %s" % (task.id, task.attempts, task.last_failure[:QUESTION_DETAIL]),
          ["retry", "skip"], "retry_exhausted")


def _on_worker_done(state: ShipState, event: WorkerDone, cfg: ShipConfig, actions: list) -> None:
    task = _holder(state, event.dispatch_id)
    if task is None or task.refused:
        return
    if task.status == "gated":
        # It finished after all (its ask expired and it went on): the timeout or
        # question the owner was being asked is moot. Any other gate stays.
        for kind in ("timeout", "question"):
            if _task_gate_open(state, task.id, kind):
                _drop_task_gate(state, task.id, kind)
                task.status = "running"
    _drop_task_gate(state, task.id, "stalled")  # it finished: nothing left to decide about its start
    if task.status != "running":
        return
    if event.outcome == "succeeded":
        task.status = "gating"
        task.started_at = 0.0  # the gate's own clock starts at the next tick
        actions.append(RunGate(task.id, task.type != "verification"))
    elif event.dialog:
        # A relaunch would meet the same dialog: ask the owner once, and spend no retry on it.
        _release_held(task, actions)
        task.status = "gated"
        task.last_failure = "worker stopped on a startup dialog: %s" % event.dialog
        _open(state, actions, task.id, startup_question(task, event.dialog), ["retry", "skip"], "setup")
    else:
        _red(state, task, "worker %s" % (event.outcome or "failed"), cfg, actions)


def startup_question(task: TaskState, waits: str, handle: str = "") -> str:
    """The one question about a worker stuck on its agent's startup dialog."""
    return ("Task %s's worker%s is stuck on a startup dialog: %s. Answer that dialog yourself in its "
            "Orca terminal%s; Rein never changes an agent's trust settings. Then retry (a fresh worker, "
            "no retry spent) or skip the task."
            % (task.id, " (%s)" % task.agent if task.agent else "", waits, " %s" % handle if handle else ""))


def aborted_launch_question(task: TaskState, blocker: str, path: str, terminal: str, why_no_terminal: str = "") -> str:
    """The one question about a launch Orca aborted on its agent's startup dialog."""
    where = "%s%s" % (task.repo, " (%s)" % path if path else "")
    if terminal:
        opened = ("Rein opened a terminal with %s in that worktree (%s, Orca does not close it): answer the "
                  "dialog there" % (task.agent or "the agent", terminal))
    elif task.agent:
        opened = ("Rein could not open a terminal for you (%s): open %s in that worktree yourself and answer "
                  "the dialog there" % (why_no_terminal or "no reason given", task.agent))
    else:
        opened = "Open the agent in that worktree yourself and answer the dialog there"
    return ("Orca aborted the start of task %s's worker%s in %s because the agent stopped on a startup dialog: "
            "%s (Orca: %s). %s. Rein never answers it nor changes an agent's trust settings; it retries by "
            "itself once a new start is no longer aborted (no retry is spent). Or skip the task."
            % (task.id, " (%s)" % task.agent if task.agent else "", where,
               blocker_words(blocker), blocker, opened))


def blocker_words(blocker: str) -> str:
    return re.sub(r"^agent-|-prompt$", "", blocker).replace("-", " ")


def _on_gate_verdict(state: ShipState, event: GateVerdict, cfg: ShipConfig, actions: list) -> None:
    task = state.tasks.get(event.task_id)
    if task is None or task.status != "gating":
        return
    if event.dispatch_id and task.dispatch_id and event.dispatch_id != task.dispatch_id:
        return  # the gate of an earlier attempt
    task.touched = sorted(set(task.touched or []) | set(event.touched or []))
    if event.outside_flagged or event.unresolved:
        task.outside_held = copy.deepcopy(task.outside_before)
    elif event.exit_code in (0, 1):  # judged, and nothing outside is left from this or an earlier attempt
        task.outside_held = {}
    if event.admission_waiting:
        # Ordinary contention, not a decision: the same gate (same worker attempt, no retry spent)
        # runs again by itself once the wait clock says so.
        task.admission_wait = _note_wait(dict(task.admission_wait or {}), event.reason, event.inputs)
        task.status, task.started_at = WAITING, 0.0
        return
    task.admission_wait = {}
    if event.exit_code == 0:  # judged green: what its Verification left to the candidate goes with it
        task.deferred = list(event.deferred or [])
    if event.exit_code == 0 and event.unresolved:
        # Green, but something outside the worktree may be this worker's and cannot be told from
        # other sessions' activity: never closed on its own, the owner answers.
        _release_held(task, actions)
        task.status = "gated"
        task.last_failure = "unresolved activity outside the worktree"
        _forget_defect(task)  # its checks passed
        _open(state, actions, task.id,
              "Task %s passed its gate, but the guard has something it cannot settle: %s. For activity "
              "outside the worktree (it may include what the worker wrote there and cannot be told apart from "
              "other sessions' work) check those checkouts; for a pre-commit hook that could not be re-run, run "
              "it by hand on that commit, or `rein accept-outside --hook <sha>` to remember it for this "
              "run. accept = it is fine, close the task; retry = a fresh worker (revert what the worker wrote "
              "first); skip = fail the task."
              % (task.id, "; ".join(event.unresolved)[:QUESTION_DETAIL]), ["accept", "retry", "skip"], "outside")
        return
    if event.exit_code == 0:
        if task.human_review:  # the gate is green; a person still has to say so
            _release_held(task, actions)
            task.status = "gated"
            _open(state, actions, task.id,
                  "Task %s passed its gate. Approve it to close it, or reject it." % task.id,
                  ["approve", "reject"], "human_review")
            return
        _complete(state, task, actions)
        _release_held(task, actions)
        _settle(state, actions)
    elif event.exit_code != 126 and triage.is_infra(event.checks) and not task.rechecked:
        # The environment failed and nothing says the code did: the same check again, once, on the
        # same work (no worker, no retry spent). The owner is asked if it fails again.
        task.rechecked, task.started_at = True, 0.0
        actions.append(Say("%s: the environment failed, not the code; running the check again" % task.id))
        actions.append(RunGate(task.id, task.type != "verification"))
    elif event.exit_code == 126 or triage.is_blocked(event.reason, event.checks):
        task.status = "gated"
        task.check_blocked = triage.clean(event.reason)[:GATE_FAILURE_CAP] or "no reason given"
        _open(state, actions, task.id, check_blocked_question(task), CHECK_OPTIONS, "task_gate")
    else:
        _red(state, task, event.reason, cfg, actions, event.checks, event.defects)


CHECK_OPTIONS = ["retry", "fix", "skip"]


def check_blocked_question(task: TaskState) -> str:
    return ("The check for task %s gave no verdict on its code: %s. "
            "retry = run the check again on the same work (no new worker); fix = a worker takes it as a "
            "real failure; skip = fail the task." % (task.id, task.check_blocked[:QUESTION_DETAIL]))


def _on_question(state: ShipState, event: Question, actions: list) -> None:
    if event.dispatch_id and event.dispatch_id == state.audit_dispatch:
        if not _owner_gate_open(state, "question"):  # the auditor asks; the owner answers
            _open(state, actions, None, event.text, [], "question", event.message_id, qclass=event.qclass)
        return
    task = _holder(state, event.dispatch_id)
    if task is None or task.status != "running":
        return
    task.active = True  # a worker that asks has started
    _drop_task_gate(state, task.id, "stalled")
    if any(g.get("kind") == "question" and g.get("task_id") == task.id
           for g in list(state.gates.values()) + state.pending_gates):
        return
    if event.auto_reply:
        # The project brief states this exactly: the worker is answered and goes on; nobody is asked.
        actions.append(Relay(event.message_id, event.auto_reply))
        actions.append(Say("%s: answered an operational question from the project brief (%s: %s); the owner was "
                           "not asked" % (task.id, event.auto_fact or "?", event.auto_source or "?")))
        return
    task.status = "gated"
    _open(state, actions, task.id, event.text, [], "question", event.message_id, qclass=event.qclass)


_RESOLUTIONS = {
    "human_review": ("approve", "reject"),
    "retry_exhausted": ("retry", "skip"),
    "setup": ("retry", "skip"),
    "admission": ("retry", "skip"),
    "task_gate": tuple(CHECK_OPTIONS),
    "outside": ("accept", "retry", "skip"),
    "timeout": ("retry", "skip"),
    "brake": ("retry", "pause", "switch-to-codex"),  # switch-to-codex: gates opened by an older Rein
    "audit_exhausted": ("fix", "accept", "reject"),
    "audit_timeout": ("retry", "skip"),
    "audit_failed": ("retry-audit", "accept", "reject"),
    "audit_guard": ("retry-audit", "accept", "reject"),
    "repo_gate": ("retry", "skip"),
    "repo_gate_red": ("retry", "skip"),
    "repo_gate_inconclusive": ("retry", "fix", "skip"),
    "stalled": tuple(STALL_OPTIONS),
    "host_registry": ("continue", "stop"),
    "landing": ("retry", "skip"),
}


def _on_gate_resolved(state: ShipState, event: GateResolved, cfg: ShipConfig, actions: list) -> None:
    gate = state.gates.get(event.gate_id)
    if gate is None:
        return
    kind, resolution = gate.get("kind"), event.resolution
    allowed = _RESOLUTIONS.get(kind)
    if allowed is not None and resolution not in allowed:
        return
    if allowed is None and kind != "question":
        return
    if kind == "admission" and gate.get("repo") and resolution != "retry":
        # A gate opened by an earlier Rein still offered `skip`. Orca has resolved it, so nobody can
        # answer it again: say so once, and take it as `retry` (a full gate is never skipped for capacity).
        actions.append(Say("ignored the answer %r to the capacity gate of %s's full gate: it is never skipped "
                           "for capacity; it is retried instead" % (resolution, gate["repo"])))
        resolution = "retry"
    del state.gates[event.gate_id]
    if not gate.get("auto"):  # Rein's own probe retry is not a decision the owner made
        decision = {"gate": event.gate_id, "kind": kind, "task_id": gate.get("task_id"),
                    "question": str(gate.get("question") or ""), "answer": resolution}
        if gate.get("qclass"):
            decision["class"] = gate["qclass"]
        state.owner_decisions.append(decision)
    task = state.tasks.get(gate.get("task_id"))

    if kind == "stalled":
        if task is None or task.status != "running" or task.dispatch_id != gate.get("dispatch"):
            return  # the worker finished, asked, or was replaced meanwhile: the answer is moot
        task.stall_answered = task.dispatch_id
        if resolution == "retry":
            task.status = "gated"  # what a stop's WorkerStopped expects, as after a timeout
            actions.append(StopWorker(task.id, task.dispatch_id, "retry"))
            return
        if resolution == "resend":
            actions.append(ResendBrief(task.id, task.dispatch_id))
        task.launched_at = 0.0  # the next Tick re-arms the window
    elif kind == "question":
        if gate.get("task_id") is not None and (task is None or task.status != "gated"):
            return  # the worker already moved on (it finished, or was stopped): nobody is waiting for this answer
        actions.append(Relay(gate.get("message_id", ""), resolution))
        if task is not None:
            task.status = "running"
            task.started_at = 0.0  # time spent waiting on the human does not count
        if task is None and state.audit_dispatch:
            state.audit_started_at = 0.0  # likewise for the auditor
    elif kind == "human_review":
        if task is not None:
            if resolution == "approve":
                _complete(state, task, actions)
            else:
                task.status = "failed"
        _settle(state, actions)
    elif kind == "setup" and gate.get("task_id") is None:
        # The changed files could not be listed. Retry lists them again; skip ends the audit unapproved.
        if state.phase == "auditing":
            if resolution == "retry":
                actions.append(ComputeChanges())
            else:
                _end_audit(state, actions, "skipped")
    elif kind == "timeout":
        if task is not None:
            if task.dispatch_id and task.stop_unconfirmed == task.dispatch_id:
                # The owner already checked this worker after an unconfirmed stop: fence it, never stop it again.
                actions.append(AbandonWorker(task.id, task.dispatch_id))
                _after_stop(state, task, resolution, actions)
            elif task.dispatch_id:  # the worker may still be running: stop it, and wait for proof
                actions.append(StopWorker(task.id, task.dispatch_id, resolution))
            else:
                _after_stop(state, task, resolution, actions)
    elif kind == "outside":
        if task is not None:
            _release_held(task, actions)
            if resolution == "accept":  # the owner says it is not the worker's: the green stands
                task.status = "gating"
                _on_gate_verdict(state, GateVerdict(task.id, 0, "", task.dispatch_id), cfg, actions)
            elif resolution == "retry":
                task.status, task.attempts = "pending", 0
            else:
                task.status = "failed"
        _settle(state, actions)
    elif kind == "task_gate":
        if task is not None and task.status == "gated":
            blocked, task.check_blocked = task.check_blocked, ""
            if resolution == "retry":
                task.status, task.started_at = "gating", 0.0
                actions.append(RunGate(task.id, task.type != "verification"))
            else:
                _release_held(task, actions)
                if resolution == "fix":
                    task.status, task.attempts, task.last_failure = "pending", 0, blocked
                    _forget_defect(task)  # the latest check proved none
                else:
                    task.status = "failed"
        _settle(state, actions)
    elif kind == "admission":
        # The automatic wait ran out (or the owner stopped it): retry waits again with a fresh budget,
        # starting with a run now; skip fails the task. A repo's full gate only retries (never skipped
        # for capacity: the audit would start without the full suite).
        if task is not None and task.status == "gated":
            if resolution == "skip":
                task.admission_wait = {}
                _release_held(task, actions)
                task.status = "failed"
                _settle(state, actions)
            else:
                task.admission_wait = {}  # a fresh wait, with a fresh budget, if it meets no capacity again
                task.status, task.started_at = "gating", 0.0
                actions.append(RunGate(task.id, task.type != "verification"))
        elif gate.get("repo") and state.repo_gates.get(gate["repo"]) == "admission":
            repo = gate["repo"]
            old = state.repo_waits.get(repo) or {}
            state.repo_waits[repo] = {}  # a fresh wait if it meets no capacity again
            state.repo_gates[repo] = "running"
            recheck = tuple(gate.get("recheck") or old.get("recheck") or ())
            actions.append(RunRepoGate(repo, recheck) if recheck else _run_repo_gate(state, repo))
    elif kind == "setup" and resolution == "retry" and task is not None \
            and task.status == "gated" and task.dispatch_id:
        # Opened by an earlier Rein for a check that could not run (a start that failed holds no
        # dispatch): the check is run again on the same work.
        task.status, task.started_at = "gating", 0.0
        actions.append(RunGate(task.id, task.type != "verification"))
    elif kind in ("retry_exhausted", "setup"):
        if task is not None:
            _release_held(task, actions)
            if resolution == "retry":
                task.status, task.attempts = "pending", 0
                if not gate.get("auto"):  # Rein's own probe of a dialog is not the owner's word
                    task.needs_stronger = False
            else:
                task.status = "failed"
        _settle(state, actions)
    elif kind == "landing":
        if task is not None and task.status == LANDING:
            task.landing = {}
            if resolution != "retry":
                task.status = "failed"  # its commits stay at their backup ref
        _settle(state, actions)
    elif kind == "host_registry":
        if resolution == "continue":
            state.host_cap_off = True  # the owner's choice: this run goes on without the host cap
        else:
            state.paused = True  # nothing new starts; the run ends once running workers settle
            if not _live_workers(state):
                state.paused = False
                actions.append(Finish())
    elif kind == "brake":
        state.forced_implementer = []  # route by quota again; a legacy forced Codex could loop on the brake
        state.phase = "running"
        if resolution == "pause":
            # Nothing new starts, but running workers stay supervised until they settle.
            state.paused = True
            if not _live_workers(state):
                state.paused = False
                actions.append(Finish())
    elif kind == "audit_exhausted":
        if state.phase == "auditing":
            if resolution == "fix" and not state.pending_findings:
                _open(state, actions, None,
                      "Rein found no audit findings to fix (none were stored and the latest review episode has "
                      "none), so no fix round was started. Retry re-lists the changes and audits again; skip ends "
                      "the audit unapproved.", ["retry", "skip"], "setup")
            elif resolution == "fix":
                state.extra_audit_rounds += 1
                _start_fix_round(state, state.pending_changed_files, state.pending_findings)
                state.pending_findings, state.pending_changed_files = [], []
            else:
                _end_audit(state, actions, "approved" if resolution == "accept" else "rejected")
    elif kind in ("repo_gate", "repo_gate_red", "repo_gate_inconclusive"):
        repo = gate.get("repo") or ""
        if state.repo_gates.get(repo) not in ("setup", "red", "inconclusive"):
            return  # already moved on
        if resolution == "skip":
            state.repo_gates[repo] = "skipped"
            unrun = list(repo_deferred(state, repo))
            if unrun:  # never passed, and no certification owns them: said to the owner and the auditor
                state.deferred_unrun[repo] = unrun
            _after_repo_gates(state, actions)
        elif kind in ("repo_gate", "repo_gate_inconclusive") and resolution == "retry":
            state.repo_gates[repo] = "running"
            state.repo_gate_reds.pop(repo, None)
            actions.append(_run_repo_gate(state, repo))
        else:
            _gate_fix_task(state, repo, gate.get("reason") or "the full gate of %s was red" % repo)
    elif kind in ("audit_timeout", "audit_failed", "audit_guard") and state.phase != "auditing":
        pass  # the audit moved on while the owner was deciding
    elif kind == "audit_guard":
        pending = state.pending_verdict
        state.pending_verdict = {}
        if resolution == "retry-audit":  # the guard's baseline is kept: what was not reverted stays red
            _drop_audit(state, actions)
            actions.append(ComputeChanges())
        elif resolution == "reject":
            state.audit_guard_held = {}
            _end_audit(state, actions, "rejected")
        else:  # accept: the owner says that activity is not the auditor's; its verdict stands
            state.audit_guard_held = {}
            if pending:
                _on_audit_verdict(state, AuditVerdict(pending["verdict"], pending["blocking"],
                                                      list(pending["changed_files"]),
                                                      list(pending["findings"])), cfg, actions)
    elif kind == "audit_timeout" and gate.get("audit") != state.audit_dispatch:
        pass  # it belonged to an earlier audit; resolving it must not touch this one
    elif kind == "audit_timeout":
        _drop_audit(state, actions)
        if resolution == "retry":
            actions.append(ComputeChanges())
        else:
            _end_audit(state, actions, "skipped")
    elif kind == "audit_failed":
        if resolution == "retry-audit":
            _drop_audit(state, actions)
            actions.append(ComputeChanges())
        else:
            _end_audit(state, actions, "approved" if resolution == "accept" else "rejected")


def _after_stop(state: ShipState, task: TaskState, resolution: str, actions: list) -> None:
    task.stop_unconfirmed = task.refused = ""
    _release_held(task, actions)
    if resolution == "retry":
        task.status, task.attempts, task.needs_stronger = "pending", 0, False
    else:
        task.status = "failed"
    _settle(state, actions)


def _on_worker_stopped(state: ShipState, event: WorkerStopped, actions: list) -> None:
    task = state.tasks.get(event.task_id)
    if task is None or task.status != "gated":
        return
    if event.confirmed:
        _after_stop(state, task, event.resolution, actions)
        return
    if task.dispatch_id and task.stop_unconfirmed == task.dispatch_id:
        # The owner already answered the unconfirmed-stop gate: that answer is their confirmation.
        actions.append(AbandonWorker(task.id, task.dispatch_id))
        _after_stop(state, task, event.resolution, actions)
        return
    # No proof the worker is gone: re-running or abandoning the task could leave
    # two workers on one worktree. Ask the owner once; their answer fences the worker.
    task.stop_unconfirmed = task.dispatch_id
    _open(state, actions, task.id,
          "Rein could not confirm that the worker of %s has stopped (%s). Check Orca, then retry it or skip it."
          % (task.id, event.detail[:300] or "no detail"), ["retry", "skip"], "timeout")


def _drop_audit(state: ShipState, actions: list) -> None:
    """Forget the running audit worker (releasing it) so a new one can start."""
    if state.audit_dispatch:
        actions.append(Release(state.audit_dispatch))
    state.audit_dispatch, state.audit_started_at = "", 0.0
    state.changed_files = []


def _end_audit(state: ShipState, actions: list, result: str) -> None:
    if state.audit_dispatch:  # never end the run with an auditor still running
        actions.append(Release(state.audit_dispatch))
        state.audit_dispatch = ""
    state.audit_result = result
    if result == "approved" and state.delivery in ("", "implemented"):
        state.delivery = "reviewed"  # approved is not queued, let alone integrated
    state.phase = "done"
    actions.append(Finish())


def _in_repo(state: ShipState, repo: str, path: str) -> bool:
    root = state.worktree_paths.get(repo)
    prefixes = [repo.rstrip("/") + "/"]
    if root:
        prefixes.append(root.rstrip("/") + "/")
    return any(path.startswith(p) for p in prefixes)


def _fix_repos(state: ShipState, changed_files: list) -> list:
    repos = []
    for task in state.tasks.values():
        if task.repo not in repos:
            repos.append(task.repo)
    touched = [r for r in repos if any(_in_repo(state, r, f) for f in changed_files)]
    return touched or repos


def _repo_relative(state: ShipState, repo: str, path: str) -> str:
    root = state.worktree_paths.get(repo)
    prefixes = [repo.rstrip("/") + "/"]
    if root:
        prefixes.append(root.rstrip("/") + "/")
    for p in prefixes:
        if path.startswith(p):
            return path[len(p):]
    return ""


def _names_file(finding: str, rel: str) -> bool:
    """True when the finding mentions the repo-relative path or a delimited basename."""
    if not rel:
        return False
    if rel in finding:
        return True
    base = rel.rsplit("/", 1)[-1]
    return bool(base) and re.search(r"(?<![\w.\-])%s(?![\w\-])(?!\.\w)" % re.escape(base), finding) is not None


def _fix_assignments(state: ShipState, changed_files: list, findings: list) -> list:
    """[(repo, findings)] for the fix tasks: each repo gets the findings naming its files
    plus the unassigned ones, and only repos with an assigned finding get a task. When no
    finding names any file, every touched repo gets every finding."""
    repos = _fix_repos(state, changed_files)
    rels = {r: [x for x in (_repo_relative(state, r, f) for f in changed_files) if x] for r in repos}
    assigned = {r: [f for f in findings if any(_names_file(f, x) for x in rels[r])] for r in repos}
    named = {f for fs in assigned.values() for f in fs}
    if not named:
        return [(r, list(findings)) for r in repos]

    def homes(finding):
        # A finding that names no file goes to the repo it names, else to every touched repo:
        # never only to a repo that happens to have another finding.
        return [r for r in repos if _names_repo(finding, r)] or repos

    out = []
    for r in repos:
        mine = [f for f in findings if f in assigned[r] or (f not in named and r in homes(f))]
        if mine:
            out.append((r, mine))
    return out


def _names_repo(finding: str, repo: str) -> bool:
    """True when the finding mentions the repo's name (or its last dash part, `admin` of `proxima-admin`)."""
    names = {repo, repo.rsplit("-", 1)[-1]}
    return any(n and re.search(r"(?<![\w\-])%s(?![\w\-])" % re.escape(n), finding, re.IGNORECASE)
               for n in names if len(n) >= 3)


def _on_changes_computed(state: ShipState, event: ChangesComputed, cfg: ShipConfig, actions: list) -> None:
    if state.phase != "auditing":
        return
    if state.audit_dispatch or _owner_gate_open(state, *AUDIT_HOLDS):
        return  # an audit is running, or the owner has not yet decided about the last one
    state.changed_files = list(event.changed_files)
    state.audit_reviewed = False
    state.audit_basis = audit_basis(("", ""), state.changed_files, cfg, state.audit_rounds > 0)
    if cfg.models_errors:  # flow.config.json was read again and no longer says who may audit
        _open(state, actions, None, "The audit cannot start: %s. Fix flow.config.json, then retry (Rein reads "
              "it again), or skip the audit (the change stays unapproved)?" % "; ".join(cfg.models_errors),
              ["retry", "skip"], "setup")
        return
    implementers = state.launched_agents or state.implementer_agents  # what Orca ran, not what was asked
    # audit_model also applies ship.auditExclude: permanent, while the run's Orca refusals are reset below.
    (agent, model), allowed = audit_choice(
        state.changed_files, implementers, cfg, event.limits,
                               reaudit=state.audit_rounds > 0, exclude=state.audit_excluded)
    braked = quota.brake_reason(event.limits, agent, cfg.brake_percent) if agent else ""
    state.audit_basis = audit_basis(("", "") if braked else (agent, model), state.changed_files, cfg,
                                    state.audit_rounds > 0)
    if not agent:
        refused = ", ".join(state.audit_excluded)
        state.audit_excluded = []  # the retry tries every reviewer again, once the owner fixed Orca
        if cfg.models.get("audit") or cfg.models.get("auditRisky"):
            question = ("No reviewer ship.models authorizes for this change can audit it now (capacity, "
                        "ship.auditExclude: %s, or refused by Orca: %s). Free capacity or change flow.config.json, "
                        "then retry (Rein reads both lists again), or skip the audit (the change stays "
                        "unapproved)?" % (", ".join(cfg.audit_exclude) or "none", refused or "none"))
        elif not refused:
            question = ("Every reviewer is excluded by ship.auditExclude (%s) or unavailable: no reviewer can "
                        "audit. Change ship.auditExclude in flow.config.json, then retry (Rein reads it again), "
                        "or skip the audit (the change stays unapproved)?" % ", ".join(cfg.audit_exclude))
        else:
            if cfg.audit_exclude:
                refused += "; excluded by ship.auditExclude: %s" % ", ".join(cfg.audit_exclude)
            question = ("Orca refused to start the audit on every reviewer (%s): no other reviewer is available. "
                        "Fix Orca, then retry (every reviewer is tried again), or skip the audit (the change "
                        "stays unapproved)?" % refused)
        _open(state, actions, None, question, ["retry", "skip"], "setup")
        return
    if braked:
        _open(state, actions, None,
              "The quota brake prevents this audit: no eligible reviewer has verified capacity (%s). Retry once "
              "usable capacity is reported, or skip the audit (the change stays unapproved)?" % braked,
              ["retry", "skip"], "setup")
        return
    actions.append(StartAudit(agent, model, [list(m) for m in allowed]))


def _on_changes_failed(state: ShipState, event: ChangesFailed, actions: list) -> None:
    if state.phase != "auditing":
        return
    if state.audit_dispatch or _owner_gate_open(state, *AUDIT_HOLDS):
        return
    state.audit_reviewed, state.audit_basis = False, ""
    _open(state, actions, None,
          "Rein could not list the changed files, so the audit cannot start: %s" % event.error[:600],
          ["retry", "skip"], "setup")


def _on_audit_verdict(state: ShipState, event: AuditVerdict, cfg: ShipConfig, actions: list) -> None:
    if state.phase != "auditing":
        return
    state.audit_started_at = 0.0
    # Any verdict ends the audit a timeout gate was about.
    state.gates = {k: g for k, g in state.gates.items()
                   if not (g.get("kind") == "audit_timeout" and g.get("task_id") is None)}
    state.pending_gates = [g for g in state.pending_gates
                           if not (g.get("kind") == "audit_timeout" and g.get("task_id") is None)]
    if event.verdict == "NO_VERDICT":
        if _owner_gate_open(state, "audit_failed"):
            return
        # The auditor produced nothing usable. That is not the implementer's
        # fault, so no fix round: the owner decides.
        _open(state, actions, None,
              "The audit produced no usable verdict: %s" % "; ".join(event.findings)[:400],
              ["retry-audit", "accept", "reject"], "audit_failed")
        return
    if event.guard:
        # The auditor's verdict is not taken while the guard says it broke a rule: not green, not even
        # to "request changes" on its own say. The owner decides (accept / re-audit / reject).
        if _owner_gate_open(state, "audit_guard"):
            return
        state.pending_verdict = {"verdict": event.verdict, "blocking": event.blocking,
                                 "changed_files": list(event.changed_files), "findings": list(event.findings)}
        _open(state, actions, None,
              "The audit recorded %s, but Rein's guard found the auditor broke a rule, so that verdict is not "
              "taken: %s. Check it (the checkouts named, git log, git diff) and revert what the auditor wrote. "
              "retry-audit = a new audit (what is not reverted stays red; `rein accept-outside --path/--commit` "
              "names a change that is another session's); accept = it is not the auditor's, the verdict stands; "
              "reject = end the audit rejected."
              % (event.verdict, "; ".join(event.guard)[:QUESTION_DETAIL]),
              ["retry-audit", "accept", "reject"], "audit_guard")
        return
    state.audit_reviewed = True  # this reviewer's verdict is taken
    approved = event.verdict == "APPROVED" or (
        event.verdict == "CHANGES_REQUESTED" and event.blocking <= 0
    )
    if approved:
        _end_audit(state, actions, "approved")
        return
    # maxAuditRounds counts audits: with the default 2, one fix round and a second, final audit.
    exhausted = state.audit_rounds + 1 >= cfg.max_audit_rounds + state.extra_audit_rounds
    # A fix the owner skipped is never reopened by a round nobody asked for: the owner decides.
    skipped = skipped_fix_tasks(state)
    if exhausted or skipped:
        if _owner_gate_open(state, "audit_exhausted"):
            return
        state.pending_findings = list(event.findings)
        state.pending_changed_files = list(event.changed_files)
        summary = "\n".join(event.findings)[:600]
        why = ("after %d audit(s)" % (state.audit_rounds + 1) if exhausted else
               "and you skipped the fix task(s) %s" % ", ".join(t.id for t in skipped))
        # The run ends only when the owner answers: accept makes the audit approved, reject rejected.
        _open(state, actions, None,
              "The audit still has %d blocking finding(s) %s. Fix them in one more round, accept the change anyway, or reject it? %s"
              % (event.blocking, why, summary),
              ["fix", "accept", "reject"], "audit_exhausted")
        return
    _start_fix_round(state, event.changed_files, list(event.findings))


_SEVERITY_ORDER = {"BLOCKING": 0, "IMPORTANT": 1, "SUGGESTION": 2}


def _by_severity(findings: list) -> list:
    """BLOCKING first, then IMPORTANT, then SUGGESTION; the order within a severity is kept."""
    return sorted(findings, key=lambda f: _SEVERITY_ORDER.get(f.split(":", 1)[0].strip().upper(), 3))


def _start_fix_round(state: ShipState, changed_files: list, findings: list) -> None:
    state.audit_rounds += 1
    findings = _by_severity(findings)
    blocking = [f for f in findings if f.split(":", 1)[0].strip().upper() == "BLOCKING"]
    state.previous_blocking = blocking or list(findings)  # unlabelled findings: verify them all
    for repo, repo_findings in _fix_assignments(state, list(changed_files), list(findings)):
        fix_id = "%s%d-%s" % (_FIX_PREFIX, state.audit_rounds, repo)
        text = "\n".join(repo_findings)[:GATE_FAILURE_CAP]
        state.tasks[fix_id] = TaskState(
            id=fix_id, repo=repo, deps=[], human_review=False, verification="",
            type="implementation", last_failure=text, audit_findings=text,
        )
    state.phase = "fixing"
