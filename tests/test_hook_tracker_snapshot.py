"""A hook replay uses the commit's passive tracker export, never the live tracker."""
from __future__ import annotations

import os
from pathlib import Path
import shlex
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "plugins/rein/lib"))

import guard
from test_guard import make_repo, run_git
from test_round6 import install_hook


class HookTrackerSnapshot(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.repo = self.root / "repo"
        make_repo(str(self.repo), hook=False)
        (self.repo / ".beads").mkdir()
        self.export = self.repo / ".beads/issues.jsonl"
        self.original = b'{"id":"demo-1","status":"open"}\n'
        self.export.write_bytes(self.original)
        run_git(str(self.repo), "add", ".beads/issues.jsonl")
        run_git(str(self.repo), "commit", "-qm", "chore: tracker snapshot")
        self.base = run_git(str(self.repo), "rev-parse", "HEAD").strip()
        (self.repo / "app.py").write_text("value = 2\n")
        run_git(str(self.repo), "add", "app.py")
        run_git(str(self.repo), "commit", "-qm", "feat: change application")
        self.live = self.root / "live-tracker.jsonl"
        self.live.write_text('{"id":"demo-1","status":"closed"}\n')
        self.access = self.root / "live-tracker-access"
        self.tools = self.root / "tools"
        self.tools.mkdir()
        tool = self.tools / "bd"
        tool.write_text("#!/bin/sh\necho called >> %s\ncat %s\n" %
                        (shlex.quote(str(self.access)), shlex.quote(str(self.live))))
        tool.chmod(0o755)
        self.env = dict(os.environ, PATH=str(self.tools) + os.pathsep + os.environ["PATH"])

    def hook(self, before="", after=""):
        install_hook(str(self.repo), "pre-commit", "#!/bin/sh\n" + before + "\n" +
                     'T=$(mktemp) || exit 1\n'
                     'if bd export > "$T" && test -s "$T"; then\n'
                     '  mv "$T" .beads/issues.jsonl && git add .beads/issues.jsonl\n'
                     'fi\nrm -f "$T"\n' + after + "\n")

    def check(self, **kwargs):
        return guard.check(str(self.repo), self.base, {}, env=self.env, **kwargs)

    def test_a_historical_export_is_replayed_without_reading_the_live_tracker(self):
        self.hook()
        before = self.live.read_bytes()
        self.assertEqual(self.check(), [])
        self.assertFalse(self.access.exists(), "the real tracker CLI was invoked")
        self.assertEqual(self.live.read_bytes(), before)
        self.assertEqual(self.export.read_bytes(), self.original)
        self.assertEqual(run_git(str(self.repo), "status", "--porcelain"), "")

    def test_a_concurrent_tracker_update_does_not_change_the_replay(self):
        ready, release = self.root / "ready", self.root / "release"
        self.hook(': > %s\ni=0\nwhile [ ! -e %s ] && [ $i -lt 100 ]; do sleep .05; i=$((i+1)); done' %
                  (shlex.quote(str(ready)), shlex.quote(str(release))))
        result = {}
        def replay():
            try:
                result["problems"] = self.check()
            except Exception as exc:
                result["error"] = exc
        thread = threading.Thread(target=replay)
        thread.start()
        try:
            for _ in range(100):
                if ready.exists():
                    break
                time.sleep(.05)
            self.assertTrue(ready.exists(), "the hook did not start")
            self.live.write_text('{"id":"demo-2","status":"open"}\n')
        finally:
            release.touch()
            thread.join(15)
        self.assertFalse(thread.is_alive())
        self.assertNotIn("error", result)
        self.assertEqual(result["problems"], [])
        self.assertFalse(self.access.exists())
        self.assertEqual(self.export.read_bytes(), self.original)

    def test_a_code_autofix_is_still_rejected(self):
        self.hook(after="echo repaired >> app.py\ngit add app.py")
        problems = self.check()
        self.assertTrue(any("rewrites app.py" in p for p in problems), problems)
        self.assertEqual((self.repo / "app.py").read_text(), "value = 2\n")

    def test_a_staged_secret_is_still_rejected(self):
        (self.repo / "secret.txt").write_text("FORBIDDEN\n")
        run_git(str(self.repo), "add", "secret.txt")
        run_git(str(self.repo), "commit", "-qm", "test: staged forbidden value")
        self.hook(before="if git diff --cached | grep -q '^+.*FORBIDDEN'; then echo 'secret rejected'; exit 1; fi")
        problems = self.check()
        self.assertTrue(any("secret rejected" in p for p in problems), problems)

    def test_an_unsupported_tracker_command_is_unchecked_even_if_the_hook_swallows_it(self):
        self.hook(after="bd close demo-1 >/dev/null 2>&1 || true")
        unchecked = []
        problems = self.check(unchecked=unchecked)
        self.assertEqual(problems, [])
        self.assertEqual(len(unchecked), 1, unchecked)
        self.assertIn("tracker", unchecked[0]["text"])
        self.assertFalse(self.access.exists())

    def test_a_missing_export_is_unchecked_instead_of_opening_the_live_tracker(self):
        (self.repo / ".beads/config.yaml").write_text("issue-prefix: demo\n")
        self.export.unlink()
        run_git(str(self.repo), "add", "-A")
        run_git(str(self.repo), "commit", "-qm", "chore: omit passive export")
        self.base = run_git(str(self.repo), "rev-parse", "HEAD").strip()
        (self.repo / "app.py").write_text("value = 3\n")
        run_git(str(self.repo), "add", "app.py")
        run_git(str(self.repo), "commit", "-qm", "feat: another change")
        self.hook()
        unchecked = []
        self.assertEqual(self.check(unchecked=unchecked), [])
        self.assertEqual(len(unchecked), 1, unchecked)
        self.assertIn("committed", unchecked[0]["text"])
        self.assertFalse(self.access.exists())
        self.assertFalse(self.export.exists())

    def test_a_symlink_export_is_not_followed(self):
        self.export.unlink()
        self.export.symlink_to(self.live)
        run_git(str(self.repo), "add", ".beads/issues.jsonl")
        run_git(str(self.repo), "commit", "-qm", "chore: linked export")
        self.hook()
        problems, error = guard.run_guard(self.check)
        self.assertEqual(problems, [])
        self.assertIn("tracker snapshot", error)
        self.assertIn("not a regular file", error)
        self.assertFalse(self.access.exists())

    def test_an_ignored_live_export_is_not_used_as_a_committed_snapshot(self):
        run_git(str(self.repo), "rm", "--cached", ".beads/issues.jsonl")
        (self.repo / ".gitignore").write_text(".beads/\n")
        run_git(str(self.repo), "add", ".gitignore")
        run_git(str(self.repo), "commit", "-qm", "chore: ignore tracker database")
        self.base = run_git(str(self.repo), "rev-parse", "HEAD").strip()
        self.export.write_text('{"id":"uncommitted-live-export"}\n')
        (self.repo / "app.py").write_text("value = 4\n")
        run_git(str(self.repo), "add", "app.py")
        run_git(str(self.repo), "commit", "-qm", "feat: change with ignored tracker")
        self.hook()
        unchecked = []
        self.assertEqual(self.check(unchecked=unchecked), [])
        self.assertEqual(len(unchecked), 1, unchecked)
        self.assertIn("committed", unchecked[0]["text"])
        self.assertFalse(self.access.exists())
        self.assertIn("uncommitted-live-export", self.export.read_text())

    def test_ignored_tracker_files_are_not_cloned_as_dependencies(self):
        run_git(str(self.repo), "rm", "--cached", ".beads/issues.jsonl")
        (self.repo / ".gitignore").write_text(".beads/\n")
        run_git(str(self.repo), "add", ".gitignore")
        run_git(str(self.repo), "commit", "-qm", "chore: ignore tracker database")
        with tempfile.TemporaryDirectory() as into, patch.object(guard, "_clone_command") as clone:
            self.assertEqual(guard._clone_dependencies(str(self.repo), into), [])
            clone.assert_not_called()
            self.assertFalse((Path(into) / ".beads").exists())

    def test_a_secret_in_the_passive_export_is_still_checked(self):
        self.export.write_text('{"id":"demo-1","note":"FORBIDDEN"}\n')
        run_git(str(self.repo), "add", ".beads/issues.jsonl")
        run_git(str(self.repo), "commit", "-qm", "test: forbidden tracker value")
        self.hook(before="if git diff --cached | grep -q '^+.*FORBIDDEN'; then echo 'secret rejected'; exit 1; fi")
        problems = self.check()
        self.assertTrue(any("secret rejected" in p for p in problems), problems)

    def test_a_change_in_the_workers_worktree_is_not_hidden_as_tracker_noise(self):
        self.hook()
        original = guard._worker_state
        calls = []
        def snapshot(path):
            calls.append(path)
            if len(calls) == 2:
                self.export.write_text('{"id":"concurrent-edit"}\n')
            return original(path)
        with patch.object(guard, "_worker_state", side_effect=snapshot):
            problems = self.check()
        self.assertTrue(any(".beads/issues.jsonl" in p and "cambi" in p for p in problems), problems)
        self.assertIn("concurrent-edit", self.export.read_text())


if __name__ == "__main__":
    unittest.main()
