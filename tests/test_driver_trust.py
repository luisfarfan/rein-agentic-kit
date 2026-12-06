"""D1: a worker must not be able to approve its own work through any REIN channel.

What a driver decides from lives in the drivers' state home, outside every checkout; nothing a worker can
write under a worktree's (or the plan root's) `.rein/` is read as driver state."""

from __future__ import annotations

import _state  # noqa: F401  (isolates the drivers' state home)
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "plugins", "rein", "lib"))

import quick_driver  # noqa: E402
import ship_state  # noqa: E402
from test_ship import FakeOrca, ShipCase, scripted_gate  # noqa: E402
from test_ship_done import CHANGE, Env as DoneBase  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
