"""The shape of every flow.config.json value, and one exit class for a malformed one (E4 round 3, J06-J13).

A value of the wrong JSON type (a list where a command string is documented, a string where an object is) is a
configuration error naming the key and the shape it expects, never a traceback: every command that reads the
file refuses with exit 126 (`rein context` prints `CONFIG ERROR` and exits 0). A malformed `gate.*` or
`review.*` value gets the same exit class in every command.
"""

from __future__ import annotations

import _state  # noqa: F401  (isolates the drivers' state home)
import json
import os
import sys
import unittest

from test_p0 import P0, ROOT
from test_quick_driver import DriverCase

sys.path.insert(0, os.path.join(ROOT, "plugins", "rein", "lib"))

import config_keys  # noqa: E402
import detect  # noqa: E402
import gate_run  # noqa: E402
import integration_ready  # noqa: E402

EXAMPLE = os.path.join(ROOT, "plugins", "rein", "flow.config.example.json")

# (config, the key the error names, a word of the shape it expects)
WRONG = (
    ({"commands": {"test": 5}}, "commands.test", "string"),
    ({"commands": {"test": ["a", "b"]}}, "commands.test", "string"),
    ({"commands": {"lint": 5}}, "commands.lint", "string"),
    ({"commands": {"typecheck": ["a"]}}, "commands.typecheck", "string"),
    ({"commands": {"build": {"a": 1}}}, "commands.build", "string"),
    ({"commands": {"testOne": True}}, "commands.testOne", "string"),
    ({"commands": {"testIntegration": 1.5}}, "commands.testIntegration", "string"),
    ({"commands": {"serve": []}}, "commands.serve", "string"),
    ({"commands": {"custom": 5}}, "commands.custom", "string"),
    ({"commands": ["test"]}, "commands", "object"),
    ({"commands": {"test": None}}, "commands.test", "string"),
    ({"stack": 5}, "stack", "string"),
    ({"stack": ["python"]}, "stack", "string"),
    ({"subtypes": "react"}, "subtypes", "list"),
    ({"subtypes": [1]}, "subtypes", "list"),
    ({"subproject": 5}, "subproject", "string"),
    ({"plan": "tasks.md"}, "plan", "object"),
    ({"plan": {"path": 5}}, "plan.path", "string"),
    ({"worktree": []}, "worktree", "object"),
    ({"worktree": {"baseBranch": 5}}, "worktree.baseBranch", "string"),
    ({"verify": "auto"}, "verify", "object"),
    ({"verify": {"mode": 5}}, "verify.mode", "string"),
    ({"verify": {"url": ["x"]}}, "verify.url", "string"),
    ({"gate": "x"}, "gate", "object"),
    ({"gate": []}, "gate", "object"),
    ({"gate": {"env": "x"}}, "gate.env", "object"),
    ({"gate": {"env": ["A=1"]}}, "gate.env", "object"),
    ({"gate": {"env": {"A": ["1"]}}}, "gate.env.A", "string"),
    ({"gate": {"env": {"A": True}}}, "gate.env.A", "string"),
    ({"gate": {"affected": 5}}, "gate.affected", "object"),
    ({"gate": {"affected": ["pytest"]}}, "gate.affected", "object"),
    ({"gate": {"affected": {"python": 5}}}, "gate.affected.python", "string"),
    ({"gate": {"affectedMax": "40"}}, "gate.affectedMax", "integer"),
    ({"gate": {"affectedMax": True}}, "gate.affectedMax", "integer"),
    ({"gate": {"fullVerify": 5}}, "gate.fullVerify", "command"),
    ({"gate": {"fullVerify": [1]}}, "gate.fullVerify", "command"),
    ({"gate": {"prepare": 5}}, "gate.prepare", "string"),
    ({"gate": {"prepare": ["make"]}}, "gate.prepare", "string"),
    ({"gate": {"protected": "docs/**"}}, "gate.protected", "list"),
    ({"gate": {"outsideIgnore": "x/"}}, "gate.outsideIgnore", "list"),
    ({"gate": {"regenerable": {"a": 1}}}, "gate.regenerable", "list"),
    ({"gate": {"integrationBranch": 5}}, "gate.integrationBranch", "string"),
    ({"gate": {"integrationBranch": ["main"]}}, "gate.integrationBranch", "string"),
    ({"gate": {"execution": "x"}}, "gate.execution", "object"),
    ({"gate": {"execution": {"runner": "r"}}}, "gate.execution.runner", "list"),
    ({"gate": {"execution": {"slots": "x"}}}, "gate.execution.slots", "object"),
    ({"gate": {"execution": {"slots": {"test": 5}}}}, "gate.execution.slots.test", "string"),
    ({"gate": {"execution": {"queueTimeoutSeconds": "9"}}}, "gate.execution.queueTimeoutSeconds", "number"),
    ({"ship": "x"}, "ship", "object"),
    ({"ship": {"auditExclude": "codex"}}, "ship.auditExclude", "list"),
    ({"ship": {"auditExclude": [1]}}, "ship.auditExclude", "list"),
    ({"ship": {"models": "x"}}, "ship.models", "object"),
    ({"ship": {"models": {"implement": "claude/sonnet"}}}, "ship.models.implement", "list"),
    ({"review": "x"}, "review", "object"),
    ({"review": {"required": 5}}, "review.required", "risk"),
    ({"review": {"riskyPaths": "auth/**"}}, "review.riskyPaths", "list"),
    ({"gate": {"alwaysRun": 5}}, "gate.alwaysRun", "command"),
    ({"gate": {"areas": "x"}}, "gate.areas", "object"),
    ({"gate": {"testEvidence": 5}}, "gate.testEvidence", "regular expression"),
    ({"gate": {"certifier": "x"}}, "gate.certifier", "object"),
)

# Every documented shape, in its other accepted spelling too.
RIGHT = (
    {"stack": "python", "subtypes": ["react", "vite"], "subproject": "apps/web"},
    {"stack": "", "subtypes": [], "subproject": ""},
    {"commands": {"test": "t", "testOne": "t {target}", "lint": "l", "typecheck": "c", "build": "",
                  "serve": "", "testIntegration": "i", "custom": "x", "$comment": ["free"]}},
    {"plan": {"path": "openspec/changes/{change}/tasks.md"}, "worktree": {"baseBranch": "main"},
     "verify": {"mode": "auto", "url": ""}},
    {"gate": {"env": {"A": "a_{worktree}", "PORT": 5432, "RATIO": 1.5}, "affected": "full"}},
    {"gate": {"affected": {"python": "pytest", "node": "vitest", "go": "go test {tests}"}, "affectedMax": 40}},
    {"gate": {"fullVerify": "make verify"}},
    {"gate": {"fullVerify": ["make verify", "make e2e"], "prepare": "make gen", "protected": ["docs/**"],
              "outsideIgnore": [".beads/"], "regenerable": ["public/config.json"], "integrationBranch": "main"}},
    {"gate": {"execution": {"runner": ["r", "x"], "slots": {"test": "heavy"}, "queueTimeoutSeconds": 30}}},
    {"gate": {"alwaysRun": "make inv", "areas": {"src/**": ["a", "b"], "db/**": "m"}, "testEvidence": "ok (\\d+)",
              "certifier": {"command": ["sh", "q.sh"], "covers": ["test", "areas", "full#2"]}}},
    {"ship": {"auditExclude": ["codex"], "models": {"implement": ["claude/sonnet"]}, "maxRetries": 3},
     "review": {"required": "always", "riskyPaths": ["a/**"]}},
)


def refusal(cfg) -> str:
    return " | ".join(config_keys.errors(cfg))


class TestShapeTable(unittest.TestCase):
    def test_a_value_of_the_wrong_type_is_an_error_naming_the_key_and_the_shape(self):
        for cfg, key, shape in WRONG:
            with self.subTest(cfg=cfg):
                found = detect_errors(cfg)
                self.assertEqual(len(found), 1, found)
                self.assertIn(key, found[0])
                self.assertIn(shape, found[0])

    def test_every_documented_shape_is_accepted(self):
        for cfg in RIGHT:
            with self.subTest(cfg=cfg):
                self.assertEqual(detect_errors(cfg), [])

    def test_the_example_config_is_valid(self):
        with open(EXAMPLE, encoding="utf-8") as fh:
            self.assertEqual(detect_errors(json.load(fh)), [])

    def test_a_root_that_is_not_an_object_is_an_error(self):
        for root in ([], [1], 5, "x", True):
            with self.subTest(root=root):
                found = config_keys.errors(root)
                self.assertEqual(len(found), 1, found)
                self.assertIn("not a JSON object", found[0])

    def test_a_wrong_value_under_a_comment_or_a_removed_key_is_not_double_reported(self):
        self.assertEqual(config_keys.errors({"$comment": 5, "gate": {"$prepare": ["x"]}}), [])
        found = config_keys.errors({"ship": {"riskyPaths": 5}})
        self.assertEqual(len(found), 1, found)
        self.assertIn("review.riskyPaths", found[0])

    def test_usable_drops_what_has_the_wrong_shape_and_keeps_the_rest(self):
        cfg = {"commands": {"test": 5, "lint": "l"}, "gate": "x", "stack": "python"}
        self.assertEqual(config_keys.usable(cfg), {"commands": {"lint": "l"}, "stack": "python"})
        self.assertEqual(cfg["commands"]["test"], 5)  # the input is not touched
        self.assertEqual(config_keys.usable([]), {})
        self.assertEqual(config_keys.usable(None), {})


def detect_errors(cfg) -> list:
    """What `rein` finds wrong with `cfg` once it is resolved (every reader's complaint, folded in)."""
    import shutil
    import tempfile
    root = tempfile.mkdtemp(prefix="shape-")
    try:
        with open(os.path.join(root, "flow.config.json"), "w", encoding="utf-8") as fh:
            json.dump(cfg, fh)
        return detect.resolve(root, facts=False).get("configErrors") or []
    finally:
        shutil.rmtree(root, True)


class ConfigShape(P0):
    """J06: a traceback and exit 1 read as "the code is wrong". Every reader refuses with 126 instead."""

    GOOD = {"commands": {"test": "python3 t.py"}}

    def setUp(self):
        super().setUp()
        self.put("t.py", 'print("1 passed in 0.01s")')

    def raw(self, text):
        self.put("flow.config.json", text)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "raw")

    def refuses(self, args, key):
        code, out = self.rein(*args)
        self.assertEqual(code, 126, (args, out))
        self.assertIn(key, out)
        self.assertNotIn("Traceback", out)

    def test_J06_a_root_that_is_not_an_object_never_crashes(self):
        for text in ("[]", "5", '"x"', "null", "true"):
            with self.subTest(root=text):
                self.raw(text)
                code, out = self.rein("context")
                self.assertEqual(code, 0, out)
                self.assertIn("CONFIG ERROR: flow.config.json is not a JSON object", out)
                for args in (("gate",), ("status",), ("env",), ("plan",), ("review", "check", "--change", "c")):
                    self.refuses(args, "not a JSON object")

    def test_J06_a_command_that_is_not_a_string_is_a_configuration_error_in_every_command(self):
        for value in (5, ["a", "b"]):
            with self.subTest(value=value):
                self.cfg({"commands": {"test": value}})
                self.commit()
                code, out = self.rein("context")
                self.assertEqual(code, 0, out)
                self.assertIn("CONFIG ERROR: commands.test must be", out)
                self.assertNotIn("Traceback", out)
                for args in (("gate",), ("gate", "--tier", "task"), ("status",), ("env",), ("plan",),
                             ("plan", "--check"), ("review", "check", "--change", "c"),
                             ("review", "record", "--change", "c", "--verdict", "APPROVED", "--reviewer", "r",
                              "--files", "a")):
                    self.refuses(args, "commands.test")

    def test_J06_every_command_slot_is_checked(self):
        for slot in ("lint", "typecheck", "build", "testOne", "testIntegration", "serve"):
            with self.subTest(slot=slot):
                self.cfg({"commands": {"test": "python3 t.py", slot: ["a", "b"]}})
                self.commit()
                self.refuses(("gate",), "commands." + slot)
                self.refuses(("status",), "commands." + slot)

    def test_J06_the_types_the_report_listed_as_silently_accepted_are_refused(self):
        for cfg, key in (({"gate": {"env": "x"}}, "gate.env"), ({"stack": 5}, "stack"),
                         ({"gate": "x"}, "gate"), ({"ship": []}, "ship"), ({"plan": 5}, "plan"),
                         ({"verify": ["auto"]}, "verify"), ({"subtypes": "react"}, "subtypes"),
                         ({"gate": {"integrationBranch": 5}}, "gate.integrationBranch")):
            with self.subTest(cfg=cfg):
                self.cfg(dict(self.GOOD, **{k: v for k, v in cfg.items()}))
                self.commit()
                code, out = self.rein("context")
                self.assertEqual(code, 0, out)
                self.assertIn("CONFIG ERROR: %s" % key, out)
                for args in (("gate",), ("status",), ("env",), ("plan",)):
                    self.refuses(args, key)

    def test_J06_a_wrong_type_is_refused_before_any_base_is_looked_for(self):
        """No commit, no base: the integration branch is read from the raw file first. A `gate` that is a
        string must reach the refusal, not a traceback."""
        for cfg, key in (({"gate": "x"}, "gate"), ({"gate": ["a"]}, "gate"), ({"gate": {"integrationBranch": 5}},
                                                                             "gate.integrationBranch")):
            with self.subTest(cfg=cfg):
                self.cfg(dict(self.GOOD, **cfg))
                for args in (("status", "--json"), ("status",), ("gate",), ("review", "check")):
                    self.refuses(args, key)

    def test_J06_a_valid_config_of_every_shape_still_runs(self):
        with open(EXAMPLE, encoding="utf-8") as fh:
            example = json.load(fh)
        self.assertEqual(detect_errors(example), [])
        self.cfg({"commands": {"test": "python3 t.py"}, "gate": {"env": {"A": "a_{worktree}", "PORT": 5432},
                                                                "fullVerify": "python3 t.py",
                                                                "affected": "full"}, "subtypes": []})
        self.commit()
        code, out = self.rein("gate")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.rein("env")[0], 0)
        self.assertNotIn("CONFIG ERROR", self.rein("context")[1])

    def test_J06_the_drivers_refuse_too(self):
        self.cfg({"commands": {"test": ["a", "b"]}})  # the drivers read config_keys.problem(detect.resolve(...))
        self.assertIn("commands.test", config_keys.problem(detect.resolve(self.root, facts=False)))


    def test_J06_a_base_committed_with_a_wrong_type_does_not_crash_the_commands_that_read_it(self):
        self.cfg({"commands": {"test": "python3 t.py"}, "plan": {"path": 5}, "gate": "x"})
        self.commit("a base that was never valid")
        self.base_and_risky_branch()
        self.cfg({"commands": {"test": "python3 t.py"}})
        self.put("a.py", "x = 1")
        self.commit("work")
        for args in (("gate",), ("status",), ("review", "check", "--change", "c")):
            code, out = self.rein(*args)
            self.assertNotIn("Traceback", out, (args, out))
            self.assertNotEqual(code, 2, (args, out))


class TestQuickStartRefusesAWrongType(DriverCase):
    def test_nothing_is_launched(self):
        with open(os.path.join(self.repo_path, "flow.config.json"), "w") as fh:
            json.dump({"commands": {"test": ["a", "b"]}}, fh)
        code, orca, _git = self.run_quick()
        self.assertEqual(code, 126, self.text())
        self.assertIn("commands.test", self.text())
        self.assertEqual(orca.launches(), [])


class UniformExit(P0):
    """J07b: the same malformed `gate.*` / `review.*` value is the same exit class in every command."""

    def setUp(self):
        super().setUp()
        self.put("t.py", 'print("1 passed in 0.01s")')

    def broken(self, cfg):
        self.cfg(dict({"commands": {"test": "python3 t.py"}}, **cfg))
        self.commit()

    def test_J07_a_malformed_gate_value_is_126_in_every_command_and_reported_once_in_context(self):
        for gate, key in (({"areas": "x"}, "gate.areas"), ({"alwaysRun": 5}, "gate.alwaysRun"),
                          ({"certifier": "sh q.sh"}, "gate.certifier"), ({"testEvidence": "("}, "gate.testEvidence"),
                          ({"testEvidence": ".*"}, "gate.testEvidence")):
            with self.subTest(gate=gate):
                self.broken({"gate": gate})
                for args in (("gate",), ("gate", "--tier", "task"), ("status",), ("plan",), ("env",),
                             ("review", "check", "--change", "c"),
                             ("review", "record", "--change", "c", "--verdict", "APPROVED", "--reviewer", "r",
                              "--files", "a")):
                    code, out = self.rein(*args)
                    self.assertEqual(code, 126, (args, out))
                    self.assertIn(key, out)
                code, out = self.rein("context")
                self.assertEqual(code, 0, out)
                self.assertEqual(out.count("CONFIG ERROR: %s" % key), 1, out)

    def test_J07_an_invalid_review_required_is_126_for_the_gate_as_for_status(self):
        self.broken({"review": {"required": "sometimes"}})
        for args in (("gate",), ("gate", "--tier", "task"), ("status",), ("review", "check", "--change", "c"),
                     ("env",), ("plan",)):
            code, out = self.rein(*args)
            self.assertEqual(code, 126, (args, out))
            self.assertIn("review.required", out)
        code, out = self.rein("context")
        self.assertEqual(code, 0, out)
        self.assertEqual(out.count("CONFIG ERROR: review.required"), 1, out)
        code, out = self.rein("context", "--json")
        data = json.loads(out)
        self.assertEqual(len([e for e in data["configErrors"] if "review.required" in e]), 1, data["configErrors"])

    def test_J07_a_valid_policy_is_still_green_in_every_command(self):
        self.broken({"review": {"required": "never"}, "gate": {"alwaysRun": "true", "areas": {"src/**": "true"},
                                                               "testEvidence": "(\\d+) passed"}})
        self.assertEqual(self.rein("gate")[0], 0)
        self.assertEqual(self.rein("env")[0], 0)
        self.assertNotIn("CONFIG ERROR", self.rein("context")[1])

    def certifier(self, covers, command=("python3", "scripts/q.py")):
        block = {"command": list(command)}
        if covers is not None:
            block["covers"] = covers
        self.broken({"gate": {"certifier": block}})

    def test_J07_a_covers_name_that_can_never_select_a_check_is_an_error(self):
        for covers in (["bogus"], ["test", "tests"], ["Test"], ["full#"], ["full#0"], ["alwaysRun#x"],
                       ["areas:"], ["areas:src/**"], ["testOne"], ["all"], ["slot#1"], ["verify:1"],
                       ["full#2#3"]):
            with self.subTest(covers=covers):
                self.certifier(covers)
                for args in (("gate",), ("status",)):
                    code, out = self.rein(*args)
                    self.assertEqual(code, 126, (args, out))
                    self.assertIn("gate.certifier.covers", out)

    def test_J07_a_certifier_that_covers_nothing_certifies_nothing(self):
        for covers in (None, [], [" "]):
            with self.subTest(covers=covers):
                self.certifier(covers)
                for args in (("gate",), ("status",)):
                    code, out = self.rein(*args)
                    self.assertEqual(code, 126, (args, out))
                    self.assertIn("gate.certifier.covers", out)

    def test_J07_every_name_a_check_can_have_is_a_valid_covers_entry(self):
        names = ["lint", "typecheck", "build", "test", "testIntegration", "alwaysRun", "areas", "full", "verify",
                 "full#2", "alwaysRun#1", "verify#3", "areas:src/**#1", "areas:db/{a,b}/*.sql#12"]
        got = integration_ready.certifier({"gate": {"certifier": {"command": ["sh"], "covers": names}}})
        self.assertEqual(got["errors"], [])
        self.assertEqual(got["covers"], names)

    def test_J07_the_vocabulary_is_the_one_the_gate_selects_with(self):
        for name in integration_ready.COVERABLE_SLOTS:
            self.assertTrue(gate_run.selected({name}, name), name)
        self.assertEqual(integration_ready.COVERABLE_SLOTS, gate_run.ORDER)
        self.assertEqual(integration_ready.COVERABLE_GROUPS,
                         (gate_run.ALWAYS_RUN, gate_run.AREAS, gate_run.FULL, gate_run.VERIFY))
        for check_id in ("lint", "full#2", "alwaysRun#1", "verify#3", "areas:src/**#1"):
            self.assertTrue(gate_run.selected({check_id}, check_id))
            self.assertEqual(integration_ready.certifier(
                {"gate": {"certifier": {"command": ["sh"], "covers": [check_id]}}})["errors"], [])


if __name__ == "__main__":
    unittest.main()
