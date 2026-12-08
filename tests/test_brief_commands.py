"""e2e D02: a brief never tells an agent to run a bare `rein`. With another version first on PATH (a
migration) the auditor recorded an episode this REIN does not read. Every brief names the running REIN by
absolute path, and an episode of another schema is said to be that, not "no review"."""

from __future__ import annotations

import _state  # noqa: F401  (isolates the drivers' state home)
import json
import os
import re
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "plugins", "rein", "lib"))

import gate  # noqa: E402
import quick  # noqa: E402
import ship  # noqa: E402
import ship_state  # noqa: E402

# `rein <subcommand>` that is not the tail of the absolute path of this REIN's bin/rein.
BARE = re.compile(r"(?<!bin/)\brein (gate|review|quick|env|answer|status|done|ship|watch|plan|context|accept-outside)\b")


def bare(text: str) -> list:
    return [text[max(0, m.start() - 40):m.end() + 20] for m in BARE.finditer(text)]


class EveryBriefNamesTheRunningRein(unittest.TestCase):
    def test_rein_is_this_python_and_this_checkouts_bin_absolute(self):
        python, binary = ship.REIN.split(" ")
        self.assertEqual(python, sys.executable)
        self.assertTrue(os.path.isabs(binary) and os.path.isfile(binary), binary)
        self.assertEqual(os.path.basename(binary), "rein")

    def test_the_ship_workers_brief(self):
        task = ship_state.TaskState(id="T001", repo="api", deps=[], human_review=False, verification="make t",
                                    type="impl")
        spec = ship.build_task_spec(task, {"tasks": [{"id": "T001", "title": "x"}]},
                                    env_lines=ship.env_eval_lines("api", "/plan root"))
        self.assertEqual(bare(spec), [])
        self.assertIn(ship.REIN + " env --repo api", spec)

    def test_the_auditors_brief_ship_and_quick(self):
        gate_cmd = ship.audit_gate_command("/wt/api", "api", "/plan")
        spec = ship.build_audit_spec({"why": "w"}, {"/wt/api": ["a.py"]}, ship.REVIEWER_PROFILE, "/wt/api", "demo",
                                     gate_commands={"/wt/api": gate_cmd}, audit_base="abc123", reviewer="audit-1")
        self.assertEqual(bare(spec), [])
        self.assertIn(ship.REIN + " review record --root /wt/api --change demo --base abc123", spec)
        self.assertIn(ship.REIN + " gate /wt/api", spec)
        self.assertIn("wherever it says `rein`", spec)  # the skill file is static text

    def test_the_quick_implementers_brief(self):
        brief = quick.build_brief("arregla el login", rein=ship.REIN)
        self.assertEqual(bare(brief), [])
        self.assertIn(ship.REIN + " quick ask", brief)
        self.assertIn(ship.REIN + " quick report", brief)


class AnEpisodeOfAnotherSchemaIsSaidSo(unittest.TestCase):
    def test_the_reason_names_the_other_schema_and_the_rein_to_use(self):
        with tempfile.TemporaryDirectory() as root:
            folder = os.path.join(root, gate.EPISODE_DIR, "20261205T000000-demo")
            os.makedirs(folder)
            with open(os.path.join(folder, "episode.json"), "w") as fh:
                json.dump({"schema": 1, "change": "demo", "verdict": "APPROVED", "reviewer_actor": "x"}, fh)
            got, review, why = ship.audit_verdict(root, "demo", "succeeded", "audit-1")
        self.assertIsNone(got)
        self.assertEqual(review, {})
        self.assertIn("schema 1", why)
        self.assertIn("another REIN version", why)
        self.assertIn(ship.REIN, why)
        self.assertNotIn("without recording a review episode", why)


if __name__ == "__main__":
    unittest.main()
