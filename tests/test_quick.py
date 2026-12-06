"""`quick`: the pure start-side decisions of the quick lane."""

from __future__ import annotations

import _state  # noqa: F401  (isolates the drivers' state home)
import os
import sys
import unittest

sys.path.insert(0, os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "plugins", "rein", "lib",
))

import quick  # noqa: E402
import quota  # noqa: E402
import ship_decide  # noqa: E402

REPRODUCE = "Primero escribe un test que lo reproduzca."
DONE = ("Cuando tus tests pasen, haz commit de tu trabajo y avísame con ese informe. La verificación "
        "final (`quick done`: gate completo y, si toca, auditoría) no es tuya: la corre el orquestador "
        "desde fuera cuando yo diga *listo*; en tu terminal se rehúsa.")
LINEAR = "Incluye PPR-123 en el mensaje de commit."
NO_ID = "Commit convencional sin ID de issue: no inventes uno ni lo preguntes."
REIN = "/usr/bin/python3 /opt/rein/plugins/rein/bin/rein"
NO_REIN_COMMIT = "No incluyas `.rein/` en ningún commit."


class SlugTests(unittest.TestCase):
    def test_slug_folds_and_cuts(self):
        self.assertEqual(
            quick.slugify("Arreglar la tarjeta de Cupones usados en KPIs!!", set()),
            "arreglar-la-tarjeta-de-cupones",
        )
        self.assertEqual(quick.slugify("Ñandú acción", set()), "nandu-accion")

    def test_slug_cut_never_ends_in_dash(self):
        # the 30th character falls on the separator: it must be stripped
        slug = quick.slugify("a" * 29 + " bbbb", set())
        self.assertEqual(slug, "a" * 29)
        self.assertLessEqual(len(quick.slugify("x" * 80, set())), 30)

    def test_slug_falls_back_to_task(self):
        self.assertEqual(quick.slugify("¡¿…?! 🎉", set()), "task")
        self.assertEqual(quick.slugify("", set()), "task")

    def test_slug_suffix_on_clash(self):
        self.assertEqual(quick.slugify("x", {"quick-x", "quick-x-2"}), "x-3")
        self.assertEqual(quick.slugify("x", {"quick-y"}), "x")

    def test_clash_suffix_is_added_after_the_cut(self):
        base = quick.slugify("a" * 80, set())
        self.assertEqual(len(base), 30)
        self.assertEqual(quick.slugify("a" * 80, {"quick-" + base}), base + "-2")


class BugTests(unittest.TestCase):
    def test_bug_detection(self):
        self.assertTrue(quick.looks_like_bug("El botón de guardar no funciona"))
        self.assertTrue(quick.looks_like_bug("Sale un ERROR 500 al abrir el reporte"))
        self.assertFalse(quick.looks_like_bug("Agregar columna de cupones a la tarjeta"))
        self.assertFalse(quick.looks_like_bug("Cambiar el color del encabezado"))


class BriefTests(unittest.TestCase):
    def test_brief_bug_and_linear_variants(self):
        plain = quick.build_brief("Cambiar el color")
        self.assertNotIn(REPRODUCE, plain)
        self.assertIn(NO_ID, plain)
        self.assertNotIn("PPR-", plain)

        bug = quick.build_brief("El botón no funciona", linear="PPR-123", bug=True)
        self.assertIn(REPRODUCE, bug)
        self.assertIn(LINEAR, bug)
        self.assertNotIn(NO_ID, bug)

    def test_brief_lines_in_spec_order(self):
        sentence = "El botón no funciona"
        brief = quick.build_brief(sentence, linear="PPR-123", bug=True, rein=REIN)
        marks = [
            sentence,
            "Iteramos juntos: propón, aplica, y espera mi visto bueno antes de seguir.",
            REPRODUCE,
            REIN + " quick report",
            DONE,
            "No hagas push, merge ni PR salvo que yo lo pida; "
            "si la rama destino es main, pide confirmación antes.",
            LINEAR,
            NO_REIN_COMMIT,
            "No leas `.env*` ni credenciales.",
        ]
        positions = [brief.index(m) for m in marks]
        self.assertEqual(positions, sorted(positions))
        self.assertTrue(brief.startswith(sentence))

    def test_brief_word_budget(self):
        sentence = " ".join(["palabra"] * 40)
        for bug in (False, True):
            for linear in ("", "PPR-123"):
                brief = quick.build_brief(sentence, linear=linear, bug=bug, rein=REIN)
                # 170, plus the line that leaves `rein quick close` to the orchestrator and the
                # three guardrails Rein enforces (outside the worktree, hooks, gate config), and
                # the line that sends a question through `rein quick ask`, and the line that lets
                # the repo's own git hooks run (every worker asked about them), and the line that
                # asks for the final report through `rein quick report`, and the question classes.
                self.assertLessEqual(len(brief.split()), 330)
                self.assertIn(sentence, brief)


    def test_brief_leaves_quick_close_to_the_orchestrator(self):
        self.assertIn("`quick close` tampoco es tuyo", quick.build_brief("x"))

    def test_brief_names_rein_as_the_command_it_is_given(self):
        self.assertNotIn("python3", quick.build_brief("x"))
        brief = quick.build_brief("x", rein=REIN)
        self.assertIn("`%s quick ask " % REIN, brief)
        self.assertIn("`%s quick report " % REIN, brief)

    def test_brief_leaves_quick_done_to_the_orchestrator(self):
        brief = quick.build_brief("x", rein=REIN)
        self.assertIn(DONE, brief)
        self.assertNotIn("ejecuta `rein quick done`", brief)
        self.assertNotIn(REIN + " quick done", brief)

    def test_brief_keeps_rein_out_of_commits(self):
        self.assertIn(NO_REIN_COMMIT, quick.build_brief("x"))


class RefusalTests(unittest.TestCase):
    def test_start_refusals(self):
        self.assertEqual(quick.start_refusal(False, False, False, False), "")
        self.assertEqual(quick.start_refusal(False, True, True, False), "")
        self.assertEqual(quick.start_refusal(True, False, True, True), "")
        self.assertIn("--base", quick.start_refusal(True, True, False, False))
        dirty = quick.start_refusal(True, False, True, False)
        self.assertIn("--dirty-ok", dirty)
        self.assertNotEqual(dirty, "")

    def test_dirty_only_matters_with_here(self):
        # a new worktree starts clean whatever the main checkout looks like
        self.assertEqual(quick.start_refusal(False, False, True, False), "")


class RecordTests(unittest.TestCase):
    def test_new_record_schema(self):
        rec = quick.new_record(
            "/r", "/w", "develop", "abc123", "codex", "gpt-6.1-sol",
            "arreglar algo", "PPR-1", 1700000000.0,
        )
        self.assertEqual(
            set(rec),
            {"version", "repo", "workspace", "base", "base_sha", "agent",
             "model", "sentence", "linear", "started_at", "audit_rounds", "here"},
        )
        self.assertEqual(rec["version"], 1)
        self.assertEqual(rec["audit_rounds"], 0)
        self.assertEqual(rec["started_at"], 1700000000.0)
        self.assertEqual(rec["base_sha"], "abc123")


class FakeResult:
    def __init__(self, slot, outcome="ok", exit_code=0, elapsed_ms=10, error=""):
        self.slot, self.outcome = slot, outcome
        self.exit_code, self.elapsed_ms = exit_code, elapsed_ms
        self.error = error


class VerdictTests(unittest.TestCase):
    def test_verdict_green_red(self):
        self.assertEqual(quick.verdict([]), "green")
        self.assertEqual(quick.verdict([FakeResult("lint")]), "green")
        red = [FakeResult("lint"), FakeResult("test", "failed", 1)]
        self.assertEqual(quick.verdict(red), "red")

    def test_verdict_setup_beats_red(self):
        for outcome in ("not_invocable", "timeout", "inconclusive", "proves_nothing"):
            mixed = [FakeResult("test", "failed", 1), FakeResult("lint", outcome, None)]
            self.assertEqual(quick.verdict(mixed), "setup", outcome)


    def test_a_zero_test_run_is_unproven_not_a_setup_problem(self):
        zero = FakeResult("test", "proves_nothing", 0, error="the test command ran no tests")
        zero.zero_tests = True
        self.assertEqual(quick.verdict([FakeResult("lint"), zero]), "unproven")
        text = quick.summary([FakeResult("lint"), zero], {}, [])
        self.assertEqual(text.splitlines()[0], "verdict: unproven")
        self.assertIn("the test command ran no tests", text)
        # everything else keeps its label
        self.assertEqual(quick.verdict([zero, FakeResult("lint", "timeout", None)]), "setup")
        self.assertEqual(quick.verdict([zero, FakeResult("lint", "failed", 1)]), "red")
        self.assertEqual(quick.verdict([FakeResult("test", "proves_nothing", 0)]), "setup")

    def test_a_skipped_slot_is_no_verdict(self):
        """Skipped by design: after a failing slot (fail fast), or no test affected by the change."""
        self.assertEqual(quick.verdict([FakeResult("lint"), FakeResult("test", "skipped", None)]), "green")
        self.assertEqual(quick.verdict([FakeResult("lint", "failed", 1), FakeResult("test", "skipped", None)]), "red")


class ErrorLinesTests(unittest.TestCase):
    def test_error_lines_context_and_cap(self):
        text = "\n".join("line %d" % i for i in range(5)) + "\nTypeError: boom\n" \
            + "\n".join("after %d" % i for i in range(5))
        got = quick.error_lines(text)
        self.assertEqual(got, ["line 3", "line 4", "TypeError: boom", "after 0", "after 1"])
        many = "\n".join("error number %d" % i for i in range(60))
        self.assertEqual(len(quick.error_lines(many)), 40)
        self.assertEqual(len(quick.error_lines(many, cap=5)), 5)

    def test_error_lines_markers(self):
        for marker in ("FAIL x", "failed y", "\u2717 z", "\u00d7 z", "AssertionError: q", "ERROR"):
            self.assertTrue(quick.error_lines("ok\n" + marker), marker)
        self.assertEqual(quick.error_lines("all good\nstill fine"), [])
        self.assertEqual(quick.error_lines(""), [])

    def test_error_lines_context_does_not_duplicate(self):
        got = quick.error_lines("error a\nerror b\nx")
        self.assertEqual(got, ["error a", "error b", "x"])

    def test_error_lines_tolerates_garbage(self):
        junk = ("\ufffd" * 80 + "\n") * 60000  # about 5 MB of replacement characters
        self.assertEqual(quick.error_lines(junk), [])
        noisy = (("\ufffd" * 40 + " error\n") * 60000)
        self.assertEqual(len(quick.error_lines(noisy)), 40)
        self.assertEqual(quick.error_lines(None), [])
        self.assertLessEqual(len(quick.error_lines("error " + "x" * 5_000_000)[0]), 400)


class SummaryTests(unittest.TestCase):
    def test_summary_shows_errors_only_for_red(self):
        results = [FakeResult("lint", "ok", 0, 120),
                   FakeResult("testOne:a.spec.ts", "failed", 1, 3400)]
        outputs = {"lint": "error: this lint line must not show",
                   "testOne:a.spec.ts": "ok\nAssertionError: expected 1\nat x"}
        text = quick.summary(results, outputs, ["sin tests relacionados"])
        lines = text.splitlines()
        self.assertEqual(lines[0], "verdict: red")
        self.assertIn("lint exit=0 120ms", lines)
        self.assertIn("testOne:a.spec.ts exit=1 3400ms", lines)
        self.assertIn("AssertionError: expected 1", text)
        self.assertNotIn("must not show", text)
        self.assertEqual(lines[-1], "sin tests relacionados")

    def test_summary_green_and_missing_output(self):
        self.assertEqual(quick.summary([], {}, []), "verdict: green")
        text = quick.summary([FakeResult("test", "failed", 1, 5)], {}, [])
        self.assertIn("test exit=1 5ms", text)
        none_exit = quick.summary([FakeResult("lint", "timeout", None, 900000)], {}, [])
        self.assertIn("verdict: setup", none_exit)
        self.assertIn("lint exit=- 900000ms", none_exit)


class SetupReasonTests(unittest.TestCase):
    def test_a_setup_slot_says_why(self):
        for outcome, why in (("timeout", "timed out after 900s -- the whole process group was killed"),
                             ("not_invocable", "shell exit 127: command not found or not executable"),
                             ("inconclusive", "exit 2, output matched a known wrapper-runner message")):
            text = quick.summary([FakeResult("lint", outcome, None, 5, error=why)], {}, [])
            self.assertIn("verdict: setup", text)
            self.assertIn("%s: %s" % (outcome, why), text)

    def test_ok_and_failed_slots_print_no_reason(self):
        text = quick.summary([FakeResult("lint", "ok", 0, 5, error="stale"),
                              FakeResult("test", "failed", 1, 5, error="exit 1")], {}, [])
        self.assertNotIn("stale", text)
        self.assertNotIn("exit 1\n", text + "\n")


class PendingAuditSummaryTests(unittest.TestCase):
    def test_a_green_gate_with_an_audit_to_come_is_not_a_verdict_yet(self):
        text = quick.summary([FakeResult("lint", "ok", 0, 5)], {}, [], audit_pending=True)
        self.assertEqual(text.splitlines()[0], "gate: green \u2014 auditoría pendiente")
        self.assertNotIn("verdict:", text)

    def test_a_red_or_setup_gate_keeps_its_verdict(self):
        red = quick.summary([FakeResult("lint", "failed", 1, 5)], {}, [], audit_pending=True)
        self.assertEqual(red.splitlines()[0], "verdict: red")
        setup = quick.summary([FakeResult("lint", "timeout", None, 5)], {}, [], audit_pending=True)
        self.assertEqual(setup.splitlines()[0], "verdict: setup")

    def test_default_is_the_plain_verdict(self):
        self.assertEqual(quick.summary([], {}, []), "verdict: green")


class AuditDecisionTests(unittest.TestCase):
    CFG = ship_decide.ShipConfig()

    def test_needs_audit_risky_only(self):
        self.assertTrue(quick.needs_audit(["src/auth/login.py"]))
        big_safe = ["src/f%d.py" % i for i in range(self.CFG.large_change_files + 5)]
        self.assertFalse(quick.needs_audit(big_safe))
        self.assertFalse(quick.needs_audit([]))

    def test_the_projects_review_risky_paths_add_to_the_built_in_classes(self):
        self.assertFalse(quick.needs_audit(["src/engine/core.py"]))
        self.assertTrue(quick.needs_audit(["src/engine/core.py"], ["src/engine/**"]))

    def test_reviewer_respects_configured_brake_in_both_windows(self):
        for window in ("session", "weekly"):
            with self.subTest(window=window):
                limits = {"claude": {window: 95}, "codex": {window: 95}}
                self.assertEqual(quick.reviewer(limits, 100), quota.OPUS)
                self.assertIsNone(quick.reviewer(limits))
                limits["claude"][window] = 100
                self.assertEqual(quick.reviewer(limits, 100), quota.CODEX)
                limits["codex"][window] = 100
                self.assertIsNone(quick.reviewer(limits, 100))

    def test_reviewer_choices(self):
        cool = {"session": 1.0, "weekly": 1.0}
        hot = {"session": 95.0, "weekly": 1.0}
        self.assertEqual(quick.reviewer({"claude": cool, "codex": cool}), quota.OPUS)
        self.assertIsNone(quick.reviewer({}))
        self.assertEqual(quick.reviewer({"claude": hot, "codex": cool}), quota.CODEX)
        self.assertIsNone(quick.reviewer({"claude": hot, "codex": hot}))


if __name__ == "__main__":
    unittest.main()
