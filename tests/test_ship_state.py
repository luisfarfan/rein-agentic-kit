"""`ship_state`: the resumable record of one `rein ship` run."""

from __future__ import annotations

import _state  # noqa: F401  (isolates the drivers' state home)
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "plugins", "rein", "lib",
))

import ship_state  # noqa: E402
from ship_state import ShipState, TaskState  # noqa: E402


def _task(id, checked=False, repo="", deps=None, **kw):
    t = {
        "id": id, "title": id, "checked": checked, "type": "feature",
        "dependsOn": deps or [], "humanReview": False, "verification": "make test",
        "area": "", "acceptance": [], "repo": repo,
    }
    t.update(kw)
    return t


def _plan(*tasks, path="/r/plans/c1/tasks.md", change="c1"):
    return {"change": change, "path": path, "tasks": list(tasks)}


class FromPlanTests(unittest.TestCase):
    def test_from_plan_marks_checked_done(self):
        st = ship_state.from_plan(_plan(_task("T001", True), _task("T002", deps=["T001"])), "api")
        self.assertEqual(st.change, "c1")
        self.assertEqual(st.plan_path, "/r/plans/c1/tasks.md")
        self.assertEqual(st.tasks["T001"].status, "done")
        self.assertEqual(st.tasks["T002"].status, "pending")
        self.assertEqual(st.tasks["T002"].deps, ["T001"])
        self.assertEqual(st.phase, "running")

    def test_default_repo_applies_when_blank(self):
        st = ship_state.from_plan(_plan(_task("T001"), _task("T002", repo="web")), "api")
        self.assertEqual(st.tasks["T001"].repo, "api")
        self.assertEqual(st.tasks["T002"].repo, "web")

    def test_mutable_defaults_are_not_shared(self):
        a = ShipState(change="a", plan_path="p")
        b = ShipState(change="b", plan_path="p")
        a.tasks["x"] = TaskState("x", "r", [], False, "", "feature")
        a.implementer_agents.append("codex")
        self.assertEqual(b.tasks, {})
        self.assertEqual(b.implementer_agents, [])


class ReconcileTests(unittest.TestCase):
    def test_reconcile_adds_new_and_skips_checked(self):
        st = ship_state.from_plan(_plan(_task("T001")), "api")
        st.tasks["T001"].status = "running"
        st.tasks["T001"].dispatch_id = "d1"
        plan = _plan(_task("T001"), _task("T002", True), _task("T003", deps=["T001"]))
        out = ship_state.reconcile(st, plan, "api")
        self.assertEqual(out.tasks["T001"].status, "running")
        self.assertEqual(out.tasks["T001"].dispatch_id, "d1")
        self.assertEqual(out.tasks["T002"].status, "done")
        self.assertEqual(out.tasks["T003"].status, "pending")
        self.assertEqual(out.tasks["T003"].deps, ["T001"])

    def test_reconcile_keeps_removed_tasks_and_refreshes_pending_fields(self):
        st = ship_state.from_plan(_plan(_task("T001"), _task("T002")), "api")
        st.tasks["T001"].status = "done"
        plan = _plan(_task("T002", verification="new cmd", deps=["T009"]))
        out = ship_state.reconcile(st, plan, "api")
        self.assertIn("T001", out.tasks)
        self.assertEqual(out.tasks["T002"].verification, "new cmd")
        self.assertEqual(out.tasks["T002"].deps, ["T009"])

    def test_reconcile_ticked_task_becomes_done(self):
        st = ship_state.from_plan(_plan(_task("T001")), "api")
        st.tasks["T001"].status = "gated"
        out = ship_state.reconcile(st, _plan(_task("T001", True)), "api")
        self.assertEqual(out.tasks["T001"].status, "done")


class PersistenceTests(unittest.TestCase):
    def test_save_load_round_trip(self):
        st = ship_state.from_plan(_plan(_task("T001", True), _task("T002", deps=["T001"])), "api")
        st.run_id = "run_1"
        st.worktrees["api"] = "wt-id"
        st.worktree_paths["api"] = "/wt/api"
        st.gates["T002"] = "gate_1"
        st.phase = "auditing"
        st.audit_rounds = 1
        st.audit_dispatch = "ctx_9"
        st.implementer_agents = ["codex", "claude"]
        st.tasks["T002"].started_at = 12.5
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, ".rein", "ship-state.json")
            ship_state.save(st, path)
            self.assertTrue(os.path.isfile(path))
            self.assertEqual(os.listdir(os.path.dirname(path)), ["ship-state.json"])
            self.assertEqual(ship_state.load(path), st)

    def test_audit_supervision_fields_round_trip_and_old_files_load(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "s.json")
            state = ShipState(change="c", plan_path="p", audit_started_at=12.5, audit_token="audit-x",
                              audit_result="skipped",
                              pending_gates=[{"task_id": None, "kind": "audit_timeout", "question": "q", "options": []}])
            ship_state.save(state, path)
            loaded = ship_state.load(path)
            self.assertEqual((loaded.audit_started_at, loaded.audit_token, loaded.audit_result),
                             (12.5, "audit-x", "skipped"))
            self.assertEqual(loaded.pending_gates[0]["kind"], "audit_timeout")
            self.assertEqual(ShipState(change="c", plan_path="p").pending_gates, [])

    def test_load_missing_returns_none(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(ship_state.load(os.path.join(d, "nope.json")))

    def test_load_corrupt_raises_and_leaves_the_file_alone(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "s.json")
            with open(p, "w") as fh:
                fh.write("{broken")
            for _ in range(2):  # reading twice changes nothing either
                with self.assertRaises(ship_state.ShipStateCorrupt) as cm:
                    ship_state.load(p)
                self.assertIn(p, str(cm.exception))
                self.assertEqual(os.listdir(d), ["s.json"])
                with open(p, "rb") as fh:
                    self.assertEqual(fh.read(), b"{broken")

    def test_quarantine_is_the_explicit_repair(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "s.json")
            with open(p, "w") as fh:
                fh.write("{broken")
            moved = ship_state.quarantine(p)
            self.assertFalse(os.path.exists(p))
            self.assertTrue(os.path.basename(moved).startswith("s.json.corrupt-"))
            with open(moved) as fh:
                self.assertEqual(fh.read(), "{broken")
            self.assertIsNone(ship_state.load(p))
            self.assertEqual(ship_state.quarantine(p), p)  # nothing to move: reports the path, raises nothing

    def test_load_wrong_shape_is_corrupt(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "s.json")
            with open(p, "w") as fh:
                fh.write("[1, 2]")
            with self.assertRaises(ship_state.ShipStateCorrupt):
                ship_state.load(p)

    def test_state_path_is_per_change(self):
        self.assertEqual(ship_state.state_path("/r", "add-cart"), os.path.join(_state.ship("/r"), "add-cart.json"))
        self.assertNotEqual(ship_state.state_path("/r", "a"), ship_state.state_path("/r", "b"))

    def test_state_path_cannot_escape_the_ship_directory(self):
        for change in ("../x", "a/b", "..", "", "."):
            path = ship_state.state_path("/r", change)
            self.assertEqual(os.path.dirname(path), _state.ship("/r"), change)

    def test_from_plan_prefers_the_requested_change_name(self):
        plan = _plan(_task("T001"), change="")
        self.assertEqual(ship_state.from_plan(plan, "api", "demo").change, "demo")
        self.assertEqual(ship_state.from_plan(_plan(_task("T001")), "api").change, "c1")

    def test_dispatch_bookkeeping_quota_and_pause_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "s.json")
            state = ShipState(change="c", plan_path="p", paused=True,
                              quota_before={"claude": {"session": 1.0, "weekly": None}})
            state.tasks["T1"] = TaskState("T1", "r", [], False, "", "feature", dispatches=3, orca_deps=["task_a"])
            ship_state.save(state, path)
            loaded = ship_state.load(path)
            self.assertEqual(loaded, state)
            self.assertEqual((loaded.tasks["T1"].dispatches, loaded.tasks["T1"].orca_deps), (3, ["task_a"]))
            self.assertEqual(ShipState(change="c", plan_path="p").quota_before, {})
            self.assertFalse(ShipState(change="c", plan_path="p").paused)

    def test_audit_root_round_trips(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "s.json")
            ship_state.save(ShipState(change="c", plan_path="p", audit_root="/wt/api"), path)
            self.assertEqual(ship_state.load(path).audit_root, "/wt/api")


if __name__ == "__main__":
    unittest.main()
