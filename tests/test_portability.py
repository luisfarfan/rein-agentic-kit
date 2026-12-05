"""Defects experiment E4 found running REIN unconfigured on a Rust project (F01-F10, F17, F19).

Every barrier REIN puts in front of a change (the task gate, the "proves nothing" guard, `rein status`)
was shaped by Python/JS and failed open in another stack: it passed without running a test. Each case
here is a negative control: a red test must turn the barrier red, or the barrier must say it could not tell.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REIN = os.path.join(os.path.dirname(HERE), "plugins", "rein", "bin", "rein")
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "plugins", "rein", "lib"))

import affected  # noqa: E402

GIT_ENV = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com", GIT_CONFIG_GLOBAL="/dev/null",
               GIT_CONFIG_SYSTEM="/dev/null", LC_ALL="C")

RUST = {"stack": "rust", "commands": {"test": "cargo test", "testOne": "cargo test {target}"}}
PY = {"stack": "python", "commands": {"test": "uv run pytest -q tests/unit",
                                      "testOne": "uv run pytest -q {target}"}}
NODE = {"stack": "node", "packageManager": "pnpm", "commands": {"test": "pnpm vitest run"}}


class Repo(unittest.TestCase):
    """A throwaway git repository on `main` plus a feature branch, with state kept inside the sandbox."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = os.path.realpath(os.path.join(self.tmp, "proj"))
        os.makedirs(self.root)
        self.env = dict(GIT_ENV, REIN_GATE_LOG_DIR=os.path.join(self.tmp, "logs"),
                        REIN_CACHE_DIR=os.path.join(self.tmp, "cache"),
                        REIN_STATE_DIR=os.path.join(self.tmp, "state"))
        self.git("init", "-q", "-b", "main")

    def git(self, *args):
        proc = subprocess.run(["git", "-C", self.root, *args], capture_output=True, text=True, env=self.env)
        if proc.returncode:
            raise AssertionError("git %s failed: %s" % (" ".join(args), proc.stderr))
        return proc.stdout.strip()

    def write(self, rel, text=""):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)

    def config(self, **cfg):
        self.write("flow.config.json", json.dumps(cfg))

    def commit(self, message="c"):
        self.git("add", "-A", "--", ".", ":(exclude).rein")
        self.git("commit", "-q", "-m", message)

    def rein(self, *args, cwd=None):
        return subprocess.run([sys.executable, REIN, *args], capture_output=True, text=True, env=self.env,
                              cwd=cwd or self.root)

    def snapshot(self):
        out = {}
        for folder in (self.root, os.path.join(self.tmp, "logs"), os.path.join(self.tmp, "cache"),
                       os.path.join(self.tmp, "state")):
            for base, dirs, names in os.walk(folder):
                dirs[:] = [d for d in dirs if d != ".git"]
                for name in names:
                    path = os.path.join(base, name)
                    with open(path, "rb") as fh:
                        out[path] = fh.read()
        return out


class TestUnmappedStackNeverPassesSilently(unittest.TestCase):
    """F01: the mapper answers "no tests affected" only for files it can reason about."""

    def compute(self, changed, resolved=RUST):
        return affected.compute("/nonexistent-root", resolved, changed)

    def test_a_source_file_of_an_unmapped_stack_runs_the_whole_suite(self):
        out = self.compute(["crates/schema/src/validate.rs"])
        self.assertEqual(out["mode"], "full", out)
        self.assertIn("crates/schema/src/validate.rs", out["reason"])
        self.assertIn("cannot map", out["reason"])

    def test_prose_and_media_alone_still_select_nothing(self):
        out = self.compute(["README.md", "docs/guide.rst", "assets/logo.png", "LICENSE"])
        self.assertEqual((out["mode"], out["targets"]), ("none", []), out)

    def test_one_unmappable_file_among_docs_is_enough(self):
        self.assertEqual(self.compute(["README.md", "src/lib.rs"])["mode"], "full")

    def test_a_manifest_or_script_is_code_the_mapper_cannot_reason_about(self):
        for path in ("Cargo.toml", "Cargo.lock", "build.rs", "Makefile", "scripts/ci.sh", "go.mod", "config.yml"):
            with self.subTest(path=path):
                self.assertEqual(self.compute([path])["mode"], "full", path)

    def test_a_stack_with_no_name_at_all_is_unmapped_too(self):
        cfg = {"commands": {"test": "make test", "testOne": "make test T={target}"}}
        self.assertEqual(self.compute(["src/main.c"], cfg)["mode"], "full")

    def test_python_files_in_an_unmapped_stack_keep_their_mapping(self):
        self.assertEqual(self.compute(["scripts/gen.py"])["mode"], "none")

    # What REIN already maps does not change by a byte: these are the answers it gave before F01.
    def test_python_and_node_keep_answering_none_for_files_outside_their_mapping(self):
        for path in ("config/x.yml", "scripts/run.sh", "Makefile", "data.json", "src/ext.c", "src/lib.rs"):
            with self.subTest(path=path):
                py = self.compute([path], PY)
                self.assertEqual((py["mode"], py["reason"]), ("none", "no test is affected by the changed files"))
                node = self.compute([path], NODE)
                self.assertEqual((node["mode"], node["reason"]), ("none", "no test is affected by the changed files"))


class TestTaskGateEndToEnd(Repo):
    """The E4 negative control: a red test committed on the branch must turn the task gate red."""

    def project(self, cfg, tracked=("src/lib.rs",)):
        self.config(**cfg)
        self.write("README.md", "base\n")
        self.commit("base")
        self.git("checkout", "-q", "-b", "feature")
        for rel in tracked:
            self.write(rel, "changed\n")
        self.commit("feature")

    def test_a_red_test_command_turns_the_task_gate_red_for_a_file_the_mapper_does_not_know(self):
        self.project({"commands": {"test": "sh -c 'echo cargo-says-red; exit 1'", "testOne": "echo {target}"}})
        res = self.rein("gate", self.root, "--tier", "task", "--base", "main", "--no-cache")
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn("FAIL", res.stdout)
        self.assertIn("src/lib.rs", res.stdout)  # the log says why the whole suite ran

    def test_the_reason_is_in_the_json_report(self):
        self.project({"commands": {"test": "true", "testOne": "echo {target}"}})
        res = self.rein("gate", self.root, "--tier", "task", "--base", "main", "--no-cache", "--json")
        report = json.loads(res.stdout)["report"]
        self.assertEqual(report["affected"]["mode"], "full")
        self.assertIn("src/lib.rs", report["affected"]["reason"])
        self.assertEqual(report["results"]["test"]["outcome"], "ok")

    def test_a_python_project_is_unchanged_a_file_with_no_test_selects_none(self):
        self.project({"stack": "python", "commands": {"test": "sh -c 'exit 1'",
                                                      "testOne": "echo {target}"}}, tracked=("pkg/mod.py",))
        res = self.rein("gate", self.root, "--tier", "task", "--base", "main", "--no-cache")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("no test is affected", res.stdout)


class TestAnnouncedMatchesExecuted(Repo):
    """F07: `detect`'s `unknown` says what the task gate does; it must be what the task gate does."""

    def announced(self):
        resolved = json.loads(self.rein("detect", self.root).stdout)
        [item] = [u for u in resolved["unknown"] if u["what"] == "gate.affected strategy"]
        return resolved, item["consequence"]

    def test_an_unmapped_stack_announces_the_whole_suite_and_runs_it(self):
        self.config(stack="rust", commands={"test": "cargo test", "testOne": "cargo test {target}"})
        self.write("src/lib.rs", "x\n")
        self.commit("base")
        resolved, text = self.announced()
        self.assertEqual(affected.describe(resolved)["unmapped"], "full")
        self.assertIn("runs the whole suite unless every changed file is Python/JS source", text)
        executed = affected.compute(self.root, resolved, ["src/lib.rs"])
        self.assertEqual(executed["mode"], "full")

    def test_a_mapped_stack_announces_a_selection_and_makes_one(self):
        self.config(stack="python", commands={"test": "pytest", "testOne": "pytest {target}"})
        self.write("pkg/mod.py", "x = 1\n")
        self.commit("base")
        resolved, text = self.announced()
        self.assertEqual(affected.describe(resolved)["unmapped"], "selection")
        self.assertNotIn("whole suite", text)
        self.assertIn("runs only the tests the change reaches", text)
        executed = affected.compute(self.root, resolved, ["config/x.yml"])
        self.assertEqual(executed["mode"], "none")

    def test_with_no_testone_there_is_no_selection_and_the_whole_suite_is_announced_and_run(self):
        self.config(commands={"test": "make test"})
        self.write("a.c", "x\n")
        self.commit("base")
        resolved, text = self.announced()
        self.assertEqual(text, "the task gate runs the whole suite")
        self.assertEqual(affected.compute(self.root, resolved, ["a.c"])["mode"], "full")

    def test_the_announcement_comes_from_the_function_that_decides(self):
        for cfg in (RUST, PY, NODE, {"commands": {"test": "make test"}}):
            with self.subTest(stack=cfg.get("stack")):
                described = affected.describe(cfg)
                self.assertEqual(described["strategy"], affected.strategy(cfg))
                probe = "src/odd.zzz"
                mode = affected.compute("/nonexistent-root", cfg, [probe])["mode"]
                self.assertEqual(described["unmapped"] == "full", mode == "full", (described, mode))


if __name__ == "__main__":
    unittest.main()
