"""`rein done <change>` and `rein quick close`: remove what is integrated, keep everything else.

The rule above all: a worktree is removed only when it is clean AND everything it has beyond
`origin/<base>` is already in there: merging its tip into `origin/<base>` changes nothing
(so merge commits, squash merges and rebases are judged by content), or, only when git has no
merge-tree, every commit of a merge-free history is exactly one upstream. Any doubt -- a dirty tree, an unmerged commit, a base that cannot be
fetched -- blocks the WHOLE operation: nothing is removed and the reasons are printed.
"""

from __future__ import annotations

import datetime
import contextlib
import filecmp
import fnmatch
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import tempfile
from typing import Callable, Optional

import detect as _detect
import gate as _gate
import gate_cache as _cache
import gate_env as _gate_env
import gate_log as _gate_log
import integration_ready as _ready
import orca_client as oc
import quick
import quick_driver as qd
import ship_state as ss
import ship_watch as sw
from orca_client import OrcaClient, OrcaError


def _repos_by_name(client: OrcaClient) -> dict:
    try:
        listed = client.repo_list().get("repos")
    except OrcaError:
        return {}
    return {str(r.get("displayName")): r for r in listed or [] if isinstance(r, dict)}


def _integration_name(path: str, git: Callable[..., tuple]) -> tuple:
    """`(branch, why)`: the project's integration branch as `integration_ready.resolve_branch` decides it,
    for a worktree being closed. The branch checked out in a worktree is its own, never the project's, so
    that rule is not used here ("" with the reason)."""
    decided = _ready.resolve_branch(path, git=git, with_ref=False)
    if decided["name"] and decided["source"] == "current":
        return "", ("the project declares no integration branch and the remote names none; "
                    "declare gate.integrationBranch")
    return decided["name"], decided["reason"]


def _base_name(repo: Optional[dict], git: Callable[..., tuple], path: str) -> tuple:
    """`(base branch, why not)` a worktree was branched from: Orca's worktreeBaseRef, else the integration branch."""
    ref = str((repo or {}).get("worktreeBaseRef") or "")
    if ref:
        return (ref[len("origin/"):] if ref.startswith("origin/") else ref), ""
    return _integration_name(path, git)


IGNORED_OK = ("node_modules", ".rein", "dist", "build", ".angular", "__pycache__", ".venv", "coverage",
              ".claude", ".codegraph", ".ruff_cache", ".pytest_cache", ".mypy_cache", ".cursor", ".turbo",
              ".nx", ".next", ".parcel-cache", ".mcp.json",
              # operating-system junk
              ".DS_Store", ".AppleDouble", ".Spotlight-V100", ".Trashes", ".fseventsd", ".TemporaryItems",
              "Thumbs.db", "ehthumbs.db", "Desktop.ini", "desktop.ini", "$RECYCLE.BIN", ".directory")


def _is_junk(name: str) -> bool:
    parts = name.strip("/").split("/")
    return any(part in IGNORED_OK for part in parts) or parts[-1].startswith("._")


def _short_branch(name: str) -> str:
    name = (name or "").strip()
    return name[len("refs/heads/"):] if name.startswith("refs/heads/") else name


def orca_rows(client: OrcaClient) -> dict:
    """`{realpath: row}` of `orca worktree list`; empty when Orca cannot say."""
    try:
        listed = client.worktree_list().get("worktrees")
    except OrcaError:
        return {}
    return {os.path.realpath(str(w["path"])): w for w in listed or [] if isinstance(w, dict) and w.get("path")}


def is_main_worktree(path: str, row: Optional[dict], git: Callable[..., tuple]) -> bool:
    """Orca's `isMainWorktree`, or git's own answer: a main checkout's git dir IS the common dir."""
    if (row or {}).get("isMainWorktree") is True:
        return True
    code1, gd = git(path, "rev-parse", "--git-dir")
    code2, cd = git(path, "rev-parse", "--git-common-dir")
    if code1 != 0 or code2 != 0:
        return True  # cannot tell: never treat it as removable
    return os.path.realpath(os.path.join(path, gd.strip())) == os.path.realpath(os.path.join(path, cd.strip()))


def branch_of(path: str, row: Optional[dict], git: Callable[..., tuple]) -> str:
    named = _short_branch(str((row or {}).get("branch") or ""))
    if named:
        return named
    code, out = git(path, "symbolic-ref", "--quiet", "--short", "HEAD")
    return out.strip() if code == 0 else ""


def _main_checkout(path: str, git: Callable[..., tuple]) -> str:
    """The repo's main checkout (parent of the common git dir); "" when it cannot be told."""
    code, out = git(path, "rev-parse", "--git-common-dir")
    if code != 0 or not out.strip():
        return ""
    common = os.path.realpath(os.path.join(path, out.strip()))
    return os.path.dirname(common) if os.path.basename(common) == ".git" else ""


def _same_as_main(main: str, path: str, name: str) -> bool:
    """Byte-identical to the same relative path in the main checkout (contents are never printed)."""
    if not main or name.endswith("/") or os.path.realpath(main) == os.path.realpath(path):
        return False
    theirs = os.path.join(main, name)
    try:
        return os.path.isfile(theirs) and filecmp.cmp(os.path.join(path, name), theirs, shallow=False)
    except OSError:
        return False


def regenerable_patterns(*roots: str) -> list:
    """`gate.regenerable` of each root's flow.config.json: gitignored files a setup regenerates."""
    out = []
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        declared = (_detect.resolve(root, facts=False).get("gate") or {}).get("regenerable")
        if isinstance(declared, list):
            out += [p.strip() for p in declared if isinstance(p, str) and p.strip()]
    return out


def _regenerable(name: str, patterns: list) -> bool:
    """`name` (repo-relative, a directory ends in "/") matches a pattern; "dir/" covers its files."""
    bare = name.rstrip("/")
    for pattern in patterns:
        pattern = pattern[2:] if pattern.startswith("./") else pattern
        folder = pattern.rstrip("/")
        if fnmatch.fnmatch(bare, folder) or bare.startswith(folder + "/"):
            return True
    return False


def _ignored_files(path: str, git: Callable[..., tuple], regenerable: tuple = ()) -> list:
    # -z: names come back verbatim (no C-quoting of spaces or non-ASCII bytes)
    code, out = git(path, "status", "--porcelain", "-z", "--ignored", "--untracked-files=all")
    main = _main_checkout(path, git)
    patterns = regenerable_patterns(path) + list(regenerable)
    found = []
    for entry in out.split("\0") if code == 0 else []:
        if not entry.startswith("!! "):
            continue
        name = entry[3:]
        if _is_junk(name) or _same_as_main(main, path, name) or _regenerable(name, patterns):
            continue
        found.append(name)
    return found


def _resolve_base(path: str, base: str, git: Callable[..., tuple], fetch: Callable[[str, str], tuple],
                  fallback: bool, notes: list) -> tuple:
    """`(base to compare against, "")` or `("", why)`. With `fallback`, a base that is not on the
    remote (a local ship branch) is replaced by the project's integration branch, and the notes say so."""
    code, why = fetch(path, base)
    if code == 0 and qd._ref_exists(git, path, "refs/remotes/origin/" + base):
        return base, ""
    if fallback:
        other = _integration_name(path, git)[0]
        if other and other != base and fetch(path, other)[0] == 0 and \
                qd._ref_exists(git, path, "refs/remotes/origin/" + other):
            notes.append("origin/%s is not on the remote; checked against origin/%s instead" % (base, other))
            return other, ""
    return "", "cannot fetch origin/%s to verify it: %s" % (base, why or "no such remote branch")


def check_worktree(path: str, base: str, git: Callable[..., tuple], fetch: Callable[[str, str], tuple],
                   base_sha: str = "", branch: str = "", warnings: Optional[list] = None,
                   fallback: bool = False, notes: Optional[list] = None, regenerable: tuple = ()) -> str:
    """"" when `path` is clean and integrated into `origin/<base>`, else the reason it is not.

    Both HEAD and `branch` (the one Orca deletes with the worktree) must be integrated; a
    detached HEAD with no known branch cannot be vouched for. Gitignored files that would be
    lost (`.env` ...) are appended to `warnings` -- only for an integrated worktree, since a
    kept one loses nothing; pass `warnings=None` when the checkout will not be removed. Files
    matching `gate.regenerable` (the worktree's own, plus `regenerable`) are not a loss.
    """
    code, porcelain = git(path, "status", "--porcelain", "--untracked-files=all")
    if code != 0:
        return "cannot read its git status"
    if qd._is_dirty(porcelain):
        return "uncommitted changes"
    if not branch:
        return "detached HEAD and no known branch: cannot tell what would be lost"
    base, why = _resolve_base(path, base, git, fetch, fallback, notes if notes is not None else [])
    if not base:
        return why
    if base_sha:  # a quick record with no commits beyond its base has nothing to keep
        tips = {git(path, "rev-parse", "--verify", "--quiet", ref)[1].strip()
                for ref in ("HEAD", "refs/heads/" + branch)}
        if tips == {base_sha}:
            return _integrated(path, git, warnings, regenerable)
    for ref in ("HEAD", "refs/heads/" + branch):
        why = integration_gap(path, "origin/" + base, ref, git)
        if why:
            return why
    return _integrated(path, git, warnings, regenerable)


def _integrated(path: str, git: Callable[..., tuple], warnings: Optional[list], regenerable: tuple = ()) -> str:
    if warnings is not None:
        warnings.extend((path, name) for name in _ignored_files(path, git, regenerable))
    return ""


def integration_gap(path: str, upstream: str, ref: str, git: Callable[..., tuple]) -> str:
    """"" when everything `ref` holds is already in `upstream`, else why not.

    The rule is about content, so merge commits (which `git cherry` never looks at), squash
    merges and a base merged into the branch are all judged alike: `ref` is integrated when
    merging it into `upstream` would leave `upstream`'s tree exactly as it is
    (`git merge-tree --write-tree`, git >= 2.38). When merge-tree can answer, its answer is
    final. Without it, a history with merge commits blocks, and a plain history is accepted only
    when every commit is EXACTLY (`patch-id --verbatim`, whitespace included) one upstream.
    """
    code, out = git(path, "rev-list", "--merges", "--count", "%s..%s" % (upstream, ref))
    if code != 0:
        return "cannot compare %s with %s" % (ref, upstream)
    merges = int(out.strip() or "0")
    code, out = git(path, "merge-tree", "--write-tree", "--no-messages", upstream, ref)
    if code in (0, 1):
        tree = out.split()[0] if code == 0 and out.split() else ""
        code2, base_tree = git(path, "rev-parse", "--verify", "--quiet", upstream + "^{tree}")
        if code2 == 0 and tree and tree == base_tree.strip():
            return ""
        return _content_differs(path, upstream, ref, tree, git)
    if merges:
        return ("cannot verify the %d merge commit(s) of %s against %s: `git merge-tree "
                "--write-tree` failed (it needs git >= 2.38)" % (merges, ref, upstream))
    code, out = git(path, "cherry", upstream, ref)
    if code != 0:
        return "cannot compare %s with %s" % (ref, upstream)
    unmerged = [ln for ln in out.splitlines() if ln.startswith("+")]
    if unmerged:
        return "not integrated: %d commit(s) of %s are not in %s" % (len(unmerged), ref, upstream)
    equivalent = [ln.split()[1] for ln in out.splitlines() if ln.startswith("-") and len(ln.split()) > 1]
    if equivalent and not _verbatim_in(path, upstream, ref, equivalent, git):
        return ("not integrated: %d commit(s) of %s match %s only up to whitespace (or that cannot be "
                "checked exactly on this git)" % (len(equivalent), ref, upstream))
    return ""


DIFFSTAT_LINES = 12


def _content_differs(path: str, upstream: str, ref: str, merged_tree: str, git: Callable[..., tuple]) -> str:
    """The merge-tree verdict, with what differs: a squash merge edited upstream afterwards lands
    here too, and only the owner can tell that apart from lost work."""
    if merged_tree:  # what merging would change in upstream
        code, stat = git(path, "diff", "--stat", upstream + "^{tree}", merged_tree)
    else:  # the merge conflicts: what the branch changed since it forked
        code, stat = git(path, "diff", "--stat", "%s...%s" % (upstream, ref))
    lines = [ln.rstrip() for ln in stat.splitlines() if ln.strip()] if code == 0 else []
    if len(lines) > DIFFSTAT_LINES:
        lines = lines[:DIFFSTAT_LINES - 1] + ["... %d more" % (len(lines) - DIFFSTAT_LINES + 1), lines[-1]]
    why = "not integrated: content differs from %s: merging %s would change it%s; verify by hand: if that work already landed another way (a squash edited later), remove the worktree yourself" % (
        upstream, ref, " (merge conflicts)" if not merged_tree else "")
    return why + "".join("\n      " + ln for ln in lines)


def _verbatim_ids(path: str, log_text: str) -> dict:
    """`{commit: verbatim patch id}`; empty when this git cannot say (`--verbatim` is git >= 2.39)."""
    try:
        proc = subprocess.run(["git", "-C", path, "patch-id", "--verbatim"], input=log_text,
                              capture_output=True, text=True)
    except OSError:
        return {}
    if proc.returncode != 0:
        return {}
    return {parts[1]: parts[0] for parts in (ln.split() for ln in proc.stdout.splitlines()) if len(parts) == 2}


def _verbatim_in(path: str, upstream: str, ref: str, commits: list, git: Callable[..., tuple]) -> bool:
    code1, mine = git(path, "log", "-p", "--no-merges", "--no-color", "--no-ext-diff", "%s..%s" % (upstream, ref))
    code2, theirs = git(path, "log", "-p", "--no-merges", "--no-color", "--no-ext-diff", "%s..%s" % (ref, upstream))
    if code1 != 0 or code2 != 0:
        return False
    mine_ids, their_ids = _verbatim_ids(path, mine), set(_verbatim_ids(path, theirs).values())
    return all(mine_ids.get(c) in their_ids for c in commits) if mine_ids else False


def _cleanup_of(path: str, repo: str, git: Callable[..., tuple], env_root: str = "") -> tuple:
    """`(command, cwd, env)` of the worktree's `gate.cleanup`, captured while it still exists;
    `("", "", {})` when none is configured. It runs from the repo's main checkout."""
    command = _gate_env.cleanup_command(path, repo=repo, env_root=env_root)
    if not command:
        return "", "", {}
    cwd = _main_checkout(path, git) or os.path.dirname(os.path.abspath(path))
    return command, cwd, _gate_env.for_worktree(path, repo=repo, env_root=env_root)


def _run_cleanup(path: str, cleanup: tuple, say: Callable[[str], None], dry_run: bool = False) -> None:
    command, cwd, env = cleanup
    if not command:
        return
    if dry_run:
        say("would run cleanup for %s: %s" % (path, command))
        return
    code, last = _gate_env.run_cleanup(command, cwd, env)
    if code == 0:
        say("cleanup for %s: ok ($ %s)" % (path, command))
    else:
        say("WARNING: cleanup for %s failed (exit %s): %s ($ %s)" % (path, code, last or "no output", command))


def _warn(warnings: list, say: Callable[[str], None]) -> None:
    say("WARNING: these gitignored files would be lost:")
    for path, name in warnings:
        say("  %s: %s" % (path, name))


def _load_state(path: str):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _worktree_paths(state: dict) -> dict:
    paths = state.get("worktree_paths") if isinstance(state.get("worktree_paths"), dict) else {}
    wts = state.get("worktrees") if isinstance(state.get("worktrees"), dict) else {}
    out = {}
    for repo in sorted(set(paths) | set(wts)):
        path = paths.get(repo) or oc.worktree_path_of(wts.get(repo))
        if path:
            out[repo] = str(path)
    return out


def _archive_target(root: str, change: str, today: str) -> Optional[tuple]:
    src = os.path.join(root, "openspec", "changes", change)
    if _detect._detect_plan_source(root) != "openspec" or not os.path.isdir(src):
        return None
    return src, os.path.join(root, "openspec", "changes", "archive", "%s-%s" % (today, change))


_IN_PROGRESS = (("MERGE_HEAD", "a merge"), ("rebase-merge", "a rebase"), ("rebase-apply", "a rebase or am"),
                ("CHERRY_PICK_HEAD", "a cherry-pick"), ("REVERT_HEAD", "a revert"))


def _archive_blockers(root: str, src: str, dst: str, git: Callable[..., tuple]) -> list:
    """The archive commits on whatever branch the plan repo has checked out (develop, a feature
    worktree ...); only a dirty plan folder or an operation in progress stops it."""
    out = []
    if os.path.exists(dst):
        out.append("archive folder already exists: %s" % dst)
    if git(root, "ls-files", "--error-unmatch", "--", src)[0] != 0:
        out.append("the plan %s is not tracked by git, so it cannot be moved with git mv" % src)
    if git(root, "symbolic-ref", "--quiet", "--short", "HEAD")[0] != 0:
        out.append("the plan repo is on a detached HEAD (no branch to commit the archive on)")
    code, porcelain = git(root, "status", "--porcelain", "--untracked-files=all", "--", src)
    if code != 0 or porcelain.strip():
        out.append("the plan folder %s has uncommitted changes; commit or discard them first" % src)
    for marker, what in _IN_PROGRESS:
        code, rel = git(root, "rev-parse", "--git-path", marker)
        if code == 0 and rel.strip() and os.path.exists(os.path.join(root, rel.strip())):
            out.append("the plan repo is in the middle of %s; finish or abort it first" % what)
    return out


def _archive_plan(root: str, change: str, src: str, dst: str, git: Callable[..., tuple]) -> bool:
    """git mv + commit; a rejected commit (hooks) puts the plan back exactly as it was."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if git(root, "mv", src, dst)[0] != 0:
        return False
    code, _ = git(root, "commit", "-q", "-m", "docs(openspec): archive %s" % change, "--only", "--", src, dst)
    if code == 0:
        return True
    git(root, "reset", "-q", "HEAD", "--", src, dst)
    if os.path.isdir(dst) and not os.path.exists(src):
        os.rename(dst, src)
    git(root, "reset", "-q", "HEAD", "--", src, dst)
    try:
        os.rmdir(os.path.dirname(dst))  # only if the archive folder we made is empty
    except OSError:
        pass
    return False


def _already_archived(root: str, change: str) -> bool:
    folder = os.path.join(root, "openspec", "changes", "archive")
    try:
        return any(n.endswith("-" + change) for n in os.listdir(folder))
    except OSError:
        return False


def _push_target(root: str, branch: str, git: Callable[..., tuple]) -> tuple:
    """`(remote, ref)` the plan branch is pushed to: its upstream when it has one, else
    origin's branch of the same name."""
    remote = git(root, "config", "branch.%s.remote" % branch)[1].strip() or "origin"
    merge = git(root, "config", "branch.%s.merge" % branch)[1].strip() or "refs/heads/%s" % branch
    return remote, merge


# Branches --push never pushes to, in any repo: publishing them is the owner's (or orchestrator's)
# explicit act. On one of them the change still closes; the exact push is printed instead.
PROTECTED_BRANCHES = ("main", "master", "qa")


def _protected_push_command(root: str, branch: str, sha: str, git: Callable[..., tuple]) -> str:
    remote = git(root, "config", "branch.%s.remote" % branch)[1].strip() or "origin"
    return "git -C %s push %s %s:refs/heads/%s" % (shlex.quote(root), remote, sha or "HEAD", branch)


def _push_blockers(root: str, git: Callable[..., tuple]) -> list:
    """`_push_refusals`, each ending with what to run instead: in doubt, --push pushes nothing."""
    found = _push_refusals(root, git)
    if not found:
        return []
    branch = git(root, "symbolic-ref", "--quiet", "--short", "HEAD")[1].strip() or "<branch>"
    remote = git(root, "config", "branch.%s.remote" % branch)[1].strip() or "origin"
    how = (" -- nothing is pushed: run `rein done` without --push, then push the archive commit yourself "
           "if that is what you want: git -C %s push %s %s" % (shlex.quote(root), remote, branch))
    return [why + how for why in found]


def _push_refusals(root: str, git: Callable[..., tuple]) -> list:
    """Why `--push` may not run, checked before anything is removed or committed.

    `--push` publishes the plan-archive commit and nothing else: only to the plan repo's branch of
    the same name, which must hold every local commit already (so the archive is the one commit
    sent). A PROTECTED_BRANCHES branch is never pushed at all (run_done prints the command)."""
    code, out = git(root, "symbolic-ref", "--quiet", "--short", "HEAD")
    branch = out.strip()
    if code != 0 or not branch:
        return ["--push needs the plan repo on a branch"]
    remote, ref = _push_target(root, branch, git)
    if ref != "refs/heads/%s" % branch:
        return ["--push only pushes to the branch of the same name: %s tracks %s %s" % (branch, remote, ref)]
    tracking = "refs/remotes/%s/%s" % (remote, branch)
    if git(root, "rev-parse", "--verify", "--quiet", tracking)[0] != 0:
        return ["--push: %s has no %s/%s to push the archive onto" % (branch, remote, branch)]
    code, ahead = git(root, "log", "--format=%h %s", "%s..HEAD" % tracking)
    if code != 0:
        return ["--push: git cannot compare %s with %s/%s" % (branch, remote, branch)]
    if ahead.strip():
        commits = ahead.strip().splitlines()
        return ["--push would also send %d local commit(s) not on %s/%s (%s); --push sends only the plan "
                "archive" % (len(commits), remote, branch, "; ".join(commits[:5]))]
    return []


def run_done(root: str, change: str, client: OrcaClient, *, dry_run: bool = False, yes: bool = False,
             push: bool = False, git: Callable[..., tuple] = qd.run_git, fetch: Callable[[str, str], tuple] = qd.run_fetch,
             driver_alive: Optional[Callable[[str], bool]] = None, today: str = "",
             say: Callable[[str], None] = print, env: Optional[dict] = None, native: str = "") -> int:
    if native:
        return run_native_done(root, change, native, client, dry_run=dry_run, yes=yes, push=push,
                               git=git, fetch=fetch, say=say, today=today)
    root = os.path.abspath(root)
    env = os.environ if env is None else env
    today = today or datetime.date.today().isoformat()
    state_file = ss.state_path(root, change)
    state = _load_state(state_file)
    if state is None:
        say("rein done: no ship state for %s in %s" % (change, root))
        say("for native work, supply --native <manifest.json>; see the plugin's NATIVE-CLOSURE.md")
        return 1
    phase = str(state.get("phase") or "none")
    if phase != "done":
        say("rein done: %s is in phase %s, not done; nothing removed" % (change, phase))
        return 1
    audit = str(state.get("audit_result") or "")
    say("execution finished; Ship audit: %s; cleanup does not grant approval" % (audit or "none recorded"))
    if audit != "approved":
        say("rein done: no approved audit is recorded for %s (%s); nothing removed" % (change, audit or "none"))
        return 1
    if (driver_alive or (lambda c: sw.driver_alive(c, root=root)))(change):
        say("rein done: `rein ship %s` is still running; nothing removed" % change)
        return 1

    repos, rows = _repos_by_name(client), orca_rows(client)
    blockers, present, gone, warnings = [], [], [], []
    regenerable = tuple(regenerable_patterns(root))  # the plan root's declaration covers every repo
    for repo, path in _worktree_paths(state).items():
        if not os.path.isdir(path):
            gone.append((repo, path))
            continue
        row = rows.get(os.path.realpath(path))
        if is_main_worktree(path, row, git):
            blockers.append((repo, path, "it is a main checkout; Rein never removes those"))
            continue
        base, why = _base_name(repos.get(repo), git, path)
        if not base:
            blockers.append((repo, path, "no integration branch to verify it against: %s" % why))
            continue
        why = check_worktree(path, base, git, fetch, branch=branch_of(path, row, git), warnings=warnings,
                             regenerable=regenerable)
        if why:
            blockers.append((repo, path, why))
        else:
            present.append((repo, path))
    archive = _archive_target(root, change, today)
    if archive:
        blockers += [("plan", root, why) for why in _archive_blockers(root, archive[0], archive[1], git)]
        on = git(root, "symbolic-ref", "--quiet", "--short", "HEAD")[1].strip()
        if push and on not in PROTECTED_BRANCHES:
            blockers += [("plan", root, why) for why in _push_blockers(root, git)]
    if blockers:
        say("rein done: %s is NOT ready to close; nothing was removed:" % change)
        for repo, path, why in blockers:
            say("  blocker: %s (%s): %s" % (repo, path, why))
        return 1
    if warnings:
        _warn(warnings, say)
        if not yes:
            say("nothing was removed; re-run with --yes only if losing them is fine")
            return 1

    prefix = "would " if dry_run else ""
    cleanups = {path: _cleanup_of(path, repo, git, env_root=root) for repo, path in present}
    for repo, path in present:
        say("%sremove worktree %s (%s)" % (prefix, repo, path))
        if dry_run:
            _run_cleanup(path, cleanups[path], say, dry_run=True)
    for repo, path in gone:
        say("already gone: %s (%s)" % (repo, path))
    if archive:
        on = git(root, "symbolic-ref", "--quiet", "--short", "HEAD")[1].strip()
        say("%sarchive plan %s -> %s (commit on %s)" % (prefix, os.path.relpath(archive[0], root),
                                                         os.path.relpath(archive[1], root), on))
        if push and on in PROTECTED_BRANCHES:
            say("%s: --push never pushes %s; %s" % ("would not push" if dry_run else "will not push", on,
                                                     "the git push to run is printed after the commit"))
        elif push:
            say("%spush that commit to %s %s" % (prefix, *_push_target(root, on, git)))
    elif _already_archived(root, change):
        say("plan already archived")
    say("%sclose tab 'rein ship %s', archive the state and drop the mailbox" % (prefix, change))
    if dry_run:
        return 0

    failed = 0
    for repo, path in present:
        try:
            client.worktree_rm("path:" + path)
        except OrcaError as exc:
            failed += 1
            say("orca could not remove %s (%s): %s" % (repo, path, exc.message))
            continue
        _run_cleanup(path, cleanups[path], say)
    if failed:
        say("state and mailbox kept: fix the above and run `rein done %s` again" % change)
        return 126

    errors = 0
    title = "rein ship %s" % change
    own = str(env.get("ORCA_TERMINAL_HANDLE") or "")
    try:
        for t in oc.terminals_of(client.terminal_list("path:" + root)):
            if t.get("title") == title and t.get("handle"):
                if own and str(t["handle"]) == own:
                    say("left the tab '%s' open: this `rein done` runs in it; close it yourself" % title)
                    continue
                client.terminal_close(str(t["handle"]))
                say("closed tab '%s'" % title)
    except OrcaError as exc:
        errors += 1
        say("orca could not close the tab '%s': %s" % (title, exc.message))

    if archive:
        if not _archive_plan(root, change, archive[0], archive[1], git):
            say("could not archive the plan (git rejected it); the move was undone and the state kept; "
                "run `rein done %s` again" % change)
            return 126
        branch = git(root, "rev-parse", "--abbrev-ref", "HEAD")[1].strip() or "the plan branch"
        if not push:
            say("archived plan: committed on %s (no push); push it when ready: git -C %s push"
                % (branch, shlex.quote(root)))
        elif branch in PROTECTED_BRANCHES:
            sha = git(root, "rev-parse", "HEAD")[1].strip()
            say("archived plan: committed on %s, NOT pushed: --push never pushes %s. To publish it, the "
                "owner or the orchestrator runs: %s" % (branch, branch, _protected_push_command(root, branch, sha, git)))
        else:
            remote, ref = _push_target(root, branch, git)
            sha = git(root, "rev-parse", "HEAD")[1].strip()  # the archive commit, nothing after it
            if sha and git(root, "push", "-q", remote, "%s:%s" % (sha, ref))[0] == 0:  # pre-push hooks run
                say("archived plan: committed on %s and pushed to %s %s" % (branch, remote, ref))
            else:
                errors += 1
                say("archived plan: committed on %s, but could not push it to %s %s (rejected or "
                    "unreachable); the commit is local: push it yourself" % (branch, remote, ref))

    try:
        dest = os.path.join(root, ".rein", "ship", "archive", os.path.basename(state_file))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        shutil.move(state_file, dest)
        gates = _gate_log.ship_log_path(state_file)
        if os.path.exists(gates):  # the run's gate reports travel with its state
            shutil.move(gates, _gate_log.ship_log_path(dest))
        shutil.rmtree(ss.answers_dir(root, change), ignore_errors=True)
    except OSError as exc:
        say("could not archive the state file: %s" % exc)
        return 126
    say("done: %s closed" % change)
    return 126 if errors else 0


# --- Native closure: explicit inputs, same removal/archival checks ------------

def _digest(path: str) -> str:
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def _write_closure(path: str, data: dict) -> None:
    """Persist removal intent before asking Orca to delete anything, including new directories."""
    _cache._write(path, data)
    with open(path, "rb") as fh:
        os.fsync(fh.fileno())
    directory = os.path.dirname(path)
    for folder in (directory, os.path.dirname(directory), os.path.dirname(os.path.dirname(directory))):
        fd = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _native_manifest(path: str, change: str) -> dict:
    data = _load_state(path)
    if not data or data.get("schema") != 1 or data.get("change") != change:
        raise ValueError("native manifest needs schema=1 and the exact change name")
    if data.get("execution") != "finished":
        raise ValueError("native execution is not finished")
    targets = data.get("worktrees")
    if not isinstance(targets, list) or not targets:
        raise ValueError("native manifest needs an explicit, nonempty worktrees list")
    seen = set()
    for t in targets:
        if not isinstance(t, dict):
            raise ValueError("each worktree must be an object")
        for key in ("repo", "repo_path", "path", "branch", "integration", "head"):
            if not isinstance(t.get(key), str) or not t[key].strip():
                raise ValueError("each worktree needs %s" % key)
        for key in ("repo_path", "path"):
            if not os.path.isabs(t[key]) or os.path.realpath(t[key]) != t[key]:
                raise ValueError("%s must be an absolute, canonical path" % key)
        if t["path"] in seen:
            raise ValueError("duplicate worktree path")
        seen.add(t["path"])
        if not t["integration"].startswith("origin/") or not t["integration"][7:]:
            raise ValueError("integration must explicitly name origin/<branch>")
        if len(t["head"]) not in (40, 64) or any(c not in "0123456789abcdef" for c in t["head"]):
            raise ValueError("head must be the full validated commit SHA")
        validation = t.get("validation")
        if not isinstance(validation, list) or not validation:
            raise ValueError("each worktree needs existing validation evidence")
        for ref in validation:
            if (not isinstance(ref, dict) or not os.path.isabs(str(ref.get("path") or ""))
                    or not isinstance(ref.get("sha256"), str) or len(ref["sha256"]) != 64
                    or ref.get("head") != t["head"] or ref.get("result") != "passed"):
                raise ValueError("validation references need path, sha256, matching head and result=passed")
        review_root = t.get("review_root", t["path"])
        if not isinstance(review_root, str) or not os.path.isabs(review_root):
            raise ValueError("review_root must be absolute")
        if "gate_repo" in t and (not isinstance(t["gate_repo"], str) or not t["gate_repo"].strip()):
            raise ValueError("gate_repo must be the nonempty --repo name used by the passing gate")
    return data


@contextlib.contextmanager
def _native_locks(root: str, targets: list):
    """Serialize native retries, including different plan roots sharing a repo. Fail closed."""
    if qd.fcntl is None:
        raise ValueError("native closure requires filesystem locking on this platform")
    handles = []
    try:
        for path in sorted({root} | {t["repo_path"] for t in targets}):
            name = hashlib.sha256(path.encode()).hexdigest()
            fh = open(os.path.join(tempfile.gettempdir(), "rein-done-%s.lock" % name), "a")
            handles.append(fh)
            try:
                qd.fcntl.flock(fh.fileno(), qd.fcntl.LOCK_EX | qd.fcntl.LOCK_NB)
            except OSError:
                raise ValueError("another native closure holds the lock for %s" % path)
        yield
    finally:
        for fh in reversed(handles):
            fh.close()


def _native_review(t: dict, change: str, saved: dict, removed: list) -> dict:
    """Reuse the registered review. After a partial removal, rehash every surviving file."""
    root = t.get("review_root", t["path"])
    if not saved:
        result = _gate.check_review(root, change)
        if not result.get("ok"):
            raise ValueError("review is not current/approved: %s" % result.get("reason"))
        episode = _load_state(result["episode"])
        if not episode or not episode.get("reviewed_files"):
            raise ValueError("review has no declared files")
        if not any(_inside(os.path.join(root, rel), t["path"]) for rel in episode["reviewed_files"]):
            raise ValueError("review does not cover this worktree")
        return {"root": root, "episode": result["episode"], "sha256": _digest(result["episode"]),
                "files": episode["reviewed_files"]}
    def lost(path):
        return any(_inside(path, gone) for gone in removed)
    if not lost(saved["episode"]):
        if _digest(saved["episode"]) != saved["sha256"]:
            raise ValueError("the approved review episode changed during closure")
        latest = _gate.latest_episode(root, change)
        if not latest or latest["path"] != saved["episode"]:
            raise ValueError("a different review episode was recorded during closure")
    for rel, digest in saved["files"].items():
        path = os.path.abspath(os.path.join(root, rel))
        if not lost(path) and _digest(path) != digest["sha256"]:
            raise ValueError("reviewed file changed: %s" % path)
    return saved


def _native_identity(t: dict, rows: list, repos: list, git) -> dict:
    matches = [r for r in repos if r.get("id") == t["repo"]
               and os.path.realpath(str(r.get("path") or "")) == t["repo_path"]]
    worktrees = [r for r in rows if os.path.realpath(str(r.get("path") or "")) == t["path"]]
    if len(matches) != 1 or len(worktrees) != 1 or worktrees[0].get("repoId") != t["repo"]:
        raise ValueError("explicit repo id/path and worktree do not match Orca's inventory")
    row = worktrees[0]
    if is_main_worktree(t["path"], row, git):
        raise ValueError("it is a main checkout; Rein never removes those")
    if _main_checkout(t["path"], git) != t["repo_path"]:
        raise ValueError("worktree belongs to a different git repository")
    code, top = git(t["path"], "rev-parse", "--show-toplevel")
    if code or os.path.realpath(top.strip()) != t["path"]:
        raise ValueError("path is not the worktree root")
    code, branch = git(t["path"], "symbolic-ref", "--quiet", "--short", "HEAD")
    if code or branch.strip() != t["branch"] or _short_branch(str(row.get("branch") or "")) != t["branch"]:
        raise ValueError("explicit branch does not match git and Orca")
    code, head = git(t["path"], "rev-parse", "HEAD")
    if code or head.strip() != t["head"]:
        raise ValueError("HEAD differs from the validated commit")
    return row


def _native_sessions(t: dict, client: OrcaClient) -> None:
    # Deliberately conservative: even an idle tab must be closed by its owner first.
    result = client.terminal_list("path:" + t["path"])
    if not isinstance(result.get("terminals"), list):
        raise ValueError("cannot establish that worktree sessions have ended")
    if result["terminals"]:
        raise ValueError("worktree still has terminal sessions; finish and close them from outside first")
    # Native agents may be structured chats, with no terminal at all. PS covers both surfaces.
    ps = client.call("worktree", "ps", "--limit", "10000")
    scope = ps.get("hostScope") or {}
    if (not isinstance(scope, dict) or not isinstance(ps.get("worktrees"), list)
            or any(not isinstance(r, dict) for r in ps["worktrees"])
            or ps.get("truncated") is not False or "local" not in (scope.get("hostIds") or [])):
        raise ValueError("Orca session inventory is incomplete or does not cover the local host")
    matches = [r for r in ps.get("worktrees", []) if r.get("repoId") == t["repo"]
               and r.get("path") == t["path"] and r.get("hostId") == "local"]
    if len(matches) != 1:
        raise ValueError("cannot establish worktree session liveness")
    row = matches[0]
    if (row.get("agents") != [] or row.get("liveTerminalCount") != 0
            or row.get("hasAttachedPty") is not False or row.get("unverifiableTerminalCount") != 0):
        raise ValueError("worktree has agent sessions or live/unverifiable processes; close them first")


def run_native_done(root: str, change: str, manifest: str, client: OrcaClient, *, dry_run=False,
                    yes=False, push=False, git=qd.run_git, fetch=qd.run_fetch, say=print, today="") -> int:
    """A closure journal is not execution state. It records only verified inputs and cleanup progress.

    No QA, merge, push or ownership discovery by name. Deletions go through Orca, without force.
    A journal is written before the first removal; failed cleanup remains pending even after rm.
    """
    try:
        if not change or change in (".", "..") or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_." for c in change):
            raise ValueError("change must be a simple name")
        if push:
            raise ValueError("--native does not accept --push; publish any archive commit explicitly")
        root = os.path.realpath(root)
        data = _native_manifest(manifest, change)
        for t in data["worktrees"]:
            if _inside(manifest, t["path"]):
                raise ValueError("keep the native manifest outside the worktrees being removed")
            if any(_inside(ref["path"], other["path"]) for ref in t["validation"]
                   for other in data["worktrees"]):
                raise ValueError("keep validation artifacts outside all removal targets for recovery")
        digest = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
        with _native_locks(root, data["worktrees"]):
            return _close_native(root, change, data, digest, client, dry_run, yes, git, fetch, say, today)
    except (ValueError, OSError, OrcaError) as exc:
        say("rein done: %s; closure incomplete, fix and retry the same command" % exc)
        return 126 if isinstance(exc, (OSError, OrcaError)) else 1


def _close_native(root, change, data, digest, client, dry_run, yes, git, fetch, say, today):
    path = os.path.join(root, ".rein", "done", change + ".json")
    journal = _load_state(path)
    if os.path.exists(path) and (not journal or journal.get("schema") != 1
                                or not isinstance(journal.get("targets"), dict)):
        raise ValueError("closure journal is unreadable; preserve it for recovery")
    if journal and journal.get("manifest_sha256") != digest:
        raise ValueError("native manifest changed since closure began; use the original inputs")
    if journal and journal.get("complete"):
        say("done: %s already closed; cleanup completed (native)" % change)
        return 0
    if os.path.exists(ss.state_path(root, change)):
        raise ValueError("Ship state exists for this change; use its supported closure")
    rows, repos = client.worktree_list().get("worktrees"), client.repo_list().get("repos")
    if (not isinstance(rows, list) or not isinstance(repos, list)
            or any(not isinstance(r, dict) for r in rows + repos)):
        raise ValueError("Orca inventory is unavailable")
    journal = journal or {"schema": 1, "manifest_sha256": digest, "manifest": data, "targets": {},
                          "archive": _archive_target(root, change, today or datetime.date.today().isoformat()),
                          "archived": False, "complete": False}
    removed = [p for p, s in journal["targets"].items() if s.get("removed") or
               (s.get("removing") and not os.path.exists(p))]
    warnings, blockers = [], []
    regenerable = tuple(regenerable_patterns(root))
    for t in data["worktrees"]:
        wt = t["path"]
        progress = journal["targets"].setdefault(wt, {})
        try:
            if _inside(root, wt) or _inside(os.getcwd(), wt):
                raise ValueError("close from outside the target worktree (including --root)")
            if progress.get("removed") or (progress.get("removing") and not os.path.exists(wt)):
                if os.path.exists(wt):
                    raise ValueError("a removed path was recreated; never delete it on retry")
                progress["removed"] = True
                say("already removed: %s; cleanup %s" % (wt, "completed" if progress.get("cleaned") else "pending"))
                continue
            if not os.path.isdir(wt):
                raise ValueError("worktree is missing without a recorded removal; cannot verify its work")
            _native_identity(t, rows, repos, git)
            _native_sessions(t, client)
            for ref in t["validation"]:
                if _digest(ref["path"]) != ref["sha256"]:
                    raise ValueError("validation evidence changed: %s" % ref["path"])
            progress["review"] = _native_review(t, change, progress.get("review", {}), removed)
            why = check_worktree(wt, t["integration"][7:], git, fetch, branch=t["branch"],
                                 warnings=warnings, regenerable=regenerable)
            if why:
                raise ValueError(why)
            if "cleanup" not in progress:
                progress["cleanup"] = _cleanup_of(wt, t.get("gate_repo", ""), git, env_root=root)
            say("validated %s @ %s (evidence reused); integrated into %s; execution finished: %s" %
                (t["repo"], t["head"], t["integration"], wt))
        except (ValueError, OSError, OrcaError) as exc:
            blockers.append("%s (%s): %s" % (t["repo"], wt, exc))
    archive = journal["archive"]
    recover_move = False
    if archive and not journal["archived"]:
        intent = journal.get("archive_intent") or {}
        if intent and not os.path.exists(archive[0]) and os.path.isdir(archive[1]):
            # Only the exact archive commit we were about to make can satisfy a lost acknowledgement.
            rel = os.path.relpath(archive[1], root)
            if (git(root, "rev-parse", "HEAD^")[1].strip() == intent["parent"]
                    and git(root, "rev-parse", "HEAD:" + rel)[1].strip() == intent["tree"]
                    and git(root, "log", "-1", "--format=%s")[1].strip() == "docs(openspec): archive %s" % change
                    and not git(root, "status", "--porcelain", "--", archive[1])[1].strip()):
                journal["archived"] = True
                say("recovered the completed local archive commit")
            elif _native_archive_move(root, archive, intent, git):
                recover_move = True
                say("would recover the exact interrupted archive move before retrying its commit")
            else:
                blockers.append("archive changed during interruption; cannot confirm our commit or move; "
                                "preserve journal and both plan paths, inspect `git diff --cached` and "
                                "`git status --short`, then restore the original plan/index from the "
                                "journal's archive_intent.parent before retrying (do not reset unrelated files)")
        else:
            blockers += _archive_blockers(root, archive[0], archive[1], git)
    if blockers:
        say("rein done: NOT ready; nothing removed by this attempt:")
        for why in blockers:
            say("  blocker: " + why)
        return 1
    if warnings:
        _warn(warnings, say)
        if not yes and not dry_run:
            say("nothing removed; --yes accepts only the listed gitignored file losses")
            return 1
    for t in data["worktrees"]:
        progress = journal["targets"][t["path"]]
        if not progress.get("removed"):
            say("would remove %s branch %s (%s)" % (t["repo"], t["branch"], t["path"]))
        if not progress.get("cleaned"):
            _run_cleanup(t["path"], progress["cleanup"], say, dry_run=True)
    if archive and not journal["archived"]:
        say("would archive plan %s -> %s (local commit, no push)" % tuple(archive))
    if dry_run:
        say("dry-run: no removal, cleanup, archive or journal write%s" %
            ("; execution needs --yes for the listed losses" if warnings and not yes else ""))
        return 0
    for t in data["worktrees"]:
        wt, progress = t["path"], journal["targets"][t["path"]]
        if not progress.get("removed"):
            # Recheck after preflight: another session could have edited a previously checked repo.
            latest_warnings = []
            why = check_worktree(wt, t["integration"][7:], git, fetch, branch=t["branch"],
                                 warnings=latest_warnings, regenerable=regenerable)
            if why:
                raise ValueError(why)
            if any(w not in warnings for w in latest_warnings):
                raise ValueError("new gitignored files appeared since preflight; retry to review them")
            # Fetch/merge-tree can take time. Rebind HEAD, sessions and approval AFTER that work.
            _native_identity(t, client.worktree_list().get("worktrees") or [], repos, git)
            _native_sessions(t, client)
            for ref in t["validation"]:
                if _digest(ref["path"]) != ref["sha256"]:
                    raise ValueError("validation evidence changed before removal: %s" % ref["path"])
            removed = [p for p, s in journal["targets"].items() if s.get("removed")]
            _native_review(t, change, progress["review"], removed)
            progress["removing"] = True
            _write_closure(path, journal)
            client.worktree_rm("path:" + wt)
            if os.path.exists(wt):
                raise ValueError("Orca reported success but worktree still exists: %s" % wt)
            progress["removed"] = True
            _write_closure(path, journal)
            say("removed: " + wt)
        if not progress.get("cleaned"):
            command, cwd, env = progress["cleanup"]
            if command:
                code, last = _gate_env.run_cleanup(command, cwd, env)
                if code:
                    say("cleanup pending: %s (exit %s): %s; retry the same command" % (wt, code, last))
                    return 126
            progress["cleaned"] = True
            _write_closure(path, journal)
            say("cleanup completed: " + wt)
    if archive and not journal["archived"]:
        if recover_move:
            if not _native_archive_move(root, archive, journal["archive_intent"], git):
                raise ValueError("interrupted archive move changed since preflight; preserve it for recovery")
            if git(root, "mv", archive[1], archive[0])[0]:
                raise ValueError("could not restore interrupted archive move; preserve journal and retry")
            say("restored the interrupted archive move; retrying the local archive")
        blockers = _archive_blockers(root, archive[0], archive[1], git)
        if blockers:
            raise ValueError("; ".join(blockers))
        # A crash after commit but before the journal write is recoverable on the next run.
        journal["archive_intent"] = {
            "parent": git(root, "rev-parse", "HEAD")[1].strip(),
            "tree": git(root, "rev-parse", "HEAD:" + os.path.relpath(archive[0], root))[1].strip()}
        _write_closure(path, journal)
        if not _archive_plan(root, change, archive[0], archive[1], git):
            raise ValueError("could not archive plan; move undone, retry closure")
        journal["archived"] = True
        _write_closure(path, journal)
        say("plan archived with a local commit; no push")
    journal["complete"] = True
    _write_closure(path, journal)
    say("done: %s closed; cleanup completed (native)" % change)
    return 0


def _native_archive_move(root: str, archive: list, intent: dict, git) -> bool:
    """Only recognize the exact staged move of the recorded tree on its original parent."""
    src, dst = archive
    if not intent.get("parent") or not intent.get("tree"):
        return False
    if git(root, "rev-parse", "HEAD") != (0, intent["parent"] + "\n"):
        return False
    code, branch = git(root, "symbolic-ref", "--quiet", "--short", "HEAD")
    if code or not branch.strip():
        return False
    code, source = git(root, "ls-files", "--", src)
    if code or source.strip():
        return False
    rel = os.path.relpath(dst, root).replace(os.sep, "/")
    code, tree = git(root, "write-tree", "--prefix=" + rel + "/")
    if code or tree.strip() != intent["tree"] or git(root, "diff", "--quiet", "--", dst)[0]:
        return False
    code, extra = git(root, "ls-files", "--others", "--exclude-standard", "--", dst)
    return code == 0 and not extra.strip()


# --- `rein quick close` -------------------------------------------------------

def _has_record(path: str) -> bool:
    return os.path.isfile(os.path.join(path, quick.RECORD))


def _toplevel(cwd: str, git: Callable[..., tuple]) -> str:
    code, out = git(cwd, "rev-parse", "--show-toplevel")
    return out.strip() if code == 0 else ""


def _inside(cwd: str, path: str) -> bool:
    here, target = os.path.realpath(cwd or "."), os.path.realpath(path)
    return here == target or here.startswith(target.rstrip(os.sep) + os.sep)


def _restore(record_path: str, data: bytes, say: Callable[[str], None]) -> None:
    """Put the record back after a failed remove: the task is still open."""
    try:
        os.makedirs(os.path.dirname(record_path), exist_ok=True)
        with open(record_path, "wb") as fh:
            fh.write(data)
    except OSError as exc:
        say("could not restore %s: %s" % (record_path, exc))


def run_quick_close(arg: str, client: OrcaClient, *, cwd: str = ".", dry_run: bool = False, yes: bool = False,
                    git: Callable[..., tuple] = qd.run_git, fetch: Callable[[str, str], tuple] = qd.run_fetch,
                    say: Callable[[str], None] = print) -> int:
    """Worktrees are removed only when linked AND on a `quick-*` branch; any other location with a
    record (a `--here` checkout, a main worktree) only loses its record, and only when integrated."""
    rows = orca_rows(client)
    if not rows and not (arg and os.path.isdir(arg)):
        try:
            client.worktree_list()
        except OrcaError as exc:
            say("orca failed: %s" % exc.message)
            return 126
    listed = [str(r["path"]) for r in rows.values()]
    if arg:
        if os.path.isdir(arg) and _has_record(arg):
            targets = [os.path.abspath(arg)]
        else:
            targets = [p for p in listed if os.path.basename(p.rstrip("/")) == arg and _has_record(p)]
        if not targets:
            say("rein quick close: no quick task found for %r" % arg)
            return 1
    else:
        candidates = list(listed)
        top = _toplevel(cwd, git)
        if top:
            candidates.append(top)
        targets, seen = [], set()
        for path in candidates:
            real = os.path.realpath(path)
            if real not in seen and _has_record(path):
                seen.add(real)
                targets.append(path)
        if not targets:
            say("no quick tasks to close")
            return 0

    blocked = errors = closed = 0
    plan, warned = [], []
    for path in targets:
        record, why = qd._load_record(path)
        if record is None:
            blocked += 1
            say("blocker: %s: %s" % (path, why))
            continue
        row = rows.get(os.path.realpath(path))
        base = str(record.get("base") or "")
        if not base:
            blocked += 1
            say("kept: %s: its record names no base branch to verify it against" % path)
            continue
        branch, notes = branch_of(path, row, git), []
        # only a removed worktree can lose gitignored files; a kept checkout just loses its record
        removable = not is_main_worktree(path, row, git) and "quick-" in branch
        warnings: Optional[list] = [] if removable else None
        reason = check_worktree(path, base, git, fetch, base_sha=str(record.get("base_sha") or ""),
                                branch=branch, warnings=warnings,
                                fallback=True, notes=notes)
        for note in notes:
            say("%s: %s" % (path, note))
        if reason:
            blocked += 1
            say("kept: %s: %s" % (path, reason))
            continue
        if warnings and not yes:
            blocked += 1
            warned += warnings
            say("kept: %s: gitignored files would be lost (listed below)" % path)
            continue
        if removable and _inside(cwd, path):
            blocked += 1
            say("kept: %s: this `rein quick close` runs inside the worktree it would remove; the "
                "orchestrator closes it from outside: cd %s && rein quick close %s"
                % (path, shlex.quote(_main_checkout(path, git) or os.path.dirname(path)),
                   shlex.quote(os.path.basename(path.rstrip("/")))))
            continue
        if warnings:
            _warn(warnings, say)
        cleanup = _cleanup_of(path, str(record.get("repo") or ""), git) if removable else ("", "", {})
        plan.append((path, removable, cleanup))
    if warned:
        _warn(warned, say)
        say("those were kept; re-run with --yes only if losing them is fine")
    for path, removable, cleanup in plan:
        if dry_run:
            say("would %s" % ("remove worktree %s" % path if removable else "delete the record in %s" % path))
            _run_cleanup(path, cleanup, say, dry_run=True)
            closed += 1
            continue
        # The record first: Orca refuses a worktree with an untracked file, and the record (and the
        # agent's report file) are some wherever `.rein/` is not ignored. Only those files: `.rein/`
        # may hold tracked files.
        kept = {}
        for rel in (quick.RECORD, quick.REPORT_FILE):
            own = os.path.join(path, rel)
            try:
                with open(own, "rb") as fh:
                    content = fh.read()
                os.unlink(own)
                kept[own] = content
            except OSError:
                pass
        if removable:
            try:
                client.worktree_rm("path:" + path)
            except OrcaError as exc:
                errors += 1
                say("orca could not remove %s: %s" % (path, exc.message))
                for own, content in kept.items():
                    _restore(own, content, say)
                continue
            say("removed worktree %s" % path)
            _run_cleanup(path, cleanup, say)
        else:
            say("kept the checkout %s (main checkout or not a quick-* branch); deleted its quick record" % path)
        closed += 1
    say("closed %d, kept %d" % (closed, blocked))
    return 126 if errors else (1 if blocked else 0)
