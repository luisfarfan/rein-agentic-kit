"""Affected tests: what a task's gate runs instead of the whole suite."""

from __future__ import annotations

import json
import os
import subprocess
import shlex
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "plugins", "rein", "lib"))

import affected  # noqa: E402

PY = {"stack": "python", "commands": {"test": "uv run pytest -q tests/unit",
                                      "testOne": "uv run pytest -q {target}"}}


class Repo(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)

    def write(self, rel, body=""):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(body)

    def compute(self, changed, resolved=PY):
        return affected.compute(self.root, resolved, changed)


class TestPytest(Repo):
    def setUp(self):
        super().setUp()
        self.write("src/app/catalog/service.py", "x = 1\n")
        self.write("src/app/orders/service.py", "x = 1\n")
        self.write("tests/unit/catalog/test_service.py", "def test_a(): pass\n")
        self.write("tests/unit/orders/test_service.py", "def test_b(): pass\n")
        self.write("tests/unit/test_api.py", "from app.catalog.service import x\n")
        self.write("tests/unit/test_pkg.py", "from app.catalog import (\n    other,\n    service,\n)\n")
        self.write("tests/unit/test_unrelated.py", "import app.orders\nfrom app.catalog import other\n")
        self.write("tests/unit/test_plain.py", "import app.catalog.service as s\n")

    def test_name_mirror_and_imports(self):
        out = self.compute(["src/app/catalog/service.py"])
        self.assertEqual(out["mode"], "run", out)
        self.assertEqual(out["targets"], ["tests/unit/catalog/test_service.py", "tests/unit/test_api.py",
                                          "tests/unit/test_pkg.py", "tests/unit/test_plain.py"])
        self.assertEqual(out["command"], "uv run pytest -q " + " ".join(out["targets"]))
        self.assertEqual(out["configured"], PY["commands"]["testOne"])

    def test_a_changed_test_file_runs_and_a_deleted_one_does_not(self):
        out = self.compute(["tests/unit/test_api.py", "tests/unit/test_gone.py"])
        self.assertEqual(out["targets"], ["tests/unit/test_api.py"])

    def test_nothing_python_changed_selects_nothing(self):
        out = self.compute(["README.md", "docs/x.txt"])
        self.assertEqual(out["mode"], "none")
        self.assertEqual(out["command"], "")

    def test_a_dependency_change_runs_the_full_suite(self):
        for path in ("pyproject.toml", "uv.lock", "requirements-dev.txt"):
            out = self.compute(["src/app/catalog/service.py", path])
            self.assertEqual(out["mode"], "full", path)
            self.assertIn(path, out["reason"])

    def test_a_module_named_requirements_is_source_not_a_manifest(self):
        # proxima-api's src/modules/mcp_server/requirements.py sent 56 task gates to the full suite.
        os.makedirs(os.path.join(self.root, "src/app/catalog"), exist_ok=True)
        with open(os.path.join(self.root, "src/app/catalog/requirements.py"), "w") as fh:
            fh.write("X = 1\n")
        out = self.compute(["src/app/catalog/requirements.py"])
        self.assertNotEqual(out["mode"], "full", out.get("reason"))
        for path in ("requirements.txt", "requirements.in", "requirements-dev.txt"):
            self.assertEqual(self.compute([path])["mode"], "full", path)

    def test_a_conftest_change_selects_every_test_below_it(self):
        out = self.compute(["tests/unit/catalog/conftest.py"])
        self.assertEqual(out["targets"], ["tests/unit/catalog/test_service.py"])

    def test_over_the_cap_runs_the_full_suite(self):
        out = self.compute(["tests/unit/conftest.py"],
                           {**PY, "gate": {"affectedMax": 2}})
        self.assertEqual(out["mode"], "full")
        self.assertIn("affectedMax", out["reason"])

    def test_without_testone_the_full_suite(self):
        out = self.compute(["src/app/catalog/service.py"], {"stack": "python", "commands": {"test": "pytest"}})
        self.assertEqual(out["mode"], "full")
        self.assertIn("testOne", out["reason"])

    def test_a_deleted_module_still_runs_its_importers(self):
        os.remove(os.path.join(self.root, "src/app/catalog/service.py"))
        out = self.compute(["src/app/catalog/service.py"])
        self.assertIn("tests/unit/test_api.py", out["targets"])

    def test_paths_with_spaces_are_quoted(self):
        self.write("tests/unit/my tests/test_x.py", "")
        out = self.compute(["tests/unit/my tests/test_x.py"])
        self.assertIn("'tests/unit/my tests/test_x.py'", out["command"])


class TestMultipleTargets(Repo):
    """`{target}` receives every affected file: a flag glued to it (`--include={target}`) is repeated
    per file, because `--include=a b` is a flag and a stray argument; a loose one is joined by spaces."""

    def setUp(self):
        super().setUp()
        for name in ("a", "b"):
            self.write("src/%s.ts" % name)
            self.write("src/%s.spec.ts" % name)
        self.changed = ["src/a.ts", "src/b.ts"]

    def command(self, test_one):
        cfg = {"stack": "node", "packageManager": "pnpm",
               "commands": {"test": "pnpm exec ng test", "testOne": test_one},
               "gate": {"affected": "testOne"}}
        return self.compute(self.changed, cfg)["command"]

    def test_a_glued_flag_is_repeated_per_file_for_ng_test(self):
        self.assertEqual(self.command("pnpm exec ng test --watch=false --include={target}"),
                         "pnpm exec ng test --watch=false --include=src/a.spec.ts --include=src/b.spec.ts")

    def test_a_loose_target_is_joined_with_spaces_for_pytest(self):
        self.write("tests/test_a.py")
        self.write("tests/test_b.py")
        self.changed = ["tests/test_a.py", "tests/test_b.py"]
        cfg = {**PY, "commands": {"test": "uv run pytest -q", "testOne": "uv run pytest -q {target}"}}
        self.assertEqual(self.compute(self.changed, cfg)["command"],
                         "uv run pytest -q tests/test_a.py tests/test_b.py")

    def test_one_file_is_unchanged(self):
        self.changed = ["src/a.ts"]
        self.assertEqual(self.command("ng test --include={target}"), "ng test --include=src/a.spec.ts")

    def test_a_glued_flag_with_a_path_with_spaces_is_one_quoted_word(self):
        self.write("src/my dir/c.ts")
        self.write("src/my dir/c.spec.ts")
        self.changed = ["src/my dir/c.ts", "src/a.ts"]
        out = self.command("ng test --include={target}")
        self.assertEqual(shlex.split(out), ["ng", "test", "--include=src/a.spec.ts", "--include=src/my dir/c.spec.ts"])


class TestStrategy(unittest.TestCase):
    def test_auto_detection(self):
        self.assertEqual(affected.strategy(PY), "pytest")
        self.assertEqual(affected.strategy({"stack": "node", "commands": {"test": "pnpm vitest run"}}), "vitest")
        self.assertEqual(affected.strategy({"stack": "node", "commands": {"test": "npx jest"}}), "jest")
        self.assertEqual(affected.strategy({"stack": "node", "commands": {"test": "ng test"}}), "full")
        self.assertEqual(affected.strategy({"stack": "go", "commands": {"test": "go test ./..."}}), "full")

    def test_config_per_language_and_as_a_string(self):
        cfg = {"stack": "node", "commands": {"test": "ng test"}, "gate": {"affected": {"typescript": "jest"}}}
        self.assertEqual(affected.strategy(cfg), "jest")
        self.assertEqual(affected.strategy({**PY, "gate": {"affected": "full"}}), "full")
        self.assertEqual(affected.strategy({**PY, "gate": {"affected": {"node": "vitest"}}}), "pytest")


class TestAngular(Repo):
    """An Angular repo tested with `ng test` (vitest in its deps, through the unit-test builder):
    `vitest related` cannot resolve templateUrl, so auto never picks it."""
    DETECTED = {"stack": "node", "packageManager": "pnpm",
                "commands": {"test": "pnpm test", "testOne": "npx vitest run {target}"}}

    def setUp(self):
        super().setUp()
        self.write("package.json", '{"scripts": {"test": "ng test"}, "devDependencies": {"vitest": "^4"}}')
        self.write("angular.json", "{}")
        self.write("src/app/a.component.ts", "")
        self.write("src/app/a.component.spec.ts", "")

    def test_auto_never_picks_vitest_related_for_ng_test(self):
        self.assertNotIn(affected.strategy(self.DETECTED, self.root), ("vitest", "jest"))
        self.assertNotIn(self.compute(["src/app/a.component.ts"], self.DETECTED)["strategy"], ("vitest", "jest"))
        cfg = {**self.DETECTED, "commands": {"test": "pnpm exec ng test --watch=false",
                                             "testOne": "pnpm exec ng test --watch=false --include={target}"}}
        self.assertEqual(affected.strategy(cfg, self.root), "testOne")
        out = self.compute(["src/app/a.component.ts"], cfg)
        self.assertEqual(out["command"], "pnpm exec ng test --watch=false --include=src/app/a.component.spec.ts")

    def test_a_test_command_that_is_not_vitest_or_jest_never_picks_related(self):
        cfg = {"stack": "node", "commands": {"test": "pnpm exec ng test", "testOne": "npx vitest run {target}"}}
        self.assertEqual(affected.strategy(cfg), "testOne")
        self.assertEqual(affected.strategy({"stack": "node", "commands": {"test": "pnpm exec ng test"}}), "full")

    def test_a_runner_named_only_in_the_arguments_is_not_the_runner(self):
        self.write("package.json", '{"scripts": {"test": "ng test --configuration=vitest"}}')
        cfg = {"stack": "node", "packageManager": "npm",
               "commands": {"test": "npm run test", "testOne": "npx ng test --watch=false --include={target}"}}
        self.assertEqual(affected.strategy(cfg, self.root), "testOne")
        self.assertEqual(self.compute(["src/app/a.component.ts"], cfg)["command"],
                         "npx ng test --watch=false --include=src/app/a.component.spec.ts")
        for test in ("ng test --runner jest", "ng test -- --reporter=vitest-sonar", "echo vitest && ng test",
                     "npm run test:vitest", "nx test app --runner=vitest"):
            self.assertEqual(affected.strategy({"stack": "node", "commands": {"test": test}}), "full", test)

    def test_a_command_that_also_runs_another_suite_is_never_reduced_to_related(self):
        cfg = {"stack": "node", "commands": {"test": "ng test --watch=false && vitest run",
                                             "testOne": "ng test --watch=false --include={target}"}}
        self.assertEqual(affected.strategy(cfg), "testOne")
        self.assertEqual(self.compute(["src/app/a.component.ts"], cfg)["command"],
                         "ng test --watch=false --include=src/app/a.component.spec.ts")
        for test in ("vitest run && ng test", "vitest run; karma start", "vitest run && playwright test",
                     "vitest run || ng test", "vitest run && jest", "pnpm lint && vitest run",
                     "vitest run && pnpm test:e2e"):
            self.assertEqual(affected.strategy({"stack": "node", "commands": {"test": test}}), "full", test)

    def test_a_directory_change_is_not_a_direct_invocation(self):
        # B1: `cd web && vitest run` became `npx vitest related` from the repo root: the cd was lost.
        self.write("web/src/c.ts", "")
        cfg = {"stack": "node", "commands": {"test": "cd web && vitest run"}}
        self.assertEqual(affected.strategy(cfg), "full")
        out = self.compute(["web/src/c.ts"], cfg)
        self.assertEqual((out["mode"], out["command"]), ("full", ""))
        cfg = {"stack": "node", "commands": {"test": "cd web && vitest run", "testOne": "cd web && vitest run {target}"}}
        self.assertEqual(affected.strategy(cfg), "testOne")

    def test_a_line_break_makes_two_commands_never_a_direct_invocation(self):
        # C1: `\s+` took a LF for an argument separator, so `vitest run<LF>ng test` lost ng test.
        cfg = {"stack": "node", "commands": {"test": "vitest run\nng test"}}
        self.assertEqual(affected.strategy(cfg), "full")
        self.assertEqual(self.compute(["src/app/a.component.ts"], cfg)["mode"], "full")
        for test in ("vitest run\r\nng test", "vitest\nrun", "vitest run\n", "\nvitest run", "vitest run\tng\ntest"):
            self.assertEqual(affected.strategy({"stack": "node", "commands": {"test": test}}), "full", repr(test))

    def test_a_script_body_with_a_line_break_is_not_direct(self):
        self.write("package.json", json.dumps({"scripts": {"test": "vitest run\nng test"}}))
        cfg = {"stack": "node", "commands": {"test": "npm run test"}}
        self.assertEqual(affected.strategy(cfg, self.root), "full")

    def test_a_package_invocation_with_a_line_break_is_not_resolved(self):
        self.write("package.json", json.dumps({"scripts": {"test": "vitest run"}}))
        cfg = {"stack": "node", "commands": {"test": "npm\ntest"}}
        self.assertEqual(affected.strategy(cfg, self.root), "full")
        self.assertEqual(affected.strategy({"stack": "node", "commands": {"test": "npm run test"}}, self.root), "vitest")

    def test_every_listed_shell_token_disqualifies(self):
        for token in ("\n", ";", "&&", "||", "|", "&", "`", "$(", "<", ">"):
            for test in ("vitest run %s x" % token, "vitest run%sx" % token):
                self.assertEqual(affected.strategy({"stack": "node", "commands": {"test": test}}), "full",
                                 repr(test))
            self.write("package.json", json.dumps({"scripts": {"test": "vitest run %s x" % token}}))
            self.assertEqual(affected.strategy({"stack": "node", "commands": {"test": "pnpm test"}}, self.root),
                             "full", repr(token))

    def test_without_a_test_command_testone_never_picks_related(self):
        cfg = {"stack": "node", "commands": {"testOne": "npx vitest run {target}"}}
        self.assertEqual(affected.strategy(cfg), "testOne")

    def test_related_only_for_a_direct_invocation_of_the_runner(self):
        for test, want in (("vitest run", "vitest"), ("vitest", "vitest"), ("jest --ci", "jest"),
                           ("npx vitest --run", "vitest"), ("npx jest", "jest"), ("pnpm exec vitest run", "vitest"),
                           ("pnpm vitest run", "vitest"), ("yarn jest", "jest"), ("bunx vitest", "vitest"),
                           ("npm exec -- jest", "jest")):
            self.assertEqual(affected.strategy({"stack": "node", "commands": {"test": test}}), want, test)
        for test in ("CI=1 vitest run", "env CI=1 vitest run", "cd web && vitest run", "vitest run && eslint .",
                     "vitest run; true", "vitest run | tee out", "vitest run > log", "(vitest run)",
                     "vitest run $(cat files)", "vitest run `cat files`", "vitest run &",
                     "./node_modules/.bin/jest --ci", "npx -y vitest", "sh -c 'vitest run'",
                     "pnpm --filter web vitest run", "ng test", "pnpm test"):
            self.assertEqual(affected.strategy({"stack": "node", "commands": {"test": test}}), "full", test)

    def test_an_explicit_gate_affected_still_wins(self):
        cfg = {"stack": "node", "commands": {"test": "ng test --configuration=vitest"},
               "gate": {"affected": {"node": "vitest"}}}
        self.assertEqual(affected.strategy(cfg), "vitest")

    def test_a_package_script_running_vitest_still_picks_related(self):
        self.write("package.json", '{"scripts": {"test": "vitest run"}}')
        self.assertEqual(affected.strategy(self.DETECTED, self.root), "vitest")


class TestConservativeAngular(Repo):
    cfg = {
        "stack": "node",
        "commands": {"test": "mise run test", "testOne": "mise run test:one -- --include={target}"},
        "gate": {"affected": "angular"},
    }

    def setUp(self):
        super().setUp()
        subprocess.run(["git", "init", "-q", self.root], check=True)
        self.write("src/a.spec.ts", "it('a', () => {});")
        self.write("src/b.spec.ts", "it('b', () => {});")
        self.write("src/a.ts", "export const a = 1;")

    def test_unverified_angular_installation_keeps_full_coverage(self):
        out = self.compute(["src/a.spec.ts", "src/b.spec.ts"], self.cfg)
        self.assertEqual(out["mode"], "full", out)

    def test_source_template_config_and_missing_spec_use_the_full_suite(self):
        for path in ("src/a.ts", "src/a.html", "angular.json", "src/deleted.spec.ts"):
            with self.subTest(path=path):
                out = self.compute(["src/a.spec.ts", path], self.cfg)
                self.assertEqual(out["mode"], "full", out)

    def test_runtime_reference_and_dynamic_setup_use_the_full_suite(self):
        for use in ("import './a.spec';", "require(selectedSpec);", "import('./' + selectedSpec);"):
            with self.subTest(use=use):
                self.write("src/setup.ts", use)
                out = self.compute(["src/a.spec.ts"], self.cfg)
                self.assertEqual(out["mode"], "full", out)

    def test_renamed_spec_keeps_the_old_path_and_runs_full(self):
        subprocess.run(["git", "-C", self.root, "add", "."], check=True)
        subprocess.run(["git", "-C", self.root, "-c", "user.name=Test", "-c", "user.email=test@example.com",
                        "-c", "commit.gpgsign=false", "commit", "-qm", "fixture"], check=True)
        subprocess.run(["git", "-C", self.root, "mv", "src/a.spec.ts", "src/renamed.spec.ts"], check=True)
        files = affected.changed_files(self.root, "HEAD")
        self.assertIn("src/a.spec.ts", files)
        self.assertIn("src/renamed.spec.ts", files)
        self.assertEqual(self.compute(files, self.cfg)["mode"], "full")

    def test_file_template_never_silently_drops_a_missing_target(self):
        cfg = {**self.cfg, "gate": {"affected": "mise run test:related -- {files}"}}
        out = self.compute(["src/a.ts", "src/deleted.ts"], cfg)
        self.assertEqual(out["mode"], "full", out)
        self.assertIn("missing", out["reason"])

    def test_cost_classification_preserves_all_selected_specs(self):
        broad = "mise run test:affected:heavy -- --include={target}"
        cfg = {**self.cfg, "commands": {**self.cfg["commands"], "testAffected": broad},
               "gate": {"affected": "angular", "affectedMax": 320, "angularIterationMax": 16}}
        targets = ["src/case%03d.spec.ts" % index for index in range(321)]
        for count in (16, 17, 293, 321):
            with self.subTest(count=count), patch.object(affected.angular_impact, "source_targets",
                                                         return_value=(targets[:count], "", "graph")):
                out = self.compute(["src/a.ts"], cfg)
                self.assertEqual(out["targets"], targets[:count])
                if count == 321:
                    self.assertEqual(out["mode"], "full")
                    self.assertIn("affectedMax", out["reason"])
                else:
                    expected = cfg["commands"]["testOne"] if count == 16 else broad
                    self.assertEqual(out["mode"], "run")
                    self.assertEqual(out["configured"], expected)
                    self.assertEqual(out["command"], affected.expand_target(expected, targets[:count]))
                    if count > 16:
                        self.assertIn("over 16 specs", out["reason"])

    def test_large_selection_with_missing_or_duplicated_command_uses_full(self):
        targets = ["src/a.spec.ts", "src/b.spec.ts"]
        gate = {**self.cfg["gate"], "angularIterationMax": 1}
        for broad in ("", "mise run test:affected:heavy", self.cfg["commands"]["testOne"]):
            cfg = {**self.cfg, "commands": {**self.cfg["commands"], "testAffected": broad}, "gate": gate}
            with self.subTest(broad=broad), patch.object(affected.angular_impact, "source_targets",
                                                        return_value=(targets, "", "graph")):
                out = self.compute(["src/a.ts"], cfg)
                self.assertEqual(out["mode"], "full")
                self.assertIn("commands.testAffected", out["reason"])


class TestJs(Repo):
    NODE = {"stack": "node", "packageManager": "pnpm", "commands": {"test": "pnpm vitest run"}}

    def setUp(self):
        super().setUp()
        self.write("src/a.ts", "export const a = 1\n")
        self.write("src/a.spec.ts", "")
        self.write("src/b.tsx", "")

    def test_vitest_related_over_the_changed_sources(self):
        out = self.compute(["src/a.ts", "src/b.tsx", "README.md"], self.NODE)
        self.assertEqual(out["mode"], "run")
        self.assertEqual(out["command"], "pnpm exec vitest related --run src/a.ts src/b.tsx")

    def test_jest_find_related(self):
        cfg = {**self.NODE, "packageManager": "npm", "commands": {"test": "npx jest"}}
        self.assertEqual(self.compute(["src/a.ts"], cfg)["command"], "npx jest --findRelatedTests src/a.ts")

    def test_package_json_or_a_deleted_source_runs_full(self):
        self.assertEqual(self.compute(["src/a.ts", "package.json"], self.NODE)["mode"], "full")
        self.assertEqual(self.compute(["src/gone.ts"], self.NODE)["mode"], "full")

    def test_no_js_change_selects_nothing(self):
        self.assertEqual(self.compute(["docs/x.md"], self.NODE)["mode"], "none")

    def test_a_template_with_mapped_spec_files(self):
        cfg = {**self.NODE, "commands": {"test": "ng test"},
               "gate": {"affected": {"node": "npx ng test --watch=false --include {tests}"}}}
        out = self.compute(["src/a.ts", "src/b.tsx"], cfg)
        self.assertEqual(out["command"], "npx ng test --watch=false --include src/a.spec.ts")
        self.assertEqual(self.compute(["src/b.tsx"], cfg)["mode"], "none")

    def test_a_subproject_runs_from_its_directory(self):
        self.write("web/src/c.ts", "")
        cfg = {**self.NODE, "subproject": "web"}
        out = self.compute(["web/src/c.ts", "src/a.ts"], cfg)
        self.assertEqual(out["command"], "cd web && pnpm exec vitest related --run src/c.ts")


if __name__ == "__main__":
    unittest.main()
