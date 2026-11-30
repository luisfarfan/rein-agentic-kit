"""The gate, the Verification, the driver's job and the decision together, on real pytest output.

Judging each piece alone missed that the gate and the Verification read different lines of the
same failure. Only the guard is stubbed. Skipped when pytest is not installed."""

from __future__ import annotations

import json
import os
import shutil
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "plugins", "rein", "lib"))
sys.path.insert(0, HERE)

import ship  # noqa: E402
import ship_decide as sd  # noqa: E402
from test_ship import FakeOrca, ShipCase  # noqa: E402
from test_stalled_worker import Driver  # noqa: E402

REAL_VERIFICATION = ship.run_task_verification  # ShipCase replaces it with one that always passes

REFUSED = "def test_x():\n    raise ConnectionRefusedError('Connection refused')\n"
WRONG = "def test_x():\n    assert 1 == 2\n"
PASSES = "def test_x():\n    pass\n"
TIMED_OUT_TEXT = "def test_x():\n    assert False, 'request timed out after 5s'\n"
# The environment failure is printed first, far from the failure the runner reports last.
EARLY = ("import sys\n\n\ndef test_x():\n    pass\n\n\n"
         "print('could not connect to server: Connection refused', file=sys.__stdout__, flush=True)\n"
         "for i in range(400):\n    print('line', i, file=sys.__stdout__, flush=True)\n"
         "raise SystemExit(1)\n")
# The same in the middle: no excerpt of the output has it, only the whole capture does.
MIDDLE = ("def test_x():\n    for i in range(400):\n        print('line', i)\n"
          "    print('could not connect to server: Connection refused')\n"
          "    for i in range(400):\n        print('line', i)\n    assert 500 == 200\n")


@unittest.skipUnless(shutil.which("pytest"), "pytest is not installed")
class CheckEvidence(ShipCase):
    plan_one, driver = Driver.plan_one, Driver.driver

    def judged(self, gate_test, verification_test, same=False):
        drv, path = self.driver(FakeOrca(self.root, repos=("proxima-api",)))
        for name, body in (("test_gate.py", gate_test), ("test_check.py", verification_test)):
            with open(os.path.join(path, name), "w", encoding="utf-8") as fh:
                fh.write(body)
        with open(os.path.join(path, "flow.config.json"), "w", encoding="utf-8") as fh:
            json.dump({"stack": "python", "commands": {
                "test": "pytest -q -p no:cacheprovider test_gate.py", "lint": "", "typecheck": ""}}, fh)
        task = drv.state.tasks["T001"]
        task.status, task.dispatch_id = "gating", "d1"
        task.verification = "`pytest -q -p no:cacheprovider %s`" % ("test_gate.py" if same else "test_check.py")
        drv.gate_runner = lambda p, unit, timeout=None, **kw: ship.default_gate_runner(p, unit, 60)
        with mock.patch.dict(os.environ, {"PYTHONDONTWRITEBYTECODE": "1"}), \
                mock.patch.object(ship, "run_task_verification", REAL_VERIFICATION), \
                mock.patch.object(ship._guard, "run_guard", side_effect=lambda fn, *a, **kw: ([], "")):
            verdict = drv.task_gate_job(sd.RunGate("T001", True))()
        new, actions = sd.decide(drv.state, verdict, drv.cfg)
        if new.tasks["T001"].status == "gating":  # infrastructure alone: the check runs again, once
            self.assertEqual([type(a).__name__ for a in actions], ["Say", "RunGate"])
            new, _ = sd.decide(new, verdict, drv.cfg)
        return verdict, new.tasks["T001"]

    def test_infrastructure_asks_whoever_met_it(self):
        for gate, check in ((REFUSED, PASSES), (PASSES, REFUSED), (REFUSED, REFUSED), (PASSES, EARLY), (MIDDLE, PASSES), (PASSES, MIDDLE)):
            with self.subTest(gate=gate[:40], check=check[:40]):
                shutil.rmtree(self.wtpath("proxima-api"), ignore_errors=True)
                verdict, task = self.judged(gate, check)
                self.assertNotIn("code", verdict.checks, verdict.reason)
                self.assertEqual((task.status, task.code_reds), ("gated", 0), verdict.checks)

    def test_one_failure_is_one_check_when_the_gate_ran_the_verification(self):
        for body in (REFUSED, EARLY):
            with self.subTest(body=body[:40]):
                shutil.rmtree(self.wtpath("proxima-api"), ignore_errors=True)
                verdict, task = self.judged(body, PASSES, same=True)
                self.assertNotIn("code", verdict.checks, verdict.reason)
                self.assertEqual((task.status, task.code_reds), ("gated", 0), verdict.checks)

    def test_code_failures_count_even_beside_infrastructure(self):
        for gate, check in ((WRONG, PASSES), (PASSES, WRONG), (REFUSED, WRONG), (PASSES, TIMED_OUT_TEXT)):
            with self.subTest(gate=gate[:40], check=check[:40]):
                shutil.rmtree(self.wtpath("proxima-api"), ignore_errors=True)
                verdict, task = self.judged(gate, check)
                self.assertEqual((task.status, task.code_reds), ("pending", 1), verdict.checks)

    def test_a_verification_that_ran_no_test_is_red_but_proves_nothing(self):
        verdict, task = self.judged(PASSES, "x = 1\n")
        self.assertEqual((verdict.exit_code, verdict.checks), (1, ["unproven"]), verdict.reason)
        self.assertEqual((task.status, task.code_reds), ("pending", 0))


if __name__ == "__main__":
    unittest.main()
