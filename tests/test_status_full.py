"""`rein status` and what a plan's `Verification [full]:` lines owe, and a deferred task-tier test.

Pinned: a `[full]` command is covered only by an attestation of that exact command on the current tree;
with a declared certifier it is deferred to it (not observed); otherwise it is owed, and the exit is 1
and names it. A plan with no `[full]` line leaves the status exactly as it was.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REIN = os.path.join(os.path.dirname(HERE), "plugins", "rein", "bin", "rein")
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "plugins", "rein", "lib"))

import gate  # noqa: E402
import gate_log  # noqa: E402
import status  # noqa: E402
from test_review_coverage import commit, write  # noqa: E402
from test_status import Project, slot  # noqa: E402

PLAN = """# Change
- [ ] T001 first
  - Verification: `pytest tests/a.py`
  - Verification [full]: `pnpm validate`
- [ ] T002 second
  - Verification [full]: `pnpm   validate`
  - Verification [full]: `make e2e`
"""


class Owed(Project):
    def review(self, **kw):
        files = [f for f in ("a.py", "tasks.md", "flow.config.json") if os.path.exists(os.path.join(self.root, f))]
        return gate.record_review(self.root, "demo", "APPROVED", files, [], "rev", base="main", **kw)

    def setUp(self):
        super().setUp()
        write(self.root, "tasks.md", PLAN)
        commit(self.root, "plan")
        self.review()

    def full(self, **kw):
        return self.collect(**kw).get("fullVerification")

    def test_without_attestation_each_command_is_owed_once_and_the_exit_is_1(self):
        self.log(slots=[slot()])
        result = self.collect()
        self.assertEqual([(c["command"], c["state"]) for c in result["fullVerification"]["commands"]],
                         [("pnpm validate", "owed"), ("make e2e", "owed")])
        self.assertEqual((result["fullVerification"]["state"], result["exit"], result["stands"]), ("owed", 1, False))
        self.assertIn("owed: pnpm validate", status.render(result))
        self.assertIn("owed: make e2e", status.render(result))

    def test_a_gate_slot_that_ran_the_exact_command_on_this_tree_covers_it(self):
        self.log(slots=[slot(), dict(slot(), slot="verify", command="pnpm  validate")])
        full = self.full()
        self.assertEqual([(c["command"], c["state"]) for c in full["commands"]],
                         [("pnpm validate", "covered"), ("make e2e", "owed")])
        self.assertEqual(full["state"], "owed")

    def test_a_deferred_command_the_repo_gate_ran_covers_it(self):
        self.log(deferredRun=["exit 0 $ pnpm validate", "exit 0 $ make e2e"])
        result = self.collect()
        self.assertEqual(result["fullVerification"]["state"], "covered")
        self.assertEqual((result["exit"], result["stands"]), (0, True))
        self.assertEqual(result["fullVerification"]["commands"][0]["provenance"], "local")

    def test_a_failed_deferred_command_does_not_cover_it(self):
        self.log(deferredRun=["exit 1 $ pnpm validate", "exit 0 $ make e2e"])
        self.assertEqual(self.full()["commands"][0]["state"], "owed")

    def test_a_command_reused_from_a_gate_step_covers_it(self):
        self.log(deferredReused=["pnpm validate: reused gate step test"], deferredRun=["exit 0 $ make e2e"])
        self.assertEqual(self.full()["state"], "covered")

    def test_evidence_of_another_tree_covers_nothing(self):
        self.log(deferredRun=["exit 0 $ pnpm validate", "exit 0 $ make e2e"])
        write(self.root, "b.py", "# edited after the gate\n")
        self.assertEqual(self.full()["state"], "owed")

    def test_a_declared_certifier_makes_it_deferred_not_covered(self):
        write(self.root, "flow.config.json", json.dumps({"commands": {"test": "true"},
                                                          "gate": {"integrationReady": ["scripts/ready"]}}))
        commit(self.root, "config")
        self.review()
        self.log()
        result = self.collect()
        self.assertEqual([c["state"] for c in result["fullVerification"]["commands"]], ["deferred", "deferred"])
        self.assertEqual(result["fullVerification"]["commands"][0]["to"], "gate.integrationReady")
        self.assertEqual(result["exit"], 1)

    def test_a_plan_without_full_lines_leaves_the_status_unchanged(self):
        write(self.root, "tasks.md", "# Change\n- [ ] T001 first\n  - Verification: `pytest`\n")
        commit(self.root, "plan2")
        self.review()
        self.log()
        result = self.collect()
        self.assertNotIn("fullVerification", result)
        self.assertNotIn("[full]", status.render(result))
        self.assertEqual((result["exit"], result["stands"]), (0, True))

    def test_no_plan_at_all_is_unchanged_too(self):
        os.remove(os.path.join(self.root, "tasks.md"))
        commit(self.root, "no plan")
        self.review()
        self.log()
        self.assertNotIn("fullVerification", self.collect())

    def test_another_repos_full_line_is_not_this_repos(self):
        write(self.root, "tasks.md",
              "# Change\n- [ ] T001 a\n  - Repo: elsewhere\n  - Verification [full]: `other validate`\n")
        commit(self.root, "plan3")
        self.review()
        self.log()
        self.assertNotIn("fullVerification", self.collect())

    def test_the_command_exits_1_and_names_the_owed_command(self):
        self.log()
        res = subprocess.run([sys.executable, REIN, "status", self.root, "--change", "demo"],
                             capture_output=True, text=True)
        self.assertEqual(res.returncode, 1)
        self.assertIn("[full] verification: owed", res.stdout)
        self.assertIn("pnpm validate", res.stdout)

    def test_status_still_writes_nothing(self):
        self.log()
        before = self.snapshot()
        self.collect()
        self.assertEqual(self.snapshot(), before)


class DeferredTaskTest(Project):
    """What `gate.taskTest: deferred` records is read by status as a deferral, never a pass."""

    def test_a_slot_left_to_the_full_gate_is_a_deferred_verification(self):
        report = {"results": {"lint": {"slot": "lint", "outcome": "ok", "exitCode": 0},
                              "test": {"slot": "test", "outcome": "skipped", "exitCode": None, "command": "",
                                       "deferred": {"command": "pytest -q", "to": "the full gate",
                                                    "key": "verificationDeferred"}}}, "tier": "task"}
        entry = dict(gate_log.summarize(report), kind="gate", exit=0)
        gate_log.append(gate_log.root_log_path(self.root), entry, root=self.root)
        v = self.collect()["verification"]
        self.assertEqual((v["state"], v["deferred"]), ("deferred", ["pytest -q"]))
        self.assertIn("left to a certification", v["reason"])

    def test_a_slot_left_to_the_integration_certifier_is_certification_owned(self):
        report = {"results": {"test": {"slot": "test", "outcome": "skipped", "exitCode": None,
                                       "deferred": {"command": "pytest -q", "to": "gate.integrationReady",
                                                    "key": "certificationOwns"}}}}
        entry = gate_log.summarize(report)
        self.assertEqual(entry["certificationOwns"], ["pytest -q"])
        self.assertNotIn("verificationDeferred", entry)

    def test_a_report_with_no_deferred_slot_summarizes_as_before(self):
        entry = gate_log.summarize({"results": {"test": {"slot": "test", "outcome": "ok", "exitCode": 0}}})
        self.assertEqual(sorted(entry), ["slots"])
        self.assertEqual(entry["slots"], [{"slot": "test", "cached": False, "outcome": "ok", "exitCode": 0}])


if __name__ == "__main__":
    unittest.main()
