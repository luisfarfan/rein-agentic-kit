"""A task's gate scope comes from its criterion, not from its type alone.

`Type: verification` used to run the default gate (every slot: build, testIntegration) and never
its own Verification. Now: its Verification plus the task tier, render demand kept; the full gate
only on `Gate: full` or when the Verification is the repo's full verify.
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

import plan  # noqa: E402
import plan_check  # noqa: E402
import ship  # noqa: E402
import ship_state as ss  # noqa: E402

REIN = os.path.join(os.path.dirname(HERE), "plugins", "rein", "bin", "rein")


def task(type_="implementation", verification="`pnpm test`", gate=""):
    return ss.TaskState(id="T1", repo="api", deps=[], human_review=False, verification=verification,
                        type=type_, gate=gate)


class Scope(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_an_implementation_task_runs_the_task_tier(self):
        self.assertEqual(ship.gate_scope(task(), "", "abc"), ({"tier": "task", "base": "abc"}, ""))

    def test_a_verification_task_runs_the_task_tier_with_the_render_demand(self):
        options, why = ship.gate_scope(task("verification"), "", "abc")
        self.assertEqual(options, {"tier": "task", "base": "abc", "keep_policy": True})
        self.assertIn("verification task", why)

    def test_gate_full_runs_every_slot(self):
        self.assertEqual(ship.gate_scope(task("verification", gate="full"), "", "abc")[0], {})
        self.assertEqual(ship.gate_scope(task(gate="Full"), "", "abc"), ({"tier": "full"}, "Gate: full in the plan"))

    def test_an_unknown_gate_value_never_runs_less(self):
        options, why = ship.gate_scope(task(gate="complete"), "", "abc")
        self.assertEqual(options, {"tier": "full"})
        self.assertIn("unrecognised", why)

    def test_the_repo_full_verify_runs_the_full_gate(self):
        with open(os.path.join(self.tmp.name, "flow.config.json"), "w", encoding="utf-8") as fh:
            json.dump({"gate": {"fullVerify": ["mise run verify"]}}, fh)
        options, why = ship.gate_scope(task("verification", "`mise run  verify`"), self.tmp.name, "abc")
        self.assertEqual(options, {})
        self.assertIn("gate.fullVerify", why)
        options, _ = ship.gate_scope(task("verification", "`mise run test:one x`"), self.tmp.name, "abc")
        self.assertEqual(options["tier"], "task")


class PlanField(unittest.TestCase):
    TEXT = ("- [ ] T001 Check it\n  - Type: verification\n  - Gate: full\n  - Verification: `x`\n"
            "- [ ] T002 Other\n  - Gate: everything\n  - Verification: `y`\n")

    def test_it_is_parsed_and_carried_into_the_ship_state(self):
        tasks = plan.parse_tasks_md(self.TEXT)
        self.assertEqual(tasks[0]["gate"], "full")
        state = ss.from_plan({"tasks": tasks}, "api")
        self.assertEqual(state.tasks["T001"].gate, "full")

    def test_a_plan_without_it_keeps_its_shape(self):
        self.assertNotIn("gate", plan.parse_tasks_md("- [ ] T001 a\n  - Verification: `x`\n")[0])

    def test_plan_check_flags_an_unknown_value(self):
        found = [f for f in plan_check.mechanical_findings(self.TEXT) if f.get("classId") == "plan field"]
        self.assertEqual([f["taskId"] for f in found], ["T002"])
        self.assertEqual(found[0]["severity"], "IMPORTANT")


class RenderDemandKept(unittest.TestCase):
    def test_keep_policy_keeps_the_render_demand_on_the_task_tier(self):
        with tempfile.TemporaryDirectory() as root:
            with open(os.path.join(root, "flow.config.json"), "w", encoding="utf-8") as fh:
                json.dump({"commands": {"lint": "true"}, "verify": {"mode": "rendered"}}, fh)
            env = dict(os.environ, REIN_CACHE_DIR=os.path.join(root, ".cache"),
                       REIN_GATE_LOG_DIR=os.path.join(root, ".log"))

            def gate(*flags):
                return subprocess.run([sys.executable, REIN, "gate", root, "--json", "--tier", "task", *flags],
                                      capture_output=True, text=True, env=env).returncode
            self.assertEqual(gate(), 0)
            self.assertEqual(gate("--keep-policy"), 126, "a render is required and none was recorded")


if __name__ == "__main__":
    unittest.main()
