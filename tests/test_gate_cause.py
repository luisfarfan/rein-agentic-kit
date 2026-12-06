"""A check that could not be invoked says why: REIN's reason, or the execution engine's, and the last
lines the runner printed (where a runner states its cause), in the text and in `--json`."""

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

NOISY = ("python3 -c \"import sys\n"
         "[print('startup noise %d' % i, flush=True) for i in range(40)]\n"
         "sys.stderr.write('engine refused: no capacity on host-7\\n')\n"
         "sys.exit(126)\"")


class Project(unittest.TestCase):
    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp(prefix="gate-cause-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.env = dict(os.environ, REIN_GATE_LOG_DIR=os.path.join(self.root, "logs"),
                        REIN_CACHE_DIR=os.path.join(self.root, "cache"))
        self.repo = os.path.join(self.root, "repo")
        os.makedirs(self.repo)

    def config(self, cfg):
        with open(os.path.join(self.repo, "flow.config.json"), "w") as fh:
            json.dump(cfg, fh)

    def gate(self, *args):
        proc = subprocess.run([sys.executable, REIN, "gate", self.repo, *args], capture_output=True, text=True,
                              env=self.env, timeout=60)
        return proc.returncode, proc.stdout


class TestCause(Project):
    def test_the_runners_last_line_is_printed_when_a_check_cannot_be_invoked(self):
        self.config({"commands": {"test": NOISY}})
        code, out = self.gate()
        self.assertEqual(code, 126, out)
        self.assertIn("engine refused: no capacity on host-7", out)
        self.assertIn("could not be invoked: test [not_invocable] (", out.replace("\n", " "))

    def test_json_carries_the_cause_on_the_result_and_in_the_reason(self):
        self.config({"commands": {"test": NOISY}})
        code, out = self.gate("--json")
        data = json.loads(out)
        self.assertEqual(code, 126)
        self.assertIn("engine refused: no capacity on host-7", data["report"]["results"]["test"]["cause"])
        self.assertIn("engine refused: no capacity on host-7", data["decision"]["reason"])

    def test_a_reason_the_engine_gave_without_an_execution_state_is_printed(self):
        self.config({"commands": {"test": "echo ok"}, "gate": {"execution": {"slots": {"test": "report"}}}})
        code, out = self.gate()
        self.assertEqual(code, 126, out)
        self.assertIn("no valid admission report", out)
        data = json.loads(self.gate("--json")[1])
        self.assertIn("no valid admission report", data["decision"]["reason"])

    def test_a_missing_binary_names_the_shell_s_complaint(self):
        self.config({"commands": {"test": "definitely-not-a-binary-xyz"}})
        code, out = self.gate()
        self.assertEqual(code, 126, out)
        self.assertIn("command not found or not executable", out)
        self.assertIn("definitely-not-a-binary-xyz", out)

    def test_a_red_check_has_no_cause(self):
        self.config({"commands": {"test": "echo 'FAILED x'; exit 1"}})
        code, out = self.gate("--json")
        self.assertEqual(code, 1)
        self.assertNotIn("cause", json.loads(out)["report"]["results"]["test"])


if __name__ == "__main__":
    unittest.main()
