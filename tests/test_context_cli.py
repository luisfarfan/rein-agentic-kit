"""Subprocess-level tests for `rein context`'s per-command line: where a command came from, and that
`verified` comes from the gate's history, never from a command `context` runs (it runs nothing).

Runs the real CLI as a subprocess with HOME pointed at a tmpdir, so the real ~/.claude/rein state is never
touched.
"""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REIN_BIN = os.path.join(REPO_ROOT, "plugins", "rein", "bin", "rein")
REIN_PLUGIN_DIR = os.path.join(REPO_ROOT, "plugins", "rein")


class ContextCliFixture(unittest.TestCase):
    """A tmp HOME  and a throwaway project root."""

    def setUp(self):
        self.home_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.home_tmp.cleanup)
        self.home = self.home_tmp.name

        self.root_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.root_tmp.cleanup)
        self.root = self.root_tmp.name

        self._write_script("ok.sh", "#!/bin/sh\necho fine\nexit 0\n")
        self._write_config({"commands": {"test": "./ok.sh"}})

    def _write_script(self, name: str, body: str) -> None:
        path = os.path.join(self.root, name)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(body)
        os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)

    def _write_config(self, cfg: dict) -> None:
        with open(os.path.join(self.root, "flow.config.json"), "w", encoding="utf-8") as fh:
            json.dump(cfg, fh)

    def _run(self, *args: str) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env["HOME"] = self.home
        return subprocess.run(
            [sys.executable, REIN_BIN, *args],
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )

    def _line_for(self, stdout: str, slot: str) -> str:
        for line in stdout.splitlines():
            if re.match(rf"^\s*{re.escape(slot)}\s", line):
                return line
        self.fail(f"no context line for slot {slot!r} in:\n{stdout}")


class TestContextRunsNothing(ContextCliFixture):
    def test_the_command_line_says_where_it_came_from_and_nothing_ran(self):
        doctor = self._run("context", self.root)
        self.assertEqual(doctor.returncode, 0, doctor.stdout + doctor.stderr)
        line = self._line_for(doctor.stdout, "test")
        self.assertIn("declared", line)
        self.assertNotIn("verified", line)

    def test_there_is_no_verify_command(self):
        res = self._run("verify", self.root)
        self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
        self.assertIn("unknown subcommand: verify", res.stdout)
        self.assertNotIn("verifyState", self._run("context", self.root, "--json").stdout)
