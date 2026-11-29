import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins/rein/lib"))
import integration_ready


class IntegrationReadyTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "worktree"
        self.root.mkdir()
        self.hook = self.root / "scripts/queue.sh"
        self.hook.parent.mkdir()
        self.hook.write_text('case "$1" in eligible) exit 0 ;; *) exit 75 ;; esac\n')
        self.config = self.root / "flow.config.json"
        self.command = ("sh", "scripts/queue.sh")
        self.config.write_text(json.dumps({"gate": {"integrationReady": self.command}}))
        self.git("init", "-q")
        self.git("add", ".")
        self.git("-c", "user.name=Tester", "-c", "user.email=tester@example.com",
                 "-c", "commit.gpgsign=false", "commit", "-qm", "Base")
        origin = Path(folder.name) / "origin.git"
        self.git("init", "--bare", "-q", str(origin))
        self.git("remote", "add", "origin", str(origin))
        self.git("push", "-q", "origin", "HEAD:refs/heads/develop")

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root, text=True).strip()

    def test_unpublished_base_cannot_authorize_scoped_gates(self):
        with self.hook.open("a") as hook:
            hook.write("# Unpublished hook\n")
        self.git("add", ".")
        self.git("-c", "user.name=Tester", "-c", "user.email=tester@example.com",
                 "-c", "commit.gpgsign=false", "commit", "-qm", "Local base")
        self.assertEqual(integration_ready.resolve(self.root, "HEAD"), ())

    def test_only_the_exact_base_hook_can_choose_scoped_gates(self):
        resolve = integration_ready.resolve
        base = self.git("rev-parse", "HEAD")
        self.assertEqual(resolve(self.root, "HEAD"), self.command)
        self.assertEqual(integration_ready.base_commit(self.root, "HEAD"), base)
        original = self.hook.read_text()
        self.hook.write_text("exit 0\n")
        self.assertEqual(resolve(self.root, base), ())
        self.hook.write_text(original)
        self.config.write_text("{}")
        self.assertEqual(resolve(self.root, base), ())

    def test_rejected_enqueue_is_resumable_without_reporting_success(self):
        messages = []
        base = self.git("rev-parse", "HEAD")
        result = integration_ready.enqueue(self.root, base, "some-change", self.root, messages.append)
        self.assertFalse(result)
        self.assertIn("integration handoff pending", messages[0])

    def test_handoff_changed_during_review_is_not_run(self):
        base = self.git("rev-parse", "HEAD")
        self.assertEqual(integration_ready.resolve(self.root, base), self.command)
        self.hook.write_text("touch unexpected-execution\n")
        result = integration_ready.enqueue(self.root, base, "some-change", self.root, lambda message: None)
        self.assertFalse(result)
        self.assertFalse((self.root / "unexpected-execution").exists())


if __name__ == "__main__":
    unittest.main()
