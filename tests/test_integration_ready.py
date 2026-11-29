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
        self.root = Path(folder.name)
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

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root, text=True).strip()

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
        result = integration_ready.enqueue(self.root, self.command, "some-change", self.root, messages.append)
        self.assertFalse(result)
        self.assertIn("integration handoff pending", messages[0])


if __name__ == "__main__":
    unittest.main()
