"""The core never imports the driver.

The driver (Orca, Ship, Quick) imports the core as a library; the core must run without it.
Every import is collected, including the lazy ones inside functions, because that is where
the boundary was crossed (`verify` imported `ship` inside a function).
"""

from __future__ import annotations

import ast
import os
import unittest

LIB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "plugins", "rein", "lib")

CORE = ("detect plan plan_check gate gate_run gate_cache gate_env gate_execution gate_log verify affected "
        "angular_impact failure_triage integration_ready evidence delivery verification_scope tmproot "
        "migrate_config version").split()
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


if __name__ == "__main__":
    unittest.main()
