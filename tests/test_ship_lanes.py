"""Lanes: independent tasks of one repo run at once in their own worktrees (ship.lanesPerRepo > 1).

The decision rules are pure (ship_decide); the merge back into the repo's trunk is deterministic git
(lanes.py), exercised here on real repositories; the driver glue is checked with a fake Orca.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "plugins", "rein", "lib"))

import lanes  # noqa: E402
import plan as _plan  # noqa: E402
import ship  # noqa: E402
import ship_decide as sd  # noqa: E402
import ship_state as ss  # noqa: E402
from ship_state import ShipState, TaskState  # noqa: E402

NOW = 1_000_000.0
OK = {"claude": {"session": 10.0, "weekly": 10.0}}
LANES = sd.ShipConfig(lanes_per_repo=3)


def task(tid, repo="a", deps=(), status="pending", paths=("src/%s/**",), **kw):
    kw.setdefault("human_review", False)
    kw.setdefault("verification", "make test")
    kw.setdefault("type", "implementation")
    return TaskState(id=tid, repo=repo, deps=list(deps), status=status,
                     paths=[p % tid if "%s" in p else p for p in paths], **kw)


def ship_of(*tasks, **kw):
    state = ShipState(change="c", plan_path="p.md", **kw)
    for t in tasks:
        state.tasks[t.id] = t
    return state


def tick(state, cfg=LANES, limits=OK):
    return sd.decide(state, sd.Tick(now=NOW, limits=limits), cfg)


def dispatched(actions):
    return [(a.task_id, a.lane) for a in actions if isinstance(a, sd.Dispatch)]


class PathsOverlap(unittest.TestCase):
    def test_disjoint_folders_and_files(self):
        self.assertFalse(sd.paths_overlap(["src/a/**"], ["src/b/**"]))
        self.assertFalse(sd.paths_overlap(["src/a.py"], ["src/ab.py"]))
        self.assertFalse(sd.paths_overlap(["src/a/**", "tests/a/**"], ["src/b/**", "tests/b/**"]))

    def test_nested_or_wild_globs_overlap(self):
        self.assertTrue(sd.paths_overlap(["src/**"], ["src/a/x.py"]))
        self.assertTrue(sd.paths_overlap(["src/*/models.py"], ["src/b/x.py"]))
        self.assertTrue(sd.paths_overlap(["**/*.py"], ["docs/x.md"]))
        self.assertTrue(sd.paths_overlap(["src/a/x.py"], ["src/a/x.py"]))

    def test_an_empty_declaration_overlaps_everything(self):
        self.assertTrue(sd.paths_overlap([], ["src/a/**"]))


class Config(unittest.TestCase):
    def test_default_is_one_worktree_per_repo(self):
        self.assertEqual(sd.ShipConfig.from_flow_config({}).lanes_per_repo, 1)

    def test_valid_and_invalid_values(self):
        self.assertEqual(sd.ShipConfig.from_flow_config({"ship": {"lanesPerRepo": 3}}).lanes_per_repo, 3)
        for bad in (0, -1, 2.5, True, "3", sd.MAX_LANES + 1):
            self.assertEqual(sd.ShipConfig.from_flow_config({"ship": {"lanesPerRepo": bad}}).lanes_per_repo, 1, bad)


class PlanPaths(unittest.TestCase):
    def test_paths_field_keeps_globs(self):
        parsed = _plan.parse_tasks_md("- [ ] T001 a\n  - Paths: `src/a/**`, tests/a/**\n")
        state = ss.from_plan({"tasks": parsed}, "api")
        self.assertEqual(state.tasks["T001"].paths, ["src/a/**", "tests/a/**"])

    def test_an_old_saved_state_loads_without_lane_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "s.json")
            with open(path, "w") as fh:
                json.dump({"change": "c", "plan_path": "p", "tasks": {"T1": {
                    "id": "T1", "repo": "a", "deps": [], "human_review": False, "verification": "",
                    "type": "implementation", "status": "running"}}}, fh)
            state = ss.load(path)
        self.assertEqual((state.tasks["T1"].lane, state.tasks["T1"].paths, state.lanes), ("", [], {}))


class Placement(unittest.TestCase):
    def test_one_lane_keeps_one_task_per_repo(self):
        state = ship_of(task("1"), task("2"), task("3", "b"))
        _, actions = tick(state, sd.ShipConfig())
        self.assertEqual(dispatched(actions), [("1", ""), ("3", "")])

    def test_independent_tasks_of_one_repo_start_together(self):
        state = ship_of(task("1"), task("2"), task("3"))
        new, actions = tick(state)
        self.assertEqual(dispatched(actions), [("1", ""), ("2", "L1"), ("3", "L2")])
        self.assertEqual(actions[1].worktree, "new-lane")
        self.assertEqual((new.tasks["2"].lane, new.tasks["2"].status), ("L1", "running"))

    def test_lanes_per_repo_bounds_the_worktrees(self):
        state = ship_of(task("1"), task("2"), task("3"), task("4"))
        _, actions = tick(state, sd.ShipConfig(lanes_per_repo=2))
        self.assertEqual(dispatched(actions), [("1", ""), ("2", "L1")])

    def test_max_concurrent_workers_still_bounds_everything(self):
        state = ship_of(task("1"), task("2"), task("3"))
        _, actions = tick(state, sd.ShipConfig(lanes_per_repo=3, max_concurrent_workers=2))
        self.assertEqual(len(dispatched(actions)), 2)

    def test_unknown_quota_never_authorizes_a_burst(self):
        state = ship_of(task("1"), task("2"))
        _, actions = tick(state, limits={})
        self.assertEqual(len(dispatched(actions)), 1)

    def test_overlapping_or_undeclared_paths_wait(self):
        for second in (task("2", paths=("src/1/x.py",)), task("2", paths=())):
            state = ship_of(task("1"), second)
            _, actions = tick(state)
            self.assertEqual(dispatched(actions), [("1", "")], second.paths)

    def test_tasks_that_need_the_whole_change_never_share_their_repo(self):
        for kw in ({"type": "verification"}, {"human_review": True}, {"gate_config": True}, {"serial": True}):
            state = ship_of(task("1"), task("2", **kw))
            _, actions = tick(state)
            self.assertEqual(dispatched(actions), [("1", "")], kw)
        state = ship_of(task("AUDIT1-a"), task("2"))
        _, actions = tick(state)
        self.assertEqual(dispatched(actions), [("AUDIT1-a", "")])

    def test_a_task_waiting_for_capacity_does_not_block_independent_work(self):
        # Before lanes a gate waiting for execution capacity held its whole repo.
        state = ship_of(task("1", status=sd.WAITING), task("2"))
        _, actions = tick(state)
        self.assertEqual(dispatched(actions), [("2", "L1")])
        _, actions = tick(ship_of(task("1", status=sd.WAITING), task("2")), sd.ShipConfig())
        self.assertEqual(dispatched(actions), [])

    def test_a_dependency_must_be_merged_not_only_green(self):
        state = ship_of(task("1", status=sd.LANDING, lane="L1"), task("2", deps=["1"]),
                        task("3", status="running", dispatch_id="d3", started_at=NOW, launched_at=NOW))
        _, actions = tick(state)
        self.assertNotIn("2", [t for t, _l in dispatched(actions)])

    def test_a_free_known_lane_is_reused(self):
        state = ship_of(task("1", status="running", dispatch_id="d1", started_at=NOW, launched_at=NOW),
                        task("2"), lanes={"a": {"L1": {"id": "r::/w/l1", "path": "/w/l1", "task": "9"}}})
        _, actions = tick(state)
        self.assertEqual(dispatched(actions), [("2", "L1")])
        self.assertEqual(actions[0].worktree, "id:r::/w/l1")

    def test_a_retry_continues_in_its_own_lane(self):
        state = ship_of(task("1", status="running", dispatch_id="d1", started_at=NOW, launched_at=NOW),
                        task("2", lane="L2", attempts=1),
                        lanes={"a": {"L2": {"id": "r::/w/l2", "path": "/w/l2", "task": "2"}}})
        _, actions = tick(state)
        self.assertEqual(dispatched(actions), [("2", "L2")])


class Landing(unittest.TestCase):
    def green(self, state, tid, dispatch_id):
        return sd.decide(state, sd.GateVerdict(tid, 0, "", dispatch_id), LANES)

    def test_a_green_lane_task_waits_to_be_merged_and_is_not_done(self):
        state = ship_of(task("1", status="running", dispatch_id="d1", started_at=NOW),
                        task("2", status="gating", lane="L1", dispatch_id="d2"))
        new, actions = self.green(state, "2", "d2")
        self.assertEqual(new.tasks["2"].status, sd.LANDING)
        self.assertEqual(actions, [sd.Release("d2")])  # no CloseTask, and no merge while the trunk works

    def test_it_is_merged_as_soon_as_the_trunk_is_quiet(self):
        state = ship_of(task("1", status="done"), task("2", status="gating", lane="L1", dispatch_id="d2"),
                        task("3", status="running", lane="L2", dispatch_id="d3", started_at=NOW))
        new, actions = self.green(state, "2", "d2")
        self.assertEqual(actions, [sd.Release("d2"), sd.Land("2")])

    def test_merged_closes_the_task_and_frees_its_dependents(self):
        state = ship_of(task("1", status=sd.LANDING, lane="L1"), task("2", deps=["1"], paths=("src/1/**",)))
        new, actions = sd.decide(state, sd.Landed("1", "merged", "", "refs/rein/lanes/c/1/abc"), LANES)
        self.assertEqual(new.tasks["1"].status, "done")
        self.assertIn(sd.CloseTask("1"), actions)
        _, actions = tick(new)
        self.assertEqual(dispatched(actions), [("2", "")])

    def test_everything_merged_starts_the_whole_change_gate(self):
        state = ship_of(task("1", status="done"), task("2", status=sd.LANDING, lane="L1"),
                        worktrees={"a": "r::/w/trunk"})
        new, actions = sd.decide(state, sd.Landed("2", "merged"), LANES)
        self.assertEqual(new.phase, "verifying")
        self.assertIn(sd.RunRepoGate("a"), actions)

    def test_an_overlap_reruns_the_task_alone_on_the_trunk_without_spending_a_retry(self):
        state = ship_of(task("1", status=sd.LANDING, lane="L1", lane_base="b0", gate_base="b0"),
                        task("2", status="running", lane="L2", dispatch_id="d2", started_at=NOW))
        new, _ = sd.decide(state, sd.Landed("1", "overlap", "src/x.py", "refs/rein/lanes/c/1/abc"), LANES)
        t = new.tasks["1"]
        self.assertEqual((t.status, t.serial, t.lane, t.attempts, t.lane_base, t.gate_base),
                         ("pending", True, "", 0, "", ""))
        self.assertIn("refs/rein/lanes/c/1/abc", t.last_failure)
        _, actions = tick(new)
        self.assertEqual(dispatched(actions), [])  # not while anything else of its repo is in flight
        new.tasks["2"].status = "done"
        _, actions = tick(new)
        self.assertEqual(dispatched(actions), [("1", "")])

    def test_uncommitted_work_is_a_red_retried_in_its_lane(self):
        state = ship_of(task("1", status=sd.LANDING, lane="L1"),
                        lanes={"a": {"L1": {"id": "r::/w/l1", "path": "/w/l1", "task": "1"}}})
        new, _ = sd.decide(state, sd.Landed("1", "uncommitted", "the lane has uncommitted changes to x"), LANES)
        self.assertEqual((new.tasks["1"].status, new.tasks["1"].attempts, new.tasks["1"].lane), ("pending", 1, "L1"))
        self.assertIn("Commit all of your work", new.tasks["1"].last_failure)
        _, actions = tick(new)
        self.assertEqual(dispatched(actions), [("1", "L1")])

    def test_blocked_asks_the_owner_and_retry_tries_again(self):
        state = ship_of(task("1", status=sd.LANDING, lane="L1"))
        new, actions = sd.decide(state, sd.Landed("1", "blocked", "trunk dirty", "r"), LANES)
        self.assertEqual(new.pending_gates[-1]["kind"], "landing")
        _, again = tick(new)
        self.assertNotIn(sd.Land("1"), again)  # not retried behind the owner's back
        new.gates["g1"] = dict(new.pending_gates.pop())
        retried, actions = sd.decide(new, sd.GateResolved("g1", "retry"), LANES)
        self.assertIn(sd.Land("1"), actions)
        new.gates["g1"] = {"kind": "landing", "task_id": "1"}
        new.tasks["1"].landing = {"blocked": "x"}
        skipped, _ = sd.decide(new, sd.GateResolved("g1", "skip"), LANES)
        self.assertEqual(skipped.tasks["1"].status, "failed")

    def test_a_pending_landing_keeps_the_run_from_ending(self):
        state = ship_of(task("1", status="failed"), task("2", status=sd.LANDING, lane="L1",
                                                         landing={"blocked": "x"}))
        state.gates["g"] = {"kind": "landing", "task_id": "2"}
        new, actions = tick(state)
        self.assertNotEqual(new.phase, "done")


class AuditFindings(unittest.TestCase):
    """The independent audit's findings on the first lanes version, held."""

    def test_a_trunk_task_held_by_a_question_keeps_merges_out_of_the_trunk(self):
        # A gate that timed out may still run in the trunk while its owner question is open.
        state = ship_of(task("1", status="gated", dispatch_id="d1"), task("2", status=sd.LANDING, lane="L1"))
        _, actions = tick(state)
        self.assertNotIn(sd.Land("2"), actions)
        self.assertFalse(sd.trunk_quiet(state, "a"))

    def test_a_red_trunk_attempt_is_retried_on_the_trunk_before_anything_else_starts(self):
        state = ship_of(task("0"), task("1", attempts=1, gate_base="b1", dispatch_id="d1", trunk_attempt=True),
                        task("2", status=sd.LANDING, lane="L1"))
        _, actions = tick(state)
        self.assertEqual(dispatched(actions), [("1", "")])
        self.assertNotIn(sd.Land("2"), actions)  # no merge under a retry that continues there

    def test_a_red_trunk_retry_waits_for_overlapping_work_in_flight(self):
        state = ship_of(task("1", attempts=1, gate_base="b1", trunk_attempt=True, paths=("src/x/**",)),
                        task("2", status="running", lane="L1", dispatch_id="d2", started_at=NOW, paths=("src/x/y.py",)))
        _, actions = tick(state)
        self.assertEqual(dispatched(actions), [])

    def test_a_task_redone_on_the_trunk_and_a_lane_retry_never_wait_for_each_other(self):
        # Re-audit N1: the redo had a red attempt in its lane, which put nothing in the trunk.
        lanes = {"a": {"L1": {"id": "r::/w/l1", "path": "/w/l1", "task": "2"}}}
        state = ship_of(task("S", serial=True, attempts=1, gate_base="g", dispatch_id="d0"),
                        task("2", lane="L1", attempts=1, gate_base="g2"), lanes=lanes)
        new, actions = tick(state)
        self.assertEqual(dispatched(actions), [("2", "L1")])
        new.tasks["2"].status = "done"
        _, actions = tick(new)
        self.assertEqual(dispatched(actions), [("S", "")])

    def test_a_trunk_retry_and_a_lane_retry_both_go_on(self):
        lanes = {"a": {"L1": {"id": "r::/w/l1", "path": "/w/l1", "task": "2"}}}
        state = ship_of(task("1", attempts=1, gate_base="g", trunk_attempt=True),
                        task("2", lane="L1", attempts=1), lanes=lanes)
        _, actions = tick(state)
        self.assertEqual(sorted(dispatched(actions)), [("1", ""), ("2", "L1")])

    def test_paths_with_braces_case_or_parent_segments_are_not_taken_as_disjoint(self):
        self.assertTrue(sd.paths_overlap(ss.parse_paths("src/{a,b}/**"), ["src/b/**"]))
        self.assertEqual(ss.parse_paths("src/{a,b}/**, tests/x.py"), ["src/{a,b}/**", "tests/x.py"])
        self.assertTrue(sd.paths_overlap(["Src/A.py"], ["src/a.py"]))
        self.assertTrue(sd.paths_overlap(["../other/x.py"], ["src/a.py"]))
        self.assertFalse(sd.paths_overlap(["./src/a/**"], ["src/b/**"]))
        self.assertTrue(sd.paths_overlap(["src/a/../b/x.py"], ["src/b/**"]))
        self.assertFalse(sd.paths_overlap(["src/a/../c/x.py"], ["src/b/**"]))

    def test_lowering_lanes_per_repo_keeps_a_retry_in_its_lane(self):
        state = ship_of(task("2", lane="L1", attempts=1),
                        lanes={"a": {"L1": {"id": "r::/w/l1", "path": "/w/l1", "task": "2"}}})
        _, actions = tick(state, sd.ShipConfig())
        self.assertEqual(dispatched(actions), [("2", "L1")])

    def test_skipping_the_repo_gate_records_the_deferred_checks_as_not_run(self):
        state = ship_of(task("1", status="done", deferred=["make test"]), phase="verifying",
                        repo_gates={"a": "setup"})
        state.gates["g1"] = {"kind": "repo_gate", "repo": "a", "task_id": None, "options": ["retry", "skip"]}
        new, _ = sd.decide(state, sd.GateResolved("g1", "skip"), LANES)
        self.assertEqual(new.deferred_unrun, {"a": ["make test"]})
        self.assertIn("NOT run", sd._unrun_note(state, "a"))


def git(path, *args):
    return subprocess.run(["git", "-C", path, *args], capture_output=True, text=True, check=True).stdout.strip()


class GitBase(unittest.TestCase):
    """A trunk and one lane worktree of one real repository."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.trunk = os.path.join(self.tmp.name, "trunk")
        os.makedirs(self.trunk)
        git(self.trunk, "init", "-q", "-b", "main")
        git(self.trunk, "config", "user.email", "t@example.com")
        git(self.trunk, "config", "user.name", "t")
        self.commit(self.trunk, "README.md", "base")
        self.base = git(self.trunk, "rev-parse", "HEAD")
        self.lane = os.path.join(self.tmp.name, "lane")
        git(self.trunk, "worktree", "add", "-q", "-b", "lane-1", self.lane, self.base)

    def commit(self, path, name, text, msg=None):
        full = os.path.join(path, name)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
        git(path, "add", name)
        git(path, "commit", "-q", "-m", msg or "feat: %s" % name)
        return git(path, "rev-parse", "HEAD")

    def land(self, journal=None, record=None):
        return lanes.land(self.trunk, self.lane, self.base, "chg", "T2", journal or {}, record)


class GitLanes(GitBase):
    """lanes.land and lanes.reuse_plan."""

    def test_a_quiet_trunk_fast_forwards_and_keeps_a_ref(self):
        lane_head = self.commit(self.lane, "src/b/x.py", "b")
        outcome, detail, ref = self.land()
        self.assertEqual((outcome, detail), ("merged", "fast-forward"))
        self.assertEqual(git(self.trunk, "rev-parse", "HEAD"), lane_head)
        self.assertEqual(git(self.trunk, "rev-parse", ref), lane_head)

    def test_a_moved_trunk_gets_a_merge_commit_when_the_files_are_disjoint(self):
        self.commit(self.trunk, "src/a/x.py", "a")
        lane_head = self.commit(self.lane, "src/b/x.py", "b")
        outcome, detail, _ = self.land()
        self.assertEqual((outcome, detail), ("merged", "merge commit"))
        self.assertEqual(git(self.trunk, "merge-base", "--is-ancestor", lane_head, "HEAD"), "")
        self.assertTrue(os.path.exists(os.path.join(self.trunk, "src/a/x.py")))
        self.assertTrue(os.path.exists(os.path.join(self.trunk, "src/b/x.py")))

    def test_landing_twice_is_harmless(self):
        self.commit(self.trunk, "src/a/x.py", "a")
        self.commit(self.lane, "src/b/x.py", "b")
        self.assertEqual(self.land()[0], "merged")
        head = git(self.trunk, "rev-parse", "HEAD")
        self.assertEqual(self.land()[:2], ("merged", "already in the trunk's history"))
        self.assertEqual(git(self.trunk, "rev-parse", "HEAD"), head)

    def test_the_same_file_changed_on_both_sides_is_never_merged(self):
        before = self.commit(self.trunk, "src/shared.py", "a")
        self.commit(self.lane, "src/shared.py", "b")
        outcome, detail, ref = self.land()
        self.assertEqual(outcome, "overlap")
        self.assertIn("src/shared.py", detail)
        self.assertEqual(git(self.trunk, "rev-parse", "HEAD"), before)
        self.assertTrue(ref)

    def test_what_the_gate_left_in_the_lane_is_not_merged_and_does_not_block(self):
        lane_head = self.commit(self.lane, "src/b/x.py", "b")
        with open(os.path.join(self.lane, "src/b/x.py"), "a") as fh:
            fh.write("rewritten by a generator the gate ran\n")
        outcome, _detail, _ref = self.land()
        self.assertEqual(outcome, "merged")
        self.assertEqual(git(self.trunk, "rev-parse", "HEAD"), lane_head)

    def test_a_gate_refuses_work_that_is_not_committed(self):
        self.assertEqual(ship.uncommitted_work(self.lane), (0, ""))
        with open(os.path.join(self.lane, "new.py"), "w") as fh:  # created, never added
            fh.write("x = 1\n")
        code, why = ship.uncommitted_work(self.lane)
        self.assertEqual(code, 1)
        self.assertIn("new.py", why)
        os.remove(os.path.join(self.lane, "new.py"))
        os.makedirs(os.path.join(self.lane, ".rein"))
        with open(os.path.join(self.lane, ".rein", "state.json"), "w") as fh:
            fh.write("{}")
        self.assertEqual(ship.uncommitted_work(self.lane), (0, ""))  # Rein's own files do not count
        with open(os.path.join(self.lane, "README.md"), "a") as fh:
            fh.write("edit\n")
        self.assertEqual(ship.uncommitted_work(self.lane)[0], 1)
        self.assertEqual(ship.uncommitted_work(os.path.join(self.tmp.name, "gone"))[0], 126)

    def test_leftovers_that_are_not_the_workers_do_not_fail_its_gate(self):
        # Re-audit N2: a subagent's nested worktree, agent tools' folders, files there before the start.
        git(self.trunk, "worktree", "add", "-q", os.path.join(self.lane, ".claude", "worktrees", "agent-1"),
            "-b", "agent-1", self.base)
        os.makedirs(os.path.join(self.lane, ".codex"))
        with open(os.path.join(self.lane, ".codex", "notes"), "w") as fh:
            fh.write("x\n")
        nested = os.path.join(self.lane, "vendor-repo")
        os.makedirs(nested)
        git(nested, "init", "-q")
        with open(os.path.join(self.lane, "coverage.xml"), "w") as fh:
            fh.write("<an earlier gate's output/>\n")
        self.assertEqual(ship.uncommitted_work(self.lane, {"coverage.xml": None}), (0, ""))
        self.assertEqual(ship.uncommitted_work(self.lane)[0], 1)  # coverage.xml, if it is new

    def test_what_was_uncommitted_before_counts_only_while_unchanged(self):
        # Re-audit I2: a gate's output in the trunk (a tracked file it rewrote) is not the next task's.
        with open(os.path.join(self.lane, "README.md"), "a") as fh:
            fh.write("a lockfile a gate rewrote\n")
        before = ship.uncommitted_snapshot(self.lane)
        self.assertEqual(ship.uncommitted_work(self.lane, before), (0, ""))
        with open(os.path.join(self.lane, "README.md"), "a") as fh:
            fh.write("and then the worker edited it\n")
        self.assertEqual(ship.uncommitted_work(self.lane, before)[0], 1)

    def test_a_retry_keeps_the_snapshot_of_its_first_start(self):
        # Re-audit I1: a file the first attempt left uncommitted is still the task's on its retry.
        t = TaskState(id="T2", repo="api", deps=[], human_review=False, verification="", type="implementation",
                      status="running", orca_task_id="o2")
        snap = ship.uncommitted_snapshot(self.lane)
        with open(os.path.join(self.lane, "new.py"), "w") as fh:
            fh.write("x = 1\n")
        self.assertEqual(ship.uncommitted_work(self.lane, snap)[0], 1)  # first attempt: refused
        retaken = ship.uncommitted_snapshot(self.lane)  # what retaking it on the retry would see
        self.assertEqual(ship.uncommitted_work(self.lane, retaken), (0, ""))  # why it must not be retaken

    def test_an_interrupted_landing_needs_no_lane_worktree(self):
        lane_head = self.commit(self.lane, "src/b/x.py", "b")
        outcome, _d, _r = lanes.land(self.trunk, os.path.join(self.tmp.name, "gone"), self.base, "chg", "T2",
                                     {"head": lane_head, "trunk": self.base, "ref": ""})
        self.assertEqual(outcome, "merged")

    def test_uncommitted_trunk_files_the_lane_does_not_touch_stay_and_do_not_block(self):
        self.commit(self.lane, "src/b/x.py", "b")
        self.commit(self.trunk, "src/a/y.py", "a")  # trunk moved, so a merge commit
        with open(os.path.join(self.trunk, "README.md"), "a") as fh:
            fh.write("a gate's output\n")
        outcome, _detail, _ = self.land()
        self.assertEqual(outcome, "merged")
        self.assertIn("README.md", git(self.trunk, "status", "--porcelain"))  # left as it was

    def test_uncommitted_trunk_changes_to_the_lanes_files_block_and_are_left_alone(self):
        self.commit(self.lane, "README.md", "lane edit")
        before = git(self.trunk, "rev-parse", "HEAD")
        with open(os.path.join(self.trunk, "README.md"), "a") as fh:
            fh.write("edit\n")
        outcome, detail, _ = self.land()
        self.assertEqual(outcome, "blocked")
        self.assertIn("README.md", detail)
        self.assertEqual(git(self.trunk, "rev-parse", "HEAD"), before)

    def test_a_rejected_merge_restores_the_trunk(self):
        self.commit(self.trunk, "src/a/x.py", "a")
        self.commit(self.lane, "src/b/x.py", "b")
        before = git(self.trunk, "rev-parse", "HEAD")
        hooks = os.path.join(self.tmp.name, "hooks")
        os.makedirs(hooks)
        with open(os.path.join(hooks, "commit-msg"), "w") as fh:
            fh.write("#!/bin/sh\nexit 1\n")
        os.chmod(os.path.join(hooks, "commit-msg"), 0o755)
        git(self.trunk, "config", "core.hooksPath", hooks)
        outcome, _detail, ref = self.land()
        self.assertEqual(outcome, "blocked")
        self.assertEqual(git(self.trunk, "rev-parse", "HEAD"), before)
        self.assertFalse(lanes.merge_in_progress(self.trunk))
        self.assertTrue(ref)

    def test_an_interrupted_merge_of_its_own_is_aborted_and_redone(self):
        trunk_head = self.commit(self.trunk, "src/a/x.py", "a")
        lane_head = self.commit(self.lane, "src/b/x.py", "b")
        git(self.trunk, "merge", "--no-ff", "--no-commit", lane_head)  # a driver killed mid-merge
        self.assertTrue(lanes.merge_in_progress(self.trunk))
        journal = {"head": lane_head, "trunk": trunk_head, "ref": ""}
        outcome, _detail, _ref = self.land(journal)
        self.assertEqual(outcome, "merged")
        self.assertFalse(lanes.merge_in_progress(self.trunk))

    def test_someone_elses_merge_in_progress_blocks(self):
        trunk_head = self.commit(self.trunk, "src/a/x.py", "a")
        lane_head = self.commit(self.lane, "src/b/x.py", "b")
        git(self.trunk, "merge", "--no-ff", "--no-commit", lane_head)
        outcome, detail, _ = self.land({"trunk": "0" * 40})
        self.assertEqual(outcome, "blocked")
        self.assertTrue(lanes.merge_in_progress(self.trunk))
        git(self.trunk, "merge", "--abort")
        self.assertEqual(git(self.trunk, "rev-parse", "HEAD"), trunk_head)

    def test_the_journal_is_recorded_before_the_trunk_moves(self):
        self.commit(self.lane, "src/b/x.py", "b")
        seen = []
        self.land(record=lambda j: seen.append((dict(j), git(self.trunk, "rev-parse", "HEAD"))))
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0][1], self.base)
        self.assertEqual(seen[0][0]["trunk"], self.base)

    def test_reuse_plan(self):
        trunk_head = self.commit(self.trunk, "src/a/x.py", "a")
        self.assertEqual(lanes.reuse_plan(self.lane, trunk_head)[0], "reset")
        with open(os.path.join(self.lane, "notes.txt"), "w") as fh:
            fh.write("someone's\n")
        self.assertEqual(lanes.reuse_plan(self.lane, trunk_head)[0], "retire")
        os.remove(os.path.join(self.lane, "notes.txt"))
        manifest = self.commit(self.trunk, "package.json", "{}")
        action, why = lanes.reuse_plan(self.lane, manifest)
        self.assertEqual(action, "recreate")
        self.assertIn("package.json", why)
        self.assertEqual(lanes.reuse_plan(os.path.join(self.tmp.name, "gone"), trunk_head)[0], "recreate")

    def test_reset_keeps_unmerged_commits(self):
        unmerged = self.commit(self.lane, "src/b/x.py", "b")
        trunk_head = self.commit(self.trunk, "src/a/x.py", "a")
        kept = lanes.reset(self.lane, "chg", "L1", trunk_head)
        self.assertEqual(git(self.lane, "rev-parse", "HEAD"), trunk_head)
        self.assertEqual(git(self.trunk, "rev-parse", kept), unmerged)

    def test_requirements_module_is_not_a_manifest(self):
        self.assertTrue(lanes.is_manifest("requirements-dev.txt"))
        self.assertFalse(lanes.is_manifest("src/requirements.py"))


class FakeOrca:
    def __init__(self, wt_id, honour_base=True):
        self.wt_id = wt_id
        self.starts = []
        self.removed = []
        self.stopped = []
        self.honour_base = honour_base

    def worker_stop(self, dispatch_id):
        self.stopped.append(dispatch_id)
        return {}

    def worker_start(self, task_id, **kw):
        self.starts.append(dict(kw, task=task_id))
        if kw.get("base_branch") and self.honour_base:  # Orca creates the worktree at that commit
            git(self.wt_id.split("::", 1)[1], "reset", "-q", "--hard", kw["base_branch"])
        return {"dispatchId": "d-%d" % len(self.starts),
                "effects": [{"kind": "worktree", "action": "created", "id": self.wt_id}],
                "launch": {"effective": {"agent": "claude", "model": "sonnet"}}}

    def worktree_rm(self, selector):
        self.removed.append(selector)
        return {}


class DriverLanes(GitBase):
    def driver(self, *tasks):
        drv = ship._Driver.__new__(ship._Driver)
        drv.state = ss.ShipState(change="chg", plan_path="")
        for t in tasks:
            drv.state.tasks[t.id] = t
        drv.state.worktrees = {"api": "repo1::" + self.trunk}
        drv.state.worktree_paths = {"api": self.trunk}
        drv.ctx = {"repos": {"api": {"id": "repo1", "worktreeBaseRef": "main"}}, "default_repo": "api"}
        drv.cfg = sd.ShipConfig(lanes_per_repo=3)
        drv.change, drv.root, drv.spath = "chg", "", ""
        drv.said = []
        drv.say = drv.said.append
        drv.save = lambda: None
        drv.client = FakeOrca("repo1::" + self.lane)
        drv.plan = {"tasks": []}
        return drv

    def test_a_new_lane_starts_at_the_trunks_exact_head(self):
        trunk_head = self.commit(self.trunk, "src/a/x.py", "a")
        t = TaskState(id="T2", repo="api", deps=[], human_review=False, verification="", type="implementation",
                      status="running", lane="L1", orca_task_id="o2")
        drv = self.driver(t)
        drv.take_host_slot = lambda *a: ""
        drv.outside_snapshot = lambda repo: {}
        drv.launch_ignores = lambda repo: []
        drv.mark_refused = lambda *a: False
        drv.note_launch = lambda *a: None
        drv.create_task = lambda task: None
        drv.dispatch(sd.Dispatch("T2", "api", "new-lane", "claude", "sonnet", lane="L1"))
        start = drv.client.starts[0]
        self.assertEqual((start["worktree"], start["base_branch"], start["name"], start["repo"]),
                         ("new-top-level", trunk_head, "chg-L1", "id:repo1"))
        self.assertEqual(drv.state.lanes["api"]["L1"], {"id": "repo1::" + self.lane, "path": self.lane, "task": "T2"})
        self.assertEqual(t.lane_base, trunk_head)
        self.assertEqual(drv.task_path(t), self.lane)
        self.assertNotIn("api", getattr(drv.state, "change_bases", {}) or {})  # the trunk's first launch sets it

    def lane_driver(self, t):
        drv = self.driver(t)
        drv.take_host_slot = lambda *a: ""
        drv.outside_snapshot = lambda repo: {}
        drv.launch_ignores = lambda repo: []
        drv.mark_refused = lambda *a: False
        drv.note_launch = lambda *a: None
        drv.created = []
        drv.create_task = drv.created.append
        return drv

    def lane_task(self):
        return TaskState(id="T2", repo="api", deps=[], human_review=False, verification="", type="implementation",
                         status="running", lane="L1", orca_task_id="o2")

    def test_a_lane_not_started_at_the_trunk_head_is_stopped_and_asks_the_owner(self):
        self.commit(self.trunk, "src/a/x.py", "a")
        t = self.lane_task()
        drv = self.lane_driver(t)
        drv.client.honour_base = False
        drv.open_pending = lambda: None
        drv.dispatch(sd.Dispatch("T2", "api", "new-lane", "claude", "sonnet", lane="L1"))
        self.assertEqual(drv.client.stopped, ["d-1"])
        # Kept: the timeout path stops it with proof of exit before a retry; its lane name keeps it
        # off the trunk, so nothing else in the repo waits for the owner's answer.
        self.assertEqual((t.status, t.lane, t.dispatch_id), ("gated", "L1", "d-1"))
        self.assertEqual(drv.state.pending_gates[-1]["kind"], "timeout")
        self.assertFalse(sd._trunk_work(t))
        self.assertEqual(drv.state.retired_lanes[0]["lane"], "L1")

    def test_no_trunk_yet_leaves_the_task_pending_and_spends_nothing(self):
        t = self.lane_task()
        drv = self.lane_driver(t)
        drv.state.worktree_paths = {}
        for _ in range(ship.LANE_FAILURES - 1):
            t.status, t.lane = "running", "L1"
            drv.dispatch(sd.Dispatch("T2", "api", "new-lane", "claude", "sonnet", lane="L1"))
            self.assertEqual((t.status, t.lane, t.serial), ("pending", "", False))
        self.assertEqual((drv.client.starts, drv.created, t.dispatches), ([], [], 0))  # no Orca task either
        t.status, t.lane = "running", "L1"
        drv.dispatch(sd.Dispatch("T2", "api", "new-lane", "claude", "sonnet", lane="L1"))
        self.assertTrue(t.serial)  # it runs alone on the trunk instead

    def test_the_lane_base_is_saved_before_the_start(self):
        trunk_head = self.commit(self.trunk, "src/a/x.py", "a")
        t = self.lane_task()
        drv = self.lane_driver(t)
        seen = []
        start = drv.client.worker_start

        def watched(task_id, **kw):
            seen.append((t.lane_base, t.starting))  # what a kill during the start would leave saved
            return start(task_id, **kw)
        drv.client.worker_start = watched
        drv.dispatch(sd.Dispatch("T2", "api", "new-lane", "claude", "sonnet", lane="L1"))
        self.assertEqual(seen, [(trunk_head, "o2")])

    def test_the_launch_snapshot_is_taken_once_per_worktree_and_kept_by_retries(self):
        trunk_head = git(self.trunk, "rev-parse", "HEAD")
        t = self.lane_task()
        drv = self.lane_driver(t)
        drv.dispatch(sd.Dispatch("T2", "api", "new-lane", "claude", "sonnet", lane="L1"))
        self.assertEqual((t.untracked_at_launch, t.untracked_where), ({}, self.lane))
        with open(os.path.join(self.lane, "new.py"), "w") as fh:  # the first attempt's uncommitted file
            fh.write("x = 1\n")
        drv.state.lanes["api"]["L1"]["task"] = "T2"
        t.status, t.attempts, t.dispatches = "running", 1, 1
        drv.dispatch(sd.Dispatch("T2", "api", "id:repo1::" + self.lane, "claude", "sonnet", lane="L1"))
        self.assertEqual(t.lane_base, trunk_head)
        self.assertEqual(t.untracked_at_launch, {})  # kept: new.py is still the task's to commit

    def test_an_owners_retry_keeps_the_snapshot_too(self):
        # Final audit: the owner's retry resets attempts; the same worktree and base is still the same work.
        t = self.lane_task()
        drv = self.lane_driver(t)
        drv.dispatch(sd.Dispatch("T2", "api", "new-lane", "claude", "sonnet", lane="L1"))
        with open(os.path.join(self.lane, "new.py"), "w") as fh:
            fh.write("x = 1\n")
        t.status, t.attempts, t.dispatches = "running", 0, 1
        drv.dispatch(sd.Dispatch("T2", "api", "id:repo1::" + self.lane, "claude", "sonnet", lane="L1"))
        self.assertEqual(t.untracked_at_launch, {})
        self.assertEqual(ship.uncommitted_work(self.lane, t.untracked_at_launch)[0], 1)

    def test_a_lane_recreated_after_its_retirement_gets_its_own_name(self):
        t = self.lane_task()
        drv = self.lane_driver(t)
        self.assertEqual(drv.lane_worktree_name("api", "L1", "abcdef123"), "chg-L1")
        drv.state.retired_lanes.append({"repo": "api", "lane": "L1", "path": "/x", "why": "y"})
        self.assertEqual(drv.lane_worktree_name("api", "L1", "abcdef123"), "chg-L1-abcdef1")

    def test_a_lost_landing_question_is_retried_on_resume(self):
        t = self.lane_task()
        t.status, t.landing = sd.LANDING, {"blocked": "x", "head": "abc"}
        drv = self.driver(t)
        drv.requeue_orphans()
        self.assertEqual(t.landing, {"head": "abc"})

    def test_land_merges_and_logs(self):
        self.commit(self.trunk, "src/a/x.py", "a")
        lane_head = self.commit(self.lane, "src/b/x.py", "b")
        t = TaskState(id="T2", repo="api", deps=[], human_review=False, verification="", type="implementation",
                      status=sd.LANDING, lane="L1", lane_base=self.base)
        drv = self.driver(t)
        drv.state.lanes = {"api": {"L1": {"id": "repo1::" + self.lane, "path": self.lane, "task": "T2"}}}
        event = drv.land(sd.Land("T2"))
        self.assertEqual(event.outcome, "merged")
        self.assertEqual(git(self.trunk, "merge-base", "--is-ancestor", lane_head, "HEAD"), "")
        self.assertEqual(t.landing["head"], lane_head)  # journal kept until decide clears it

    def test_cleanup_removes_finished_lanes_and_keeps_unmerged_work(self):
        unmerged = self.commit(self.lane, "src/b/x.py", "b")
        t = TaskState(id="T2", repo="api", deps=[], human_review=False, verification="", type="implementation",
                      status="failed", lane="L1")
        drv = self.driver(t)
        drv.state.lanes = {"api": {"L1": {"id": "repo1::" + self.lane, "path": self.lane, "task": "T2"}}}
        drv.cleanup_lanes()
        self.assertEqual(drv.client.removed, ["id:repo1::" + self.lane])
        self.assertEqual(drv.state.lanes["api"], {})
        refs = git(self.trunk, "for-each-ref", "--format=%(objectname)", "refs/rein/lanes")
        self.assertIn(unmerged, refs)


if __name__ == "__main__":
    unittest.main()
