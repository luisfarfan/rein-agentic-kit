"""`rein plan --check`: a Verification that is the repo's own full verification is IMPORTANT, never BLOCKING.

Ship defers a candidate-level command (gate.fullVerify, commands.test, commands.build) to one run per
repo, so the task needs a targeted check of its own."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REIN = os.path.join(os.path.dirname(HERE), "plugins", "rein", "bin", "rein")
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "plugins", "rein", "lib"))

import plan_check  # noqa: E402

PLAN = """# Change: demo

- [ ] T001 Cap the discount
  - Verification: `mise run verify`
  - Acceptance:
    - the cap holds
- [ ] T002 Show it
  - Verification: `pytest tests/test_show.py && pnpm build`
  - Acceptance:
    - it shows
- [ ] T003 Fix the label
  - Verification: `pytest tests/test_label.py`
  - Acceptance:
    - the label is right
- [x] T004 Done already
  - Verification: `mise run test`
  - Acceptance:
    - done
- [ ] T005 Prose
  - Verification: run the whole suite and look
  - Acceptance:
    - ok
"""


class Candidate(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = os.path.join(self.tmp, "proj")
        os.makedirs(self.root)
        subprocess.run(["git", "init", "-q", self.root], check=True)
        for rel in ("tests/test_show.py", "tests/test_label.py"):
            os.makedirs(os.path.join(self.root, "tests"), exist_ok=True)
            open(os.path.join(self.root, rel), "w").close()
        self.config({"commands": {"test": "mise run test", "build": "pnpm build"},
                     "gate": {"fullVerify": ["mise run verify"]}})
        self.plan = os.path.join(self.root, "tasks.md")
        with open(self.plan, "w", encoding="utf-8") as fh:
            fh.write(PLAN)

    def config(self, cfg):
        with open(os.path.join(self.root, "flow.config.json"), "w", encoding="utf-8") as fh:
            json.dump(cfg, fh)

    def findings(self):
        return plan_check.candidate_findings(PLAN, self.root)

    def test_each_pending_task_with_a_candidate_level_command_gets_an_important_finding(self):
        found = self.findings()
        self.assertEqual([f["taskId"] for f in found], ["T001", "T002"])
        self.assertEqual({f["severity"] for f in found}, {"IMPORTANT"})
        self.assertEqual(
            found[0]["text"],
            "T001: Verification `mise run verify` is candidate-level (gate.fullVerify / commands.test / "
            "commands.build): Ship runs it once per repo on the integrated candidate, or leaves it to the "
            "certification. Give the task a targeted check (testOne or the affected tests) as its own evidence.")

    def test_it_never_stops_the_run(self):
        decision = plan_check.decide_plan_check(self.findings())
        self.assertEqual((decision["decision"], decision["blocking"]), (plan_check.DECISION_CONTINUE, []))

    def test_no_such_command_configured_no_finding(self):
        self.config({})
        self.assertEqual([f["taskId"] for f in self.findings()], [])

    def test_a_repo_that_cannot_be_found_is_not_judged_by_another_repos_config(self):
        text = PLAN.replace("- [ ] T001 Cap the discount\n", "- [ ] T001 Cap the discount\n  - Repo: elsewhere\n")
        self.assertEqual([f["taskId"] for f in plan_check.candidate_findings(text, self.root)], ["T002"])

    def test_the_cli_reports_it_and_exits_zero_under_gate(self):
        out = subprocess.run([sys.executable, REIN, "plan", "--plan", self.plan, "--gate", "--root", self.root],
                             capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stdout)
        payload = json.loads(out.stdout)
        texts = [f["text"] for f in payload["findings"] if f.get("classId") == plan_check.CANDIDATE_CLASS]
        self.assertEqual(len(texts), 2)
        self.assertEqual(payload["decision"], "continue")


if __name__ == "__main__":
    unittest.main()
