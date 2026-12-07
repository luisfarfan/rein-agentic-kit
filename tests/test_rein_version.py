"""Every record REIN writes says which REIN wrote it, and no reader needs it.

Past runs could not be attributed to a release because no state file carried one. The
field is additive: a record without it (written before) must still load, and a REIN that
predates it must still load a record that has it.
"""

from __future__ import annotations

import _state  # noqa: F401  (isolates the drivers' state home)
import hashlib
import json
import os
import subprocess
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


def _fresh():
    return ship_state.from_plan({"tasks": []}, "repo", "demo")


class TestTheVersionHasOneSource(unittest.TestCase):
    def test_it_is_a_dotted_release_number(self):
        self.assertRegex(version.VERSION, r"^\d+\.\d+\.\d+(\.dev\d+)?$")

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
        ship_state.save(_fresh(), self.path)
        with open(self.path, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["reinVersion"], version.VERSION)

    def test_a_state_without_it_still_loads(self):
        ship_state.save(_fresh(), self.path)
        with open(self.path, encoding="utf-8") as fh:
            data = json.load(fh)
        del data["reinVersion"]
        with open(self.path, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        self.assertEqual(ship_state.load(self.path).change, "demo")

    def test_a_state_with_a_field_this_rein_does_not_know_is_unreadable_not_guessed(self):
        ship_state.save(_fresh(), self.path)
        with open(self.path, encoding="utf-8") as fh:
            data = json.load(fh)
        data["fieldOfAnotherRein"] = 1
        with open(self.path, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        with self.assertRaises(ship_state.ShipStateCorrupt):
            ship_state.load(self.path)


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
            self.assertEqual(entries[1]["tier"], "old")


class TestQuickRecord(unittest.TestCase):
    def test_the_record_is_stamped_and_an_unstamped_one_loads(self):
        with tempfile.TemporaryDirectory() as ws:
            quick_driver._write_record(ws, {"base_sha": "abc", "repo": "r"})
            path = _state.record(ws)
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            self.assertEqual(data["reinVersion"], version.VERSION)
            del data["reinVersion"]
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(data, fh)
            record, why = quick_driver._load_record(ws)
            self.assertEqual((record["repo"], why), ("r", ""))


def _change(root, origin):
    """A repo with one commit, published to the bare repository `origin` (with no remote REIN cannot tell the
    change from the history under it), and an uncommitted `a.py`: the change a review covers. Returns the
    base sha."""
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@t", GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null")
    subprocess.run(["git", "init", "--bare", "-q", origin], capture_output=True, env=env, check=True)
    for args in (["init", "-q", "-b", "main"], ["commit", "-q", "--allow-empty", "-m", "base"],
                 ["remote", "add", "origin", origin], ["push", "-q", "origin", "main"],
                 ["remote", "set-head", "origin", "main"]):
        subprocess.run(["git", "-C", root, *args], capture_output=True, env=env, check=True)
    with open(os.path.join(root, "a.py"), "w", encoding="utf-8") as fh:
        fh.write("print(1)\n")
    return subprocess.run(["git", "-C", root, "rev-parse", "HEAD"], capture_output=True, text=True,
                          env=env, check=True).stdout.strip()


class TestReviewEpisode(unittest.TestCase):
    def test_the_episode_carries_rein_version_and_the_keys_a_reader_needs(self):
        """Schema 3: the content and mode of each file, the base and head, the deletions, one state hash."""
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as origin:
            root = os.path.realpath(root)
            base = _change(root, origin)
            ep = gate.record_review(root, "demo", "APPROVED", ["a.py"], [], "rev", base=base)
            with open(ep["path"], encoding="utf-8") as fh:
                on_disk = json.load(fh)
        self.assertEqual(on_disk["rein_version"], version.VERSION)
        self.assertEqual(on_disk["schema"], 3)
        self.assertEqual(on_disk["verdict"], "APPROVED")
        self.assertEqual(on_disk["reviewer_actor"], "rev")
        self.assertEqual(on_disk["base"], base)
        self.assertEqual(on_disk["deleted_files"], [])
        files = {"a.py": {"mode": "100644",
                          "sha256": "cc42155088fca5730758db72b2a5bca33112a941dfaa2d43098ec422ce4ea213"}}
        self.assertEqual(on_disk["reviewed_files"], files)
        canonical = json.dumps({"deleted": [], "files": files}, sort_keys=True, separators=(",", ":"))
        self.assertEqual(on_disk["reviewed_state_hash"], hashlib.sha256(canonical.encode("utf-8")).hexdigest())
        self.assertEqual(
            sorted(set(on_disk) - {"rein_version"}),
            sorted(["schema", "change", "verdict", "reviewer_actor", "agent", "reviewed_files",
                    "reviewed_state_hash", "findings", "timestamp_utc", "base", "head", "deleted_files"]))

    def test_an_episode_without_it_is_still_read(self):
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as origin:
            root = os.path.realpath(root)
            base = _change(root, origin)
            ep = gate.record_review(root, "demo", "APPROVED", ["a.py"], [], "rev", base=base)
            with open(ep["path"], encoding="utf-8") as fh:
                data = json.load(fh)
            del data["rein_version"]
            with open(ep["path"], "w", encoding="utf-8") as fh:
                json.dump(data, fh)
            latest = gate.latest_episode(root, "demo")
            self.assertEqual(latest["verdict"], "APPROVED")
            self.assertTrue(gate.check_review(root, "demo", base=base)["ok"])



if __name__ == "__main__":
    unittest.main()
