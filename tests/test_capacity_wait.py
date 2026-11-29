"""A gate the project's execution engine did not admit waits and re-runs by itself.

Driver-level: the same gate is re-run with no new implementer and no attempt spent, a restart
restores the wait (never as a "timeout" whose retry relaunches a worker), the owner can stop it,
and `rein answer` / `rein watch` show it as status, never as a question.
"""

from __future__ import annotations

import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "plugins", "rein", "lib"))

import ship  # noqa: E402
import ship_answer  # noqa: E402
import ship_decide as sd  # noqa: E402
import ship_state as ss  # noqa: E402
from test_ship import FakeOrca, ShipCase  # noqa: E402

QUEUED = json.dumps({
    "decision": {"decision": "setup", "reason": "could not be invoked: test [not_invocable]"},
    "report": {"results": {"test": {"slot": "test", "outcome": "not_invocable", "exitCode": 75,
                                    "invocable": False, "command": "pnpm test", "executionState": "queue_timeout",
                                    "queueMs": 90000, "runMs": 0}}}})

ONE_TASK = """# Change: demo

- [ ] T001 Add the api endpoint
  - Repo: proxima-api
  - Verification: `pnpm test`
- [ ] T003 Add the api docs
  - Repo: proxima-api
  - Verification: `pnpm test`
"""


def queued_then_green(times=1):
    calls = []

    def run(path, unit_only, timeout=None, tier="", **_kw):
        calls.append((path, tier))
        if tier != "full" and len([c for c in calls if c[1] != "full"]) <= times:
            return 126, QUEUED
        return 0, "ok"
    run.calls = calls
    return run


class SameGateReruns(ShipCase):
    def test_a_queue_timeout_reruns_the_gate_without_a_worker_or_a_question(self):
        self.write_plan(ONE_TASK)
        fake = FakeOrca(self.root)
        fake.on_audit = self.approve_audit()
        gates = queued_then_green()
        self.run_ship(fake, gates)
        titles = [v["title"] for v in fake.tasks.values()]
        self.assertEqual(len([t for t in titles if t.startswith("T001")]), 1, "no second implementer")
        self.assertEqual(len(fake.starts()), 3, "two task workers and the auditor")
        self.assertFalse(any("capacity" in str(g.get("question") or "") for g in fake.gates))
        saved = ss.load(self.state_file)
        self.assertEqual((saved.tasks["T001"].status, saved.tasks["T001"].attempts), ("done", 0))
        self.assertEqual(saved.tasks["T001"].admission_wait, {})
        self.assertIn("waiting for capacity: queue_timeout after 90s in test", self.out)
        self.assertIn("capacity retry 2 of the same gate", self.out)
        task_gates = [c for c in gates.calls if c[1] != "full"]
        self.assertEqual(len(task_gates), 3, "T001 twice (queued, then green) and T003 once")
        log = ship._gate_log.read(ship._gate_log.ship_log_path(self.state_file))
        first, rerun = [e for e in log if e.get("task") == "T001"]
        self.assertEqual(first["admission"], "queue_timeout after 90s in test")
        self.assertIn("inputs unchanged since the capacity wait started", rerun["waitInputs"])
        # T003 shares T001's worktree: it was not dispatched while T001 waited.
        order = [v["title"][:4] for v in fake.tasks.values() if v["title"][:4] in ("T001", "T003")]
        self.assertEqual(order[0], "T001")


class RestoredAfterRestart(unittest.TestCase):
    def driver(self, state):
        drv = ship._Driver.__new__(ship._Driver)
        drv.state, drv.cfg, drv.dry_run = state, sd.ShipConfig(), True
        drv.said = []
        drv.say = drv.said.append
        drv.save = lambda: None
        return drv

    def test_a_lost_admission_gate_is_restored_as_a_wait_not_a_timeout(self):
        st = ss.ShipState(change="c", plan_path="")
        st.tasks["T1"] = ss.TaskState(id="T1", repo="a", deps=[], human_review=False, verification="", type="",
                                      status="gated", dispatch_id="d1", attempts=1,
                                      admission_wait={"attempts": 4, "since": 100.0, "next_at": 0.0, "reason": "q",
                                                      "gate": "admission"})
        st.phase, st.repo_gates, st.repo_waits = "running", {}, {}
        drv = self.driver(st)
        drv.requeue_orphans()
        self.assertEqual(drv.state.pending_gates, [], "never a timeout gate whose retry relaunches a worker")
        t = drv.state.tasks["T1"]
        self.assertEqual((t.status, t.attempts, t.dispatch_id), ("waiting", 1, "d1"))
        self.assertIn("restored its capacity wait", drv.said[0])
        # The wait keeps its history (budget since its start), and only its next run is rescheduled.
        self.assertEqual((t.admission_wait["since"], t.admission_wait["attempts"]), (100.0, 4))

    def test_a_lost_timeout_after_a_capacity_rerun_still_asks_as_a_timeout(self):
        # A re-run that then timed out: its wait was not an owner gate, so the lost gate is a timeout.
        st = ss.ShipState(change="c", plan_path="")
        st.tasks["T1"] = ss.TaskState(id="T1", repo="a", deps=[], human_review=False, verification="", type="",
                                      status="gated", dispatch_id="d1",
                                      admission_wait={"attempts": 2, "since": 100.0, "next_at": 0.0})
        drv = self.driver(st)
        drv.requeue_orphans()
        self.assertEqual([g["kind"] for g in drv.state.pending_gates], ["timeout"])

    def test_a_lost_repo_admission_gate_waits_again(self):
        st = ss.ShipState(change="c", plan_path="", phase="verifying", repo_gates={"a": "admission"},
                          repo_waits={"a": {"attempts": 2, "since": 5.0, "next_at": 9.0}})
        drv = self.driver(st)
        drv.requeue_orphans()
        self.assertEqual(drv.state.repo_gates, {"a": "waiting"})
        self.assertEqual(drv.state.repo_waits["a"]["next_at"], 0.0)

    def test_an_ordinary_lost_gate_still_asks(self):
        st = ss.ShipState(change="c", plan_path="")
        st.tasks["T1"] = ss.TaskState(id="T1", repo="a", deps=[], human_review=False, verification="", type="",
                                      status="gated", dispatch_id="d1")
        drv = self.driver(st)
        drv.requeue_orphans()
        self.assertEqual([g["kind"] for g in drv.state.pending_gates], ["timeout"])


class StopAndStatus(ShipCase):
    def waiting_state(self):
        st = ss.ShipState(change="demo", plan_path="", run_id="run_1")
        st.tasks["T1"] = ss.TaskState(id="T1", repo="a", deps=[], human_review=False, verification="", type="",
                                      status="waiting", dispatch_id="d1",
                                      admission_wait={"attempts": 2, "since": 1000.0, "next_at": 1060.0,
                                                      "reason": "queue_timeout after 90s in test",
                                                      "budget_minutes": 120})
        os.makedirs(os.path.dirname(self.state_file), exist_ok=True)
        ss.save(st, self.state_file)
        return st

    def test_stop_wait_queues_a_control_the_driver_turns_into_the_owner_gate(self):
        self.waiting_state()
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(ship.stop_wait(self.root, "demo", task="T1"), 0)
        self.assertEqual([a["gate"] for a in ss.read_answers(self.root, "demo")], [ss.STOP_WAIT])
        drv = ship._Driver.__new__(ship._Driver)
        drv.state, drv.cfg, drv.root, drv.change = ss.load(self.state_file), sd.ShipConfig(), self.root, "demo"
        drv.dry_run, drv.noted, drv.said = True, set(), []
        drv.say = drv.said.append
        drv.open_pending = lambda: None
        drv.cancel_stale_gates = lambda: None
        drv.execute = lambda a: None
        drv.apply_answers()
        self.assertEqual(drv.state.tasks["T1"].status, "gated")
        self.assertEqual([g["kind"] for g in drv.state.pending_gates], ["admission"])
        self.assertEqual(ss.read_answers(self.root, "demo"), [], "the control is consumed once")

    def test_stop_wait_without_a_run_says_so(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(ship.stop_wait(self.root, "nope"), 1)

    def test_answer_lists_a_wait_as_status_not_a_question(self):
        self.waiting_state()
        with open(self.state_file, encoding="utf-8") as fh:
            lines = ship_answer.wait_lines(json.load(fh), 1030.0)
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("status: task T1 waiting for capacity: queue_timeout after 90s"))
        self.assertIn("retry 3 at", lines[0])
        self.assertIn("budget left 119 min", lines[0])


if __name__ == "__main__":
    unittest.main()
