"""What `rein context` says about the project around REIN: its boundary (CI, hooks, queue), the agent files,
the integration branch and how it was decided, what was verified, and what REIN could not determine.

Everything here is read-only and presence-only: nothing runs a project command, nothing is written.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "plugins", "rein", "lib"))

import detect  # noqa: E402
import gate_cache  # noqa: E402
import integration_ready  # noqa: E402

CARGO_PACKAGE = '[package]\nname = "app"\nversion = "0.1.0"\n'
CARGO_WORKSPACE = '[workspace]\nmembers = ["crates/*"]\n'


class Repo:
    """A throwaway git repository whose files are {relative path: contents}; `remote` adds a bare origin."""

    def __init__(self, files: dict, branch: str = "main"):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "app")
        os.makedirs(self.root)
        for rel, body in files.items():
            self.write(rel, body)
        self.git("init", "-q", "-b", branch)
        self.commit("base")

    def write(self, rel: str, body: str) -> None:
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(body)

    def git(self, *args: str) -> str:
        return subprocess.check_output(["git", "-C", self.root, *args], text=True, stderr=subprocess.DEVNULL).strip()

    def commit(self, message: str) -> None:
        self.git("add", "-A")
        self.git("-c", "user.name=T", "-c", "user.email=t@e.x", "-c", "commit.gpgsign=false", "commit", "-qm", message)

    def remote(self, *branches: str, default: str = "") -> None:
        """origin with `branches` published from the current HEAD; `default` is its default branch
        (refs/remotes/origin/HEAD), "" leaving it unset."""
        origin = os.path.join(self.tmp.name, "origin.git")
        subprocess.check_call(["git", "init", "--bare", "-q", origin], stderr=subprocess.DEVNULL)
        self.git("remote", "add", "origin", origin)
        for branch in branches:
            self.git("push", "-q", "origin", "HEAD:refs/heads/" + branch)
        if default:
            self.git("remote", "set-head", "origin", default)

    def facts(self) -> dict:
        return detect.resolve(self.root)

    def close(self) -> None:
        self.tmp.cleanup()


class ProjectFactsCase(unittest.TestCase):
    def repo(self, files: dict, **kw) -> Repo:
        repo = Repo(files, **kw)
        self.addCleanup(repo.close)
        return repo

    def whats(self, facts: dict) -> list:
        return [u["what"] for u in facts["unknown"]]


class TestTheMotiveShape(ProjectFactsCase):
    """A Rust root without a workspace, two crates below it, no CI, no hooks, branch main, no remote."""

    def setUp(self):
        self.repo_ = self.repo({
            "Cargo.toml": CARGO_PACKAGE,
            "src/main.rs": "fn main() {}\n",
            "crates/one/Cargo.toml": CARGO_PACKAGE,
            "crates/two/Cargo.toml": CARGO_PACKAGE,
        })
        self.facts = self.repo_.facts()

    def test_the_integration_branch_is_the_current_one(self):
        self.assertEqual(self.facts["integrationBranch"], {"name": "main", "source": "current"})

    def test_it_has_no_ci_hooks_or_queue(self):
        self.assertEqual(self.facts["boundary"], {
            "ci": {"present": False, "files": []},
            "hooks": {"present": False, "files": []},
            "queue": {"present": False},
        })
        self.assertIs(self.facts["boundary"]["ci"]["present"], False)

    def test_the_nested_crates_are_named_as_not_run(self):
        self.assertEqual(self.facts["commands"]["test"], "cargo test")
        nested = [u for u in self.facts["unknown"] if u["what"] == "nested Cargo.toml"]
        self.assertEqual(nested, [{"what": "nested Cargo.toml",
                                   "consequence": "2 nested Cargo.toml are not run by `cargo test`"}])

    def test_the_absence_of_ci_says_what_follows(self):
        ci = [u for u in self.facts["unknown"] if u["what"] == "CI and integration queue"]
        self.assertEqual(ci, [{"what": "CI and integration queue",
                               "consequence": "certification is local and nothing enforces it"}])

    def test_an_unmapped_stack_says_the_whole_suite_runs_for_what_it_cannot_map(self):
        [item] = [u for u in self.facts["unknown"] if u["what"] == "gate.affected strategy"]
        self.assertEqual(item["consequence"], "the task gate runs the whole suite unless every changed file is Python/JS source or plainly not code (those select only the tests they reach)")

    def test_detection_wrote_nothing(self):
        before = sorted(self.repo_.git("status", "--porcelain", "--ignored").splitlines())
        self.repo_.facts()
        self.assertEqual(before, sorted(self.repo_.git("status", "--porcelain", "--ignored").splitlines()))


class TestIntegrationBranchResolution(ProjectFactsCase):
    def test_a_remote_whose_default_is_main_and_develop_exists_is_ambiguous(self):
        repo = self.repo({"README.md": "x\n"})
        repo.remote("main", "develop", default="main")
        branch = repo.facts()["integrationBranch"]
        self.assertEqual(branch["name"], "")
        self.assertEqual(branch["source"], "ambiguous")
        self.assertEqual(branch["reason"], "both main and develop exist on the remote; declare gate.integrationBranch")

    def test_the_ambiguity_is_listed_as_unknown_with_its_reason(self):
        repo = self.repo({"README.md": "x\n"})
        repo.remote("main", "develop", default="main")
        [item] = [u for u in repo.facts()["unknown"] if u["what"] == "integration branch"]
        self.assertEqual(item["consequence"], "both main and develop exist on the remote; declare gate.integrationBranch")

    def test_declaring_the_branch_settles_it(self):
        repo = self.repo({"flow.config.json": json.dumps({"gate": {"integrationBranch": "develop"}})})
        repo.remote("main", "develop", default="main")
        self.assertEqual(repo.facts()["integrationBranch"], {"name": "develop", "source": "config"})
        self.assertNotIn("integration branch", self.whats(repo.facts()))

    def test_a_remote_with_only_main_is_its_default(self):
        repo = self.repo({"README.md": "x\n"})
        repo.remote("main", default="main")
        self.assertEqual(repo.facts()["integrationBranch"], {"name": "main", "source": "remote-default"})

    def test_a_remote_default_of_develop_is_not_ambiguous(self):
        repo = self.repo({"README.md": "x\n"}, branch="develop")
        repo.remote("develop", default="develop")
        self.assertEqual(repo.facts()["integrationBranch"], {"name": "develop", "source": "remote-default"})

    def test_origin_develop_with_no_known_default_is_ambiguous_too(self):
        repo = self.repo({"README.md": "x\n"})
        repo.remote("main", "develop")  # origin/HEAD unset: the checked-out main is not proof
        self.assertEqual(repo.facts()["integrationBranch"]["source"], "ambiguous")

    def test_a_malformed_declaration_is_refused_not_ignored(self):
        repo = self.repo({"flow.config.json": json.dumps({"gate": {"integrationBranch": ["develop"]}})})
        branch = repo.facts()["integrationBranch"]
        self.assertEqual((branch["name"], branch["source"]), ("", "ambiguous"))
        self.assertIn("malformed", branch["reason"])

    def test_a_directory_that_is_not_a_repository_has_no_branch(self):
        with tempfile.TemporaryDirectory() as root:
            branch = detect.resolve(root)["integrationBranch"]
        self.assertEqual((branch["name"], branch["source"]), ("", "unresolved"))
        self.assertIn("declare gate.integrationBranch", branch["reason"])

    def test_the_shared_resolver_returns_the_ref_to_compare_against(self):
        repo = self.repo({"README.md": "x\n"})
        self.assertEqual(integration_ready.resolve_branch(repo.root)["ref"], "main")
        repo.remote("main", default="main")
        self.assertEqual(integration_ready.resolve_branch(repo.root)["ref"], "origin/main")


class TestTheBoundary(ProjectFactsCase):
    def test_each_ci_system_is_recognised_by_presence(self):
        cases = {
            ".github/workflows/ci.yml": ".github/workflows/ci.yml",
            ".github/workflows/deploy.yaml": ".github/workflows/deploy.yaml",
            ".gitlab-ci.yml": ".gitlab-ci.yml",
            ".circleci/config.yml": ".circleci/config.yml",
            "azure-pipelines.yml": "azure-pipelines.yml",
            "bitbucket-pipelines.yml": "bitbucket-pipelines.yml",
            "Jenkinsfile": "Jenkinsfile",
        }
        for rel, expected in cases.items():
            with self.subTest(rel=rel):
                repo = self.repo({rel: "anything: at all\n"})
                ci = repo.facts()["boundary"]["ci"]
                self.assertEqual(ci, {"present": True, "files": [expected]})

    def test_a_workflows_folder_with_no_yaml_is_not_ci(self):
        repo = self.repo({".github/workflows/notes.txt": "x\n"})
        self.assertFalse(repo.facts()["boundary"]["ci"]["present"])

    def test_each_hook_manager_is_recognised(self):
        for rel in ("lefthook.yml", ".lefthook.yml", ".husky/pre-commit", ".pre-commit-config.yaml"):
            with self.subTest(rel=rel):
                repo = self.repo({rel: "x\n"})
                hooks = repo.facts()["boundary"]["hooks"]
                self.assertTrue(hooks["present"])
                self.assertEqual(len(hooks["files"]), 1)

    def test_a_repo_local_hooks_path_counts_and_the_default_does_not(self):
        repo = self.repo({"README.md": "x\n"})
        self.assertFalse(repo.facts()["boundary"]["hooks"]["present"])
        repo.git("config", "core.hooksPath", ".git/hooks")
        self.assertFalse(repo.facts()["boundary"]["hooks"]["present"])
        repo.git("config", "core.hooksPath", "tools/hooks")
        self.assertEqual(repo.facts()["boundary"]["hooks"],
                         {"present": True, "files": ["core.hooksPath=tools/hooks"]})

    def test_the_queue_is_whether_a_certifier_is_configured(self):
        repo = self.repo({"flow.config.json": json.dumps({"gate": {"certifier": {"command": ["sh", "q.sh"],
                                                                                 "covers": ["test"]}}})})
        facts = repo.facts()
        self.assertEqual(facts["boundary"]["queue"], {"present": True})
        self.assertNotIn("CI and integration queue", self.whats(facts))  # a queue alone is a boundary

    def test_agent_files_are_listed_by_presence(self):
        repo = self.repo({"AGENTS.md": "x\n", ".cursor/rules": "x\n"})
        self.assertEqual(repo.facts()["agentFiles"], ["AGENTS.md", ".cursor/"])
        self.assertEqual(self.repo({"README.md": "x\n"}).facts()["agentFiles"], [])


class TestNestedManifests(ProjectFactsCase):
    def test_a_rust_workspace_root_covers_its_crates(self):
        repo = self.repo({"Cargo.toml": CARGO_WORKSPACE, "crates/a/Cargo.toml": CARGO_PACKAGE})
        self.assertNotIn("nested Cargo.toml", self.whats(repo.facts()))

    def test_build_output_vendored_and_hidden_directories_are_not_counted(self):
        repo = self.repo({
            "Cargo.toml": CARGO_PACKAGE,
            "target/debug/x/Cargo.toml": CARGO_PACKAGE,
            ".deps/dep/Cargo.toml": CARGO_PACKAGE,
            "vendor/dep/Cargo.toml": CARGO_PACKAGE,
            ".claude/worktrees/w/Cargo.toml": CARGO_PACKAGE,
            "crates/real/Cargo.toml": CARGO_PACKAGE,
        })
        [item] = [u for u in repo.facts()["unknown"] if u["what"] == "nested Cargo.toml"]
        self.assertIn("1 nested Cargo.toml", item["consequence"])

    def test_the_walk_is_bounded_in_depth(self):
        repo = self.repo({"Cargo.toml": CARGO_PACKAGE, "a/b/c/d/e/Cargo.toml": CARGO_PACKAGE})
        self.assertNotIn("nested Cargo.toml", self.whats(repo.facts()))
        deeper = self.repo({"Cargo.toml": CARGO_PACKAGE, "a/b/c/d/Cargo.toml": CARGO_PACKAGE})
        self.assertIn("nested Cargo.toml", self.whats(deeper.facts()))

    def test_node_packages_outside_the_declared_workspaces_are_not_run(self):
        pkg = json.dumps({"scripts": {"test": "vitest"}, "devDependencies": {"vitest": "^1"},
                          "workspaces": ["packages/*"]})
        repo = self.repo({
            "package.json": pkg,
            "packages/a/package.json": "{}",
            "tools/helper/package.json": "{}",
            "examples/demo/package.json": "{}",
        })
        [item] = [u for u in repo.facts()["unknown"] if u["what"] == "nested package.json"]
        self.assertIn("2 nested package.json are not run by", item["consequence"])

    def test_node_packages_inside_a_pnpm_workspace_are_covered(self):
        repo = self.repo({
            "package.json": json.dumps({"scripts": {"test": "vitest"}, "devDependencies": {"vitest": "^1"}}),
            "pnpm-workspace.yaml": "packages:\n  - 'packages/*'\n",
            "packages/a/package.json": "{}",
        })
        self.assertNotIn("nested package.json", self.whats(repo.facts()))

    def test_python_nested_projects_are_named(self):
        repo = self.repo({"pyproject.toml": "[project]\nname='x'\n", "libs/one/pyproject.toml": "[project]\n"})
        [item] = [u for u in repo.facts()["unknown"] if u["what"] == "nested pyproject.toml"]
        self.assertIn("1 nested pyproject.toml are not run by", item["consequence"])

    def test_a_declared_test_command_is_not_second_guessed(self):
        repo = self.repo({
            "Cargo.toml": CARGO_PACKAGE, "crates/a/Cargo.toml": CARGO_PACKAGE,
            "flow.config.json": json.dumps({"commands": {"test": "cargo test --workspace"}}),
        })
        self.assertNotIn("nested Cargo.toml", self.whats(repo.facts()))


class TestWhatIsMissing(ProjectFactsCase):
    def test_no_test_command_says_the_gate_cannot_verify(self):
        repo = self.repo({"README.md": "x\n"})
        [item] = [u for u in repo.facts()["unknown"] if u["what"] == "test command"]
        self.assertEqual(item["consequence"], "rein gate cannot verify; rein status exits 126")

    def test_a_declared_affected_strategy_is_not_unknown(self):
        repo = self.repo({"Cargo.toml": CARGO_PACKAGE,
                          "flow.config.json": json.dumps({"gate": {"affected": {"rust": "cargo test"}}})})
        self.assertNotIn("gate.affected strategy", self.whats(repo.facts()))


class TestVerified(ProjectFactsCase):
    def setUp(self):
        cache = tempfile.TemporaryDirectory()
        self.addCleanup(cache.cleanup)
        patcher = mock.patch.dict(os.environ, {"REIN_CACHE_DIR": cache.name})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_slot_that_never_passed_says_never(self):
        repo = self.repo({"Cargo.toml": CARGO_PACKAGE})
        self.assertEqual(repo.facts()["verified"]["test"], "never")

    def test_a_recorded_pass_gives_its_time_and_the_median(self):
        repo = self.repo({"Cargo.toml": CARGO_PACKAGE})
        for seconds in (10.0, 30.0, 20.0):
            gate_cache.record_pass("app", "test", "cargo test", seconds)
        verified = repo.facts()["verified"]["test"]
        self.assertEqual(verified["medianSeconds"], 20.0)
        self.assertEqual(verified["passes"], 3)
        self.assertRegex(verified["lastPassAt"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

    def test_the_median_of_an_even_history_is_the_middle_pair(self):
        repo = self.repo({"Cargo.toml": CARGO_PACKAGE})
        for seconds in (10.0, 20.0, 30.0, 40.0):
            gate_cache.record_pass("app", "test", "cargo test", seconds)
        self.assertEqual(repo.facts()["verified"]["test"]["medianSeconds"], 25.0)

    def test_the_median_joins_the_whole_suite_consequence(self):
        repo = self.repo({"Cargo.toml": CARGO_PACKAGE})
        gate_cache.record_pass("app", "test", "cargo test", 230.0)
        [item] = [u for u in repo.facts()["unknown"] if u["what"] == "gate.affected strategy"]
        self.assertEqual(item["consequence"], "the task gate runs the whole suite unless every changed file is Python/JS source or plainly not code (those select only the tests they reach) (median 230s over its last 1 pass(es))")

    def test_a_pass_of_another_command_is_not_this_ones(self):
        repo = self.repo({"Cargo.toml": CARGO_PACKAGE})
        gate_cache.record_pass("app", "test", "cargo nextest run", 5.0)
        self.assertEqual(repo.facts()["verified"]["test"], "never")

    def test_outside_a_git_checkout_nothing_is_verified(self):
        with tempfile.TemporaryDirectory() as root:
            with open(os.path.join(root, "Cargo.toml"), "w", encoding="utf-8") as fh:
                fh.write(CARGO_PACKAGE)
            self.assertEqual(detect.resolve(root)["verified"]["test"], "never")


class TestTheOutputKeepsItsShape(ProjectFactsCase):
    def test_the_existing_keys_are_still_there_and_the_new_ones_are_added(self):
        facts = self.repo({"README.md": "x\n"}).facts()
        for key in ("schema", "root", "stack", "commands", "commandSources", "missingCommands", "capabilities",
                    "verifyPolicy", "gate", "boundary", "agentFiles", "integrationBranch", "unknown", "verified"):
            self.assertIn(key, facts)
        self.assertEqual(facts["schema"], 1)  # additive keys only: nothing reads the number to branch on it
        json.dumps(facts)


class TestTheDriverLookIsCheap(ProjectFactsCase):
    """A driver resolves the same tree many times a minute and reads only commands and config."""

    def test_without_facts_nothing_is_spawned_and_the_facts_are_absent(self):
        repo = self.repo({"Cargo.toml": CARGO_PACKAGE})
        with mock.patch("subprocess.run", side_effect=AssertionError("spawned a process")):
            lean = detect.resolve(repo.root, facts=False)
            strict = detect.resolve_strict(repo.root)
        for result in (lean, strict):
            self.assertEqual(result["commands"]["test"], "cargo test")
            for key in ("boundary", "agentFiles", "integrationBranch", "verified", "unknown"):
                self.assertNotIn(key, result)

    def test_the_default_carries_the_facts(self):
        repo = self.repo({"Cargo.toml": CARGO_PACKAGE})
        self.assertIn("integrationBranch", detect.resolve(repo.root))


if __name__ == "__main__":
    unittest.main()
