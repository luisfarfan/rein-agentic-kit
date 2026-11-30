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
    report = os.environ["REIN_EXEC_REPORT"]
    assert report == os.environ["PROXIMA_EXEC_REPORT"]  # older runners still work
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

    def test_evidence_receipt_reports_fingerprint_cost(self):
        path = self.root / "receipt.json"
        receipt = {"state": "passed", "exit_code": 0, "queue_s": 0.12, "run_s": 0,
                   "evidence_key": "a" * 64, "reused": True,
                   "evidence": {"result": "hit", "fingerprint_s": 0.08, "recorded": False}}
        path.write_text(json.dumps(receipt))
        read = gate_execution.read_report(path, 0)
        self.assertEqual(read["fingerprintMs"], 80)
        self.assertEqual(read["evidenceResult"], "hit")
        receipt["evidence"]["recorded"] = True
        path.write_text(json.dumps(receipt))
        with self.assertRaisesRegex(ValueError, "invalid evidence diagnostics"):
            gate_execution.read_report(path, 0)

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

    def outside_runner(self):
        """The engine outside the repo (as a sibling harness's is): only its identity binds it."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        engine = Path(folder.name) / "engine.py"
        engine.write_text(RUNNER)
        self.config["runner"] = [sys.executable, str(engine)]
        self.config["cache"] = True  # the repo opts in to the governed cache
        # The cache and the gate log live under this test's root: not part of the tree being judged.
        (self.root / ".gitignore").write_text("cache/\nlogs/\n")
        return Path(folder.name), engine

    def test_a_governed_pass_is_reused_on_the_same_tree_engine_and_tools(self):
        outside, _engine = self.outside_runner()
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        command = "printf ran >> %s" % shlex.quote(str(outside / "counts"))
        for _ in range(2):
            code, result = self.gate({"test": command})
            self.assertEqual(code, 0, result)
        self.assertEqual((outside / "counts").read_text(), "ran", "the second gate was answered from the cache")
        self.assertTrue(result["report"]["results"]["test"].get("cached"))

    def test_without_the_opt_in_a_governed_pass_is_never_cached(self):
        outside, _engine = self.outside_runner()
        del self.config["cache"]
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        command = "printf ran >> %s" % shlex.quote(str(outside / "counts"))
        for _ in range(2):
            code, result = self.gate({"test": command})
            self.assertEqual(code, 0, result)
        self.assertEqual((outside / "counts").read_text(), "ranran")
        self.assertFalse(result["report"]["results"]["test"].get("cached"))

    def gate_with_inputs(self, commands, inputs, env=None):
        cfg = {"commands": commands, "gate": {"execution": self.config, "cacheInputs": inputs}}
        (self.root / "flow.config.json").write_text(json.dumps(cfg))
        result = subprocess.run([sys.executable, str(REIN), "gate", str(self.root), "--json"],
                                env={**os.environ, **(env or {})}, capture_output=True, text=True, check=False)
        return result.returncode, json.loads(result.stdout)

    def test_a_declared_ignored_input_that_changes_is_a_miss(self):
        outside, _engine = self.outside_runner()
        (self.root / ".gitignore").write_text("cache/\nlogs/\n.env.test\n")
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        command = "printf ran >> %s" % shlex.quote(str(outside / "counts"))
        inputs = {"files": [".env.test"]}
        (self.root / ".env.test").write_text("DB=a\n")
        for _ in range(2):
            self.assertEqual(self.gate_with_inputs({"test": command}, inputs)[0], 0)
        self.assertEqual((outside / "counts").read_text(), "ran", "unchanged inputs: a hit")
        (self.root / ".env.test").write_text("DB=b\n")
        code, result = self.gate_with_inputs({"test": command}, inputs)
        self.assertEqual(code, 0, result)
        self.assertEqual((outside / "counts").read_text(), "ranran", "a changed ignored input reruns")

    def test_a_declared_version_that_changes_is_a_miss(self):
        outside, _engine = self.outside_runner()
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        command = "printf ran >> %s" % shlex.quote(str(outside / "counts"))
        version = outside / "version"
        version.write_text("node 22.1\n")
        inputs = {"versions": ["cat %s" % shlex.quote(str(version))]}
        for _ in range(2):
            self.assertEqual(self.gate_with_inputs({"test": command}, inputs)[0], 0)
        self.assertEqual((outside / "counts").read_text(), "ran")
        version.write_text("node 22.2\n")
        self.assertEqual(self.gate_with_inputs({"test": command}, inputs)[0], 0)
        self.assertEqual((outside / "counts").read_text(), "ranran")
        # A version command that fails is never answered from the cache.
        inputs = {"versions": ["false"]}
        for _ in range(2):
            self.assertEqual(self.gate_with_inputs({"test": command}, inputs)[0], 0)
        self.assertEqual((outside / "counts").read_text(), "ranranranran")

    def test_another_engine_version_is_not_answered_from_the_cache(self):
        outside, engine = self.outside_runner()
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        command = "printf ran >> %s" % shlex.quote(str(outside / "counts"))
        self.assertEqual(self.gate({"test": command})[0], 0)
        engine.write_text(RUNNER + "\n# engine 2\n")
        code, result = self.gate({"test": command})
        self.assertEqual(code, 0, result)
        self.assertEqual((outside / "counts").read_text(), "ranran")
        self.assertFalse(result["report"]["results"]["test"].get("cached"))

    def test_another_tool_is_not_answered_from_the_cache(self):
        outside, _engine = self.outside_runner()
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        bin_dir = outside / "bin"
        bin_dir.mkdir()
        tool = bin_dir / "mytool"
        tool.write_text("#!/bin/sh\nprintf ran >> %s\n" % shlex.quote(str(outside / "counts")))
        tool.chmod(0o755)
        env = {"PATH": "%s:%s" % (bin_dir, os.environ.get("PATH", ""))}
        self.assertEqual(self.gate({"test": "mytool"}, env=env)[0], 0)
        tool.write_text(tool.read_text() + "# upgraded\n")
        os.utime(tool, ns=(time.time_ns(), time.time_ns() + 5_000_000_000))
        self.assertEqual(self.gate({"test": "mytool"}, env=env)[0], 0)
        self.assertEqual((outside / "counts").read_text(), "ranran")

    def test_a_queue_timeout_is_never_stored(self):
        outside, _engine = self.outside_runner()
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        command = "printf ran >> %s" % shlex.quote(str(outside / "counts"))
        code, _ = self.gate({"test": command}, env={"STATE": "queue_timeout"})
        self.assertEqual(code, 126)
        code, result = self.gate({"test": command})
        self.assertEqual(code, 0, result)
        self.assertFalse(result["report"]["results"]["test"].get("cached"))
        self.assertEqual((outside / "counts").read_text(), "ran")

    def test_only_a_completed_engine_pass_is_storable(self):
        ok = {"outcome": "ok", "exitCode": 0, "executionState": "passed"}
        self.assertEqual(gate_cache.storable_execution_pass(ok), "")
        self.assertEqual(gate_cache.storable_execution_pass(dict(ok, reusedEvidence=True, evidenceKey="a" * 64)), "")
        self.assertIn("unknown provenance", gate_cache.storable_execution_pass(dict(ok, reusedEvidence=True)))
        self.assertIn("passed with exit 0", gate_cache.storable_execution_pass({"outcome": "ok", "exitCode": 0}))
        self.assertIn("not a pass", gate_cache.storable_execution_pass(dict(ok, outcome="failed")))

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


    def test_plan_uses_the_tasks_own_exact_report_slot(self):
        clone = self.root / "product-clone"
        product = self.root / "product"
        subprocess.run(["git", "init", "-q", str(clone)], check=True)
        subprocess.run(["git", "-C", str(clone), "-c", "user.name=Test", "-c", "user.email=test@example.com",
                        "-c", "commit.gpgsign=false", "commit", "-qm", "fixture", "--allow-empty"], check=True)
        subprocess.run(["git", "-C", str(clone), "worktree", "add", "--quiet", "--detach", str(product)], check=True)
        command = shlex.join([sys.executable, str(self.runner)])
        (self.root / "flow.config.json").write_text(json.dumps({
            "gate": {"execution": {"slots": {"verification": "heavy"}}},
            "plan": {"source": "tasks-md", "path": "tasks.md", "repos": {"product": "product"}},
        }))
        (product / "flow.config.json").write_text(json.dumps({
            "commands": {"test": command},
            "gate": {"execution": {"queueTimeoutSeconds": 0.2, "slots": {"test": "report"}}},
        }))
        (self.root / "tasks.md").write_text(
            f"- [ ] T001 Probe\n  - Repo: product\n  - Verification: `{command}`\n")
        args = [sys.executable, str(REIN), "verify", str(self.root), "--plan", "--json"]
        run = subprocess.run(args, capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        result = json.loads(run.stdout)["results"]["T001"]
        self.assertEqual(result["executionState"], "passed")
        self.assertEqual(Path(result["root"]), product.resolve())
        self.assertTrue((product / "payload").exists())
        self.assertFalse((self.root / "payload").exists())

        (product / "payload").unlink()
        run = subprocess.run(args, env={**os.environ, "STATE": "queue_timeout"}, capture_output=True, text=True)
        self.assertEqual(run.returncode, 75, run.stdout + run.stderr)
        payload = json.loads(run.stdout)
        self.assertEqual((payload["waiting"], payload["unusable"]), (["T001"], []))
        self.assertFalse((product / "payload").exists())

        plan = self.root / "flow.config.json"
        config = json.loads(plan.read_text())
        config["plan"]["repos"] = {"product": "product-clone"}
        plan.write_text(json.dumps(config))
        run = subprocess.run(args, capture_output=True, text=True)
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        result = json.loads(run.stdout)["results"]["T001"]
        self.assertIn("linked Git worktree", result["reason"])
        self.assertFalse((clone / "payload").exists())

    def test_targeted_verification_forwards_only_canonical_arguments(self):
        config = {"slots": {"testOne": "report", "verification": "iteration"}}
        commands = {"testOne": "mise run test:one -- {target}"}
        mode = gate_execution.verification_slot(config, commands, "mise run test:one -- tests/test_a.py")
        self.assertEqual(mode, "testOne")
        compound = "mise run test:one -- tests/test_a.py && true"
        self.assertEqual(gate_execution.verification_slot(config, commands, compound), "verification")
        commands = {"testOne": "mise run test:one -- --include={target}"}
        command = "mise run test:one -- --include=src/a.spec.ts --include=src/b.spec.ts"
        self.assertEqual(gate_execution.verification_slot(config, commands, command), "testOne")

    def test_angular_affected_batches_use_their_declared_admission_contract(self):
        one = "printf 'small %s\\n' --include={target}"
        broad = "printf 'broad %s\\n' --include={target}"
        commands = {"test": "true", "testOne": one, "testAffected": broad}
        self.config["slots"].update(testOne="iteration", affected="heavy")
        resolved = {"root": str(self.root), "commands": commands,
                    "gate": {"affected": "angular", "angularIterationMax": 1, "execution": self.config}}
        targets = ["src/a.spec.ts", "src/b.spec.ts"]
        calls = []

        def capture(*args, execution, execution_slot, **kwargs):
            calls.append((execution_slot, gate_execution.admission(execution, execution_slot).profile))
            return verify.run_one(*args, execution=execution, execution_slot=execution_slot, **kwargs)

        for selected, expected in ((targets[:1], ("testOne", "iteration")), (targets, ("affected", "heavy"))):
            with patch.object(gate_run._affected.angular_impact, "source_targets", return_value=(selected, "", "")):
                plan = gate_run.plan(str(self.root), resolved, "task", changed=["src/changed.ts"])
            result = gate_run.run_steps(str(self.root), plan["steps"], lambda *_: 20,
                                        resolved=resolved, run=capture)["results"]["test"]
            self.assertEqual(calls.pop(), expected)
            self.assertEqual(result["executionState"], "passed", result)

        full = gate_run.plan(str(self.root), resolved, "integration")
        self.assertEqual(full["steps"], [("test", commands["test"], commands["test"])])
        self.assertEqual(verify.verify_commands(resolved, only={"testAffected"})["results"]["testAffected"]["outcome"],
                         verify.OUTCOME_SKIPPED)

    def test_broad_target_verification_preserves_report_only_contract(self):
        commands = {"testOne": "mise run test:one -- --include={target}",
                    "testAffected": "mise run test:affected:heavy -- --include={target}"}
        self.config["slots"].update(testOne="iteration", affected="report")
        command = "mise run test:affected:heavy -- --include=src/a.spec.ts --include=src/b.spec.ts"
        self.assertEqual(gate_execution.verification_slot(self.config, commands, command), "affected")
        self.assertEqual(gate_execution.verification_slot(self.config, commands, command + " && true"), "verification")
        for profile in (None, "iteration"):
            if profile is None:
                self.config["slots"].pop("affected")
            else:
                self.config["slots"]["affected"] = profile
            with self.subTest(profile=profile), self.assertRaisesRegex(ValueError, "non-iteration"):
                gate_execution.verification_slot(self.config, commands, command)

    def test_receipt_metadata_never_substitutes_for_a_pass(self):
        receipt = self.root / "report.json"
        values = {"state": "passed", "exit_code": 0, "queue_s": 0, "run_s": 0,
                  "evidence_key": "a" * 64, "reused": True}
        receipt.write_text(json.dumps(values))
        self.assertTrue(gate_execution.read_report(receipt, 0)["reusedEvidence"])
        receipt.write_text(json.dumps({**values, "run_s": 0.5}))
        with self.assertRaises(ValueError):
            gate_execution.read_report(receipt, 0)
        receipt.write_text(json.dumps({**values, "state": "failed", "exit_code": 1}))
        with self.assertRaises(ValueError):
            gate_execution.read_report(receipt, 1)


    def test_plan_requires_fresh_output_and_refuses_a_reused_report(self):
        fixture = """
import json, os
from pathlib import Path
expect_fresh = os.environ["PROXIMA_EXEC_FRESH"]
if not os.getenv("IGNORE_FRESH"):
    print("no tests ran")
Path(os.environ["PROXIMA_EXEC_REPORT"]).write_text(json.dumps({
    "state": "passed", "exit_code": 0, "queue_s": 0, "run_s": 0,
    "evidence_key": "a" * 64, "reused": bool(os.getenv("IGNORE_FRESH")),
}))
"""
        self.runner.write_text(fixture)
        command = shlex.join([sys.executable, str(self.runner)])
        execution = {"slots": {"test": "report"}}
        task = {"id": "T001", "verification": f"`{command}`"}
        with patch.dict(os.environ, {"IGNORE_FRESH": ""}):
            result = verify.verify_plan(str(self.root), [task], execution=execution, commands={"test": command})
        self.assertEqual(result["results"]["T001"]["outcome"], "proves_nothing")
        with patch.dict(os.environ, {"IGNORE_FRESH": "1"}):
            result = verify.verify_plan(str(self.root), [task], execution=execution, commands={"test": command})
        self.assertEqual(result["results"]["T001"]["outcome"], "not_invocable")
        self.assertFalse(result["allUsable"])


if __name__ == "__main__":
    unittest.main()
