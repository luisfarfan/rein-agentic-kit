"""Tests for T002, "Never report a problem that does not exist".

Two real defects, found by installing the kit into two real repositories:

  1. `proxima-engineering` has no manifest of its own and exactly ONE
     manifest-bearing directory (`harness/`) -- reporting "choose a
     sub-project" over a list of one sends the operator to a problem that
     does not exist (D2). It is a project in a subdirectory, not a monorepo.
  2. A `plan.path` with `{change}`, asked for its plan with no change named,
     joined to a location that can never exist (D3).

Two or more manifest-bearing directories must keep TODAY's behaviour
exactly: that regression is covered here side by side with the fix so one
does not come back while fixing the other.
"""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "plugins", "rein", "lib"))

import detect  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
PROXIMA_SHAPE = os.path.join(FIXTURES, "proxima_engineering_shape")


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


PKG_TEST = json.dumps({"scripts": {"test": "vitest", "lint": "eslint ."}, "devDependencies": {"vitest": "^1"}})


# ------------------------------------------------------- one candidate -----


class TestSingleSubprojectResolvesDirectly(unittest.TestCase):
    """D2: a root with no manifest and exactly ONE manifest-bearing
    directory is a project in a subdirectory, not a monorepo."""

    def _project(self):
        return Project({"README.md": "x\n", "services/only/package.json": PKG_TEST})

    def test_stack_is_the_subprojects_own_not_monorepo(self):
        with self._project() as root:
            r = detect.resolve(root)
        self.assertEqual(r["stack"], "node")
        self.assertNotEqual(r["stack"], "monorepo")

    def test_commands_resolve_carrying_the_path_from_the_root(self):
        with self._project() as root:
            r = detect.resolve(root)
        self.assertEqual(r["commands"]["test"], "cd services/only && npm run test")
        self.assertEqual(r["commands"]["lint"], "cd services/only && npm run lint")

    def test_command_sources_name_the_subproject(self):
        with self._project() as root:
            r = detect.resolve(root)
        self.assertEqual(r["commandSources"]["test"], "subproject")

    def test_no_choose_a_subproject_hint(self):
        with self._project() as root:
            r = detect.resolve(root)
        self.assertFalse(any("subproject" in m for m in r["missingCommands"]), r["missingCommands"])

    def test_proxima_engineering_real_shape_resolves_harnesss_commands(self):
        """Acceptance 5: `rein context` on the checked-in fixture reproducing
        proxima-engineering's real shape (governance content + mise.toml at
        the root, exactly one manifest at `harness/pyproject.toml`)."""
        r = detect.resolve(PROXIMA_SHAPE)
        self.assertEqual(r["stack"], "python")
        self.assertEqual(r["taskRunner"], "mise")
        # C10: the fixture declares no pytest anywhere, so pytest is not guessed
        self.assertEqual(r["commands"]["test"], "cd harness && uv run python -m unittest discover")
        self.assertEqual(r["commands"]["lint"], "cd harness && uv run ruff check .")
        self.assertEqual(r["commands"]["typecheck"], "cd harness && uv run mypy .")
        self.assertEqual(r["commandSources"]["test"], "subproject")
        self.assertFalse(any("subproject" in m for m in r["missingCommands"]), r["missingCommands"])


# ------------------------------------- explicit config beats the lone find --


class TestConfiguredSubprojectBeatsTheLoneCandidate(unittest.TestCase):
    """D1: config beats autodetect, always -- discovering exactly one
    candidate must not shortcut past an explicit `flow.config.json`
    "subproject", whether that config names a different real directory or
    names nothing real at all."""

    def _project(self):
        return Project(
            {
                "README.md": "x\n",
                "services/only/package.json": PKG_TEST,
                # depth 3 -- outside `_find_subprojects`'s depth-2 scan, so
                # `found` here is exactly one candidate: services/only.
                "deep/a/b/package.json": PKG_TEST,
            }
        )

    def test_config_naming_a_different_real_subproject_wins(self):
        with self._project() as root:
            with open(os.path.join(root, "flow.config.json"), "w", encoding="utf-8") as fh:
                json.dump({"subproject": "deep/a/b"}, fh)
            r = detect.resolve(root)
        self.assertEqual(r["commands"]["test"], "cd deep/a/b && npm run test")
        self.assertEqual(r["commandSources"]["test"], "subproject")
        self.assertFalse(any("subproject" in m for m in r["missingCommands"]), r["missingCommands"])

    def test_config_naming_nothing_real_is_still_reported_invalid(self):
        with self._project() as root:
            with open(os.path.join(root, "flow.config.json"), "w", encoding="utf-8") as fh:
                json.dump({"subproject": "does/not/exist"}, fh)
            r = detect.resolve(root)
        self.assertEqual(r["commands"], {})
        self.assertTrue(
            any("does/not/exist" in w and "subproject" in w for w in r.get("verifyWarnings", [])),
            r.get("verifyWarnings"),
        )
        # D3: the one real candidate that DOES exist must be named as the
        # available choice, not swallowed into "(none discovered)".
        self.assertTrue(
            any("services/only" in w for w in r.get("verifyWarnings", [])),
            r.get("verifyWarnings"),
        )


# ------------------------------------------------- two or more candidates --


class TestTwoOrMoreSubprojectsUnchanged(unittest.TestCase):
    """Today's monorepo behaviour must stay byte-identical once there is a
    genuine choice -- the proxima shape (one) and this shape (two) side by
    side so the fix for one cannot silently regress the other."""

    def _project(self):
        return Project(
            {
                "README.md": "monorepo\n",
                "apps/api/package.json": PKG_TEST,
                "apps/web/package.json": PKG_TEST,
            }
        )

    def test_stack_is_monorepo(self):
        with self._project() as root:
            r = detect.resolve(root)
        self.assertEqual(r["stack"], "monorepo")

    def test_root_commands_stay_empty(self):
        with self._project() as root:
            r = detect.resolve(root)
        self.assertEqual(r["commands"], {})
        self.assertEqual(r["commandSources"], {})

    def test_choose_a_subproject_hint_present(self):
        with self._project() as root:
            r = detect.resolve(root)
        self.assertTrue(any("subproject" in m for m in r["missingCommands"]), r["missingCommands"])
        self.assertEqual(len(r["subprojects"]), 2)


# ------------------------------------------------------------ plan.path --


class TestPlanPathWithChange(unittest.TestCase):
    """D3: never report a problem at a location that cannot exist."""

    def _project(self, config: dict):
        return Project({
            "README.md": "x\n",
            "flow.config.json": json.dumps(config),
            os.path.join("changes", "add-widget", "tasks.md"): "- [ ] T001 x\n",
        })

    def test_change_placeholder_without_a_change_names_no_path(self):
        with self._project({"plan": {"path": "changes/{change}/tasks.md"}}) as root:
            p = detect.read_plan(root)
        self.assertFalse(p["exists"])
        self.assertEqual(p["path"], "")
        self.assertIn("--change", p["error"])
        self.assertNotIn("{change}/tasks.md NOT FOUND", p["error"])

    def test_change_placeholder_resolves_with_a_change(self):
        with self._project({"plan": {"path": "changes/{change}/tasks.md"}}) as root:
            p = detect.read_plan(root, change="add-widget")
        self.assertTrue(p["exists"])
        self.assertEqual(p["path"], os.path.join(root, "changes", "add-widget", "tasks.md"))
        self.assertEqual(p["change"], "add-widget")

    def test_a_plan_file_beats_the_config(self):
        with self._project({"plan": {"path": "changes/{change}/tasks.md"}}) as root:
            explicit = os.path.join(root, "changes", "add-widget", "tasks.md")
            p = detect.read_plan(root, path=explicit)
        self.assertTrue(p["exists"])

    def test_plan_source_is_a_config_error_naming_the_path_to_write(self):
        with self._project({"plan": {"source": "openspec"}}) as root:
            r = detect.resolve(root)
            p = detect.read_plan(root, change="add-widget")
        self.assertIn("openspec/changes/{change}/tasks.md", r["configErrors"][0])
        self.assertFalse(p["exists"])
        self.assertIn("plan.path", p["error"])

    def test_no_config_reads_tasks_md_at_the_root(self):
        with Project({"README.md": "x\n", "tasks.md": "- [ ] T001 x\n"}) as root:
            p = detect.read_plan(root)
        self.assertEqual(p["path"], os.path.join(root, "tasks.md"))
        self.assertTrue(p["exists"])


if __name__ == "__main__":
    unittest.main()
