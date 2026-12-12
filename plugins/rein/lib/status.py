"""What evidence stands for the tree as it is now? Read-only: nothing is run and nothing is written,
except that a declared certifier (`gate.certifier`) is asked for its `status`.

- the REQUIREMENT is `gate_run.requirements`, the same list `rein gate` runs;
- the EVIDENCE is REIN's own gate log: per check, its latest result under the tree identity taken before
  the first check and again after the last, run under the current policy. Nothing else is read;
- the tree stands (exit 0) only if EVERY required check has a latest result on the current tree that is ok
  (and ran tests where it is a test check). A green subset never clears a red or missing check; red then
  green on the identical tree stands and says so;
- a review is required per `review.required` (risk.py) read from the BASE, never from the change.

Everything REIN records is a local attestation, said once, in `LIMITS`.
Exit: 0 it stands, 1 something is missing, stale or not observed, 126 it cannot be determined.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import tempfile

import config_keys as _config_keys
import detect as _detect
import affected as _affected
import gate as _gate
import gate_cache as _gate_cache
import gate_declared as _declared
import gate_env as _gate_env
import gate_log as _gate_log
import gate_run as _gate_run
import gitcmd as _gitcmd
import integration_ready as _ready
import plan as _plan
import risk as _risk

EXIT_STANDS = 0
EXIT_MISSING = 1
EXIT_UNDETERMINABLE = 126

BASE_IS_HEAD = ("The base is HEAD (%s): only the uncommitted work is judged.")
BASE_IS_START, BASE_IS_INTEGRATED = "the recorded start of work", "HEAD is already in the integration branch"
LIMITS = (
    "Everything REIN records is a local attestation: it says what ran here, on this tree, not that a pipeline "
    "certified it. Git-ignored files, the process environment, installed toolchains and external services are "
    "not part of a tree's identity. A declared certifier is asked, never assumed.",
    "A review binds the files it declares and the changed files; an interaction with code the reviewer "
    "did not declare as context and that lies outside the plan Paths is covered only by the certification "
    "of the composed candidate. This is not a guarantee of semantic validity.",
)
_SETUP = ("not_invocable", "timeout")


def _usable(entry: dict) -> bool:
    return isinstance(entry.get("slots"), list) and bool(entry["slots"]) and isinstance(entry.get("exit"), int)


def _check_state(results: list) -> dict:
    """The state of one check from its results on this tree, oldest first."""
    last = results[-1]
    out = {"at": last["at"]}
    if last["outcome"] == "not_observed" or (last["outcome"] == "ok" and last.get("testsObserved") == "unrecognised"):
        out["state"] = "unobserved"  # exit 0 from a runner nothing accounts for: neither passed nor failed
    elif last["outcome"] == "ok":
        out["state"] = "no_tests" if last.get("zeroTests") else "passed"
        if last.get("testsObserved") == "declared":
            out["testsObserved"] = "by gate.testEvidence"
        if any(r["outcome"] != "ok" for r in results[:-1]):
            out["rerunAfterRed"] = True
    else:
        out["state"] = "setup" if last["outcome"] in _SETUP else "failed"
        out["outcome"] = last["outcome"]
    return out


HIDDEN = ("Tracked files hidden from git (update-index --assume-unchanged / --skip-worktree) differ from the "
          "commit: %s. The evidence is for this working tree; no commit made from it carries those edits.")
RENDER_WAIVED = ("The project asks for a rendered verification (a real browser) and the gate on this tree ran "
                 "with --no-render: nothing was rendered.")


def _verification(root: str, tree: str, reqs: list, cfg: dict, digest: str) -> dict:
    if not tree:
        return {"state": "undeterminable", "checks": [], "reason": _gate_cache.NO_IDENTITY if _gate_cache.is_git(root) else
                "git cannot give the tree state here (not a git checkout?)"}
    if not ((cfg.get("commands") or {}).get("test") or "").strip() or not reqs:
        return {"state": "undeterminable", "checks": [],
                "reason": "no test command resolves for this project (stack %s): set commands.test in "
                          "flow.config.json" % (cfg.get("stack") or "unknown")}
    # A task-tier run is a partial run: it never stands for the repo, whatever it happened to run.
    entries = sorted((e for e in _gate_log.read(_gate_log.root_log_path(root))
                      if _usable(e) and e.get("tier") != "task"),
                     key=lambda e: float(e.get("at") or 0))
    on_tree = [e for e in entries if e.get("treeState") == tree]
    other_policy = [e for e in on_tree if e.get("policyDigest") != digest]
    on_tree = [e for e in on_tree if e.get("policyDigest") == digest]  # run under another policy: not attributable
    results: dict = {}
    last_green, last_unexplained = 0.0, None
    for e in on_tree:
        at = float(e.get("at") or 0)
        slots = [s for s in e["slots"] if isinstance(s, dict) and s.get("outcome") not in (None, "skipped")]
        if e["exit"] == 0:
            last_green = at
        elif all(s.get("outcome") == "ok" for s in slots):
            last_unexplained = e  # red for a reason no check says: its own green results are not trusted
            continue
        for s in slots:
            key = (s.get("slot"), _gate_run.normalized(s.get("executedCommand") or s.get("command")))
            results.setdefault(key, []).append(dict(s, at=at))
    checks, by_id, keys = [], {}, set()
    for c in reqs:
        key = (c["id"], _gate_run.normalized(c["command"]))
        keys.add(key)
        item = {"id": c["id"], "command": c["command"], "kind": c["kind"]}
        if c.get("covered") or c["kind"] == "owed":
            item["state"] = "covered" if c.get("covered") else "owed"
        elif c.get("sameAs"):
            item.update(by_id.get(c["sameAs"], {"state": "missing"}), id=c["id"], command=c["command"],
                        kind=c["kind"], sameAs=c["sameAs"])
        elif key in results:
            item.update(_check_state(results[key]))
        else:
            item["state"] = "missing"
        by_id[c["id"]] = item
        checks.append(item)
    for key, found in sorted(results.items(), key=lambda kv: str(kv[0])):
        if key not in keys and found[-1]["outcome"] != "ok":  # red on this tree, whether or not it is required here
            checks.append({"id": key[0], "command": key[1], "kind": "other",
                           **_check_state(found), "reason": "ran on this tree and is not green"})
    states = {c["state"] for c in checks}
    reasons = {"failed": "failed (%s)", "setup": "could not run (%s)", "no_tests": "ran no test",
               "missing": "no result on this tree", "owed": "not a runnable command: owed, nothing can stand for it",
               "unobserved": ("exited 0, and the declared gate.testEvidence did not match its output (or counted "
                              "zero tests)" if "testEvidence" in (cfg.get("gate") or {}) else
                              "exited 0 but nothing says a test ran (unrecognised runner): declare gate.testEvidence")}
    problems = ["%s: %s" % (c["id"], reasons[c["state"]] % c.get("outcome") if "%s" in reasons[c["state"]]
                            else reasons[c["state"]]) for c in checks if c["state"] in reasons]
    if last_unexplained is not None and float(last_unexplained.get("at") or 0) >= last_green:
        problems.append("the last gate on this tree exited %s with no failing check: %s"
                        % (last_unexplained["exit"], str(last_unexplained.get("reason") or "no reason recorded")[:200]))
        states.add("failed")
    if not on_tree:
        problems.insert(0, ("%d gate(s) on this tree ran under another policy (review, risky paths, certifier, "
                            "alwaysRun or areas changed since): not attributable" % len(other_policy)) if other_policy
                        else "no gate evidence is recorded for this tree")
    state = ("undeterminable" if states & {"setup", "unobserved"} else "failed" if states & {"failed", "no_tests"}
             else "missing" if states & {"missing", "owed", "not_observed"} else "passed")
    greens = [e for e in on_tree if e["exit"] == 0]
    return {"state": state, "checks": checks, "reason": "; ".join(problems[:8]),
            "renderWaived": bool(greens and greens[-1].get("renderWaived"))}


def _certify(root: str, change: str, base_sha: str, head: str, verification: dict) -> dict:
    """The checks the declared certifier covers are not required to run here: it is asked about THIS commit
    (`status <change> --head <sha>`), and its answer counts only when it says `integrated`/`published` and
    echoes the same `head`. Anything else (pending, unknown, another commit, a working tree with uncommitted
    work, not reachable) is `certifier: <state>`, not observed, and the change is not yet certified."""
    covered = [c for c in verification["checks"] if c["state"] == "covered"]
    if not covered:
        return verification
    if not base_sha or not head:
        payload, why = None, "no base is known" if head else "no commit is checked out"
    elif _gate.has_work(root):
        payload, why = None, "the working tree has changes no certifier has seen"
    else:
        payload, _branch, why = _ready.status(root, base_sha, change, head)
    said = (payload or {}).get("state") or ""
    ok = _ready.certifies(payload, head, change)
    if said and not ok and said in ("integrated", "published"):
        echoed = str(payload.get("head") or "")
        if echoed and echoed != head and head.startswith(echoed):  # the right commit, abbreviated: not accepted
            said += "; its head must be the full 40-character sha, not %s" % echoed
        else:
            said += " for %s, not for this head %s" % (
                echoed[:12] if echoed else "a change by name (it echoed no head)", head[:12])
    for c in covered:
        c.update(state="certified" if ok else "not_observed",
                 reason="certifier: %s" % (said if said else "unreachable (%s)" % (why or "no state")))
    if not ok and verification["state"] == "passed":
        verification = dict(verification, state="missing", reason="; ".join(
            "%s: %s" % (c["id"], c["reason"]) for c in covered[:8]) + " -- not observed, so not yet certified")
    return verification


def _review_required(root: str, cfg: dict, base_sha: str, base_cfg, changed, doc: dict, primary: bool,
                     repo: str) -> dict:
    """Whether this change must have a review, per `review.required` and `review.riskyPaths` as the BASE has
    them (default `risk`), the plan and the files that changed."""
    if base_cfg is None and base_sha:
        return {"undeterminable": "flow.config.json at the base %s does not parse" % base_sha[:12]}
    policy_cfg = base_cfg if isinstance(base_cfg, dict) and base_sha else cfg
    policy = _risk.read(policy_cfg)
    problems = policy["errors"] + [e for e in _risk.errors(cfg) if e not in policy["errors"]]
    if problems:
        return {"undeterminable": "invalid configuration: " + "; ".join(problems)}
    out = {"requirement": policy["mode"], "policyFrom": "base" if base_sha else "working tree (no base)"}
    if policy["mode"] == "never" and base_sha:  # only the base waives, and it waives everything
        return dict(out, required=False, why="review.required: never")
    changes = _risk.config_changes(base_cfg, _risk.work_config(root)) if base_sha and isinstance(base_cfg, dict) else []
    if changes:
        return dict(out, required=True, why="the change modifies flow.config.json (%s): a change does not write "
                    "the policy or the checks it is judged by" % ", ".join(changes[:8]))
    if policy["mode"] == "always":
        return dict(out, required=True, why="review.required: always")
    if policy["mode"] == "never":
        return dict(out, required=True, why="no base: review.required: never is read from the change itself")
    plan_text = ""
    if doc.get("exists"):
        try:
            with open(doc["path"], encoding="utf-8", errors="replace") as fh:
                plan_text = fh.read()
        except OSError:
            pass
        problems = _risk.lint(plan_text)
        if problems:
            return {"undeterminable": "the plan has a Risk line that is not read: "
                    + "; ".join("%s %s" % p for p in problems[:5])}
    tasks = [t for t in doc.get("tasks") or [] if primary or not t.get("repo") or t.get("repo") == repo]
    found = _risk.plan_risk({"tasks": tasks})
    risky = _risk.risky_files(changed, policy["extra"]) if changed is not None else []
    out["waived"] = found["waived"]
    if found["declared"]:
        return dict(out, required=True, why="the plan declares Risk on %s" % ", ".join(found["declared"][:5]))
    if risky:
        return dict(out, required=True, why="changed files fall in risk classes: " + ", ".join(
            "%s (%s)" % (f, "/".join(c)) for f, c in risky[:5]))
    if found["paths"]:
        return dict(out, required=True, why="plan Paths fall in risk classes with no Risk declared: " + ", ".join(
            "%s %s" % p for p in found["paths"][:5]))
    if changed is None:
        return dict(out, required=True, planRead=bool(doc.get("exists")),
                    why="no base is known, so which files changed is not: pass --base, or set review.required")
    return dict(out, required=False, planRead=bool(doc.get("exists")),
                why="no declared risk and no risky path" + (
                    "; Risk: none waiver on %s" % ", ".join(found["waived"]) if found["waived"] else ""))


def _review(root: str, change: str, base_arg: str, **ctx) -> dict:
    # With no change named, only an episode that binds this change counts: another change's is not this one's.
    result = _gate.check_review(root, change, base_arg, bound=not change)
    out = {
        "state": result["state"], "coverage": result.get("coverage"),
        "reviewer": result.get("reviewer") or None, "base": result.get("episode_base") or None,
        "uncovered": result.get("uncovered") or [], "changed": result.get("changed") or [],
        "base_moved": bool(result.get("base_moved")), "note": result.get("note") or "",
        "reason": result.get("reason") or "",
    }
    need = _review_required(root, **ctx)
    if "undeterminable" in need:
        return dict(out, state="undeterminable", reason=need["undeterminable"], required=True, why="")
    return dict(out, **need)


@contextlib.contextmanager
def read_only_git(root: str):
    """Git, for the length of the block, can neither take optional locks nor refresh `root`'s real index.

    `git status` and `git diff` rewrite `.git/index` when a file's stat info changed but not its content.
    That is harmless to the tree and still a write, so `root` gets a private copy of the index instead.

    The copy keeps the time the index was written. Git trusts a file's stat info only when the file is older
    than the index, and reads the content of one written in the same second; a copy stamped "now" would make
    every entry look older, and an edit of the same size in that second would go unseen."""
    saved = os.environ.get("GIT_OPTIONAL_LOCKS")
    scratch, key = "", os.path.realpath(root)
    try:
        os.environ["GIT_OPTIONAL_LOCKS"] = "0"
        code, index = _gitcmd.run(root, "rev-parse", "--path-format=absolute", "--git-path", "index", timeout=30)
        index = index.strip() if code == 0 else ""
        if index and os.path.isfile(index):
            scratch = tempfile.mkdtemp(prefix="rein-status-")
            private = os.path.join(scratch, "index")
            with open(index, "rb") as src, open(private, "wb") as dst:
                written = os.fstat(src.fileno())  # of the very bytes copied: git replaces the index by rename
                shutil.copyfileobj(src, dst)
            os.utime(private, ns=(written.st_atime_ns, written.st_mtime_ns))
            _gitcmd.PRIVATE_INDEX[key] = private
        yield
    finally:
        if saved is None:
            os.environ.pop("GIT_OPTIONAL_LOCKS", None)
        else:
            os.environ["GIT_OPTIONAL_LOCKS"] = saved
        _gitcmd.PRIVATE_INDEX.pop(key, None)
        if scratch:
            shutil.rmtree(scratch, ignore_errors=True)


def collect(roots, change: str = "", base: str = "", repo: str = "") -> dict:
    """Every root judged, the first one the plan's. A plan that names a repo no root was given for is not
    judged for it: the result is not standing and names the repos.

    `repo` is the first root's name in the plan, as `rein gate --repo` takes it (default: its checkout's)."""
    roots = [os.path.abspath(r) for r in ([roots] if isinstance(roots, str) else roots)]
    with read_only_git(roots[0]):
        plan_doc = {}
        results = []
        for i, root in enumerate(roots):
            results.append(_collect(root, change, base, primary=i == 0, plan_doc=plan_doc,
                                    repo=repo if i == 0 else ""))
    top = results[0]
    names = {r["repo"] for r in results}
    asked = sorted({t["repo"] for t in plan_doc.get("tasks") or [] if t.get("repo")} - names)
    code = max((r["exit"] for r in results), key=lambda c: {EXIT_STANDS: 0, EXIT_MISSING: 1, EXIT_UNDETERMINABLE: 2}[c])
    if asked and code == EXIT_STANDS:
        code = EXIT_MISSING
    top = dict(top, exit=code, stands=code == EXIT_STANDS)
    if len(results) > 1:
        top["repos"] = results[1:]
    if asked:
        top["notJudged"] = asked
    return top


def _collect(root: str, change: str, base_arg: str, primary: bool, plan_doc: dict, repo: str = "") -> dict:
    snap = _gate_cache.snapshot(root)
    tree = snap["state"] if snap else ""
    cfg = _detect.resolve(root, facts=False)
    repo = repo or _gate_env.repo_name_of(root)
    base_given, base_start, no_change = False, False, ""
    try:
        found = _gate.change_base(root, base_arg)
        base_sha, base_given, base_start = found["sha"], found["given"], bool(found.get("start"))
    except _gate.Undeterminable as exc:  # no base to judge from (a `--base` that names nothing, no integration
        base_sha, no_change = "", str(exc)  # branch, shallow history...): cannot determine, never "missing"
    base_cfg = _risk.base_config(root, base_sha) if base_sha else None
    changed = _gate_run.changed_since(root, base_sha)[0] if base_sha else None
    doc = plan_doc if plan_doc else _gate_run.read_plan(root, cfg, change, base_cfg, base_sha)
    if not plan_doc:
        plan_doc.update(doc)
    try:
        if _config_keys.problem(cfg):  # a removed or unknown key: what the checks are cannot be told
            raise _declared.ConfigError(_config_keys.problem(cfg))
        certifier = _ready.certifier(base_cfg if isinstance(base_cfg, dict) else cfg)
        if certifier["errors"]:
            raise _declared.ConfigError("invalid gate configuration: " + "; ".join(certifier["errors"]))
        reqs = _gate_run.requirements(root, cfg, base_sha, changed, doc, repo, certifier["covers"])
        verification = _verification(root, tree, reqs, cfg, _gate_run.policy_digest(cfg, base_cfg))
        verification = _certify(root, change, base_sha, snap["head"] if snap and snap["head"] != "unborn" else "",
                                verification)
    except _declared.ConfigError as exc:  # a malformed gate.* key is a setup problem, not a verdict
        verification = {"state": "undeterminable", "checks": [], "reason": str(exc)}
    review = _review(root, change, base_arg, cfg=cfg, base_sha=base_sha, base_cfg=base_cfg, changed=changed,
                     doc=doc, primary=primary, repo=repo)
    if doc.get("error") == _plan.NEEDS_CHANGE:  # which plan judges the change is not known
        no_change = doc["error"]
    if no_change:
        review.update(state="undeterminable", reason=no_change, required=True, why="")
    if base_given:
        review["baseNote"] = "base: given by --base (%s), not computed by REIN" % base_sha[:12]
    if base_start:
        review["baseNote"] = ("base: the start of work recorded in %s (%s) -- no upstream reference exists, so "
                              "REIN did not compute it" % (_gate.START_REF, base_sha[:12]))
    named = _gate.named_start(root)
    if named:  # no review clears it: a review judges the work after that commit, not what came before
        review["namedNote"] = _gate.NAMED_NOTE % named[:12]
    review_ok = review["state"] == "approved" or (review["state"] == "missing" and not review["required"])
    if "undeterminable" in (verification["state"], review["state"]):
        code = EXIT_UNDETERMINABLE
    elif verification["state"] == "passed" and review_ok:
        code = EXIT_STANDS
    else:
        code = EXIT_MISSING
    base_is_head = bool(base_sha and snap and base_sha == snap["head"])
    try:
        hidden = _affected.hidden_edits(root)
    except RuntimeError:
        hidden = []
    return {
        "root": root, "change": change, "repo": repo,
        "tree": {"state": tree, "head": snap["head"] if snap and snap["head"] != "unborn" else ""},
        "base": {"sha": base_sha, "given": base_given, "isHead": base_is_head, "start": base_start},
        "verification": verification, "review": review,
        "guarantee": "attested locally",
        "limits": ([BASE_IS_HEAD % (BASE_IS_START if base_start else BASE_IS_INTEGRATED)] if base_is_head else [])
        + ([RENDER_WAIVED] if verification.get("renderWaived") else [])
        + ([HIDDEN % ", ".join(hidden[:10])] if hidden else [])
        + list(LIMITS),
        "stands": code == EXIT_STANDS, "exit": code,
    }


def settle_start(root: str, change: str = "") -> str:
    """Where the base is the recorded start of work: once the evidence stands for a clean commit, that commit
    is history, and becomes the start the next work is judged from. The new start, or "" when nothing moved."""
    root = os.path.abspath(root)
    try:
        if not _gate.change_base(root).get("start") or _gate.has_work(root):
            return ""
        head = _gate.resolve_commit(root, "HEAD")
    except _gate.Undeterminable:
        return ""
    if head == _gate.start_of_work(root) or collect(root, change)["exit"] != EXIT_STANDS:
        return ""
    return head if _gate.record_start(root, head) else ""


def render(result: dict) -> str:
    lines = _render_root(result)
    for other in result.get("repos") or []:
        lines.append("")
        lines += _render_root(other, head="status")
    if result.get("notJudged"):
        lines.append("  not judged: %s -- the plan names repos no root was given for (rein status <root> <root>...)"
                     % ", ".join(result["notJudged"]))
    verdict = {EXIT_STANDS: "evidence stands for this tree", EXIT_MISSING: "evidence is missing or stale",
               EXIT_UNDETERMINABLE: "cannot determine"}[result["exit"]]
    lines.append("=> %s" % verdict)
    lines += ["  note: " + text for text in result["limits"]]
    return "\n".join(lines)


def _render_root(result: dict, head: str = "status") -> list:
    v, r = result["verification"], result["review"]
    lines = ["%s: %s%s" % (head, result["root"], " (change %s)" % result["change"] if result["change"] else ""),
             "  tree     : %s  head %s" % ((result["tree"]["state"] or "unknown")[:12],
                                           (result["tree"]["head"] or "none")[:12]),
             "  verification: %s" % v["state"]]
    for c in v.get("checks") or []:
        line = "    %-18s %s" % (c["id"], {"passed": "passed", "failed": "FAILED", "setup": "could not run",
                                           "no_tests": "ran no test", "missing": "no result on this tree",
                                           "unobserved": "TESTS NOT OBSERVED",
                                           "owed": "OWED (not a runnable command)", "certified": "certified",
                                           "covered": "covered by the certifier", "not_observed": "not observed"}.get(c["state"], c["state"]))
        if c.get("rerunAfterRed"):
            line += " (passed on a rerun after a red)"
        if c.get("testsObserved"):
            line += " (tests observed: %s)" % c["testsObserved"]
        if c["state"] in ("owed", "not_observed", "certified") or c["kind"] in ("full", "verify", "other"):
            line += "  %s" % (c.get("reason") or c["command"])[:90]
        lines.append(line)
    if v.get("reason") and v["state"] != "passed":
        lines.append("    " + v["reason"])
    rev = "  review      : %s" % r["state"].replace("_", " ")
    if r["state"] == "missing" and r.get("required") is False:
        rev = "  review      : not required (%s)" % r.get("why")
    if r.get("coverage") and r["state"] != "missing":
        rev += " coverage=%s" % r["coverage"]
    lines.append(rev)
    for key, label in (("uncovered", "changed but not reviewed"), ("changed", "changed since approval")):
        if r.get(key):
            lines.append("    %s: %s" % (label, ", ".join(r[key][:10])))
    for key in ("reason", "note", "baseNote", "namedNote"):
        if r.get(key) and not (key == "reason" and r["state"] == "missing" and r.get("required") is False):
            lines.append("    " + r[key])
    if r["state"] == "missing" and r.get("required"):
        lines.append("    required: " + (r.get("why") or ""))
    return lines
