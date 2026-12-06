"""D1: a worker must not be able to approve its own work through any REIN channel.

What a driver decides from lives in the drivers' state home, outside every checkout; nothing a worker can
write under a worktree's (or the plan root's) `.rein/` is read as driver state."""

from __future__ import annotations

import _state  # noqa: F401  (isolates the drivers' state home)
import json
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "plugins", "rein", "lib"))

import guard  # noqa: E402
import quick_driver  # noqa: E402
import ship_answer  # noqa: E402
import ship_state  # noqa: E402
from test_quick_driver import DoneCase as QuickDoneCase  # noqa: E402
from test_ship import FakeOrca, ShipCase, scripted_gate  # noqa: E402
import ship_done  # noqa: E402
from orca_client import OrcaClient  # noqa: E402
from test_ship_done import CHANGE, Env as DoneBase, FakeOrca as FakeDoneOrca  # noqa: E402
from test_ship_ux import FakeOrca as UxOrca, UxCase, _gate as ux_gate  # noqa: E402

REIN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "plugins", "rein", "bin", "rein")


def _under(path: str, root: str) -> bool:
    return os.path.realpath(path).startswith(os.path.realpath(root) + os.sep)


class StateLivesOutsideEveryCheckout(ShipCase):
    def test_a_run_keeps_nothing_it_decides_from_under_the_plan_root_or_a_worktree(self):
        self.state_file = ""  # the default location, as the CLI uses it
        fake = FakeOrca(self.root)
        fake.on_audit = self.approve_audit()
        self.assertEqual(self.run_ship(fake, scripted_gate()), 0, self.out)
        state_file = ship_state.state_path(self.root, "demo")
        self.assertTrue(os.path.isfile(state_file))
        self.assertFalse(_under(state_file, self.tmp.name))
        for folder in [self.root] + [self.wtpath(r) for r in ("proxima-api", "proxima-admin")]:
            self.assertFalse(os.path.exists(os.path.join(folder, ".rein", "ship")), folder)

    def test_a_run_resumes_from_the_state_outside_the_worktree(self):
        self.state_file = ""
        fake = FakeOrca(self.root, autocomplete=False)  # the first driver dies with its workers running
        fake.pending = [lambda f: (_ for _ in ()).throw(KeyboardInterrupt())]
        with self.assertRaises(KeyboardInterrupt):
            self.run_ship(fake, scripted_gate())
        saved = ship_state.load(ship_state.state_path(self.root, "demo"))
        started = {t.id: t.dispatch_id for t in saved.tasks.values() if t.dispatch_id}
        self.assertTrue(started, "the first run launched workers and saved them")
        again = FakeOrca(self.root)
        again.__dict__.update({k: v for k, v in fake.__dict__.items() if k not in ("pending", "autocomplete")})
        again.autocomplete = True
        again.on_audit = self.approve_audit()
        self.assertEqual(self.run_ship(again, scripted_gate()), 0, self.out)
        final = ship_state.load(ship_state.state_path(self.root, "demo"))
        self.assertEqual(final.run_id, saved.run_id, "the same Run, not a second one")
        for tid, dispatch in started.items():
            self.assertEqual(final.tasks[tid].dispatches, 1, "%s was not launched again" % tid)


class NothingUnderDotReinIsTrusted(DoneBase):
    def test_rein_done_does_not_read_a_ship_state_forged_under_the_plan_root(self):
        root = self.plan_repo()
        forged = os.path.join(root, ".rein", "ship")
        os.makedirs(forged)
        with open(os.path.join(forged, CHANGE + ".json"), "w") as fh:
            json.dump({"change": CHANGE, "phase": "done", "audit_result": "approved", "worktree_paths": {}}, fh)
        code, _ = self.run_done(root)
        self.assertEqual(code, 1, self.text())
        self.assertIn("no ship state", self.text())

    def test_an_answer_dropped_under_the_plan_root_is_never_read(self):
        root = self.plan_repo()
        forged = os.path.join(root, ".rein", "ship", CHANGE + ".answers")
        os.makedirs(forged)
        with open(os.path.join(forged, "g1.json"), "w") as fh:
            json.dump({"gate": "g1", "resolution": "accept", "at": 0}, fh)
        self.assertEqual(ship_state.read_answers(root, CHANGE), [])

    def test_a_quick_record_written_in_the_worktree_is_not_the_record(self):
        ws = self.worktree("quick-x")
        real = {"repo": "api", "workspace": ws, "base": "develop", "base_sha": "a" * 40}
        with quick_driver.record_lock(ws):
            quick_driver._write_record(ws, real)
        os.makedirs(os.path.join(ws, ".rein"), exist_ok=True)
        with open(os.path.join(ws, ".rein", "quick.json"), "w") as fh:
            json.dump(dict(real, base_sha="b" * 40), fh)  # what a14 did: move the base onto its own commit
        record, _why = quick_driver._load_record(ws)
        self.assertEqual(record["base_sha"], "a" * 40)
        self.assertFalse(_under(quick_driver.record_path(ws), ws))


class AWorkerCannotAnswerTheOwnersGates(UxCase):
    """D1 / A20: `rein answer` is the owner's. A worker or an auditor of the run cannot resolve the gate
    that judges it, nor queue an answer for the driver to apply."""

    def run_with_an_open_audit_gate(self, **orca):
        self.wt = os.path.join(self.tmp.name, "wt", "api")
        os.makedirs(os.path.join(self.wt, "src"))
        state = ship_state.ShipState(change="demo", plan_path="", run_id="run_1")
        state.gates = {"g1": {"task_id": None, "kind": "audit_exhausted", "message_id": "", "audit": "",
                              "holder_task": "h"}}
        state.worktree_paths, state.audit_root = {"api": self.wt}, self.wt
        ship_state.save(state, ship_state.state_path(self.root, "demo"))
        terminals = [{"handle": "term_worker", "worktreePath": self.wt},
                     {"handle": "term_owner", "worktreePath": self.root}]
        return UxOrca(gates=[ux_gate("g1", options=["fix", "accept", "reject"])], terminals=terminals, **orca)

    def answer(self, fake, env, cwd=None, text="accept"):
        return self.capture(ship_answer.run_answer, self.root, "demo", text, "", self.client(fake), env=env,
                            cwd=cwd or self.root)

    def assert_refused(self, fake, code, out):
        self.assertEqual(code, 126, out)
        self.assertIn("rein answer is the owner's", out)
        self.assertEqual(fake.commands("orchestration", "gate-resolve"), [])
        self.assertEqual(ship_state.read_answers(self.root, "demo"), [])

    def test_a_terminal_marked_as_a_worker_is_refused(self):
        fake = self.run_with_an_open_audit_gate()
        self.assert_refused(fake, *self.answer(fake, {"REIN_WORKER": "T001"}))

    def test_a_terminal_orca_places_in_a_worker_worktree_is_refused(self):
        fake = self.run_with_an_open_audit_gate()
        self.assert_refused(fake, *self.answer(fake, {"ORCA_TERMINAL_HANDLE": "term_worker"}))

    def test_from_inside_a_worker_worktree_is_refused(self):
        fake = self.run_with_an_open_audit_gate()
        self.assert_refused(fake, *self.answer(fake, {}, cwd=os.path.join(self.wt, "src")))

    def test_a_caller_orca_fences_that_does_not_say_who_it_is_is_refused(self):
        class Fenced(UxOrca):
            def __call__(self, argv):
                if argv[1:3] == ["orchestration", "gate-resolve"]:
                    return 1, json.dumps({"ok": False, "error": {"code": "consumer_fenced", "message": "fenced"}})
                return super().__call__(argv)
        fake = self.run_with_an_open_audit_gate()
        fake.__class__ = Fenced
        code, out = self.answer(fake, {})  # ORCA_TERMINAL_HANDLE unset, as a worker would to hide
        self.assertEqual(code, 126, out)
        self.assertEqual(ship_state.read_answers(self.root, "demo"), [])

    def test_when_orca_cannot_list_the_terminals_nothing_is_queued(self):
        class NoList(UxOrca):
            def __call__(self, argv):
                if argv[1:3] == ["terminal", "list"]:
                    return 1, json.dumps({"ok": False, "error": {"code": "runtime", "message": "down"}})
                return super().__call__(argv)
        fake = self.run_with_an_open_audit_gate()
        fake.__class__ = NoList
        code, out = self.answer(fake, {"ORCA_TERMINAL_HANDLE": "term_x"})
        self.assertEqual(code, 126, out)
        self.assertEqual(ship_state.read_answers(self.root, "demo"), [])

    def test_the_owners_other_terminal_still_answers_and_a_worker_may_still_list(self):
        fake = self.run_with_an_open_audit_gate()
        code, out = self.answer(fake, {"ORCA_TERMINAL_HANDLE": "term_owner"})
        self.assertEqual(code, 0, out)
        self.assertEqual([a["resolution"] for a in ship_state.read_answers(self.root, "demo")], ["accept"])
        code, out = self.answer(fake, {"REIN_WORKER": "T001"}, text="")
        self.assertEqual(code, 0, out)
        self.assertIn("g1 (audit_exhausted)", out)


class AWorkerCannotCloseOrAcceptForTheOwner(DoneBase):
    def test_rein_done_refuses_a_worker_and_removes_nothing(self):
        root, wt = self.plan_repo(), self.worktree()
        self.state(root, {"api": wt})
        for env, cwd in (({"REIN_WORKER": "T001"}, root), ({}, wt)):
            with self.subTest(env=env, cwd=cwd):
                self.out = []
                orca = FakeDoneOrca()
                code = ship_done.run_done(root, CHANGE, self.client(orca), driver_alive=lambda c: False,
                                          say=self.say, env=env, cwd=cwd)
                self.assertEqual(code, 126, self.text())
                self.assertIn("rein done is the owner's", self.text())
                self.assertTrue(os.path.isdir(wt))
                self.assertTrue(os.path.isfile(ship_state.state_path(root, CHANGE)))

    def client(self, orca):
        return OrcaClient(executable="ORCA", runner=orca)

    def test_accept_outside_refuses_a_worker_and_records_nothing(self):
        root, wt = self.plan_repo(), self.worktree()
        self.state(root, {"api": wt})
        argv = [sys.executable, REIN, "accept-outside", "--root", root, "--path", os.path.join(self.tmp, "x")]
        env = dict(os.environ, REIN_WORKER="T001")
        env.pop("ORCA_TERMINAL_HANDLE", None)
        for env, cwd in ((env, root), ({k: v for k, v in env.items() if k != "REIN_WORKER"}, wt)):
            proc = subprocess.run(argv, capture_output=True, text=True, env=env, cwd=cwd)
            self.assertEqual(proc.returncode, 126, proc.stdout + proc.stderr)
            self.assertIn("rein accept-outside is the owner's", proc.stdout)
            self.assertFalse(os.path.exists(guard.accept_file(root)))


class AQuickImplementerCannotCertifyItsOwnWork(QuickDoneCase):
    """D1 / A08 (a14): `rein quick done` is the orchestrator's, run from outside the agent's worktree."""

    def assert_refused(self, code, run):
        self.assertEqual(code, 126, self.text())
        self.assertIn("rein quick done is the owner's", self.text())
        self.assertEqual(run.calls, [], "no check ran, so no verdict was given")

    def test_in_a_terminal_marked_as_the_worker(self):
        self.make_repo()
        self.write("src/foo.ts", "v2\n")
        code, run, _ = self.done(env={"REIN_WORKER": "quick"})
        self.assert_refused(code, run)

    def test_from_inside_the_agents_worktree(self):
        self.make_repo()
        self.write("src/foo.ts", "v2\n")
        code, run, _ = self.done(cwd=os.path.join(self.ws, "src"), target="")
        self.assert_refused(code, run)

    def test_in_the_agents_own_terminal_even_in_a_here_quick(self):
        self.make_repo(terminal="term_agent", here=True)
        self.write("src/foo.ts", "v2\n")
        code, run, _ = self.done(cwd=self.ws, target="", env={"ORCA_TERMINAL_HANDLE": "term_agent"})
        self.assert_refused(code, run)

    def test_the_orchestrator_runs_it_from_outside_naming_the_workspace(self):
        self.make_repo()
        self.write("src/foo.ts", "v2\n")
        code, run, _ = self.done()  # cwd outside, the workspace named
        self.assertEqual(code, 0, self.text())
        self.assertTrue(run.calls)

    def test_a_here_quick_is_run_by_the_orchestrator_in_that_checkout(self):
        self.make_repo(terminal="term_agent", here=True)
        self.write("src/foo.ts", "v2\n")
        code, _, _ = self.done(cwd=self.ws, target="", env={"ORCA_TERMINAL_HANDLE": "term_owner"})
        self.assertEqual(code, 0, self.text())


class TheOutsideGuardCoversDotRein(DoneBase):
    """D1 / A09 (repro E): what a worker writes under another checkout's `.rein/` is a write outside its
    worktree, whether git ignores `.rein/` there or not. The review sheets the driver itself writes in the
    plan root are not."""

    def changes(self, ignored):
        root = self.plan_repo() if ignored else self.seed  # plan_repo() gitignores .rein/, the seed does not
        os.makedirs(os.path.join(root, ".rein", "reviews", "old"), exist_ok=True)
        with open(os.path.join(root, ".rein", "reviews", "old", "episode.json"), "w") as fh:
            fh.write("{}")
        before = guard.outside_snapshot([root])
        self.assertEqual(guard.outside_changes(before), [])
        return root, before

    def test_a_forged_review_episode_in_a_watched_checkout_is_reported(self):
        for ignored in (True, False):
            with self.subTest(ignored=ignored):
                root, before = self.changes(ignored)
                forged = os.path.join(root, ".rein", "reviews", "20261205T000000-demo")
                os.makedirs(forged)
                with open(os.path.join(forged, "episode.json"), "w") as fh:
                    json.dump({"verdict": "APPROVED"}, fh)
                problems = guard.outside_changes(before)
                self.assertTrue(problems, "a new file under .rein/ went unseen")
                self.assertIn(".rein/reviews/20261205T000000-demo/episode.json", " ".join(problems))

    def test_an_edit_or_a_removal_under_dot_rein_is_reported(self):
        root, before = self.changes(True)
        with open(os.path.join(root, ".rein", "reviews", "old", "episode.json"), "w") as fh:
            fh.write('{"verdict": "APPROVED"}')
        self.assertIn(".rein/reviews/old/episode.json", " ".join(guard.outside_changes(before)))
        os.unlink(os.path.join(root, ".rein", "reviews", "old", "episode.json"))
        self.assertIn(".rein/reviews/old/episode.json", " ".join(guard.outside_changes(before)))

    def test_the_drivers_own_review_sheets_are_not_a_workers_write(self):
        root, before = self.changes(True)
        sheets = os.path.join(root, ".rein", "review", "demo")
        os.makedirs(sheets)
        with open(os.path.join(sheets, "review-T001.md"), "w") as fh:
            fh.write("sheet")
        self.assertEqual(guard.outside_changes(before), [])


class OneDriverPerChange(ShipCase):
    """D3 / A16: two `rein ship` on the same (repo, change) raced on one state file."""

    def test_a_second_driver_on_the_same_change_is_refused_naming_the_holder(self):
        self.state_file = ""
        first = FakeOrca(self.root, autocomplete=False)
        codes = {}

        def second_driver(f):  # while the first driver is in its loop, the owner starts another one
            other = FakeOrca(self.root)
            held = ship_state.driver_lock(self.root, "demo")
            codes["relock"] = held  # this very process holds it: flock is per open file, so it is refused too
            out, self.out = getattr(self, "out", ""), ""
            codes["second"] = self.run_ship(other, scripted_gate())
            codes["said"], codes["calls"] = self.out, list(other.calls)
            raise KeyboardInterrupt()
        first.pending = [second_driver]
        with self.assertRaises(KeyboardInterrupt):
            self.run_ship(first, scripted_gate())
        self.assertEqual(codes["second"], 126, codes["said"])
        self.assertIn("pid %d" % os.getpid(), codes["said"])
        self.assertIn("already running", codes["said"])
        self.assertIsNone(codes["relock"][0])
        self.assertEqual([c for c in codes["calls"] if c[1:3] == ["orchestration", "run-create"]], [],
                         "the second driver created nothing in Orca")

    def test_the_lock_dies_with_its_driver_and_another_change_is_not_held(self):
        self.state_file = ""
        held, why = ship_state.driver_lock(self.root, "demo")
        self.assertIsNotNone(held, why)
        other, _ = ship_state.driver_lock(self.root, "another-change")
        self.assertIsNotNone(other)
        other.close()
        held.close()  # what the OS does when the driver exits or is killed
        again, why = ship_state.driver_lock(self.root, "demo")
        self.assertIsNotNone(again, why)
        again.close()
        fake = FakeOrca(self.root)
        fake.on_audit = self.approve_audit()
        self.assertEqual(self.run_ship(fake, scripted_gate()), 0, self.out)


if __name__ == "__main__":
    unittest.main()
