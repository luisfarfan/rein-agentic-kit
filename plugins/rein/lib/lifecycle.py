"""The `rein` binary's own lifecycle: how it is installed, whether a newer release exists, and how to
update or roll it back (`rein self check|update|rollback`, `rein doctor`).

REIN never replaces its own files. Every installation it can name belongs to a package manager
(uv, pipx, Homebrew), and the manager's command is the update: REIN prints it, and runs it only on
`--yes`. A source checkout and the Claude plugin are updated by git and by `claude plugin update`.

The only files written are under REIN's state home (`$REIN_STATE_DIR`, else `~/.claude/rein/state`):
`self/self-check.json` (the PyPI answer, kept 1 h) and `self/history.json` (`{previous, current, at}`
of the last update this command ran, which makes `rein self rollback` concrete). Stdlib only.
"""

from __future__ import annotations

import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from typing import Callable, Optional

try:
    import fcntl
except ImportError:  # no flock: a ship driver is then found by `ps` alone
    fcntl = None

from version import VERSION

TOOL = "rein"
PACKAGE = "rein-agentic-kit"
PYPI_URL = "https://pypi.org/pypi/%s/json" % PACKAGE
CHECK_SCHEMA = "rein.self-check.v1"
DOCTOR_SCHEMA = "rein.doctor.v1"
CHECK_TIMEOUT = 3.0
CACHE_SECONDS = 3600
BREW_FORMULA = "luisfarfan/tools/rein"
PLUGIN_ID = "rein@rein-agentic-kit"
PLUGIN_UPDATE = "claude plugin marketplace update rein-agentic-kit && claude plugin update %s" % PLUGIN_ID

EXIT_ERROR = 2   # offline, PyPI unreadable, or usage
EXIT_ACTIVE = 3  # a REIN run is active: nothing is updated under it

MANAGED = ("uv", "pipx", "homebrew")
# The subcommands that keep a REIN process alive while a change is in flight.
ACTIVE_SUBCOMMANDS = ("ship", "watch", "gate", "quick", "done")


class CheckError(Exception):
    """PyPI could not be asked or its answer could not be read."""


def state_home(env=None) -> str:
    """REIN's state home. The same rule as `ship_state.state_home` (a test pins the two together);
    not imported from there so that `rein self` and `rein doctor` load no driver module."""
    env = os.environ if env is None else env
    return env.get("REIN_STATE_DIR") or os.path.expanduser("~/.claude/rein/state")


def _self_dir(env=None) -> str:
    return os.path.join(state_home(env), "self")


# -- versions --------------------------------------------------------------------------------

_STAGES = {"dev": 0, "a": 1, "b": 2, "rc": 3}


def version_key(text: str) -> tuple:
    """A sortable key for `3.1.0`, `3.1.0.dev2`, `3.1.0rc1`. A pre-release sorts before its release."""
    m = re.match(r"^\s*v?(\d+(?:\.\d+)*)(?:[.-]?(dev|a|b|rc)(\d*))?", text or "")
    if not m:
        return ((), -1, 0)
    nums = tuple(int(n) for n in m.group(1).split("."))
    nums = nums + (0,) * (4 - len(nums)) if len(nums) < 4 else nums
    stage = _STAGES[m.group(2)] if m.group(2) else 9
    return (nums, stage, int(m.group(3) or 0))


def newer(candidate: str, installed: str) -> bool:
    return bool(candidate) and version_key(candidate) > version_key(installed)


# -- install method --------------------------------------------------------------------------

def _under(path: str, root: str) -> bool:
    if not root:
        return False
    root = os.path.realpath(os.path.expanduser(root)).rstrip(os.sep)
    return path == root or path.startswith(root + os.sep)


def _uv_tool_dirs(env, home: str) -> list:
    dirs = [env.get("UV_TOOL_DIR", "")]
    if env.get("XDG_DATA_HOME"):
        dirs.append(os.path.join(env["XDG_DATA_HOME"], "uv", "tools"))
    dirs.append(os.path.join(home, ".local", "share", "uv", "tools"))
    return [d for d in dirs if d]


def _pipx_venv_dirs(env, home: str) -> list:
    dirs = [os.path.join(env["PIPX_HOME"], "venvs")] if env.get("PIPX_HOME") else []
    dirs += [os.path.join(home, ".local", "pipx", "venvs"), os.path.join(home, ".local", "share", "pipx", "venvs")]
    return dirs


def _cellars(env) -> list:
    cellars = [env.get("HOMEBREW_CELLAR", "")]
    if env.get("HOMEBREW_PREFIX"):
        cellars.append(os.path.join(env["HOMEBREW_PREFIX"], "Cellar"))
    cellars += ["/opt/homebrew/Cellar", "/usr/local/Cellar", "/home/linuxbrew/.linuxbrew/Cellar"]
    return [c for c in cellars if c]


def _is_source_checkout(plugin_root: str) -> bool:
    """`plugin_root` is `plugins/rein` of a clone of this repository (run directly, or installed editable)."""
    repo = os.path.dirname(os.path.dirname(plugin_root))
    try:
        with open(os.path.join(repo, "pyproject.toml"), encoding="utf-8") as fh:
            named = re.search(r'^name\s*=\s*"%s"' % re.escape(PACKAGE), fh.read(), re.M)
    except OSError:
        return False
    return bool(named) and os.path.basename(os.path.dirname(plugin_root)) == "plugins"


def detect(plugin_root: str, env=None, home: str = "") -> dict:
    """How the running REIN was installed, from the real path of its own code (`plugin_root`, the
    directory holding `bin/rein`): `{method, path, root}`. `root` is the manager's directory for this
    installation (the uv tool or pipx venv, the Cellar keg), "" when there is none.

    method: `homebrew`, `uv`, `pipx`, `editable` (a source checkout, run directly or installed with
    `pip install -e`), `plugin` (the Claude plugin's copy) or `unknown` (e.g. `pip install` in a venv)."""
    env = os.environ if env is None else env
    home = home or env.get("HOME") or os.path.expanduser("~")
    path = os.path.realpath(plugin_root)
    for cellar in _cellars(env):
        if _under(path, cellar):
            rel = os.path.relpath(path, os.path.realpath(cellar)).split(os.sep)
            return {"method": "homebrew", "path": path, "root": os.path.join(os.path.realpath(cellar), *rel[:2])}
    if "%sCellar%s" % (os.sep, os.sep) in path:
        return {"method": "homebrew", "path": path, "root": path.split("%sCellar%s" % (os.sep, os.sep))[0]}
    for tools in _uv_tool_dirs(env, home):
        if _under(path, tools):
            tool = os.path.relpath(path, os.path.realpath(tools)).split(os.sep)[0]
            return {"method": "uv", "path": path, "root": os.path.join(os.path.realpath(tools), tool)}
    for venvs in _pipx_venv_dirs(env, home):
        if _under(path, venvs):
            venv = os.path.relpath(path, os.path.realpath(venvs)).split(os.sep)[0]
            return {"method": "pipx", "path": path, "root": os.path.join(os.path.realpath(venvs), venv)}
    claude = env.get("CLAUDE_CONFIG_DIR") or os.path.join(home, ".claude")
    if _under(path, os.path.join(claude, "plugins")):
        return {"method": "plugin", "path": path, "root": ""}
    if _is_source_checkout(path):
        return {"method": "editable", "path": path, "root": os.path.dirname(os.path.dirname(path))}
    return {"method": "unknown", "path": path, "root": ""}


def update_command(method: str, version: str = "") -> list:
    """The manager's own command that updates (or, with `version`, installs that version of) REIN.
    [] when the method has no manager REIN can delegate to, or the manager cannot pin a version."""
    if method == "uv":
        return ["uv", "tool", "install", "--force", "%s==%s" % (PACKAGE, version)] if version \
            else ["uv", "tool", "upgrade", PACKAGE]
    if method == "pipx":
        return ["pipx", "install", "--force", "%s==%s" % (PACKAGE, version)] if version \
            else ["pipx", "upgrade", PACKAGE]
    if method == "homebrew" and not version:
        return ["brew", "upgrade", BREW_FORMULA]
    return []


def guidance(method: str, root: str = "") -> str:
    """What updates an installation REIN does not delegate for."""
    if method == "editable":
        return "a source checkout: update it with `git -C %s pull` (an editable install follows it)" % (root or "<checkout>")
    if method == "plugin":
        return ("the Claude plugin's own copy: update it with `%s`; for a terminal `rein`, install the CLI "
                "with `brew install %s` or `uv tool install %s`" % (PLUGIN_UPDATE, BREW_FORMULA, PACKAGE))
    return ("not installed by a manager REIN recognises (uv, pipx, Homebrew): update it the way it was "
            "installed, e.g. `python3 -m pip install -U %s` in its environment" % PACKAGE)


def _shell(cmd: list) -> str:
    import shlex
    return " ".join(shlex.quote(c) for c in cmd)


# -- self check --------------------------------------------------------------------------------

def fetch_latest(url: str = PYPI_URL, timeout: float = CHECK_TIMEOUT, opener: Callable = None) -> str:
    """The latest release on PyPI (`info.version`). One request; raises CheckError."""
    opener = opener or urllib.request.urlopen
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "rein/%s" % VERSION})
    try:
        with opener(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError) as exc:  # URLError, timeouts, bad JSON
        reason = getattr(exc, "reason", None) or exc
        raise CheckError("could not reach PyPI (%s): %s" % (url, reason))
    latest = ((data or {}).get("info") or {}).get("version") if isinstance(data, dict) else None
    if not isinstance(latest, str) or not latest:
        raise CheckError("PyPI's answer for %s carries no info.version" % PACKAGE)
    return latest


def _read_json(path: str):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def _write_json(path: str, data) -> None:
    """Atomic: a reader never sees half a file. Errors are swallowed: the cache is an optimisation."""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=os.path.dirname(path))
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
            fh.write("\n")
        os.replace(tmp, path)
    except OSError:
        pass


def _iso(epoch: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


def check(plugin_root: str, refresh: bool = False, env=None, clock: Callable = time.time,
          fetch: Callable = None) -> dict:
    """The `rein.self-check.v1` report. Reads the 1 h cache unless `refresh`; raises CheckError when
    PyPI must be asked and cannot be."""
    env = os.environ if env is None else env
    fetch = fetch or fetch_latest
    install = detect(plugin_root, env=env)
    cache_path = os.path.join(_self_dir(env), "self-check.json")
    now = clock()
    cached = None if refresh else _read_json(cache_path)
    if (isinstance(cached, dict) and isinstance(cached.get("latest"), str) and cached.get("url") == PYPI_URL
            and isinstance(cached.get("epoch"), (int, float)) and 0 <= now - cached["epoch"] < CACHE_SECONDS):
        latest, epoch, from_cache = cached["latest"], float(cached["epoch"]), True
    else:
        latest, epoch, from_cache = fetch(), now, False
        _write_json(cache_path, {"url": PYPI_URL, "latest": latest, "epoch": now, "checked_at": _iso(now)})
    available = newer(latest, VERSION)
    cmd = update_command(install["method"])
    return {"schema": CHECK_SCHEMA, "tool": TOOL, "installed": VERSION, "latest": latest,
            "update_available": available, "method": install["method"],
            "update_command": _shell(cmd) if cmd else "", "checked_at": _iso(epoch), "cached": from_cache,
            "path": install["path"]}


# -- active runs -------------------------------------------------------------------------------

def _held_ship_locks(env) -> list:
    """`rein ship` drivers alive now: each holds `<state>/<checkout>/ship/<change>.lock` (ship_state.driver_lock).
    Probed with a shared, non-blocking flock that is released at once; the file is never written."""
    found = []
    if fcntl is None:
        return found
    for path in sorted(glob.glob(os.path.join(state_home(env), "*", "ship", "*.lock"))):
        try:
            fh = open(path, encoding="utf-8")
        except OSError:
            continue
        with fh:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_SH | fcntl.LOCK_NB)
            except OSError:
                pid = fh.read().strip() or "?"
                found.append("`rein ship %s` (pid %s, lock %s)" % (os.path.splitext(os.path.basename(path))[0], pid, path))
                continue
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    return found


def _ps_lines() -> list:
    try:
        out = subprocess.run(["ps", "-axo", "pid=,args="], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return []
    return out.stdout.splitlines() if out.returncode == 0 else []


def _rein_processes(ps_lines: list, own_pid: int) -> list:
    """Other `rein <ship|watch|gate|quick|done> ...` processes: the program (or the script a Python
    runs) is named `rein` and its next word is one of those subcommands."""
    found = []
    for line in ps_lines:
        parts = line.split()
        if len(parts) < 3 or not parts[0].isdigit() or int(parts[0]) == own_pid:
            continue
        words = parts[1:]
        for k, word in enumerate(words[:-1]):
            # the program itself, or the script an interpreter runs (not a word inside a shell's -c text)
            program = k == 0 or os.path.basename(words[k - 1]).startswith("python")
            if program and os.path.basename(word) == "rein" and words[k + 1] in ACTIVE_SUBCOMMANDS:
                found.append("pid %s: %s" % (parts[0], " ".join(words[k:k + 3])))
                break
    return found


def active_runs(env=None, ps: Callable = _ps_lines, own_pid: Optional[int] = None) -> list:
    """What would be updated out from under: live ship drivers (their lock) and other running
    `rein ship|watch|gate|quick|done` processes. [] when nothing is active."""
    env = os.environ if env is None else env
    own = os.getpid() if own_pid is None else own_pid
    seen, found = set(), []
    for item in _held_ship_locks(env) + _rein_processes(ps(), own):
        if item not in seen:
            seen.add(item)
            found.append(item)
    return found


# -- self update / rollback ------------------------------------------------------------------

def read_history(env=None) -> dict:
    data = _read_json(os.path.join(_self_dir(env), "history.json"))
    return data if isinstance(data, dict) else {}


def record_history(previous: str, current: str, method: str, env=None, clock: Callable = time.time) -> None:
    """Keep the last transition only: `{previous, current, at, method}`."""
    _write_json(os.path.join(_self_dir(env), "history.json"),
                {"previous": previous, "current": current, "at": _iso(clock()), "method": method})


def _refuse_active(active: list, verb: str, say: Callable) -> int:
    say("rein self %s: refused -- REIN is in use, and replacing it now would change the code under a run:" % verb)
    for item in active:
        say("  - %s" % item)
    say("Let them finish (or stop them), then run `rein self %s` again." % verb)
    return EXIT_ACTIVE


def _delegate(cmd: list, yes: bool, dry_run: bool, say: Callable, run: Callable) -> Optional[int]:
    """Print the manager command; run it only on --yes (never on --dry-run). The manager's exit code,
    or None when it was only printed."""
    if dry_run or not yes:
        say("run: %s" % _shell(cmd))
        if not dry_run:
            say("(REIN runs it for you with --yes)")
        return None
    say("running: %s" % _shell(cmd))
    try:
        return int(run(cmd))
    except OSError as exc:
        say("rein self: cannot run %s: %s" % (cmd[0], exc))
        return 127


def update(plugin_root: str, version: str = "", yes: bool = False, dry_run: bool = False, env=None,
           say: Callable = print, run: Callable = subprocess.call, latest: Callable = None,
           active: Callable = None) -> int:
    env = os.environ if env is None else env
    install = detect(plugin_root, env=env)
    method = install["method"]
    running = (active or (lambda: active_runs(env)))()
    if running and not dry_run:
        return _refuse_active(running, "update", say)
    target = version
    if not target:
        try:
            target = (latest or (lambda: check(plugin_root, env=env)["latest"]))()
        except CheckError as exc:
            say("note: %s; the manager decides what is latest" % exc)
            target = ""
    if target and not version and not newer(target, VERSION):
        say("rein %s is up to date (latest on PyPI: %s)" % (VERSION, target))
        return 0
    if version and version_key(version) == version_key(VERSION):
        say("rein %s is already installed" % VERSION)
        return 0
    say("rein %s (%s, %s)%s" % (VERSION, method, install["path"], " -> %s" % target if target else ""))
    if running:
        say("note: REIN is in use (%s); without --dry-run this is refused" % "; ".join(running))
    if method not in MANAGED:
        say(guidance(method, install["root"]))
        return EXIT_ERROR if yes and not dry_run else 0
    cmd = update_command(method, version)
    if not cmd:  # Homebrew cannot install an arbitrary older or newer version
        say("Homebrew installs only the tap's current version of %s; for %s use `uv tool install %s==%s` "
            "(after `brew uninstall rein`)" % (BREW_FORMULA, version, PACKAGE, version))
        return EXIT_ERROR
    code = _delegate(cmd, yes, dry_run, say, run)
    if code is None:
        return 0
    if code == 0:
        record_history(VERSION, target, method, env=env)
        say("updated%s; `rein self rollback` prints how to return to %s" % (" to %s" % target if target else "", VERSION))
    return code


def rollback(plugin_root: str, yes: bool = False, dry_run: bool = False, env=None, say: Callable = print,
             run: Callable = subprocess.call, active: Callable = None) -> int:
    env = os.environ if env is None else env
    install = detect(plugin_root, env=env)
    method = install["method"]
    history = read_history(env)
    previous = history.get("previous") if isinstance(history.get("previous"), str) else ""
    if not previous:
        say("rein self rollback: no previous version recorded (`rein self update --yes` records it).")
        cmd = update_command(method, "<version>")
        if cmd:
            say("To install a given version: %s" % _shell(cmd))
        elif method == "homebrew":
            say("Homebrew keeps no older version of %s: `brew uninstall rein && uv tool install %s==<version>`"
                % (BREW_FORMULA, PACKAGE))
        else:
            say(guidance(method, install["root"]))
        return 1
    if version_key(previous) == version_key(VERSION):
        say("rein %s is already the recorded previous version" % VERSION)
        return 0
    running = (active or (lambda: active_runs(env)))()
    if running and not dry_run:
        return _refuse_active(running, "rollback", say)
    say("rein %s (%s) -> previous %s (recorded %s)" % (VERSION, method, previous, history.get("at") or "?"))
    if method == "homebrew":
        say("Homebrew has no rollback: %s only installs the tap's current version. To run %s: "
            "`brew uninstall rein && uv tool install %s==%s`" % (BREW_FORMULA, previous, PACKAGE, previous))
        return 0
    if method not in MANAGED:
        say(guidance(method, install["root"]))
        return 0
    code = _delegate(update_command(method, previous), yes, dry_run, say, run)
    if code is None:
        return 0
    if code == 0:
        record_history(VERSION, previous, method, env=env)
    return code


# -- doctor ----------------------------------------------------------------------------------

def _plugin_entries(env, home: str) -> tuple:
    """(the entries of `rein@*` in Claude's installed_plugins.json, the file, a read problem or "").
    Read-only; format 1 maps an id to one entry, format 2 to a list."""
    claude = env.get("CLAUDE_CONFIG_DIR") or os.path.join(home, ".claude")
    path = os.path.join(claude, "plugins", "installed_plugins.json")
    if not os.path.exists(path):
        return [], path, ""
    data = _read_json(path)
    if not isinstance(data, dict):
        return [], path, "does not parse"
    plugins = data.get("plugins") if isinstance(data.get("plugins"), dict) else data
    entries = []
    for key, value in plugins.items():
        if not str(key).startswith("rein@"):
            continue
        for entry in (value if isinstance(value, list) else [value]):
            if isinstance(entry, dict):
                entries.append(dict(entry, id=key))
    return entries, path, ""


def _uv_source(root: str) -> str:
    """Where uv installed this tool from, when that is not an index: "directory <path>" etc."""
    try:
        with open(os.path.join(root, "uv-receipt.toml"), encoding="utf-8") as fh:
            text = fh.read()
    except OSError:
        return ""
    m = re.search(r'\b(directory|editable|path|git)\s*=\s*"([^"]+)"', text)
    return "%s %s" % (m.group(1), m.group(2)) if m else ""


def doctor(plugin_root: str, bin_path: str, online: bool = False, env=None, home: str = "",
           which: Callable = shutil.which, check_fn: Callable = None) -> dict:
    """The installation checks. No network unless `online`. Each check: {name, status: ok|warn|fail, detail}."""
    env = os.environ if env is None else env
    home = home or env.get("HOME") or os.path.expanduser("~")
    install = detect(plugin_root, env=env, home=home)
    method = install["method"]
    checks = []

    def add(name, status, detail, **extra):
        checks.append(dict({"name": name, "status": status, "detail": detail}, **extra))

    add("version", "ok", "rein %s" % VERSION)
    py = sys.version_info
    add("python", "ok" if py >= (3, 9) else "fail",
        "%d.%d.%d at %s" % (py[0], py[1], py[2], sys.executable) + ("" if py >= (3, 9) else " (REIN needs 3.9+)"))
    cmd = update_command(method)
    add("install", "warn" if method == "unknown" else "ok",
        "%s at %s" % (method, install["path"]) + ("" if method in MANAGED else " -- " + guidance(method, install["root"])),
        method=method, update_command=_shell(cmd) if cmd else "")
    if method == "uv":
        source = _uv_source(install["root"])
        if source:
            add("install source", "warn", "uv installed it from %s, not from PyPI: `uv tool upgrade` reinstalls from "
                "there. For releases: `uv tool install --force %s`" % (source, PACKAGE))

    on_path = which("rein") or ""
    if not on_path:
        add("rein on PATH", "warn", "no `rein` on PATH: install the CLI with `brew install %s` or `uv tool install %s`"
            % (BREW_FORMULA, PACKAGE))
    else:
        real = os.path.realpath(on_path)
        mine = real == os.path.realpath(bin_path) or _under(real, sys.prefix)
        add("rein on PATH", "ok" if mine else "warn",
            on_path + ("" if mine else " is another installation than this one (%s)" % install["path"]))

    entries, plugins_file, problem = _plugin_entries(env, home)
    if problem:
        add("claude plugin", "warn", "%s %s; plugin version not checked" % (plugins_file, problem))
    elif not entries:
        add("claude plugin", "ok", "no %s recorded in %s" % (PLUGIN_ID, plugins_file))
    for entry in entries:
        version = str(entry.get("version") or "?")
        where = entry.get("scope") or "?"
        if entry.get("projectPath"):
            where += " " + str(entry["projectPath"])
        same = version_key(version) == version_key(VERSION)
        add("claude plugin", "ok" if same else "warn",
            "%s %s (%s)" % (entry["id"], version, where) + ("" if same else
            " differs from the CLI %s: the skills and the CLI drift. Update the plugin: `%s`; the CLI: "
            "`rein self update`" % (VERSION, PLUGIN_UPDATE)),
            plugin=entry["id"], version=version, scope=entry.get("scope") or "")

    if online:
        try:
            report = (check_fn or (lambda: check(plugin_root, env=env)))()
            if report["update_available"]:
                add("latest release", "warn", "%s is available (installed %s): %s" % (
                    report["latest"], VERSION, report["update_command"] or "rein self update"))
            else:
                add("latest release", "ok", "%s is the latest on PyPI" % report["latest"])
        except CheckError as exc:
            add("latest release", "warn", str(exc))

    return {"schema": DOCTOR_SCHEMA, "tool": TOOL, "version": VERSION,
            "installation": {"method": method, "path": install["path"], "update_command": _shell(cmd) if cmd else ""},
            "checks": checks, "ok": not any(c["status"] == "fail" for c in checks)}
