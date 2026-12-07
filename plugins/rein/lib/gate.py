#!/usr/bin/env python3
"""Deterministic gates: whether a review still stands.

It exists for the reason taken straight from the origin project's `change-run-auto`:

    Stop conditions are read from a verifiable signal -- never from the model's
    impression that "this is probably enough".

`check_review()` answers "does the approval still apply to this code" from content
hashes alone. It asks no model anything.

The review episode is the second half of the origin project's rule that an
APPROVED verdict is only valid for the exact state reviewed: if the code changes
after approval, the review is STALE and must be re-run. Without that, an agent
can be approved and then quietly keep editing.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import time

import detect as _detect
import gitcmd as _gitcmd
import integration_ready as _ready
import plan as _plan
import risk as _risk
from version import VERSION

EPISODE_DIR = ".rein/reviews"
EPISODE_SCHEMA = 3
VERDICTS = ("APPROVED", "CHANGES_REQUESTED")
IMPLEMENTER = "implementer"


def is_implementer(name) -> bool:
    """Whether a reviewer's name is the word `implementer`, in any case and with any padding. Paraphrases
    ("the implementer", "impl") are not detected: who reviewed is declared, not verified."""
    return str(name or "").strip().casefold() == IMPLEMENTER
SEVERITIES = ("BLOCKING", "IMPORTANT", "SUGGESTION")
DEFAULT_SEVERITY = "IMPORTANT"


def _parse_finding(raw) -> dict:
    """Split a finding string into {"severity", "text"} on a known prefix.

    Only the fixed severity words are recognized as prefixes -- a finding
    whose own text contains a colon (e.g. "BLOCKING: SQL query: no params")
    must not be mis-split, so this never does a naive partition on the first
    colon it finds. Untagged text defaults to IMPORTANT (D1: never silently
    to the mildest level, SUGGESTION).
    """
    if isinstance(raw, dict):
        severity = str(raw.get("severity", DEFAULT_SEVERITY)).strip().upper()
        if severity not in SEVERITIES:
            severity = DEFAULT_SEVERITY
        # str() so a machine-written episode with a numeric text fails later as
        # a validation error, not as an AttributeError mid-record.
        return {"severity": severity, "text": str(raw.get("text", ""))}
    # Strip FIRST: the CLI splits --findings on '|', which leaves the natural
    # spelling "IMPORTANT: a | BLOCKING: b" with a leading space on every
    # finding after the first. Matching the prefix against the raw string made
    # " BLOCKING: x" read as IMPORTANT — and D2's APPROVED-with-blocker
    # refusal silently failed open on exactly the documented input shape.
    text = str(raw).strip()
    for severity in SEVERITIES:
        prefix = f"{severity}:"
        if text[: len(prefix)].upper() == prefix:
            return {"severity": severity, "text": text[len(prefix):].strip()}
    return {"severity": DEFAULT_SEVERITY, "text": text}


def _normalize_findings(raw_findings) -> list[dict]:
    """Read findings of either shape (old plain strings, new tagged dicts)."""
    return [_parse_finding(f) for f in (raw_findings or [])]


# ---------------------------------------------------------- review episode --


def file_identity(path: str):
    """`{"sha256", "mode"}` of what a reviewed path holds, or None when nothing is there. `mode` is git's:
    `120000` a symlink (the hash is of its link text), `100755` when the owner may execute it, else `100644`."""
    try:
        info = os.lstat(path)
    except OSError:
        return None
    if stat.S_ISLNK(info.st_mode):
        return {"sha256": hashlib.sha256(os.readlink(path).encode("utf-8", "surrogateescape")).hexdigest(),
                "mode": "120000"}
    if not stat.S_ISREG(info.st_mode):
        return None
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return {"sha256": h.hexdigest(), "mode": "100755" if info.st_mode & stat.S_IXUSR else "100644"}


def state_hash(reviewed_files: dict, deleted_files=()) -> str:
    """The `reviewed_state_hash` of an episode: sha256 (hex) of the UTF-8 bytes of

        json.dumps({"deleted": sorted(deleted_files), "files": reviewed_files}, sort_keys=True, separators=(",", ":"))

    where `reviewed_files` is `{path: {"mode": ..., "sha256": ...}}` exactly as the episode stores it
    (paths relative to the repo root, `/`-separated). Content, git mode and the deletions the review
    approved are all in it, so changing any of them makes the review stale on any machine."""
    canonical = json.dumps({"deleted": sorted(deleted_files), "files": reviewed_files}, sort_keys=True,
                           separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# A file and a line: `app/x.py:12`, `src/a.component.ts:1596,1853`, `lib/y.py:137-140`.
_CITES_CODE = re.compile(r"[\w./-]+\.\w+:\d+")


# What a confirmed blocker states besides the code it points at.
EVIDENCE_LABELS = ("expected:", "observed:", "evidence:", "breaks:")


def unconfirmed_blocking(findings: list, reviewed=()) -> list:
    """`(text, what is missing)` for each BLOCKING that is a suspicion rather than a confirmed defect.
    A blocker costs a fix round, so it states the code (`file:line`, one of the files reviewed), the
    expected and observed behaviour, the evidence (a test, a command, or for a race the interleaving
    that breaks it) and the contract, criterion or invariant it breaks. Anything less is IMPORTANT.
    In the 2026-10-30 pilot a "the full API gate failed" blocker on a flaky suite started a 35-minute
    fix round that fixed nothing."""
    names = [str(f).replace("\\", "/") for f in reviewed or ()]
    out = []
    for f in _normalize_findings(findings):
        if f["severity"] != "BLOCKING":
            continue
        text, low = f["text"], f["text"].lower()
        missing = [label.rstrip(":") for label in EVIDENCE_LABELS if label not in low]
        cited = [m.group(0).split(":")[0] for m in _CITES_CODE.finditer(text)]
        if not cited:
            missing.insert(0, "file:line")
        elif names and not any(n.endswith(c) or c.endswith(n) for c in cited for n in names):
            missing.insert(0, "a file:line in a file you reviewed")
        if missing:
            out.append((text, missing))
    return out


# ------------------------------------------------------------ coverage --
# Two sets. REQUIRED: the files that changed since the base, computed here from git. REVIEWED: what the
# auditor declared in `reviewed_files` (changed files and context files alike). The core only compares
# them: nothing here ever adds an entry to `reviewed_files`.
#
# The base is REIN's, not the reviewer's: the merge base of the project's integration branch
# (integration_ready.resolve_branch) and HEAD. `--base` only overrides it, and only with a base at least
# as old as REIN's own (a later one hides changes), or when REIN cannot compute one.

# Untracked folders that are an agent tool's or Rein's own, never the change.
_NOT_THE_CHANGE = (".rein/", ".claude/", ".codex/", ".agents/", ".gemini/", ".orca/")


class Undeterminable(Exception):
    """The required files cannot be computed (missing ref, shallow or unrelated history). Never approval."""


class BaseRefused(Undeterminable):
    """An explicit `--base` that would hide changes REIN's own base shows."""


class CannotTell(Undeterminable):
    """Committed work cannot be told from history (no reference to compare HEAD with). Exit 126 everywhere."""


def _git(root: str, *args: str) -> bytes:
    code, out = _gitcmd.run(root, *args, text=False, optional_locks=False)
    if code != 0:
        raise Undeterminable("git %s failed" % args[0])
    return out


def resolve_commit(root: str, ref: str) -> str:
    """The commit `ref` names, or Undeterminable."""
    if not ref or ref.startswith("-"):
        raise Undeterminable("no usable base ref %r" % ref)
    try:
        sha = _git(root, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}").decode().strip()
    except Undeterminable:
        raise Undeterminable("base ref %r does not name a commit in this repository (check the ref; "
                             "`git fetch` if it is remote)" % ref)
    if not sha:
        raise Undeterminable("%r does not name a commit" % ref)
    return sha


def _names(raw: bytes) -> list:
    return [n.decode("utf-8", "replace") for n in raw.split(b"\0") if n]


def _is_ours(name: str) -> bool:
    return name == ".rein" or name.startswith(".rein/")


def merge_base(root: str, base: str) -> tuple:
    """`(merge base sha, head sha)` of `base` and HEAD. Like the integration queue, a base with zero or more
    than one merge base is not trusted; neither is a merge base that is the edge of a shallow clone."""
    base_sha = resolve_commit(root, base)
    head = resolve_commit(root, "HEAD")
    bases = _git(root, "merge-base", "--all", base_sha, head).decode().split()
    if not bases:
        raise Undeterminable("%s and HEAD share no history" % base[:12])
    if len(bases) > 1:
        raise Undeterminable("%s and HEAD have several merge bases" % base[:12])
    shallow = _git(root, "rev-parse", "--git-path", "shallow").decode().strip()
    shallow = shallow if os.path.isabs(shallow) else os.path.join(root, shallow)
    if os.path.isfile(shallow):
        with open(shallow, encoding="utf-8") as fh:
            if bases[0] in fh.read().split():
                raise Undeterminable("history is shallow at the merge base %s" % bases[0][:12])
    return bases[0], head


def has_work(root: str) -> bool:
    """Whether the working tree holds anything that is not committed (REIN's and the agent tools' own aside)."""
    for entry in _names(_git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames")):
        name = entry[3:]
        if not _is_ours(name) and not name.startswith(_NOT_THE_CHANGE):
            return True
    return False


def _declared_at(root: str, sha: str):
    """The `gate.integrationBranch` flow.config.json declares at commit `sha`: a name, "" when it declares
    none, None when that config cannot be parsed."""
    cfg = _risk.base_config(root, sha)
    if cfg is None:
        return None
    name = (cfg.get("gate") or {}).get("integrationBranch") if isinstance(cfg.get("gate"), dict) else None
    return name.strip() if isinstance(name, str) else ""


START_REF = "refs/rein/start"
NAMED_REF = "refs/rein/start-named"


def start_of_work(root: str) -> str:
    """The commit `refs/rein/start` records, when it is HEAD or an ancestor of HEAD; "" otherwise."""
    code, out = _gitcmd.run(root, "rev-parse", "--verify", "--quiet", START_REF + "^{commit}")
    sha = out.strip() if code == 0 else ""
    if sha and _gitcmd.run(root, "merge-base", "--is-ancestor", sha, "HEAD")[0] == 0:
        return sha
    return ""


def record_start(root: str, sha: str, named: bool = False) -> bool:
    """Point `refs/rein/start` at `sha`: the commit the work in a repository with no upstream started from.
    `named`: somebody chose it with `--base`. REIN cannot verify that choice, so it is also kept in
    `refs/rein/start-named`, where it stays whatever the start does next: a later review judges the work
    after it, never what was committed up to it."""
    if _gitcmd.run(root, "update-ref", "-m", "rein: start of work", START_REF, sha)[0] != 0:
        return False
    if named:
        _gitcmd.run(root, "update-ref", "-m", "rein: start of work named with --base", NAMED_REF, sha)
    return True


def named_start(root: str) -> str:
    """The commit somebody named as the start of work; "" when nobody did."""
    code, out = _gitcmd.run(root, "rev-parse", "--verify", "--quiet", NAMED_REF + "^{commit}")
    return out.strip() if code == 0 else ""


NAMED_NOTE = ("base: the start of work was named with --base (%s). REIN cannot verify who named it or why: "
              "nothing committed up to that commit was judged, and no review of later work covers it. "
              "This note stays for as long as %s exists" % ("%s", NAMED_REF))


def _own_base(root: str) -> tuple:
    """`(sha, branch, why, fatal, source)`: the base REIN computes by itself, "" with the reason when it
    cannot. `fatal` marks a reason no `rein gate` can cure (exit 126), as opposed to "no branch is known".
    `source` is "start" when the base is the recorded start of work, "no-start" when only one is missing.

    The integration branch is the BASE's to name, never the change's: the remote's default (or the only local
    branch) gives a first base, and what flow.config.json declares AT that base wins, recomputed once. The
    working tree's own `gate.integrationBranch` is used only where nothing else can say, and then only when
    the base it leads to declares the same branch (or it picks between the remote's own candidates).

    HEAD on the tip of a local integration branch with nothing upstream: the commits that are the change
    cannot be told from the history they sit on, whatever the working tree holds. The base is then the
    recorded start of work (`refs/rein/start`), and with none recorded there is no base at all."""
    independent = _ready.resolve_branch(root, {})
    decided = independent if independent["name"] else _ready.resolve_branch(root)
    if not decided["name"]:
        return ("", "", decided["reason"] or "no integration branch is known",
                decided["source"] == _ready.UNDECLARED, "")
    name = decided["name"]
    try:
        sha, head = merge_base(root, decided["ref"])
        at_base = _declared_at(root, sha)
        if at_base and at_base != name:
            name, decided = at_base, _ready.resolve_branch(root, {"gate": {"integrationBranch": at_base}})
            sha, head = merge_base(root, decided["ref"])
            if _declared_at(root, sha) != at_base:
                return "", name, ("gate.integrationBranch is declared inconsistently: the base of %s (%s) does "
                                  "not declare %s" % (at_base, sha[:12], at_base)), True, ""
    except Undeterminable as exc:
        return "", name, str(exc), False, ""
    if at_base is None:
        return "", name, "flow.config.json at the base %s does not parse" % sha[:12], True, ""
    trusted = bool(independent["name"]) or name in _ready.candidates(root)
    if not trusted and not at_base:
        return "", name, ("gate.integrationBranch (%s) is declared by the change itself, not by the base it "
                          "leads to (%s)" % (name, sha[:12])), False, ""
    upstream = _gitcmd.run(root, "rev-parse", "--verify", "--quiet", "refs/remotes/" + decided["ref"])[0] == 0
    if sha == head and not trusted:
        return "", name, ("gate.integrationBranch names %s, the branch HEAD is the tip of, and nothing but this "
                          "tree says so" % name), True, ""
    if sha == head and not upstream:
        start = start_of_work(root)
        if not start:
            return "", name, ("HEAD is the tip of %s, no upstream reference exists to compare with and no start "
                              "of work is recorded" % name), True, "no-start"
        return start, name, "", False, "start"
    return sha, name, "", False, ""


CANNOT_TELL = "cannot determine the change (%s): pass --base <sha> or declare gate.integrationBranch"
NO_START = ("cannot determine the change (%s): name the commit this work started from once, with "
            "`rein gate --base <sha>` (REIN records it, and says in every status that it was named, not "
            "verified), or work on a branch. With a single commit: commit the work, then name the first commit")


def change_base(root: str, override: str = "", strict: bool = True) -> dict:
    """`{"sha", "given", "branch"}`: the commit the change is judged from. REIN's own is the merge base of
    the integration branch and HEAD; when that is HEAD itself, with no upstream reference, it is the recorded
    start of work (`"start": True`), and CannotTell when none is recorded: uncommitted work on top never
    turns the commits under it into history.

    `override` (`--base`) is accepted when REIN cannot compute its own, or when it is that base or older (a
    later one would hide the changes between them); `given` says the caller chose it, and `recordable` that
    it is the start of work a full gate records. An override that names HEAD, where that is not REIN's own
    base, is refused: it would call everything committed "history". Only a task gate (`strict=False`, which
    certifies nothing) takes it, for the uncommitted work of a dirty tree. Raises Undeterminable; CannotTell
    is its exit-126 kind."""
    root = os.path.abspath(root)
    mine, branch, why, fatal, source = _own_base(root)
    if not override:
        if not mine:
            if source == "no-start":
                raise CannotTell(NO_START % why)
            raise (CannotTell if fatal else Undeterminable)(
                CANNOT_TELL % why.replace("; declare gate.integrationBranch", "") if fatal else
                "REIN cannot compute the base (%s): pass --base <the ref the change started from>" % why)
        return {"sha": mine, "given": False, "branch": branch, "start": source == "start"}
    chosen = resolve_commit(root, override)
    if chosen == mine:  # REIN's own base, named: nothing is hidden
        return {"sha": mine, "given": False, "branch": branch, "start": source == "start"}
    if mine and chosen != mine and _gitcmd.run(root, "merge-base", "--is-ancestor", chosen, mine)[0] != 0:
        raise BaseRefused("--base %s is newer than the base REIN computes from %s (%s): a later base hides "
                          "what changed in between" % (override, branch, mine[:12]))
    head = resolve_commit(root, "HEAD")
    if chosen == head and (strict or not has_work(root)):
        raise CannotTell(CANNOT_TELL % ("--base %s names HEAD, so every commit of the change would count as "
                                        "history" % override))
    if chosen != head and _gitcmd.run(root, "merge-base", "--is-ancestor", head, chosen)[0] == 0:
        # A commit that descends from HEAD holds all of HEAD: as a base it is HEAD, by another name.
        raise CannotTell(CANNOT_TELL % ("--base %s already contains HEAD, so every commit of the change would "
                                        "count as history" % override))
    return {"sha": chosen, "given": True, "branch": branch, "start": False,
            "recordable": source == "no-start"}


def review_base(root: str, override: str = "") -> str:
    """The sha of `change_base`."""
    return change_base(root, override)["sha"]


def required_changes(root: str, base: str) -> dict:
    """What changed from the merge base of `base` and HEAD to the working tree, in `root`.

    `{"base", "head", "merge_base", "files": [...], "deleted": [...]}` (`deleted` is part of `files`).
    The working tree counts, not only commits: an edit nobody has committed yet is still part of what the
    review must cover. Paths are relative to `root`."""
    root = os.path.abspath(root)
    base_sha = resolve_commit(root, base)
    merge, head = merge_base(root, base_sha)
    changed, deleted = set(), set()
    parts = _names(_git(root, "diff", "--name-status", "-z", "--no-renames", "--relative", merge))
    for status, name in zip(parts[0::2], parts[1::2]):
        if _is_ours(name):
            continue
        changed.add(name)
        if status.startswith("D"):
            deleted.add(name)
    for name in _names(_git(root, "ls-files", "--others", "--exclude-standard", "-z")):
        if not name.startswith(_NOT_THE_CHANGE):
            changed.add(name)
    # `git update-index --assume-unchanged` / `--skip-worktree` tell git not to look at a file, so the diff
    # above does not show an edit to it: its content is compared here instead.
    import affected as _affected  # affected is the heavier module; only this listing needs it
    for name in _affected.hidden_edits(root):
        if not _is_ours(name):
            changed.add(name)
            if not os.path.lexists(os.path.join(root, name)):
                deleted.add(name)
    return {"base": base_sha, "head": head, "merge_base": merge,
            "files": sorted(changed), "deleted": sorted(deleted)}


def moved_files(root: str, old: str, new: str) -> list:
    """Files that differ between two commits (the reviewed base and the current one), relative to `root`."""
    parts = _names(_git(os.path.abspath(root), "diff", "--name-only", "-z", "--no-renames", "--relative", old, new))
    return sorted(n for n in parts if not _is_ours(n))


def plan_paths(root: str, change: str = "") -> list:
    """Every `Paths:` glob of the change's plan; [] when there is no readable plan."""
    try:
        plan = _detect.read_plan(root, change=change)
    except Exception:  # a plan that cannot be read adds no scope; the reviewed files still count
        return []
    out = []
    for task in plan.get("tasks") or []:
        for glob in _plan.split_paths(task.get("paths")):
            if glob not in out:
                out.append(glob)
    return out


def _in_scope(name: str, globs: list) -> bool:
    return any(_plan.glob_covers(g, name) for g in globs)


def record_review(
    root: str,
    change: str,
    verdict: str,
    files: list[str],
    findings: list[str],
    reviewer: str,
    agent: str = "",
    base: str = "",
) -> dict:
    """Write a review episode. Raises ValueError on anything that would make it a lie, and Undeterminable
    (BaseRefused for an `--base` that hides changes) when there is no base to judge it from.

    The episode records the base the change is judged from (`review_base`: REIN's, or `base` where that is
    allowed) and head, and an APPROVED must cover every file that changed since that base: a file the
    reviewer did not declare is named in the refusal. A change with nothing in it is not approved. A declared
    path that no longer exists is accepted only when it is a deletion the base requires, and goes to
    `deleted_files`, never to `reviewed_files`."""
    if verdict not in VERDICTS:
        raise ValueError(f"verdict must be one of {VERDICTS}, got {verdict!r}")
    if not reviewer.strip():
        raise ValueError("reviewer must be named -- an anonymous verdict cannot be attributed")
    if is_implementer(reviewer):
        raise ValueError(f"reviewer cannot be {IMPLEMENTER!r}: no agent approves its own implementation")
    if not files:
        raise ValueError("reviewed_files cannot be empty -- declare what you actually inspected")

    parsed_findings = _normalize_findings(findings)
    if any(not f["text"].strip() for f in parsed_findings):
        raise ValueError("a finding must carry non-empty text -- an empty finding informs no one")
    has_blocking = any(f["severity"] == "BLOCKING" for f in parsed_findings)
    if verdict == "CHANGES_REQUESTED" and not has_blocking:
        raise ValueError(
            "D2: CHANGES_REQUESTED requires at least one BLOCKING finding"
        )
    if verdict == "APPROVED" and has_blocking:
        raise ValueError(
            "D2: APPROVED tolerates no BLOCKING findings"
        )

    root = os.path.abspath(root)
    required = required_changes(root, review_base(root, base))  # Undeterminable: no base, no review
    if verdict == "APPROVED" and not required["files"]:
        raise ValueError("nothing changed since the base %s: there is no change to approve (an explicit "
                         "--base cannot move the base past the change)" % required["base"][:12])
    reviewed: dict[str, dict] = {}
    deleted_declared: list[str] = []
    missing: list[str] = []
    for rel in files:
        path = rel if os.path.isabs(rel) else os.path.join(root, rel)
        name = os.path.relpath(path, root)
        identity = file_identity(path)
        if identity is None:
            if name in required["deleted"] and not os.path.lexists(path):
                deleted_declared.append(name)
            else:
                missing.append(rel)
            continue
        reviewed[name] = identity
    if missing:
        raise ValueError(f"declared files that do not exist: {', '.join(missing)}")
    if not reviewed:
        raise ValueError("reviewed_files cannot be empty -- declare at least one file you inspected")
    if verdict == "APPROVED":
        uncovered = [f for f in required["files"] if f not in reviewed and f not in deleted_declared]
        if uncovered:
            raise ValueError(
                f"APPROVED does not cover every file changed since the base {required['base'][:12]}: missing "
                f"{', '.join(uncovered)} -- inspect them and declare them in --files (a deleted file too)")

    episode = {
        "schema": EPISODE_SCHEMA,
        "change": change,
        "verdict": verdict,
        "reviewer_actor": reviewer.strip(),
        "agent": agent or reviewer.strip(),
        "reviewed_files": reviewed,
        "reviewed_state_hash": state_hash(reviewed, deleted_declared),
        "findings": parsed_findings,
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "rein_version": VERSION,
        "base": required["base"],
        "head": required["head"],
        "deleted_files": sorted(deleted_declared),
    }

    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    out_dir = os.path.join(root, EPISODE_DIR, f"{stamp}-{change or 'change'}")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "episode.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(episode, fh, indent=2, sort_keys=True)
        fh.write("\n")
    return {**episode, "path": path}


def _episodes(root: str) -> list:
    """Every readable episode of this schema under `root`, oldest first (by its timestamped directory)."""
    base = os.path.join(os.path.abspath(root), EPISODE_DIR)
    out = []
    for entry in sorted(os.listdir(base)) if os.path.isdir(base) else ():
        path = os.path.join(base, entry, "episode.json")
        try:
            with open(path, encoding="utf-8") as fh:
                episode = json.load(fh)
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(episode, dict) and episode.get("schema") == EPISODE_SCHEMA:
            out.append(dict(episode, path=path))
    return out


def latest_episode(root: str, change: str = "") -> dict | None:
    found = [e for e in _episodes(root) if not change or e.get("change") == change]
    return found[-1] if found else None


def bound_episode(root: str, base_sha: str) -> dict | None:
    """The latest episode, of whatever change name, that is about THIS change: recorded from the same base,
    and naming at least one file the change touches. `.rein/` is untracked and travels between branches, so
    the last episode in a checkout may be another change's: it neither approves this one nor makes it stale."""
    required = set(required_changes(root, base_sha)["files"])
    found = [e for e in _episodes(root) if e.get("base") == base_sha and required & (
        set(e.get("reviewed_files") or {}) | set(e.get("deleted_files") or []))]
    return found[-1] if found else None


def check_review(root: str, change: str = "", base: str = "", bound: bool = False) -> dict:
    """Does an APPROVED review still apply to the code as it is right now? The one rule every caller shares.

    Ways to fail, each reported explicitly rather than as a bare False: no review, not approved, an episode
    that records no base, approved for a state the code has since left, a file changed that the review never
    covered, or a base that moved onto what the review rests on. `undeterminable` is none of those: the
    required files could not be computed, so nothing is approved and nothing is called stale (exit 126).

    The required files are judged from REIN's base (`review_base`); `base` is only an override of it.

    `bound` (no change was named): only an episode that binds this change counts (`bound_episode`).

    `state` is one word: approved, stale, not_approved, undeterminable or missing."""
    episode = latest_episode(root, change)
    try:
        # An episode about THIS change recorded under another name never approves the named one, but its
        # later CHANGES_REQUESTED cannot be hidden by asking under another change name.
        mine = bound_episode(root, review_base(root, base))
    except Undeterminable:
        mine = episode  # no base to bind by: the latest episode is judged, and comes out undeterminable below
    if bound:
        episode = mine
    elif mine is not None and mine.get("verdict") != "APPROVED" and (
            episode is None or mine.get("path", "") > episode.get("path", "")):
        episode = mine  # a later refusal of this very change, under any name, is not out-named
    if episode is None:
        return {"ok": False, "reason": "no review episode recorded", "verdict": "", "stale": False, "changed": [],
                "coverage": "missing", "state": "missing", "uncovered": [], "undeterminable": False,
                "base_moved": False, "moved_files": [], "note": "", "findings": []}

    problems = []
    if episode.get("verdict") != "APPROVED":
        problems.append(f"verdict is {episode.get('verdict')!r}")
    actor = (episode.get("reviewer_actor") or "").strip()
    if not actor or is_implementer(actor):
        problems.append(f"reviewer_actor is {actor!r}")

    root = os.path.abspath(root)
    reviewed_files = episode.get("reviewed_files") or {}
    deleted = [d for d in episode.get("deleted_files") or [] if isinstance(d, str)]
    changed: list[str] = []
    current: dict[str, dict] = {}
    for rel, recorded in reviewed_files.items():
        now = file_identity(os.path.join(root, rel))
        if now is None:
            changed.append(f"{rel} (deleted)")
            continue
        current[rel] = now
        if now != recorded:
            changed.append(rel if now["sha256"] != (recorded or {}).get("sha256") else f"{rel} (mode)")
    changed += [f"{rel} (recreated)" for rel in deleted if os.path.lexists(os.path.join(root, rel))]

    stale = bool(changed) or state_hash(current, deleted) != episode.get("reviewed_state_hash")
    if stale:
        problems.append("the reviewed state has changed since approval")

    coverage, uncovered, moved, note, base_moved, undetermined = "undeterminable", [], [], "", False, ""
    reviewed_base = str(episode.get("base") or "")
    try:
        coverage, uncovered, moved, note, base_moved = _coverage(root, change, episode, reviewed_base, base)
    except Undeterminable as exc:
        undetermined = str(exc)
    if uncovered:
        stale = True
        problems.append("changed since the base but never reviewed: " + ", ".join(uncovered[:10]))
    if moved:
        stale = True
        problems.append("the base moved onto what the review rests on (reviewed files or plan Paths): "
                        + ", ".join(moved[:10]))
    if not reviewed_base:
        problems.append("the episode records no base, so what changed was never compared: re-record it")
    undeterminable = bool(undetermined) and not problems
    if undetermined:
        problems.append("cannot determine which files need review: " + undetermined)

    state = ("undeterminable" if undeterminable else "stale" if stale else "not_approved" if problems
             else "approved")
    return {
        "ok": not problems,
        "reason": "; ".join(problems),
        "verdict": episode.get("verdict", ""),
        "reviewer": actor,
        "stale": stale,
        "changed": changed,
        "episode": episode.get("path", ""),
        "episode_base": reviewed_base,
        "findings": _normalize_findings(episode.get("findings", [])),
        "coverage": coverage,
        "state": state,
        "uncovered": uncovered,
        "undeterminable": undeterminable,
        "base_moved": base_moved,
        "moved_files": moved,
        "note": note,
    }


def _base_holds_reviewed(root: str, commit: str, path: str, episode: dict) -> bool:
    """Whether what `commit` holds at `path` is exactly what the episode reviewed there (the same bytes and
    mode, or the declared deletion). Then the base did not move onto the review: the reviewed change itself
    entered it, which is what integrating an approved change does."""
    code, out = _gitcmd.run(root, "ls-tree", "-z", commit, "--", path, text=False, optional_locks=False)
    entry = out.split(b"\0")[0] if code == 0 else b""
    if path in set(episode.get("deleted_files") or []):
        return code == 0 and not entry
    recorded = (episode.get("reviewed_files") or {}).get(path)
    if not entry or not isinstance(recorded, dict):
        return False
    mode, kind, blob = entry.split(b"\t")[0].decode().split()
    if kind != "blob" or mode != recorded.get("mode"):
        return False
    code, data = _gitcmd.run(root, "cat-file", "blob", blob, text=False, optional_locks=False)
    return code == 0 and hashlib.sha256(data).hexdigest() == recorded.get("sha256")


def _coverage(root: str, change: str, episode: dict, reviewed_base: str, override: str):
    """`(coverage, uncovered, moved_files, note, base_moved)`; raises Undeterminable.

    Required files are computed from the current base, so a change rebased onto a moved base is judged
    by what it changes now. A moved base spoils the review only if what entered it touches a reviewed
    file or the plan's `Paths` with anything but the reviewed content itself; the interactions the auditor never named are the certification's."""
    current_sha = resolve_commit(root, review_base(root, override))
    required = required_changes(root, current_sha)
    declared_deleted = set(episode.get("deleted_files") or [])
    reviewed = set(episode.get("reviewed_files") or {})
    # A deletion is covered only while the path is still absent: a recreated path has bytes nobody hashed.
    still_deleted = {f for f in declared_deleted if not os.path.lexists(os.path.join(root, f))}
    uncovered = [f for f in required["files"] if f not in reviewed and f not in still_deleted]
    moved, note, base_moved = [], "", False
    reviewed_sha = resolve_commit(root, reviewed_base) if reviewed_base else ""  # a base that vanished is 126
    if reviewed_sha and current_sha != reviewed_sha:
        base_moved = True
        entered = moved_files(root, reviewed_sha, current_sha)
        globs = plan_paths(root, change)
        moved = [f for f in entered if (f in reviewed or f in declared_deleted or _in_scope(f, globs))
                 and not _base_holds_reviewed(root, current_sha, f, episode)]
        if not moved:
            note = ("base moved since the review (%s -> %s), %d file(s) entered, none reviewed or inside the plan "
                    "Paths: the review stands" % (reviewed_sha[:12], current_sha[:12], len(entered)))
    return ("incomplete" if uncovered else "covered"), uncovered, moved, note, base_moved


# ------------------------------------------------------------------- gate --
# Did the commands PASS, with distinct exit codes so a dead environment is never reported as bad code.

GATE_GREEN = "green"
GATE_RED = "red"
GATE_SETUP = "setup"

EXIT_GREEN = 0
EXIT_RED = 1
EXIT_SETUP = 126

# What a gate is made of: `testOne` and `serve` are never gate slots (a gate runs no custom slot).
GATE_SLOTS = ("test", "lint", "typecheck", "build", "testIntegration")
# Checks the project declared (`gate.alwaysRun`, `gate.areas`, a plan's `Verification:` commands) count like a
# slot: a red one is a red gate. gate_run names them `alwaysRun#<n>`, `areas:<glob>#<n>`, `full#<n>`, `verify#<n>`.
DECLARED_SLOT_PREFIXES = ("alwaysRun#", "areas:", "full#", "verify#")


def is_gate_slot(slot: str) -> bool:
    """Whether a result of a gate report decides the gate: a gate slot, or a check the project declared."""
    return slot in GATE_SLOTS or str(slot).startswith(DECLARED_SLOT_PREFIXES)


COVERED_BY_CERTIFIER = ("every check is covered by the certifier (gate.certifier): nothing ran here, so this "
                        "certifies nothing locally -- `rein status` asks the certifier")

# Outcomes that mean the environment failed, not the code.
_SETUP_OUTCOMES = ("not_invocable", "timeout")
_PASS_OUTCOMES = ("ok",)


def decide_gate(report: dict, review: dict = None, require_review: bool = False,
                verify_policy: dict = None, serve: dict = None, render: dict = None,
                allow_empty: bool = False, covered: bool = False) -> dict:
    """Did the configured gate commands pass? Pure -- runs nothing.

    `covered`: every check the certification requires is the declared certifier's, so nothing is run here
    and nothing can fail here; the gate is green and says it certifies nothing locally (`rein status` asks
    the certifier).

    Setup beats red, always: an environment that cannot run half its checks has not earned the right to call
    the code wrong. And a check that never ran is not a check that passed (stricter than the precheck, which
    runs BEFORE the work and may warn).
    """
    results = (report or {}).get("results") or {}

    setup, failed, passed, ignored, unobserved = [], [], [], [], []
    causes = {}  # slot -> why it could not be invoked (gate_run's `cause`), when the run said
    for slot in sorted(results):
        res = results[slot] or {}
        outcome = res.get("outcome", "")
        if not is_gate_slot(slot):
            ignored.append(f"{slot} [{outcome}]")
            continue
        if outcome in _SETUP_OUTCOMES or not res.get("invocable", True):
            setup.append(f"{slot} [{outcome or 'unknown'}]")
            if res.get("cause"):
                causes[setup[-1]] = str(res["cause"])
        elif outcome == "not_observed":
            unobserved.append(slot)
        elif outcome in _PASS_OUTCOMES:
            passed.append(slot)
        elif outcome == "skipped":
            # Configured but deliberately not run this time; it proves nothing
            # either way, so it neither passes nor blocks.
            ignored.append(f"{slot} [skipped]")
        else:
            failed.append(f"{slot} [{outcome or 'unknown'}] exit={res.get('exitCode')}"
                          + (" -- the test command ran no tests" if outcome == "proves_nothing"
                             and res.get("zeroTests") else ""))

    if setup:
        return _verdict(GATE_SETUP, EXIT_SETUP,
                        "could not be invoked: " + ", ".join(
                            "%s (%s)" % (item, causes[item]) if item in causes else item for item in setup) +
                        " -- a setup problem, not a code problem",
                        setup, failed, passed, ignored)

    if failed:
        return _verdict(GATE_RED, EXIT_RED, "failed: " + ", ".join(failed),
                        setup, failed, passed, ignored)

    if unobserved:
        # Exit 0 from a runner nothing here can read: not a pass, and not a failure of the code either.
        if any((results[slot] or {}).get("evidenceDeclared") for slot in unobserved):
            reason = ("tests not observed: %s exited 0, and the declared gate.testEvidence did not match its "
                      "output (or counted zero tests)" % ", ".join(unobserved))
        else:
            reason = ("tests not observed: %s exited 0 and nothing in its output says a test ran -- declare "
                      "gate.testEvidence (a regular expression the runner's summary of the tests it ran "
                      "matches)" % ", ".join(unobserved))
        return _verdict(GATE_SETUP, EXIT_SETUP, reason, setup, failed, passed, ignored)

    if (report or {}).get("treeChanged"):
        # The checks ran on a tree that moved under them: they judged neither the one before nor the one after.
        return _verdict(GATE_RED, EXIT_RED,
                        "the tree changed while the checks ran (%s): this run is evidence for no tree -- make the "
                        "checks leave the tree alone and run again"
                        % ", ".join([str(f) for f in report.get("changedDuringRun") or ["?"]][:10]),
                        setup, failed, passed, ignored)

    if not passed and covered:
        passed = [COVERED_BY_CERTIFIER]

    if not passed and allow_empty and not require_review:
        # A task-level gate whose change reaches no test, in a repo without lint or
        # typecheck: nothing to check at this level. The full suite runs before the audit.
        return _verdict(GATE_GREEN, EXIT_GREEN,
                        "nothing to check at task level: " + (", ".join(ignored) or "no gate slot applies"),
                        setup, failed, passed, ignored)

    if not passed:
        # Nothing ran: green here would be a gate that reports success because it checked nothing at all.
        return _verdict(GATE_SETUP, EXIT_SETUP,
                        "no gate command ran -- nothing was verified, so nothing is proven",
                        setup, failed, passed, ignored)

    # The commands passed. On a frontend subtype that is not enough: nobody has looked at the UI until a real
    # render is observed, so without evidence (and no way to get it) the gate stays at 126.
    vp = verify_policy or {}
    if vp.get("mode") == "rendered":
        if render is not None:
            # Evidence exists, so whether a render was POSSIBLE is settled --
            # somebody managed to look. Only its content is in question.
            outcome = decide_render_outcome(render)
            if outcome["failed"]:
                return _verdict(GATE_RED, EXIT_RED, f"the render failed: {outcome['reason']}",
                                setup, failed, passed, ignored)
            passed = passed + ["render"]
        else:
            dispatch = decide_render_dispatch(vp, serve)
            reason = (f"cannot be attempted: {dispatch['reason']} -- set commands.serve and make a "
                      f"browser tool reachable" if dispatch["unverified"]
                      else "none was recorded -- a passing suite does not show whether the UI works")
            return _verdict(GATE_SETUP, EXIT_SETUP,
                            f"a real browser render is required here and {reason}",
                            setup, failed, passed, ignored)

    if require_review:
        rev = review or {}
        if rev.get("undeterminable"):
            # The files that need review could not be computed: neither approved nor refused.
            return _verdict(GATE_SETUP, EXIT_SETUP,
                            "review gate cannot be decided: " + (rev.get("reason") or "unknown"),
                            setup, failed, passed, ignored)
        if not rev.get("ok"):
            return _verdict(GATE_RED, EXIT_RED,
                            "review gate not satisfied: " + (rev.get("reason") or "no review recorded"),
                            setup, failed, passed, ignored)

    return _verdict(GATE_GREEN, EXIT_GREEN,
                    COVERED_BY_CERTIFIER if passed == [COVERED_BY_CERTIFIER] else "passed: " + ", ".join(passed),
                    setup, failed, passed, ignored)


# ------------------------------------------------------------- render --
# "The tests pass but the UI is broken": every frontend subtype has `verifyPolicy.mode = "rendered"`, so a real
# browser render must be OBSERVED, not inferred from a green suite.


def decide_render_dispatch(verify_policy: dict = None, serve: dict = None) -> dict:
    """Can a render even be attempted? ("We could not look" is not "we looked and it broke".)"""
    vp = verify_policy or {}
    if vp.get("mode") != "rendered":
        return {"dispatch": False, "unverified": False, "reason": ""}
    if not (vp.get("tools") or []):
        return {"dispatch": False, "unverified": True, "reason": "no browser tool reachable"}
    sv = serve or {}
    if not sv.get("command") or not sv.get("url"):
        return {"dispatch": False, "unverified": True,
                "reason": "no serve command/url is configured"}
    return {"dispatch": True, "unverified": False, "reason": ""}


def decide_render_outcome(render: dict = None) -> dict:
    """Did the render prove anything? `rendered: true` with no facts alongside it is a failed render."""
    r = render or {}
    status = r.get("httpStatus")
    status_ok = isinstance(status, int) and not isinstance(status, bool) and 200 <= status < 300
    evidence = r.get("evidence")
    evidence = evidence if isinstance(evidence, list) else []

    if not r.get("rendered"):
        return {"failed": True, "reason": "rendered=false"}
    if not status_ok:
        shown = "is absent" if status is None else f"{status} is not 2xx"
        return {"failed": True, "reason": f"httpStatus {shown}"}
    if not evidence:
        return {"failed": True, "reason": "rendered=true but evidence is empty"}
    return {"failed": False, "reason": ""}


def _verdict(decision, exit_code, reason, setup, failed, passed, ignored) -> dict:
    return {
        "decision": decision,
        "exit": exit_code,
        "reason": reason,
        "setup": setup,
        "failed": failed,
        "passed": passed,
        "ignored": ignored,
    }
