"""Approved is not integrated: a change's delivery state, in one shared vocabulary.

implemented -> reviewed -> queued -> verifying -> integrated -> published. `verifying` and
`integrated` come from the queue's `status` verb, or (exit 78, no handoff) from the change's
commits being in origin/<integration branch>; never from an approval or a queue entry.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "plugins", "rein", "lib"))

import delivery  # noqa: E402
import ship  # noqa: E402
import ship_decide as sd  # noqa: E402
import ship_state as ss  # noqa: E402

HOOK = """case "$1" in
  eligible) exit 0 ;;
  status) if [ -f "$(dirname "$0")/../.status" ]; then cat "$(dirname "$0")/../.status"; exit 0; fi; exit 78 ;;
  *) exit 64 ;;
esac
"""


class Vocabulary(unittest.TestCase):
    def test_the_least_advanced_repo_is_the_change(self):
        self.assertEqual(delivery.least(["integrated", "queued", "verifying"]), "queued")
        self.assertEqual(delivery.label("queued"), "queued (not integrated yet)")
        self.assertEqual(delivery.label("integrated"), "integrated")

    def test_queue_states_map_without_overclaiming(self):
        self.assertEqual(delivery.from_status({"state": "held", "diagnostic": "develop red"})[0], "queued")
        self.assertIn("develop red", delivery.from_status({"state": "held", "diagnostic": "develop red"})[1])
        self.assertEqual(delivery.from_status({"state": "failed"})[0], "queued")
        self.assertEqual(delivery.from_status({"state": "verifying", "run": "r/1"})[0], "verifying")
        self.assertEqual(delivery.from_status({"state": "integrated"})[0], "integrated")

    def test_a_queue_that_does_not_hold_the_change_says_nothing(self):
        # Canary: a handoff that failed after the request was recorded read "queued" (unknown -> queued).
        for payload in ({"state": "unknown", "diagnostic": "this clone has not handed the change off"},
                        {"state": "parked"}, {}):
            self.assertEqual(delivery.from_status(payload)[0], "", payload)

    def test_decide_says_approved_is_reviewed(self):
        st = ss.ShipState(change="c", plan_path="", phase="auditing")
        st.tasks["T1"] = ss.TaskState(id="T1", repo="a", deps=[], human_review=False, verification="", type="",
                                      status="done")
        st.delivery = "implemented"
        st, _ = sd.decide(st, sd.AuditVerdict("APPROVED", 0, []), sd.ShipConfig())
        self.assertEqual(st.delivery, "reviewed")
        done = ss.ShipState(change="c", plan_path="")
        done.tasks["T1"] = ss.TaskState(id="T1", repo="a", deps=[], human_review=False, verification="", type="",
                                        status="gating", dispatch_id="d")
        done, _ = sd.decide(done, sd.GateVerdict("T1", 0, "", "d"), sd.ShipConfig())
        self.assertEqual(done.delivery, "implemented")


class Repo(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "wt"
        (self.root / "scripts").mkdir(parents=True)
        (self.root / "scripts" / "queue.sh").write_text(HOOK)
        (self.root / "flow.config.json").write_text(json.dumps(
            {"gate": {"certifier": {"command": ["sh", "scripts/queue.sh"], "covers": ["test"]},
                      "integrationBranch": "develop"}}))
        (self.root / ".gitignore").write_text(".status\n")
        self.git("init", "-q")
        self.commit("base")
        self.base = self.git("rev-parse", "HEAD")
        origin = Path(folder.name) / "origin.git"
        self.git("init", "--bare", "-q", str(origin))
        self.git("remote", "add", "origin", str(origin))
        self.git("push", "-q", "origin", "HEAD:refs/heads/develop")
        (self.root / "feature.py").write_text("x = 1\n")
        self.commit("the change")
        self.head = self.git("rev-parse", "HEAD")

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root, text=True).strip()

    def commit(self, message):
        self.git("add", ".")
        self.git("-c", "user.name=T", "-c", "user.email=t@e.x", "-c", "commit.gpgsign=false", "commit", "-qm", message)

    def status(self, payload):
        (self.root / ".status").write_text(json.dumps(payload))

    def test_the_queue_status_says_verifying(self):
        self.status({"change": "c", "state": "verifying", "run": "https://ci/run/7"})
        state, detail = delivery.repo_delivery(str(self.root), self.head, self.base, "c", "queued")
        self.assertEqual(state, "verifying")
        self.assertIn("https://ci/run/7", detail)

    def test_waiting_in_the_queue_is_queued_not_integrated(self):
        self.status({"change": "c", "state": "waiting"})
        self.assertEqual(delivery.repo_delivery(str(self.root), self.head, self.base, "c", "queued")[0], "queued")

    def test_unsupported_status_falls_back_to_ancestry(self):
        state, detail = delivery.repo_delivery(str(self.root), self.head, self.base, "c", "queued")
        self.assertEqual(state, "queued", "not in origin/develop: never integrated")
        self.assertIn("exit 78", detail)
        self.assertIn("is not in origin/develop", detail)
        self.git("push", "-q", "origin", "HEAD:refs/heads/develop")
        state, detail = delivery.repo_delivery(str(self.root), self.head, self.base, "c", "queued")
        self.assertEqual(state, "integrated")
        self.assertIn("ancestry", detail)

    def test_an_unknown_handoff_keeps_the_runs_floor(self):
        self.status({"change": "c", "state": "unknown", "diagnostic": "this clone has not handed the change off"})
        state, detail = delivery.repo_delivery(str(self.root), self.head, self.base, "c", "reviewed")
        self.assertEqual(state, "reviewed", "a handoff the queue never took is not queued")
        self.assertIn("has not handed the change off", detail)
        self.git("push", "-q", "origin", "HEAD:refs/heads/develop")
        self.assertEqual(delivery.repo_delivery(str(self.root), self.head, self.base, "c", "reviewed")[0],
                         "integrated")

    def test_without_a_handoff_only_ancestry_counts(self):
        self.status({"change": "c", "state": "integrated"})  # never asked: no handoff base
        self.assertEqual(delivery.repo_delivery(str(self.root), self.head, "", "c", "reviewed")[0], "reviewed")

    def state_file(self, **kw):
        plan_root = self.root.parent / "plan"
        plan_root.mkdir(exist_ok=True)
        st = ss.ShipState(change="c", plan_path="", phase="done", audit_result="approved", delivery="queued",
                          worktree_paths={"api": str(self.root)}, integration_bases={"api": self.base},
                          delivery_repos={"api": {"state": "queued", "detail": "queued"}}, **kw)
        ss.save(st, ss.state_path(str(plan_root), "c"))
        return plan_root

    def test_status_refreshes_the_saved_state(self):
        plan_root = self.state_file()
        self.status({"change": "c", "state": "integrated", "candidate": "abc"})
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = ship.delivery_status(str(plan_root), "c", driver_alive=lambda c: False)
        self.assertEqual(code, 0)
        self.assertIn("delivery c: integrated", buf.getvalue())
        saved = ss.load(ss.state_path(str(plan_root), "c"))
        self.assertEqual((saved.delivery, saved.delivery_repos["api"]["state"]), ("integrated", "integrated"))

    def test_status_judges_the_recorded_head_not_the_worktree_now(self):
        plan_root = self.state_file(delivery_heads={"api": self.head})
        # After the run, the worktree is reset to something already on develop: never "integrated".
        self.git("reset", "-q", "--hard", self.base)
        buf = io.StringIO()
        with redirect_stdout(buf):
            ship.delivery_status(str(plan_root), "c", driver_alive=lambda c: False)
        self.assertIn("delivery c: queued (not integrated yet)", buf.getvalue())

    def test_a_recorded_head_equal_to_the_base_proves_nothing(self):
        plan_root = self.state_file(delivery_heads={"api": self.base})
        buf = io.StringIO()
        with redirect_stdout(buf):
            ship.delivery_status(str(plan_root), "c", driver_alive=lambda c: False)
        self.assertIn("is the change's base", buf.getvalue())
        self.assertIn("delivery c: queued (not integrated yet)", buf.getvalue())

    def test_a_failed_status_keeps_the_configured_branch(self):
        from unittest import mock
        (self.root / "flow.config.json").write_text(json.dumps(
            {"gate": {"certifier": {"command": ["sh", "scripts/queue.sh"], "covers": ["test"]},
                      "integrationBranch": "main"}}))
        seen = []
        with mock.patch.object(delivery._ready, "status", lambda *a: (None, "", "the status check failed")), \
                mock.patch.object(delivery._ready, "contains", lambda root, head, branch: (seen.append(branch)
                                                                                          or (False, "no"))):
            delivery.repo_delivery(str(self.root), self.head, self.base, "c", "queued")
        self.assertEqual(seen, ["main"])

    def test_status_does_not_write_under_a_live_driver(self):
        plan_root = self.state_file()
        self.status({"change": "c", "state": "verifying"})
        with redirect_stdout(io.StringIO()):
            ship.delivery_status(str(plan_root), "c", driver_alive=lambda c: True)
        self.assertEqual(ss.load(ss.state_path(str(plan_root), "c")).delivery, "queued")

    # -- the change's base is the one the run recorded, not the live base ref -------------------

    def unhanded_state(self, **kw):
        """A finished, approved run with no integration handoff (no integration_bases)."""
        plan_root = self.root.parent / "plan"
        plan_root.mkdir(exist_ok=True)
        st = ss.ShipState(change="c", plan_path="", phase="done", audit_result="approved", delivery="reviewed",
                          worktree_paths={"api": str(self.root)}, delivery_heads={"api": self.head},
                          delivery_repos={"api": {"state": "reviewed", "detail": "approved; no integration handoff"}},
                          **kw)
        ss.save(st, ss.state_path(str(plan_root), "c"))
        return plan_root

    def run_status(self, plan_root):
        buf = io.StringIO()
        with redirect_stdout(buf):
            ship.delivery_status(str(plan_root), "c", driver_alive=lambda c: False)
        return buf.getvalue()

    def test_an_integrated_change_is_integrated_once_the_branch_contains_its_head(self):
        plan_root = self.unhanded_state(change_bases={"api": self.base})
        # The integration branch advanced to the change's head: origin/develop now IS the head.
        self.git("push", "-q", "origin", "HEAD:refs/heads/develop")
        out = self.run_status(plan_root)
        self.assertNotIn("is the change's base", out)
        self.assertIn("delivery c: integrated", out)
        self.assertEqual(ss.load(ss.state_path(str(plan_root), "c")).delivery, "integrated")

    def test_a_head_not_pushed_is_not_integrated(self):
        plan_root = self.unhanded_state(change_bases={"api": self.base})
        out = self.run_status(plan_root)
        self.assertIn("delivery c: reviewed (not integrated yet)", out)
        self.assertIn("is not in origin/develop", out)

    def test_a_head_equal_to_the_recorded_change_base_proves_nothing(self):
        plan_root = self.unhanded_state(change_bases={"api": self.head})
        self.git("push", "-q", "origin", "HEAD:refs/heads/develop")
        out = self.run_status(plan_root)
        self.assertIn("is the change's base", out)
        self.assertNotIn("delivery c: integrated", out)

    def test_an_old_state_falls_back_to_the_earliest_task_gate_base(self):
        (self.root / "second.py").write_text("y = 2\n")
        self.commit("the second task")
        second_head = self.git("rev-parse", "HEAD")
        tasks = {"T2": ss.TaskState("T2", "api", [], False, "", "", gate_base=self.head),  # plan order is not the order
                 "T1": ss.TaskState("T1", "api", [], False, "", "", gate_base=self.base)}
        plan_root = self.unhanded_state(tasks=tasks)
        saved = json.loads(Path(ss.state_path(str(plan_root), "c")).read_text())
        saved.pop("change_bases")  # written before the field existed
        saved["delivery_heads"] = {"api": second_head}
        Path(ss.state_path(str(plan_root), "c")).write_text(json.dumps(saved))
        self.assertEqual(ss.load(ss.state_path(str(plan_root), "c")).change_bases, {})
        self.assertEqual(ship.recorded_change_base(ss.load(ss.state_path(str(plan_root), "c")), "api",
                                                   str(self.root)), self.base)
        self.git("push", "-q", "origin", "HEAD:refs/heads/develop")
        self.assertIn("delivery c: integrated", self.run_status(plan_root))

    def test_an_old_state_with_no_recorded_base_keeps_the_live_base_ref(self):
        plan_root = self.unhanded_state()
        self.git("push", "-q", "origin", "HEAD:refs/heads/develop")
        self.git("fetch", "-q", "origin")
        self.assertIn("is the change's base", self.run_status(plan_root))

    def test_a_mid_run_upgrade_takes_the_oldest_recorded_base(self):
        (self.root / "second.py").write_text("y = 2\n")
        self.commit("the second task")
        second_head = self.git("rev-parse", "HEAD")
        # Upgraded between T1 and T2: change_bases holds T2's launch, T1's gate base is older.
        tasks = {"T1": ss.TaskState("T1", "api", [], False, "", "", gate_base=self.base),
                 "T2": ss.TaskState("T2", "api", [], False, "", "", gate_base=self.head)}
        plan_root = self.unhanded_state(tasks=tasks, change_bases={"api": self.head})
        state = ss.load(ss.state_path(str(plan_root), "c"))
        self.assertEqual(ship.recorded_change_base(state, "api", str(self.root)), self.base)
        state.delivery_heads = {"api": second_head}
        ss.save(state, ss.state_path(str(plan_root), "c"))
        self.git("push", "-q", "origin", "HEAD:refs/heads/develop")
        self.assertIn("delivery c: integrated", self.run_status(plan_root))

    def test_a_head_with_only_merged_commits_is_not_integrated(self):
        # The worker only pulled the integration branch: a merge on the first-parent line, nothing of its own.
        self.git("checkout", "-q", "-b", "side", self.base)
        (self.root / "other.py").write_text("z = 3\n")
        self.commit("someone else's work")
        self.git("checkout", "-q", "--detach", self.base)
        self.git("-c", "user.name=T", "-c", "user.email=t@e.x", "merge", "-q", "--no-ff", "side", "-m", "pull develop")
        merged = self.git("rev-parse", "HEAD")
        self.assertEqual(ship.change_commits(str(self.root), self.base, merged), [])
        self.assertEqual(len(ship.change_commits(str(self.root), self.base, self.head)), 1)
        plan_root = self.unhanded_state(change_bases={"api": self.base})
        state = ss.load(ss.state_path(str(plan_root), "c"))
        state.delivery_heads = {"api": merged}
        ss.save(state, ss.state_path(str(plan_root), "c"))
        self.git("push", "-q", "origin", "HEAD:refs/heads/develop")
        out = self.run_status(plan_root)
        self.assertIn("nothing to prove integrated", out)
        self.assertNotIn("delivery c: integrated", out)

    def test_the_first_launch_in_a_repo_records_the_change_base_once(self):
        class Stub:
            state = ss.ShipState(change="c", plan_path="")
        stub = Stub()
        ship._Driver._record_change_base(stub, "api", "")
        self.assertEqual(stub.state.change_bases, {})
        ship._Driver._record_change_base(stub, "api", self.base)
        ship._Driver._record_change_base(stub, "api", self.head)  # a later task's launch moves nothing
        self.assertEqual(stub.state.change_bases, {"api": self.base})


class FinishAndWatch(unittest.TestCase):
    def test_finish_says_queued_not_integrated(self):
        from unittest import mock
        drv = ship._Driver.__new__(ship._Driver)
        drv.state = ss.ShipState(change="c", plan_path="", phase="done", audit_result="approved",
                                 delivery="reviewed", worktree_paths={"api": "/nonexistent/api"},
                                 integration_bases={"api": "a" * 40})
        drv.change, drv.dry_run, drv.said = "c", True, []
        drv.say = drv.ring = drv.said.append
        drv.restore_launch_profiles = drv.release_leases = lambda: None
        drv.limits = lambda: {}
        drv.client = mock.Mock()
        drv.save = lambda: None
        with mock.patch.object(ship._ready, "enqueue", lambda *a: True):
            self.assertEqual(drv.finish(), 0)
        self.assertEqual(drv.state.delivery, "queued")
        self.assertTrue(any(line.startswith("delivery: queued (not integrated yet)") for line in drv.said))
        self.assertFalse(any("integrated;" in line or line.endswith("integrated") for line in drv.said))

    def test_watch_shows_delivery_on_finished(self):
        import ship_watch
        with tempfile.TemporaryDirectory() as root:
            ss.save(ss.ShipState(change="c", plan_path="", phase="done", audit_result="approved", delivery="queued"),
                    ss.state_path(root, "c"))
            buf = io.StringIO()
            with redirect_stdout(buf):
                ship_watch.run_watch(root, "c", client=None, once=True)
            self.assertIn("FINISHED c: audit approved; delivery queued (not integrated yet)", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
