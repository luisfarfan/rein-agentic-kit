"""Admission runner integration uses an explicit sidecar and preserves coverage."""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
REIN = ROOT / "plugins/rein/bin/rein"
sys.path.insert(0, str(ROOT / "plugins/rein/lib"))

import gate_cache  # noqa: E402
import gate_execution  # noqa: E402
import gate_run  # noqa: E402
import ship  # noqa: E402
import verify  # noqa: E402

RUNNER = """
import json, os, subprocess, sys, time
from pathlib import Path

args = sys.argv[1:]
if args:
    flags, command = args[:args.index("--")], args[args.index("--") + 1:]
    report = flags[flags.index("--report") + 1]
    queue_budget = float(flags[flags.index("--queue-timeout") + 1])
    run_budget = float(flags[flags.index("--run-timeout") + 1])
else:
    report = os.environ["PROXIMA_EXEC_REPORT"]
    queue_budget = float(os.environ["PROXIMA_EXEC_QUEUE_TIMEOUT"])
    run_budget = float(os.environ["PROXIMA_EXEC_RUN_TIMEOUT"])
    command = ["sh", "-c", "touch payload; exit 0"]

queue_s = 0.1
mode = os.environ.get("STATE", "pass")
if mode == "queue_timeout":
    time.sleep(queue_budget)
    state, code, run_s = "queue_timeout", 75, 0
elif mode == "run_timeout":
    state, code, run_s = "run_timeout", 124, run_budget
else:
    time.sleep(queue_s)
    code = subprocess.call(command)
    state, run_s = ("passed" if code == 0 else "failed"), 0.01
Path(report).write_text(json.dumps({"state": state, "exit_code": code, "queue_s": queue_s, "run_s": run_s}))
sys.exit(code)
"""


class GateExecutionTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.runner = self.root / "runner.py"
        self.runner.write_text(RUNNER)
        self.config = {"runner": [sys.executable, str(self.runner)],
                       "queueTimeoutSeconds": 0.2, "slots": {"test": "heavy"}}
        ambient = patch.dict(os.environ, {"REIN_CACHE_DIR": str(self.root / "cache"),
                                         "REIN_GATE_LOG_DIR": str(self.root / "logs")})
        ambient.start()
        self.addCleanup(ambient.stop)

    def gate(self, commands, *flags, env=None, config=None):
        cfg = {"commands": commands, "gate": {"execution": self.config if config is None else config}}
        (self.root / "flow.config.json").write_text(json.dumps(cfg))
        result = subprocess.run([sys.executable, str(REIN), "gate", str(self.root), "--json", *flags],
                                env={**os.environ, **(env or {})}, capture_output=True, text=True, check=False)
        try:
            return result.returncode, json.loads(result.stdout)
        except ValueError:
            self.fail(result.stdout + result.stderr)

    def test_queue_is_separate_from_run_budget(self):
        code, payload = self.gate({"test": "touch payload"}, "--timeout", "0.05")
        self.assertEqual(code, 0, payload)
        result = payload["report"]["results"]["test"]
        self.assertEqual(result["queueMs"], 100)
        self.assertEqual(result["runMs"], 10)
        self.assertEqual(result["executionState"], "passed")
        self.assertGreater(result["elapsedMs"], 100)

    def test_queue_timeout_is_setup_and_payload_never_runs(self):
        code, payload = self.gate({"test": "touch payload"}, env={"STATE": "queue_timeout"})
        self.assertEqual(code, 126, payload)
        result = payload["report"]["results"]["test"]
        self.assertEqual(result["outcome"], "not_invocable")
        self.assertEqual(result["executionState"], "queue_timeout")
        self.assertEqual(result["runMs"], 0)
        self.assertFalse((self.root / "payload").exists())

    def test_run_timeout_preserves_existing_gate_outcome(self):
        code, payload = self.gate({"test": "exit 0"}, env={"STATE": "run_timeout"})
        self.assertEqual(code, 126, payload)
        result = payload["report"]["results"]["test"]
        self.assertEqual(result["outcome"], "timeout")
        self.assertEqual(result["executionState"], "run_timeout")

    def test_delegated_gate_receives_budgets_and_needs_report(self):
        self.config["slots"]["test"] = "report"
        command = shlex.join([sys.executable, str(self.runner)])
        code, payload = self.gate({"test": command})
        self.assertEqual(code, 0, payload)
        self.assertTrue((self.root / "payload").exists())
        code, payload = self.gate({"test": "true"})
        self.assertEqual(code, 126, payload)
        self.assertIn("no valid admission report", payload["report"]["results"]["test"]["error"])

    def test_delegated_report_must_agree_with_the_command_exit(self):
        self.config["slots"]["test"] = "report"
        command = shlex.join([sys.executable, str(self.runner)]) + "; exit 1"
        code, payload = self.gate({"test": command}, env={"STATE": "queue_timeout"})
        self.assertEqual(code, 126, payload)
        result = payload["report"]["results"]["test"]
        self.assertNotIn("executionState", result)
        self.assertIn("disagrees with command exit", result["error"])

    def test_missing_wrapper_fails_before_payload(self):
        self.config["runner"] = []
        code, payload = self.gate({"test": "touch payload"})
        self.assertEqual(code, 126, payload)
        self.assertFalse((self.root / "payload").exists())

    def test_generated_affected_test_cannot_bypass_declared_runner(self):
        commands = {"test": "touch full"}
        resolved = {"commands": commands, "gate": {"execution": self.config}}
        report = gate_run.run_steps(str(self.root), [("test", "touch payload", "vitest related {files}")],
                                    lambda *_: 1, resolved=resolved)
        self.assertEqual(report["results"]["test"]["outcome"], "not_invocable", report)
        self.assertFalse((self.root / "payload").exists())

    def test_history_uses_run_duration_and_governed_pass_is_not_reused(self):
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        for _ in range(2):
            code, result = self.gate({"test": "printf ran >> counts"})
            self.assertEqual(code, 0, result)
        repo = self.root.name
        self.assertEqual(gate_cache.recent_passes(repo, "test", "printf ran >> counts"), [0.01, 0.01])
        self.assertEqual((self.root / "counts").read_text(), "ranran")
        self.assertFalse(result["report"]["results"]["test"].get("cached"))

    def test_outer_bound_covers_queue_and_prepare(self):
        cfg = {"commands": {"test": "true"}, "gate": {"execution": self.config, "prepare": "true"}}
        (self.root / "flow.config.json").write_text(json.dumps(cfg))
        expected = 2 * 21 + 0.2 + gate_execution.WATCHDOG_GRACE
        self.assertAlmostEqual(ship.gate_outer_bound(str(self.root), True, 21), expected)

    def test_integration_and_release_preserve_legacy_full_coverage(self):
        commands = {"test": "true", "testIntegration": "touch released"}
        code, payload = self.gate(commands, "--tier", "integration")
        self.assertEqual(code, 0, payload)
        self.assertFalse((self.root / "released").exists())
        for tier in ("release", "full"):
            code, payload = self.gate(commands, "--tier", tier)
            self.assertEqual(code, 0, payload)
            self.assertTrue((self.root / "released").exists())
            (self.root / "released").unlink()

    def test_explicit_cancellation_kills_command(self):
        cancelled = threading.Event()
        timer = threading.Timer(0.1, cancelled.set)
        timer.start()
        self.addCleanup(timer.cancel)
        started = time.monotonic()
        result = verify.run_one("verification", "sleep 2; touch payload", str(self.root), cancel=cancelled)
        self.assertEqual(result.outcome, verify.OUTCOME_NOT_INVOCABLE)
        self.assertLess(time.monotonic() - started, 1.5)
        self.assertFalse((self.root / "payload").exists())


if __name__ == "__main__":
    unittest.main()
