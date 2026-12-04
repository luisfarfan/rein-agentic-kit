"""Deterministic benchmark: drive the real ship_decide.decide with a virtual clock.

Every decision (dispatch, gate, landing, repo gate, audit, fix rounds) is REIN's own pure core; only the
outside world (worker duration, gate results, merge outcome, audit verdict) is scripted per scenario.
"Current" = lanesPerRepo 1, every Verification run per task, auditor re-runs the full gate.
"Proposed" = lanes + deferred candidate checks + run-scoped evidence for the auditor.
"""

from __future__ import annotations

import copy
import heapq
import json
import os
import sys

REIN = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REIN, "plugins", "rein", "lib"))

import ship_decide as sd  # noqa: E402
import ship_state as ss  # noqa: E402
from ship_state import ShipState, TaskState  # noqa: E402

OK = {"claude": {"session": 10.0, "weekly": 10.0}, "codex": {"session": 10.0, "weekly": 10.0}}


class Cost:
    """Minutes per step: rough means of 113 measured ship runs (docs/benchmarks.md)."""
    targeted = 1.5      # lint + typecheck + affected tests of one task
    full_suite = 2.9    # one full-suite Verification slot (860 min / 294 runs)
    repo_gate = 6.0     # every slot of the repo, once
    audit = 12.0        # reviewer session
    land = 0.1          # git merge into the trunk
    session_start = 0.5  # worker start (Orca + setup), counted inside the worker duration


def task(tid, repo="api", deps=(), minutes=10.0, paths=None, full_verify=False, **kw):
    t = TaskState(id=tid, repo=repo, deps=list(deps), human_review=False,
                  verification="`pytest tests/test_%s.py`" % tid.lower(), type="implementation",
                  paths=list(paths) if paths is not None else ["src/%s/**" % tid.lower()], **kw)
    t._minutes = minutes
    t._full = full_verify
    return t


class Sim:
    def __init__(self, tasks, mode, script=None, lanes=3, max_workers=4):
        self.mode = mode
        self.cfg = sd.ShipConfig(lanes_per_repo=lanes if mode == "proposed" else 1,
                                 max_concurrent_workers=max_workers)
        self.state = ShipState(change="bench", plan_path="tasks.md")
        self.minutes, self.full = {}, {}
        for t in tasks:
            self.minutes[t.id], self.full[t.id] = t._minutes, t._full
            del t._minutes, t._full
            self.state.tasks[t.id] = t
        for repo in sorted({t.repo for t in tasks}):
            self.state.worktrees[repo] = "r::/w/" + repo
        self.script = script or {}
        self.now = 0.0
        self.q = []  # (time, seq, kind, payload)
        self.seq = 0
        self.m = dict(sessions=0, worker_minutes=0.0, task_gates=0, targeted_runs=0, full_suite_runs=0,
                      repo_gates=0, repo_gate_runs_with_deferred=0, audits=0, audit_full_gates=0,
                      landings=0, serial_redos=0, capacity_waits=0, owner_questions=0, fix_tasks=0,
                      gate_minutes=0.0, max_parallel=0, duplicate_live_sessions=0, redispatches=0)
        self.live = {}
        self.dispatch_n = 0
        self.ready_since = {}
        self.restarted = False
        self.finished = False

    # -- the world --------------------------------------------------------------
    def at(self, delay, kind, payload):
        self.seq += 1
        heapq.heappush(self.q, (self.now + delay, self.seq, kind, payload))

    def feed(self, event):
        """As the driver: a follow-up event an action returns is decided before anything else."""
        queue = [event]
        while queue:
            self.state, actions = sd.decide(self.state, queue.pop(0), self.cfg)
            for a in actions:
                follow = self.act(a)
                if follow is not None:
                    queue.append(follow)

    def tick(self):
        self.feed(sd.Tick(now=1_000_000 + self.now * 60, limits=OK))
        running = sum(1 for t in self.state.tasks.values() if t.status in ("running", "gating"))
        self.m["max_parallel"] = max(self.m["max_parallel"], running)

    def act(self, a):
        s = self.script
        if isinstance(a, sd.Dispatch):
            self.dispatch_n += 1
            self.m["sessions"] += 1
            t = self.state.tasks[a.task_id]
            if self.live.get(t.id):
                self.m["duplicate_live_sessions"] += 1
            self.live[t.id] = "d%d" % self.dispatch_n
            t.dispatch_id = "d%d" % self.dispatch_n
            t.launched_at = t.started_at = 1_000_000 + self.now * 60
            if a.lane:
                self.state.lanes.setdefault(a.repo, {})[a.lane] = {"id": "r::/w/%s-%s" % (a.repo, a.lane),
                                                                  "path": "/w/%s-%s" % (a.repo, a.lane),
                                                                  "task": t.id}
            if t.serial:
                self.m["serial_redos"] += 1
            minutes = self.minutes.get(t.id, 8.0)
            outcome = "succeeded"
            if s.get("interrupt") == t.id and not s.get("_interrupted"):
                s["_interrupted"] = True
                outcome, minutes = "failed", minutes / 2
            self.m["worker_minutes"] += minutes + Cost.session_start
            self.at(minutes + Cost.session_start, "done", (t.dispatch_id, outcome))
        elif isinstance(a, sd.RunGate):
            t = self.state.tasks[a.task_id]
            self.m["task_gates"] += 1
            self.m["targeted_runs"] += 1
            cost = Cost.targeted
            deferred = []
            if self.full.get(t.id):
                if self.mode == "proposed":
                    deferred = ["make test"]
                else:
                    self.m["full_suite_runs"] += 1
                    cost += Cost.full_suite
            self.m["gate_minutes"] += cost
            code, reason, waiting = 0, "", False
            if s.get("red_once") == t.id and not s.get("_red"):
                s["_red"] = True
                code, reason = 1, "test [failed] exit=1 $ pytest\nFAILED tests/test_x.py::test_y - assert 1 == 2"
            if s.get("no_capacity") == t.id and s.get("_cap", 0) < 2:
                s["_cap"] = s.get("_cap", 0) + 1
                waiting, code, reason = True, 75, "the runner has no capacity"
                self.m["capacity_waits"] += 1
                cost = 30.0  # the runner is busy for half an hour
            self.at(cost if not waiting else 0.2, "gate",
                    sd.GateVerdict(t.id, code, reason, t.dispatch_id, admission_waiting=waiting,
                                   checks=["code"] if code and not waiting else [], deferred=deferred,
                                   inputs={"head": "h", "tree": "t"} if waiting else {}))
            if waiting:
                self.cap_free_at = self.now + cost
        elif isinstance(a, sd.Land):
            self.m["landings"] += 1
            outcome = "merged"
            if s.get("overlap") == a.task_id and not s.get("_ov"):
                s["_ov"] = True
                outcome = "overlap"
            self.m["gate_minutes"] += Cost.land
            return sd.Landed(a.task_id, outcome, "src/shared.py" if outcome != "merged" else "",
                             "refs/rein/lanes/bench/%s/abc" % a.task_id)
        elif isinstance(a, sd.RunRepoGate):
            self.m["repo_gates"] += 1
            cost = Cost.repo_gate if not a.recheck else Cost.targeted
            if a.deferred:
                self.m["repo_gate_runs_with_deferred"] += 1
                cost += Cost.full_suite  # the deferred candidate commands, once for the repo
            self.m["gate_minutes"] += cost
            code, reason = 0, ""
            if s.get("cert_red") and not s.get("_cert"):
                s["_cert"] = True
                code, reason = 1, "lint [failed] exit=1 $ ruff check ."
            self.at(cost, "event", sd.RepoGateVerdict(a.repo, code, reason, checks=["code"] if code else []))
        elif isinstance(a, sd.ComputeChanges):
            self.at(0.05, "event", sd.ChangesComputed(["src/x.py"], OK))
        elif isinstance(a, sd.StartAudit):
            self.m["audits"] += 1
            self.m["sessions"] += 1
            self.state.audit_dispatch = "audit-%d" % self.m["audits"]
            # The auditor's own `rein gate` on the identical tree: re-run today, a run-evidence hit proposed.
            audit_gate = 0.0
            if self.mode == "current":
                self.m["audit_full_gates"] += 1
                audit_gate = Cost.repo_gate
                self.m["gate_minutes"] += audit_gate
            blocking = 0
            if s.get("audit_blocking") and self.m["audits"] == 1:
                blocking = 2
            verdict = "CHANGES_REQUESTED" if blocking else "APPROVED"
            self.at(Cost.audit + audit_gate, "audit",
                    sd.AuditVerdict(verdict, blocking, ["src/x.py"],
                                    ["BLOCKING src/x.py:1 a"] * blocking))
        elif isinstance(a, sd.OpenGate):
            self.m["owner_questions"] += 1
            # The owner answers the first option at once (retry/fix): a deterministic stand-in.
            gid = "g%d" % self.m["owner_questions"]
            self.state.gates[gid] = dict(a.gate) if hasattr(a, "gate") else {}
        elif isinstance(a, sd.Finish):
            self.finished = True

    def restart(self):
        """An orchestrator restart: the state goes through its JSON form and decide carries on."""
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "state.json")
            ss.save(self.state, path)
            self.state = ss.load(path)
        self.restarted = True

    def run(self, limit=2000):
        self.tick()
        steps = 0
        while not self.finished and steps < limit:
            steps += 1
            self.flush_open()
            if not self.q:
                self.tick()
                if not self.q:
                    break
                continue
            t, _seq, kind, payload = heapq.heappop(self.q)
            self.now = t
            if kind == "done":
                did, outcome = payload
                self.live = {k: v for k, v in self.live.items() if v != did}
                self.feed(sd.WorkerDone(did, outcome))
            elif kind in ("gate", "event"):
                self.feed(payload)
            elif kind == "audit":
                self.state.audit_dispatch = ""
                self.feed(payload)
            if self.script.get("restart_at") and not self.restarted and self.now >= self.script["restart_at"]:
                self.restart()
            # capacity: a waiting gate is retried by decide's wait clock on a later tick
            self.tick()
            if any(t.status == sd.WAITING for t in self.state.tasks.values()) and not self.q:
                self.at(1.0, "tickonly", None)
        self.m["fix_tasks"] = sum(1 for t in self.state.tasks if t.startswith(("AUDIT", "GATE")))
        self.m["wall_minutes"] = round(self.now, 2)
        self.m["finished"] = self.finished
        self.m["phase"] = self.state.phase
        self.m["audit"] = self.state.audit_result
        self.m["redispatches"] = self.dispatch_n - len(self.state.tasks)
        self.m["restarted"] = self.restarted
        self.m["tasks_done"] = sum(t.status == "done" for t in self.state.tasks.values())
        self.m["tasks"] = len(self.state.tasks)
        self.m["worker_minutes"] = round(self.m["worker_minutes"], 2)
        self.m["gate_minutes"] = round(self.m["gate_minutes"], 2)
        return self.m

    def flush_open(self):
        """Answer owner questions decide opened: the first option (retry / fix), as an attentive owner."""
        while self.state.pending_gates:
            g = self.state.pending_gates.pop(0)
            self.m["owner_questions"] += 1
            gid = "g%d" % self.m["owner_questions"]
            self.state.gates[gid] = g
            self.at(0.5, "event", sd.GateResolved(gid, (g.get("options") or ["retry"])[0]))


def scenarios():
    S = {}
    S["sequential"] = (lambda: [task("T1"), task("T2", deps=["T1"]), task("T3", deps=["T2"]),
                                task("T4", deps=["T3"])], {})
    S["independent_same_repo"] = (lambda: [task("T%d" % i, minutes=8 + 2 * i) for i in range(1, 6)], {})
    S["partial_deps"] = (lambda: [task("T1", minutes=12), task("T2", minutes=8), task("T3", deps=["T1"], minutes=6),
                                  task("T4", deps=["T2"], minutes=10), task("T5", deps=["T3", "T4"], minutes=5)], {})
    S["multi_repo"] = (lambda: [task("A1", "api"), task("A2", "api"), task("A3", "api", deps=["A1"]),
                                task("B1", "admin"), task("B2", "admin"), task("B3", "admin", deps=["B1", "B2"])], {})
    S["integration_conflict"] = (lambda: [task("T1", minutes=6), task("T2", minutes=10), task("T3", minutes=12)],
                                 {"overlap": "T3"})
    S["failing_targeted_test"] = (lambda: [task("T1"), task("T2"), task("T3")], {"red_once": "T2"})
    S["final_certification_red"] = (lambda: [task("T1"), task("T2")], {"cert_red": True})
    S["runner_no_capacity"] = (lambda: [task("T1", minutes=6), task("T2"), task("T3")], {"no_capacity": "T1"})
    S["orchestrator_restart"] = (lambda: [task("T1"), task("T2"), task("T3", deps=["T1"])], {"restart_at": 9.0})
    S["worker_interrupted"] = (lambda: [task("T1"), task("T2"), task("T3")], {"interrupt": "T2"})
    S["audit_blocking"] = (lambda: [task("T1"), task("T2")], {"audit_blocking": True})
    S["candidate_level_verifications"] = (lambda: [task("T%d" % i, full_verify=i % 2 == 0) for i in range(1, 7)], {})
    return S


def main():
    out = {}
    for name, (make, script) in scenarios().items():
        row = {}
        for mode in ("current", "proposed"):
            row[mode] = Sim(make(), mode, copy.deepcopy(script)).run()
        out[name] = row
    print(json.dumps(out, indent=1))
    return out


if __name__ == "__main__":
    main()
