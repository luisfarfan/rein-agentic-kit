"""Tests for stack + command resolution.

stdlib unittest on purpose: the kit promises zero runtime dependencies, and a
test suite that needs pytest installed would break that promise for anyone who
clones it.
"""

import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "plugins", "rein", "lib"))

import detect  # noqa: E402


class Project:
    """Throwaway project tree, described as {relative path: contents}."""

    def __init__(self, files: dict[str, str]):
        self.files = files

    def __enter__(self) -> str:
        self.tmp = tempfile.TemporaryDirectory()
        for rel, body in self.files.items():
            path = os.path.join(self.tmp.name, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(body)
        return self.tmp.name

    def __exit__(self, *exc):
        self.tmp.cleanup()


PKG_VITEST = json.dumps(
    {"scripts": {"test": "vitest", "lint": "eslint .", "build": "vite build"}, "devDependencies": {"vitest": "^1", "vite": "^5"}}
)


class TestAutodetect(unittest.TestCase):
    def test_python_uv(self):
        with Project({"pyproject.toml": "[tool.ruff]\n[tool.mypy]\n[tool.pytest.ini_options]\n", "uv.lock": ""}) as root:
            r = detect.resolve(root)
        self.assertEqual(r["stack"], "python")
        self.assertEqual(r["packageManager"], "uv")
        self.assertEqual(r["commands"]["test"], "uv run pytest -q")
        self.assertIn("{target}", r["commands"]["testOne"])
        self.assertEqual(r["commands"]["lint"], "uv run ruff check .")
        self.assertEqual(r["commands"]["typecheck"], "uv run mypy .")

    def test_C10_pytest_only_when_the_project_declares_it(self):
        """G07: every pyproject.toml meant `pytest -q`, so a unittest project could never pass a gate."""
        with Project({"pyproject.toml": "[project]\nname = 'calc'\n"}) as root:
            r = detect.resolve(root)
        self.assertEqual(r["commands"]["test"], "python3 -m unittest discover")
        self.assertEqual(r["commands"]["testOne"], "python3 -m unittest {target}")
        with Project({"pyproject.toml": "[project]\n", "uv.lock": ""}) as root:
            self.assertEqual(detect.resolve(root)["commands"]["test"], "uv run python -m unittest discover")
        for files in ({"pyproject.toml": "[project]\n", "requirements-dev.txt": "pytest>=8\n"},
                      {"setup.py": "", "pytest.ini": "[pytest]\n"}, {"requirements.txt": "x\n", "conftest.py": ""},
                      {"setup.py": "", "tests/conftest.py": ""}, {"setup.py": "", "tox.ini": "[testenv]\ndeps = pytest\n"},
                      {"setup.py": "", "setup.cfg": "[tool:pytest]\n"}):
            with self.subTest(files=sorted(files)), Project(files) as root:
                self.assertEqual(detect.resolve(root)["commands"]["test"], "pytest -q")

    def test_C10_a_task_runner_test_target_gives_no_guessed_test_one(self):
        with Project({"pyproject.toml": "[tool.pytest.ini_options]\n", "Makefile": "test:\n\tpython3 -m unittest\n"}) as root:
            r = detect.resolve(root)
        self.assertEqual(r["commands"]["test"], "make test")
        self.assertNotIn("testOne", r["commands"])
        self.assertIn("testOne", r["missingCommands"])
        self.assertEqual(r["states"]["commands"]["testOne"]["state"], "unknown")
        with Project({"pyproject.toml": "[tool.pytest.ini_options]\n", "Makefile": "test:\n\tpytest\n",
                      "flow.config.json": json.dumps({"commands": {"testOne": "pytest {target}"}})}) as root:
            self.assertEqual(detect.resolve(root)["commands"]["testOne"], "pytest {target}")  # declared stays

    def test_C10_a_detected_command_whose_program_is_not_on_path_is_unavailable(self):
        with Project({"go.mod": "module x\n"}) as root, mock.patch.dict(os.environ, {"PATH": "/nonexistent"}):
            states = detect.resolve(root)["states"]["commands"]
        self.assertEqual(states["test"]["state"], "unavailable")
        self.assertIn("`go` is not on PATH", states["test"]["consequence"])
        with Project({"flow.config.json": json.dumps({"commands": {"test": "no-such-tool-e4 run"}})}) as root:
            self.assertEqual(detect.resolve(root)["states"]["commands"]["test"]["state"], "declared")

    def test_node_pnpm_frontend_subtype(self):
        with Project({"package.json": PKG_VITEST, "pnpm-lock.yaml": ""}) as root:
            r = detect.resolve(root)
        self.assertEqual(r["stack"], "node")
        self.assertEqual(r["packageManager"], "pnpm")
        self.assertEqual(r["commands"]["test"], "pnpm test")
        self.assertIn("frontend", r["subtypes"], "vite must mark the project as needing rendered verification")
        self.assertIn("vite", r["subtypes"])

    def test_angular_ng_test_gets_an_ng_test_test_one_not_bare_vitest(self):
        # vitest is in the deps for the unit-test builder, but bare `vitest run` cannot compile
        # templateUrl: one test file goes through `ng test --include`, like the suite does.
        pkg = json.dumps({"scripts": {"test": "ng test"},
                          "devDependencies": {"vitest": "^4", "@angular/cli": "^21"}})
        with Project({"package.json": pkg, "pnpm-lock.yaml": "", "angular.json": "{}"}) as root:
            r = detect.resolve(root)
        self.assertEqual(r["commands"]["test"], "pnpm test")
        self.assertEqual(r["commands"]["testOne"], "pnpm exec ng test --watch=false --include={target}")

    def test_rust_and_go(self):
        with Project({"Cargo.toml": ""}) as root:
            self.assertEqual(detect.resolve(root)["stack"], "rust")
        with Project({"go.mod": "module x"}) as root:
            self.assertEqual(detect.resolve(root)["stack"], "go")

    def test_unknown_stack_degrades_without_raising(self):
        with Project({"README.md": "hi"}) as root:
            r = detect.resolve(root)
        self.assertEqual(r["stack"], "unknown")
        self.assertEqual(r["commands"], {})
        # The caller must be able to see what is missing, not guess.
        self.assertIn("test", r["missingCommands"])

    def test_secondary_stack_is_reported_not_hidden(self):
        with Project({"pyproject.toml": "", "package.json": PKG_VITEST}) as root:
            r = detect.resolve(root)
        self.assertEqual(r["stack"], "python")
        self.assertIn("node", r["subtypes"])
        self.assertIn("frontend", r["subtypes"])

    def test_infra_files_flag_infra_subtype(self):
        with Project({"package.json": "{}", "serverless.yml": ""}) as root:
            r = detect.resolve(root)
        self.assertIn("infra", r["subtypes"])


class TestPrecedence(unittest.TestCase):
    """config > task runner > autodetect. Each layer must actually win."""

    JUSTFILE = "lint:\n\truff check .\n\ntest:\n\tpytest\n\ntypecheck:\n\tmypy .\n"

    def test_task_runner_beats_autodetect(self):
        with Project({"pyproject.toml": "[tool.ruff]\n", "justfile": self.JUSTFILE}) as root:
            r = detect.resolve(root)
        self.assertEqual(r["taskRunner"], "just")
        self.assertEqual(r["commands"]["test"], "just test")
        self.assertEqual(r["commandSources"]["test"], "just")

    def test_config_beats_task_runner(self):
        cfg = json.dumps({"commands": {"test": "make ci"}})
        with Project({"pyproject.toml": "", "justfile": self.JUSTFILE, "flow.config.json": cfg}) as root:
            r = detect.resolve(root)
        self.assertEqual(r["commands"]["test"], "make ci")
        self.assertEqual(r["commandSources"]["test"], "flow.config.json")
        # Slots the config did not override still come from the runner.
        self.assertEqual(r["commandSources"]["lint"], "just")

    def test_makefile_targets_are_read(self):
        with Project({"pyproject.toml": "", "Makefile": "test:\n\tpytest\n\nbuild:\n\techo\n"}) as root:
            r = detect.resolve(root)
        self.assertEqual(r["taskRunner"], "make")
        self.assertEqual(r["commands"]["test"], "make test")

    def test_malformed_config_does_not_break_resolution(self):
        with Project({"pyproject.toml": "", "flow.config.json": "{ not json"}) as root:
            r = detect.resolve(root)
        self.assertFalse(r["configFound"])
        self.assertEqual(r["stack"], "python")
        # ... but it is not "no config": every command refuses to act on a policy it could not read.
        self.assertIn("cannot be read as JSON", r["configErrors"][0])


class TestPlanConfig(unittest.TestCase):
    def test_the_plan_is_the_configured_path_or_empty(self):
        with Project({"pyproject.toml": ""}) as root:
            self.assertEqual(detect.resolve(root)["plan"], {"path": ""})
        with Project({"pyproject.toml": "", "flow.config.json": '{"plan": {"path": "x/{change}/t.md"}}'}) as root:
            self.assertEqual(detect.resolve(root)["plan"], {"path": "x/{change}/t.md"})

    def test_a_directory_layout_no_longer_selects_a_plan(self):
        with Project({"pyproject.toml": "", "openspec/changes/x/tasks.md": "- [ ] T001"}) as root:
            r = detect.resolve(root)
        self.assertEqual(r["plan"], {"path": ""})
        self.assertNotIn("configErrors", r)

    def test_plan_source_is_a_config_error_naming_the_path_to_write(self):
        with Project({"pyproject.toml": "", "flow.config.json": '{"plan": {"source": "openspec"}}'}) as root:
            r = detect.resolve(root)
            plan = detect.read_plan(root)
        self.assertEqual(len(r["configErrors"]), 1)
        self.assertIn('"path": "openspec/changes/{change}/tasks.md"', r["configErrors"][0])
        self.assertEqual(plan["exists"], False)
        self.assertIn("plan.source", plan["error"])


if __name__ == "__main__":
    unittest.main()
