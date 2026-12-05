#!/usr/bin/env python3
"""Deterministic gates: what is next, and whether a review still stands.

Both exist for the same reason, taken straight from the origin project's
`change-run-auto`:

    Stop conditions are read from a verifiable signal -- never from the model's
    impression that "this is probably enough".

A loop whose stop condition is an agent setting `done: true` on itself has no
gate at all; it has a suggestion. `next_task()` answers "is there a task to do,
and may it be claimed" from the plan alone, and `check_review()` answers "does
the approval still apply to this code" from content hashes alone. Neither asks a
model anything.

The review episode is the second half of the origin project's rule that an
APPROVED verdict is only valid for the exact state reviewed: if the code changes
after approval, the review is STALE and must be re-run. Without that, an agent
can be approved and then quietly keep editing.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import subprocess
import time

import plan as _plan
from version import VERSION

EPISODE_DIR = ".rein/reviews"
VERDICTS = ("APPROVED", "CHANGES_REQUESTED")
IMPLEMENTER = "implementer"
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


# ------------------------------------------------------------- next task --


def next_task(root: str = ".", source: str = "", change: str = "", configured: str = "") -> dict:
    """The deterministic answer to "what may be worked on now".

    `ready` is the signal a bounded loop stops on. It is false for a *reason*,
    always named, so a caller never has to infer why nothing happened.
    """
    plan = _plan.read_plan(root, source=source, change=change, configured=configured)
    if not plan["exists"]:
        # `error` already names the real problem (D3) -- for an openspec
        # source with no change, `path` is "" and there is no location to
        # report a NOT FOUND at.
        reason = plan.get("error") or f"no plan at {plan['path']}"
        return {"ready": False, "reason": reason, "planPath": plan["path"],
                "taskId": "", "title": "", "humanReview": False, "verification": "",
                "remaining": 0, "blockedBy": [], "unresolvableDeps": []}

    pending = plan["pending"]
    ordered, stuck = _plan.order_by_dependencies(pending)
    done_ids = {t["id"] for t in plan["tasks"] if t["checked"]}
    pending_ids = {t["id"] for t in pending}

    base = {
        "planPath": plan["path"],
        "remaining": len(pending),
        "unresolvableDeps": stuck,
        "blockedBy": [],
        "taskId": "",
        "title": "",
        "humanReview": False,
        "verification": "",
    }

    if not pending:
        return {**base, "ready": False, "reason": "no pending tasks"}

    for task in ordered:
        # A dependency that is neither done nor still pending does not exist:
        # treat it as satisfied rather than deadlocking on a typo'd id.
        unmet = [d for d in task.get("dependsOn", []) if d in pending_ids and d not in done_ids]
        if unmet:
            continue
        return {
            **base,
            "ready": True,
            "reason": "",
            "taskId": task["id"],
            "title": task["title"],
            "humanReview": bool(task.get("humanReview")),
            "verification": task.get("verification", ""),
        }

    first = ordered[0]
    return {
        **base,
        "ready": False,
        "reason": f"every pending task is blocked by an unfinished dependency (e.g. {first['id']})",
        "blockedBy": [d for d in first.get("dependsOn", []) if d not in done_ids],
    }


# ---------------------------------------------------------- review episode --


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def state_hash(reviewed_files: dict[str, str]) -> str:
    """sha256 over the sorted JSON of {path: content-hash}.

    Sorted and canonical so the same reviewed set always yields the same hash on
    any machine -- the gate compares hashes, so an unstable definition would make
    every review look stale.
    """
    canonical = json.dumps(reviewed_files, sort_keys=True, separators=(",", ":"))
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

# Untracked folders that are an agent tool's or Rein's own, never the change.
_NOT_THE_CHANGE = (".rein/", ".claude/", ".codex/", ".agents/", ".gemini/", ".orca/")


class Undeterminable(Exception):
    """The required files cannot be computed (missing ref, shallow or unrelated history). Never approval."""


def _git(root: str, *args: str) -> bytes:
    try:
        proc = subprocess.run(["git", "--no-optional-locks", "-C", root, *args], capture_output=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as exc:
        raise Undeterminable("git could not run: %s" % exc)
    if proc.returncode != 0:
        raise Undeterminable("git %s failed: %s" % (args[0], proc.stderr.decode("utf-8", "replace").strip()[:200]))
    return proc.stdout


def resolve_commit(root: str, ref: str) -> str:
    """The commit `ref` names, or Undeterminable."""
    if not ref or ref.startswith("-"):
        raise Undeterminable("no usable base ref %r" % ref)
    try:
        sha = _git(root, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}").decode().strip()
    except Undeterminable as exc:
        if "could not run" in str(exc):
            raise
        raise Undeterminable("base ref %r does not name a commit in this repository (check the ref; "
                             "`git fetch` if it is remote)" % ref)
    if not sha:
        raise Undeterminable("%r does not name a commit" % ref)
    return sha


def _names(raw: bytes) -> list:
    return [n.decode("utf-8", "replace") for n in raw.split(b"\0") if n]


def _is_ours(name: str) -> bool:
    return name == ".rein" or name.startswith(".rein/")


def required_changes(root: str, base: str) -> dict:
    """What changed from the merge base of `base` and HEAD to the working tree, in `root`.

    `{"base", "head", "merge_base", "files": [...], "deleted": [...]}` (`deleted` is part of `files`).
    The working tree counts, not only commits: an edit nobody has committed yet is still part of what the
    review must cover. Paths are relative to `root`. Like the integration queue, a base with zero or more
    than one merge base is not trusted; neither is a merge base that is the edge of a shallow clone."""
    root = os.path.abspath(root)
    base_sha = resolve_commit(root, base)
    head = resolve_commit(root, "HEAD")
    bases = _git(root, "merge-base", "--all", base_sha, head).decode().split()
    if not bases:
        raise Undeterminable("%s and HEAD share no history" % base[:12])
    if len(bases) > 1:
        raise Undeterminable("%s and HEAD have several merge bases" % base[:12])
    merge_base = bases[0]
    shallow = _git(root, "rev-parse", "--git-path", "shallow").decode().strip()
    shallow = shallow if os.path.isabs(shallow) else os.path.join(root, shallow)
    if os.path.isfile(shallow):
        with open(shallow, encoding="utf-8") as fh:
            if merge_base in fh.read().split():
                raise Undeterminable("history is shallow at the merge base %s" % merge_base[:12])
    changed, deleted = set(), set()
    parts = _names(_git(root, "diff", "--name-status", "-z", "--no-renames", "--relative", merge_base))
    for status, name in zip(parts[0::2], parts[1::2]):
        if _is_ours(name):
            continue
        changed.add(name)
        if status.startswith("D"):
            deleted.add(name)
    for name in _names(_git(root, "ls-files", "--others", "--exclude-standard", "-z")):
        if not name.startswith(_NOT_THE_CHANGE):
            changed.add(name)
    return {"base": base_sha, "head": head, "merge_base": merge_base,
            "files": sorted(changed), "deleted": sorted(deleted)}


def moved_files(root: str, old: str, new: str) -> list:
    """Files that differ between two commits (the reviewed base and the current one), relative to `root`."""
    parts = _names(_git(os.path.abspath(root), "diff", "--name-only", "-z", "--no-renames", "--relative", old, new))
    return sorted(n for n in parts if not _is_ours(n))


def _parse_paths(value) -> list:
    """The globs of a plan `Paths:` field (the same rule as ship_state.parse_paths, which the driver owns)."""
    items = value if isinstance(value, list) else re.split(r"(?:[,\s]+)(?![^{]*\})", str(value or ""))
    out = []
    for item in items:
        glob = str(item).strip().strip("`").strip()
        if glob and glob.lower() not in ("none", "n/a", "-") and glob not in out:
            out.append(glob)
    return out


def plan_paths(root: str, change: str = "") -> list:
    """Every `Paths:` glob of the change's plan; [] when there is no readable plan."""
    try:
        plan = _plan.read_plan(root, change=change)
    except Exception:  # a plan that cannot be read adds no scope; the reviewed files still count
        return []
    out = []
    for task in plan.get("tasks") or []:
        for glob in _parse_paths(task.get("paths")):
            if glob not in out:
                out.append(glob)
    return out


def _in_scope(name: str, globs: list) -> bool:
    return any(fnmatch.fnmatch(name, g) or fnmatch.fnmatch("/" + name, g) for g in globs)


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
    """Write a review episode. Raises ValueError on anything that would make it a lie.

    With `base` (a ref), the episode also records `base` (its sha) and `head`, and an APPROVED must
    cover every file that changed since that base: a file the reviewer did not declare is named in the
    refusal. A declared path that no longer exists is accepted only when it is a deletion the base
    requires, and goes to `deleted_files`, never to `reviewed_files`."""
    if verdict not in VERDICTS:
        raise ValueError(f"verdict must be one of {VERDICTS}, got {verdict!r}")
    if not reviewer.strip():
        raise ValueError("reviewer must be named -- an anonymous verdict cannot be attributed")
    if reviewer.strip() == IMPLEMENTER:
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
    required = None
    if base:
        try:
            required = required_changes(root, base)
        except Undeterminable as exc:
            raise ValueError(f"cannot determine the files that need review against {base!r}: {exc}")
    reviewed: dict[str, str] = {}
    deleted_declared: list[str] = []
    missing: list[str] = []
    for rel in files:
        path = rel if os.path.isabs(rel) else os.path.join(root, rel)
        if not os.path.isfile(path):
            name = os.path.relpath(path, root)
            if required is not None and name in required["deleted"] and not os.path.exists(path):
                deleted_declared.append(name)
            else:
                missing.append(rel)
            continue
        reviewed[os.path.relpath(path, root)] = _sha256_file(path)
    if missing:
        raise ValueError(f"declared files that do not exist: {', '.join(missing)}")
    if not reviewed:
        raise ValueError("reviewed_files cannot be empty -- declare at least one file you inspected")
    if required is not None and verdict == "APPROVED":
        uncovered = [f for f in required["files"] if f not in reviewed and f not in deleted_declared]
        if uncovered:
            raise ValueError(
                f"APPROVED does not cover every file changed since {base!r}: missing {', '.join(uncovered)} "
                "-- inspect them and declare them in --files (a deleted file too)")

    episode = {
        "schema": 1,
        "change": change,
        "verdict": verdict,
        "reviewer_actor": reviewer.strip(),
        "agent": agent or reviewer.strip(),
        "reviewed_files": reviewed,
        "reviewed_state_hash": state_hash(reviewed),
        "findings": parsed_findings,
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "rein_version": VERSION,
    }
    if required is not None:
        episode["base"] = required["base"]
        episode["head"] = required["head"]
        # PROVISIONAL name and shape: the PROXIMA Engineering queue has not agreed to it yet (it still
        # rejects a deletion). Additive and outside `reviewed_state_hash`; do not depend on it elsewhere.
        episode["deleted_files"] = sorted(deleted_declared)

    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    out_dir = os.path.join(root, EPISODE_DIR, f"{stamp}-{change or 'change'}")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "episode.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(episode, fh, indent=2, sort_keys=True)
        fh.write("\n")
    return {**episode, "path": path}


def latest_episode(root: str, change: str = "") -> dict | None:
    base = os.path.join(os.path.abspath(root), EPISODE_DIR)
    if not os.path.isdir(base):
        return None
    best = None
    for entry in sorted(os.listdir(base)):
        path = os.path.join(base, entry, "episode.json")
        if not os.path.isfile(path):
            continue
        try:
            with open(path, encoding="utf-8") as fh:
                episode = json.load(fh)
        except (OSError, json.JSONDecodeError):
            continue
        if change and episode.get("change") != change:
            continue
        episode["path"] = path
        best = episode  # sorted by timestamped dir name: the last one wins
    return best


def check_review(root: str, change: str = "", base: str = "") -> dict:
    """Does an APPROVED review still apply to the code as it is right now?

    Ways to fail, each reported explicitly rather than as a bare False: no review, not approved,
    approved for a state the code has since left, a file changed that the review never covered, or
    a base that moved onto what the review rests on. `undeterminable` is none of those: the required
    files could not be computed, so nothing is approved and nothing is called stale (exit 126).

    `base` is the CURRENT base ref (the integration tip). Coverage is judged against it, or against the
    base the episode recorded when none is passed. An episode without a base keeps the old behaviour and
    reports `coverage: "unverified"`: it is not claimed to be covered.

    `state` is one word: approved, unverified (a 2.5.2 episode), no_base, stale, not_approved,
    undeterminable or missing."""
    episode = latest_episode(root, change)
    if episode is None:
        return {"ok": False, "reason": "no review episode recorded", "verdict": "", "stale": False, "changed": [],
                "coverage": "missing", "state": "missing", "uncovered": [], "undeterminable": False,
                "base_moved": False, "moved_files": [], "note": ""}

    problems = []
    if episode.get("verdict") != "APPROVED":
        problems.append(f"verdict is {episode.get('verdict')!r}")
    actor = (episode.get("reviewer_actor") or "").strip()
    if not actor or actor == IMPLEMENTER:
        problems.append(f"reviewer_actor is {actor!r}")

    root = os.path.abspath(root)
    reviewed_files = episode.get("reviewed_files") or {}
    changed: list[str] = []
    current: dict[str, str] = {}
    for rel, recorded in reviewed_files.items():
        path = os.path.join(root, rel)
        if not os.path.isfile(path):
            changed.append(f"{rel} (deleted)")
            continue
        now = _sha256_file(path)
        current[rel] = now
        if now != recorded:
            changed.append(rel)

    stale = bool(changed) or state_hash(current) != episode.get("reviewed_state_hash")
    if stale:
        problems.append("the reviewed state has changed since approval")

    coverage, uncovered, moved, note, base_moved = "unverified", [], [], "", False
    reviewed_base = str(episode.get("base") or "")
    undetermined = ""
    if reviewed_base or base:
        try:
            coverage, uncovered, moved, note, base_moved = _coverage(root, change, episode, reviewed_base, base)
        except Undeterminable as exc:
            coverage, undetermined = "undeterminable", str(exc)
    if uncovered:
        stale = True
        problems.append("changed since the base but never reviewed: " + ", ".join(uncovered[:10]))
    if moved:
        stale = True
        problems.append("the base moved onto what the review rests on (reviewed files or plan Paths): "
                        + ", ".join(moved[:10]))
    # `rein_version` marks an episode this REIN wrote; only 2.5.2's (no stamp, no base) may be "unverified but
    # ok". One of ours without a base claims an approval nothing can compare against the changed files.
    unbased = bool(episode.get("rein_version")) and not reviewed_base
    if unbased:
        problems.append("recorded without --base: re-record with --base <ref>")
    undeterminable = bool(undetermined) and not problems
    if undetermined:
        problems.append("cannot determine which files need review: " + undetermined)

    if undeterminable:
        state = "undeterminable"
    elif stale:
        state = "stale"
    elif unbased and len(problems) == 1:
        state = "no_base"
    elif problems:
        state = "not_approved"
    elif coverage == "unverified":
        state = "unverified"
    else:
        state = "approved"

    return {
        "ok": not problems,
        "reason": "; ".join(problems),
        "verdict": episode.get("verdict", ""),
        "reviewer": actor,
        "stale": stale,
        "changed": changed,
        "episode": episode.get("path", ""),
        "findings": _normalize_findings(episode.get("findings", [])),
        "coverage": coverage,
        "state": state,
        "uncovered": uncovered,
        "undeterminable": undeterminable,
        "base_moved": base_moved,
        "moved_files": moved,
        "note": note,
    }


def _coverage(root: str, change: str, episode: dict, reviewed_base: str, current_ref: str):
    """`(coverage, uncovered, moved_files, note, base_moved)`; raises Undeterminable.

    Required files are computed against the current base, so a change rebased onto a moved base is judged
    by what it changes now. A moved base spoils the review only if what entered it touches a reviewed
    file or the plan's `Paths`; the interactions the auditor never named are the certification's."""
    if reviewed_base:
        reviewed_sha = resolve_commit(root, reviewed_base)  # a base that vanished is 126, never assumed
    current_sha = resolve_commit(root, current_ref) if current_ref else reviewed_sha
    required = required_changes(root, current_sha)
    declared_deleted = set(episode.get("deleted_files") or [])
    reviewed = set(episode.get("reviewed_files") or {})
    # A deletion is covered only while the path is still absent: a recreated path has bytes nobody hashed.
    still_deleted = {f for f in declared_deleted if not os.path.lexists(os.path.join(root, f))}
    uncovered = [f for f in required["files"] if f not in reviewed and f not in still_deleted]
    moved, note, base_moved = [], "", False
    if reviewed_base and current_sha != reviewed_sha:
        base_moved = True
        entered = moved_files(root, reviewed_sha, current_sha)
        globs = plan_paths(root, change)
        moved = [f for f in entered if f in reviewed or f in declared_deleted or _in_scope(f, globs)]
        if not moved:
            note = ("base moved since the review (%s -> %s), %d file(s) entered, none reviewed or inside the plan "
                    "Paths: the review stands" % (reviewed_sha[:12], current_sha[:12], len(entered)))
    return ("incomplete" if uncovered else "covered"), uncovered, moved, note, base_moved


# ------------------------------------------------------------------- gate --
# `rein verify` answers "could these commands be INVOKED at all" -- a precheck,
# so nobody is paid to work toward a gate that cannot pass. It returns 0 when
# every command was invocable, which means a test suite that ran and FAILED
# exits 0 there. That is right for a precheck and useless as a gate.
#
# This answers the other question: did they PASS. Same report, different
# verdict, and the two exit codes stay distinct so a dead environment can never
# be reported as bad code.

GATE_GREEN = "green"
GATE_RED = "red"
GATE_SETUP = "setup"

EXIT_GREEN = 0
EXIT_RED = 1
EXIT_SETUP = 126

# What a gate is allowed to be. `testOne` runs against a synthetic target that
# no suite owns (verify's OUTCOME_INCONCLUSIVE exists for exactly that), and
# `serve` is a dev server that never runs to completion -- neither proves
# anything about a change, so neither can hold the gate open or shut.
# testIntegration: an integration/e2e suite, run by a full gate only (`--unit-only` leaves it out).
GATE_SLOTS = ("test", "lint", "typecheck", "build", "testIntegration")
# Checks the project declared (`gate.alwaysRun`, `gate.areas`) count like a slot: a red one is a red gate.
# gate_run names them `alwaysRun#<n>` and `areas:<glob>#<n>`.
DECLARED_SLOT_PREFIXES = ("alwaysRun#", "areas:")


def is_gate_slot(slot: str) -> bool:
    """Whether a result of a gate report decides the gate: a gate slot, or a check the project declared."""
    return slot in GATE_SLOTS or str(slot).startswith(DECLARED_SLOT_PREFIXES)

# Outcomes that mean the environment failed, not the code. Kept as names rather
# than imported from verify so this module stays free of that dependency (it is
# imported by the CLI alongside verify, never beneath it).
_SETUP_OUTCOMES = ("not_invocable", "timeout")
_PASS_OUTCOMES = ("ok",)


def decide_gate(report: dict, review: dict = None, require_review: bool = False,
                verify_policy: dict = None, serve: dict = None, render: dict = None,
                allow_empty: bool = False) -> dict:
    """Did the configured gate commands pass? Pure -- runs nothing.

    Setup beats red, always. A run where typecheck could not be invoked and
    the tests failed reports SETUP, because an environment that cannot run
    half its checks has not earned the right to call the code wrong.

    This is deliberately stricter than `decideGatePrecheck`, which treats an
    uninvocable lint or typecheck as a warning. That function runs BEFORE the
    work, deciding whether to start at all, and you can still write code with
    a broken linter. This one runs AFTER, deciding whether the work is done --
    and a check that never ran is not a check that passed. Same fact, opposite
    consequence, because the question is not the same.
    """
    results = (report or {}).get("results") or {}

    setup, failed, passed, ignored = [], [], [], []
    for slot in sorted(results):
        res = results[slot] or {}
        outcome = res.get("outcome", "")
        if not is_gate_slot(slot):
            ignored.append(f"{slot} [{outcome}]")
            continue
        if outcome in _SETUP_OUTCOMES or not res.get("invocable", True):
            setup.append(f"{slot} [{outcome or 'unknown'}]")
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
                        "could not be invoked: " + ", ".join(setup) +
                        " -- a setup problem, not a code problem",
                        setup, failed, passed, ignored)

    if failed:
        return _verdict(GATE_RED, EXIT_RED, "failed: " + ", ".join(failed),
                        setup, failed, passed, ignored)

    if not passed and allow_empty and not require_review:
        # A task-level gate whose change reaches no test, in a repo without lint or
        # typecheck: nothing to check at this level. The full suite runs before the audit.
        return _verdict(GATE_GREEN, EXIT_GREEN,
                        "nothing to check at task level: " + (", ".join(ignored) or "no gate slot applies"),
                        setup, failed, passed, ignored)

    if not passed:
        # Nothing ran. Green here would be the loudest possible lie: it is the
        # shape of every silent pass this kit exists to prevent -- a gate that
        # reports success because it checked nothing at all.
        return _verdict(GATE_SETUP, EXIT_SETUP,
                        "no gate command ran -- nothing was verified, so nothing is proven",
                        setup, failed, passed, ignored)

    # The commands passed. On a frontend subtype that is not enough by policy,
    # and the old loop said so out loud and then let it slide: a
    # "rendered-unverified" outcome was documented as NOT blocking approval.
    # That is the switch this kit exists to remove, so here it blocks.
    #
    # A frontend repo with no serve command and no browser tool will therefore
    # sit at 126 until both are configured. That is not a bug and not
    # pessimism -- it is true. Nobody has looked at the UI, so nothing about
    # the UI is proven, and the alternative is the green that hid it.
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

    return _verdict(GATE_GREEN, EXIT_GREEN, "passed: " + ", ".join(passed),
                    setup, failed, passed, ignored)


# ------------------------------------------------------- claimability --
# `next_task` answers "what may be worked on now" from the PLAN alone. It has
# no idea whether the gate that task will be judged against can even run.
#
# `loop.js` knew: its Prepare phase ran `rein verify` and refused to dispatch
# an implementer when the test command was not invocable -- "no implementer is
# paid to work toward a gate that cannot pass". That check lived only inside
# the loop, so it disappeared for every other caller. This is that rule, in
# the library, where anything can reach it.
#
# Freshness follows this kit's existing convention (see `_annotated_verify_state`
# in the CLI): a recorded outcome is about the command it was recorded against,
# so it is fresh only while the currently resolved command is still that one.
# Not a timestamp -- a lockfile change can rewrite the command out from under a
# report that ran seconds ago.


# ------------------------------------------------------------- render --
# "The tests pass but the UI is broken" is the failure a unit-test gate cannot
# see, so `detect` gives every frontend subtype `verifyPolicy.mode = "rendered"`
# with the requirement spelled out: a real browser render must be OBSERVED, not
# inferred from a green suite.
#
# Both rules below were pure functions inside loop.js, tested by extracting them
# from its source with a regex. They are policy, not orchestration, so they
# outlive the loop -- and they belong where any caller can reach them.


def decide_render_dispatch(verify_policy: dict = None, serve: dict = None) -> dict:
    """Can a render even be attempted?

    "We could not look" is a different fact from "we looked and it broke", and
    conflating them is how a frontend repo ends up green on a suite alone.
    """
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
    """Did the render prove anything?

    `rendered: true` with no facts alongside it is a failed render, whatever
    the agent claims. Same rule as everywhere else in this module: a claim is
    not evidence.
    """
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


def monorepo_unconfigured(resolved: dict) -> bool:
    """A monorepo root with no sub-project chosen, so nothing resolves.

    This used to be a sentence in a prompt -- loop.js asked its Prepare agent
    to compute `monorepoUnconfigured <- true iff config.stack === "monorepo"
    AND config.missingCommands`. A boolean a model derives is a boolean a model
    can get wrong, and this one gates whether any work starts at all.
    """
    r = resolved or {}
    return r.get("stack") == "monorepo" and bool(r.get("missingCommands"))


def decide_claimable(
    result: dict,
    verify_state: dict = None,
    commands: dict = None,
    monorepo_unconfigured: bool = False,
) -> dict:
    """`next_task`'s answer, plus whether its gate can actually run. Pure.

    Blocks on a KNOWN-uninvocable test command, warns on lint/typecheck, and
    when nothing is known says so via `gateProven: False` WITHOUT blocking.

    That last choice is deliberate and it is the opposite of the rule in
    `decide_gate`. Refusing to claim a task because nobody has run `rein
    verify` yet would make this unusable on a fresh checkout -- friction that
    gets the whole command bypassed, which is worse than an unproven gate.
    Reporting is this command's job; proving is `rein gate`'s, and that one
    runs the commands rather than reading about them.
    """
    out = dict(result or {})
    warnings = list(out.get("warnings") or [])
    resolved = commands or {}
    recorded = ((verify_state or {}).get("results") or {})

    def slot(name):
        """The recorded outcome for `name`, only if it is still about the
        command that would run now."""
        vr = recorded.get(name) or {}
        if not vr:
            return None
        if vr.get("command") != resolved.get(name):
            return None
        return vr

    if monorepo_unconfigured:
        out["ready"] = False
        out["reason"] = ('this is a monorepo root with no sub-project chosen -- set "subproject" in '
                         "flow.config.json before any mechanical gate can resolve at all")
        out["gateProven"] = False
        out["warnings"] = warnings
        return out

    test = slot("test")
    if test is not None and not test.get("invocable", True):
        out["ready"] = False
        out["reason"] = (f"the test command is not invocable ({test.get('outcome') or 'unknown'}) -- "
                         "no implementer is paid to work toward a gate that cannot pass")
        out["gateProven"] = False
        out["warnings"] = warnings
        return out

    for name in ("lint", "typecheck"):
        vr = slot(name)
        if vr is not None and not vr.get("invocable", True):
            warnings.append(f"{name} is not invocable ({vr.get('outcome') or 'unknown'}) -- "
                            "carried, not required to claim a task")

    if test is None:
        out["gateProven"] = False
        out["gateReason"] = ("no fresh `rein verify` for the test command -- run `rein gate` to prove it "
                             "rather than assuming it")
    else:
        out["gateProven"] = True

    out["warnings"] = warnings
    return out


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
