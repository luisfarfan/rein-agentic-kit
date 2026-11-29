"""A host-wide cap on live agent workers, across every `rein ship` run on this machine.

`ship.maxConcurrentWorkers` caps one plan's run; two plans shipped at once could each start that
many agents. Every live agent worker a driver starts holds one lease here, in the user's state dir
(`$REIN_STATE_DIR/workers`, else `${XDG_STATE_HOME:-~/.local/state}/rein/workers`), under an
exclusive `flock`: `{owner, pid, process start, key (change/task), change, repo, task, started}`.
A driver is alive while it holds the `flock` on its own `owner-*.lock` file, kept for its whole
lifetime: the kernel releases it when the process ends, however it ends, so a reused pid never keeps
a dead driver's lease. A lease whose owner lock is free is reclaimed by the next look.

Limit: a crashed driver's leases are reclaimed at once, while the Orca agents it started may still
run until the owner resumes that run; the resumed driver records a lease again for every task its
state (checked against Orca's worker list) still shows live, without asking for a slot.

Only agent workers count: gates and suites are admitted by the project's execution engine, not by
this cap.

The cap is `ship.hostMaxWorkers` (default 4) from the plan root's flow.config, overridden by the
environment variable `REIN_HOST_MAX_WORKERS`; 0 = unlimited (nothing is recorded).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import time
import uuid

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
    """For a lease written before owner locks existed: a pid that answers signal 0."""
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
    def __init__(self, directory: str = "", pid: int = 0, clock=time.time):
        self.directory = directory or workers_dir()
        self.pid = pid or os.getpid()
        self.clock = clock
        self.process_started = clock()
        self.owner = "owner-%d-%s.lock" % (self.pid, uuid.uuid4().hex[:12])
        self._owner_fh = None

    def close(self) -> None:
        """Give up this driver's owner lock (its process ending does the same): its leases are free."""
        if self._owner_fh is not None:
            with contextlib.suppress(OSError):
                self._owner_fh.close()
            self._owner_fh = None
        with contextlib.suppress(OSError):
            os.unlink(os.path.join(self.directory, self.owner))

    def _hold_owner(self) -> None:
        if self._owner_fh is not None or fcntl is None:
            return
        try:
            fh = open(os.path.join(self.directory, self.owner), "a")
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise LeaseError("cannot hold this driver's lock in %s: %s" % (self.directory, exc)) from exc
        self._owner_fh = fh

    def _owner_alive(self, lease: dict) -> bool:
        owner = lease.get("owner")
        if not owner:
            return pid_alive(lease.get("pid"))  # an older lease
        if owner == self.owner:
            return self._owner_fh is not None or fcntl is None
        path = os.path.join(self.directory, os.path.basename(str(owner)))
        if fcntl is None:
            return os.path.exists(path)
        try:
            fh = open(path, "r")
        except OSError:
            return False
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True  # its driver holds it
        except OSError:
            return False
        else:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            with contextlib.suppress(OSError):
                os.unlink(path)  # nobody holds it: that driver is gone
            return False
        finally:
            fh.close()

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
            self._hold_owner()
            yield
        finally:
            if fcntl is not None:
                with contextlib.suppress(OSError):
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            fh.close()

    def _name(self, key: str) -> str:
        digest = hashlib.sha256(("%s\0%s" % (self.owner, key)).encode("utf-8")).hexdigest()[:24]
        return os.path.join(self.directory, "%d-%s.json" % (self.pid, digest))

    def _mine(self, lease: dict) -> bool:
        return lease.get("owner") == self.owner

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
            if not isinstance(lease, dict) or not self._owner_alive(lease):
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

    def _lease(self, key: str, info: dict) -> dict:
        return dict(info, key=key, owner=self.owner, pid=self.pid, process_started=self.process_started,
                    started=self.clock())

    def acquire(self, key: str, cap: int, **info) -> tuple:
        """`(True, holders)` when this driver holds `key` (already, or now); `(False, holders)` when
        `cap` live leases are held. `holders` are the live leases seen."""
        with self._locked():
            live = self._live()
            if any(self._mine(lease) and lease.get("key") == key for lease in live):
                return True, live
            if cap > 0 and len(live) >= cap:
                return False, live
            lease = self._lease(key, info)
            self._write(lease)
            return True, live + [lease]

    def register(self, key: str, **info) -> None:
        """Record a live worker this driver already has (adopted, resumed): counted, never refused."""
        with self._locked():
            if not any(self._mine(lease) and lease.get("key") == key for lease in self._live()):
                self._write(self._lease(key, info))

    def release(self, key: str) -> None:
        with self._locked():
            with contextlib.suppress(OSError):
                os.unlink(self._name(key))

    def mine(self) -> list:
        with self._locked():
            return [lease["key"] for lease in self._live() if self._mine(lease)]

    def live(self) -> list:
        with self._locked():
            return self._live()


def describe(holders: list, cap: int) -> str:
    """`n/N in use by: change/task (repo), ...`."""
    holders = sorted(holders, key=lambda h: (float(h.get("started") or 0), str(h.get("key") or "")))
    names = ", ".join("%s (%s)" % (h.get("key") or "?", h.get("repo") or "?") for h in holders[:8])
    more = " and %d more" % (len(holders) - 8) if len(holders) > 8 else ""
    return "%d/%d in use by: %s%s" % (len(holders), cap, names or "nobody", more)
