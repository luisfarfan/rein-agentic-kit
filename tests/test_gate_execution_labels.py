"""`rein gate` tells an admitted command which plan change and task the run is for.

`REIN_EXEC_CHANGE` and `REIN_EXEC_TASK` are labels: always set on an admitted command ("" when the gate does
not know them), never on an unadmitted one, never part of the gate's env evidence."""
from __future__ import annotations

import _state  # noqa: F401  (isolates the drivers' state home)
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
REIN = ROOT / "plugins/rein/bin/rein"
sys.path.insert(0, str(ROOT / "plugins/rein/lib"))

import gate_execution  # noqa: E402
import ship  # noqa: E402
import ship_decide as sd  # noqa: E402
import ship_state as ss  # noqa: E402

# Records the labels it was given, then behaves as a passing admission runner in either form.
RUNNER = """
import json, os, subprocess, sys
from pathlib import Path

args = sys.argv[1:]
seen = {k: os.environ.get(k) for k in ("REIN_EXEC_CHANGE", "REIN_EXEC_TASK")}
Path(os.environ["LABELS_OUT"]).write_text(json.dumps(seen))
if args:
    flags, command = args[:args.index("--")], args[args.index("--") + 1:]
    report = flags[flags.index("--report") + 1]
    code = subprocess.call(command)
else:
    report, code = os.environ["REIN_EXEC_REPORT"], 0
Path(report).write_text(json.dumps({"state": "passed" if code == 0 else "failed", "exit_code": code,
                                    "queue_s": 0, "run_s": 0.01}))
print("1 passed in 0.01s")
sys.exit(code)
"""

PLAN = """# Change: billing-retry

- [ ] T003 Retry failed charges
  - Repo: api
"""


class GateLabelsTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.runner = self.root / "runner.py"
        self.runner.write_text(RUNNER)
        self.out = self.root / "labels.json"
        # A value inherited from the caller must never label this run.
        ambient = patch.dict(os.environ, {"REIN_CACHE_DIR": str(self.root / "cache"),
                                         "REIN_GATE_LOG_DIR": str(self.root / "logs"),
                                         "LABELS_OUT": str(self.out),
                                         "REIN_EXEC_CHANGE": "stale-change", "REIN_EXEC_TASK": "T999"})
        ambient.start()
        self.addCleanup(ambient.stop)

    def gate(self, *flags, plan=None, mode="report"):
        if mode == "report":
            execution = {"slots": {"test": "report"}}
            commands = {"test": shlex.join([sys.executable, str(self.runner)])}
        else:
            execution = {"runner": [sys.executable, str(self.runner)], "slots": {"test": "heavy"}}
            commands = {"test": "true"}
        (self.root / "flow.config.json").write_text(json.dumps({"commands": commands,
                                                                "gate": {"execution": execution}}))
        if plan is not None:
            (self.root / "tasks.md").write_text(plan)
        result = subprocess.run([sys.executable, str(REIN), "gate", str(self.root), "--json", *flags],
                                capture_output=True, text=True, check=False)
        return result

    def labels(self):
        return json.loads(self.out.read_text())

    def test_a_run_with_no_plan_gets_empty_labels(self):
        for mode in ("report", "runner"):
            with self.subTest(mode):
                result = self.gate(mode=mode)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(self.labels(), {"REIN_EXEC_CHANGE": "", "REIN_EXEC_TASK": ""})

    def test_a_plan_run_gets_the_change_and_no_task(self):
        result = self.gate(plan=PLAN)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        # Not named: the plan's own `# Change:` header, never the directory name.
        self.assertEqual(self.labels(), {"REIN_EXEC_CHANGE": "billing-retry", "REIN_EXEC_TASK": ""})
        result = self.gate("--change", "named-change")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.labels()["REIN_EXEC_CHANGE"], "named-change")

    def test_a_task_run_gets_the_change_and_the_task(self):
        for mode in ("report", "runner"):
            with self.subTest(mode):
                result = self.gate("--tier", "task", "--change", "billing-retry", "--task", "t003",
                                   plan=PLAN, mode=mode)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(self.labels(), {"REIN_EXEC_CHANGE": "billing-retry", "REIN_EXEC_TASK": "T003"})
                payload = json.loads(result.stdout)
                self.assertFalse(set(payload["report"]["env"]) & {"REIN_EXEC_CHANGE", "REIN_EXEC_TASK"})

    def test_labels_do_not_change_the_env_evidence(self):
        plain = json.loads(self.gate(plan=PLAN).stdout)["report"]
        tagged = json.loads(self.gate("--task", "T003", plan=PLAN).stdout)["report"]
        self.assertEqual(plain["envDigest"], tagged["envDigest"])
        self.assertEqual(plain["env"], tagged["env"])

    def test_a_task_the_plan_does_not_name_is_left_empty(self):
        result = self.gate("--task", "T042", plan=PLAN)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.labels()["REIN_EXEC_TASK"], "")
        self.assertIn("no task T042", result.stderr)

    def test_a_task_with_no_plan_here_is_the_callers(self):
        # A worker worktree of another repo has no plan: the driver's task id is what the gate knows.
        result = self.gate("--change", "billing-retry", "--task", "T003")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.labels(), {"REIN_EXEC_CHANGE": "billing-retry", "REIN_EXEC_TASK": "T003"})

    def test_a_malformed_task_is_a_usage_error(self):
        result = self.gate("--task", "fix login")
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("--task must be a plan task id", result.stdout)
        self.assertFalse(self.out.exists())

    def test_an_unadmitted_check_gets_no_labels(self):
        probe = self.root / "probe.py"
        probe.write_text("import json, os, sys\n"
                         "json.dump({k: os.environ.get(k) for k in ('REIN_EXEC_CHANGE', 'REIN_EXEC_TASK')},"
                         " open(os.environ['LABELS_OUT'], 'w'))\nprint('1 passed in 0.01s')\n")
        (self.root / "flow.config.json").write_text(json.dumps(
            {"commands": {"test": shlex.join([sys.executable, str(probe)])}}))
        result = subprocess.run([sys.executable, str(REIN), "gate", str(self.root), "--json", "--task", "T003"],
                                env={k: v for k, v in os.environ.items() if not k.startswith("REIN_EXEC_")},
                                capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.labels(), {"REIN_EXEC_CHANGE": None, "REIN_EXEC_TASK": None})


class InvocationLabelsTest(unittest.TestCase):
    def test_both_forms_always_carry_both_labels(self):
        report = Path("/tmp/r.json")
        delegated = gate_execution.Admission(None, "report", 1.0)
        runner = gate_execution.Admission(("run",), "heavy", 1.0)
        for admitted in (delegated, runner):
            _cmd, env = admitted.invocation("true", 5.0, report)
            self.assertEqual((env["REIN_EXEC_CHANGE"], env["REIN_EXEC_TASK"]), ("", ""))
            _cmd, env = admitted.invocation("true", 5.0, report, gate_execution.labels("c", "T001"))
            self.assertEqual((env["REIN_EXEC_CHANGE"], env["REIN_EXEC_TASK"]), ("c", "T001"))
        _cmd, env = delegated.invocation("true", 5.0, report)
        self.assertEqual(set(env), {"REIN_EXEC_REPORT", "REIN_EXEC_QUEUE_TIMEOUT", "REIN_EXEC_RUN_TIMEOUT",
                                    "REIN_EXEC_CHANGE", "REIN_EXEC_TASK"})


class ShipPassesTheTaskTest(unittest.TestCase):
    def test_default_gate_runner_passes_the_task(self):
        seen = {}

        def fake_run(argv, **kw):
            seen["argv"] = argv
            return subprocess.CompletedProcess(argv, 0, "{}", "")
        with patch.object(ship.subprocess, "run", fake_run):
            ship.default_gate_runner("/wt", 900, tier="task", change="c", task="T003")
            self.assertEqual(seen["argv"][seen["argv"].index("--task") + 1], "T003")
            ship.default_gate_runner("/wt", 900)
            self.assertNotIn("--task", seen["argv"])

    def test_the_drivers_task_gate_names_its_task(self):
        calls = []

        def runner(path, timeout=900.0, **kw):
            calls.append((kw.get("change"), kw.get("task")))
            return 0, json.dumps({"decision": {"decision": "green", "reason": "ok"}, "report": {"results": {}}})
        with patch.object(ship._guard, "run_guard", lambda *a, **k: ([], "")), \
                tempfile.TemporaryDirectory() as wt:
            drv = ship._Driver.__new__(ship._Driver)
            drv.state = ss.ShipState(change="c", plan_path="")
            drv.state.tasks["T003"] = ss.TaskState(id="T003", repo="api", deps=[], human_review=False,
                                                   verification="", type="implementation",
                                                   status="gating", dispatch_id="d1")
            drv.state.worktree_paths = {"api": wt}
            drv.ctx, drv.cfg, drv.gate_runner = ({"repos": {"api": {"worktreeBaseRef": "origin/main"}}},
                                                 sd.ShipConfig(), runner)
            drv.say = lambda *_: None
            drv.gate_log_path = lambda: ""
            drv.root_protected = lambda: []
            drv.worktree_env = lambda repo, path: {}
            drv.run_gate(sd.RunGate("T003"))
        self.assertEqual(calls, [("c", "T003")])


if __name__ == "__main__":
    unittest.main()
