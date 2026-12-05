"""What evidence stands for the tree as it is now? Read-only: nothing is run and nothing is written.

Two kinds of evidence, each judged against the current tree and each with its provenance:

- verification: gate-log entries whose recorded `treeState` is the tree's state right now
  (`gate_cache.tree_state`). An entry written before entries carried one is "not attributable",
  never matched by guesswork.
- review: `gate.check_review` (hashes of the reviewed files, coverage of the files that changed
  since the recorded base, a moved base).

Provenance, only from markers that already exist: `engine` when a slot carries the execution engine's
state, `local` when REIN's own gate or driver ran the command, `unknown` otherwise. `pipeline`
(the project's integration boundary certified it) is never inferred here: asking the boundary means
running its command, which this does not do.

A verification stands only if tests ran at the level the project requires: a full-tier pass (any tier
but `task`) whose `test` slot ran. A task-tier pass is `partial` ("task-tier only") and a pass whose test
slot was skipped is `no_tests` ("no tests ran"); neither stands, and a later task gate on the same tree
does not hide an earlier full pass. What a declared certifier covers is `deferred`, never standing.

The review is required per `review.required` (review_required): by default when the plan declares `Risk`,
or when no plan was read (a risk is declared only in a plan: with none it is unknown, not absent). A review that exists must be current whether or not it was required.

Exit: 0 the evidence stands, 1 something is missing or stale, 126 it cannot be determined (a missing
test command and a malformed `review.required` included).
"""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import tempfile

import detect as _detect
import gate as _gate
import gate_cache as _gate_cache
import gate_env as _gate_env
import gate_log as _gate_log
import plan as _plan
import review_required as _review_required

EXIT_STANDS = 0
EXIT_MISSING = 1
EXIT_UNDETERMINABLE = 126

_LOCAL_KINDS = ("gate", "quick", "task", "repo")

LIMITS = (
    "Attested locally: no pipeline certification is observed by this command.",
    "A review binds the files it declares and the changed files; an interaction with code the reviewer "
    "did not declare as context and that lies outside the plan Paths is covered only by the certification "
    "of the composed candidate. This is not a guarantee of semantic validity.",
)


def _provenance(entry: dict) -> str:
    if any(isinstance(s, dict) and s.get("executionState") for s in entry.get("slots") or []):
        return "engine"
    if entry.get("kind") in _LOCAL_KINDS:
        return "local"
    return "unknown"


def _usable(entry: dict) -> bool:
    return isinstance(entry.get("slots"), list) and bool(entry["slots"]) and isinstance(entry.get("exit"), int)


def _verification(root: str, change: str, tree: str) -> dict:
    if not tree:
        return {"state": "undeterminable", "provenance": None, "unattributable": 0,
                "reason": "git cannot give the tree state here (not a git checkout?)"}
    entries = _gate_log.read(_gate_log.root_log_path(root))
    if change:
        entries += _gate_log.read(_gate_log.ship_log_path(_gate_log.ship_state_path(root, change)))
    entries = [e for e in entries if _usable(e)]
    entries.sort(key=lambda e: float(e.get("at") or 0))
    unattributable = sum(1 for e in entries if not e.get("treeState"))
    matching = [e for e in entries if e.get("treeState") == tree]
    out = {"unattributable": unattributable}
    if not matching:
        other = [e for e in entries if e.get("treeState")]
        if other:
            out.update(state="stale", provenance=None,
                       reason="the %d recorded gate(s) judged a different tree" % len(other))
        else:
            out.update(state="missing", provenance=None, reason="no gate evidence is recorded for this tree"
                       + (" (%d older entr%s carry no tree state: not attributable)"
                          % (unattributable, "y" if unattributable == 1 else "ies") if unattributable else ""))
        return out
    last = matching[-1]  # a later red on the same tree outweighs an earlier pass
    chosen = last
    if last["exit"] == 0:
        # Only greens after the latest red count; the strongest of them speaks for the tree, so a task
        # gate run after a full gate does not hide it.
        tail = []
        for e in matching:
            tail = [] if e["exit"] != 0 else tail + [e]
        chosen = next((e for e in reversed(tail) if _level(e) == "full"), last)
    deferred = _deferred(chosen)
    out.update(
        provenance=_provenance(chosen), tier=chosen.get("tier") or "default", exit=chosen["exit"],
        at=chosen.get("at"), kind=chosen.get("kind"), deferred=deferred,
        slots=[{"slot": s.get("slot"), "outcome": s.get("outcome"), "cached": bool(s.get("cached"))}
               for s in chosen["slots"] if isinstance(s, dict)])
    level = _level(chosen) if chosen["exit"] == 0 else ""
    if level == "full":
        out.update(state="passed", reason="")
    elif level == "deferred":
        out.update(state="deferred", reason="passed, but left to a certification this command does not observe: "
                   + "; ".join(deferred[:5]))
    elif level == "partial":
        out.update(state="partial", reason="task-tier only: the tests the change reaches ran, not the project's "
                   "full suite (run `rein gate --tier full`)")
    elif level == "not_attributable":
        out.update(state="not_attributable", reason="not attributable: the gate entry was written before zero-test "
                   "recording, so it cannot say that tests ran (run `rein gate --tier full` again)")
    elif level == "no_tests":
        out.update(state="no_tests", reason="no tests ran: the gate passed with its test slot skipped, absent or running no test")
    elif chosen["exit"] == _gate.EXIT_SETUP:
        out.update(state="undeterminable", reason="the last gate on this tree could not run (a setup problem)")
    else:
        out.update(state="failed", reason="the last gate on this tree failed (exit %s)" % chosen["exit"])
    return out


def _deferred(entry: dict) -> list:
    return [str(x) for key in ("certificationOwns", "verificationDeferred")
            for x in (entry.get(key) if isinstance(entry.get(key), list) else [])]


def _level(entry: dict) -> str:
    """What a green entry proves: `deferred` (left to a certifier), `no_tests` (no `test` slot passed),
    `partial` (the task tier: only the tests the change reaches) or `full`."""
    if _deferred(entry):
        return "deferred"
    ran = [s for s in entry.get("slots") or [] if isinstance(s, dict) and s.get("slot") == "test"
           and s.get("outcome") == "ok"]
    if not any(s.get("zeroTests") is False for s in ran):
        # a test slot with no `zeroTests` key is an entry from before the fact was recorded: it cannot say
        # that a test ran, and it is never taken for a pass
        return "not_attributable" if any("zeroTests" not in s for s in ran) else "no_tests"
    return "partial" if entry.get("tier") == "task" else "full"


def _normalized(command) -> str:
    return " ".join(str(command or "").split())


def _full_verification(root: str, change: str, tree: str, cfg: dict = None):
    """The plan's `Verification [full]:` commands and whether each stands for this tree, or None when the
    plan declares none (or there is none to read). Covered only by an attestation of that exact command on
    this tree (a gate slot, or a deferred command the repo gate ran, that passed); else, with a declared
    certifier (`gate.integrationReady`) it is deferred to it, which this command does not observe; else owed."""
    cfg = cfg or _detect.resolve(root, facts=False)
    doc = _plan.read_plan(root, source=cfg["plan"]["source"], change=change,
                          configured=cfg["plan"].get("path", ""))
    if not doc.get("exists"):
        return None
    repo = _gate_env.repo_name_of(root)
    wanted = []
    for task in doc.get("tasks") or []:
        if task.get("repo") and task["repo"] != repo:
            continue
        for line in task.get("verifications") or []:
            command = _normalized(line.get("command"))
            if line.get("tier") == "full" and line.get("kind") == "command" and command and command not in wanted:
                wanted.append(command)
    if not wanted:
        return None
    entries = _gate_log.read(_gate_log.root_log_path(root))
    if change:
        entries += _gate_log.read(_gate_log.ship_log_path(_gate_log.ship_state_path(root, change)))
    entries = sorted((e for e in entries if e.get("treeState") == tree and e.get("exit") == 0 and tree),
                     key=lambda e: float(e.get("at") or 0))
    gate_cfg = cfg.get("gate") if isinstance(cfg.get("gate"), dict) else {}
    out = []
    for command in wanted:
        stood = None
        for entry in entries:
            ran = [s.get("command") for s in entry.get("slots") or []
                   if isinstance(s, dict) and s.get("outcome") == "ok"]
            ran += [str(x).split(" $ ", 1)[1] for x in entry.get("deferredRun") or []
                    if str(x).startswith("exit 0 $ ")]
            ran += [str(x).split(": ", 1)[0] for x in entry.get("deferredReused") or []]
            if command in (_normalized(c) for c in ran):
                stood = entry
        if stood is not None:
            out.append({"command": command, "state": "covered", "provenance": _provenance(stood)})
        elif gate_cfg.get("integrationReady"):
            out.append({"command": command, "state": "deferred", "to": "gate.integrationReady",
                        "reason": "left to the declared certifier; its result is not observed here"})
        else:
            out.append({"command": command, "state": "owed",
                        "reason": "no gate attested this exact command on this tree, and no certifier is declared"})
    states = {item["state"] for item in out}
    return {"state": "owed" if "owed" in states else "deferred" if "deferred" in states else "covered",
            "commands": out}


def _declared_risk(root: str, change: str, cfg: dict) -> tuple:
    """`(tasks that declare Risk, whether a plan was read)`: any task of the plan, whatever its repo."""
    doc = _plan.read_plan(root, source=cfg["plan"]["source"], change=change,
                          configured=cfg["plan"].get("path", ""))
    if not doc.get("exists"):
        return [], False
    return [t.get("id") or "?" for t in doc.get("tasks") or [] if t.get("risk")], True


def _requirement(root: str, change: str, cfg: dict) -> dict:
    """Whether this change must have a review, per `review.required` (default `risk`) and the plan."""
    policy = _review_required.read(cfg)
    mode = policy["mode"]
    if mode == "always":
        return {"required": True, "requirement": mode, "why": "review.required: always"}
    if mode == "never":
        return {"required": False, "requirement": mode, "why": "review.required: never"}
    risky, read = _declared_risk(root, change, cfg)
    if risky:
        return {"required": True, "requirement": mode, "why": "the plan declares Risk on %s" % ", ".join(risky[:5])}
    if not read:
        # Risk is declared only in a plan: with none read it is unknown, not absent.
        return {"required": True, "requirement": mode, "planRead": False,
                "why": "no plan read: pass --change, or set review.required"}
    return {"required": False, "requirement": mode, "why": "no declared risk", "planRead": True}


def _review(root: str, change: str, base: str) -> dict:
    result = _gate.check_review(root, change, base)
    episode = _gate.latest_episode(root, change) or {}
    state = result["state"]
    out = {
        "state": state,
        "coverage": result.get("coverage"),
        "provenance": ("local" if episode.get("rein_version") else "unknown") if episode else None,
        "reviewer": result.get("reviewer") or None,
        "base": episode.get("base"),
        "uncovered": result.get("uncovered") or [],
        "changed": result.get("changed") or [],
        "base_moved": bool(result.get("base_moved")),
        "note": result.get("note") or "",
        "reason": result.get("reason") or "",
    }
    if state == "unverified":
        out["reason"] = ("approved and its files unchanged, but the episode records no base: which files "
                         "changed was not compared (re-record with --base, or pass --base)")
    return out


@contextlib.contextmanager
def read_only_git(root: str):
    """Git, for the length of the block, can neither take optional locks nor refresh the real index.

    `git status` and `git diff` rewrite `.git/index` when a file's stat info changed but not its content.
    That is harmless to the tree and still a write, so they get a private copy of the index instead."""
    names = ("GIT_OPTIONAL_LOCKS", "GIT_INDEX_FILE")
    saved = {n: os.environ.get(n) for n in names}
    scratch = ""
    try:
        os.environ["GIT_OPTIONAL_LOCKS"] = "0"
        try:
            index = subprocess.run(["git", "-C", root, "rev-parse", "--path-format=absolute", "--git-path", "index"],
                                   capture_output=True, text=True, timeout=30).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            index = ""
        if index and os.path.isfile(index):
            scratch = tempfile.mkdtemp(prefix="rein-status-")
            shutil.copyfile(index, os.path.join(scratch, "index"))
            os.environ["GIT_INDEX_FILE"] = os.path.join(scratch, "index")
        yield
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        if scratch:
            shutil.rmtree(scratch, ignore_errors=True)


def collect(root: str, change: str = "", base: str = "") -> dict:
    root = os.path.abspath(root)
    with read_only_git(root):
        return _collect(root, change, base)


def _collect(root: str, change: str, base: str) -> dict:
    tree = _gate_cache.tree_state(root)
    head = _gate_cache._git(root, "rev-parse", "HEAD")
    cfg = _detect.resolve(root, facts=False)
    verification = _verification(root, change, tree)
    if not (cfg.get("commands") or {}).get("test", "").strip() and verification["state"] != "undeterminable":
        verification = dict(verification, state="undeterminable", provenance=None,
                            reason="no test command resolves for this project (stack unknown): "
                            "set commands.test in flow.config.json")
    review = _review(root, change, base)
    policy_errors = _review_required.errors(cfg)
    if policy_errors:
        review = dict(review, state="undeterminable", reason="invalid configuration: " + "; ".join(policy_errors),
                      required=True, requirement="", why="")
    else:
        review.update(_requirement(root, change, cfg))
    owed = _full_verification(root, change, tree, cfg)
    review_ok = review["state"] == "approved" or (review["state"] == "missing" and not review["required"])
    if "undeterminable" in (verification["state"], review["state"]):
        code = EXIT_UNDETERMINABLE
    elif verification["state"] == "passed" and review_ok and (owed is None or owed["state"] == "covered"):
        code = EXIT_STANDS
    else:
        code = EXIT_MISSING
    return dict({
        "root": root, "change": change,
        "tree": {"state": tree, "head": head.decode("utf-8", "replace").strip() if head else ""},
        "verification": verification, "review": review,
        "pipeline": {"observed": False, "note": "not observed: status runs nothing; ask the project's boundary"},
        "guarantee": "attested locally",
        "limits": list(LIMITS),
        "stands": code == EXIT_STANDS, "exit": code,
    }, **({"fullVerification": owed} if owed is not None else {}))


def render(result: dict) -> str:
    v, r = result["verification"], result["review"]
    lines = ["status: %s%s" % (result["root"], " (change %s)" % result["change"] if result["change"] else ""),
             "  tree     : %s  head %s" % ((result["tree"]["state"] or "unknown")[:12],
                                           (result["tree"]["head"] or "none")[:12])]
    ver = "  verification: %s" % {"partial": "task-tier only", "no_tests": "no tests ran",
                                          "not_attributable": "not attributable (written before zero-test recording)"}.get(v["state"], v["state"])
    if v.get("provenance"):
        ver += " [%s] tier=%s exit=%s" % (v["provenance"], v.get("tier"), v.get("exit"))
    lines.append(ver)
    if v.get("slots"):
        lines.append("    slots: " + ", ".join("%s=%s%s" % (s["slot"], s["outcome"], " (cached)" if s["cached"] else "")
                                               for s in v["slots"]))
    if v.get("reason"):
        lines.append("    " + v["reason"])
    f = result.get("fullVerification")
    if f:
        lines.append("  [full] verification: %s" % f["state"])
        for item in f["commands"]:
            lines.append("    %s: %s%s" % (item["state"], item["command"],
                                         " [%s]" % item["provenance"] if item.get("provenance") else
                                         " (%s)" % item["reason"] if item.get("reason") else ""))
    rev = "  review      : %s" % r["state"].replace("_", " ")
    if r["state"] == "missing" and r.get("required") is False:
        rev = "  review      : not required (%s)" % r.get("why")
    if r.get("provenance"):
        rev += " [%s]" % r["provenance"]
    if r.get("coverage"):
        rev += " coverage=%s" % r["coverage"]
    lines.append(rev)
    for key, label in (("uncovered", "changed but not reviewed"), ("changed", "changed since approval")):
        if r.get(key):
            lines.append("    %s: %s" % (label, ", ".join(r[key][:10])))
    for key in ("reason", "note"):
        if r.get(key):
            lines.append("    " + r[key])
    if r["state"] == "missing" and r.get("required") and r.get("planRead") is False:
        lines.append("    " + r["why"])
    lines.append("  pipeline    : %s" % result["pipeline"]["note"])
    lines.append("  guarantee   : %s" % result["guarantee"])
    verdict = {EXIT_STANDS: "evidence stands for this tree", EXIT_MISSING: "evidence is missing or stale",
               EXIT_UNDETERMINABLE: "cannot determine"}[result["exit"]]
    lines.append("=> %s" % verdict)
    lines += ["  note: " + text for text in result["limits"]]
    return "\n".join(lines)
