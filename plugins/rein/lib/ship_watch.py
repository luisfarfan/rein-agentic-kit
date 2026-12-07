"""`rein watch`: block until a `rein ship` run needs the owner, print it, exit.

One untimed run waits for the next decision without spending a model turn. Whether its exit
resumes an agent that ended its turn is the host's contract, never REIN's (SHIP-WATCH.md). Gates are listed through
ship_answer (the same logic `rein answer` uses). The first poll prints EVERY open
gate that has no queued answer as PENDING, so nothing the owner never answered is
hidden across restarts; afterwards only gates this watcher has not printed yet
are announced (as QUESTION).
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import time
from typing import Callable, Optional

import delivery as _delivery
import ship_answer as sa
import ship_state as ss
from orca_client import OrcaClient, OrcaError

WATCH_POLL_SECONDS = 15
# A driver this watcher has never seen gets this many polls (2 minutes) to show up: an Orca tab
# with a slow shell profile can take a while to start `rein ship`. Once seen, two misses stop it.
STARTUP_GRACE_POLLS = 8
DEAD_POLLS = 2
_PYTHON = re.compile(r"^python(\d+(\.\d+)*)?w?$", re.IGNORECASE)
_SHIP_VALUE_FLAGS = ("--root", "--agent", "--model")
_SHIP_BOOL_FLAGS = ("--dry-run", "--detach")
# Interpreter options that take the next word as their value; -c and -m never run the rein script.
_PY_VALUE_OPTS = ("-X", "-W", "--check-hash-based-pycs")
_PY_NOT_A_SCRIPT = ("-c", "-m")


def _ps_lines() -> list:
    try:
        out = subprocess.run(["ps", "-axo", "pid=,args="], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return []
    return out.stdout.splitlines()


def _ship_flags(rest: list) -> Optional[dict]:
    """`{flag: value}` of what follows `rein ship <change>`, or None when it is not just ship's flags.

    `ps` joins argv with spaces, so a value runs up to the next `--` token (a `--root` with spaces)."""
    flags, i = {}, 0
    while i < len(rest):
        name, eq, inline = rest[i].partition("=")
        i += 1
        if name in _SHIP_BOOL_FLAGS and not eq:
            flags[name] = ""
        elif name.startswith("--") and len(name) > 2:
            # ship's own value flags, and any flag a later rein adds (with or without a value)
            value = [inline] if eq else []
            while i < len(rest) and not rest[i].startswith("--"):
                value.append(rest[i])
                i += 1
            if not value and name in _SHIP_VALUE_FLAGS:
                return None
            flags[name] = " ".join(value)
        else:
            return None
    return flags


def _driver_root(argv: list, change: str) -> Optional[tuple]:
    """`(True, root or "")` when argv is a `rein ship <change>` process: the rein script run directly
    or by a python interpreter (with only interpreter options in between), `ship <change>` right
    after it and nothing but ship's own flags. None for anything else (grep, tail, an editor, a
    prompt that merely mentions the command, `rein watch`, `python -c ...`)."""
    for i, word in enumerate(argv):
        if os.path.basename(word) != "rein":
            continue
        if i > 0 and not _launches_rein(argv, i):
            continue
        if argv[i + 1:i + 3] != ["ship", change]:
            continue
        flags = _ship_flags(argv[i + 3:])
        if flags is not None:
            return True, flags.get("--root", "")
    return None


def _launches_rein(argv: list, i: int) -> bool:
    """argv[:i+1] runs the rein script at argv[i]: python with interpreter options, then the script
    path, or the script path alone. `ps` splits a path with spaces into several words, so those are
    joined back -- and then the joined path must be a real file, or `grep rein` would match."""
    start = 0
    if _PYTHON.match(os.path.basename(argv[0])):
        start = 1
        while start < i and argv[start].startswith("-"):
            if argv[start] in _PY_NOT_A_SCRIPT:
                return False
            start += 2 if argv[start] in _PY_VALUE_OPTS else 1
        if start > i:
            return False
    if start == i:
        return True
    return os.path.isabs(argv[start]) and os.path.isfile(" ".join(argv[start:i + 1]))


def _recorded_pid(root: str, change: str) -> int:
    """The pid the driver wrote into the ship state (`driver_pid`); 0 when there is none."""
    state = sa._read_state(ss.state_path(root, change))
    try:
        return int((state or {}).get("driver_pid") or 0)
    except (TypeError, ValueError):
        return 0


def _pid_is_driver(pid: int, change: str) -> bool:
    """`pid` is running AND is a `ship <change>` process (a reused pid running something else is not)."""
    try:
        out = subprocess.run(["ps", "-p", str(pid), "-o", "args="], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False
    words = out.stdout.split()
    return out.returncode == 0 and any(words[k:k + 2] == ["ship", change] for k in range(len(words)))


def driver_alive(change: str, ps: Callable[[], list] = _ps_lines, own_pid: Optional[int] = None,
                 root: Optional[str] = None) -> bool:
    """Is a `rein ship <change>` driver running (for the plan repo `root`, when given)?

    The pid the driver recorded in its state file answers exactly when it is alive; otherwise
    (no pid yet, an older driver, a new driver that has not saved yet) `ps` is searched.
    Never matches this process. A driver whose `--root` is missing or relative cannot be placed,
    so it counts as a match: a false "alive" only delays a STOPPED, a false "dead" lies."""
    own_pid = os.getpid() if own_pid is None else own_pid
    if root:
        pid = _recorded_pid(root, change)
        if pid and pid != own_pid and _pid_is_driver(pid, change):
            return True
    want = os.path.realpath(root) if root else ""
    for line in ps():
        parts = line.split()
        if len(parts) < 2 or parts[0] == str(own_pid):
            continue
        found = _driver_root(parts[1:], change)
        if found is None:
            continue
        theirs = found[1]
        if not want or not theirs or not os.path.isabs(theirs) or os.path.realpath(theirs) == want:
            return True
    return False


_find_driver = driver_alive  # run_watch's `driver_alive` parameter shadows the name


def _mtime(path: str) -> Optional[float]:
    try:
        return os.stat(path).st_mtime
    except OSError:
        return None


def _announce(gates: list, label: str) -> None:
    for g in gates:
        print("%s %s (%s) task %s" % (label, g["id"], g["kind"], g["task"]))
        print("question: %s" % g.get("question"))
        print("options: %s" % (", ".join(map(str, g["options"])) if g.get("options") else "(free text)"))


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _tasks_line(state: dict) -> str:
    tasks = _dict(state.get("tasks"))
    return ", ".join("%s %s" % (tid, _dict(t).get("status", "?")) for tid, t in sorted(tasks.items())) or "none"


def where(state: dict, change: str) -> list:
    """Per repo of the run: its delivery state, and the worktree `rein status` judges -- the evidence of a
    ship run lives in each repo's worktree, never in the plan root. The recorded delivery is the floor; a
    worktree that still exists is asked again (the queue's status, then ancestry), so `integrated` shows
    without another run."""
    recorded, heads = _dict(state.get("delivery_repos")), _dict(state.get("delivery_heads"))
    bases, lines = _dict(state.get("integration_bases")), []
    for repo, path in sorted(_dict(state.get("worktree_paths")).items()):
        path = str(path or "")
        row = _dict(recorded.get(repo))
        delivered, detail = str(row.get("state") or ""), str(row.get("detail") or "")
        if delivered and heads.get(repo) and os.path.isdir(path):
            delivered, detail = _delivery.repo_delivery(path, str(heads[repo]), str(bases.get(repo) or ""),
                                                        change, delivered)
        if delivered:
            lines.append("%s: delivery %s%s" % (repo, _delivery.label(delivered), ": %s" % detail if detail else ""))
        lines.append("  evidence: rein status %s --change %s" % (path, change))
    return lines


def _poll(root: str, change: str, client: OrcaClient, printed: set, first: bool):
    """`(code, stopped_candidate)`: code is an exit code once something was printed, else None."""
    state = sa._read_state(ss.state_path(root, change))
    phase = str((state or {}).get("phase") or "none")
    if state is not None and phase == "done":
        delivered = str(state.get("delivery") or "")
        result = str(state.get("audit_result") or "none")
        print("FINISHED %s: audit %s%s" % (change, ss.AUDIT_RESULT_WORDS.get(result, result),
                                          "; delivery %s" % _delivery.label(delivered) if delivered else ""))
        print("tasks: %s" % _tasks_line(state))
        print("\n".join(where(state, change)))
        return 0, phase
    if state is not None:
        queued = {a["gate"] for a in ss.read_answers(root, change)}
        new = [g for g in sa._open_gates(state, client) if g["id"] not in queued and g["id"] not in printed]
        if new:
            _announce(new, "PENDING" if first else "QUESTION")
            printed.update(g["id"] for g in new)
            return 0, phase
    return None, phase


def _show_run(root: str, change: str, phase: str) -> None:
    """What `--once` says when nothing is pending: the run as it stands, read-only."""
    state = sa._read_state(ss.state_path(root, change))
    if state is None:
        print("no ship run for %r under %s" % (change, root))
        return
    print("RUNNING %s: phase %s; nothing pending for the owner" % (change, phase))
    print("tasks: %s" % _tasks_line(state))
    print("\n".join(where(state, change)))


def _stopped(change: str, phase: str) -> str:
    return ('STOPPED %s: the ship driver is not running (phase %s); resume it in the Orca tab '
            '"rein ship %s"' % (change, phase, change))


def run_watch(root: str, change: str, client: OrcaClient, once: bool = False,
              sleep: Callable[[float], None] = time.sleep,
              driver_alive: Optional[Callable[[str], bool]] = None, skip: frozenset = frozenset(),
              timeout: Optional[float] = None, clock: Callable[[], float] = time.monotonic) -> int:
    """Exit 0 once something was printed; 1 when `once` found nothing pending; 126 when `once`
    could not ask Orca. Without `timeout` the whole wait costs no model turn. With it, print
    WAITING when the window ends (for a host that cannot hold a long command). An unresolved
    liveness grace completes before returning WAITING: otherwise each new window
    would reset it forever. Probes retain their existing subprocess timeouts.

    Gate ids in `skip` (deferred by the owner) are never printed by this run. STOPPED needs the
    driver missing for DEAD_POLLS polls in a row once it was seen or its pid is in the state
    (STARTUP_GRACE_POLLS before), and a state file that is still being written counts as a live
    driver. `once` says STOPPED at once for a driver that recorded its pid and is gone."""
    root = os.path.abspath(root)
    if timeout is not None and (isinstance(timeout, bool) or not isinstance(timeout, (int, float))
                                or not 0 < timeout <= 300 or once):
        print("rein watch: --timeout must be > 0 and <= 300 seconds, without --once")
        return 2
    deadline = clock() + timeout if timeout is not None else None
    alive_here = driver_alive or (lambda c: _find_driver(c, root=root))
    state_file = ss.state_path(root, change)
    # A pid in the state proves a driver did start: its absence is a stop, not a slow start.
    dead_polls, seen, last_mtime = 0, bool(_recorded_pid(root, change)), _mtime(state_file)
    printed, first = set(skip), True
    while True:
        try:
            code, phase = _poll(root, change, client, printed, first)
            first = False
        except OrcaError as exc:
            if once:
                print("orca error %s: %s" % (exc.code, exc.message))
                return 126
            code, phase = None, "unknown"  # Orca may be restarting; keep waiting
        if code is not None:
            if phase != "done" and not alive_here(change):
                # A question only the driver can apply: say that nobody will, and how to bring it back.
                print("no `rein ship %s` driver is running: an answer is applied only once it runs again "
                      "(%s ship %s --root %s)" % (change, ss.REIN, change, shlex.quote(root)))
            return code
        if once:
            if seen and phase not in ("none", "unknown") and not alive_here(change):
                print(_stopped(change, phase))  # one look is enough to say so: it ran and is gone
                return 0
            _show_run(root, change, phase)
            return 1
        mtime = _mtime(state_file)
        if alive_here(change):
            seen, dead_polls = True, 0
        elif mtime is not None and mtime != last_mtime:
            dead_polls = 0  # something is still writing the state: the driver is at work
        else:
            dead_polls += 1
        last_mtime = mtime
        if dead_polls >= (DEAD_POLLS if seen else STARTUP_GRACE_POLLS):
            print(_stopped(change, phase))
            return 0
        if deadline is not None:
            remaining = deadline - clock()
            if remaining <= 0 and dead_polls == 0:
                print("WAITING %s: no unqueued, non-skipped question or completion observed (phase %s); "
                      "nothing to decide" % (change, phase), flush=True)
                return 0
            sleep(min(WATCH_POLL_SECONDS, remaining) if remaining > 0 else WATCH_POLL_SECONDS)
        else:
            sleep(WATCH_POLL_SECONDS)
