"""`rein self check|update|rollback` and `rein doctor`: the binary's own lifecycle.

Nothing here reaches the network or a package manager: PyPI is a mocked `urlopen`, the manager a
recorded `run`, and every install layout a directory tree in a temp dir.
"""

from __future__ import annotations

import _state  # noqa: F401  (isolates the drivers' state home)
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN = os.path.join(REPO, "plugins", "rein")
BIN = os.path.join(PLUGIN, "bin", "rein")
sys.path.insert(0, os.path.join(PLUGIN, "lib"))

import lifecycle  # noqa: E402
from version import VERSION  # noqa: E402

try:
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None


def _bump(version: str) -> str:
    parts = [int(p) for p in version.split(".")[:3]]
    return "%d.%d.%d" % (parts[0], parts[1] + 1, 0)


class Tmp(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = os.path.realpath(self._tmp.name)
        self.home = os.path.join(self.tmp, "home")
        self.state = os.path.join(self.tmp, "state")
        os.makedirs(self.home)
        self.env = {"HOME": self.home, "REIN_STATE_DIR": self.state}

    def tree(self, *parts) -> str:
        """A fake installed `rein_kit` (the plugin root) at `<tmp>/<parts>`."""
        path = os.path.join(self.tmp, *parts)
        os.makedirs(os.path.join(path, "bin"), exist_ok=True)
        return path

    def uv_root(self) -> str:
        self.env["UV_TOOL_DIR"] = os.path.join(self.tmp, "uvtools")
        return self.tree("uvtools", "rein-agentic-kit", "lib", "python3.12", "site-packages", "rein_kit")


class TestInstallMethodDetection(Tmp):
    def test_uv_tool_dir_from_the_environment(self):
        found = lifecycle.detect(self.uv_root(), env=self.env, home=self.home)
        self.assertEqual(found["method"], "uv")
        self.assertEqual(found["root"], os.path.join(self.tmp, "uvtools", "rein-agentic-kit"))

    def test_uv_default_tool_dir(self):
        root = os.path.join(self.home, ".local", "share", "uv", "tools", "rein-agentic-kit", "lib", "rein_kit")
        os.makedirs(root)
        self.assertEqual(lifecycle.detect(root, env=self.env, home=self.home)["method"], "uv")

    def test_pipx_default_and_pipx_home(self):
        default = os.path.join(self.home, ".local", "pipx", "venvs", "rein-agentic-kit", "lib", "rein_kit")
        os.makedirs(default)
        self.assertEqual(lifecycle.detect(default, env=self.env, home=self.home)["method"], "pipx")
        self.env["PIPX_HOME"] = os.path.join(self.tmp, "px")
        custom = self.tree("px", "venvs", "rein-agentic-kit", "lib", "rein_kit")
        self.assertEqual(lifecycle.detect(custom, env=self.env, home=self.home)["method"], "pipx")

    def test_homebrew_cellar(self):
        self.env["HOMEBREW_CELLAR"] = os.path.join(self.tmp, "Cellar")
        root = self.tree("Cellar", "rein", "3.1.0", "libexec", "lib", "python3.13", "site-packages", "rein_kit")
        found = lifecycle.detect(root, env=self.env, home=self.home)
        self.assertEqual(found["method"], "homebrew")
        self.assertEqual(found["root"], os.path.join(self.tmp, "Cellar", "rein", "3.1.0"))

    def test_a_cellar_path_without_the_env_is_still_homebrew(self):
        root = self.tree("brew", "Cellar", "rein", "3.1.0", "libexec", "rein_kit")
        self.assertEqual(lifecycle.detect(root, env=self.env, home=self.home)["method"], "homebrew")

    def test_the_claude_plugin_copy(self):
        root = os.path.join(self.home, ".claude", "plugins", "cache", "rein-agentic-kit", "rein", "3.1.0")
        os.makedirs(root)
        self.assertEqual(lifecycle.detect(root, env=self.env, home=self.home)["method"], "plugin")

    def test_this_checkout_is_editable(self):
        found = lifecycle.detect(PLUGIN, env=self.env, home=self.home)
        self.assertEqual(found["method"], "editable")
        self.assertEqual(found["root"], os.path.realpath(REPO))

    def test_anything_else_is_unknown(self):
        self.assertEqual(lifecycle.detect(self.tree("venv", "lib", "rein_kit"), env=self.env,
                                          home=self.home)["method"], "unknown")

    def test_the_symlinked_path_is_resolved(self):
        real = self.uv_root()
        link = os.path.join(self.tmp, "link")
        os.symlink(real, link)
        self.assertEqual(lifecycle.detect(link, env=self.env, home=self.home)["method"], "uv")

    def test_manager_commands(self):
        self.assertEqual(lifecycle.update_command("uv"), ["uv", "tool", "upgrade", "rein-agentic-kit"])
        self.assertEqual(lifecycle.update_command("pipx"), ["pipx", "upgrade", "rein-agentic-kit"])
        self.assertEqual(lifecycle.update_command("homebrew"), ["brew", "upgrade", "luisfarfan/tools/rein"])
        self.assertEqual(lifecycle.update_command("uv", "3.0.0"),
                         ["uv", "tool", "install", "--force", "rein-agentic-kit==3.0.0"])
        self.assertEqual(lifecycle.update_command("homebrew", "3.0.0"), [])
        for method in ("editable", "plugin", "unknown"):
            self.assertEqual(lifecycle.update_command(method), [])


class TestVersionOrder(unittest.TestCase):
    def test_order(self):
        ordered = ["2.9.9", "3.0.0.dev1", "3.0.0rc1", "3.0.0", "3.0.1", "3.1.0", "10.0.0"]
        self.assertEqual(sorted(reversed(ordered), key=lifecycle.version_key), ordered)
        self.assertTrue(lifecycle.newer("3.1.0", "3.0.0"))
        self.assertFalse(lifecycle.newer("3.0.0", "3.0.0"))
        self.assertFalse(lifecycle.newer("", "3.0.0"))


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def pypi(version: str):
    calls = []

    def urlopen(req, timeout=None):
        calls.append((req.full_url, timeout))
        return FakeResponse(json.dumps({"info": {"version": version}}).encode())
    urlopen.calls = calls
    return urlopen


class TestSelfCheck(Tmp):
    def test_one_request_to_pypi_with_a_3s_timeout_then_the_cache(self):
        latest = _bump(VERSION)
        opener = pypi(latest)
        with mock.patch("urllib.request.urlopen", opener):
            first = lifecycle.check(self.uv_root(), env=self.env)
            second = lifecycle.check(self.uv_root(), env=self.env)
        self.assertEqual(opener.calls, [("https://pypi.org/pypi/rein-agentic-kit/json", 3.0)])
        self.assertEqual(first["schema"], "rein.self-check.v1")
        self.assertEqual(set(first) >= {"schema", "tool", "installed", "latest", "update_available", "method",
                                        "update_command", "checked_at", "cached"}, True)
        self.assertEqual((first["installed"], first["latest"], first["update_available"]), (VERSION, latest, True))
        self.assertEqual((first["method"], first["update_command"]), ("uv", "uv tool upgrade rein-agentic-kit"))
        self.assertFalse(first["cached"])
        self.assertTrue(second["cached"])
        self.assertTrue(os.path.isfile(os.path.join(self.state, "self", "self-check.json")))

    def test_refresh_and_an_expired_cache_ask_again(self):
        opener = pypi(VERSION)
        now = [1_000_000.0]
        with mock.patch("urllib.request.urlopen", opener):
            lifecycle.check(PLUGIN, env=self.env, clock=lambda: now[0])
            lifecycle.check(PLUGIN, env=self.env, clock=lambda: now[0], refresh=True)
            now[0] += 3601
            report = lifecycle.check(PLUGIN, env=self.env, clock=lambda: now[0])
        self.assertEqual(len(opener.calls), 3)
        self.assertFalse(report["update_available"])

    def test_offline_is_an_error(self):
        import urllib.error

        def down(req, timeout=None):
            raise urllib.error.URLError("nodename nor servname provided")
        with mock.patch("urllib.request.urlopen", down):
            with self.assertRaises(lifecycle.CheckError) as ctx:
                lifecycle.check(PLUGIN, env=self.env)
        self.assertIn("could not reach PyPI", str(ctx.exception))

    def test_an_answer_without_a_version_is_an_error(self):
        def odd(req, timeout=None):
            return FakeResponse(b'{"info": {}}')
        with mock.patch("urllib.request.urlopen", odd):
            with self.assertRaises(lifecycle.CheckError):
                lifecycle.check(PLUGIN, env=self.env, refresh=True)

    def test_the_cli_exits_2_offline(self):
        env = dict(os.environ, REIN_STATE_DIR=self.state, https_proxy="http://127.0.0.1:9", HTTPS_PROXY="http://127.0.0.1:9")
        env.pop("NO_PROXY", None)
        env.pop("no_proxy", None)
        res = subprocess.run([sys.executable, BIN, "self", "check", "--refresh"], capture_output=True, text=True,
                             env=env, timeout=30)
        self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
        self.assertIn("could not reach PyPI", res.stderr)


class Recorder:
    def __init__(self, code=0):
        self.calls, self.code = [], code

    def __call__(self, cmd):
        self.calls.append(cmd)
        return self.code


class TestSelfUpdate(Tmp):
    def update(self, root, **kw):
        out = []
        kw.setdefault("active", lambda: [])
        kw.setdefault("latest", lambda: _bump(VERSION))
        code = lifecycle.update(root, env=self.env, say=out.append, **kw)
        return code, "\n".join(out)

    def test_prints_the_manager_command_and_runs_nothing_by_default(self):
        run = Recorder()
        code, out = self.update(self.uv_root(), run=run)
        self.assertEqual(code, 0)
        self.assertEqual(run.calls, [])
        self.assertIn("run: uv tool upgrade rein-agentic-kit", out)
        self.assertEqual(lifecycle.read_history(self.env), {})

    def test_yes_runs_the_manager_and_records_the_replaced_version(self):
        run = Recorder()
        code, out = self.update(self.uv_root(), run=run, yes=True)
        self.assertEqual(code, 0)
        self.assertEqual(run.calls, [["uv", "tool", "upgrade", "rein-agentic-kit"]])
        history = lifecycle.read_history(self.env)
        self.assertEqual((history["previous"], history["current"], history["method"]), (VERSION, _bump(VERSION), "uv"))

    def test_dry_run_never_runs_even_with_yes(self):
        run = Recorder()
        code, out = self.update(self.uv_root(), run=run, yes=True, dry_run=True)
        self.assertEqual((code, run.calls), (0, []))

    def test_the_managers_exit_code_is_returned_and_nothing_recorded_on_failure(self):
        run = Recorder(code=4)
        code, _ = self.update(self.uv_root(), run=run, yes=True)
        self.assertEqual(code, 4)
        self.assertEqual(lifecycle.read_history(self.env), {})

    def test_pipx_and_homebrew(self):
        pipx = os.path.join(self.home, ".local", "pipx", "venvs", "rein-agentic-kit", "lib", "rein_kit")
        os.makedirs(pipx)
        run = Recorder()
        self.update(pipx, run=run, yes=True)
        self.env["HOMEBREW_CELLAR"] = os.path.join(self.tmp, "Cellar")
        brew = self.tree("Cellar", "rein", "3.0.0", "libexec", "rein_kit")
        self.update(brew, run=run, yes=True)
        self.assertEqual(run.calls, [["pipx", "upgrade", "rein-agentic-kit"], ["brew", "upgrade", "luisfarfan/tools/rein"]])

    def test_a_pinned_version(self):
        run = Recorder()
        code, _ = self.update(self.uv_root(), run=run, yes=True, version="2.5.2")
        self.assertEqual(run.calls, [["uv", "tool", "install", "--force", "rein-agentic-kit==2.5.2"]])
        self.env["HOMEBREW_CELLAR"] = os.path.join(self.tmp, "Cellar")
        code, out = self.update(self.tree("Cellar", "rein", "3.0.0", "rein_kit"), run=run, yes=True, version="2.5.2")
        self.assertEqual(code, 2)
        self.assertIn("Homebrew installs only", out)
        self.assertEqual(len(run.calls), 1)

    def test_up_to_date_is_a_no_op(self):
        run = Recorder()
        code, out = self.update(self.uv_root(), run=run, yes=True, latest=lambda: VERSION)
        self.assertEqual((code, run.calls), (0, []))
        self.assertIn("up to date", out)

    def test_unmanaged_installs_get_guidance_and_never_a_command(self):
        run = Recorder()
        code, out = self.update(PLUGIN, run=run)
        self.assertEqual((code, run.calls), (0, []))
        self.assertIn("git -C", out)
        code, _ = self.update(PLUGIN, run=run, yes=True)
        self.assertEqual((code, run.calls), (2, []))

    def test_offline_still_delegates_the_manager_decides(self):
        def offline():
            raise lifecycle.CheckError("could not reach PyPI")
        run = Recorder()
        code, out = self.update(self.uv_root(), run=run, yes=True, latest=offline)
        self.assertEqual(code, 0)
        self.assertEqual(len(run.calls), 1)


class TestActiveRunRefusal(Tmp):
    def test_update_and_rollback_refuse_with_exit_3(self):
        run, out = Recorder(), []
        busy = lambda: ["`rein ship add-cart` (pid 42)"]  # noqa: E731
        code = lifecycle.update(self.uv_root(), env=self.env, say=out.append, run=run, yes=True, active=busy,
                                latest=lambda: _bump(VERSION))
        self.assertEqual(code, 3)
        self.assertEqual(run.calls, [])
        self.assertIn("refused", "\n".join(out))
        lifecycle.record_history("2.5.2", VERSION, "uv", env=self.env)
        self.assertEqual(lifecycle.rollback(self.uv_root(), env=self.env, say=out.append, run=run, yes=True,
                                            active=busy), 3)
        self.assertEqual(run.calls, [])

    def test_dry_run_is_allowed_while_active(self):
        out = []
        code = lifecycle.update(self.uv_root(), env=self.env, say=out.append, run=Recorder(), dry_run=True,
                                active=lambda: ["x"], latest=lambda: _bump(VERSION))
        self.assertEqual(code, 0)
        self.assertIn("REIN is in use", "\n".join(out))

    @unittest.skipIf(fcntl is None, "no flock")
    def test_a_held_ship_driver_lock_is_an_active_run(self):
        folder = os.path.join(self.state, "plans-0123456789abcdef", "ship")
        os.makedirs(folder)
        path = os.path.join(folder, "add-cart.lock")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("4242\n")
        self.assertEqual(lifecycle.active_runs(self.env, ps=lambda: []), [])  # a stale lock file is not a run
        holder = open(path, "a+", encoding="utf-8")
        self.addCleanup(holder.close)
        fcntl.flock(holder.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        found = lifecycle.active_runs(self.env, ps=lambda: [])
        self.assertEqual(len(found), 1)
        self.assertIn("rein ship add-cart", found[0])
        self.assertIn("4242", found[0])
        with open(path, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "4242\n")  # probing never writes

    def test_running_rein_processes_are_active_runs(self):
        lines = ["  100 /usr/bin/python3 /x/plugins/rein/bin/rein watch add-cart --root /r",
                 "  101 /Users/me/.local/bin/rein ship add-cart --root /r",
                 "  102 /Users/me/.local/bin/rein context .",
                 "  103 rein quick ask why",
                 "  104 /bin/zsh -c echo rein ship",
                 "  999 /Users/me/.local/bin/rein self update --yes"]
        found = lifecycle.active_runs(self.env, ps=lambda: lines, own_pid=999)
        self.assertEqual([f.split(":")[0] for f in found], ["pid 100", "pid 101", "pid 103"])


class TestSelfRollback(Tmp):
    def rollback(self, root, **kw):
        out = []
        kw.setdefault("active", lambda: [])
        code = lifecycle.rollback(root, env=self.env, say=out.append, **kw)
        return code, "\n".join(out)

    def test_nothing_recorded(self):
        code, out = self.rollback(self.uv_root(), run=Recorder())
        self.assertEqual(code, 1)
        self.assertIn("no previous version recorded", out)
        self.assertIn("uv tool install --force 'rein-agentic-kit==<version>'", out)

    def test_prints_the_manager_native_command_for_the_recorded_version(self):
        lifecycle.record_history("2.5.2", VERSION, "uv", env=self.env)
        run = Recorder()
        code, out = self.rollback(self.uv_root(), run=run)
        self.assertEqual((code, run.calls), (0, []))
        self.assertIn("run: uv tool install --force rein-agentic-kit==2.5.2", out)
        code, _ = self.rollback(self.uv_root(), run=run, yes=True)
        self.assertEqual(run.calls, [["uv", "tool", "install", "--force", "rein-agentic-kit==2.5.2"]])
        self.assertEqual(lifecycle.read_history(self.env)["current"], "2.5.2")

    def test_homebrew_has_no_rollback(self):
        lifecycle.record_history("2.5.2", VERSION, "homebrew", env=self.env)
        self.env["HOMEBREW_CELLAR"] = os.path.join(self.tmp, "Cellar")
        run = Recorder()
        code, out = self.rollback(self.tree("Cellar", "rein", VERSION, "rein_kit"), run=run, yes=True)
        self.assertEqual((code, run.calls), (0, []))
        self.assertIn("Homebrew has no rollback", out)
        self.assertIn("uv tool install rein-agentic-kit==2.5.2", out)


class TestDoctor(Tmp):
    def plugins_file(self, data):
        path = os.path.join(self.home, ".claude", "plugins", "installed_plugins.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(data if isinstance(data, str) else json.dumps(data))

    def doctor(self, **kw):
        kw.setdefault("which", lambda name: None)
        return lifecycle.doctor(PLUGIN, BIN, env=self.env, home=self.home, **kw)

    def by_name(self, report, name):
        return [c for c in report["checks"] if c["name"] == name]

    def test_reports_version_method_python_and_no_network(self):
        def no_network():
            raise AssertionError("doctor must not ask PyPI without --online")
        report = self.doctor(check_fn=no_network)
        self.assertEqual(report["schema"], "rein.doctor.v1")
        self.assertEqual(report["version"], VERSION)
        self.assertEqual(report["installation"]["method"], "editable")
        self.assertTrue(report["ok"])
        self.assertEqual(self.by_name(report, "python")[0]["status"], "ok")
        self.assertEqual(self.by_name(report, "latest release"), [])

    def test_plugin_version_drift_is_a_warning(self):
        self.plugins_file({"version": 2, "plugins": {"rein@rein-agentic-kit": [
            {"scope": "user", "version": "2.1.3"}, {"scope": "project", "projectPath": "/p", "version": VERSION}],
            "other@x": [{"version": "1.0.0"}]}})
        checks = self.by_name(self.doctor(), "claude plugin")
        self.assertEqual([c["status"] for c in checks], ["warn", "ok"])
        self.assertIn("claude plugin update rein@rein-agentic-kit", checks[0]["detail"])
        self.assertEqual(checks[0]["version"], "2.1.3")

    def test_format_1_and_no_file_and_a_bad_file(self):
        self.assertEqual(self.by_name(self.doctor(), "claude plugin")[0]["status"], "ok")
        self.plugins_file({"rein@rein-agentic-kit": {"version": VERSION}})
        self.assertEqual(self.by_name(self.doctor(), "claude plugin")[0]["status"], "ok")
        self.plugins_file("{not json")
        report = self.doctor()
        self.assertEqual(self.by_name(report, "claude plugin")[0]["status"], "warn")
        self.assertTrue(report["ok"])

    def test_another_rein_first_on_path_is_a_warning(self):
        other = os.path.join(self.tmp, "elsewhere", "rein")
        os.makedirs(os.path.dirname(other))
        open(other, "w").close()
        check = self.by_name(self.doctor(which=lambda name: other), "rein on PATH")[0]
        self.assertEqual(check["status"], "warn")
        mine = self.by_name(self.doctor(which=lambda name: BIN), "rein on PATH")[0]
        self.assertEqual(mine["status"], "ok")

    def test_online_adds_the_release_check(self):
        report = self.doctor(online=True, check_fn=lambda: {"update_available": True, "latest": "9.0.0",
                                                            "update_command": "uv tool upgrade rein-agentic-kit"})
        self.assertEqual(self.by_name(report, "latest release")[0]["status"], "warn")

        def offline():
            raise lifecycle.CheckError("could not reach PyPI")
        report = self.doctor(online=True, check_fn=offline)
        self.assertEqual(self.by_name(report, "latest release")[0]["status"], "warn")
        self.assertTrue(report["ok"])

    def test_a_uv_install_from_a_directory_is_named(self):
        root = self.uv_root()
        with open(os.path.join(self.tmp, "uvtools", "rein-agentic-kit", "uv-receipt.toml"), "w") as fh:
            fh.write('[tool]\nrequirements = [{ name = "rein-agentic-kit", directory = "/src/rein" }]\n')
        report = lifecycle.doctor(root, BIN, env=self.env, home=self.home, which=lambda n: None)
        self.assertIn("directory /src/rein", self.by_name(report, "install source")[0]["detail"])


class TestCli(Tmp):
    def rein(self, *args):
        env = dict(os.environ, HOME=self.home, REIN_STATE_DIR=self.state)
        return subprocess.run([sys.executable, BIN, *args], capture_output=True, text=True, env=env, timeout=60)

    def test_version_still_works(self):
        res = self.rein("--version")
        self.assertEqual((res.returncode, res.stdout.strip()), (0, "rein %s" % VERSION))

    def test_doctor_json(self):
        res = self.rein("doctor", "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(json.loads(res.stdout)["schema"], "rein.doctor.v1")
        self.assertIn("installation", self.rein("doctor").stdout)

    def test_usage_errors(self):
        for args in (("self",), ("self", "upgrade"), ("self", "check", "--yes"), ("self", "update", "--version"),
                     ("doctor", "--bogus"), ("self", "check", "extra")):
            with self.subTest(args=args):
                self.assertEqual(self.rein(*args).returncode, 2)

    def test_help_runs_nothing(self):
        res = self.rein("self", "--help")
        self.assertEqual(res.returncode, 0)
        self.assertIn("rein self update", res.stdout)

    def test_self_and_doctor_load_no_driver_module(self):
        probe = ("import importlib.machinery, importlib.util, sys, io, contextlib\n"
                 "l = importlib.machinery.SourceFileLoader('c', sys.argv[1])\n"
                 "s = importlib.util.spec_from_file_location('c', sys.argv[1], loader=l)\n"
                 "m = importlib.util.module_from_spec(s); l.exec_module(m)\n"
                 "with contextlib.redirect_stdout(io.StringIO()): m.main(['doctor'])\n"
                 "print(sorted(set('ship ship_state quick quick_driver orca_client guard'.split()) & set(sys.modules)))")
        env = dict(os.environ, HOME=self.home, REIN_STATE_DIR=self.state)
        res = subprocess.run([sys.executable, "-c", probe, BIN], capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(res.stdout.strip(), "[]", res.stderr)


class TestStateHomeIsTheDriversOne(unittest.TestCase):
    def test_same_rule_as_ship_state(self):
        import ship_state
        self.assertEqual(lifecycle.state_home(), ship_state.state_home())
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("REIN_STATE_DIR", None)
            self.assertEqual(lifecycle.state_home(), ship_state.state_home())


if __name__ == "__main__":
    unittest.main()
