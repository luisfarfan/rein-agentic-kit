"""`gate.alwaysRun` and `gate.areas`: verification a project declares.

Every key is opt-in. The first group pins how they are read and refused when malformed; the second what
`rein gate` does with them; the last that a project without them declares nothing.
"""

from __future__ import annotations

import _state  # noqa: F401  (isolates the drivers' state home)
import json
import os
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
sys.path.insert(0, HERE)

import detect  # noqa: E402
import gate  # noqa: E402
import gate_declared  # noqa: E402
import gate_run  # noqa: E402


def _git(root, *args):
    return subprocess.run(["git", "-C", root, "-c", "user.name=t", "-c", "user.email=t@t",
                           "-c", "commit.gpgsign=false", *args], check=True, capture_output=True,
                          text=True).stdout.strip()


class Reading(unittest.TestCase):
    def read(self, **gate_keys):
        return gate_declared.read({"gate": gate_keys})

    def test_absent_keys_declare_nothing(self):
        for resolved in ({}, {"gate": {}}, {"gate": {"affected": "auto"}}, {"gate": "not a dict"}):
            declared = gate_declared.read(resolved)
            self.assertEqual((declared["alwaysRun"], declared["areas"], declared["errors"]), ([], {}, []), resolved)

    def test_valid_forms(self):
        declared = self.read(alwaysRun=["pytest tests/invariants -q", " make lint "],
                             areas={"src/cash/**": ["pytest tests/cash/it"], "src/api/**": "npm run it:api"})
        self.assertEqual(declared["errors"], [])
        self.assertEqual(declared["alwaysRun"], ["pytest tests/invariants -q", "make lint"])
        self.assertEqual(declared["areas"], {"src/cash/**": ["pytest tests/cash/it"],
                                             "src/api/**": ["npm run it:api"]})
        self.assertEqual(self.read(alwaysRun="make inv")["alwaysRun"], ["make inv"])
        self.assertEqual(self.read(alwaysRun=[])["errors"], [])
        self.assertEqual(self.read(areas={})["errors"], [])

    def test_every_malformed_value_is_an_error_naming_its_key(self):
        cases = {
            "gate.alwaysRun": [{"alwaysRun": 3}, {"alwaysRun": {"a": "b"}}, {"alwaysRun": None},
                               {"alwaysRun": ["ok", 7]}, {"alwaysRun": [""]}, {"alwaysRun": "  "}],
            "gate.areas": [{"areas": ["a"]}, {"areas": "src/**"}, {"areas": None}, {"areas": {"": "x"}},
                           {"areas": {"src/**": 3}}, {"areas": {"src/**": []}}, {"areas": {"src/**": ["a", ""]}}],
        }
        for key, values in cases.items():
            for value in values:
                declared = self.read(**value)
                self.assertTrue(declared["errors"], value)
                self.assertTrue(all(e.startswith(key) or key in e for e in declared["errors"]), (value, declared))
                with self.assertRaises(gate_declared.ConfigError):
                    gate_declared.require({"gate": value})

    def test_resolve_reports_the_errors_only_when_there_are_some(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertNotIn("gateErrors", detect.resolve(tmp))
            with open(os.path.join(tmp, "flow.config.json"), "w", encoding="utf-8") as fh:
                json.dump({"gate": {"alwaysRun": ["x"], "areas": {"a/**": "y"}}}, fh)
            self.assertNotIn("gateErrors", detect.resolve(tmp))
            with open(os.path.join(tmp, "flow.config.json"), "w", encoding="utf-8") as fh:
                json.dump({"gate": {"alwaysRun": 3}}, fh)
            self.assertEqual(len(detect.resolve(tmp)["gateErrors"]), 1)

    def test_areas_match_by_the_glob_rule_of_a_plans_paths(self):
        areas = {"src/cash/**": ["a"], "docs/*.md": ["b"], "pkg": ["c"]}
        matched = gate_declared.match_areas(areas, ["src/cash/x/y.py", "docs/a.md", "docs/x/a.md", "pkg/z.py",
                                                    "other.py"])
        self.assertEqual(matched, {"src/cash/**": ["src/cash/x/y.py"], "docs/*.md": ["docs/a.md"],
                                   "pkg": ["pkg/z.py"]})
        self.assertEqual(gate_declared.match_areas(areas, ["other.py"]), {})
        self.assertEqual(gate_declared.match_areas(areas, []), {})

    def test_the_gate_decision_counts_declared_slots_like_slots(self):
        self.assertEqual(gate.DECLARED_SLOT_PREFIXES,
                         (gate_run.ALWAYS_RUN + "#", gate_run.AREAS + ":", gate_run.FULL + "#", gate_run.VERIFY + "#"))

        def decide(**results):
            return gate.decide_gate({"results": results}, allow_empty=False)
        ok = {"outcome": "ok", "invocable": True, "exitCode": 0}
        red = {"outcome": "failed", "invocable": True, "exitCode": 1}
        self.assertEqual(decide(**{"alwaysRun#1": ok})["decision"], gate.GATE_GREEN)
        verdict = decide(**{"alwaysRun#1": red, "test": ok})
        self.assertEqual(verdict["decision"], gate.GATE_RED)
        self.assertIn("alwaysRun#1", verdict["reason"])
        verdict = decide(**{"areas:src/cash/**#1": red, "test": ok})
        self.assertEqual((verdict["decision"], verdict["failed"]),
                         (gate.GATE_RED, ["areas:src/cash/**#1 [failed] exit=1"]))
        # an unknown slot name is still ignored, as before
        self.assertEqual(decide(other=red, test=ok)["decision"], gate.GATE_GREEN)


class ShipReadsDeclaredSlots(unittest.TestCase):
    """The driver tells the worker which declared check is red, in the words of the check."""

    OUT = json.dumps({"decision": {"decision": "red", "reason": "failed: alwaysRun#1 [failed] exit=3",
                                   "failed": ["alwaysRun#1 [failed] exit=3"]},
                      "report": {"results": {
                          "test": {"slot": "test", "outcome": "ok", "exitCode": 0},
                          "alwaysRun#1": {"slot": "alwaysRun#1", "outcome": "failed", "exitCode": 3,
                                          "command": "make inv", "errorLines": ["FAILED test_invariant"],
                                          "outputHead": []}}}})

    def test_failure_detail_names_the_declared_check(self):
        import ship
        detail = ship.failure_detail(self.OUT)
        self.assertIn("alwaysRun#1 [failed] exit=3 $ make inv", detail)
        self.assertIn("FAILED test_invariant", detail)

    def test_the_red_check_is_read_not_unreadable(self):
        import ship
        self.assertNotIn("unreadable", ship.red_checks(self.OUT))
        self.assertEqual(len(ship.red_checks(self.OUT)), 1)


class Project(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = os.path.join(self.tmp, "proj")
        self.log = os.path.join(self.tmp, "runs.log")
        self.env = dict(os.environ, REIN_CACHE_DIR=os.path.join(self.tmp, "cache"),
                        REIN_GATE_LOG_DIR=os.path.join(self.tmp, "gatelog"), HOME=self.tmp)

    def cmd(self, label, code=0):
        return "echo %s >> %s; echo 1 passed in 0.01s; exit %d" % (label, self.log, code)

    def init(self, commands, gate_cfg=None):
        os.makedirs(self.root)
        cfg = {"stack": "python", "commands": commands, "gate": dict(gate_cfg or {})}
        self.write("flow.config.json", json.dumps(cfg))
        self.write("src/cash/model.py", "x = 1\n")
        self.write("src/api/routes.py", "x = 1\n")
        self.write("docs/notes.md", "x\n")
        subprocess.run(["git", "init", "-q", self.root], check=True)
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-q", "-m", "base")
        self.base = _git(self.root, "rev-parse", "HEAD")
        # The base is published: without a reference to compare with, a clean tree is "cannot determine".
        _git(self.root, "update-ref", "refs/remotes/origin/" + _git(self.root, "rev-parse", "--abbrev-ref", "HEAD"),
             "HEAD")

    def write(self, rel, body):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(body)

    def rein(self, *args):
        res = subprocess.run([sys.executable, REIN, *args], capture_output=True, text=True, env=self.env)
        return res

    def gate(self, *extra):
        res = self.rein("gate", self.root, "--json", *extra)
        return res.returncode, json.loads(res.stdout)

    def runs(self):
        try:
            with open(self.log, encoding="utf-8") as fh:
                return fh.read().split("\n")[:-1]
        except OSError:
            return []

    def log_entries(self):
        import gate_log
        return gate_log.read(os.path.join(self.tmp, "gatelog", os.listdir(os.path.join(self.tmp, "gatelog"))[0]))

    def plain(self):
        """Commands with no affected-test strategy: the task tier runs the whole `test`."""
        return {"lint": self.cmd("lint"), "typecheck": self.cmd("typecheck"), "test": self.cmd("FULL")}

    def selective(self):
        """Commands whose affected-test strategy selects the tests a change reaches."""
        return dict(self.plain(), testOne="echo one {target} >> %s; echo 1 passed in 0.01s" % self.log)


class AlwaysRun(Project):
    def test_runs_in_every_tier_after_the_project_slots(self):
        self.init(dict(self.plain(), testIntegration=self.cmd("integration")),
                  {"alwaysRun": [self.cmd("inv1"), self.cmd("inv2")]})
        self.write("src/cash/model.py", "x = 2\n")
        for tier, expected in (("task", ["lint", "typecheck", "FULL", "inv1", "inv2"]),
                               ("", ["lint", "typecheck", "FULL", "inv1", "inv2", "integration"])):
            open(self.log, "w").close()
            args = (["--tier", tier, "--base", self.base] if tier else [])
            code, payload = self.gate(*args)
            self.assertEqual(code, 0, (tier, payload))
            self.assertEqual(self.runs(), expected, tier)

    def test_a_failing_invariant_is_a_red_gate_named_distinctly(self):
        self.init(dict(self.plain(), testIntegration=self.cmd("integration")),
                  {"alwaysRun": [self.cmd("inv1", 3)]})
        code, payload = self.gate()
        self.assertEqual(code, 1)
        self.assertIn("alwaysRun#1", payload["decision"]["reason"])
        results = payload["report"]["results"]
        self.assertEqual(results["alwaysRun#1"]["outcome"], "failed")
        self.assertEqual(results["testIntegration"]["outcome"], "skipped")  # stopped there, as for any slot
        self.assertNotIn("integration", self.runs())
        [entry] = self.log_entries()
        self.assertEqual([s["slot"] for s in entry["slots"]][:4], ["lint", "typecheck", "test", "alwaysRun#1"])

    def test_a_command_the_gate_already_runs_is_not_run_twice(self):
        self.init(self.plain(), {"alwaysRun": [self.cmd("lint"), self.cmd("inv")]})
        code, payload = self.gate()
        self.assertEqual((code, self.runs()), (0, ["lint", "typecheck", "FULL", "inv"]))
        self.assertEqual(list(payload["report"]["results"]), ["lint", "typecheck", "test", "alwaysRun#2"])

    def test_only_can_leave_it_out(self):
        self.init(self.plain(), {"alwaysRun": [self.cmd("inv")]})
        self.gate("--only", "lint")
        self.assertEqual(self.runs(), ["lint"])
        self.gate("--only", "lint,alwaysRun")
        self.assertEqual(self.runs(), ["lint", "lint", "inv"])

    def test_with_no_commands_declared_nothing_is_added(self):
        self.init(self.plain(), {"alwaysRun": []})
        code, payload = self.gate()
        self.assertEqual((code, self.runs()), (0, ["lint", "typecheck", "FULL"]))
        self.assertNotIn("alwaysRun#1", payload["report"]["results"])


class Areas(Project):
    AREAS = {"src/cash/**": ["sh -c 'echo cash >> %s'"], "src/api/**": "sh -c 'echo api >> %s'"}

    def declared(self):
        return {k: ([c % self.log for c in v] if isinstance(v, list) else v % self.log)
                for k, v in self.AREAS.items()}

    def test_a_changed_file_in_an_area_runs_that_areas_commands_only(self):
        self.init(self.plain(), {"areas": self.declared()})
        self.write("src/cash/model.py", "x = 2\n")
        code, payload = self.gate("--tier", "task", "--base", self.base)
        self.assertEqual(code, 0, payload)
        self.assertEqual(self.runs(), ["lint", "typecheck", "FULL", "cash"])
        results = payload["report"]["results"]
        self.assertIn("areas:src/cash/**#1", results)
        self.assertNotIn("areas:src/api/**#1", results)
        self.assertEqual(payload["report"]["declared"]["areas"]["matched"], {"src/cash/**": ["src/cash/model.py"]})

    def test_two_areas_run_in_declaration_order(self):
        self.init(self.plain(), {"areas": self.declared()})
        self.write("src/api/routes.py", "x = 2\n")
        self.write("src/cash/model.py", "x = 2\n")
        self.gate("--tier", "task", "--base", self.base)
        self.assertEqual(self.runs()[3:], ["cash", "api"])

    def test_no_match_adds_nothing(self):
        self.init(self.plain(), {"areas": self.declared()})
        self.write("docs/notes.md", "y\n")
        code, payload = self.gate("--tier", "task", "--base", self.base)
        self.assertEqual((code, self.runs()), (0, ["lint", "typecheck", "FULL"]))
        self.assertEqual(payload["report"]["declared"]["areas"]["matched"], {})

    def test_a_failing_area_is_red_and_named(self):
        self.init(self.plain(), {"areas": {"src/cash/**": self.cmd("it", 1)}})
        self.write("src/cash/model.py", "x = 2\n")
        code, payload = self.gate("--tier", "task", "--base", self.base)
        self.assertEqual(code, 1)
        self.assertIn("areas:src/cash/**#1", payload["decision"]["reason"])

    def test_changed_files_that_are_not_known_run_every_area_and_say_so(self):
        self.init(self.plain(), {"areas": self.declared()})
        code, payload = self.gate("--tier", "task")  # no --base
        self.assertEqual((code, sorted(self.runs()[3:])), (0, ["api", "cash"]))
        self.assertIn("no --base", payload["report"]["affected"]["reason"])

    def test_areas_act_in_the_default_tier_too_by_what_changed_since_the_base(self):
        self.init(self.plain(), {"areas": self.declared()})
        self.write("src/cash/model.py", "x = 2\n")
        code, payload = self.gate()
        self.assertEqual((code, self.runs()), (0, ["lint", "typecheck", "FULL", "cash"]))
        self.assertIn("areas:src/cash/**#1", payload["report"]["results"])
        self.assertNotIn("areas:src/api/**#1", payload["report"]["results"])


class Malformed(Project):
    def test_a_malformed_key_is_exit_126_and_nothing_runs(self):
        for bad in ({"alwaysRun": 5}, {"areas": ["x"]}):
            self.tearDown_project()
            self.init(self.plain(), bad)
            code, payload = self.gate("--tier", "task", "--base", self.base)
            self.assertEqual(code, 126, bad)
            self.assertEqual(payload["decision"]["decision"], gate.GATE_SETUP)
            self.assertIn("gate.%s" % next(iter(bad)), payload["decision"]["reason"])
            self.assertTrue(payload["report"]["configErrors"])
            self.assertEqual(self.runs(), [], bad)
            res = self.rein("gate", self.root, "--tier", "task", "--base", self.base)
            self.assertEqual(res.returncode, 126)
            self.assertIn("gate: SETUP -- ", res.stdout)
            self.assertIn("gate.%s" % next(iter(bad)), res.stdout)

    def tearDown_project(self):
        shutil.rmtree(self.root, True)
        if os.path.exists(self.log):
            os.remove(self.log)

    def test_context_names_the_error(self):
        self.init(self.plain(), {"alwaysRun": 5})
        out = self.rein("context", self.root).stdout
        self.assertIn("CONFIG ERROR: gate.alwaysRun must be a command or a list of commands, got int", out)
        self.assertEqual(len(json.loads(self.rein("context", self.root, "--json").stdout)["gateErrors"]), 1)

    def test_plan_raises_for_every_caller_not_only_the_cli(self):
        resolved = {"commands": {"test": "t"}, "gate": {"alwaysRun": 5}}
        with self.assertRaises(gate_declared.ConfigError):
            gate_run.plan(".", resolved, tier="task", changed=[])


class AbsentKeysChangeNothing(Project):
    """A project that declares none of the keys is asked for nothing beyond its own slots."""

    def test_the_plan_of_a_project_without_the_keys_declares_nothing(self):
        resolved = {"commands": {"lint": "l", "test": "t"}, "gate": {"affected": "auto"}}
        for tier in ("", "task"):
            planned = gate_run.plan(".", resolved, tier=tier, changed=["a.py"])
            self.assertEqual(planned["owed"], [], tier)
            self.assertEqual(planned["declared"]["alwaysRun"], [], tier)
            self.assertEqual(planned["declared"]["areas"]["matched"], {}, tier)
            self.assertTrue(all(not gate_run.is_declared_slot(slot) for slot, _c, _k in planned["steps"]), tier)

    def test_a_project_with_no_keys_runs_only_its_own_slots(self):
        self.init(dict(self.plain(), testIntegration=self.cmd("integration")))
        self.write("src/cash/model.py", "x = 2\n")
        for args in ((), ("--tier", "task", "--base", self.base)):
            open(self.log, "w").close()
            code, payload = self.gate(*args)
            self.assertEqual(code, 0, payload)
            self.assertEqual([s for s in payload["report"]["results"] if gate_run.is_declared_slot(s)], [], args)


class OuterBound(Project):
    def test_declared_commands_extend_what_one_gate_may_take(self):
        import ship
        self.init(self.plain())
        plain = ship.gate_outer_bound(self.root, 100.0, repo="r", tier="task")
        plain_full = ship.gate_outer_bound(self.root, 100.0, repo="r", tier="full")
        self.write("flow.config.json", json.dumps({"stack": "python", "commands": self.plain(), "gate": {
            "alwaysRun": ["a", "b"], "areas": {"src/**": ["c"], "docs/**": ["d", "e"]}}}))
        self.assertEqual(ship.gate_outer_bound(self.root, 100.0, repo="r", tier="task"), plain + 500.0)
        self.assertEqual(ship.gate_outer_bound(self.root, 100.0, repo="r", tier="full"), plain_full + 500.0)
        self.write("flow.config.json", json.dumps({"stack": "python", "commands": self.plain(),
                                                    "gate": {"alwaysRun": 3}}))
        self.assertEqual(ship.gate_outer_bound(self.root, 100.0, repo="r", tier="task"), plain)


class QuickLane(unittest.TestCase):
    """`rein quick done` plans its gate through the same gate_run.plan."""

    def case(self):
        from test_quick_driver import CONFIG, DoneCase, _Gate
        outer = self

        class Case(DoneCase):
            def runTest(self):
                pass
        case = Case()
        case.setUp()
        outer.addCleanup(case.doCleanups)
        return case, CONFIG, _Gate

    def test_declared_checks_run_in_the_quick_gate(self):
        case, config, _Gate = self.case()
        case.make_repo(config=dict(config, gate=dict(config.get("gate") or {}, alwaysRun=["make invariants"])))
        case.write("src/foo.ts", "v2\n")
        code, run, _ = case.done()
        self.assertEqual(code, 0, case.text())
        self.assertEqual(run.slots(), ["lint", "typecheck", "test", "alwaysRun#1"])
        self.assertEqual(run.calls[3][1], "make invariants")

    def test_a_malformed_declaration_is_126_and_nothing_runs(self):
        case, config, _Gate = self.case()
        case.make_repo(config=dict(config, gate=dict(config.get("gate") or {}, alwaysRun=5)))
        case.write("src/foo.ts", "v2\n")
        code, run, _ = case.done()
        self.assertEqual((code, run.calls), (126, []))
        self.assertIn("gate.alwaysRun must be a command or a list of commands", case.text())
        self.assertIn("fix it, then run again; nothing was done", case.text())

    def test_without_the_keys_the_quick_gate_is_what_it_was(self):
        case, config, _Gate = self.case()
        case.make_repo(config=config)
        case.write("src/foo.ts", "v2\n")
        code, run, _ = case.done()
        self.assertEqual((code, run.slots()), (0, ["lint", "typecheck", "test"]))


if __name__ == "__main__":
    unittest.main()
