"""`quick_driver.start_quick`: the I/O driver behind `rein quick "<sentence>"`.

No test shells out to `orca` or git: a fake runner replays the recorded
fixtures from tests/fixtures/orca and a fake `git` answers from a script.
The workspaces are temp dirs so the record can be really written.
"""

from __future__ import annotations

import _state  # noqa: F401  (isolates the drivers' state home)
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "plugins", "rein", "lib"))

sys.path.insert(0, HERE)
import gate  # noqa: E402
import project_brief  # noqa: E402
import quick  # noqa: E402
import quick_driver  # noqa: E402
import ship  # noqa: E402
import verify  # noqa: E402
import version as rein_version  # noqa: E402
from orca_client import OrcaClient  # noqa: E402

FIXTURES = os.path.join(HERE, "fixtures", "orca")
SHA = "a" * 40


def _fixture(name):
    with open(os.path.join(FIXTURES, name + ".json"), encoding="utf-8") as fh:
        return json.load(fh)["result"]


def _limits(claude_weekly, codex_weekly, claude_session=5):
    def block(provider, session, weekly):
        return {"provider": provider, "status": "ok", "updatedAt": time.time() * 1000,
                "session": {"usedPercent": session}, "weekly": {"usedPercent": weekly}}
    return {"rateLimits": {"claude": block("claude", claude_session, claude_weekly),
                           "codex": block("codex", 5, codex_weekly)}}


class _Orca:
    """Fake orca runner: answers by subcommand and records every argv."""

    def __init__(self, repos, limits, worktree_path="", fail_create=None):
        self.calls = []
        self.repos = repos
        self.limits = limits
        self.worktree_path = worktree_path
        self.fail_create = fail_create

    def __call__(self, argv):
        self.calls.append(list(argv))
        head = argv[1:3]
        if head == ["repo", "list"]:
            return 0, json.dumps({"ok": True, "result": {"repos": self.repos}})
        if head == ["account", "list"]:
            return 0, json.dumps({"ok": True, "result": self.limits})
        if head == ["worktree", "create"]:
            if self.fail_create:
                return 1, json.dumps(self.fail_create)
            result = _fixture("worktree_create")
            result["worktree"]["path"] = self.worktree_path
            return 0, json.dumps({"ok": True, "result": result})
        if head == ["agent", "launch"]:
            return 0, json.dumps({"ok": True, "result": _fixture("agent_launch")})
        return 1, json.dumps({"ok": False, "error": {"code": "unknown", "message": "no"}})

    def launches(self):
        return [c for c in self.calls if c[1:3] in (["worktree", "create"], ["agent", "launch"])]

    def called(self, *sub):
        return any(c[1:1 + len(sub)] == list(sub) for c in self.calls)


class _Git:
    """Fake `git(path, *args) -> (code, stdout)`."""

    def __init__(self, branches="", status="", ignored=True, sha=SHA, branch="develop"):
        self.calls = []
        self.branches = branches
        self.status = status
        self.ignored = ignored
        self.sha = sha
        self.branch = branch
        self.exclude = None  # what `rev-parse --git-path info/exclude` prints; None = fails
        self.remote_refs = set()  # branches whose `origin/<b>` ref exists
        self.local_refs = {"develop"}  # branches whose `refs/heads/<b>` ref exists
        self.origin_head = None  # what `symbolic-ref origin/HEAD` prints; None = unset
        self.fetch_code = 0

    def __call__(self, path, *args):
        self.calls.append((path,) + args)
        if args[:2] == ("branch", "--list"):
            return 0, self.branches
        if args[:2] == ("status", "--porcelain"):
            return 0, self.status
        if args[:1] == ("check-ignore",):
            return (0 if self.ignored else 1), ""
        if args == ("rev-parse", "HEAD"):
            return 0, self.sha + "\n"
        if args == ("rev-parse", "--git-path", "info/exclude"):
            return (1, "") if self.exclude is None else (0, self.exclude + "\n")
        if args[:2] == ("rev-parse", "--abbrev-ref"):
            return 0, self.branch + "\n"
        if args[:1] == ("for-each-ref",):
            return 0, "".join(b + "\n" for b in sorted(self.local_refs))
        if args == ("symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD"):
            return (1, "") if self.origin_head is None else (0, self.origin_head + "\n")
        if args[:3] == ("rev-parse", "--verify", "--quiet"):
            ref = args[3]
            remote, local = "refs/remotes/origin/", "refs/heads/"
            known = ((ref.startswith(remote) and ref[len(remote):] in self.remote_refs)
                     or (ref.startswith(local) and ref[len(local):] in self.local_refs))
            return (0, SHA + "\n") if known else (1, "")
        return 1, ""

    def fetch(self, path, base):
        self.calls.append((path, "fetch", "origin", "--", base))
        return self.fetch_code, ("fatal: no remote" if self.fetch_code else "")


class RunFetchTests(unittest.TestCase):
    def fake_run(self, outcome):
        calls = []

        def run(argv, **kw):
            calls.append((argv, kw))
            if isinstance(outcome, BaseException):
                raise outcome
            return subprocess.CompletedProcess(argv, *outcome)

        return calls, run

    def run_fetch(self, outcome):
        calls, run = self.fake_run(outcome)
        original = quick_driver.subprocess.run
        quick_driver.subprocess.run = run
        self.addCleanup(setattr, quick_driver.subprocess, "run", original)
        return quick_driver.run_fetch("/repo", "develop"), calls

    def test_never_prompts_and_is_bounded(self):
        (code, _), [(argv, kw)] = self.run_fetch((0, "", ""))
        self.assertEqual(code, 0)
        self.assertEqual(argv, ["git", "-C", "/repo", "fetch", "--quiet", "origin", "--", "develop"])
        self.assertEqual(kw["env"]["GIT_TERMINAL_PROMPT"], "0")
        self.assertEqual(kw["timeout"], 60)

    def test_timeout_is_a_failed_fetch(self):
        (code, reason), _ = self.run_fetch(subprocess.TimeoutExpired("git", 60))
        self.assertNotEqual(code, 0)
        self.assertIn("60", reason)

    def test_failure_carries_gits_stderr(self):
        (code, reason), _ = self.run_fetch((128, "", "fatal: could not read Username\n"))
        self.assertEqual(code, 128)
        self.assertIn("could not read Username", reason)

    def test_missing_git_is_a_failed_fetch(self):
        (code, _), _ = self.run_fetch(OSError("no git"))
        self.assertNotEqual(code, 0)


class DriverCase(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.repo_path = os.path.join(self.root, "proxima-api")
        self.worktree = os.path.join(self.root, "wt", "quick-x")
        os.makedirs(self.repo_path)
        os.makedirs(self.worktree)
        self.repos = [
            {"id": "r1", "path": self.repo_path, "displayName": "proxima-api"},
            {"id": "r2", "path": os.path.join(self.root, "proxima-hub"), "displayName": "proxima-hub"},
        ]
        self.out = []

    def run_quick(self, sentence="arregla el boton", *, orca=None, git=None, limits=None, **kw):
        orca = orca or _Orca(self.repos, limits or _limits(10, 10), self.worktree)
        git = git or _Git()
        kw.setdefault("repo", "proxima-api")
        code = quick_driver.start_quick(
            sentence, client=OrcaClient(executable="ORCA", runner=orca),
            git=git, fetch=kw.pop("fetch", None) or git.fetch, now=lambda: 1234.5,
            say=self.out.append, **kw)
        return code, orca, git

    def record(self, workspace):
        with open(_state.record(workspace), encoding="utf-8") as fh:
            return json.load(fh)

    def text(self):
        return "\n".join(self.out)


class StartTests(DriverCase):
    def test_a_bare_repository_launches_nothing(self):
        class Bare(_Git):
            def __call__(self, cwd, *args):
                if args == ("rev-parse", "--is-inside-work-tree"):
                    return 0, "false\n"
                return super().__call__(cwd, *args)
        code, orca, _ = self.run_quick(git=Bare())
        self.assertEqual((code, orca.launches()), (2, []))
        self.assertIn("no checkout", self.text())

    def test_default_creates_a_worktree_from_develop(self):
        code, orca, git = self.run_quick("arregla el boton", linear="PPR-9")
        self.assertEqual(code, 0)
        [argv] = orca.launches()
        # The standing project brief: the branch it starts from is the one fact this repo declares.
        brief = quick.build_brief("arregla el boton", "PPR-9", False, ship.worker_rein("quick"),
                                  project_brief=project_brief.render(project_brief.gather(self.repo_path, "develop")))
        self.assertIn("Integration branch: develop", brief)
        self.assertEqual(argv, [
            "ORCA", "worktree", "create", "--repo", "id:r1", "--name", "quick-arregla-el-boton",
            "--base-branch", "develop", "--agent", "claude", "--model", "sonnet",
            "--prompt", brief, "--surface", "terminal", "--setup", "run", "--activate", "--no-parent",
            "--linear-issue", "PPR-9",
            "--json"])
        rec = self.record(self.worktree)
        self.assertIsInstance(rec.pop("outside_before"), dict)  # the other checkouts, for the guard
        self.assertEqual(rec.pop("policy_root"), self.repo_path)  # whose ship.models its audit obeys
        self.assertEqual(rec.pop("reinVersion"), rein_version.VERSION)  # which REIN wrote the file
        self.assertEqual(rec, quick.new_record(
            "proxima-api", self.worktree, "develop", SHA, "claude", "sonnet",
            "arregla el boton", "PPR-9", 1234.5))
        # base_sha is HEAD of the NEW worktree, not a merge base
        self.assertIn((self.worktree, "rev-parse", "HEAD"), git.calls)
        text = self.text()
        for part in ("claude", "sonnet", self.worktree):
            self.assertIn(part, text)

    def test_base_is_passed_through(self):
        code, orca, _ = self.run_quick(base="main")
        self.assertEqual(code, 0)
        argv = orca.launches()[0]
        self.assertEqual(argv[argv.index("--base-branch") + 1], "main")
        self.assertEqual(self.record(self.worktree)["base"], "main")

    def base_branch_of(self, orca):
        argv = orca.launches()[0]
        return argv[argv.index("--base-branch") + 1]

    def test_fetch_runs_in_the_repo_before_the_worktree_is_created(self):
        order = []
        git = _Git()
        git.remote_refs = {"develop"}
        inner = git.__call__

        def spy(path, *args):
            order.append(("git",) + (path,) + args)
            return inner(path, *args)

        class Spy(_Orca):
            def __call__(self, argv):
                if argv[1:3] == ["worktree", "create"]:
                    order.append(("create",))
                return super().__call__(argv)

        def spy_fetch(path, base):
            order.append(("git", path, "fetch", "origin", "--", base))
            return 0, ""

        orca = Spy(self.repos, _limits(10, 10), self.worktree)
        spy.fetch = spy_fetch
        code, _, _ = self.run_quick(orca=orca, git=spy)
        self.assertEqual(code, 0)
        fetch = ("git", self.repo_path, "fetch", "origin", "--", "develop")
        self.assertIn(fetch, order)
        self.assertLess(order.index(fetch), order.index(("create",)))

    def test_branches_from_origin_when_the_remote_ref_exists(self):
        git = _Git()
        git.remote_refs = {"develop"}
        code, orca, _ = self.run_quick(git=git)
        self.assertEqual(code, 0)
        self.assertEqual(self.base_branch_of(orca), "origin/develop")
        self.assertIn((self.repo_path, "rev-parse", "--verify", "--quiet",
                       "refs/remotes/origin/develop"), git.calls)
        # the record keeps the branch name the owner asked for
        self.assertEqual(self.record(self.worktree)["base"], "develop")
        self.assertEqual(self.record(self.worktree)["base_sha"], SHA)

    def test_branches_from_the_local_base_without_a_remote_ref(self):
        code, orca, _ = self.run_quick()
        self.assertEqual(code, 0)
        self.assertEqual(self.base_branch_of(orca), "develop")

    def test_base_main_branches_from_origin_main(self):
        git = _Git()
        git.remote_refs = {"main"}
        code, orca, git = self.run_quick(base="main", git=git)
        self.assertEqual(code, 0)
        self.assertEqual(self.base_branch_of(orca), "origin/main")
        self.assertIn((self.repo_path, "fetch", "origin", "--", "main"), git.calls)
        self.assertEqual(self.record(self.worktree)["base"], "main")

    def test_without_develop_it_branches_from_the_remote_default(self):
        git = _Git()
        git.local_refs = set()
        git.remote_refs = {"main"}
        git.origin_head = "origin/main"
        code, orca, _ = self.run_quick(git=git)
        self.assertEqual(code, 0)
        self.assertEqual(self.base_branch_of(orca), "origin/main")
        self.assertEqual(self.record(self.worktree)["base"], "main")
        self.assertNotIn("este repo no tiene develop", self.text())  # develop is not special any more
        self.assertIn((self.repo_path, "fetch", "origin", "--", "main"), git.calls)

    def test_without_origin_head_the_checked_out_branch_is_the_base(self):
        git = _Git(branch="main")  # was: the fixture's checkout said develop while no develop existed
        git.local_refs = {"main"}
        git.remote_refs = {"main"}
        code, orca, _ = self.run_quick(git=git)
        self.assertEqual(code, 0)
        self.assertEqual(self.base_branch_of(orca), "origin/main")
        self.assertEqual(self.record(self.worktree)["base"], "main")

    def test_without_origin_head_it_uses_the_local_checked_out_branch(self):
        git = _Git(branch="main")  # was: the fixture's checkout said develop while only main existed
        git.local_refs = {"main"}
        code, orca, _ = self.run_quick(git=git)
        self.assertEqual(code, 0)
        self.assertEqual(self.base_branch_of(orca), "main")
        self.assertEqual(self.record(self.worktree)["base"], "main")

    def test_a_remote_default_other_than_main_is_used(self):
        git = _Git()
        git.local_refs = set()
        git.remote_refs = {"trunk"}
        git.origin_head = "origin/trunk"
        code, orca, _ = self.run_quick(git=git)
        self.assertEqual(code, 0)
        self.assertEqual(self.base_branch_of(orca), "origin/trunk")
        self.assertEqual(self.record(self.worktree)["base"], "trunk")
        self.assertNotIn("este repo no tiene develop", self.text())

    def test_a_missing_develop_fetch_failure_is_not_reported_when_falling_back(self):
        git = _Git()
        git.local_refs = set()
        git.remote_refs = {"main"}
        git.origin_head = "origin/main"

        def fetch(path, base):
            return (128, "fatal: couldn't find remote ref develop") if base == "develop" else (0, "")
        code, _, _ = self.run_quick(git=git, fetch=fetch)
        self.assertEqual(code, 0)
        self.assertNotIn("no pude actualizar", self.text())

    def test_a_local_develop_does_not_outrank_the_remote_default(self):
        # was test_only_a_local_develop_is_still_develop: develop is no longer special
        git = _Git()
        git.local_refs = {"develop"}
        git.origin_head = "origin/main"
        git.remote_refs = {"main"}
        code, orca, _ = self.run_quick(git=git)
        self.assertEqual(code, 0)
        self.assertEqual(self.base_branch_of(orca), "origin/main")
        self.assertEqual(self.record(self.worktree)["base"], "main")

    def test_origin_develop_beside_another_remote_default_is_ambiguous_and_refused(self):
        # was test_develop_on_origin_wins_over_the_remote_default: Rein never guesses between the two
        git = _Git()
        git.local_refs = set()
        git.remote_refs = {"develop", "main"}
        git.origin_head = "origin/main"
        code, orca, _ = self.run_quick(git=git)
        self.assertEqual(code, 2)
        self.assertEqual(orca.launches(), [])
        self.assertIn("both main and develop exist on the remote; declare gate.integrationBranch", self.text())
        self.assertIn("--base", self.text())

    def test_a_declared_integration_branch_settles_the_ambiguity(self):
        git = _Git()
        git.local_refs = set()
        git.remote_refs = {"develop", "main"}
        git.origin_head = "origin/main"
        with open(os.path.join(self.repo_path, "flow.config.json"), "w", encoding="utf-8") as fh:
            json.dump({"gate": {"integrationBranch": "develop"}}, fh)
        code, orca, _ = self.run_quick(git=git)
        self.assertEqual(code, 0)
        self.assertEqual(self.base_branch_of(orca), "origin/develop")

    def test_an_explicit_base_needs_no_integration_branch(self):
        git = _Git()
        git.local_refs = set()
        git.remote_refs = {"develop", "main"}
        git.origin_head = "origin/main"  # ambiguous, but the owner named the base
        code, orca, _ = self.run_quick(git=git, base="main")
        self.assertEqual(code, 0)
        self.assertEqual(self.base_branch_of(orca), "origin/main")

    def test_no_develop_and_no_default_asks_for_base_and_calls_orca_not_at_all(self):
        git = _Git()
        git.local_refs = set()
        code, orca, _ = self.run_quick(git=git)
        self.assertEqual(code, 2)
        self.assertIn("--base", self.text())
        self.assertEqual(orca.launches(), [])

    def test_an_explicit_base_never_falls_back(self):
        git = _Git()
        git.local_refs = set()
        git.remote_refs = {"main"}
        git.origin_head = "origin/main"
        code, orca, _ = self.run_quick(git=git, base="develop")
        self.assertEqual(code, 0)
        self.assertEqual(self.base_branch_of(orca), "develop")
        self.assertEqual(self.record(self.worktree)["base"], "develop")
        self.assertNotIn("este repo no tiene develop", self.text())
        self.assertFalse([c for c in git.calls if c[1:2] == ("symbolic-ref",)])

    def test_failed_fetch_says_so_and_still_launches_with_the_local_base(self):
        git = _Git()
        git.fetch_code = 128
        code, orca, _ = self.run_quick(git=git)
        self.assertEqual(code, 0)
        text = self.text()
        self.assertIn("no pude actualizar origin/develop", text)
        self.assertIn("fatal: no remote", text)  # git's own reason is surfaced
        self.assertIn("uso develop local", text)
        self.assertEqual(self.base_branch_of(orca), "develop")
        self.assertEqual(len(orca.launches()), 1)

    def test_a_failed_fetch_names_the_stale_remote_ref_it_branches_from(self):
        git = _Git()
        git.remote_refs = {"develop"}
        git.fetch_code = 1
        code, orca, _ = self.run_quick(git=git)
        self.assertEqual(code, 0)
        self.assertEqual(self.base_branch_of(orca), "origin/develop")
        self.assertIn("uso origin/develop", self.text())
        self.assertNotIn("develop local", self.text())

    def test_a_timed_out_fetch_is_a_failed_fetch(self):
        def timed_out(path, base):
            return 124, "tiempo agotado tras 60s"
        code, orca, _ = self.run_quick(fetch=timed_out)
        self.assertEqual(code, 0)
        self.assertIn("tiempo agotado", self.text())
        self.assertEqual(self.base_branch_of(orca), "develop")

    def test_here_performs_no_fetch(self):
        code, _, git = self.run_quick(here=True, git=_Git(branch="feature/x"))
        self.assertEqual(code, 0)
        self.assertFalse([c for c in git.calls if c[1:2] == ("fetch",)])

    def test_here_launches_in_the_main_checkout(self):
        code, orca, git = self.run_quick(here=True, git=_Git(branch="feature/x"))
        self.assertEqual(code, 0)
        [argv] = orca.launches()
        self.assertEqual(argv[1:3], ["agent", "launch"])
        self.assertEqual(argv[argv.index("--worktree") + 1], "path:" + self.repo_path)
        self.assertFalse(orca.called("worktree", "create"))
        rec = self.record(self.repo_path)
        self.assertEqual((rec["base"], rec["base_sha"], rec["workspace"]),
                         ("feature/x", SHA, self.repo_path))

    def test_here_refuses_dirty_but_ignores_rein_state(self):
        code, orca, _ = self.run_quick(here=True, git=_Git(status=" M src/a.py\n"))
        self.assertEqual(code, 2)
        self.assertIn("uncommitted", self.text())
        self.assertEqual(orca.launches(), [])
        self.out.clear()
        code, orca, _ = self.run_quick(
            here=True, git=_Git(status="?? .rein/\n M .rein/quick.json\n"))
        self.assertEqual(code, 0)
        self.assertEqual(len(orca.launches()), 1)

    def test_dirty_ok_allows_it(self):
        code, orca, _ = self.run_quick(here=True, dirty_ok=True,
                                       git=_Git(status=" M src/a.py\n"))
        self.assertEqual(code, 0)
        self.assertEqual(len(orca.launches()), 1)

    def test_default_does_not_look_at_dirtiness(self):
        git = _Git(status=" M src/a.py\n")
        code, _, _ = self.run_quick(git=git)
        self.assertEqual(code, 0)
        self.assertFalse([c for c in git.calls if c[1:3] == ("status", "--porcelain")])

    def test_here_with_base_is_usage(self):
        code, orca, _ = self.run_quick(here=True, base="main")
        self.assertEqual(code, 2)
        self.assertIn("--here", self.text())
        self.assertEqual(orca.launches(), [])

    def test_unknown_repo_lists_names(self):
        code, orca, _ = self.run_quick(repo="nope")
        self.assertEqual(code, 2)
        self.assertIn("proxima-api", self.text())
        self.assertIn("proxima-hub", self.text())
        self.assertEqual(orca.launches(), [])

    def test_empty_repo_uses_the_one_containing_cwd(self):
        inner = os.path.join(self.repo_path, "src")
        os.makedirs(inner)
        code, orca, _ = self.run_quick(repo="", cwd=inner)
        self.assertEqual(code, 0)
        self.assertEqual(orca.launches()[0][orca.launches()[0].index("--repo") + 1], "id:r1")

    def test_empty_repo_outside_every_repo_is_usage(self):
        code, _, _ = self.run_quick(repo="", cwd=self.root)
        self.assertEqual(code, 2)
        self.assertIn("proxima-api", self.text())


class AgentTests(DriverCase):
    def test_repo_brake_percent_allows_95(self):
        with open(os.path.join(self.repo_path, "flow.config.json"), "w") as fh:
            json.dump({"ship": {"brakePercent": 100}}, fh)
        code, orca, _ = self.run_quick(limits=_limits(10, 95, claude_session=95))
        self.assertEqual(code, 0)
        argv = orca.launches()[0]
        self.assertEqual(argv[argv.index("--agent") + 1], "claude")

    def test_repo_brake_percent_allows_codex_at_95(self):
        with open(os.path.join(self.repo_path, "flow.config.json"), "w") as fh:
            json.dump({"ship": {"brakePercent": 100}}, fh)
        code, orca, _ = self.run_quick(limits=_limits(77, 95))
        self.assertEqual(code, 0)
        argv = orca.launches()[0]
        self.assertEqual(argv[argv.index("--agent") + 1], "codex")

    def test_repo_brake_percent_stops_at_100(self):
        with open(os.path.join(self.repo_path, "flow.config.json"), "w") as fh:
            json.dump({"ship": {"brakePercent": 100}}, fh)
        code, orca, _ = self.run_quick(limits=_limits(10, 100, claude_session=100))
        self.assertEqual(code, 1)
        self.assertEqual(orca.launches(), [])
        self.assertEqual(sum("limit 100%" in line for line in self.out), 2)


    def test_every_provider_braked_launches_nothing(self):
        # Claude's weekly is under the threshold (a candidate) but its session is full
        code, orca, _ = self.run_quick(limits=_limits(10, 93, claude_session=95))
        self.assertEqual(code, 1)
        self.assertEqual(orca.launches(), [])
        braked = [l for l in self.out if "usage is at" in l]
        self.assertEqual(len(braked), 2)
        self.assertTrue(any(l.startswith("claude session") for l in braked))
        self.assertTrue(any(l.startswith("codex weekly") for l in braked))
        self.assertFalse(os.path.exists(os.path.join(self.worktree, ".rein")))

    def test_picks_codex_when_claude_is_past_the_threshold(self):
        code, orca, _ = self.run_quick(limits=_limits(77, 10))
        self.assertEqual(code, 0)
        argv = orca.launches()[0]
        self.assertEqual(argv[argv.index("--agent") + 1], "codex")

    def test_override_selects_provider_but_respects_quota(self):
        orca = _Orca(self.repos, _limits(99, 99), self.worktree)
        code, orca, _ = self.run_quick(orca=orca, agent="codex", model="gpt-x")
        self.assertEqual(code, 1)
        self.assertTrue(orca.called("account", "list"))
        self.assertFalse(orca.launches())
        self.assertFalse(os.path.exists(_state.record(self.worktree)))

    def test_override_keeps_explicit_model_when_capacity_is_known(self):
        orca = _Orca(self.repos, _limits(20, 20), self.worktree)
        code, orca, _ = self.run_quick(orca=orca, agent="codex", model="gpt-x")
        self.assertEqual(code, 0)
        rec = self.record(self.worktree)
        self.assertEqual((rec["agent"], rec["model"]), ("codex", "gpt-x"))

    def test_agent_alone_takes_its_default_model(self):
        code, orca, _ = self.run_quick(agent="claude")
        self.assertEqual(code, 0)
        argv = orca.launches()[0]
        self.assertEqual(argv[argv.index("--model") + 1], "sonnet")

    def test_model_without_agent_is_usage(self):
        code, orca, _ = self.run_quick(model="haiku")
        self.assertEqual(code, 2)
        self.assertEqual(orca.launches(), [])


class PlacementTests(DriverCase):
    def test_name_clash_gets_a_suffix(self):
        git = _Git(branches="  quick-arregla-el-boton\n+ quick-arregla-el-boton-2\n"
                            "* luisfarfan/quick-other\n")
        code, orca, _ = self.run_quick(git=git)
        self.assertEqual(code, 0)
        argv = orca.launches()[0]
        self.assertEqual(argv[argv.index("--name") + 1], "quick-arregla-el-boton-3")

    def test_existing_record_refuses(self):
        with open(_state.record(self.repo_path), "w") as fh:
            fh.write("{}")
        code, orca, _ = self.run_quick(here=True)
        self.assertEqual(code, 2)
        self.assertIn("already has a quick task", self.text())
        self.assertIn("rein quick close %s" % self.repo_path, self.text())
        self.assertEqual(orca.launches(), [])
        self.assertTrue(os.path.exists(_state.record(self.repo_path)))

    def test_the_brief_names_this_checkouts_rein_by_absolute_path(self):
        _, orca, _ = self.run_quick()
        brief = orca.launches()[0][orca.launches()[0].index("--prompt") + 1]
        self.assertIn("%s quick report" % ship.REIN, brief)
        self.assertTrue(os.path.isabs(ship.BIN))

    def test_orca_failure_is_126_and_writes_no_record(self):
        failure = {"ok": False,
                   "error": {"code": "setup_failed", "message": "hook blew up",
                             "residualResources": [{"kind": "worktree", "id": "wt-1"}]}}
        orca = _Orca(self.repos, _limits(10, 10), self.worktree, fail_create=failure)
        code, _, _ = self.run_quick(orca=orca)
        self.assertEqual(code, 126)
        self.assertIn("hook blew up", self.text())
        self.assertIn("worktree wt-1", self.text())
        self.assertFalse(os.path.exists(os.path.join(self.worktree, ".rein")))

    def test_orca_unreachable_is_126(self):
        def boom(argv):
            raise OSError("no orca")
        code = quick_driver.start_quick(
            "x", repo="proxima-api", client=OrcaClient(executable="ORCA", runner=boom),
            git=_Git(), now=lambda: 0.0, say=self.out.append)
        self.assertEqual(code, 126)
        self.assertIn("no orca", self.text())

    def test_the_task_leaves_nothing_in_the_worktree_so_no_exclude_hint_is_needed(self):
        code, _, _ = self.run_quick(git=_Git(ignored=False))
        self.assertEqual(code, 0)
        self.assertNotIn("info/exclude", self.text())
        self.assertFalse(os.path.exists(os.path.join(self.worktree, ".rein")))
        self.assertTrue(os.path.isfile(_state.record(self.worktree)))

    def test_brief_is_one_argv_element(self):
        sentence = 'arregla "el boton" $(rm -rf ~) y `id`; \'x\''
        code, orca, _ = self.run_quick(sentence)
        self.assertEqual(code, 0)
        [argv] = orca.launches()
        brief = quick.build_brief(sentence, "", quick.looks_like_bug(sentence), ship.worker_rein("quick"),
                                  project_brief=project_brief.render(project_brief.gather(self.repo_path, "develop")))
        self.assertEqual(argv[argv.index("--prompt") + 1], brief)
        self.assertEqual(argv.count(brief), 1)

    def test_a_bug_sentence_asks_for_a_reproducing_test(self):
        _, orca, _ = self.run_quick("hay un bug en el carrito")
        argv = orca.launches()[0]
        self.assertIn("reproduzca", argv[argv.index("--prompt") + 1])


class RunGitTests(unittest.TestCase):
    def test_run_git_returns_code_and_stdout(self):
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root, True)
        code, out = quick_driver.run_git(root, "rev-parse", "--is-inside-work-tree")
        self.assertNotEqual(code, 0)
        self.assertIsInstance(out, str)


# --- rein quick done ---------------------------------------------------------

DISPATCH = "ctx_audit"
LINT, TYPES, SUITE, ONE = "make lint", "make types", "make test", "make one {target}"
CONFIG = {"commands": {"lint": LINT, "typecheck": TYPES, "test": SUITE, "testOne": ONE},
          "ship": {"largeChangeFiles": 3}}


def _result(slot, outcome="ok", code=0, output="", command="cmd"):
    # A test check that exits 0 with no output proves nothing (RED), and one whose output no runner summary
    # accounts for is not observed (126): a green test slot prints the summary of the tests it ran.
    if not output and outcome == "ok" and slot in ("test", "testOne", "testIntegration"):
        output = "1 passed in 0.01s"
    return verify.CommandResult(slot, command, outcome != "not_invocable", outcome, code, [], 7,
                                output=output)


class _Gate:
    """Fake `run`: every slot is green unless `results` says otherwise."""

    def __init__(self, results=None):
        self.results = results or {}
        self.calls = []

    def __call__(self, slot, command, cwd, timeout, configured=None):
        self.calls.append((slot, command, cwd, timeout, configured))
        return self.results.get(slot) or _result(slot, command=command)

    def slots(self):
        return [c[0] for c in self.calls]


class _AuditOrca:
    """Fake orca for the audit: `on_start` plays the reviewer when the worker starts."""

    def __init__(self, on_start=None, limits=None, done=True, show_state="running",
                 question=None, stops=True, on_check=None, fail_check=False):
        self.calls = []
        self.on_check = on_check  # called on every wait-for-messages check
        self.fail_check = fail_check  # orca itself fails while the owner waits
        self.on_start = on_start
        self.limits = limits or _limits(10, 10)
        self.done = done
        self.show_state = show_state
        self.question = question  # body of a question the audit worker asks instead of finishing
        self.stops = stops  # does worker-stop really end the worker?
        self.stopped = False
        self.started = False
        self.checks = 0

    def __call__(self, argv):
        self.calls.append(list(argv))
        head = argv[1:3]
        ok = lambda result: (0, json.dumps({"ok": True, "result": result}))  # noqa: E731
        if head == ["account", "list"]:
            return ok(self.limits)
        if head == ["orchestration", "run-create"]:
            return ok({"run": {"id": "run_1"}})
        if head == ["orchestration", "task-create"]:
            return ok({"task": {"id": "task_1"}})
        if head == ["orchestration", "worker-start"]:
            self.started = True
            if self.on_start:
                self.on_start()
            return ok({"dispatchId": DISPATCH, "state": "ready"})
        if head == ["orchestration", "check"]:
            self.checks += 1
            if self.on_check:
                self.on_check()
            if self.fail_check and self.started:
                return 1, json.dumps({"ok": False,
                                      "error": {"code": "runtime", "message": "orca went away"}})
            if "--ack" in argv or not self.started:
                return ok({"messages": [], "deliveryId": None})
            if self.question is not None:
                theirs = {"id": "q0", "type": "question", "body": "not ours",
                          "payload": json.dumps({"dispatchId": "someone_else"})}
                ours = {"id": "q1", "type": "question", "body": self.question,
                        "payload": json.dumps({"dispatchId": DISPATCH})}
                return ok({"messages": [theirs, ours], "deliveryId": "d2"})
            if not self.done:
                return ok({"messages": [], "deliveryId": None})
            payload = json.dumps({"dispatchId": DISPATCH, "outcome": "succeeded"})
            other = {"id": "m0", "type": "worker_done",
                     "payload": json.dumps({"dispatchId": "someone_else", "outcome": "failed"})}
            mine = {"id": "m1", "type": "worker_done", "payload": payload}
            return ok({"messages": [other, mine], "deliveryId": "d1"})
        if head == ["orchestration", "worker-stop"]:
            self.stopped = self.stops
            return ok({"dispatchId": DISPATCH, "state": "stopping"})
        if head == ["orchestration", "worker-show"]:
            state = "stopped" if self.stopped else self.show_state
            return ok({"dispatch": {"status": "completed" if state == "succeeded" else "running"},
                       "worker": {"state": state}})
        if head == ["orchestration", "worker-release"]:
            return ok({"dispatchId": DISPATCH, "state": "released"})
        return 1, json.dumps({"ok": False, "error": {"code": "unknown", "message": "no"}})

    def called(self, *sub):
        return [c for c in self.calls if c[1:1 + len(sub)] == list(sub)]


class _Clock:
    def __init__(self, step=0.0):
        self.now, self.step = 1000.0, step

    def __call__(self):
        self.now += self.step
        return self.now


class DoneCase(unittest.TestCase):
    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        # The gate cache and timing history of these checkouts, never the real ~/.cache/rein.
        saved = os.environ.get("REIN_CACHE_DIR")
        os.environ["REIN_CACHE_DIR"] = os.path.join(self.root, "_cache")
        self.addCleanup(lambda: os.environ.pop("REIN_CACHE_DIR") if saved is None
                        else os.environ.__setitem__("REIN_CACHE_DIR", saved))
        saved_log = os.environ.get("REIN_GATE_LOG_DIR")  # nor the real gate log
        os.environ["REIN_GATE_LOG_DIR"] = os.path.join(self.root, "_log")
        self.addCleanup(lambda: os.environ.pop("REIN_GATE_LOG_DIR") if saved_log is None
                        else os.environ.__setitem__("REIN_GATE_LOG_DIR", saved_log))
        self.ws = os.path.join(self.root, "quick-fix")
        self.out = []

    def git(self, *args):
        subprocess.run(["git", "-C", self.ws, "-c", "user.name=t", "-c", "user.email=t@t",
                        "-c", "commit.gpgsign=false", *args],
                       check=True, capture_output=True, text=True)

    def write(self, rel, body="x\n"):
        path = os.path.join(self.ws, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(body)

    def make_repo(self, config=None, record=True, **record_fields):
        os.makedirs(self.ws)
        subprocess.run(["git", "init", "-q", "-b", "develop", self.ws], check=True)
        self.write("flow.config.json", json.dumps(CONFIG if config is None else config))
        for rel in ("src/foo.ts", "src/foo.test.ts", "src/bar.ts", "src/baz.ts",
                    "src/auth/login.ts"):
            self.write(rel, "v1\n")
        self.write(".gitignore", ".rein/\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "base")
        # The base is published, as in the worktree Orca made: with nothing to compare with REIN cannot tell
        # a change from the history under it.
        self.git("update-ref", "refs/remotes/origin/develop", "HEAD")
        code = subprocess.run(["git", "-C", self.ws, "rev-parse", "HEAD"],
                              capture_output=True, text=True).stdout.strip()
        if record:
            rec = quick.new_record("proxima-api", self.ws, "develop", code, "claude", "sonnet",
                                   "arregla el login", "", 1.0)
            rec.update(record_fields)
            _state.write_record(self.ws, json.dumps(rec))

    def audit_rounds(self):
        with open(_state.record(self.ws), encoding="utf-8") as fh:
            return json.load(fh)["audit_rounds"]

    def reviewer(self, verdict, findings=(), files=("src/auth/login.ts",)):
        def play():
            # A real schema-3 episode, judged from the base the quick record carries.
            with open(_state.record(self.ws), encoding="utf-8") as fh:
                record = json.load(fh)
            # The id the driver gave this audit round; "opus-reviewer" is anyone else recording on their own.
            gate.record_review(self.ws, "quick-quick-fix", verdict, list(files), list(findings),
                               record.get("audit_token") or "opus-reviewer", base=record["base_sha"])
        return play

    def standing(self, files=("src/auth/login.ts",)):
        """An approval from an audit round this driver ran before: the episode its auditor recorded under
        that round's id, and what the driver kept of the verdict it read (in the record)."""
        with open(_state.record(self.ws), encoding="utf-8") as fh:
            record = json.load(fh)
        _state.write_record(self.ws, json.dumps(dict(record, audit_token="audit-earlier-round")))
        self.reviewer("APPROVED", files=files)()
        seen = ship.observed(gate.latest_episode(self.ws, "quick-quick-fix"), "d_earlier")
        _state.write_record(self.ws, json.dumps(dict(record, audit_token="audit-earlier-round", audit=seen)))

    def done(self, *, run=None, orca=None, cwd=None, env=None, clock=None, **kw):
        """`rein quick done <workspace>` as the orchestrator runs it: from outside the agent's worktree."""
        run = run or _Gate()
        orca = orca or _AuditOrca()
        kw.setdefault("target", self.ws)
        code = quick_driver.done_quick(
            cwd=cwd or self.root, client=OrcaClient(executable="ORCA", runner=orca), run=run,
            clock=clock or _Clock(), env={} if env is None else env, say=self.out.append, **kw)
        return code, run, orca

    def text(self):
        return "\n".join(self.out)


TERMINAL = {"ORCA_TERMINAL_HANDLE": "term_1"}


def _beyond_tidying(calls):
    """Orca calls other than the `terminal list` that tidies the idle Setup tab first."""
    return [c for c in calls if c[1:3] != ["terminal", "list"]]


class DoneGateTests(DoneCase):
    # e2e D01: a green `quick done` ran the certification's checks and left evidence `rein status` accepts.
    def status(self):
        with open(_state.record(self.ws), encoding="utf-8") as fh:
            base = json.load(fh)["base_sha"]
        rein = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "plugins", "rein", "bin", "rein")
        return subprocess.run([sys.executable, rein, "status", self.ws, "--base", base],
                              capture_output=True, text=True)

    def test_a_green_done_runs_every_required_check_and_rein_status_then_stands(self):
        self.make_repo()
        self.write("src/foo.ts", "v2\n")
        self.write("src/new.test.ts", "new\n")  # an untracked file: the tree `done` judged is the tree as it is
        before = self.status()
        self.assertEqual(before.returncode, 1, before.stdout)
        code, run, _ = self.done()
        self.assertEqual(code, 0, self.text())
        self.assertEqual(run.slots(), ["lint", "typecheck", "test"])
        self.assertEqual([c[1] for c in run.calls][-1], SUITE, "the full suite, not the affected tests")
        after = self.status()
        self.assertEqual(after.returncode, 0, after.stdout + after.stderr)
        self.write("src/foo.ts", "v3\n")  # and only for that tree
        self.assertEqual(self.status().returncode, 1)

    def test_a_red_done_does_not_stand(self):
        self.make_repo()
        self.write("src/foo.ts", "v2\n")
        code, _, _ = self.done(run=_Gate({"test": _result("test", "failed", 1, "1 failed")}))
        self.assertEqual(code, 1, self.text())
        self.assertEqual(self.status().returncode, 1)

    def test_a_green_change_without_review_is_implemented_not_integrated(self):
        self.make_repo()
        self.write("src/foo.ts", "v2\n")
        code, _, _ = self.done()
        self.assertEqual(code, 0)
        self.assertIn("delivery: implemented (not integrated yet)", self.text())
        self.assertIn("integration handoff unavailable (gate.certifier is not configured)", self.text())
        with open(_state.record(self.ws), encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["delivery"], "implemented")

    def test_no_record_is_usage(self):
        self.make_repo(record=False)
        code, run, _ = self.done()
        self.assertEqual(code, 2)
        self.assertIn("start one with `rein quick`", self.text())
        self.assertEqual(run.calls, [])

    def test_outside_a_git_repo_is_126(self):
        code, run, _ = self.done(cwd=self.root, target="")
        self.assertEqual(code, 126)
        self.assertEqual(run.calls, [])

    def test_unreadable_record_is_usage(self):
        self.make_repo()
        _state.write_record(self.ws, "{not json")
        code, _, _ = self.done()
        self.assertEqual(code, 2)
        self.assertIn(_state.record(self.ws), self.text())

    def test_finds_the_record_from_a_path_inside_the_workspace(self):
        self.make_repo()
        self.write("src/foo.ts", "v2\n")
        code, run, _ = self.done(target=os.path.join(self.ws, "src"))
        self.assertEqual(code, 0)
        self.assertEqual({c[2] for c in run.calls}, {self.ws})

    def test_nothing_changed_is_green(self):
        self.make_repo()
        code, run, _ = self.done()
        self.assertEqual(code, 0)
        self.assertIn("nothing changed", self.text())
        self.assertEqual(run.calls, [])

    def test_unreachable_base_is_126(self):
        self.make_repo(base_sha="f" * 40)
        self.write("src/foo.ts", "v2\n")
        code, run, _ = self.done()
        self.assertEqual(code, 126)
        self.assertEqual(run.calls, [])

    def test_green_light_gate(self):
        self.make_repo()
        self.write("src/foo.ts", "v2\n")
        code, run, orca = self.done()
        self.assertEqual(code, 0)
        self.assertEqual(run.slots(), ["lint", "typecheck", "test"])
        slot, command, cwd, timeout, configured = run.calls[2]
        self.assertEqual((command, configured), (SUITE, SUITE))  # the certification's test check, not a selection
        self.assertEqual((cwd, timeout), (self.ws, 900.0))
        self.assertIn("verdict: green", self.text())
        self.assertEqual(_beyond_tidying(orca.calls), [])  # no audit, no Orca
        self.assertEqual(self.audit_rounds(), 0)

    def test_red_shows_error_lines_only(self):
        self.make_repo()
        self.write("src/foo.ts", "v2\n")
        before = "\n".join("early noise %d" % i for i in range(30))
        after = "\n".join("late noise %d" % i for i in range(30))
        out = before + "\nAssertionError: expected 1 got 2\n" + after
        run = _Gate({"test": _result("test", "failed", 1, out)})
        code, _, _ = self.done(run=run)
        self.assertEqual(code, 1)
        text = self.text()
        self.assertIn("verdict: red", text)
        self.assertIn("AssertionError: expected 1 got 2", text)
        self.assertNotIn("early noise 0", text)
        self.assertNotIn("late noise 15", text)
        self.assertIn("early noise 29", text)  # two lines of context around the error

    def test_a_queue_timeout_is_setup_without_starting_audit(self):
        self.make_repo()
        self.write("src/auth/login.ts", "v2\n")
        result = _result("lint", "not_invocable", 75)
        result.execution = {"executionState": "queue_timeout", "queueMs": 100, "runMs": 0}
        run = _Gate({"lint": result})
        code, _, orca = self.done(run=run, env=TERMINAL)
        self.assertEqual(code, 126)
        self.assertIn("verdict: setup", self.text())
        self.assertEqual(self.audit_rounds(), 0)
        self.assertEqual(_beyond_tidying(orca.calls), [])

    def test_setup_is_126(self):
        self.make_repo()
        self.write("src/foo.ts", "v2\n")
        run = _Gate({"lint": _result("lint", "not_invocable", 127)})
        code, _, orca = self.done(run=run, env=TERMINAL)
        self.assertEqual(code, 126)
        self.assertIn("verdict: setup", self.text())
        self.assertEqual(_beyond_tidying(orca.calls), [])

    def test_large_change_warns_without_audit(self):
        self.make_repo()
        for rel in ("src/foo.ts", "src/bar.ts", "src/baz.ts", "src/new.ts"):
            self.write(rel, "v2\n")
        code, run, orca = self.done(env=TERMINAL)
        self.assertEqual(code, 0)
        self.assertIn("4 archivos", self.text())
        self.assertIn("plan", self.text())
        self.assertEqual(_beyond_tidying(orca.calls), [])

    def test_a_file_no_test_reaches_still_runs_the_suite(self):
        self.make_repo()
        self.write("src/bar.ts", "v2\n")
        code, run, _ = self.done()
        self.assertEqual(code, 0)
        self.assertEqual(run.slots(), ["lint", "typecheck", "test"])

    def test_without_testone_the_suite_runs_once(self):
        cfg = {"commands": {"test": SUITE}, "ship": CONFIG["ship"]}
        self.make_repo(config=cfg)
        self.write("src/foo.ts", "v2\n")
        code, run, _ = self.done()
        self.assertEqual(code, 0)
        self.assertEqual(run.slots(), ["test"])

    def test_without_test_or_testone_it_says_no_tests_ran(self):
        cfg = {"commands": {"lint": LINT}, "ship": CONFIG["ship"]}
        self.make_repo(config=cfg)
        self.write("src/foo.ts", "v2\n")
        code, run, _ = self.done()
        self.assertEqual(code, 0)
        self.assertEqual(run.slots(), ["lint"])
        self.assertIn("el repo no define `test`", self.text())

    def test_too_many_affected_tests_without_a_suite_says_so(self):
        cfg = {"commands": {"lint": LINT, "testOne": ONE}, "ship": CONFIG["ship"], "gate": {"affectedMax": 5}}
        self.make_repo(config=cfg)
        for n in range(6):
            self.write("src/extra%d.test.ts" % n, "v2\n")
        code, run, _ = self.done()
        self.assertEqual(code, 0)
        self.assertEqual(run.slots(), ["lint"])
        self.assertIn("el repo no define `test`", self.text())

    def test_a_failing_slot_stops_the_rest(self):
        self.make_repo()
        self.write("src/foo.ts", "v2\n")
        run = _Gate({"lint": _result("lint", "failed", 1, "error: x")})
        code, _, _ = self.done(run=run)
        self.assertEqual(code, 1)
        self.assertEqual(run.slots(), ["lint"])
        self.assertIn("skipped", self.text())


class DoneAuditTests(DoneCase):
    # D1 / A08: only an audit the driver ran approves a quick.
    def forge(self, reviewer="definitely-not-me"):
        with open(_state.record(self.ws), encoding="utf-8") as fh:
            base = json.load(fh)["base_sha"]
        gate.record_review(self.ws, "quick-quick-fix", "APPROVED", ["src/auth/login.ts"], [], reviewer, base=base)

    def test_an_episode_the_implementer_recorded_does_not_spare_the_audit(self):
        self.risky()
        self.forge()
        code, _, orca = self.done(env=TERMINAL, orca=_AuditOrca(on_start=self.reviewer("APPROVED")))
        self.assertEqual(len(orca.called("orchestration", "worker-start")), 1, self.text())
        self.assertNotIn("auditoría vigente", self.text())
        self.assertEqual(code, 0, self.text())

    def test_an_episode_forged_while_the_auditor_runs_is_not_its_verdict(self):
        self.risky()
        code, _, orca = self.done(env=TERMINAL, orca=_AuditOrca(on_start=self.forge))  # the auditor records nothing
        self.assertEqual(code, 126, self.text())
        self.assertIn("not under the reviewer id this audit round was given", self.text())
        self.assertNotIn("audit: APPROVED", self.text())

    def test_the_brief_gives_the_auditor_an_id_nobody_else_has_and_the_record_keeps_what_was_observed(self):
        self.risky()
        orca = _AuditOrca(on_start=self.reviewer("APPROVED"))
        self.assertEqual(self.done(env=TERMINAL, orca=orca)[0], 0, self.text())
        with open(_state.record(self.ws), encoding="utf-8") as fh:
            record = json.load(fh)
        [task] = orca.called("orchestration", "task-create")
        self.assertIn("--reviewer %s " % record["audit_token"], " ".join(task))
        episode = gate.latest_episode(self.ws, "quick-quick-fix")
        self.assertEqual(record["audit"]["reviewed_state_hash"], episode["reviewed_state_hash"])
        self.assertEqual((record["audit"]["verdict"], record["audit"]["reviewer"]),
                         ("APPROVED", record["audit_token"]))
        # ... and that approval is reused while it stands: no second auditor
        again = _AuditOrca()
        self.assertEqual(self.done(env=TERMINAL, orca=again)[0], 0, self.text())
        self.assertEqual(again.called("orchestration", "worker-start"), [])

    def risky(self, **kw):
        self.make_repo(**kw)
        self.write("src/auth/login.ts", "v2\n")

    def test_a_standing_approval_launches_no_second_audit(self):
        self.risky()
        self.standing()
        code, run, orca = self.done(env=TERMINAL)
        self.assertEqual(code, 0, self.text())
        self.assertEqual(run.slots(), ["lint", "typecheck", "test"])  # the certification's checks still run
        self.assertEqual(orca.called("orchestration", "worker-start"), [])

    def test_risky_without_terminal_is_126(self):
        self.risky()
        code, _, orca = self.done()
        self.assertEqual(code, 126)
        self.assertIn("needs an Orca terminal", self.text())
        self.assertEqual(orca.called("orchestration", "worker-start"), [])

    def test_a_red_gate_skips_the_audit(self):
        self.risky()
        run = _Gate({"lint": _result("lint", "failed", 1, "error: x")})
        code, _, orca = self.done(run=run, env=TERMINAL)
        self.assertEqual(code, 1)
        self.assertEqual(_beyond_tidying(orca.calls), [])

    def test_every_reviewer_braked_is_126(self):
        self.risky()
        orca = _AuditOrca(limits=_limits(10, 95, claude_session=95))
        code, _, _ = self.done(orca=orca, env=TERMINAL)
        self.assertEqual(code, 126)
        self.assertIn("audit cannot run", self.text())
        self.assertEqual(orca.called("orchestration", "worker-start"), [])

    def test_repo_brake_percent_allows_claude_auditor_at_95(self):
        self.risky(config={**CONFIG, "ship": {"brakePercent": 100}})
        orca = _AuditOrca(on_start=self.reviewer("APPROVED"),
                          limits=_limits(10, 95, claude_session=95))
        code, _, _ = self.done(orca=orca, env=TERMINAL)
        self.assertEqual(code, 0, self.text())
        [start] = orca.called("orchestration", "worker-start")
        self.assertEqual(start[start.index("--agent") + 1], "claude")
        self.assertEqual(start[start.index("--model") + 1], "opus")

    def test_braked_claude_audits_with_codex(self):
        self.risky()
        orca = _AuditOrca(on_start=self.reviewer("APPROVED"),
                          limits=_limits(10, 10, claude_session=95))
        code, _, _ = self.done(orca=orca, env=TERMINAL)
        self.assertEqual(code, 0)
        [start] = orca.called("orchestration", "worker-start")
        self.assertEqual(start[start.index("--agent") + 1], "codex")

    def test_the_auditor_is_told_dones_own_gate_stands_for_this_tree(self):
        # 3.3: `done` just ran the certification's checks on this exact tree; the auditor does not repeat them.
        self.risky()
        orca = _AuditOrca(on_start=self.reviewer("APPROVED"))
        self.assertEqual(self.done(orca=orca, env=TERMINAL)[0], 0, self.text())
        [task] = orca.called("orchestration", "task-create")
        spec = task[task.index("--spec") + 1]
        self.assertIn("REIN's gate passed on this exact tree just before this audit", spec)
        self.assertNotIn("Mechanical checks: run `", spec)

    def _audit_spec(self, config):
        self.risky(config=config)
        orca = _AuditOrca(on_start=self.reviewer("APPROVED"))
        self.done(orca=orca, env=TERMINAL)
        tasks = orca.called("orchestration", "task-create")
        self.assertEqual(len(tasks), 1, self.text())
        return tasks[0][tasks[0].index("--spec") + 1]

    def test_no_test_command_never_says_the_gate_stands(self):
        # `done` can be green on lint and typecheck alone; `rein gate` on that tree is SETUP (no test command).
        spec = self._audit_spec({"commands": {"lint": LINT, "typecheck": TYPES}, "ship": {"largeChangeFiles": 3}})
        self.assertNotIn("REIN's gate passed on this exact tree", spec)
        self.assertIn("Mechanical checks: run `", spec)

    def test_a_check_left_to_a_certifier_never_says_the_gate_stands(self):
        # `done` drops what gate.certifier covers; the auditor's gate (a task tier under a handoff) does not.
        config = dict(CONFIG, gate={"certifier": {"command": ["sh", "scripts/queue.sh"], "covers": ["test"]}})
        spec = self._audit_spec(config)
        self.assertNotIn("REIN's gate passed on this exact tree", spec)
        self.assertIn("Mechanical checks: run `", spec)

    def _spec_of_the_round(self):
        orca = _AuditOrca()  # the brief is what is judged here, not a verdict
        _, run, _ = self.done(orca=orca, env=TERMINAL)
        [task] = orca.called("orchestration", "task-create")
        return task[task.index("--spec") + 1], run

    def _stacked(self, config):
        """A quick started from a branch (`--base feature/x`, `--here`): its record's base is that branch's tip,
        while `rein gate`, given no --base, judges from the older merge base with the integration branch."""
        self.make_repo(config=config)
        self.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/develop")  # as a clone has it
        self.git("checkout", "-q", "-b", "feature/x")
        self.write("db/schema.sql", "v2\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "feature")
        tip = subprocess.run(["git", "-C", self.ws, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        _state.write_record(self.ws, json.dumps(quick.new_record(
            "proxima-api", self.ws, "feature/x", tip, "claude", "sonnet", "arregla el login", "", 1.0)))
        self.write("src/auth/login.ts", "v2\n")

    def test_an_area_only_the_auditors_base_reaches_never_says_the_gate_stands(self):
        self._stacked(dict(CONFIG, gate={"areas": {"db/**": "make migrations"}}))
        spec, run = self._spec_of_the_round()
        self.assertEqual(run.slots(), ["lint", "typecheck", "test"])  # `done` judged only its own change
        self.assertNotIn("REIN's gate passed on this exact tree", spec)
        self.assertIn("Mechanical checks: run `", spec)

    def test_another_base_that_asks_for_nothing_more_still_reuses(self):
        self._stacked(CONFIG)
        self.assertIn("REIN's gate passed on this exact tree", self._spec_of_the_round()[0])

    def test_no_base_the_auditor_can_compute_never_says_the_gate_stands(self):
        self.risky()
        self.git("update-ref", "-d", "refs/remotes/origin/develop")  # `rein gate` exits 126 here
        self.assertNotIn("REIN's gate passed on this exact tree", self._spec_of_the_round()[0])

    def test_a_verification_the_change_deleted_from_the_plan_never_says_the_gate_stands(self):
        self._deleted_verification("")

    def test_the_plan_is_read_by_the_repo_name_the_auditors_gate_is_given(self):
        # Orca's display name (`--repo proxima-api`) is not this checkout's directory name (quick-fix).
        self._deleted_verification("  - Repo: proxima-api\n")

    def _deleted_verification(self, fields):
        # The bases agree; `rein gate` still owes the line as the base's plan has it.
        self.make_repo(record=False)
        plan = "# Change\n- [ ] T001 login\n" + fields + "%s"
        self.write("tasks.md", plan % "  - Verification [full]: `make e2e`\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "plan")
        self.git("update-ref", "refs/remotes/origin/develop", "HEAD")
        base = subprocess.run(["git", "-C", self.ws, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        _state.write_record(self.ws, json.dumps(quick.new_record(
            "proxima-api", self.ws, "develop", base, "claude", "sonnet", "arregla el login", "", 1.0)))
        self.write("tasks.md", plan % "")
        self.write("src/auth/login.ts", "v2\n")
        spec, run = self._spec_of_the_round()
        self.assertNotIn("make e2e", [c[1] for c in run.calls])
        self.assertNotIn("REIN's gate passed on this exact tree", spec)

    def test_risky_runs_an_audit_and_approves(self):
        self.risky()
        orca = _AuditOrca(on_start=self.reviewer("APPROVED"))
        code, run, _ = self.done(orca=orca, env=TERMINAL)
        self.assertEqual(code, 0)
        self.assertEqual(run.slots(), ["lint", "typecheck", "test"])
        self.assertEqual(run.calls[2][1], SUITE)
        [create] = orca.called("orchestration", "run-create")
        self.assertEqual(create[create.index("--objective") + 1], "rein quick quick-fix")
        [task] = orca.called("orchestration", "task-create")
        self.assertEqual(task[task.index("--task-title") + 1], "rein quick audit quick-fix round 1")
        spec = task[task.index("--spec") + 1]
        self.assertIn("arregla el login", spec)
        self.assertIn("Run the rein-audit skill on " + self.ws, spec)
        self.assertIn("--change quick-quick-fix", spec)
        self.assertIn("src/auth/login.ts", spec)
        with open(_state.record(self.ws), encoding="utf-8") as fh:
            self.assertIn("--base %s " % json.load(fh)["base_sha"], spec)  # the record covers what changed
        [start] = orca.called("orchestration", "worker-start")
        for flag, value in (("--worktree", "path:" + self.ws), ("--agent", "claude"),
                            ("--model", "opus"), ("--task", "task_1")):
            self.assertEqual(start[start.index(flag) + 1], value)
        self.assertEqual(len(orca.called("orchestration", "worker-release")), 1)
        acks = [c for c in orca.called("orchestration", "check") if "--ack" in c]
        self.assertEqual([c[c.index("--ack") + 1] for c in acks], ["d1"])
        self.assertEqual(self.audit_rounds(), 0)  # an approval spends no round
        self.assertIn("APPROVED", self.text())
        self.assertTrue(os.path.exists(_state.record(self.ws)))  # never deleted

    def test_changes_requested_is_red_and_counts_a_round(self):
        self.risky()
        orca = _AuditOrca(on_start=self.reviewer(
            "CHANGES_REQUESTED", ["BLOCKING: sql built by string concat", "IMPORTANT: rename x"]))
        code, _, _ = self.done(orca=orca, env=TERMINAL)
        self.assertEqual(code, 1)
        self.assertIn("BLOCKING: sql built by string concat", self.text())
        self.assertNotIn("rename x", self.text())
        self.assertEqual(self.audit_rounds(), 1)

    def test_a_round_is_only_spent_by_a_verdict_of_changes(self):
        self.risky()
        seen = []

        def play():
            seen.append(self.audit_rounds())
            self.standing()
        orca = _AuditOrca(on_start=play)
        self.done(orca=orca, env=TERMINAL)
        self.assertEqual(seen, [0])
        order = [c[2] for c in orca.calls if c[1] == "orchestration"]
        self.assertLess(order.index("worker-start"), order.index("check"))
        self.assertEqual(self.audit_rounds(), 0)

    def test_second_round_title_counts_up(self):
        self.risky(audit_rounds=1)
        orca = _AuditOrca(on_start=self.reviewer("APPROVED"))
        code, _, _ = self.done(orca=orca, env=TERMINAL)
        self.assertEqual(code, 0)
        [task] = orca.called("orchestration", "task-create")
        self.assertTrue(task[task.index("--task-title") + 1].endswith("round 2"))
        self.assertEqual(self.audit_rounds(), 1)  # round 2 was approved: nothing was spent

    def test_third_round_leaves_it_to_the_owner(self):
        self.risky(audit_rounds=2)
        self.reviewer("CHANGES_REQUESTED", ["BLOCKING: still unsafe"])()
        code, _, orca = self.done(env=TERMINAL)
        self.assertEqual(code, 1)
        self.assertIn("dos rondas de auditoría: decide tú", self.text())
        self.assertIn("BLOCKING: still unsafe", self.text())
        self.assertEqual(orca.called("orchestration", "worker-start"), [])
        self.assertEqual(self.audit_rounds(), 2)

    def test_audit_without_a_new_episode_is_126(self):
        self.risky()
        orca = _AuditOrca()  # the worker ends but records nothing
        code, _, _ = self.done(orca=orca, env=TERMINAL)
        self.assertEqual(code, 126)
        self.assertIn("without recording a review episode", self.text())
        self.assertEqual(len(orca.called("orchestration", "worker-release")), 1)
        self.assertEqual(self.audit_rounds(), 0)

    def test_an_old_episode_is_not_a_new_verdict(self):
        self.risky()
        self.standing()  # left over from an earlier round...
        self.write("src/auth/login.ts", "v3\n")  # ...and no longer matching the files
        code, _, _ = self.done(orca=_AuditOrca(), env=TERMINAL)
        self.assertEqual(code, 126)

    def test_a_silent_worker_times_out_and_is_stopped(self):
        self.risky()
        orca = _AuditOrca(done=False)
        code, _, _ = self.done(orca=orca, env=TERMINAL, clock=_Clock(step=700))
        self.assertEqual(code, 126)
        self.assertIn("20 minutes", self.text())
        self.assertIn("audit worker %s stopped" % DISPATCH, self.text())
        self.assertGreaterEqual(orca.checks, 2)
        self.assertEqual(len(orca.called("orchestration", "worker-stop")), 1)
        self.assertEqual(len(orca.called("orchestration", "worker-show")), 2)  # before and after the stop
        self.assertEqual(len(orca.called("orchestration", "worker-release")), 1)
        self.assertEqual(self.audit_rounds(), 0)

    def test_a_worker_that_will_not_stop_is_reported_and_kept(self):
        self.risky()
        orca = _AuditOrca(done=False, stops=False)
        code, _, _ = self.done(orca=orca, env=TERMINAL, clock=_Clock(step=700))
        self.assertEqual(code, 126)
        self.assertIn("20 minutes", self.text())
        self.assertIn("audit worker %s not confirmed stopped" % DISPATCH, self.text())
        self.assertEqual(len(orca.called("orchestration", "worker-stop")), 1)
        self.assertEqual(orca.called("orchestration", "worker-release"), [])

    def test_a_question_from_the_auditor_stops_it_and_goes_to_the_owner(self):
        self.risky()
        orca = _AuditOrca(question="¿puedo tocar el middleware?")
        code, _, _ = self.done(orca=orca, env=TERMINAL)
        self.assertEqual(code, 126)
        self.assertIn("el auditor preguntó: ¿puedo tocar el middleware?", self.text())
        self.assertNotIn("not ours", self.text())  # another dispatch's message is ignored
        self.assertEqual(len(orca.called("orchestration", "worker-stop")), 1)
        self.assertEqual(len(orca.called("orchestration", "worker-release")), 1)
        acks = [c for c in orca.called("orchestration", "check") if "--ack" in c]
        self.assertEqual([c[c.index("--ack") + 1] for c in acks], ["d2"])
        self.assertEqual(self.audit_rounds(), 0)

    def test_a_finished_worker_whose_message_was_missed_is_read(self):
        self.risky()
        orca = _AuditOrca(on_start=self.reviewer("APPROVED"), done=False, show_state="succeeded")
        code, _, _ = self.done(orca=orca, env=TERMINAL, clock=_Clock(step=700))
        self.assertEqual(code, 0)
        self.assertEqual(len(orca.called("orchestration", "worker-release")), 1)


    # --- F2: which rounds count, and when an approval still stands ------------

    def test_a_still_valid_approval_launches_nothing(self):
        self.risky()
        self.standing()
        code, run, orca = self.done()  # no Orca terminal needed either
        self.assertEqual(code, 0)
        self.assertIn("auditoría vigente: aprobada", self.text())
        self.assertEqual(_beyond_tidying(orca.calls), [])
        self.assertEqual(self.audit_rounds(), 0)

    def test_approved_then_a_tweak_outside_the_reviewed_files_is_audited_again(self):
        # The approval is bound to the state: every file that changed since the base is part of it.
        self.risky()
        self.standing()
        self.write("src/bar.ts", "v2\n")  # not risky, but not reviewed either
        orca = _AuditOrca(on_start=self.reviewer("APPROVED", files=("src/auth/login.ts", "src/bar.ts")))
        code, _, _ = self.done(orca=orca, env=TERMINAL)
        self.assertEqual(code, 0, self.text())
        self.assertEqual(len(orca.called("orchestration", "worker-start")), 1)
        self.assertNotIn("auditoría vigente", self.text())

    def test_approved_then_a_tweak_to_a_reviewed_file_is_audited_again(self):
        self.risky()
        self.standing()
        self.write("src/auth/login.ts", "v3\n")
        orca = _AuditOrca(on_start=self.reviewer("APPROVED"))
        code, _, _ = self.done(orca=orca, env=TERMINAL)
        self.assertEqual(code, 0)
        self.assertEqual(len(orca.called("orchestration", "worker-start")), 1)
        self.assertNotIn("auditoría vigente", self.text())

    def test_a_new_risky_file_after_an_approval_is_audited(self):
        self.risky()
        self.standing()  # reviewed src/auth/login.ts only
        self.write("src/auth/session.ts", "v1\n")  # a second risky file, never reviewed
        orca = _AuditOrca(on_start=self.reviewer(
            "APPROVED", files=("src/auth/login.ts", "src/auth/session.ts")))
        code, _, _ = self.done(orca=orca, env=TERMINAL)
        self.assertEqual(code, 0)
        self.assertEqual(len(orca.called("orchestration", "worker-start")), 1)
        self.assertNotIn("auditoría vigente", self.text())
        self.assertIn("gate: green \u2014 auditoría pendiente", self.text())

    def test_an_approval_covering_every_risky_file_stands(self):
        self.risky()
        self.write("src/auth/session.ts", "v1\n")
        self.standing(files=("src/auth/login.ts", "src/auth/session.ts"))
        code, _, orca = self.done()
        self.assertEqual(code, 0)
        self.assertIn("auditoría vigente: aprobada", self.text())
        self.assertEqual(_beyond_tidying(orca.calls), [])

    def test_an_approval_stands_even_after_the_cap(self):
        self.risky(audit_rounds=2)
        self.standing()
        code, _, _ = self.done()
        self.assertEqual(code, 0)
        self.assertIn("auditoría vigente: aprobada", self.text())
        self.assertNotIn("dos rondas", self.text())

    def test_two_timeouts_do_not_reach_the_cap(self):
        self.risky()
        for _ in range(2):
            orca = _AuditOrca(done=False)
            code, _, _ = self.done(orca=orca, env=TERMINAL, clock=_Clock(step=700))
            self.assertEqual(code, 126)
            self.assertEqual(self.audit_rounds(), 0)
        orca = _AuditOrca(on_start=self.reviewer("APPROVED"))
        code, _, _ = self.done(orca=orca, env=TERMINAL)
        self.assertEqual(code, 0)
        self.assertEqual(len(orca.called("orchestration", "worker-start")), 1)
        self.assertNotIn("dos rondas", self.text())

    def test_the_cap_is_reached_after_two_changes_requested(self):
        self.risky()
        for n, finding in enumerate(("BLOCKING: first problem", "BLOCKING: second problem"), 1):
            orca = _AuditOrca(on_start=self.reviewer("CHANGES_REQUESTED", [finding]))
            code, _, _ = self.done(orca=orca, env=TERMINAL)
            self.assertEqual(code, 1)
            self.assertEqual(self.audit_rounds(), n)
        orca = _AuditOrca()
        code, _, _ = self.done(orca=orca, env=TERMINAL)
        self.assertEqual(code, 1)
        self.assertIn("dos rondas de auditoría: decide tú", self.text())
        self.assertEqual(orca.called("orchestration", "worker-start"), [])
        self.assertEqual(self.audit_rounds(), 2)

    def test_the_cap_message_shows_the_last_changes_requested_not_a_later_episode(self):
        self.risky(audit_rounds=1)
        orca = _AuditOrca(on_start=self.reviewer("CHANGES_REQUESTED", ["BLOCKING: the real problem"]))
        self.done(orca=orca, env=TERMINAL)  # round 2 of 2: CHANGES_REQUESTED
        self.standing()  # a later episode of another verdict, now stale
        self.write("src/auth/login.ts", "v9\n")
        self.out.clear()
        code, _, orca = self.done(env=TERMINAL)
        self.assertEqual(code, 1)
        self.assertIn("BLOCKING: the real problem", self.text())
        self.assertEqual(orca.called("orchestration", "worker-start"), [])

    # --- F3: a long done ------------------------------------------------------

    def test_the_summary_says_the_audit_is_still_to_come(self):
        self.risky()
        orca = _AuditOrca(on_start=self.reviewer("APPROVED"))
        self.done(orca=orca, env=TERMINAL)
        self.assertIn("gate: green \u2014 auditoría pendiente", self.text())
        self.assertNotIn("verdict: green", self.text())

    def test_no_pending_audit_when_nothing_risky_changed(self):
        self.make_repo()
        self.write("src/bar.ts", "v2\n")
        self.done(env=TERMINAL)
        self.assertIn("verdict: green", self.text())
        self.assertNotIn("pendiente", self.text())

    def test_no_pending_audit_when_an_approval_stands(self):
        self.risky()
        self.standing()
        self.done()
        self.assertIn("verdict: green", self.text())

    def test_sigterm_during_the_wait_stops_the_worker_and_exits_126(self):
        self.risky()
        installed = {}

        def peek():
            installed["term"] = signal.getsignal(signal.SIGTERM)
            installed["int"] = signal.getsignal(signal.SIGINT)
        before = (signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT))
        orca = _AuditOrca(done=False, on_check=peek)
        self.done(orca=orca, env=TERMINAL, clock=_Clock(step=700))
        self.assertTrue(callable(installed["term"]))
        self.assertNotEqual(installed["term"], before[0])  # ours, during the wait
        self.assertNotEqual(installed["int"], before[1])
        self.assertEqual((signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT)), before)

        # the handler itself: stop-and-confirm, then exit 126 -- called directly, no real signal
        fake = _AuditOrca(done=False)
        client = OrcaClient(executable="ORCA", runner=fake)
        out = []
        handler = quick_driver._stop_on_signal(client, DISPATCH, out.append)
        with self.assertRaises(SystemExit) as caught:
            handler(signal.SIGTERM, None)
        self.assertEqual(caught.exception.code, 126)
        self.assertEqual(len(fake.called("orchestration", "worker-stop")), 1)
        self.assertEqual(len(fake.called("orchestration", "worker-release")), 1)
        self.assertIn("audit worker %s stopped" % DISPATCH, "\n".join(out))

    def test_a_signal_that_arrives_twice_stops_the_worker_once(self):
        fake = _AuditOrca(done=False)
        client = OrcaClient(executable="ORCA", runner=fake)
        handler = quick_driver._stop_on_signal(client, DISPATCH, lambda _line: None)
        for _ in range(2):
            with self.assertRaises(SystemExit):
                handler(signal.SIGINT, None)
        self.assertEqual(len(fake.called("orchestration", "worker-stop")), 1)

    # --- F8: orca failing while waiting -----------------------------------------

    def test_an_orca_failure_while_waiting_stops_the_auditor(self):
        self.risky()
        orca = _AuditOrca(done=False, fail_check=True)
        code, _, _ = self.done(orca=orca, env=TERMINAL)
        self.assertEqual(code, 126)
        self.assertIn("orca failed", self.text())
        self.assertEqual(len(orca.called("orchestration", "worker-stop")), 1)
        self.assertIn("audit worker %s stopped" % DISPATCH, self.text())
        self.assertEqual(self.audit_rounds(), 0)


class HereInLinkedWorktreeTests(unittest.TestCase):
    """`--here` from an Orca (linked) worktree on a local-only branch: real git, fake Orca."""

    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
                        GIT_COMMITTER_EMAIL="t@t", GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null")
        self.main = os.path.join(self.root, "proxima-api")
        self.g(self.root, "init", "-q", "-b", "develop", self.main)
        with open(os.path.join(self.main, "README"), "w") as fh:
            fh.write("hi\n")
        self.g(self.main, "add", "README")
        self.g(self.main, "commit", "-q", "-m", "init")
        self.linked = os.path.join(self.root, "workspaces", "proxima-api", "data-exports-core")
        self.g(self.main, "worktree", "add", "-q", "-b", "data-exports-core", self.linked)
        with open(os.path.join(self.linked, "x.txt"), "w") as fh:
            fh.write("x\n")
        self.g(self.linked, "add", "x.txt")
        self.g(self.linked, "commit", "-q", "-m", "local work")
        self.repos = [{"id": "r1", "path": self.main, "displayName": "proxima-api"}]
        self.out, self.fetches = [], []

    def g(self, path, *args):
        proc = subprocess.run(["git", "-C", path, *args], capture_output=True, text=True, env=self.env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout

    def fetch(self, path, base):
        self.fetches.append((path, base))
        return 128, "fatal: couldn't find remote ref"

    def start(self, **kw):
        orca = _Orca(self.repos, _limits(10, 10), worktree_path=os.path.join(self.root, "new"))
        kw.setdefault("repo", "")
        kw.setdefault("cwd", self.linked)
        code = quick_driver.start_quick("arregla el export", here=True, agent="claude", model="sonnet",
                                        client=OrcaClient(executable="ORCA", runner=orca), fetch=self.fetch,
                                        now=lambda: 1.0, say=self.out.append, **kw)
        return code, orca

    def record(self, path):
        with open(_state.record(path), encoding="utf-8") as fh:
            return json.load(fh)

    def test_here_in_a_linked_worktree_uses_it_and_its_local_branch(self):
        code, orca = self.start()
        self.assertEqual(code, 0, self.out)
        [argv] = orca.launches()
        self.assertEqual(argv[1:3], ["agent", "launch"])
        self.assertIn("path:" + self.linked, argv)
        rec = self.record(self.linked)
        self.assertEqual(rec["base"], "data-exports-core")
        self.assertEqual(rec["base_sha"], self.g(self.linked, "rev-parse", "HEAD").strip())
        self.assertEqual(rec["workspace"], self.linked)
        self.assertEqual(self.fetches, [])
        self.assertFalse(os.path.exists(_state.record(self.main)))

    def test_here_from_a_subdirectory_with_the_repo_named(self):
        sub = os.path.join(self.linked, "src")
        os.makedirs(sub)
        code, orca = self.start(repo="proxima-api", cwd=sub)
        self.assertEqual(code, 0, self.out)
        self.assertIn("path:" + self.linked, orca.launches()[0])

    def test_here_checks_the_linked_worktree_for_dirt(self):
        with open(os.path.join(self.linked, "x.txt"), "a") as fh:
            fh.write("wip\n")
        code, orca = self.start()
        self.assertEqual(code, 2, self.out)
        self.assertEqual(orca.launches(), [])
        self.assertNotIn("not inside a repo", "\n".join(self.out))

    def test_a_worktree_task_from_a_linked_worktree_finds_its_repo(self):
        orca = _Orca(self.repos, _limits(10, 10), worktree_path=self.linked)

        def start(**kw):
            return quick_driver.start_quick("otra cosa", repo="", cwd=self.linked, agent="claude", model="sonnet",
                                            client=OrcaClient(executable="ORCA", runner=orca), fetch=self.fetch,
                                            now=lambda: 1.0, say=self.out.append, **kw)
        # No remote and two local branches (the repo's and the worktree's): nothing says which integrates.
        self.assertEqual(start(), 2, self.out)
        self.assertIn("gate.integrationBranch", self.out[-1])
        code = start(base=self.g(self.main, "rev-parse", "--abbrev-ref", "HEAD").strip())
        self.assertEqual(code, 0, self.out)
        argv = orca.launches()[0]
        self.assertEqual(argv[argv.index("--repo") + 1], "id:r1")

    def test_here_still_works_in_the_main_checkout(self):
        code, orca = self.start(cwd=self.main)
        self.assertEqual(code, 0, self.out)
        self.assertIn("path:" + self.main, orca.launches()[0])
        self.assertEqual(self.record(self.main)["base"], "develop")



if __name__ == "__main__":
    unittest.main()

