"""The core never imports the driver.

The driver (Orca, Ship, Quick) imports the core as a library; the core must run without it.
Every import is collected, including the lazy ones inside functions, because that is where
the boundary was crossed (`verify` imported `ship` inside a function).
"""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIB = os.path.join(REPO, "plugins", "rein", "lib")
BIN = os.path.join(REPO, "plugins", "rein", "bin", "rein")
sys.path.insert(0, LIB)

CORE = ("detect plan plan_check gate gate_run gate_cache gate_env gate_execution gate_log verify affected "
        "angular_impact failure_triage integration_ready evidence delivery verification_scope tmproot "
        "migrate_config version status gate_declared project_brief gitcmd risk").split()
DRIVER = ("ship ship_decide ship_done ship_state ship_answer ship_watch quick quick_driver quick_inbox "
          "orca_client quota lanes worker_leases startup_dialog launch_profile run_events guard serve routing "
          "roles impact token_report usage_report").split()


def imported_modules(path: str) -> set:
    with open(path, encoding="utf-8") as fh:
        tree = ast.parse(fh.read(), path)
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            found.add(node.module.split(".")[0])
    return found


class TestCoreBoundary(unittest.TestCase):
    def test_the_lists_name_real_modules_and_do_not_overlap(self):
        on_disk = {n[:-3] for n in os.listdir(LIB) if n.endswith(".py")}
        self.assertEqual(set(CORE) - on_disk, set())
        self.assertEqual(set(DRIVER) - on_disk, set())
        self.assertEqual(set(CORE) & set(DRIVER), set())

    def test_no_core_module_imports_a_driver_module(self):
        crossings = {}
        for name in CORE:
            bad = imported_modules(os.path.join(LIB, name + ".py")) & set(DRIVER)
            if bad:
                crossings[name] = sorted(bad)
        self.assertEqual(crossings, {}, "core modules must not import the driver")


# Loads bin/rein as a module, runs one command in-process, and reports which driver modules
# ended up imported. In a subprocess: this test process has long since imported them all.
PROBE = """
import importlib.machinery, importlib.util, io, contextlib, json, sys
bin_path, drivers, argv = sys.argv[1], sys.argv[2].split(), sys.argv[3:]
loader = importlib.machinery.SourceFileLoader("rein_cli_probe", bin_path)
spec = importlib.util.spec_from_file_location("rein_cli_probe", bin_path, loader=loader)
cli = importlib.util.module_from_spec(spec)
loader.exec_module(cli)
loaded_at_start = sorted(set(drivers) & set(sys.modules))
with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
    code = cli.main(argv)
print(json.dumps({"code": code, "start": loaded_at_start, "after": sorted(set(drivers) & set(sys.modules))}))
"""


class TestCoreCommandsLoadNoDriver(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.realpath(self.tmp.name)
        subprocess.run(["git", "init", "-q", self.root], check=True)
        with open(os.path.join(self.root, "tasks.md"), "w", encoding="utf-8") as fh:
            fh.write("# Tasks\n\n- [ ] T001 Do it\n  - Verification: `true`\n")
        self.home = os.path.join(self.root, "home")
        os.makedirs(self.home)

    def run_probe(self, *argv):
        env = dict(os.environ, HOME=self.home, REIN_GATE_LOG_DIR=os.path.join(self.root, "gatelog"))
        proc = subprocess.run([sys.executable, "-c", PROBE, BIN, " ".join(DRIVER), *argv],
                              capture_output=True, text=True, cwd=self.root, env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def test_loading_the_cli_imports_no_driver_module(self):
        self.assertEqual(self.run_probe("--version")["start"], [])

    def test_core_commands_never_import_a_driver_module(self):
        plan = os.path.join(self.root, "tasks.md")
        for argv in (("detect", self.root), ("doctor", self.root), ("doctor", self.root, "--json"),
                     ("env", self.root), ("gate-log", self.root), ("gate-log", self.root, "--change", "demo"),
                     ("tasks", self.root), ("plan-check", self.root), ("plan-check", plan),
                     ("context", self.root), ("review", self.root), ("verify", self.root),
                     ("gate", self.root), ("status", self.root), ("status", self.root, "--json")):
            with self.subTest(argv=argv[0] + " " + " ".join(a for a in argv[1:] if a != self.root)):
                found = self.run_probe(*argv)
                self.assertEqual(found["after"], [], "%s imported a driver module" % argv[0])

    def test_a_driver_command_still_loads_its_module_on_first_use(self):
        found = self.run_probe("role", "reviewer")  # `roles` is a driver module
        self.assertIn("roles", found["after"])

    def test_the_lazy_modules_read_and_write_through(self):
        import importlib.machinery
        import importlib.util
        loader = importlib.machinery.SourceFileLoader("rein_cli_lazy", BIN)
        spec = importlib.util.spec_from_file_location("rein_cli_lazy", BIN, loader=loader)
        cli = importlib.util.module_from_spec(spec)
        loader.exec_module(cli)
        import ship
        self.assertIs(cli._ship.run_ship, ship.run_ship)
        saved = ship.run_ship
        try:
            cli._ship.run_ship = lambda: 7
            self.assertEqual(ship.run_ship(), 7)
        finally:
            ship.run_ship = saved


class TestSharedRulesStayOneRule(unittest.TestCase):
    """What the core now owns for itself must give the answers the driver gave."""

    def test_gate_timeout_is_one_rule(self):
        import gate_run
        import ship_decide
        for cfg in ({}, {"ship": {}}, {"ship": {"gateTimeoutSeconds": 600}}, {"ship": {"gateTimeoutSeconds": 12.5}},
                    {"ship": {"gateTimeoutSeconds": 0}}, {"ship": {"gateTimeoutSeconds": -3}},
                    {"ship": {"gateTimeoutSeconds": True}}, {"ship": {"gateTimeoutSeconds": "9"}},
                    {"ship": {"gateTimeoutSeconds": float("inf")}}, {"ship": []}, None):
            self.assertEqual(ship_decide.ShipConfig.from_flow_config(cfg).gate_timeout_seconds,
                             gate_run.gate_timeout_seconds(cfg), cfg)
        self.assertEqual(gate_run.gate_timeout_seconds({}), 900.0)
        self.assertEqual(gate_run.gate_timeout_seconds({"ship": {"gateTimeoutSeconds": 600}}), 600)

    def test_the_ship_state_path_is_one_rule(self):
        import gate_log
        import ship_state
        for change in ("add-cart", "a/b", "..", ".", "", "x y!"):
            self.assertEqual(ship_state.state_path("/r", change), gate_log.ship_state_path("/r", change))
        self.assertEqual(gate_log.ship_state_path("/r", "add-cart"),
                         os.path.join("/r", ".rein", "ship", "add-cart.json"))

    def test_doctor_reads_the_ledger_like_token_report(self):
        import importlib.machinery
        import importlib.util
        import token_report
        with tempfile.TemporaryDirectory() as home:
            old = os.environ.get("HOME")
            os.environ["HOME"] = home
            self.addCleanup(lambda: os.environ.__setitem__("HOME", old) if old is not None else os.environ.pop("HOME", None))
            folder = os.path.join(home, ".claude", "rein")
            os.makedirs(folder)
            with open(os.path.join(folder, "runs.jsonl"), "w", encoding="utf-8") as fh:
                fh.write('{"wf_id": "a"}\nnot json\n{"wf_id": "b"}\n')
            wf = os.path.join(home, ".claude", "projects", "p", "s", "subagents", "workflows", "wf_1")
            os.makedirs(wf)
            loader = importlib.machinery.SourceFileLoader("rein_cli_doctor", BIN)
            spec = importlib.util.spec_from_file_location("rein_cli_doctor", BIN, loader=loader)
            cli = importlib.util.module_from_spec(spec)
            loader.exec_module(cli)
            path, rows, latest = cli._ledger_facts()
            expected_path = os.path.join(folder, "runs.jsonl")
            self.assertEqual((path, rows), (expected_path, token_report.read_ledger(expected_path)))
            self.assertEqual(len(rows), 2)
            saved = token_report.PROJECTS
            token_report.PROJECTS = os.path.join(home, ".claude", "projects")
            try:
                self.assertEqual(latest, token_report.latest_workflow_dir())
            finally:
                token_report.PROJECTS = saved
            self.assertEqual(latest, wf)


if __name__ == "__main__":
    unittest.main()
