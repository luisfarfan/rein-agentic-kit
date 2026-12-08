"""Plan parsing of the Lean fields: `verifications`, `Verification [full]`, `Unit`, `Risk`.

All additive: every key a task had before keeps its value (pinned against a snapshot taken with the
parser as it was before these fields), and `verification` / `verificationRaw` stay "the last
Verification line", which is what the drivers read."""

import _state  # noqa: F401  (isolates the drivers' state home)
import glob
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "plugins", "rein", "lib"))

import plan  # noqa: E402

FIXTURES = os.path.join(HERE, "fixtures")
NEW_KEYS = {"verifications", "unit", "risk"}


def one(body: str) -> dict:
    return plan.parse_tasks_md("- [ ] T001 t\n" + body)[0]


class LegacyParse(unittest.TestCase):
    def test_every_pre_existing_key_of_real_shaped_plans_is_unchanged(self):
        with open(os.path.join(FIXTURES, "plan_legacy_parse.json"), encoding="utf-8") as fh:
            before = json.load(fh)
        self.assertTrue(before)
        for name, old_tasks in before.items():
            with open(os.path.join(FIXTURES, name), encoding="utf-8") as fh:
                new_tasks = plan.parse_tasks_md(fh.read())
            self.assertEqual(len(new_tasks), len(old_tasks), name)
            for old, new in zip(old_tasks, new_tasks):
                self.assertEqual({k: v for k, v in new.items() if k not in NEW_KEYS}, old, name)

    def test_the_fixture_set_is_the_whole_plan_fixture_directory(self):
        with open(os.path.join(FIXTURES, "plan_legacy_parse.json"), encoding="utf-8") as fh:
            before = json.load(fh)
        on_disk = {os.path.basename(f) for f in glob.glob(os.path.join(FIXTURES, "plan_*.md"))}
        self.assertEqual(set(before), on_disk)

    def test_the_last_verification_line_still_wins_for_the_legacy_keys(self):
        t = one("  - Verification: `a`\n  - Verification: `b` then prose\n")
        self.assertEqual(t["verification"], "`b` then prose")
        self.assertEqual(t["verificationRaw"], "`b` then prose")
        self.assertEqual([v["command"] for v in t["verifications"]], ["a", "b"])

    def test_a_criterion_that_reads_like_the_new_fields_stays_a_criterion(self):
        t = one("  - Acceptance:\n    - Risk: low\n    - Unit: U9\n    - Verification [full]: `x`\n")
        self.assertEqual(t["acceptance"], ["Risk: low", "Unit: U9", "Verification [full]: `x`"])
        self.assertEqual((t["risk"], t["unit"], t["verifications"]), ([], "", []))

    def test_a_plan_with_none_of_the_new_fields_gets_their_empty_values(self):
        t = one("  - Verification: `a`\n")
        self.assertEqual((t["unit"], t["risk"]), ("", []))


class Forms(unittest.TestCase):
    def kinds(self, value: str):
        v = one(f"  - Verification: {value}\n")["verifications"][0]
        return v["kind"], v["command"], v["targets"], v["tier"]

    def test_a_backticked_command_is_a_command_and_prose_after_it_is_ignored(self):
        self.assertEqual(self.kinds("`mise run db:migrate:check`"),
                         ("command", "mise run db:migrate:check", [], "task"))
        self.assertEqual(self.kinds("`pytest -q` passes"), ("command", "pytest -q", [], "task"))

    def test_the_command_rule_is_the_ships_rule(self):
        import ship
        for value in ("`a b`", "``x``", "`unclosed", "run `x`", "``", "`x` prose", "tests/a.py", ""):
            self.assertEqual(plan.classify_verification(value)["command"],
                             ship.task_verification_command(value)[0], value)

    def test_paths_are_targets_with_optional_test_id_or_line(self):
        self.assertEqual(self.kinds("tests/cash/test_model.py"),
                         ("target", "", ["tests/cash/test_model.py"], "task"))
        self.assertEqual(self.kinds("src/app/x.spec.ts, tests/a.py::test_b tests/c.py::T::t src/y.go:12"),
                         ("target", "", ["src/app/x.spec.ts", "tests/a.py::test_b", "tests/c.py::T::t",
                                         "src/y.go:12"], "task"))
        self.assertEqual(self.kinds("test_x.py")[0], "target")
        self.assertEqual(self.kinds("tests/cash")[0], "target")

    def test_prose_empty_and_mixed_values_are_none(self):
        for value in ("run the whole suite and look", "", "tests pass", "see tests/a.py for details",
                      "tests/a.py and tests/b.py", "--ignore=tests/x", "https://example.com/x",
                      "`unclosed tests/a.py", "tests/a.py `x`"):
            self.assertEqual(self.kinds(value)[0], "none", value)

    def test_a_none_value_keeps_its_raw_text(self):
        v = one("  - Verification: run it and look\n")["verifications"][0]
        self.assertEqual(v["raw"], "run it and look")

    def test_every_line_is_kept_in_order_including_verify_and_empty_ones(self):
        t = one("  - Verification: tests/a.py\n  - Verify: `b`\n  - Verification:\n")
        self.assertEqual([v["kind"] for v in t["verifications"]], ["target", "command", "none"])
        self.assertEqual([v["raw"] for v in t["verifications"]], ["tests/a.py", "`b`", ""])


class Tier(unittest.TestCase):
    def test_full_marker_is_a_verification_label_in_any_case(self):
        for label in ("Verification [full]", "verify [FULL]", "Verification  [Full]"):
            v = one(f"  - {label}: `pnpm validate`\n")["verifications"][0]
            self.assertEqual((v["tier"], v["kind"], v["command"]), ("full", "command", "pnpm validate"), label)

    def test_a_full_line_never_replaces_the_task_tier_fields(self):
        t = one("  - Verification: `a`\n  - Verification [full]: `pnpm validate`\n")
        self.assertEqual(t["verification"], "a")
        self.assertEqual(t["verificationRaw"], "`a`")
        self.assertEqual([v["tier"] for v in t["verifications"]], ["task", "full"])

    def test_a_task_with_only_a_full_line_has_no_task_tier_verification(self):
        t = one("  - Verification [full]: `pnpm validate`\n")
        self.assertEqual((t["verification"], t.get("verificationRaw", "")), ("", ""))

    def test_the_marker_means_nothing_on_other_fields(self):
        t = one("  - Gate [full]: full\n  - Type [full]: docs\n")
        self.assertEqual((t.get("gate"), t["type"]), (None, "implementation"))

    def test_other_bracketed_labels_are_not_fields(self):
        t = one("  - Verification [fast]: `a`\n")
        self.assertEqual(t["verifications"], [])

    def test_a_full_line_ends_the_acceptance_list(self):
        t = one("  - Acceptance:\n    - one\n  - Verification [full]: `x`\n  - Risk: money\n")
        self.assertEqual(t["acceptance"], ["one"])
        self.assertEqual(t["risk"], ["money"])


class UnitAndRisk(unittest.TestCase):
    def test_unit_is_the_cleaned_string(self):
        self.assertEqual(one("  - Unit: U1\n")["unit"], "U1")
        self.assertEqual(one("  - unit: `U2`\n")["unit"], "U2")

    def test_risk_is_a_list_of_lowercase_comma_separated_tokens(self):
        self.assertEqual(one("  - Risk: money, Persistence ,CONTRACT\n")["risk"],
                         ["money", "persistence", "contract"])
        self.assertEqual(one("  - Risk: none\n")["risk"], [])
        self.assertEqual(one("  - Risk: money,,\n")["risk"], ["money"])

    def test_fields_after_acceptance_end_it_when_level_with_it(self):
        t = one("  - Acceptance:\n    - a\n  - Unit: U1\n  - Risk: money\n")
        self.assertEqual((t["acceptance"], t["unit"], t["risk"]), (["a"], "U1", ["money"]))


class GlobHelpers(unittest.TestCase):
    def test_split_paths_keeps_braces_whole(self):
        self.assertEqual(plan.split_paths("src/{a,b}/**, tests/x.py  docs/** none"),
                         ["src/{a,b}/**", "tests/x.py", "docs/**"])
        self.assertEqual(plan.split_paths(None), [])

    def test_glob_covers(self):
        covers = plan.glob_covers
        self.assertTrue(covers("tests/cash/**", "tests/cash/test_close.py"))
        self.assertTrue(covers("tests/cash/**", "tests/cash/sub/deep/test_x.py"))
        self.assertTrue(covers("src/**/x.py", "src/x.py"))
        self.assertTrue(covers("src/*/x.py", "src/a/x.py"))
        self.assertTrue(covers("src/{a,b}/**", "src/b/x.py"))
        self.assertTrue(covers("tests/cash", "tests/cash/test_close.py"))
        self.assertTrue(covers("./tests/cash/", "tests/cash/test_close.py"))
        self.assertTrue(covers("Tests/Cash/**", "tests/cash/x.py"))
        self.assertTrue(covers("tests/x.py", "tests/x.py"))
        self.assertFalse(covers("src/cash/**", "tests/cash/test_close.py"))
        self.assertFalse(covers("src/*/x.py", "src/a/b/x.py"))
        self.assertFalse(covers("tests/cash/**", "tests/cashier/x.py"))
        self.assertFalse(covers("", "x"))


if __name__ == "__main__":
    unittest.main()
