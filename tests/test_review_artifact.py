"""The human_review gate keeps its review artifact with the plan, not in a temp directory.

The owner's sign-off list (what to check by hand, task by task) used to be written wherever the
orchestrating session had a scratchpad -- /private/tmp, wiped on reboot. When a task needs human
review, Rein writes `review-<task>.md` into `.rein/review/<change>/` and the owner's question
gives that path."""

from __future__ import annotations

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "plugins", "rein", "lib"))

from test_ship import FakeOrca, ShipCase, _flag, scripted_gate  # noqa: E402

PLAN = ("# Change: demo\n\n- [ ] T001 Revisar los textos del arbol\n  - Repo: proxima-api\n"
        "  - Human review: true\n  - Verification: `pnpm test`\n  - Acceptance:\n"
        "    - Cada nodo dice lo que muestra la pantalla\n")


class ReviewArtifact(ShipCase):
    def ship(self):
        fake = FakeOrca(self.root, repos=("proxima-api",))
        fake.auto_resolve = "approve"
        fake.on_audit = self.approve_audit()
        self.assertEqual(self.run_ship(fake, scripted_gate()), 0, self.out)
        return [_flag(c, "--question") for c in fake.calls if c[:2] == ["orchestration", "gate-create"]]

    def test_a_flat_plan_keeps_it_under_rein_review(self):
        self.write_plan(PLAN)
        [question] = self.ship()
        path = os.path.join(self.root, ".rein", "review", "demo", "review-T001.md")
        self.assertIn(path, question)
        self.assertTrue(os.path.isfile(path))


if __name__ == "__main__":
    unittest.main()
