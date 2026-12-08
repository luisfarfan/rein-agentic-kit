"""The one table of flow.config.json keys: a removed key and an unknown key are configuration errors
that every command that reads the file refuses to run on (exit 126), and `rein context` prints.
A silently ignored key can switch a policy off (`ship.riskyPaths` after 3.0, `review.riskypaths`)."""

from __future__ import annotations

import _state  # noqa: F401  (isolates the drivers' state home)
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
LIB = os.path.join(REPO, "plugins", "rein", "lib")
REIN = os.path.join(REPO, "plugins", "rein", "bin", "rein")
sys.path.insert(0, LIB)

import config_keys  # noqa: E402
from test_quick_driver import DriverCase  # noqa: E402
import detect  # noqa: E402

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


def nested(path: str, value):
    out = value
    for part in reversed(path.split(".")):
        out = {part: out}
    return out


class TestTable(unittest.TestCase):
    def test_a_removed_key_is_an_error_that_names_its_replacement(self):
        for path, text in config_keys.REMOVED.items():
            with self.subTest(path=path):
                found = config_keys.errors(nested(path, "x"))
                self.assertEqual(len(found), 1, found)
                self.assertIn(path, found[0])
                self.assertIn(text, found[0])

    def test_ship_riskyPaths_points_at_review_riskyPaths(self):
        found = config_keys.errors({"ship": {"riskyPaths": ["**/auth/**"]}})
        self.assertEqual(len(found), 1)
        self.assertIn("review.riskyPaths", found[0])

    def test_an_unknown_key_is_an_error_that_names_it(self):
        for path in ("review.riskypaths", "bogus", "gate.certifier.cmd", "ship.maxRetrys", "verify.mod",
                     "worktree.base", "plan.paths", "gate.execution.queue"):
            with self.subTest(path=path):
                found = config_keys.errors(nested(path, "x"))
                self.assertEqual(len(found), 1, found)
                self.assertIn(path, found[0])
                self.assertIn("not a known key", found[0])

    def test_a_typo_names_the_key_it_is_close_to(self):
        self.assertIn("review.riskyPaths", config_keys.errors({"review": {"riskypaths": []}})[0])

    def test_free_form_entries_and_comments_are_not_errors(self):
        cfg = {"$comment": "x", "commands": {"test": "t", "myCustomSlot": "c", "$comment": "x"},
               "gate": {"env": {"APP_DB": "db_{worktree}"}, "areas": {"src/**": "t"}, "$prepare": "x",
                        "affected": {"python": "pytest", "go": "x {tests}"},
                        "execution": {"slots": {"test": "p"}, "runner": ["r"]},
                        "certifier": {"command": ["c"], "covers": ["test"], "$c": 1}},
               "ship": {"models": {"implement": ["claude/sonnet"], "$models": "x"}}}
        self.assertEqual(config_keys.errors(cfg), [])

    def test_a_removed_command_slot_is_still_removed(self):
        self.assertIn("commands.testAffected", config_keys.errors({"commands": {"testAffected": "x"}})[0])

    def test_gate_affected_angular_is_a_removed_value(self):
        for cfg in ({"gate": {"affected": "angular"}}, {"gate": {"affected": {"node": "angular"}}}):
            found = config_keys.errors(cfg)
            self.assertEqual(len(found), 1, cfg)
            self.assertIn("angular", found[0])
            self.assertIn("{tests}", found[0])
        self.assertEqual(config_keys.errors({"gate": {"affected": "vitest"}}), [])

    def test_a_value_of_the_wrong_type_is_an_error_but_what_a_reader_checks_is_its_own(self):
        # J06: the shape of every other value is this module's (see tests/test_config_shape.py)
        for cfg in ({}, None):
            self.assertEqual(config_keys.errors(cfg), [], cfg)
        for cfg in ([], {"ship": []}, {"gate": "x"}, {"commands": []}):
            self.assertEqual(len(config_keys.errors(cfg)), 1, cfg)
        # `gate.certifier` is checked, with its own message, by integration_ready.certifier
        self.assertEqual(config_keys.errors({"gate": {"certifier": "x"}}), [])

    def test_every_known_key_is_read_by_some_module(self):
        source = ""
        for name in os.listdir(LIB):
            if name.endswith(".py") and name != "config_keys.py":
                with open(os.path.join(LIB, name), encoding="utf-8") as fh:
                    source += fh.read()
        for path in config_keys.KEYS:
            leaf = path.rsplit(".", 1)[-1]
            self.assertRegex(source, r"""["']%s["']""" % re.escape(leaf), path)

    def test_the_model_responsibilities_are_the_table_s(self):
        import quota
        self.assertEqual(tuple(quota.RESPONSIBILITIES), config_keys.children("ship.models"))


class TestDocsAgree(unittest.TestCase):
    def test_the_example_config_is_valid_and_documents_every_key(self):
        path = os.path.join(REPO, "plugins", "rein", "flow.config.example.json")
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        example = json.loads(text)
        self.assertEqual(config_keys.errors(example), [])
        comments = " ".join(re.findall(r'"\$[^"]*"\s*:\s*"((?:[^"\\]|\\.)*)"', text))
        for key in config_keys.KEYS:
            node, ok = example, True
            for part in key.split("."):
                if isinstance(node, dict) and part in node:
                    node = node[part]
                else:
                    ok = False
                    break
            self.assertTrue(ok or key.rsplit(".", 1)[-1] in comments, "%s is in neither the keys nor the comments "
                            "of flow.config.example.json" % key)

    def test_the_reference_documents_every_key(self):
        with open(os.path.join(REPO, "docs", "reference.md"), encoding="utf-8") as fh:
            text = fh.read()
        for key in config_keys.KEYS:
            self.assertIn(key, text, "%s is not in docs/reference.md" % key)

    def test_the_removed_keys_are_in_the_migration_guide(self):
        with open(os.path.join(REPO, "docs", "migration-3.0.md"), encoding="utf-8") as fh:
            text = fh.read()
        for key in config_keys.REMOVED:
            self.assertIn(key.rsplit(".", 1)[-1], text, "%s is not in docs/migration-3.0.md" % key)


class Project(unittest.TestCase):
    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp(prefix="cfgkeys-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.env = dict(os.environ, REIN_GATE_LOG_DIR=os.path.join(self.root, "logs"),
                        REIN_CACHE_DIR=os.path.join(self.root, "cache"), **GIT_ENV)
        self.repo = os.path.join(self.root, "repo")
        os.makedirs(self.repo)
        self.git("init", "-q", "-b", "main")
        self.config({"commands": {"test": "touch ran-marker"}})
        with open(os.path.join(self.repo, "tasks.md"), "w") as fh:
            fh.write("# plan\n\n- [ ] T001 do it\n  - Verification: `true`\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "c")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")  # published: the work is what is not on it

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.repo, env=self.env, capture_output=True, check=True)

    def config(self, cfg):
        with open(os.path.join(self.repo, "flow.config.json"), "w") as fh:
            json.dump(cfg, fh)

    def rein(self, *args):
        proc = subprocess.run([sys.executable, REIN, *args], cwd=self.repo, capture_output=True, text=True,
                              env=self.env, timeout=60)
        return proc.returncode, proc.stdout, proc.stderr


class TestCommandsRefuseABadConfig(Project):
    def bad(self, cfg=None):
        self.config(cfg or {"commands": {"test": "touch ran-marker"}, "ship": {"riskyPaths": ["**/auth/**"]}})

    def test_context_prints_the_errors_and_still_exits_0(self):
        self.bad()
        code, out, _ = self.rein("context")
        self.assertEqual(code, 0, out)
        self.assertRegex(out, r"CONFIG ERROR: ship\.riskyPaths was removed: use review\.riskyPaths")
        code, out, _ = self.rein("context", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(len(json.loads(out)["configErrors"]), 1)

    def test_a_clean_config_has_no_config_errors(self):
        code, out, _ = self.rein("context", "--json")
        self.assertEqual(json.loads(out).get("configErrors"), None)
        self.assertNotIn("CONFIG ERROR", self.rein("context")[1])

    def test_gate_exits_126_and_runs_nothing(self):
        self.bad()
        code, out, _ = self.rein("gate")
        self.assertEqual(code, 126, out)
        self.assertIn("ship.riskyPaths", out)
        self.assertFalse(os.path.exists(os.path.join(self.repo, "ran-marker")))
        code, out, _ = self.rein("gate", "--json")
        data = json.loads(out)
        self.assertEqual((code, data["decision"]["exit"]), (126, 126))
        self.assertIn("ship.riskyPaths", " ".join(data["report"]["configErrors"]))

    def test_a_typo_in_a_policy_key_is_refused_not_ignored(self):
        self.bad({"commands": {"test": "touch ran-marker"}, "review": {"riskypaths": ["**/auth/**"]}})
        code, out, _ = self.rein("gate")
        self.assertEqual(code, 126, out)
        self.assertIn("review.riskypaths", out)

    def test_plan_source_stops_gate(self):
        self.bad({"commands": {"test": "touch ran-marker"}, "plan": {"source": "openspec"}})
        code, out, _ = self.rein("gate")
        self.assertEqual(code, 126, out)
        self.assertIn("plan.source", out)

    def test_plan_exits_126_in_every_form(self):
        self.bad()
        for args in (("plan",), ("plan", "--check"), ("plan", "--gate")):
            code, out, _ = self.rein(*args)
            self.assertEqual(code, 126, (args, out))
            self.assertIn("ship.riskyPaths", out)

    def test_review_exits_126(self):
        self.bad()
        for args in (("review", "check", "--change", "c"),
                     ("review", "record", "--change", "c", "--verdict", "approved", "--files", "a")):
            code, out, _ = self.rein(*args)
            self.assertEqual(code, 126, (args, out))
            self.assertIn("ship.riskyPaths", out)

    def test_status_exits_126(self):
        self.bad()
        code, out, _ = self.rein("status")
        self.assertEqual(code, 126, out)
        self.assertIn("ship.riskyPaths", out)

    def test_env_exits_126_and_prints_nothing_to_eval(self):
        self.bad()
        code, out, err = self.rein("env")
        self.assertEqual((code, out), (126, ""))
        self.assertIn("ship.riskyPaths", err)

    def test_done_exits_126(self):
        self.bad()
        code, out, _ = self.rein("done", "c")
        self.assertEqual(code, 126, out)
        self.assertIn("ship.riskyPaths", out)

    def test_a_valid_config_still_runs(self):
        self.config({"commands": {"test": "touch ran-marker", "custom": "x"}, "review": {"riskyPaths": ["a/**"]}})
        code, out, _ = self.rein("gate")
        self.assertNotEqual(code, 126, out)
        self.assertTrue(os.path.exists(os.path.join(self.repo, "ran-marker")))


BAD = {"ship": {"riskyPaths": ["**/auth/**"]}}


class TestDriversRefuseABadConfig(unittest.TestCase):
    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp(prefix="cfgkeys-drv-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        with open(os.path.join(self.root, "flow.config.json"), "w") as fh:
            json.dump(BAD, fh)

    def test_launch_config_carries_the_refusal_and_a_good_config_none(self):
        import ship
        cfg = ship.launch_config(self.root)
        self.assertEqual(len(cfg.config_errors), 1)
        self.assertIn("review.riskyPaths", cfg.config_errors[0])
        with open(os.path.join(self.root, "flow.config.json"), "w") as fh:
            json.dump({"ship": {"maxRetries": 3}}, fh)
        self.assertEqual(ship.launch_config(self.root).config_errors, [])

    def test_an_out_of_bounds_ship_number_is_a_config_error_for_every_reader(self):
        import ship
        for block in ({"brakePercent": 0}, {"maxConcurrentWorkers": 1000}, {"maxRetries": "2"},
                      {"requireReportedModel": "yes"}):
            with open(os.path.join(self.root, "flow.config.json"), "w") as fh:
                json.dump({"ship": block}, fh)
            name = "ship." + next(iter(block))
            self.assertIn(name, " ".join(config_keys.errors({"ship": block})))
            cfg = ship.launch_config(self.root)
            self.assertEqual(len(cfg.config_errors), 1, cfg.config_errors)
            self.assertIn(name, cfg.config_errors[0])

    def test_a_ship_preflight_refuses(self):
        import ship
        from test_ship import FakeOrca, ENV
        with open(os.path.join(self.root, "tasks.md"), "w") as fh:
            fh.write("- [ ] T001 do it\n  - Verification: `true`\n")
        client = ship.OrcaClient(executable="orca", runner=FakeOrca(self.root))
        _ctx, errors = ship.preflight(self.root, "demo", client, ENV)
        self.assertIn("ship.riskyPaths", " ".join(errors))

    def test_a_quick_done_refuses_before_any_verdict(self):
        import quick_driver
        subprocess.run(["git", "init", "-q", self.root], check=True)
        with open(_state.record(self.root), "w") as fh:
            json.dump({"base_sha": "0" * 40, "here": True}, fh)
        said = []
        code = quick_driver.done_quick(cwd=self.root, client=None, say=said.append)
        self.assertEqual(code, 126)
        self.assertIn("ship.riskyPaths", "\n".join(said))

    def test_a_done_refuses_and_removes_nothing(self):
        import ship_done
        said = []
        self.assertEqual(ship_done.run_done(self.root, "demo", None, say=said.append), 126)
        self.assertIn("ship.riskyPaths", "\n".join(said))

    def test_a_quick_close_refuses(self):
        import ship_done
        with open(_state.record(self.root), "w") as fh:
            json.dump({"base_sha": "0" * 40}, fh)

        class Orca:
            def worktree_list(self):
                return {"worktrees": []}
        said = []
        self.assertEqual(ship_done.run_quick_close(self.root, Orca(), say=said.append), 126)
        self.assertIn("ship.riskyPaths", "\n".join(said))


class TestQuickStartRefuses(DriverCase):
    def test_nothing_is_launched(self):
        with open(os.path.join(self.repo_path, "flow.config.json"), "w") as fh:
            json.dump(BAD, fh)
        code, orca, _git = self.run_quick()
        self.assertEqual(code, 126, self.text())
        self.assertIn("ship.riskyPaths", self.text())
        self.assertEqual(orca.launches(), [])


class TestResolve(unittest.TestCase):
    def test_resolve_reports_the_errors_and_only_when_there_are_some(self):
        with tempfile.TemporaryDirectory() as root:
            self.assertNotIn("configErrors", detect.resolve(root, facts=False))
            with open(os.path.join(root, "flow.config.json"), "w") as fh:
                json.dump({"gate": {"integrationReady": {"command": ["x"]}}}, fh)
            found = detect.resolve(root, facts=False)["configErrors"]
            self.assertEqual(len(found), 1)
            self.assertIn("gate.certifier", found[0])


if __name__ == "__main__":
    unittest.main()
