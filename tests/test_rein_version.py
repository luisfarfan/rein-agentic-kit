"""Every record REIN writes says which REIN wrote it, and no reader needs it.

Past runs could not be attributed to a release because no state file carried one. The
field is additive: a record without it (written before) must still load, and a REIN that
predates it must still load a record that has it.
"""

from __future__ import annotations

import dataclasses
import json
import os
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIB = os.path.join(REPO, "plugins", "rein", "lib")
sys.path.insert(0, LIB)

import gate  # noqa: E402
import gate_log  # noqa: E402
import quick_driver  # noqa: E402
import ship_state  # noqa: E402
import version  # noqa: E402


def _state():
    return ship_state.from_plan({"tasks": []}, "repo", "demo")


class TestTheVersionHasOneSource(unittest.TestCase):
    def test_it_is_a_dotted_release_number(self):
        self.assertRegex(version.VERSION, r"^\d+\.\d+\.\d+$")

    def test_the_cli_reports_the_same_string(self):
        import subprocess
        out = subprocess.run([sys.executable, os.path.join(REPO, "plugins", "rein", "bin", "rein"), "--version"],
                             capture_output=True, text=True)
        self.assertEqual(out.stdout.strip(), "rein " + version.VERSION)


class TestShipState(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "demo.json")

    def test_save_writes_the_version(self):
        ship_state.save(_state(), self.path)
        with open(self.path, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["reinVersion"], version.VERSION)

    def test_a_state_without_it_still_loads(self):
        ship_state.save(_state(), self.path)
        with open(self.path, encoding="utf-8") as fh:
            data = json.load(fh)
        del data["reinVersion"]
        with open(self.path, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        self.assertEqual(ship_state.load(self.path).change, "demo")

    def test_an_older_rein_loads_a_state_that_has_it(self):
        """The old reader keeps only the fields it knows (`_known`): the new key is not one of them."""
        ship_state.save(_state(), self.path)
        with open(self.path, encoding="utf-8") as fh:
            data = json.load(fh)
        known = {f.name for f in dataclasses.fields(ship_state.ShipState)}
        self.assertIn("reinVersion", data)
        self.assertNotIn("reinVersion", known)
        self.assertEqual(ship_state._known(ship_state.ShipState, data).keys() - known, set())
        self.assertEqual(ship_state.load(self.path).change, "demo")


class TestGateLog(unittest.TestCase):
    def test_every_entry_carries_the_version_and_an_old_line_still_reads(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "g.jsonl")
            gate_log.append(path, {"tier": "task"})
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"tier": "old", "at": 1}) + "\n")  # written before the field
            entries = gate_log.read(path)
            self.assertEqual(entries[0]["reinVersion"], version.VERSION)
            self.assertNotIn("reinVersion", entries[1])
            self.assertIn("old", gate_log.render(entries))


class TestQuickRecord(unittest.TestCase):
    def test_the_record_is_stamped_and_an_unstamped_one_loads(self):
        with tempfile.TemporaryDirectory() as ws:
            quick_driver._write_record(ws, {"base_sha": "abc", "repo": "r"})
            path = os.path.join(ws, ".rein", "quick.json")
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            self.assertEqual(data["reinVersion"], version.VERSION)
            del data["reinVersion"]
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(data, fh)
            record, why = quick_driver._load_record(ws)
            self.assertEqual((record["repo"], why), ("r", ""))


class TestReviewEpisode(unittest.TestCase):
    def test_the_episode_carries_rein_version_and_the_consumer_keys_are_unchanged(self):
        """An external queue reads these five keys: their names and values must stay exactly as before."""
        with tempfile.TemporaryDirectory() as root:
            with open(os.path.join(root, "a.py"), "w", encoding="utf-8") as fh:
                fh.write("print(1)\n")
            ep = gate.record_review(root, "demo", "APPROVED", ["a.py"], [], "rev")
            with open(ep["path"], encoding="utf-8") as fh:
                on_disk = json.load(fh)
        self.assertEqual(on_disk["rein_version"], version.VERSION)
        self.assertEqual(on_disk["schema"], 1)
        self.assertEqual(on_disk["verdict"], "APPROVED")
        self.assertEqual(on_disk["reviewer_actor"], "rev")
        self.assertEqual(on_disk["reviewed_files"], {
            "a.py": "cc42155088fca5730758db72b2a5bca33112a941dfaa2d43098ec422ce4ea213"})
        self.assertEqual(on_disk["reviewed_state_hash"],
                         "1b24bc53c1326b144c24245003d4d5a605644386d05c524c1fbd3417f73bcbd5")
        self.assertEqual(
            sorted(set(on_disk) - {"rein_version"}),
            sorted(["schema", "change", "verdict", "reviewer_actor", "agent", "reviewed_files",
                    "reviewed_state_hash", "findings", "timestamp_utc"]))

    def test_an_episode_without_it_is_still_read(self):
        with tempfile.TemporaryDirectory() as root:
            with open(os.path.join(root, "a.py"), "w", encoding="utf-8") as fh:
                fh.write("x\n")
            ep = gate.record_review(root, "demo", "APPROVED", ["a.py"], [], "rev")
            with open(ep["path"], encoding="utf-8") as fh:
                data = json.load(fh)
            del data["rein_version"]
            with open(ep["path"], "w", encoding="utf-8") as fh:
                json.dump(data, fh)
            latest = gate.latest_episode(root, "demo")
            self.assertEqual(latest["verdict"], "APPROVED")
            self.assertTrue(gate.check_review(root, "demo")["ok"])


if __name__ == "__main__":
    unittest.main()
