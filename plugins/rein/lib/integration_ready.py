"""Optional project-owned handoff from independent approval to integration."""

import json
import subprocess
from pathlib import Path

INTEGRATION_BRANCH = "refs/heads/develop"


def base_commit(root, ref):
    if not root or not ref:
        return ""
    try:
        return subprocess.check_output(
            ["git", "--no-replace-objects", "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}"],
            cwd=root, stderr=subprocess.DEVNULL, timeout=10, text=True,
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def integrated(root, base):
    tip = subprocess.check_output(
        ["git", "--no-replace-objects", "ls-remote", "--refs", "origin", INTEGRATION_BRANCH],
        cwd=root, stderr=subprocess.DEVNULL, timeout=10, text=True,
    ).split()
    if len(tip) != 2 or tip[1] != INTEGRATION_BRANCH or base_commit(root, tip[0]) != tip[0]:
        return False
    result = subprocess.run(
        ["git", "--no-replace-objects", "merge-base", "--is-ancestor", base, tip[0]],
        cwd=root, stderr=subprocess.DEVNULL, timeout=10,
    )
    return result.returncode == 0


def unchanged_file(root, base, name):
    relative = Path(name)
    if relative.is_absolute() or ".." in relative.parts:
        return None
    name = relative.as_posix()
    path = root / relative
    if path.resolve() != path or not path.is_file():
        return None
    entry = subprocess.check_output(
        ["git", "--no-replace-objects", "ls-tree", base, "--", name],
        cwd=root, stderr=subprocess.DEVNULL, timeout=10,
    )
    if not entry.startswith((b"100644 blob ", b"100755 blob ")):
        return None
    upstream = subprocess.check_output(
        ["git", "--no-replace-objects", "show", f"{base}:{name}"],
        cwd=root, stderr=subprocess.DEVNULL, timeout=10,
    )
    return upstream if path.read_bytes() == upstream else None


def resolve(root, base):
    """Use an already integrated handoff command and let its policy choose scope."""
    if not root or not base:
        return ()
    try:
        base = base_commit(root, base)
        if not base:
            return ()
        root = Path(root).resolve()
        config = unchanged_file(root, base, "flow.config.json")
        if config is None:
            return ()
        command = (json.loads(config).get("gate") or {}).get("integrationReady")
        if not isinstance(command, list) or not command or any(
            not isinstance(word, str) or not word or "\0" in word for word in command
        ):
            return ()
        scripts = [word for word in command if "/" in word]
        if not scripts or any(unchanged_file(root, base, word) is None for word in scripts):
            return ()
        if not integrated(root, base):
            return ()
        check = subprocess.run([*command, "eligible", base], cwd=root, timeout=30,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return tuple(command) if check.returncode == 0 else ()
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
        return ()


def enqueue(root, base, change, review_root, say):
    """Report an accepted handoff separately from an integrated change."""
    if not base:
        return True
    command = resolve(root, base)
    if not command:
        say("integration handoff pending: the approved handoff is unavailable")
        return False
    try:
        result = subprocess.run([*command, "enqueue", change, review_root], cwd=root, timeout=120,
                                capture_output=True, text=True)
    except (OSError, subprocess.SubprocessError) as error:
        say(f"integration handoff pending: {error}")
        return False
    if result.returncode:
        detail = (result.stderr or result.stdout).strip()[-400:]
        say(f"integration handoff pending: {detail or result.returncode}")
        return False
    say("approved change registered for candidate integration")
    return True
