"""`rein status` is read-only, strict about its options, and judges every root it is given."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REIN = os.path.join(os.path.dirname(HERE), "plugins", "rein", "bin", "rein")
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "plugins", "rein", "lib"))

import status  # noqa: E402

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


def git(root, *args):
    subprocess.run(["git", *args], cwd=root, env=dict(os.environ, **GIT_ENV), capture_output=True, check=True)


class Project(unittest.TestCase):
    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp(prefix="status-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.logs = os.path.join(self.root, "logs")
        self.env = dict(os.environ, REIN_GATE_LOG_DIR=self.logs, REIN_CACHE_DIR=os.path.join(self.root, "cache"),
                        **GIT_ENV)
        self.repo = os.path.join(self.root, "repo")
        os.makedirs(self.repo)
        git(self.repo, "init", "-q", "-b", "main")
        with open(os.path.join(self.repo, "flow.config.json"), "w") as fh:
            json.dump({"commands": {"test": "python3 t.py"}}, fh)
        with open(os.path.join(self.repo, "t.py"), "w") as fh:
            fh.write('print("1 passed in 0.01s")\n')
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "c")
        git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")  # the base is published

    def rein(self, *args):
        proc = subprocess.run([sys.executable, REIN, *args], cwd=self.repo, capture_output=True, text=True,
                              env=self.env)
        return proc.returncode, proc.stdout + proc.stderr

    def snapshot(self):
        out = {}
        for base, _dirs, files in os.walk(self.repo):
            for name in files:
                path = os.path.join(base, name)
                with open(path, "rb") as fh:
                    out[path] = fh.read()
        return out


class TestStatus(Project):
    def test_an_unknown_option_or_a_flag_without_its_value_is_a_usage_error(self):
        self.assertEqual(self.rein("status", "--bogus")[0], 2)
        self.assertEqual(self.rein("status", "--change")[0], 2)

    def test_json_names_each_check_and_its_state(self):
        self.rein("gate")
        code, out = self.rein("status", "--json")
        data = json.loads(out)
        self.assertEqual(code, 0, out)
        self.assertEqual([(c["id"], c["state"]) for c in data["verification"]["checks"]], [("test", "passed")])
        self.assertEqual(data["guarantee"], "attested locally")

    def test_status_changes_nothing_in_the_repo_its_rein_folder_or_the_index(self):
        self.rein("gate")
        os.utime(os.path.join(self.repo, "t.py"), (1, 1))  # stat info a refreshing `git status` would rewrite
        before = self.snapshot()
        for args in ((), ("--json",), ("--base", "main"), ("--base", "no-such-ref")):
            self.rein("status", *args)
        self.assertEqual(self.snapshot(), before)  # includes .git (the index) and .rein/

    def test_the_process_environment_is_left_as_it_was(self):
        os.environ.pop("GIT_OPTIONAL_LOCKS", None)
        os.environ["GIT_INDEX_FILE"] = "/somewhere/else"
        self.addCleanup(os.environ.pop, "GIT_INDEX_FILE", None)
        status.collect(self.repo)
        self.assertNotIn("GIT_OPTIONAL_LOCKS", os.environ)
        self.assertEqual(os.environ["GIT_INDEX_FILE"], "/somewhere/else")

    def test_a_directory_git_cannot_read_cannot_be_determined(self):
        plain = os.path.join(self.root, "plain")
        os.makedirs(plain)
        proc = subprocess.run([sys.executable, REIN, "status", plain], capture_output=True, text=True, env=self.env)
        self.assertEqual(proc.returncode, 126, proc.stdout)


if __name__ == "__main__":
    unittest.main()
