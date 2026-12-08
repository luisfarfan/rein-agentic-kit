"""The core never imports the driver.

The driver (Orca, Ship, Quick) imports the core as a library; the core must run without it.
Every import is collected, including the lazy ones inside functions, because that is where
the boundary was crossed (`verify` imported `ship` inside a function).
"""

from __future__ import annotations

import _state  # noqa: F401  (isolates the drivers' state home)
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
        "failure_triage integration_ready delivery verification_scope tmproot "
        "version status gate_declared project_brief gitcmd risk config_keys").split()
DRIVER = ("ship ship_decide ship_done ship_state ship_answer ship_watch quick quick_driver quick_inbox "
          "orca_client quota guard").split()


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
        for argv in (("context", self.root), ("context", self.root, "--json"),
                     ("env", self.root),
                     ("plan", self.root), ("plan", "--plan", plan, "--check"), ("plan", "--plan", plan, "--gate"),
                     ("review", self.root),
                     ("gate", self.root), ("status", self.root), ("status", self.root, "--json")):
            with self.subTest(argv=argv[0] + " " + " ".join(a for a in argv[1:] if a != self.root)):
                found = self.run_probe(*argv)
                self.assertEqual(found["after"], [], "%s imported a driver module" % argv[0])

    def test_a_driver_command_still_loads_its_module_on_first_use(self):
        found = self.run_probe("accept-outside", "--path", self.root)  # `guard` is a driver module
        self.assertIn("guard", found["after"])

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


class TestDriverStateIsOutsideEveryCheckout(unittest.TestCase):
    def test_no_driver_state_path_is_under_the_checkout_it_describes(self):
        import guard
        import quick_driver
        import ship_state
        for path in (ship_state.state_path("/r", "add-cart"), ship_state.answers_dir("/r", "add-cart"),
                     guard.accept_file("/r"), quick_driver.record_path("/r"), quick_driver.report_path("/r")):
            self.assertFalse(os.path.realpath(path).startswith(os.path.realpath("/r") + os.sep), path)
            self.assertTrue(path.startswith(ship_state.state_home() + os.sep), path)


if __name__ == "__main__":
    unittest.main()
