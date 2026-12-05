"""What a `rein ship` run did, kept after its state is archived, so `rein token-report --sessions`
can explain how REIN is used.

One JSONL file per run in `~/.claude/rein/ship-events/` ($REIN_EVENTS_DIR moves it; REIN_EVENTS=0
writes nothing). Only significant changes are recorded, never a poll, and only by code that runs
anyway: no model turn is spent on it. Nothing here names a project, a path, a task, a person or an
account, and no prompt, output or answer is kept: ids are hashed, and every other value is a number
or comes from REIN's own vocabulary. Nothing is sent anywhere. The files stay until `rein
token-report --prune DAYS --yes` deletes the old ones."""

from __future__ import annotations

import hashlib
import json
import os
import re

import failure_triage as _triage
import quota as _quota

VERSION = 1
MODES = 0o600
_FACTS = ("install", "test", "testOne", "lint", "typecheck", "build", "integration", "env")
VERDICTS = ("APPROVED", "CHANGES_REQUESTED", "NO_VERDICT")  # the episode file may hold anything
_CLAUDE = re.compile(r"(?:claude-)?(?:opus|sonnet|haiku|fable)(?:-\d{1,2}){0,2}(?:-20\d{6})?")


def events_dir() -> str:
    return os.environ.get("REIN_EVENTS_DIR") or os.path.expanduser("~/.claude/rein/ship-events")


def _opaque(*parts) -> str:
    return hashlib.sha256("\0".join(map(str, parts)).encode("utf-8")).hexdigest()[:12]


def append(run_id: str, at: float, events: list) -> None:
    """Add one line per event; a record that cannot be written never affects the run."""
    if not events or not run_id or os.environ.get("REIN_EVENTS") == "0":
        return
    run = _opaque(run_id)
    try:
        lines = "".join(json.dumps(dict(
            e, v=VERSION, at=at, run=run, **({"task": _opaque(run_id, e["task"])} if e.get("task") else {})),
            sort_keys=True) + "\n" for e in events)
        os.makedirs(events_dir(), exist_ok=True)
        fd = os.open(os.path.join(events_dir(), run + ".jsonl"), os.O_WRONLY | os.O_APPEND | os.O_CREAT, MODES)
        with os.fdopen(fd, "a", encoding="utf-8") as fh:
            fh.write(lines)
    except (OSError, TypeError, ValueError):
        pass


def parallel(tasks) -> int:
    """How many workers the plan's repos and dependencies allow at once. Two tasks can overlap when they
    are in different repos and neither needs the other, even through a third. 1 always means that no two
    can. More than 1 is an estimate: groups are grown greedily, so a larger one may be missed, and plan
    order, worker slots, quota and timing may still keep tasks apart. It's never what really ran."""
    tasks = {t.id: t for t in tasks}
    needs: dict = {}
    for tid in tasks:
        todo, seen = list(tasks[tid].deps), set()
        while todo:
            dep = todo.pop()
            if dep in tasks and dep not in seen:
                seen.add(dep)
                todo += tasks[dep].deps
        needs[tid] = seen
    workers = [t for t in tasks.values() if not t.human_review or t.verification.strip()]  # the rest run no worker
    most = 0
    for first in workers:
        group = [first]
        for t in workers:
            if all(t.repo != g.repo and t.id not in needs[g.id] and g.id not in needs[t.id] for g in group):
                group.append(t)
        most = max(most, len(group))
    return most


def started(state, resumed: bool, rein: str) -> dict:
    tasks = [t for t in state.tasks.values() if not t.id.startswith(("AUDIT", "GATE"))]
    return {"event": "start", "tasks": len(tasks), "repos": len({t.repo for t in tasks}),
            "edges": sum(len(t.deps) for t in tasks), "parallel": parallel(tasks), "resumed": resumed, "rein": rein}


def launched(role: str, task: str, requested: str, reported: str, identity: str, escalated: bool = False,
             attempt: int = 1) -> dict:
    return {"event": "launch", "role": role, "task": task, "requested": _public(requested),
            "reported": _public(reported), "identity": identity, "escalated": escalated, "attempt": attempt}


def finished(done: int, tasks: int, audit: str, delivery: str, usage) -> dict:
    """`usage`: the run's quota.usage_delta, per provider and window; None where it can't be told."""
    quota = {p: {w: v for w, v in used.items() if w in _quota.WINDOWS}
             for p, used in (usage or {}).items() if p in _quota.DEFAULT_MODELS}
    return {"event": "finish", "done": done, "tasks": tasks, "audit": audit, "delivery": delivery, "quota": quota}


def _public(name: str) -> str:
    """`agent/model` when REIN knows both; any other name ("other") may hold a customer or an account."""
    agent, _, model = name.partition("/")
    if not agent:
        return ""
    if agent not in _quota.DEFAULT_MODELS:
        agent, model = "other", model and "other"
    elif model and model != _quota.DEFAULT_MODELS[agent] and not (agent == "claude" and _CLAUDE.fullmatch(model)):
        model = "other"
    return "%s/%s" % (agent, model)


def _audit(round_: int, verdict, blocking, basis: str) -> dict:
    return {"event": "audit", "round": round_, "verdict": verdict if verdict in VERDICTS else "other",
            "blocking": blocking if isinstance(blocking, int) else 0, "basis": basis}


def _outcome(event) -> str:
    if event.admission_waiting:
        return "waiting"
    if event.exit_code == 0:
        return "green"
    return "blocked" if event.exit_code == 126 or _triage.is_blocked(event.reason, event.checks) else "red"


def _check(event, scope: str, task: str, then: str) -> dict:
    return {"event": "check", "scope": scope, "task": task, "outcome": _outcome(event),
            "kinds": sorted(set(event.checks or ())), "next": then,
            "seconds": None if event.seconds is None else round(event.seconds, 1)}


def _task_next(task) -> str:
    if task.status == "pending":
        return "escalate" if task.needs_stronger else "worker"
    return {"gating": "rerun", "waiting": "wait", "gated": "ask", "failed": "ask"}.get(task.status, "none")


def of(old, event, new, now: float) -> list:
    """The events one `decide(old, event) -> new` step stands for; [] when it changed nothing."""
    name = type(event).__name__
    if name == "GateVerdict":
        before, after = old.tasks.get(event.task_id), new.tasks.get(event.task_id)
        if before is None or before.status != "gating" or before == after:
            return []
        if event.admission_waiting and before.admission_wait:
            return []  # still the same wait
        return [_check(event, "task", event.task_id, _task_next(after))]
    if name == "RepoGateVerdict":
        if old.repo_gates.get(event.repo) != "running" or old == new and event.exit_code:
            return []
        if event.admission_waiting and old.repo_waits.get(event.repo):
            return []
        then = {"passed": "none", "running": "rerun", "waiting": "wait", "failed": "worker"}
        return [_check(event, "repo", event.repo, then.get(new.repo_gates.get(event.repo), "ask"))]
    if name == "Question" and getattr(event, "auto_reply", ""):
        # Answered from the project brief, so no gate opens and no `question` event is written when
        # one would have been: this one stands for it. The fact is REIN's own vocabulary (`test`, `env`).
        if any(t.dispatch_id == event.dispatch_id and t.status == "running" for t in old.tasks.values()):
            return [{"event": "question", "kind": "question", "class": event.qclass, "auto": True,
                     "fact": event.auto_fact if event.auto_fact in _FACTS else "other"}]
        return []
    if name == "WorkerDone" and event.outcome != "succeeded":
        for tid, before in old.tasks.items():
            if before.dispatch_id == event.dispatch_id and before != new.tasks[tid]:
                return [{"event": "worker_failed", "task": tid, "next": _task_next(new.tasks[tid])}]
    if name == "AuditVerdict" and old.phase == "auditing":
        if event.guard:
            return []  # held: it counts once the owner accepts it
        return [_audit(old.audit_rounds + 1, event.verdict, event.blocking, old.audit_basis)]
    if name == "GateResolved" and event.gate_id in old.gates and event.gate_id not in new.gates:
        gate = old.gates[event.gate_id]
        asked = gate.get("opened_at")
        held = old.pending_verdict if gate.get("kind") == "audit_guard" and event.resolution == "accept" \
            and old.phase == "auditing" else {}
        return ([] if gate.get("auto") else [{
            "event": "answer", "kind": gate.get("kind"), "waited": round(now - asked, 1) if asked else None}]) + (
            [_audit(old.audit_rounds + 1, held.get("verdict"), held.get("blocking"), old.audit_basis)] if held else [])
    return []
