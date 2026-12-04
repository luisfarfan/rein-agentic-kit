"""verification_scope.split: which part of a Verification is the candidate's."""

from __future__ import annotations

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "plugins", "rein", "lib"))

import verification_scope as vs  # noqa: E402

CONFIG = {"commands": {"test": "mise run test", "build": "pnpm build",
                       "testOne": "pytest {target}", "testAffected": "vitest related {files}"},
          "gate": {"fullVerify": ["mise run verify", "mise run ci"]}}


class Split(unittest.TestCase):
    def test_an_exact_candidate_is_deferred_whole(self):
        for command in ("mise run verify", "mise run ci", "mise run test", "pnpm build"):
            with self.subTest(command):
                self.assertEqual(vs.split(command, CONFIG), ("", [command]))

    def test_a_targeted_command_is_not_touched(self):
        self.assertEqual(vs.split("pytest tests/test_a.py -q", CONFIG), ("pytest tests/test_a.py -q", []))

    def test_a_compound_is_split_on_top_level_and(self):
        self.assertEqual(
            vs.split("mise run lint && mise run test:affected && pnpm build", CONFIG),
            ("mise run lint && mise run test:affected", ["pnpm build"]))
        self.assertEqual(vs.split("pytest a.py && mise run verify", CONFIG), ("pytest a.py", ["mise run verify"]))
        self.assertEqual(vs.split("mise run test && pnpm build", CONFIG),
                         ("", ["mise run test", "pnpm build"]))

    def test_a_command_listed_twice_is_deferred_once_in_order(self):
        self.assertEqual(vs.split("mise run ci && pytest a.py && mise run ci && pnpm build", CONFIG),
                         ("pytest a.py", ["mise run ci", "pnpm build"]))

    def test_other_shell_control_keeps_the_command_one_unit(self):
        for command in ("pytest a.py || mise run verify", "pytest a.py; mise run verify",
                        "pytest a.py | mise run verify", "(mise run verify) && pytest a.py",
                        "echo $(mise run verify) && pytest a.py", "echo `x` && mise run verify",
                        "mise run verify > out.txt && pytest a.py", "mise run verify & pytest a.py",
                        "pytest a.py && mise run verify 2>&1", "pytest a.py\nmise run verify && x",
                        "pytest a.py && mise run verify || true"):
            with self.subTest(command):
                self.assertEqual(vs.split(command, CONFIG), (command, []))

    def test_a_whole_unit_that_is_a_candidate_is_still_deferred(self):
        self.assertEqual(vs.split("mise  run   verify", CONFIG), ("", ["mise  run   verify"]))

    def test_quotes_hide_their_content(self):
        quoted = "pytest -k 'a && b' && mise run verify"
        self.assertEqual(vs.split(quoted, CONFIG), ("pytest -k 'a && b'", ["mise run verify"]))
        only = 'echo "mise run verify && x"'
        self.assertEqual(vs.split(only, CONFIG), (only, []))
        self.assertEqual(vs.split("pytest -k 'a;b' && mise run verify", CONFIG), ("pytest -k 'a;b'", ["mise run verify"]))
        for command in ('echo "$(x)" && mise run verify', "echo 'unbalanced && mise run verify"):
            self.assertEqual(vs.split(command, CONFIG), (command, []))

    def test_a_chain_is_split_only_when_what_stays_is_a_check(self):
        # Anything else may set the context its candidate command needs (re-audit (c)).
        for command in ("cd packages/api && mise run verify", "nvm use 18 && mise run verify",
                        "source .venv/bin/activate && mise run verify", "docker compose up -d && mise run verify",
                        "export X=1 && mise run verify", "echo 'a;b' && mise run verify"):
            self.assertEqual(vs.split(command, CONFIG), (command, []), command)
        for check in ("CI=1 pytest tests/a.py", "python3 -B -m unittest -q tests.test_a", "pnpm vitest run a.test.ts",
                      "go test ./pkg/...", "mise run test:unit -- a"):
            self.assertEqual(vs.split(check + " && mise run verify", CONFIG), (check, ["mise run verify"]), check)

    def test_whitespace_is_normalized_for_the_comparison_only(self):
        self.assertEqual(vs.split("pytest  a.py   &&   mise   run  verify", CONFIG),
                         ("pytest  a.py", ["mise   run  verify"]))

    def test_a_compound_candidate_matches_as_a_run_of_parts(self):
        config = {"commands": {"test": "pnpm lint && pnpm test"}}
        self.assertEqual(vs.split("pnpm lint && pnpm test", config), ("", ["pnpm lint && pnpm test"]))
        self.assertEqual(vs.split("pytest a.py && pnpm lint && pnpm test", config),
                         ("pytest a.py", ["pnpm lint && pnpm test"]))

    def test_templates_with_placeholders_are_never_candidates(self):
        self.assertEqual(vs.split("pytest {target}", CONFIG), ("pytest {target}", []))
        self.assertNotIn("pytest {target}", vs.candidate_commands(CONFIG))
        self.assertNotIn("vitest related {files}", vs.candidate_commands(CONFIG))

    def test_empty_config_and_empty_command_defer_nothing(self):
        for config in ({}, None, {"commands": None, "gate": {"fullVerify": 3}}):
            self.assertEqual(vs.split("mise run verify", config), ("mise run verify", []))
        self.assertEqual(vs.split("", CONFIG), ("", []))
        self.assertEqual(vs.split("   ", CONFIG), ("", []))

    def test_full_verify_may_be_a_string(self):
        self.assertEqual(vs.split("make verify", {"gate": {"fullVerify": " make   verify "}}),
                         ("", ["make verify"]))

    def test_an_empty_piece_is_not_split(self):
        self.assertEqual(vs.split("&& mise run verify", CONFIG), ("&& mise run verify", []))
        self.assertEqual(vs.split("mise run verify &&", CONFIG), ("mise run verify &&", []))


if __name__ == "__main__":
    unittest.main()
