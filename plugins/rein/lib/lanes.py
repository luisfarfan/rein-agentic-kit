"""Git work for lanes: extra worktrees of one repo where independent tasks run at once.

With `ship.lanesPerRepo` > 1 a repo has a trunk worktree (where the change is integrated, gated as a
whole and audited) and lanes. A lane starts at the trunk's exact HEAD; its task's commits are merged
back into the trunk once its gate is green and the trunk is quiet (no worker and no gate there).

Everything here is deterministic git, never an agent:

- `land` merges a lane head into the trunk: a fast-forward when the trunk has not moved since the
  lane started, else a `--no-ff` merge. It refuses, without touching the trunk, when work merged
  since then changed the same files (`overlap`): two edits of one file in parallel are not assumed
  to compose. A merge git cannot complete is aborted (`conflict`). Before anything, the lane head is
  kept under `refs/rein/lanes/...`, so no outcome can lose a commit.
- It is idempotent: a lane head already in the trunk's history is reported merged. A driver killed
  mid-merge finds its own half-done merge (the trunk HEAD it recorded, MERGE_HEAD present) and
  aborts it before trying again.
- `reuse_plan` says whether a lane worktree can take the next task (reset to the trunk's HEAD after
  its unmerged commits are kept under a ref), must be recreated (a dependency manifest changed, so
  its installed dependencies may be stale) or retired (it has files git does not track: they may be
  someone's work, so it is left alone).
"""

from __future__ import annotations

import os
import re
import subprocess

REF_ROOT = "refs/rein/lanes"
# Files whose change can make a worktree's installed dependencies stale.
DEPENDENCY_MANIFESTS = (
    "package.json", "package-lock.json", "pnpm-lock.yaml", "pnpm-workspace.yaml", "yarn.lock", "bun.lockb",
    "bun.lock", "pyproject.toml", "uv.lock", "poetry.lock", "Pipfile.lock", "setup.py", "setup.cfg",
    "Cargo.lock", "go.sum", "Gemfile.lock", "composer.lock", ".tool-versions", "mise.toml", ".mise.toml",
)
_REQUIREMENTS = re.compile(r"^requirements[^/]*\.(txt|in)$")


class LaneError(Exception):
    """Git could not do or verify a lane operation; the message says why."""


def git(path: str, *args: str, timeout: float = 120) -> tuple:
    """`(code, stdout, stderr)`; code 127 when git could not run at all."""
    try:
        proc = subprocess.run(["git", "-C", path, *args], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        return 127, "", str(exc)
    return proc.returncode, proc.stdout, proc.stderr


def _must(path: str, *args: str) -> str:
    code, out, err = git(path, *args)
    if code != 0:
        raise LaneError("git %s in %s failed: %s" % (" ".join(args[:2]), path, (err or out).strip()[:300]))
    return out


def head(path: str) -> str:
    return _must(path, "rev-parse", "HEAD").strip()


def ancestor(path: str, older: str, newer: str) -> bool:
    return bool(older and newer) and git(path, "merge-base", "--is-ancestor", older, newer)[0] == 0


def tracked_dirty(path: str) -> list:
    """Tracked files with uncommitted changes (staged or not): work a merge of commits would lose."""
    out = _must(path, "status", "--porcelain", "--untracked-files=no")
    return [ln[3:].strip().strip('"') for ln in out.splitlines() if ln.strip()]


def untracked(path: str) -> list:
    """Files git neither tracks nor ignores, outside Rein's own `.rein/`."""
    out = _must(path, "status", "--porcelain", "--untracked-files=all")
    names = [ln[3:].strip().strip('"') for ln in out.splitlines() if ln.startswith("??")]
    return [n for n in names if n != ".rein" and not n.startswith(".rein/")]


def merge_in_progress(path: str) -> bool:
    code, out, _ = git(path, "rev-parse", "-q", "--verify", "MERGE_HEAD")
    return code == 0 and bool(out.strip())


def changed_names(path: str, older: str, newer: str) -> set:
    out = _must(path, "diff", "--name-only", "--no-renames", "%s..%s" % (older, newer))
    return {line.strip() for line in out.splitlines() if line.strip()}


def is_manifest(name: str) -> bool:
    base = name.rsplit("/", 1)[-1]
    return base in DEPENDENCY_MANIFESTS or bool(_REQUIREMENTS.match(base))


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", text or "").strip("-.") or "x"


def keep(path: str, change: str, owner: str, sha: str) -> str:
    """Keep `sha` under `refs/rein/lanes/<change>/<owner>/<sha12>` and return that ref."""
    ref = "%s/%s/%s/%s" % (REF_ROOT, _slug(change), _slug(owner), sha[:12])
    _must(path, "update-ref", ref, sha)
    return ref


def land(trunk: str, lane: str, base: str, change: str, task_id: str, journal: dict, record=None) -> tuple:
    """Merge the lane's commits since `base` into the trunk. `(outcome, detail, ref)`:

    - "merged": the lane head is in the trunk's history (now or already);
    - "overlap": files the lane changed were also changed in the trunk since `base` -- not merged;
    - "conflict": git could not merge -- aborted, the trunk is as it was;
    - "blocked": it could not be tried or the result could not be verified.

    `journal` is what an earlier, interrupted call recorded (`head`, `trunk`, `ref`); `record(dict)` is
    called with the new journal before the trunk is touched, so the caller can persist it."""
    ref = journal.get("ref", "")
    try:
        if merge_in_progress(trunk):
            if journal.get("trunk") and head(trunk) == journal["trunk"]:
                _must(trunk, "merge", "--abort")  # our own merge, cut short by a kill
            else:
                return "blocked", "a merge Rein did not start is in progress in the trunk %s" % trunk, ref
        # The lane's gate judged committed work only (the driver refuses a gate on uncommitted work):
        # what changed in the lane since is the gate's own output, never merged.
        lane_head = journal.get("head") or head(lane)
        ref = ref or keep(trunk, change, task_id, lane_head)
        trunk_head = head(trunk)
        if ancestor(trunk, lane_head, trunk_head):
            return "merged", "already in the trunk's history", ref
        if not base or not ancestor(trunk, base, lane_head) or not ancestor(trunk, base, trunk_head):
            return "blocked", ("the lane's start %s is no longer in both histories (rewritten?)"
                               % (base or "?")[:12]), ref
        if record is not None:
            record({"head": lane_head, "trunk": trunk_head, "ref": ref})
        lane_files = changed_names(trunk, base, lane_head)
        both = sorted(lane_files & changed_names(trunk, base, trunk_head))
        if both:
            return "overlap", "work merged since it started changed the same files: %s" % ", ".join(both[:10]), ref
        # Uncommitted files in the trunk (a gate's output, a person's edit) stay as they are: the merge
        # goes on when it does not touch them, and is refused when it would.
        dirty = set(tracked_dirty(trunk))
        touched = sorted(dirty & lane_files)
        if touched:
            return "blocked", ("the trunk %s has uncommitted changes to files the lane changed: %s"
                               % (trunk, ", ".join(touched[:10]))), ref
        if trunk_head == base:
            args = ["merge", "--ff-only", lane_head]
        else:
            args = ["merge", "--no-ff", "--no-edit", "-m",
                    "chore(rein): merge %s of %s from its lane" % (task_id, change), lane_head]
        code, out, err = git(trunk, *args, timeout=600)
        if code != 0:
            unmerged = [n for n in git(trunk, "diff", "--name-only", "--diff-filter=U")[1].splitlines() if n]
            if merge_in_progress(trunk):
                _must(trunk, "merge", "--abort")
            if head(trunk) != trunk_head or set(tracked_dirty(trunk)) != dirty:
                return "blocked", ("the merge failed and the trunk could not be verified as before: %s"
                                   % (err or out).strip()[:300]), ref
            if unmerged:
                return "conflict", "git could not merge %s" % ", ".join(unmerged[:10]), ref
            return "blocked", "git merge failed: %s" % (err or out).strip()[:300], ref
        if not ancestor(trunk, lane_head, head(trunk)):
            return "blocked", "after the merge the lane head is not in the trunk's history", ref
        return "merged", ("fast-forward" if trunk_head == base else "merge commit"), ref
    except LaneError as exc:
        return "blocked", str(exc), ref


def reuse_plan(lane: str, trunk_head: str) -> tuple:
    """`(action, why)` for giving a lane worktree to a new task: "reset", "recreate" or "retire"."""
    if not lane or not os.path.isdir(lane):
        return "recreate", "the lane worktree is gone"
    try:
        loose = untracked(lane)
        dirty = tracked_dirty(lane)
        if dirty or loose:
            return "retire", "it holds uncommitted files (%s)" % ", ".join((dirty + loose)[:5])
        current = head(lane)
        if git(lane, "cat-file", "-e", trunk_head + "^{commit}")[0] != 0:
            return "recreate", "the trunk HEAD %s is unknown there" % trunk_head[:12]
        stale = sorted(n for n in changed_names(lane, current, trunk_head) if is_manifest(n))
        if stale:
            return "recreate", "dependency manifests changed (%s): its installed dependencies may be stale" % (
                ", ".join(stale[:5]))
    except LaneError as exc:
        return "retire", str(exc)
    return "reset", ""


def reset(lane: str, change: str, lane_name: str, trunk_head: str) -> str:
    """Move a clean lane to the trunk's HEAD, keeping its old head under a ref first when that head is
    not in the trunk's history (a failed task's commits). Returns the ref kept, or ""."""
    current = head(lane)
    kept = ""
    if not ancestor(lane, current, trunk_head):
        kept = keep(lane, change, lane_name, current)
    _must(lane, "reset", "--hard", trunk_head)
    if head(lane) != trunk_head:
        raise LaneError("the lane %s did not move to %s" % (lane, trunk_head[:12]))
    return kept
