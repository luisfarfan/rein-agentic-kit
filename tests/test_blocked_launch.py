"""Orca aborts a worker's start on its agent's dialog (Codex "Hooks need review"): Rein names it.

Orca reports the abort as `agent-hooks-review-prompt` and the launch exits non-zero before any
worker exists. Rein opens one setup question that names the dialog, the repo and the worktree (no
retry spent); the owner answers the dialog and says retry, or skips. Rein never answers it."""

from __future__ import annotations

import _state  # noqa: F401  (isolates the drivers' state home)
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "plugins", "rein", "lib"))

import ship_state  # noqa: E402
from test_failed_start import PLAN_ONE  # noqa: E402
from test_ship import Drained, FailEnvelope, FakeOrca, ShipCase, _flag, scripted_gate  # noqa: E402


class BlockedLaunch(FakeOrca):
    """The first `blocks` worker starts are aborted by Orca on a startup dialog."""

    def __init__(self, root, blocks=1, **kw):
        super().__init__(root, **kw)
        self.blocks = blocks
        self.terminals = []

    def _answer(self, a):
        if a[:2] == ["terminal", "create"]:
            self.terminals.append(a)
            return {"terminal": {"handle": "term_owner"}}
        if a[:2] == ["orchestration", "worker-start"] and self.blocks:
            self.blocks -= 1
            wt = "wtid-proxima-api::%s/proxima-api" % self.wt_base
            did = self._id("d")
            self.dispatches[did] = {"task": _flag(a, "--task"), "worktree": wt, "reported": True, "live": False,
                                    "failed": True}
            raise FailEnvelope({"ok": False, "error": {"code": "worker_start_failed",
                                                       "message": "orca command failed",
                                                       "details": {"reason": "agent-hooks-review-prompt"},
                                                       "failedStage": "agent"}})
        if a[:2] == ["orchestration", "worker-list"] and self.rows_override is None:
            rows = super()._answer(a)["workers"]
            for r in rows:
                if self.dispatches[r["dispatchId"]].get("failed"):
                    r.update(workerState="failed", dispatchStatus="failed", projection={"outcome": "failed"})
            return {"workers": rows}
        return super()._answer(a)

    def questions(self):
        return [_flag(c, "--question") for c in self.calls if c[:2] == ["orchestration", "gate-create"]]


class Base(ShipCase):
    def setUp(self):
        super().setUp()
        self.write_plan(PLAN_ONE)

    def idle(self, fake):
        fake.pending = [lambda f: []] * 4
        with self.assertRaises(Drained):
            self.run_ship(fake, scripted_gate())
        return ship_state.load(self.state_file)


class Named(Base):
    def test_the_question_names_the_dialog_the_repo_and_the_path_and_spends_no_retry(self):
        fake = BlockedLaunch(self.root, blocks=99, repos=("proxima-api",), autocomplete=False)
        state = self.idle(fake)
        [question] = fake.questions()
        self.assertIn("agent-hooks-review-prompt", question)
        self.assertIn("hooks", question.lower())
        self.assertIn("proxima-api", question)
        self.assertIn(self.wtpath("proxima-api"), question)
        self.assertEqual(len(fake.starts()), 1)
        t = state.tasks["T001"]
        self.assertEqual((t.status, t.attempts), ("gated", 0))

    def test_an_aborted_start_that_is_not_a_dialog_keeps_the_generic_question(self):
        fake = FakeOrca(self.root, repos=("proxima-api",), autocomplete=False)
        fake.fail_starts, fake.start_error = 1, OSError("boom")
        self.idle(fake)
        [question] = [_flag(c, "--question") for c in fake.calls if c[:2] == ["orchestration", "gate-create"]]
        self.assertIn("Orca could not start a worker for T001", question)


class OwnerDecides(Base):
    def test_a_humans_retry_still_is_one(self):
        fake = BlockedLaunch(self.root, blocks=1, repos=("proxima-api",), autocomplete=True)
        fake.auto_resolve = "retry"
        fake.on_audit = self.approve_audit()
        self.assertEqual(self.run_ship(fake, scripted_gate()), 0, self.out)
        self.assertEqual(len(ship_state.load(self.state_file).owner_decisions), 1)

    def test_a_skip_by_the_owner_fails_the_task_without_another_start(self):
        fake = BlockedLaunch(self.root, blocks=99, repos=("proxima-api",), autocomplete=False)
        fake.auto_resolve = "skip"
        fake.on_audit = self.approve_audit()
        self.run_ship(fake, scripted_gate())
        self.assertEqual(len(fake.starts()), 1, self.out)


if __name__ == "__main__":
    unittest.main()
