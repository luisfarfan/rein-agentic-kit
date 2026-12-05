"""The standing project brief (project_brief.py): deterministic, capped, empty when the project
declares nothing, and a lookup that answers only an exact declared fact."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "plugins", "rein", "lib"))
import project_brief as pb  # noqa: E402


def git(root, *args):
    subprocess.run(["git", "-C", root, *args], check=True, capture_output=True,
                   env=dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
                            GIT_COMMITTER_EMAIL="t@t"))


class Project(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.realpath(self.tmp.name)

    def write(self, name, text="x\n", root=None):
        path = os.path.join(root or self.root, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)

    def config(self, cfg):
        self.write("flow.config.json", json.dumps(cfg))

    def repo(self):
        git(self.root, "init", "-q", "-b", "main")


class TestRender(Project):
    def test_a_project_that_declares_nothing_gets_no_section(self):
        self.assertEqual(pb.render(pb.gather(self.root)), [])
        self.assertEqual(pb.render({}), [])
        self.assertEqual(pb.render(None), [])

    def test_the_section_is_deterministic(self):
        self.config({"commands": {"test": "make test", "lint": "make lint", "testOne": "pytest {target}"}})
        self.write("AGENTS.md")
        first = pb.render(pb.gather(self.root, "origin/develop", ["export A=1"]))
        again = pb.render(pb.gather(self.root, "origin/develop", ["export A=1"]))
        self.assertEqual(first, again)
        self.assertEqual(first[0], pb.HEADER)

    def test_it_states_the_declared_facts_in_a_fixed_order(self):
        self.config({"commands": {"build": "make b", "lint": "make l", "install": "make i",
                                  "testOne": "pytest {target}", "test": "make t"}})
        self.write("AGENTS.md")
        text = "\n".join(pb.render(pb.gather(self.root, "origin/develop", ["export A=1"])))
        marks = ["Integration branch: origin/develop", "Test environment", "- install: `make i`",
                 "- test: `make t`", "- testOne: `pytest {target}`", "- lint: `make l`", "- build: `make b`",
                 "Rule files (binding"]
        positions = [text.index(m) for m in marks]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("[flow.config.json]", text)
        self.assertIn("put it where {target} is", text)

    def test_an_undeclared_command_is_left_out(self):
        self.config({"commands": {"test": "make t"}})
        text = "\n".join(pb.render(pb.gather(self.root)))
        self.assertNotIn("lint", text)
        self.assertNotIn("Integration", text)
        self.assertNotIn("Rule files", text)

    def test_the_section_is_capped_even_with_hostile_input(self):
        facts = {"integration": "x" * 5000, "env": ["e"] * 500,
                 "commands": {s: {"cmd": "c" * 10000, "source": "s" * 400} for s in pb.SLOTS},
                 "rules": [{"path": "rules/%03d.md" % i, "reaches": i % 2 == 0} for i in range(500)]}
        lines = pb.render(facts)
        self.assertLessEqual(len(lines), pb.MAX_LINES)
        self.assertLess(len("\n".join(lines)), 6000)
        self.assertIn("(+", "\n".join(lines))  # the rule files name a bounded few and say how many more

    def test_a_command_too_long_to_show_whole_is_named_never_cut(self):
        self.config({"commands": {"test": "echo " + "a" * (pb.INLINE_CAP + 1)}})
        text = "\n".join(pb.render(pb.gather(self.root)))
        self.assertIn("too long to show", text)
        self.assertNotIn("aaaaaaaaaa", text)

    def test_a_malformed_resolution_never_raises(self):
        for facts in ({"commands": "nope"}, {"commands": {"test": 3}}, {"rules": [None, 4, {"path": 1}]},
                      {"integration": 5}):
            self.assertIsInstance(pb.render(facts), list)


class TestRuleFiles(Project):
    def test_an_untracked_or_ignored_rule_file_does_not_reach_the_worktree(self):
        """What Orca makes for a worker is a git worktree of the base ref: this is git's own behaviour,
        shown on a real checkout, which is why the brief says which rule files are local-only."""
        self.repo()
        self.write("AGENTS.md", "committed rules\n")
        self.write("CLAUDE.local.md", "ignored local rules\n")
        self.write(".claude/rules/a.md", "untracked rule\n")
        self.write(".gitignore", "CLAUDE.local.md\n")
        git(self.root, "add", "AGENTS.md", ".gitignore")
        git(self.root, "commit", "-q", "-m", "init")
        worker = os.path.join(self.tmp.name, "worker")
        git(self.root, "worktree", "add", "-q", worker, "-b", "worker")
        self.assertTrue(os.path.exists(os.path.join(worker, "AGENTS.md")))
        self.assertFalse(os.path.exists(os.path.join(worker, "CLAUDE.local.md")))
        self.assertFalse(os.path.exists(os.path.join(worker, ".claude", "rules", "a.md")))
        found = {r["path"]: r["reaches"] for r in pb.rule_files(self.root)}
        self.assertEqual(found, {"AGENTS.md": True, "CLAUDE.local.md": False, ".claude/rules/a.md": False})

    def test_the_brief_names_what_the_worker_will_and_will_not_have(self):
        self.repo()
        self.write("AGENTS.md")
        self.write("CLAUDE.md")
        self.write("CLAUDE.local.md")
        git(self.root, "add", "AGENTS.md", "CLAUDE.md")
        git(self.root, "commit", "-q", "-m", "init")
        text = "\n".join(pb.render(pb.gather(self.root)))
        self.assertIn("Rule files (binding; read them before editing): AGENTS.md, CLAUDE.md", text)
        self.assertIn("Not in your worktree", text)
        self.assertIn("CLAUDE.local.md", text.split("Not in your worktree")[1])

    def test_a_file_committed_only_in_the_checkout_but_not_at_the_base_ref_does_not_reach(self):
        self.repo()
        self.write("README.md")
        git(self.root, "add", "README.md")
        git(self.root, "commit", "-q", "-m", "init")
        git(self.root, "branch", "base")
        self.write("AGENTS.md")
        git(self.root, "add", "AGENTS.md")
        git(self.root, "commit", "-q", "-m", "rules")
        self.assertTrue(pb.rule_files(self.root)[0]["reaches"])
        self.assertFalse(pb.rule_files(self.root, "base")[0]["reaches"])
        self.assertTrue(pb.rule_files(self.root, "no-such-ref")[0]["reaches"], "an unknown ref falls back to HEAD")

    def test_outside_git_reaching_is_unknown_and_the_file_is_still_named(self):
        self.write("AGENTS.md")
        self.assertEqual(pb.rule_files(self.root), [{"path": "AGENTS.md", "reaches": None}])
        self.assertIn("AGENTS.md", "\n".join(pb.render(pb.gather(self.root))))


BIN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "plugins", "rein", "bin", "rein")


class TestDoctorFlagsLocalOnlyRules(Project):
    def doctor(self, *args):
        env = dict(os.environ, HOME=self.tmp.name)
        return subprocess.run([sys.executable, BIN, "doctor", self.root, *args], capture_output=True, text=True,
                              env=env, timeout=60)

    def committed_and_local(self):
        self.repo()
        self.write("AGENTS.md")
        self.write("CLAUDE.local.md")
        git(self.root, "add", "AGENTS.md")
        git(self.root, "commit", "-q", "-m", "init")

    def test_doctor_names_a_rule_file_that_will_not_reach_workers(self):
        self.committed_and_local()
        out = self.doctor().stdout
        self.assertIn("rule files  : AGENTS.md, CLAUDE.local.md (LOCAL ONLY)", out)
        self.assertIn("WARNING: CLAUDE.local.md are only in this checkout", out)

    def test_doctor_json_carries_the_rule_files_additively(self):
        self.committed_and_local()
        report = json.loads(self.doctor("--json").stdout)
        self.assertEqual(report["ruleFiles"], [{"path": "AGENTS.md", "reaches": True},
                                               {"path": "CLAUDE.local.md", "reaches": False}])
        self.assertIn("project", report)

    def test_doctor_says_nothing_new_without_rule_files(self):
        self.repo()
        self.assertNotIn("rule files", self.doctor().stdout)


class TestClassify(unittest.TestCase):
    def test_the_class_is_read_leniently(self):
        for text in ("operational: how do I run the tests?", "Operational - how do I run the tests?",
                     "[operational] how do I run the tests?", "  OPERATIONAL : how do I run the tests?"):
            self.assertEqual(pb.classify(text), ("operational", "how do I run the tests?"), text)
        self.assertEqual(pb.classify("scope: is B in?"), ("scope", "is B in?"))
        self.assertEqual(pb.classify("product: REST or GraphQL?"), ("product", "REST or GraphQL?"))

    def test_missing_or_unknown_class_is_unclassified_and_the_text_is_untouched(self):
        for text in ("REST or GraphQL?", "urgent: what now?", "operationally speaking, is it fine?",
                     "operational how do I run it", "", "tooling: the tests"):
            self.assertEqual(pb.classify(text), ("", text), text)


class TestLookup(Project):
    def facts(self):
        self.config({"commands": {"test": "make test", "testOne": "pytest {target}", "lint": "make lint"}})
        return pb.gather(self.root, "origin/develop", ["export A=1"], integration_source="orca worktreeBaseRef")

    def test_a_canonical_question_about_a_declared_command_is_answered_with_its_source(self):
        reply, source, fact = pb.lookup(self.facts(), "What is the test command?")
        self.assertIn("`make test`", reply)
        self.assertEqual((source, fact), ("flow.config.json commands.test", "test"))
        reply, _, fact = pb.lookup(self.facts(), "how do I run ONE test")
        self.assertIn("`pytest {target}`", reply)

    def test_integration_branch_and_environment_are_answered_from_what_is_declared(self):
        reply, source, fact = pb.lookup(self.facts(), "which branch is the integration branch?")
        self.assertIn("`origin/develop`", reply)
        self.assertEqual(source, "orca worktreeBaseRef")
        reply, source, fact = pb.lookup(self.facts(), "How do I set the test environment?")
        self.assertIn("export A=1", reply)
        self.assertEqual(source, "gate.env")

    def test_an_undeclared_fact_is_not_answered(self):
        facts = self.facts()
        for question in ("what is the build command", "how do i install dependencies", "what is the typecheck command"):
            self.assertIsNone(pb.lookup(facts, question), question)
        self.assertIsNone(pb.lookup({}, "what is the test command"))
        self.assertIsNone(pb.lookup(None, "what is the test command"))

    def test_anything_beyond_an_exact_phrasing_is_not_answered(self):
        facts = self.facts()
        for question in ("what is the test command for the web package?",
                         "what is the test command, and why does it fail?",
                         "the test command fails: what is the test command",
                         "how do I run tests in watch mode", "which tests should I run?",
                         "can I use pnpm instead of the test command?", "", "test"):
            self.assertIsNone(pb.lookup(facts, question), question)

    def test_a_command_too_long_to_show_whole_is_never_answered(self):
        facts = {"commands": {"test": {"cmd": "x" * (pb.INLINE_CAP + 1), "source": "flow.config.json"}}}
        self.assertIsNone(pb.lookup(facts, "what is the test command"))


if __name__ == "__main__":
    unittest.main()
