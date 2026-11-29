"""A host-wide cap on live agent workers, across every `rein ship` run on this machine.

`ship.maxConcurrentWorkers` caps one plan's run; two plans shipped at once could each start that
many agents. Every live agent worker a driver starts holds one lease here, in the user's state dir
(`$REIN_STATE_DIR/workers`, else `${XDG_STATE_HOME:-~/.local/state}/rein/workers`), under an
exclusive `flock`: `{pid of the driver, key (change/task), change, repo, task, started}`. A lease
whose driver pid is gone is reclaimed by the next look. Only agent workers count: gates and suites
are admitted by the project's execution engine, not by this cap.

The cap is `ship.hostMaxWorkers` (default 4) from the plan root's flow.config, overridden by the
environment variable `REIN_HOST_MAX_WORKERS`; 0 = unlimited (nothing is recorded).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import time

try:
    import fcntl
except ImportError:  # not POSIX: no lock between processes
    fcntl = None

ENV_DIR = "REIN_STATE_DIR"
ENV_CAP = "REIN_HOST_MAX_WORKERS"
DEFAULT_CAP = 4


class LeaseError(Exception):
    """The registry could not be read or written: no slot can be vouched for."""


def state_dir(env=None) -> str:
    env = os.environ if env is None else env
    explicit = env.get(ENV_DIR)
    if explicit:
        return explicit
    base = env.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    return os.path.join(base, "rein")


def workers_dir(env=None) -> str:
    return os.path.join(state_dir(env), "workers")


def host_cap(configured, env=None) -> int:
    """`REIN_HOST_MAX_WORKERS` when it is a whole number >= 0, else `configured`, else the default."""
    env = os.environ if env is None else env
    raw = str(env.get(ENV_CAP) or "").strip()
    if raw.isdigit():
        return int(raw)
    if isinstance(configured, int) and not isinstance(configured, bool) and configured >= 0:
        return configured
    return DEFAULT_CAP


def pid_alive(pid: int) -> bool:
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # someone else's process: alive
    except (OSError, ValueError, TypeError):
        return False
    return True


class Registry:
    def __init__(self, directory: str = "", pid: int = 0, alive=pid_alive, clock=time.time):
        self.directory = directory or workers_dir()
        self.pid = pid or os.getpid()
        self.alive, self.clock = alive, clock

    @contextlib.contextmanager
    def _locked(self):
        try:
            os.makedirs(self.directory, exist_ok=True)
            fh = open(os.path.join(self.directory, ".lock"), "a")
        except OSError as exc:
            raise LeaseError("cannot open the host worker registry %s: %s" % (self.directory, exc)) from exc
        try:
            if fcntl is not None:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            yield
        finally:
            if fcntl is not None:
                with contextlib.suppress(OSError):
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            fh.close()

    def _name(self, key: str, pid: int = 0) -> str:
        digest = hashlib.sha256(("%d\0%s" % (pid or self.pid, key)).encode("utf-8")).hexdigest()[:24]
        return os.path.join(self.directory, "%d-%s.json" % (pid or self.pid, digest))

    def _live(self) -> list:
        """Every lease whose driver is alive; the others are removed (reclaimed). Under the lock."""
        out = []
        try:
            names = sorted(n for n in os.listdir(self.directory) if n.endswith(".json"))
        except OSError as exc:
            raise LeaseError("cannot list the host worker registry %s: %s" % (self.directory, exc)) from exc
        for name in names:
            path = os.path.join(self.directory, name)
            try:
                with open(path, encoding="utf-8") as fh:
                    lease = json.load(fh)
            except (OSError, ValueError):
                lease = None
            if not isinstance(lease, dict) or not self.alive(lease.get("pid")):
                with contextlib.suppress(OSError):
                    os.unlink(path)  # a dead driver's lease, or garbage: reclaimed
                continue
            out.append(lease)
        return out

    def _write(self, lease: dict) -> None:
        path = self._name(lease["key"])
        tmp = path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(lease, fh)
            os.replace(tmp, path)
        except OSError as exc:
            raise LeaseError("cannot write a host worker lease: %s" % exc) from exc

    def acquire(self, key: str, cap: int, **info) -> tuple:
        """`(True, holders)` when this driver holds `key` (already, or now); `(False, holders)` when
        `cap` live leases are held by others. `holders` are the live leases seen."""
        with self._locked():
            live = self._live()
            if any(lease.get("pid") == self.pid and lease.get("key") == key for lease in live):
                return True, live
            if cap > 0 and len(live) >= cap:
                return False, live
            lease = dict(info, key=key, pid=self.pid, started=self.clock())
            self._write(lease)
            return True, live + [lease]

    def register(self, key: str, **info) -> None:
        """Record a live worker this driver already has (adopted, resumed): counted, never refused."""
        with self._locked():
            if not any(lease.get("pid") == self.pid and lease.get("key") == key for lease in self._live()):
                self._write(dict(info, key=key, pid=self.pid, started=self.clock()))

    def release(self, key: str) -> None:
        with self._locked():
            with contextlib.suppress(OSError):
                os.unlink(self._name(key))

    def mine(self) -> list:
        with self._locked():
            return [lease["key"] for lease in self._live() if lease.get("pid") == self.pid]

    def live(self) -> list:
        with self._locked():
            return self._live()


def describe(holders: list, cap: int) -> str:
    """`n/N in use by: change/task (repo), ...`."""
    names = ", ".join("%s (%s)" % (h.get("key") or "?", h.get("repo") or "?") for h in holders[:8])
    more = " and %d more" % (len(holders) - 8) if len(holders) > 8 else ""
    return "%d/%d in use by: %s%s" % (len(holders), cap, names or "nobody", more)
