"""A host-wide cap on live agent workers across ship runs (worker_leases).

maxConcurrentWorkers is per plan: two plans shipped at once each started that many agents. Every
live agent now holds a lease in the user's state dir; a dead driver's lease is reclaimed; a task
with no slot stays pending with the reason, never a question, never an attempt spent.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "plugins", "rein", "lib"))

import ship  # noqa: E402
import ship_decide as sd  # noqa: E402
import ship_state as ss  # noqa: E402
import worker_leases as wl  # noqa: E402

OK = {"claude": {"session": 10.0, "weekly": 10.0}, "codex": {"session": 5.0, "weekly": 5.0}}


class Registry(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def registry(self, pid):
        reg = wl.Registry(self.tmp.name, pid=pid, clock=lambda: 5.0)
        self.addCleanup(reg.close)
        return reg

    def test_two_plans_share_the_cap(self):
        a, b = self.registry(101), self.registry(202)
        self.assertTrue(a.acquire("plan-a/T1", 2, repo="api")[0])
        self.assertTrue(a.acquire("plan-a/T2", 2, repo="admin")[0])
        self.assertTrue(a.acquire("plan-a/T1", 2)[0], "a lease already held is not a second one")
        ok, holders = b.acquire("plan-b/T1", 2, repo="web")
        self.assertFalse(ok)
        self.assertEqual(wl.describe(holders, 2), "2/2 in use by: plan-a/T1 (api), plan-a/T2 (admin)")
        a.release("plan-a/T2")
        self.assertTrue(b.acquire("plan-b/T1", 2, repo="web")[0])
        self.assertEqual(sorted(x["key"] for x in a.live()), ["plan-a/T1", "plan-b/T1"])

    def test_a_dead_driver_lease_is_reclaimed(self):
        dead = wl.Registry(self.tmp.name, pid=303)
        dead.acquire("old/T1", 1)
        dead.close()  # that driver is gone: the kernel releases its owner lock
        ok, holders = self.registry(101).acquire("new/T1", 1)
        self.assertTrue(ok)
        self.assertEqual([h["key"] for h in holders], ["new/T1"])
        self.assertEqual(len([n for n in os.listdir(self.tmp.name) if n.endswith(".json")]), 1)

    def test_a_reused_pid_does_not_keep_a_dead_lease(self):
        # The pid of the dead driver is alive again (here: this very process), yet its lock is free.
        dead = wl.Registry(self.tmp.name, pid=os.getpid())
        dead.acquire("old/T1", 1)
        dead.close()
        self.assertTrue(wl.pid_alive(os.getpid()))
        ok, holders = self.registry(os.getpid()).acquire("new/T1", 1)
        self.assertTrue(ok, "a live pid alone is not a live driver")
        self.assertEqual([h["key"] for h in holders], ["new/T1"])

    def test_a_live_driver_keeps_its_lease_whatever_its_pid(self):
        holder = self.registry(424242)  # no process has this pid; its lock is held
        holder.acquire("plan-a/T1", 1)
        self.assertFalse(self.registry(101).acquire("plan-b/T1", 1)[0])

    def test_leases_record_the_process_start(self):
        a = self.registry(101)
        a.acquire("plan-a/T1", 1)
        [lease] = a.live()
        self.assertEqual((lease["pid"], lease["process_started"], lease["owner"]), (101, 5.0, a.owner))

    def test_zero_is_unlimited_and_register_never_refuses(self):
        a = self.registry(101)
        for n in range(6):
            self.assertTrue(a.acquire("p/T%d" % n, 0)[0])
        self.registry(202).register("q/T1")
        self.assertEqual(len(a.live()), 7)
    def test_the_environment_overrides_the_config(self):
        self.assertEqual(wl.host_cap(4, {}), 4)
        self.assertEqual(wl.host_cap(4, {"REIN_HOST_MAX_WORKERS": "1"}), 1)
        self.assertEqual(wl.host_cap(4, {"REIN_HOST_MAX_WORKERS": "0"}), 0)
        self.assertEqual(wl.host_cap(4, {"REIN_HOST_MAX_WORKERS": "lots"}), 4)
        self.assertEqual(wl.host_cap(None, {}), wl.DEFAULT_CAP)
        self.assertEqual(sd.ShipConfig.from_flow_config({"ship": {"hostMaxWorkers": 2}}).host_max_workers, 2)
        self.assertEqual(sd.ShipConfig.from_flow_config({"ship": {"hostMaxWorkers": -1}}).host_max_workers, 4)

    def test_state_dir(self):
        self.assertEqual(wl.workers_dir({"REIN_STATE_DIR": "/x"}), "/x/workers")
        self.assertEqual(wl.workers_dir({"XDG_STATE_HOME": "/s"}), "/s/rein/workers")


class DecideHoldsBack(unittest.TestCase):
    def ship(self):
        st = ss.ShipState(change="c", plan_path="")
        for tid, repo in (("T1", "a"), ("T2", "b")):
            st.tasks[tid] = ss.TaskState(id=tid, repo=repo, deps=[], human_review=False, verification="x",
                                         type="implementation")
        return st

    def test_only_the_free_host_slots_are_filled(self):
        st, actions = sd.decide(self.ship(), sd.Tick(1.0, OK, 1, "3/4 in use by: other/T9 (web)"), sd.ShipConfig())
        self.assertEqual([a.task_id for a in actions if isinstance(a, sd.Dispatch)], ["T1"])
        self.assertIn(sd.Say("T2 waiting for a host worker slot (3/4 in use by: other/T9 (web))"), actions)
        self.assertEqual((st.tasks["T2"].status, st.tasks["T2"].attempts), ("pending", 0))
        self.assertEqual(st.pending_gates, [], "a status, never a question")
        _, again = sd.decide(st, sd.Tick(2.0, OK, 0, "3/4 in use by: other/T9 (web)"), sd.ShipConfig())
        self.assertFalse(any(isinstance(a, sd.Say) for a in again), "said once, not every tick")

    def test_no_cap_dispatches_up_to_the_plan_cap(self):
        _, actions = sd.decide(self.ship(), sd.Tick(1.0, OK), sd.ShipConfig())
        self.assertEqual(len([a for a in actions if isinstance(a, sd.Dispatch)]), 2)

    def test_the_owner_answers_an_unusable_host_registry(self):
        st = self.ship()
        st.tasks["T1"].status, st.tasks["T1"].dispatch_id = "running", "d1"
        st.gates["g"] = {"task_id": None, "kind": "host_registry"}
        cont, _ = sd.decide(st, sd.GateResolved("g", "continue"), sd.ShipConfig())
        self.assertTrue(cont.host_cap_off)
        stopped, actions = sd.decide(st, sd.GateResolved("g", "stop"), sd.ShipConfig())
        self.assertTrue(stopped.paused)
        self.assertNotIn(sd.Finish(), actions, "running workers are still supervised until they settle")

    def test_a_held_audit_is_a_status_line(self):
        import ship_answer
        lines = ship_answer.wait_lines({"audit_host_wait": "the audit is waiting for a host worker slot (4/4)"}, 0)
        self.assertEqual(lines, ["status: the audit is waiting for a host worker slot (4/4)"])

    def test_live_agents(self):
        st = self.ship()
        st.tasks["T1"].status = "running"
        st.tasks["T2"].status, st.tasks["T2"].dispatch_id = "gating", "d2"
        self.assertTrue(sd.holds_live_agent(st, st.tasks["T1"]))
        self.assertFalse(sd.holds_live_agent(st, st.tasks["T2"]))
        st.tasks["T2"].status = "gated"
        st.gates["g"] = {"task_id": "T2", "kind": "question"}
        self.assertTrue(sd.holds_live_agent(st, st.tasks["T2"]))


class DriverAcrossPlans(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def driver(self, change, pid, cap=1):
        drv = ship._Driver.__new__(ship._Driver)
        drv.state = ss.ShipState(change=change, plan_path="")
        drv.state.tasks["T1"] = ss.TaskState(id="T1", repo="api", deps=[], human_review=False, verification="",
                                             type="implementation", status="running", started_at=9.0)
        drv.change, drv.cfg, drv.dry_run, drv.noted = change, sd.ShipConfig(), True, set()
        drv.host_max = cap
        drv.leases = wl.Registry(self.tmp.name, pid=pid)
        self.addCleanup(drv.leases.close)
        drv.client = None  # a dispatch held back never reaches Orca
        drv.said = []
        drv.say = drv.said.append
        drv.save = lambda: None
        return drv

    def test_a_second_plan_waits_for_the_slot_without_spending_anything(self):
        first, second = self.driver("plan-a", 11), self.driver("plan-b", 22)
        first.sync_leases()  # plan-a's T1 is a live agent
        self.assertEqual(first.host_slots(), (0, "1/1 in use by: plan-a/T1 (api)"))
        second.dispatch(sd.Dispatch("T1", "api", "new-top-level", "claude", "sonnet"))
        t = second.state.tasks["T1"]
        self.assertEqual((t.status, t.attempts, t.dispatches, t.started_at), ("pending", 0, 0, 0.0))
        self.assertIn("waiting for a host worker slot (1/1 in use by: plan-a/T1 (api))", second.said[0])
        # plan-a's worker finishes: its lease goes, and plan-b's next start gets the slot.
        first.state.tasks["T1"].status = "done"
        first.sync_leases()
        self.assertEqual(second.take_host_slot("plan-b/T1", "api", "T1"), "")

    def test_a_stopped_run_does_not_ask_about_the_registry_again(self):
        drv = self.driver("plan-a", 11)
        blocker = os.path.join(self.tmp.name, "file")
        open(blocker, "w").close()
        drv.leases = wl.Registry(os.path.join(blocker, "workers"), pid=11)
        drv.state.gates["g"] = {"task_id": None, "kind": "host_registry"}
        drv.state, _ = sd.decide(drv.state, sd.GateResolved("g", "stop"), sd.ShipConfig())
        self.assertTrue(drv.state.paused)
        for _ in range(3):  # ticks while the running worker settles
            self.assertEqual(drv.host_slots(), (0, "the run is paused"))
        self.assertEqual(drv.state.pending_gates, [], "the stop answer is not asked again")

    def test_an_unusable_registry_asks_the_owner_once(self):
        drv = self.driver("plan-a", 11)
        blocker = os.path.join(self.tmp.name, "file")
        open(blocker, "w").close()
        drv.leases = wl.Registry(os.path.join(blocker, "workers"), pid=11)
        free, note = drv.host_slots()
        self.assertEqual(free, 0, "no slot is vouched for while the owner decides")
        self.assertIn("unusable at", note)
        self.assertEqual(drv.take_host_slot("plan-a/T1", "api", "T1")[:40], note[:40])
        [gate] = drv.state.pending_gates
        self.assertEqual((gate["kind"], gate["options"]), ("host_registry", ["continue", "stop"]))
        self.assertIn("continue without the host cap", gate["question"])
        self.assertIn(os.path.join(blocker, "workers"), gate["question"])
        # "continue": the run goes on without the cap, instead of ticking forever.
        gate_id = "g1"
        drv.state.gates[gate_id] = drv.state.pending_gates.pop()
        drv.state, _ = sd.decide(drv.state, sd.GateResolved(gate_id, "continue"), sd.ShipConfig())
        self.assertEqual(drv.host_slots(), (None, ""))
        self.assertEqual(drv.take_host_slot("plan-a/T1", "api", "T1"), "")


if __name__ == "__main__":
    unittest.main()
