"""Gate results keyed by what was tested, so the same state is never tested twice.

On one change the same suite ran 20-30 times, often on a commit that had just
passed: the worker's last run, the task gate, the pre-audit gate, the auditor.
A slot that PASSED is stored under

    (worktree, tree state, slot, exact command, gate env)

where the tree state is HEAD plus hashes of `git status --porcelain`, the
tracked diff against HEAD and every untracked file's content. Any edit, commit
or new file changes the key. Rein's own `.rein/` is left out: writing ship state
or a review must not invalidate a gate.

Only passes are stored. A failure, a timeout or a setup problem is a fact about
one moment (a contended database, a missing tool) and must be seen again.

In a repo with `gate.execution` the cache is off unless the repo opts in with
`gate.execution.cache: true`. Then the key also holds what the tree cannot attest: the
execution engine a slot runs under (runner argv, its executable and the scripts it
names, profile, queue budget), the tools the command starts (their path, size and
mtime on the gate env's PATH) and the declared `gate.cacheInputs`: `files` (globs of
git-ignored inputs, hashed) and `versions` (commands whose output is hashed). A governed
pass is stored only when the engine's report says it completed (`passed`, exit 0) and it
is not a reuse of unknown provenance. Still NOT attested: ignored inputs nobody declared,
the toolchain behind a wrapper (`mise run`, `pnpm`) unless a `versions` command shows it,
modules the runner script imports, and the state of external services (databases, APIs).

Run evidence (`rein gate --run-evidence <dir>`, which `rein ship` passes) is the same key kept in
a directory of one ship run, for at most RUN_EVIDENCE_MAX_AGE: it lets a repo with `gate.execution`
reuse a pass inside that run (the driver's gate, then the auditor's) without the global cache.

Stored outside the repo (`$REIN_CACHE_DIR`, else `$XDG_CACHE_HOME/rein`, else
`~/.cache/rein`): the gate never writes under the root it checks. A directory
git cannot read has no state, so nothing is cached for it.

The same directory keeps each slot's recent passing durations (`history`), which
size the next run's timeout (gate_run.slot_budget).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import time

_IGNORED_PREFIX = ".rein/"
MAX_AGE_SECONDS = 14 * 24 * 3600
RUN_EVIDENCE_MAX_AGE = 6 * 3600  # a ship run's own evidence: a pass reused only within that run


def cache_dir() -> str:
    explicit = os.environ.get("REIN_CACHE_DIR")
    if explicit:
        return explicit
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, "rein")


def _git(root: str, *args: str):
    try:
        proc = subprocess.run(["git", "-C", root, *args], capture_output=True)
    except (OSError, subprocess.SubprocessError):
        return None
    return proc.stdout if proc.returncode == 0 else None


def _ours(path: str) -> bool:
    return path == ".rein" or path.startswith(_IGNORED_PREFIX)


def tree_state(root: str) -> str:
    """A hash of everything that can change a check's result in `root`, or "" when git cannot say."""
    top = _git(root, "rev-parse", "--show-toplevel")
    if top is None:
        return ""
    h = hashlib.sha256()
    head = _git(root, "rev-parse", "HEAD")
    h.update(b"head:" + (head or b"unborn").strip() + b"\n")
    status = _git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all")
    if status is None:
        return ""
    entries = [e for e in status.split(b"\0") if e]
    kept = [e for e in entries if not _ours(e[3:].decode("utf-8", "replace"))]
    h.update(b"status:" + hashlib.sha256(b"\0".join(kept)).digest())
    diff = _git(root, "diff", "HEAD", "--binary", "--", ".", ":(exclude).rein") if head else \
        _git(root, "diff", "--cached", "--binary")
    if diff is None:
        return ""
    h.update(b"diff:" + hashlib.sha256(diff).digest())
    untracked = _git(root, "ls-files", "--others", "--exclude-standard", "-z")
    if untracked is None:
        return ""
    for rel in sorted(p for p in untracked.split(b"\0") if p):
        name = rel.decode("utf-8", "replace")
        if _ours(name):
            continue
        h.update(b"untracked:" + rel + b"\0")
        try:
            with open(os.path.join(root, name), "rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 16), b""):
                    h.update(chunk)
        except OSError:
            h.update(b"<unreadable>")
    return h.hexdigest()


_SEGMENT = re.compile(r"&&|\|\||[;|&()]")
_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_WRAPPERS = {"env", "exec", "command", "time", "nice", "nohup", "cd", "then", "do", "if", "!"}


def _file_identity(path: str, content: bool = False) -> str:
    """`realpath:size:mtime_ns`, or the content hash with `content` (a script the engine runs)."""
    try:
        real = os.path.realpath(path)
        if content:
            with open(real, "rb") as fh:
                return "%s:sha256=%s" % (real, hashlib.sha256(fh.read()).hexdigest())
        info = os.stat(real)
        return "%s:%d:%d" % (real, info.st_size, info.st_mtime_ns)
    except OSError:
        return "%s:<missing>" % path


def tool_fingerprint(command: str, env: dict = None, root: str = "", scripts: bool = False) -> str:
    """What a shell command runs, beyond the tree: the executable each of its segments starts with
    (resolved on the gate env's PATH, else relative to `root`), by path, size and mtime -- an upgraded
    or swapped tool changes it. With `scripts`, also every existing file it names, by content (the
    engine's own scripts, which may live outside the repo)."""
    path = (env or {}).get("PATH") or os.environ.get("PATH", "")
    found = []

    def at(word):
        return word if os.path.isabs(word) or not root else os.path.join(root, word)

    for segment in _SEGMENT.split(command or ""):
        try:
            words = shlex.split(segment)
        except ValueError:
            words = segment.split()
        words = [w for w in words if not _ASSIGNMENT.match(w)]
        while words and words[0] in _WRAPPERS:
            words = words[1:]
        if not words:
            continue
        head = words[0]
        resolved = at(head) if os.sep in head else shutil.which(head, path=path)
        found.append("%s=%s" % (head, _file_identity(resolved) if resolved else "<not found>"))
        if scripts:
            for word in words[1:]:
                if os.sep in word and os.path.isfile(at(word)):
                    found.append("%s=%s" % (word, _file_identity(at(word), content=True)))
    return "\n".join(found)


def engine_identity(admitted, root: str = "", env: dict = None) -> str:
    """The execution engine a governed slot runs under: its runner argv (its executable by path and
    mtime, the scripts it names by content), profile and queue budget. "" for an ungoverned slot."""
    if admitted is None:
        return ""
    runner = " ".join(shlex.quote(w) for w in admitted.runner) if admitted.runner else "<command-owned report>"
    parts = ["profile=%s" % admitted.profile, "queue=%g" % admitted.queue_seconds, "runner=%s" % runner]
    if admitted.runner:
        parts.append(tool_fingerprint(runner, env, root, scripts=True))
    return "\n".join(parts)


CACHE_INPUT_FILE_CAP = 1 << 20  # declared input files larger than this are keyed by size and mtime
VERSION_TIMEOUT = 30


def _cache_inputs(resolved) -> dict:
    declared = ((resolved or {}).get("gate") or {}).get("cacheInputs")
    return declared if isinstance(declared, dict) else {}


def declared_inputs_fingerprint(resolved, root: str):
    """A digest of `gate.cacheInputs.files` (repo-relative globs, the git-ignored inputs a check
    reads: `.env.test`, `node_modules/.modules.yaml`, generated code): every matching file's path,
    size, mtime and, up to 1 MiB, content. "" when none is declared; None when a glob is invalid."""
    globs = _cache_inputs(resolved).get("files") or []
    if not isinstance(globs, list) or not all(isinstance(g, str) and g and not os.path.isabs(g)
                                              and ".." not in g.split("/") for g in globs):
        return None
    if not globs:
        return ""
    import glob as _glob
    h = hashlib.sha256()
    for pattern in sorted(globs):
        h.update(b"glob:" + pattern.encode("utf-8") + b"\0")
        for path in sorted(_glob.glob(os.path.join(root, pattern), recursive=True)):
            if not os.path.isfile(path):
                continue
            rel = os.path.relpath(path, root)
            try:
                info = os.stat(path)
                h.update(("%s:%d:%d\0" % (rel, info.st_size, info.st_mtime_ns)).encode("utf-8"))
                if info.st_size <= CACHE_INPUT_FILE_CAP:
                    with open(path, "rb") as fh:
                        h.update(hashlib.sha256(fh.read()).digest())
            except OSError:
                h.update(("%s:<unreadable>\0" % rel).encode("utf-8"))
    return h.hexdigest()


def version_fingerprint(resolved, root: str, env: dict = None):
    """A digest of what `gate.cacheInputs.versions` (commands such as `node --version`, `mise ls
    --current`) print, run in `root` with the gate env: the toolchain behind wrappers that the
    command's own executable does not show. "" when none is declared; None when one fails."""
    commands = _cache_inputs(resolved).get("versions") or []
    if not isinstance(commands, list) or not all(isinstance(c, str) and c.strip() for c in commands):
        return None
    if not commands:
        return ""
    h = hashlib.sha256()
    for command in commands:
        try:
            proc = subprocess.run(command, shell=True, cwd=root, capture_output=True, timeout=VERSION_TIMEOUT,
                                  env={**os.environ, **(env or {})})
        except (OSError, subprocess.SubprocessError):
            return None
        if proc.returncode != 0:
            return None
        h.update(command.encode("utf-8") + b"\0" + proc.stdout + b"\0")
    return h.hexdigest()


def storable_execution_pass(entry: dict) -> str:
    """"" when a governed slot's pass may be stored, else why not: only a run the engine reports
    completed (`passed`, exit 0), and never a reuse whose provenance the report does not give."""
    if (entry or {}).get("outcome") != "ok":
        return "not a pass"
    if entry.get("executionState") != "passed" or entry.get("exitCode") != 0:
        return "the execution report does not say passed with exit 0"
    if entry.get("reusedEvidence") and not entry.get("evidenceKey"):
        return "a reuse of unknown provenance"
    return ""


def env_digest(env: dict) -> str:
    """A digest of a gate environment (names and values), so a report can be bound to it without
    writing the values anywhere."""
    canonical = json.dumps(sorted((str(k), str(v)) for k, v in (env or {}).items()), separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def key(root: str, state: str, slot: str, command: str, env: dict) -> str:
    canonical = json.dumps([os.path.realpath(root), state, slot, command, sorted((env or {}).items())],
                           separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _path(root: str, k: str, store: str = "") -> str:
    folder = hashlib.sha256(os.path.realpath(root).encode("utf-8")).hexdigest()[:16]
    return os.path.join(store or cache_dir(), "gate", folder, k + ".json")


def _write(path: str, data: dict) -> None:
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".tmp.", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def get(root: str, k: str, store: str = "", max_age=None):
    """The stored passing result for key `k`, or None. `store` is an explicit directory (a run's
    evidence) instead of the global cache; `max_age` (seconds) replaces MAX_AGE_SECONDS."""
    path = _path(root, k, store)
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("outcome") != "ok":
        return None
    if time.time() - float(data.get("storedAt") or 0) > (MAX_AGE_SECONDS if max_age is None else max_age):
        return None
    return data


def put(root: str, k: str, result: dict, store: str = "") -> None:
    """Store a PASS. Anything else is refused: only a pass may stand in for a run."""
    if (result or {}).get("outcome") != "ok":
        return
    try:
        _write(_path(root, k, store), {**result, "storedAt": time.time()})
    except OSError:
        pass  # a cache that cannot be written only costs a rerun


# -- history: the recent passing durations of each slot, per repo -----------

HISTORY_KEEP = 5


def is_git(root: str) -> bool:
    return _git(root, "rev-parse", "--show-toplevel") is not None


def _history_path(repo: str, label: str, command: str) -> str:
    digest = hashlib.sha256(json.dumps([repo, label, command]).encode("utf-8")).hexdigest()[:24]
    return os.path.join(cache_dir(), "history", digest + ".json")


def recent_passes(repo: str, label: str, command: str) -> list:
    """The last passing durations (seconds) of this repo's slot and configured command, oldest first."""
    try:
        with open(_history_path(repo, label, command), encoding="utf-8") as fh:
            values = json.load(fh).get("seconds")
    except (OSError, ValueError, AttributeError):
        return []
    if not isinstance(values, list):
        return []
    return [float(v) for v in values if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0]


def last_pass_at(repo: str, label: str, command: str) -> float:
    """When the slot's last pass was recorded (epoch seconds), 0.0 when none is. Read-only."""
    try:
        with open(_history_path(repo, label, command), encoding="utf-8") as fh:
            at = json.load(fh).get("at")
    except (OSError, ValueError, AttributeError):
        return 0.0
    return float(at) if isinstance(at, (int, float)) and not isinstance(at, bool) and at > 0 else 0.0


def record_pass(repo: str, label: str, command: str, seconds: float) -> None:
    kept = (recent_passes(repo, label, command) + [float(seconds)])[-HISTORY_KEEP:]
    try:
        _write(_history_path(repo, label, command), {"seconds": kept, "at": time.time()})
    except OSError:
        pass
