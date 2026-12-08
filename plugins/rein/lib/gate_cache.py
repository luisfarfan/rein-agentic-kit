"""What tree a check judged, and how long each check usually takes.

`snapshot` is the identity of a tree: HEAD plus the status, the tracked diff and every untracked
file's content, the contents of submodules (recursively: HEAD, diff, untracked of each) and of the
targets of tracked symlinks that resolve outside the root. Any edit, commit, new file or mode change
moves it, including an edit to a file git was told not to look at (`--assume-unchanged`, `--skip-worktree`).
Rein's own untracked state under `.rein/` is left out: writing ship state or a review must not move it. A
TRACKED file under `.rein/` is the project's and counts.

NOT part of the identity, and no attestation covers them: git-ignored files, the process
environment, installed toolchains and external services (docs/reference.md, "what an attestation
does not cover").

Stored outside the repo (`$REIN_CACHE_DIR`, else `$XDG_CACHE_HOME/rein`, else `~/.cache/rein`): the
duration history of each check's recent passes, which sizes the next run's timeout (gate_run.slot_budget).
There is no result cache: a check that is asked for is run.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
import tempfile
import time

import gitcmd

_IGNORED_PREFIX = ".rein/"
EXTERNAL_DIR_CAP = 2000  # files of an external symlinked directory hashed before it is called undeterminable


def cache_dir() -> str:
    explicit = os.environ.get("REIN_CACHE_DIR")
    if explicit:
        return explicit
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, "rein")


def _ours(path: str) -> bool:
    return path == ".rein" or path.startswith(_IGNORED_PREFIX)


def _file_digest(path: str) -> str:
    """What one path holds: a marker, a link's text, or a digest of a regular file's executable bit and bytes."""
    try:
        info = os.lstat(path)
    except OSError:
        return "<gone>"
    if os.path.islink(path):
        return "link:" + os.readlink(path)
    if os.path.isdir(path):
        return "<dir>"
    if not stat.S_ISREG(info.st_mode):
        return "<special>"  # a FIFO or a device: opening it would block
    h = hashlib.sha256(b"x" if info.st_mode & 0o111 else b"-")
    try:
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 16), b""):
                h.update(chunk)
    except OSError:
        return "<unreadable:%s>" % ("x" if info.st_mode & 0o111 else "-")
    return h.hexdigest()


NO_IDENTITY = ("the tree has no identity REIN can take: a repository inside it that git cannot read, or a link "
               "to a directory outside it with more than %d files" % EXTERNAL_DIR_CAP)


def _where(real: str, target: str) -> bytes:
    """A resolved path, relative to `target` when it is inside it (the same tree elsewhere hashes the same)."""
    inside = real == target or real.startswith(target + os.sep)
    return os.fsencode(os.path.relpath(real, target) if inside else real)


def _entry(h, *parts: bytes) -> None:
    """One entry of the identity, as a digest of its length-prefixed parts: whatever a file holds or a path is
    called, no entry can be read as the end of one and the start of the next."""
    entry = hashlib.sha256()
    for part in parts:
        entry.update(len(part).to_bytes(8, "big") + part)
    h.update(entry.digest())


def _external_digest(target: str) -> str:
    """The content of what an outside symlink points at: a file's bytes, or a directory's files; "" when
    it is too large to say (undeterminable), `<missing>` when it is not there. Links inside it are followed
    (each directory once): what a check loads through them is what is read here."""
    target = os.path.realpath(target)
    if os.path.isfile(target):
        return _file_digest(target)
    if not os.path.isdir(target):
        return "<missing>"
    h, seen, visited = hashlib.sha256(), 0, {target}
    for folder, names, files in os.walk(target, followlinks=True):
        kept = []
        for name in sorted(names):
            path = os.path.join(folder, name)
            real = os.path.realpath(path)
            # Every directory entry is named, with where it leads when it is a link: one that is not walked
            # (its target was read already) still says which directory it is.
            h.update(os.path.relpath(path, target).encode("utf-8", "replace") + b"/\0")
            if os.path.islink(path):  # its text, and where it ends up after every link on the way
                h.update(b"link:" + os.fsencode(os.readlink(path)) + b"\0" + _where(real, target) + b"\0")
            if real not in visited:  # a loop, or a second way into the same directory
                visited.add(real)
                kept.append(name)
        names[:] = kept
        for name in sorted(files):
            seen += 1
            if seen > EXTERNAL_DIR_CAP:
                return ""
            path = os.path.join(folder, name)
            h.update(os.path.relpath(path, target).encode("utf-8", "replace") + b"\0")
            real = os.path.realpath(path)
            if os.path.islink(path):
                h.update(b"link:" + os.fsencode(os.readlink(path)) + b"\0" + _where(real, target) + b"\0")
            h.update(_file_digest(real).encode("utf-8") + b"\0")
    return h.hexdigest()


def _is_repo_root(path: str) -> bool:
    top = gitcmd.out(path, "rev-parse", "--show-toplevel")
    return bool(top) and os.path.realpath(top.decode("utf-8", "replace").strip()) == os.path.realpath(path)


def snapshot(root: str):
    """`{"state", "head", "files"}` of `root`'s tree, or None when git cannot say. `files` maps each
    changed or untracked path to a digest of what it holds, so two snapshots can name the files that
    differ. `state` is built from entries of fixed size (`_entry`), one per path."""
    if gitcmd.out(root, "rev-parse", "--show-toplevel") is None:
        return None
    h = hashlib.sha256()
    head = gitcmd.out(root, "rev-parse", "HEAD")
    head_text = (head or b"unborn").strip().decode("utf-8", "replace")
    h.update(b"head:" + head_text.encode() + b"\n")
    status = gitcmd.out(root, "status", "--porcelain=v1", "-z", "--untracked-files=all")
    if status is None:
        return None
    # Only REIN's own UNTRACKED state is left out: a tracked file under `.rein/` is the project's code.
    kept = [e for e in status.split(b"\0")
            if e and not (e[:2] == b"??" and _ours(e[3:].decode("utf-8", "replace")))]
    h.update(b"status:" + hashlib.sha256(b"\0".join(kept)).digest())
    diff = gitcmd.out(root, "diff", "HEAD", "--binary") if head else gitcmd.out(root, "diff", "--cached", "--binary")
    names = (gitcmd.out(root, "diff", "HEAD", "--name-only", "-z") if head else
             gitcmd.out(root, "diff", "--cached", "--name-only", "-z"))
    untracked = gitcmd.out(root, "ls-files", "--others", "--exclude-standard", "-z")
    staged = gitcmd.out(root, "ls-files", "--stage", "-z")
    flagged = gitcmd.out(root, "ls-files", "-v", "-z")
    if None in (diff, names, untracked, staged, flagged):
        return None
    h.update(b"diff:" + hashlib.sha256(diff).digest())
    files = {}
    for rel in sorted({n.decode("utf-8", "replace") for n in names.split(b"\0") if n}):
        files[rel] = _file_digest(os.path.join(root, rel))
    # `git update-index --assume-unchanged` (a lower-case tag) and `--skip-worktree` (S) tell git not to look
    # at a file, so neither status nor diff shows an edit to it: its content is read here instead.
    for entry in sorted(e for e in flagged.split(b"\0") if e[:1].islower() or e[:1] == b"S"):
        name = entry[2:].decode("utf-8", "replace")
        files[name] = _file_digest(os.path.join(root, name))
        _entry(h, b"flagged", entry[2:], files[name].encode())
    real_root = os.path.realpath(root)
    for rel in sorted(p for p in untracked.split(b"\0") if p):
        name = rel.decode("utf-8", "replace")
        if _ours(name):
            continue
        path = os.path.join(root, name)
        try:
            if os.path.islink(path):  # the link itself, as git stores it: its target may be a device
                target = os.path.realpath(path)
                # Its text, and where it ends up whatever links it passes on the way: one outside the tree can
                # be retargeted between two directories inside it without this link's text changing.
                parts = [b"link", os.fsencode(os.readlink(path)), _where(target, real_root)]
                if os.path.commonpath([real_root, target]) != real_root:
                    digest = _external_digest(target)  # what it reaches outside the tree, as for a tracked link
                    if not digest:
                        return None
                    parts += [b"external", digest.encode()]
            elif os.path.isdir(path):
                # git lists an untracked directory as one entry only when it is a repository of its own (a
                # clone dropped into the tree): its files are code the checks may load, so its own state counts.
                nested = snapshot(path.rstrip("/")) if _is_repo_root(path.rstrip("/")) else None
                if not nested:
                    return None  # a repository git cannot read: no attestation is better than a fixed word
                _entry(h, b"untracked", rel, b"nested", nested["state"].encode())
                files.update({name.rstrip("/") + "/" + k: v for k, v in nested["files"].items()})
                files[name.rstrip("/") + "/HEAD"] = nested["head"]
                continue
            else:
                # Its bytes and its executable bit: a chmod leaves the bytes and `?? name` as they were, and
                # changes what a check can run. A FIFO or a device is named, never opened.
                parts = [b"file", _file_digest(path).encode()]
        except OSError:
            parts = [b"unreadable"]
        _entry(h, b"untracked", rel, *parts)
        files[name] = _file_digest(path)
    for entry in sorted(e for e in staged.split(b"\0") if e):
        meta, _, raw = entry.partition(b"\t")
        mode, name = meta.split(b" ")[0], raw.decode("utf-8", "replace")
        path = os.path.join(root, name)
        if mode == b"160000":  # a submodule: its HEAD is in the diff, its content is not
            nested = snapshot(path) if os.path.isdir(path) and _is_repo_root(path) else None
            _entry(h, b"submodule", raw, (nested["state"] if nested else "<uninitialised>").encode())
            if nested:
                files.update({name + "/" + k: v for k, v in nested["files"].items()})
        elif mode == b"120000" or os.path.islink(path):
            # A tracked symlink, or a tracked path that is a link in the working tree only: the link text is
            # in the diff (or in the hidden file's digest), what it reaches is not.
            target = os.path.realpath(path)
            _entry(h, b"to", raw, _where(target, real_root))
            if os.path.commonpath([real_root, target]) != real_root:
                digest = _external_digest(target)
                if not digest:
                    return None  # too large to read: no attestation is better than a guess
                _entry(h, b"external", raw, digest.encode())
                files[name] = "external:" + digest
    return {"state": h.hexdigest(), "head": head_text, "files": files}


def tree_state(root: str) -> str:
    """A hash of everything that can change a check's result in `root`, or "" when git cannot say."""
    snap = snapshot(root)
    return snap["state"] if snap else ""


def changed_between(before: dict, after: dict) -> list:
    """The paths whose content differs between two snapshots (`HEAD` when the commit moved)."""
    names = sorted(p for p in set(before["files"]) | set(after["files"])
                   if before["files"].get(p) != after["files"].get(p))
    return (["HEAD"] if before["head"] != after["head"] else []) + names


def is_git(root: str) -> bool:
    return gitcmd.out(root, "rev-parse", "--show-toplevel") is not None


# -- history: the recent passing durations of each check, per repo -----------

HISTORY_KEEP = 5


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


def _history_path(repo: str, label: str, command: str) -> str:
    digest = hashlib.sha256(json.dumps([repo, label, command]).encode("utf-8")).hexdigest()[:24]
    return os.path.join(cache_dir(), "history", digest + ".json")


def recent_passes(repo: str, label: str, command: str) -> list:
    """The last passing durations (seconds) of this repo's check and configured command, oldest first."""
    try:
        with open(_history_path(repo, label, command), encoding="utf-8") as fh:
            values = json.load(fh).get("seconds")
    except (OSError, ValueError, AttributeError):
        return []
    if not isinstance(values, list):
        return []
    return [float(v) for v in values if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0]


def last_pass_at(repo: str, label: str, command: str) -> float:
    """When the check's last pass was recorded (epoch seconds), 0.0 when none is. Read-only."""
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
