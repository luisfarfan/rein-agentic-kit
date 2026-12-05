"""plan-check for the Lean plan fields: Risk vocabulary, units, test targets, [full], gate.heavy."""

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

import plan  # noqa: E402
import plan_check  # noqa: E402
import verification_scope  # noqa: E402

BLOCKING = "BLOCKING"


def task(tid, unit="", repo="r", deps="none", paths="", risk="", verification="", extra=""):
    lines = [f"- [ ] {tid} title {tid}", f"  - Repo: {repo}", f"  - Depends on: {deps}"]
    if unit:
        lines.append(f"  - Unit: {unit}")
    if paths:
        lines.append(f"  - Paths: {paths}")
    if risk:
        lines.append(f"  - Risk: {risk}")
    if verification:
        lines.append(f"  - Verification: {verification}")
    if extra:
        lines.append(extra)
    lines += ["  - Acceptance:", "    - it works"]
    return "\n".join(lines) + "\n"


def mech(*tasks):
    return plan_check.mechanical_findings("# Change: c\n\n" + "\n".join(tasks))


def blocking(findings):
    return [f for f in findings if f["severity"] == BLOCKING]


class Risk(unittest.TestCase):
    def test_a_token_outside_the_vocabulary_blocks_and_is_named(self):
        found = blocking(mech(task("T001", risk="money, speed")))
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["taskId"], "T001")
        self.assertIn("speed", found[0]["text"])
        for word in plan_check.RISK_VOCABULARY:
            self.assertIn(word, found[0]["text"])

    def test_the_whole_vocabulary_is_accepted_in_any_case(self):
        self.assertEqual(blocking(mech(task("T001", risk="Money, persistence, permissions, "
                                            "concurrency, CONTRACT, irreversible"))), [])

    def test_no_risk_is_fine(self):
        self.assertEqual(blocking(mech(task("T001"), task("T002", risk="none"))), [])

    def test_a_finished_task_is_not_checked(self):
        text = "- [x] T001 done\n  - Risk: speed\n"
        self.assertEqual(blocking(plan_check.mechanical_findings(text)), [])

    def test_the_blocking_classes_are_unchanged(self):
        self.assertEqual(len(plan_check.BLOCKING_CLASSES), 4)


class Units(unittest.TestCase):
    def test_a_plan_with_no_unit_is_not_checked_at_all(self):
        found = mech(task("T001", repo="a", paths="src/**"), task("T002", repo="a", paths="src/**"),
                     task("T003", repo="b", deps="T001"))
        self.assertEqual([f for f in found if f.get("classId") == plan_check.UNIT_CLASS], [])

    def test_a_unit_with_two_repos_blocks(self):
        found = blocking(mech(task("T001", unit="U1", repo="a"), task("T002", unit="U1", repo="b")))
        self.assertEqual(len(found), 1)
        self.assertIn("U1", found[0]["text"])
        self.assertIn("a, b", found[0]["text"])

    def test_one_repo_per_unit_is_fine(self):
        self.assertEqual(blocking(mech(task("T001", unit="U1", repo="a"), task("T002", unit="U1", repo="a"),
                                       task("T003", unit="U2", repo="b", deps="T002"))), [])

    def test_a_cycle_between_units_blocks_once(self):
        found = blocking(mech(task("T001", unit="U1", deps="T004"), task("T002", unit="U2", deps="T001"),
                              task("T003", unit="U1", deps="T002"), task("T004", unit="U3", deps="T003")))
        cycle = [f for f in found if "can never become ready" in f["text"] and f["classId"] == plan_check.UNIT_CLASS]
        self.assertEqual(len(cycle), 1)
        self.assertIn("U1, U2, U3", cycle[0]["text"])

    def test_units_that_only_touch_in_one_direction_are_not_a_cycle(self):
        # T002 (U2) needs T001 (U1); T003 (U1) needs T002 (U2) would be a cycle: here it is T003 (U3).
        self.assertEqual(blocking(mech(task("T001", unit="U1"), task("T002", unit="U2", deps="T001"),
                                       task("T003", unit="U3", deps="T002"))), [])

    def test_tasks_inside_one_unit_may_depend_on_each_other_freely(self):
        self.assertEqual(blocking(mech(task("T001", unit="U1"), task("T002", unit="U1", deps="T001"))), [])

    def test_partial_declaration_counts_each_undeclared_task_as_its_repos_implicit_unit(self):
        # T002 has no Unit: it is repo a's implicit unit, and it sits between U1's two tasks.
        found = blocking(mech(task("T001", unit="U1", repo="a"), task("T002", repo="a", deps="T001"),
                              task("T003", unit="U1", repo="a", deps="T002")))
        self.assertEqual(len(found), 1)
        self.assertIn("(a)", found[0]["text"])
        self.assertIn("implicit unit", found[0]["text"])

    def test_two_independent_units_with_overlapping_paths_block(self):
        found = blocking(mech(task("T001", unit="U1", paths="src/cash/**"),
                              task("T002", unit="U2", paths="src/cash/models.py")))
        self.assertEqual(len(found), 1)
        self.assertIn("U1 and U2", found[0]["text"])
        self.assertEqual(found[0]["taskId"], "T002")

    def test_overlap_is_fine_when_a_dependency_path_orders_the_units(self):
        self.assertEqual(blocking(mech(task("T001", unit="U1", paths="src/**"),
                                       task("T002", unit="U2", paths="src/**", deps="T001"))), [])

    def test_the_dependency_path_may_be_indirect(self):
        self.assertEqual(blocking(mech(task("T001", unit="U1", paths="src/**"),
                                       task("T002", unit="U3", paths="docs/**", deps="T001"),
                                       task("T003", unit="U2", paths="src/**", deps="T002"))), [])

    def test_disjoint_paths_are_fine(self):
        self.assertEqual(blocking(mech(task("T001", unit="U1", paths="src/a/**"),
                                       task("T002", unit="U2", paths="src/b/**"))), [])

    def test_tasks_without_paths_are_not_compared(self):
        self.assertEqual(blocking(mech(task("T001", unit="U1", paths="src/**"), task("T002", unit="U2"))), [])

    def test_paths_of_different_repos_never_overlap(self):
        self.assertEqual(blocking(mech(task("T001", unit="U1", repo="a", paths="src/**"),
                                       task("T002", unit="U2", repo="b", paths="src/**"))), [])

    def test_a_declared_unit_and_an_implicit_one_are_compared_too(self):
        found = blocking(mech(task("T001", unit="U1", repo="a", paths="src/**"),
                              task("T002", repo="a", paths="src/x.py")))
        self.assertEqual(len(found), 1)
        self.assertIn("implicit unit", found[0]["text"])

    def test_the_path_helpers_agree_with_the_lane_scheduler(self):
        import ship_decide
        cases = [(["src/a/**"], ["src/b/**"]), (["src/a.py"], ["src/ab.py"]), (["src/**"], ["src/a/x.py"]),
                 (["src/*/models.py"], ["src/b/x.py"]), (["**/*.py"], ["docs/x.md"]), ([], ["src/a/**"]),
                 (["./src/a/**"], ["src/b/**"]), (["src/a/../b/x.py"], ["src/b/**"]),
                 (["src/a/../c/x.py"], ["src/b/**"]), (["Src/A.py"], ["src/a.py"]), (["../o/x.py"], ["src/a.py"]),
                 (["src/{a,b}/**"], ["src/c/**"]), (["tests/cash/**"], ["tests/cashier/**"])]
        for a, b in cases:
            self.assertEqual(plan.paths_overlap(a, b), ship_decide.paths_overlap(a, b), (a, b))


class VerificationLines(unittest.TestCase):
    def test_prose_is_important_and_says_it_never_runs(self):
        found = [f for f in mech(task("T001", verification="run it and look")) if f["classId"] == plan_check.FIELD_CLASS]
        self.assertEqual([f["severity"] for f in found], ["IMPORTANT"])
        self.assertIn("never runs", found[0]["text"])

    def test_empty_prose_a_command_and_a_target_say_nothing(self):
        for value in ("", "`pytest -q`", "tests/a.py"):
            found = [f for f in mech(task("T001", verification=value)) if f["classId"] == plan_check.FIELD_CLASS]
            self.assertEqual(found, [], value)

    def test_prose_on_a_human_review_task_is_a_legitimate_manual_check(self):
        found = mech(task("T001", verification="the owner reads the text", extra="  - Human review: true"))
        self.assertEqual([f for f in found if f["classId"] == plan_check.FIELD_CLASS], [])

    def test_full_on_a_command_is_fine(self):
        found = mech(task("T001", extra="  - Verification [full]: `pnpm validate`"))
        self.assertEqual([f for f in found if f["classId"] == plan_check.FIELD_CLASS], [])

    def test_full_on_a_target_or_prose_is_important(self):
        for extra in ("  - Verification [full]: tests/a.py", "  - Verification [full]: look at it",
                      "  - Verification [full]:"):
            found = [f for f in mech(task("T001", extra=extra)) if f["classId"] == plan_check.FIELD_CLASS]
            self.assertEqual([f["severity"] for f in found], ["IMPORTANT"], extra)
            self.assertIn("applies to commands", found[0]["text"])

    def test_none_of_these_ever_blocks(self):
        found = mech(task("T001", verification="run it", extra="  - Verification [full]: tests/a.py"))
        self.assertEqual(blocking(found), [])


# The ROUND-2 E.3 example, in the shape the plan has there.
E3 = """# Change: cash-unification

## Why
Hay dos modelos de caja.

## Scope
- In: modelo de caja
- Out: facturacion

## Decisions
- D1 Un solo modelo `CashSession`

---
- [ ] T001 Unificar el modelo de caja
  - Repo: shop-api
  - Unit: U1
  - Depends on: none
  - Paths: src/cash/**, migrations/**{cash_paths}
  - Risk: persistence, money
  - Verification: tests/cash/test_model.py
  - Verification: `mise run db:migrate:check`
  - Acceptance:
    - la migracion tiene downgrade

- [ ] T002 Cierre de caja sobre el modelo nuevo
  - Repo: shop-api
  - Unit: U1
  - Depends on: T001
  - Paths: src/cash/**{cash_paths}
  - Risk: money
  - Verification: tests/cash/test_close.py
  - Acceptance:
    - el cierre cuadra al centimo

- [ ] T003 Publicar el contrato del endpoint de cierre
  - Repo: shop-api
  - Unit: U1
  - Depends on: T002
  - Paths: openapi/**{contract_paths}
  - Risk: contract
  - Gate: full
  - Verification: tests/contract/test_cash_close.py
  - Verification: `rg -q "CashCloseResponseV2" openapi/shop.yaml`
  - Acceptance:
    - el esquema publicado coincide

- [ ] T004 Pantalla de cierre
  - Repo: shop-admin
  - Unit: U2
  - Depends on: T003
  - Paths: src/app/cash/**
  - Verification: src/app/cash/close.component.spec.ts
  - Verification [full]: `pnpm validate`
  - Acceptance:
    - muestra el descuadre

- [ ] T005 Texto del comprobante de cierre
  - Repo: shop-admin
  - Unit: U2
  - Depends on: T004
  - Human review: el dueno aprueba el texto legal
  - Acceptance:
    - el texto aprobado aparece
"""


class Targets(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.api = os.path.join(self.tmp, "shop-api")
        self.admin = os.path.join(self.tmp, "shop-admin")
        for repo in (self.api, self.admin):
            os.makedirs(repo)

    def touch(self, repo, rel):
        full = os.path.join(repo, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        open(full, "w").close()

    def unbacked(self, text, root=None):
        return plan_check.unbacked_findings(text, root or self.api)

    def e3(self, cash_paths="", contract_paths=""):
        return E3.format(cash_paths=cash_paths, contract_paths=contract_paths)

    def test_e3_with_the_test_paths_declared_has_no_blocking_finding_though_nothing_exists(self):
        text = self.e3(cash_paths=", tests/cash/**", contract_paths=", tests/contract/**")
        found = self.unbacked(text) + plan_check.mechanical_findings(text)
        self.assertEqual(blocking(found), [])
        self.assertFalse(os.path.exists(os.path.join(self.api, "tests")))

    def test_e3_without_them_blocks_on_each_missing_target(self):
        found = blocking(self.unbacked(self.e3()))
        self.assertEqual(sorted(f["taskId"] for f in found), ["T001", "T002", "T003"])
        self.assertTrue(all(f["classId"] == plan_check.BLOCKING_CLASSES[0] for f in found))
        self.assertIn("tests/cash/test_model.py", found[0]["text"])
        self.assertIn("Paths", found[0]["text"])

    def test_the_admin_spec_is_covered_by_its_own_paths(self):
        found = self.unbacked(self.e3())
        self.assertNotIn("T004", [f["taskId"] for f in found])

    def test_an_existing_target_is_fine_without_paths(self):
        for rel in ("tests/cash/test_model.py", "tests/cash/test_close.py", "tests/contract/test_cash_close.py"):
            self.touch(self.api, rel)
        self.assertEqual(blocking(self.unbacked(self.e3())), [])

    def test_creation_is_planned_by_a_task_it_depends_on_transitively(self):
        text = """- [ ] T001 a
  - Repo: shop-api
  - Paths: tests/new/**
  - Acceptance:
    - a
- [ ] T002 b
  - Repo: shop-api
  - Depends on: T001
  - Acceptance:
    - b
- [ ] T003 c
  - Repo: shop-api
  - Depends on: T002
  - Verification: tests/new/test_x.py::test_y
  - Acceptance:
    - c
"""
        self.assertEqual(self.unbacked(text), [])
        unrelated = text.replace("  - Depends on: T002\n", "  - Depends on: none\n")
        self.assertEqual(len(blocking(self.unbacked(unrelated))), 1)

    def test_a_path_planned_only_by_a_task_it_does_not_depend_on_still_blocks(self):
        text = """- [ ] T001 a
  - Repo: shop-api
  - Paths: tests/new/**
  - Acceptance:
    - a
- [ ] T002 b
  - Repo: shop-api
  - Verification: tests/new/test_x.py
  - Acceptance:
    - b
"""
        self.assertEqual([f["taskId"] for f in blocking(self.unbacked(text))], ["T002"])

    def test_test_id_and_line_suffixes_are_ignored_for_existence(self):
        self.touch(self.api, "tests/a.py")
        text = "- [ ] T001 a\n  - Repo: shop-api\n  - Verification: tests/a.py::T::test_b, tests/a.py:12\n  - Acceptance:\n    - a\n"
        self.assertEqual(self.unbacked(text), [])

    def test_a_criterion_naming_the_module_still_promises_it(self):
        text = ("- [ ] T001 a\n  - Repo: shop-api\n  - Verification: tests/cash/test_close.py\n"
                "  - Acceptance:\n    - a new test_close covers the refund\n")
        self.assertEqual(self.unbacked(text), [])

    def test_a_bare_test_module_is_found_where_modules_always_were(self):
        self.touch(self.api, "tests/test_x.py")
        text = "- [ ] T001 a\n  - Repo: shop-api\n  - Verification: test_x.py\n  - Acceptance:\n    - a\n"
        self.assertEqual(self.unbacked(text), [])

    def test_a_backticked_command_keeps_todays_rule(self):
        text = ("- [ ] T001 a\n  - Repo: shop-api\n  - Verification: `pytest tests/test_gone.py`\n"
                "  - Acceptance:\n    - a\n")
        found = blocking(self.unbacked(text))
        self.assertEqual(len(found), 1)
        self.assertIn("test_gone", found[0]["text"])
        promised = text.replace("    - a\n", "    - a new tests/test_gone.py covers it\n")
        self.assertEqual(self.unbacked(promised), [])

    def test_an_earlier_target_line_is_checked_even_when_the_last_line_is_a_command(self):
        text = ("- [ ] T001 a\n  - Repo: shop-api\n  - Verification: tests/cash/test_a.py\n"
                "  - Verification: `mise run check`\n  - Acceptance:\n    - a\n")
        self.assertEqual([f["taskId"] for f in blocking(self.unbacked(text))], ["T001"])

    def test_a_repo_that_cannot_be_found_is_important_not_blocking(self):
        text = "- [ ] T001 a\n  - Repo: nowhere\n  - Verification: tests/a.py\n  - Acceptance:\n    - a\n"
        found = self.unbacked(text)
        self.assertEqual([f["severity"] for f in found], ["IMPORTANT"])
        self.assertIn("not checked", found[0]["text"])

    def test_the_cli_reports_the_same_and_stops_with_the_gate_flag(self):
        path = os.path.join(self.api, "tasks.md")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(self.e3())
        proc = subprocess.run([sys.executable, REIN, "plan", "--plan", path, "--root", self.api, "--gate"],
                              capture_output=True, text=True)
        report = json.loads(proc.stdout)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(report["decision"], "stop")
        self.assertEqual(sorted(f["taskId"] for f in blocking(report["findings"])), ["T001", "T002", "T003"])

    def test_rein_tasks_exposes_the_new_fields(self):
        path = os.path.join(self.api, "tasks.md")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(self.e3())
        proc = subprocess.run([sys.executable, REIN, "plan", self.api], capture_output=True, text=True)
        tasks = {t["id"]: t for t in json.loads(proc.stdout)["tasks"]}
        self.assertEqual(tasks["T001"]["unit"], "U1")
        self.assertEqual(tasks["T001"]["risk"], ["persistence", "money"])
        self.assertEqual([v["kind"] for v in tasks["T001"]["verifications"]], ["target", "command"])
        self.assertEqual(tasks["T004"]["verifications"][1]["tier"], "full")
        self.assertEqual(tasks["T003"]["verification"], 'rg -q "CashCloseResponseV2" openapi/shop.yaml')


class Heavy(unittest.TestCase):
    PLAN = """- [ ] T001 a
  - Verification: `pnpm validate`
  - Acceptance:
    - a
- [ ] T002 b
  - Verification: `pytest tests/test_b.py`
  - Verification [full]: `pnpm validate`
  - Acceptance:
    - b
- [ ] T003 c
  - Verification [full]: `pnpm   validate`
  - Acceptance:
    - c
- [ ] T004 d
  - Verification: `pytest tests/test_d.py`
  - Verification: `mise run ci`
  - Acceptance:
    - d
"""

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = os.path.join(self.tmp, "proj")
        os.makedirs(self.root)

    def config(self, cfg):
        with open(os.path.join(self.root, "flow.config.json"), "w", encoding="utf-8") as fh:
            json.dump(cfg, fh)

    def found(self):
        return plan_check.candidate_findings(self.PLAN, self.root)

    def test_a_heavy_command_on_a_task_tier_line_is_the_candidate_finding_with_a_suggestion(self):
        self.config({"gate": {"heavy": ["pnpm  validate", "mise run ci"]}})
        found = self.found()
        self.assertEqual([f["taskId"] for f in found], ["T001", "T004"])
        self.assertEqual({f["severity"] for f in found}, {"IMPORTANT"})
        self.assertEqual({f["classId"] for f in found}, {plan_check.CANDIDATE_CLASS})
        self.assertIn("`Verification [full]:`", found[0]["text"])
        self.assertIn("mise run ci", found[1]["text"])

    def test_a_full_tier_line_is_never_flagged(self):
        self.config({"gate": {"heavy": ["pnpm validate"]}})
        self.assertNotIn("T002", [f["taskId"] for f in self.found()])
        self.assertNotIn("T003", [f["taskId"] for f in self.found()])

    def test_without_the_key_nothing_changes(self):
        self.config({"commands": {"test": "mise run ci"}})
        found = self.found()
        self.assertEqual([f["taskId"] for f in found], ["T004"])
        self.assertNotIn("gate.heavy", found[0]["text"])

    def test_it_is_an_exact_match_and_only_a_list_of_commands(self):
        self.config({"gate": {"heavy": ["pnpm", "pnpm validate --fast", 7, None, ""]}})
        self.assertEqual(self.found(), [])
        self.config({"gate": {"heavy": "pnpm validate"}})
        self.assertEqual([f["taskId"] for f in self.found()], ["T001"])

    def test_it_is_a_candidate_command_for_the_scope_split_and_a_template_is_never_one(self):
        resolved = {"gate": {"heavy": ["pnpm validate", "pytest {tests}"]}}
        self.assertEqual(verification_scope.heavy_commands(resolved), ["pnpm validate"])
        self.assertEqual(verification_scope.split("pnpm   validate", resolved), ("", ["pnpm   validate"]))
        self.assertEqual(verification_scope.heavy_commands({}), [])
        self.assertEqual(verification_scope.heavy_commands({"gate": {"heavy": 3}}), [])

    def test_the_resolved_config_carries_the_key_through_detect(self):
        import detect
        self.config({"gate": {"heavy": ["pnpm validate"]}})
        self.assertEqual(detect.resolve(self.root)["gate"]["heavy"], ["pnpm validate"])


if __name__ == "__main__":
    unittest.main()
