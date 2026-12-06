"""A task's affected tests are selected from its own launch, not from the change's base.

Tasks of one repo share one worktree in sequence: computed from the change's base, task N
re-selected every earlier task's files and crossed the affected thresholds far more often.
The guard and the repo gate keep the change's base: whole-change validation stays there.
"""

from __future__ import annotations

import _state  # noqa: F401  (isolates the drivers' state home)
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "plugins", "rein", "lib"))

import ship  # noqa: E402
import ship_decide as sd  # noqa: E402
import ship_state as ss  # noqa: E402


def git(path, *args):
    return subprocess.run(["git", "-C", path, *args], capture_output=True, text=True, check=True).stdout.strip()


class IncrementalBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.wt = os.path.join(self.tmp.name, "wt")
        os.makedirs(self.wt)
        git(self.wt, "init", "-q", "-b", "main")
        git(self.wt, "config", "user.email", "t@example.com")
        git(self.wt, "config", "user.name", "t")
        self.commit("a.py", "first task")
        self.first = git(self.wt, "rev-parse", "HEAD")
        self.commit("b.py", "second task")

    def commit(self, name, msg):
        with open(os.path.join(self.wt, name), "w", encoding="utf-8") as fh:
            fh.write(msg + "\n")
        git(self.wt, "add", name)
        git(self.wt, "commit", "-q", "-m", msg)

    def driver(self, task):
        drv = ship._Driver.__new__(ship._Driver)
        drv.state = ss.ShipState(change="c", plan_path="")
        drv.state.tasks[task.id] = task
        drv.state.worktree_paths = {"api": self.wt}
        drv.ctx = {"repos": {"api": {"worktreeBaseRef": "origin/develop"}}}
        drv.cfg = sd.ShipConfig()
        drv.say = lambda *a, **k: None
        return drv

    def task(self, **kw):
        return ss.TaskState(id="T2", repo="api", deps=[], human_review=False, verification="", type="implementation",
                            status="gating", dispatch_id="d1", **kw)

    def test_the_task_launch_head_is_the_base_when_it_is_an_ancestor(self):
        drv = self.driver(self.task(gate_base=self.first))
        base, why = drv.affected_base(drv.state.tasks["T2"])
        self.assertEqual(base, self.first)
        self.assertIn("first launched", why)
        # The guard and the whole-change gates keep the change's base.
        self.assertEqual(drv.change_base(drv.state.tasks["T2"]), "origin/develop")

    def test_a_rewritten_history_falls_back_to_the_change_base(self):
        git(self.wt, "checkout", "-q", "--orphan", "other")
        self.commit("c.py", "unrelated")
        drv = self.driver(self.task(gate_base=self.first))
        base, why = drv.affected_base(drv.state.tasks["T2"])
        self.assertEqual(base, "origin/develop")
        self.assertIn("not an ancestor", why)

    def test_no_recorded_head_falls_back_to_the_change_base(self):
        drv = self.driver(self.task())
        base, why = drv.affected_base(drv.state.tasks["T2"])
        self.assertEqual(base, "origin/develop")
        self.assertIn("no launch head", why)

    def test_an_audit_fix_task_keeps_its_round_start(self):
        fix = ss.TaskState(id="AUDIT1-api", repo="api", deps=[], human_review=False, verification="",
                           type="implementation", gate_base=self.first)
        drv = self.driver(fix)
        drv.state.fix_round_base = {"api": "abc123"}
        self.assertEqual(drv.affected_base(fix)[0], "abc123")
        self.assertEqual(drv.change_base(fix), "abc123")

    def test_the_gate_runs_on_the_task_base_and_logs_why(self):
        seen = {}

        def runner(path, timeout=900.0, **kw):
            seen.update(kw)
            return 0, "{}"
        drv = self.driver(self.task(gate_base=self.first))
        drv.gate_runner = runner
        log = os.path.join(self.tmp.name, "c.gates.jsonl")
        drv.gate_log_path = lambda: log
        drv.root_protected = lambda: []
        drv.worktree_env = lambda repo, path: {}
        drv.run_gate(sd.RunGate("T2"))
        self.assertEqual((seen["tier"], seen["base"]), ("task", self.first))
        [entry] = ship._gate_log.read(log)
        self.assertEqual(entry["base"], self.first)
        self.assertIn("first launched", entry["baseReason"])

    def test_a_retry_keeps_the_first_launch_as_the_base(self):
        st = ss.ShipState(change="c", plan_path="")
        st.tasks["T2"] = self.task(gate_base=self.first, launch_head="later")
        st.tasks["T2"].status, st.tasks["T2"].dispatch_id = "running", "d1"
        st, _ = sd.decide(st, sd.WorkerDone("d1", "failed"), sd.ShipConfig())
        st, _ = sd.decide(st, sd.Tick(1.0, {"claude": {"session": 1.0, "weekly": 1.0}}), sd.ShipConfig())
        t = st.tasks["T2"]
        self.assertEqual((t.status, t.launch_head, t.gate_base), ("running", "", self.first))

    def test_the_first_look_at_a_repo_records_the_change_base_once(self):
        drv = self.driver(self.task())
        drv.state.tasks["T2"].status = "running"
        drv.save = lambda: None
        drv.feed = lambda event: None

        class Client:
            def worker_show(self, dispatch_id):
                raise ship.OrcaError("unavailable", "not reachable")

            def terminal_read(self, *a, **k):
                raise ship.OrcaError("unavailable", "not reachable")
        drv.client = Client()
        head = git(self.wt, "rev-parse", "HEAD")
        drv.probe_activity()
        self.assertEqual(drv.state.change_bases, {"api": head})
        drv.state.tasks["T3"] = ss.TaskState(id="T3", repo="api", deps=[], human_review=False, verification="",
                                             type="implementation", status="running", dispatch_id="d2")
        self.commit("c.py", "third task")
        drv.probe_activity()
        self.assertEqual(drv.state.change_bases, {"api": head}, "a later task's launch moves nothing")


if __name__ == "__main__":
    unittest.main()
