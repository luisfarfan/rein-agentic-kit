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
        # The fixture's host default is not develop while origin/develop exists: declared, never guessed.
        self.config.write_text(json.dumps({"gate": {"certifier": {"command": list(self.command), "covers": ["test"]},
                                                    "integrationBranch": "develop"}}))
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
        command, why = integration_ready.resolve(self.root, "HEAD")
        self.assertEqual(command, ())
        self.assertIn("is not yet in origin/develop", why)

    def test_only_the_exact_base_hook_can_choose_scoped_gates(self):
        resolve = integration_ready.resolve
        base = self.git("rev-parse", "HEAD")
        self.assertEqual(resolve(self.root, "HEAD"), (self.command, ""))
        self.assertEqual(integration_ready.base_commit(self.root, "HEAD"), base)
        original = self.hook.read_text()
        self.hook.write_text("exit 0\n")
        command, why = resolve(self.root, base)
        self.assertEqual(command, ())
        self.assertIn("the handoff script scripts/queue.sh differs from the base", why)
        self.hook.write_text(original)
        self.config.write_text("{}")
        command, why = resolve(self.root, base)
        self.assertEqual(command, ())
        self.assertIn("flow.config.json is missing, or differs from the base", why)

    def test_rejected_enqueue_is_resumable_without_reporting_success(self):
        messages = []
        base = self.git("rev-parse", "HEAD")
        result = integration_ready.enqueue(self.root, base, "some-change", self.root, messages.append)
        self.assertFalse(result)
        self.assertIn("integration handoff pending", messages[0])

    def test_handoff_changed_during_review_is_not_run(self):
        base = self.git("rev-parse", "HEAD")
        self.assertEqual(integration_ready.resolve(self.root, base), (self.command, ""))
        self.hook.write_text("touch unexpected-execution\n")
        result = integration_ready.enqueue(self.root, base, "some-change", self.root, lambda message: None)
        self.assertFalse(result)
        self.assertFalse((self.root / "unexpected-execution").exists())


    def commit(self, message):
        self.git("add", ".")
        self.git("-c", "user.name=Tester", "-c", "user.email=tester@example.com",
                 "-c", "commit.gpgsign=false", "commit", "-qm", message)
        self.git("push", "-q", "origin", "HEAD:refs/heads/develop")
        return self.git("rev-parse", "HEAD")

    def test_every_unavailable_handoff_says_why(self):
        resolve = integration_ready.resolve
        self.assertIn("no worktree or base", resolve("", "HEAD")[1])
        self.assertIn("is not a commit here", resolve(self.root, "no-such-ref")[1])
        self.config.write_text(json.dumps({"gate": {}}))
        self.assertEqual(resolve(self.root, self.commit("no handoff")), ((), "gate.certifier is not configured"))
        self.config.write_text(json.dumps({"gate": {"certifier": "sh scripts/queue.sh"}}))
        self.assertIn("must be an object", resolve(self.root, self.commit("a string"))[1])
        self.config.write_text(json.dumps({"gate": {"certifier": {"command": ["true"], "covers": ["test"]}}}))
        self.assertIn("names no repo script", resolve(self.root, self.commit("no script"))[1])
        self.config.write_text("{not json")
        self.assertIn("does not parse", resolve(self.root, self.commit("broken"))[1])

    def test_a_refused_eligible_check_keeps_its_output(self):
        self.hook.write_text('case "$1" in eligible) echo "develop is held: run 42 red" >&2; exit 3 ;; esac\n')
        command, why = integration_ready.resolve(self.root, self.commit("held"))
        self.assertEqual(command, ())
        self.assertIn("exited 3", why)
        self.assertIn("develop is held: run 42 red", why)

    def test_the_integration_branch_is_configurable(self):
        self.config.write_text(json.dumps({"gate": {"certifier": {"command": list(self.command), "covers": ["test"]},
                                                    "integrationBranch": "main"}}))
        base = self.commit("on develop only")
        command, why = integration_ready.resolve(self.root, base)
        self.assertEqual(command, ())
        self.assertIn("is not yet in origin/main", why)
        self.git("push", "-q", "origin", "HEAD:refs/heads/main")
        self.assertEqual(integration_ready.resolve(self.root, base), (self.command, ""))

    def test_enqueue_names_why_the_handoff_is_unavailable(self):
        messages = []
        self.hook.write_text("exit 0\n")
        self.assertFalse(integration_ready.enqueue(self.root, self.git("rev-parse", "HEAD"), "c", self.root,
                                                   messages.append))
        self.assertIn("differs from the base", messages[0])


class CertifierConfigTest(unittest.TestCase):
    def test_a_declared_certifier_reads_its_command_and_what_it_covers(self):
        got = integration_ready.certifier({"gate": {"certifier": {"command": ["sh", "q.sh"],
                                                                   "covers": [" test ", "full#2"]}}})
        self.assertEqual(got, {"command": ["sh", "q.sh"], "covers": ["test", "full#2"], "errors": []})

    def test_nothing_declared_reads_as_empty(self):
        self.assertEqual(integration_ready.certifier({}), {"command": [], "covers": [], "errors": []})
        self.assertEqual(integration_ready.certifier(None)["command"], [])

    def test_the_old_key_is_a_configuration_error_that_names_the_new_one(self):
        got = integration_ready.certifier({"gate": {"integrationReady": ["sh", "q.sh"]}})
        self.assertEqual(got["command"], [])
        self.assertEqual(len(got["errors"]), 1)
        self.assertIn("gate.certifier", got["errors"][0])

    def test_a_malformed_certifier_declares_nothing(self):
        for block in ("sh q.sh", {"command": "sh q.sh"}, {"command": []}, {"command": ["sh", ""]},
                      {"command": ["sh"], "covers": "test"}, {"command": ["sh"], "covers": [" "]}):
            got = integration_ready.certifier({"gate": {"certifier": block}})
            self.assertEqual(got["command"], [], block)
            self.assertTrue(got["errors"], block)


class FinishReportsEveryRepo(unittest.TestCase):
    def test_one_failed_handoff_does_not_skip_the_others(self):
        import ship
        import ship_state as ss
        from unittest import mock
        drv = ship._Driver.__new__(ship._Driver)
        drv.state = ss.ShipState(change="c", plan_path="", phase="done", audit_result="approved",
                                 worktree_paths={"api": "/wt/api", "admin": "/wt/admin"},
                                 integration_bases={"api": "a" * 40, "admin": "b" * 40})
        drv.change, drv.dry_run, drv.said = "c", True, []
        drv.say = drv.ring = drv.said.append
        for name in ("restore_launch_profiles", "release_leases"):
            setattr(drv, name, lambda: None)
        drv.limits = lambda: {}
        drv.client = mock.Mock()
        calls = []

        def enqueue(path, base, change, review_root, say):
            calls.append(path)
            say("pending: queue refused" if path == "/wt/api" else "queued")
            return path != "/wt/api"
        with mock.patch.object(ship._ready, "enqueue", enqueue):
            self.assertEqual(drv.finish(), 126)
        self.assertEqual(calls, ["/wt/api", "/wt/admin"])
        self.assertIn("api: pending: queue refused", drv.said)
        self.assertIn("admin: queued", drv.said)
        self.assertTrue(any("integration handoff pending for api" in line for line in drv.said))


if __name__ == "__main__":
    unittest.main()
