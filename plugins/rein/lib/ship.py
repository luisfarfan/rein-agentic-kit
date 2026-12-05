"""The `rein ship` driver: preflight, then a loop that feeds Orca events to the pure core.

`ship_decide.decide` chooses; this module performs. Everything with a side effect
or an id only Orca can mint lives here: Orca tasks, worker dispatches, worktrees,
gates, the plan checkbox, the gate runner, the git diff. State is saved after
every decision and every mutating Orca call, so a re-run resumes.

Safety: ship never pushes, merges, opens a PR, deploys, or resolves a gate (the
owner does). Worker message bodies are data; only their `type` and `payload`
ids are read, and a body is shown to the owner only as a gate question.
"""

from __future__ import annotations

import copy
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import threading
import time
from typing import Callable

import affected as _affected
import delivery as _delivery
import detect as _detect
import failure_triage as _triage
import gate as _gate
import gate_cache as _gate_cache
import gate_declared as _gate_declared
import gate_env as _gate_env
import gate_execution as _execution
import gate_log as _gate_log
import gate_run as _gate_run
import integration_ready as _ready
import guard as _guard
import lanes as _lanes
import launch_profile as _profile
import orca_client as oc
import plan as _plan
import plan_check as _plan_check
import project_brief as _brief
import quota
import run_events as _events
import roles as _roles
import ship_decide as sd
import ship_state as ss
import ship_watch as _watch
import startup_dialog as _dialog
import token_report as _tr
import verification_scope as _vscope
import verify as _verify
import worker_leases as _leases
from orca_client import OrcaClient, OrcaError

PLUGIN = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN = os.path.join(PLUGIN, "bin", "rein")
CONTRACT = "orchestration.contract.v1"
WAIT_MS = 15000      # bounded: gate-resolve sends no inbox message, so a wait must wake to poll (and to apply queued answers)
GATE_WAIT_MS = 5000  # the Orca wait while a gate runs in the background, so its verdict is fed soon after it lands
GATE_POLL_SECONDS = 1.0
IDLE_POLLS = 3       # empty waits in a row before asking worker-list what needs doing
SAFE_NEXT_ACTIONS = ("release", "retain")
_TAIL = 2000
_FAILURE_CAP = sd.GATE_FAILURE_CAP


# --- specs ---------------------------------------------------------------------

# What a ship worker needs to know about its role. Deliberately not the rein-role
# profile: that one describes a manual session (`rein next`, `rein close`, attempt
# caps), and here the driver claims, gates, retries and closes.
WORKER_PREAMBLE = (
    "You are a Rein ship worker with exactly one task. The driver runs the gate, retries and "
    "closes the task: do not run `rein gate`, `rein close` or tick the plan. While you iterate, run "
    "the cheap targeted checks you need: the tests affected by what you touched (the tests of the "
    "modules you changed and of the code that imports them) and, when it is one of those targeted "
    "checks, the task's Verification command exactly as given. Fix what they report, then commit as "
    "instructed below. The driver runs the task's Verification command itself, as the acceptance "
    "check, right after you finish: do not run it again in full when it is the whole suite or a slow "
    "run. Do not run the project's full test suite otherwise: after you, the driver runs lint, "
    "typecheck and the affected tests, and the full suite once per repo before the audit. "
    "If you are blocked, ask the owner with `orca orchestration ask --question \"<class>: <text>\"`, "
    "where <class> is `operational` (environment, tooling, how to run something), `scope` (what is in "
    "or out of this task) or `product` (a decision only the owner can make). The project brief below, "
    "when this message has one, already says what the project declares: do not ask for that."
)


DECISIONS_LIMIT = 1500
DECISION_QUESTION_CAP = 600  # how much of a gate's question the audit brief quotes
OWNER_DECISIONS_LIMIT = 3000


def _cited_ids(entry: dict, *extra: str) -> set:
    """The decision ids (`D6`) a task's own text cites: its title, acceptance, verification and notes,
    plus `extra` -- for a generated task (an audit or gate fix) the findings, the failure and the
    Verification it was given, which no plan entry holds."""
    parts = [x for x in extra if isinstance(x, str)]
    for value in (entry or {}).values():
        if isinstance(value, str):
            parts.append(value)
        elif isinstance(value, (list, tuple)):
            parts += [v for v in value if isinstance(v, str)]
    return set(re.findall(r"\bD\d+\b", " ".join(parts)))


def _decisions_block(decisions: list, cited=(), path: str = "") -> str:
    """One line per plan decision, whole lines only. The ones the task cites (`cited`) are always
    in, whatever their size; the others fill DECISIONS_LIMIT in plan order. Whatever is left out is
    said, with the absolute path of the plan's tasks.md where the worker -- whose worktree may be
    another repo's -- can read it."""
    lines = []
    for d in decisions:
        line = "- %s: %s" % (d.get("id"), d.get("title"))
        if d.get("rationale"):
            line += " \u2014 %s" % d["rationale"]
        lines.append((str(d.get("id")), line.replace("\n", " ")))
    must = {i for i, _ in lines if i in set(cited or ())}
    size = sum(len(line) + 1 for i, line in lines if i in must)
    kept, left = [], []
    for ident, line in lines:
        if ident in must:
            kept.append(line)
        elif size + len(line) + 1 <= DECISIONS_LIMIT:
            kept.append(line)
            size += len(line) + 1
        else:
            left.append(ident)
            kept.append(None)  # keeps plan order; dropped below
    out = [line for line in kept if line is not None]
    if left:
        out.append("(decisions not shown here: %s -- the full list is in %s)"
                   % (", ".join(left), path or "the plan's tasks.md"))
    return "\n".join(out)


def owner_decisions_block(decisions: list) -> list:
    """The audit brief's lines for the owner's answers to this run's gates; [] when there are none.

    Newest last; when they do not fit OWNER_DECISIONS_LIMIT, the oldest are dropped first."""
    lines = []
    for d in decisions or []:
        if not isinstance(d, dict):
            continue
        who = "task %s" % d["task_id"] if d.get("task_id") else "the run"
        question = " ".join(str(d.get("question") or "").split())[:DECISION_QUESTION_CAP]
        lines.append("- %s (%s gate): %s%s" % (who, d.get("kind") or "?", "asked: %s -> " % question if question else "",
                                                "answered: %s" % " ".join(str(d.get("answer") or "").split())))
    while lines and sum(len(x) + 1 for x in lines) > OWNER_DECISIONS_LIMIT:
        lines.pop(0)
    if not lines:
        return []
    return ["Owner decisions during this run (binding: the owner already chose these; do not ask again, "
            "and do not report following them as a finding):"] + lines


def env_instruction(env_lines: list) -> str:
    """The brief's first line when the repo declares `gate.env`: Orca cannot pass an environment."""
    if not env_lines:
        return ""
    return ("Test environment: run `%s` in your shell before any test command (in the same command "
            "when your shell does not keep variables); every test you run must use it." % " && ".join(env_lines))


def _verification_line_text(entry: dict) -> str:
    raw = str(entry.get("raw") or "")
    if entry.get("tier") == "full":
        return "[full] %s (owed at the full gate: Rein runs it there, not for this task)" % raw
    if entry.get("kind") == "target":
        return "test target(s) %s (run through the project's testOne)" % ", ".join(entry.get("targets") or [raw])
    return raw


def build_task_spec(task: ss.TaskState, plan: dict, env_lines: list = (), allowed_config: list = (),
                    project_brief: list = ()) -> str:
    """`project_brief` (project_brief.render) is the standing section every dispatch carries; empty
    when the project declares nothing, and then the text is what it always was."""
    entry = next((t for t in plan.get("tasks") or [] if t.get("id") == task.id), {})
    lines = [WORKER_PREAMBLE, ""] + (list(project_brief) + [""] if project_brief else [])
    lines.append("Task %s: %s" % (task.id, entry.get("title") or task.id))
    if env_lines:
        lines = [env_instruction(list(env_lines)), ""] + lines
    if entry.get("acceptance"):
        lines += ["Acceptance criteria:"] + ["- %s" % c for c in entry["acceptance"]]
    if getattr(task, "verifications", None):
        lines += ["Verification (every task-tier line runs, in order, and all must pass):"] + [
            "- " + _verification_line_text(v) for v in task.verifications]
    elif task.verification:
        lines.append("Verification command: %s" % task.verification)
    if allowed_config:
        lines.append("Gate config you may change (this task's `Gate config:`): %s. Any other config "
                     "file Rein judges the work with stays off limits." % ", ".join(allowed_config))
    if plan.get("why"):
        lines += ["", "Why: %s" % plan["why"]]
    decisions = _decisions_block(plan.get("decisions") or [], _cited_ids(
        entry, task.audit_findings, task.last_failure, task.verification), str(plan.get("path") or ""))
    if decisions:
        lines += ["", "Decisions (binding):", decisions]
    if plan.get("scopeOut"):
        lines += ["Out of scope:"] + ["- %s" % s for s in plan["scopeOut"]]
    findings = task.audit_findings
    if not findings and sd._is_fix(task) and task.attempts == 0:
        findings = task.last_failure  # a state saved before audit_findings existed
    if findings:
        lines += ["", "The audit found these blocking problems. For each one: confirm it first with its "
                  "evidence (a failing test, or the interleaving it describes), then make the smallest change "
                  "that fixes its cause. Add no table, service or abstraction the finding does not require. "
                  "Spend at most three attempts confirming one: if you cannot, ask the owner with `orca "
                  "orchestration ask --question \"<class>: <text>\"` instead of changing code. (A finding that is not "
                  "about the %s repository belongs to another repository's fix task.)" % task.repo, findings]
    if sd.is_gate_fix(task) and task.last_failure:
        lines += ["", "The full test suite of %s (run once every task was done, before the audit) failed, "
                  "and what failed still fails when run alone (or a lint, typecheck or build slot is red). "
                  "First run each failing test alone (the project's testOne command). "
                  "Fix only a failure the change causes. If a test passes alone, or fails the same way on "
                  "the change's base, do not edit tests, fixtures or test setup: ask the owner with "
                  "`orca orchestration ask --question \"<class>: <text>\"`. The failure:" % task.repo,
                  task.last_failure]
    elif task.last_failure and task.last_failure != findings:
        # Also after the owner's "retry", which resets the attempts: a fresh worker must not start blind.
        lines += ["", "The previous attempt failed this check; fix it:", task.last_failure]
    lines += ["", "Edit only the %s repository." % task.repo,
              "Commit your work on this worktree's branch when your checks pass. Never push.",
              "Leave nothing uncommitted: new files included, or delete what is not part of the task.",
              "Never push, merge, open a pull request or deploy."]
    lines += GUARDRAILS
    lines.append("Never read or print .env* files or credentials.")
    return "\n".join(lines)


def build_review_artifact(change: str, task: ss.TaskState, entry: dict, worktree: str, commits: list) -> str:
    """The sign-off sheet a human_review gate asks the owner to check: what the task was, what
    changed, how to answer. Kept with the plan so it survives a restart."""
    lines = ["# Review: %s -- %s" % (task.id, entry.get("title") or task.id), "",
             "Change: %s  \nRepo: %s  \nWorktree: %s" % (change, task.repo, worktree or "(unknown)"), ""]
    if entry.get("acceptance"):
        lines += ["## Acceptance criteria", ""] + ["- [ ] %s" % c for c in entry["acceptance"]] + [""]
    if task.verification:
        lines += ["## Verification", "", "`%s`" % task.verification, ""]
    if task.touched:
        lines += ["## Files this task changed", ""] + ["- %s" % f for f in task.touched[:100]] + [""]
    if commits:
        lines += ["## Commits", ""] + ["- %s" % c for c in commits[:50]] + [""]
    lines += ["## Answer", "",
              "Check the list above by hand, then `rein answer %s approve` (or `reject`)." % change, ""]
    return "\n".join(lines)


def gate_config_allowed(plan: dict, state, task, default_repo: str = "") -> list:
    """The gate-config paths `task` may change: its own `Gate config:` field, plus those of the
    tasks of its repo already done (their change is in the diff since the base). A pending
    task's declaration, or any mention in a task's text, grants nothing."""
    out = []
    for entry in plan.get("tasks") or []:
        tid = entry.get("id")
        if (entry.get("repo") or default_repo) != task.repo or not entry.get("gateConfig"):
            continue
        done = (state.tasks.get(tid) is not None and state.tasks[tid].status == "done")
        if tid == task.id or done:
            out += [p for p in _guard.declared_paths(entry["gateConfig"]) if p not in out]
    return out


# What no worker or auditor may do. Rein checks the last two when a task ends (guard.py).
GUARDRAILS = [
    "Work only inside your worktree: never invoke, yourself, scripts that live outside it (a sibling "
    "repo's, a harness or update script) and never write files outside it.",
    "The repo's git hooks must run when you commit, even when they call scripts in other repositories: "
    "that is the repo's own setup, not you running outside scripts, so commit normally and let them run "
    "(no need to ask).",
    "Never bypass the repo's hooks: no `--no-verify` / `-n`, no LEFTHOOK=0, LEFTHOOK_EXCLUDE, SKIP, "
    "HUSKY=0 or the like. A hook that fails is yours to fix, or a question for the owner.",
    "Never modify the configuration Rein judges the work with (flow.config.json, the task runner's "
    "config such as mise.toml or a Makefile, test setup such as conftest.py or a vitest/jest config, "
    "any gate.protected file) unless your task declares that file in its `Gate config:` field: Rein "
    "rejects the change if you do.",
    "Never edit global or user configuration (~/.claude, ~/.codex, your shell's or git's config) or a "
    "repository other than your task's.",
]


REAUDIT_SCOPE = (
    "This is a re-audit after a fix round. Verify ONLY that each finding below is fixed. "
    "Report as BLOCKING only (a) a finding below that is not fixed, or (b) a defect the fix "
    "commits introduced that breaks the change. Everything else is IMPORTANT or SUGGESTION "
    "\u2014 do not re-audit the whole change."
)


AUDIT_SKILL = os.path.join(PLUGIN, "skills", "rein-audit", "SKILL.md")

INLINE_REVIEW = ("If you cannot launch the code-reviewer agent (Codex, Antigravity and other non-Claude "
                 "auditors cannot), do the five-axis review yourself: correctness, readability, "
                 "architecture, security, performance. Never ask the gate for a reviewer.")


def build_audit_spec(plan: dict, changed: dict, reviewer_profile: str,
                     audit_root: str = "", change: str = "", previous_blocking: list = (),
                     fix_commits: dict = None, env_lines: dict = None, gate_commands: dict = None,
                     owner_decisions: list = (), deferred_unrun: dict = None,
                     certification_deferred: dict = None, audit_base: str = "", project_briefs: dict = None) -> str:
    """The auditor's brief. The verdict is recorded in the audit worktree, never the plan repo.

    `project_briefs` maps a checkout path to its standing project brief (project_brief.render).

    `audit_base` (a commit or ref the audit worktree's change started from) goes into the record
    command as `--base`, so the record covers every file that changed since it.

    With `previous_blocking` it is a re-audit: only those findings are verified."""
    lines = [reviewer_profile.strip(), ""]
    if previous_blocking:
        lines += ["You wrote none of the change.", REAUDIT_SCOPE] + ["- %s" % f for f in previous_blocking]
        for path, info in (fix_commits or {}).items():
            lines.append("Fix-round commits in %s (since %s):" % (path, info.get("base") or "?"))
            lines += ["  %s" % c for c in (info.get("log") or [])[:30]] or ["  (none)"]
    else:
        lines.append("Audit the change as a whole; you wrote none of it.")
    if plan.get("why"):
        lines.append("Why: %s" % plan["why"])
    lines += owner_decisions_block(list(owner_decisions or []))
    if any(isinstance(d, dict) and d.get("kind") == "repo_gate_inconclusive" and d.get("answer") == "skip"
           for d in owner_decisions or ()):
        lines.append("A full gate was INCONCLUSIVE and the owner skipped it (above): it is not a pass. Check "
                     "whether the change can cause those failures (a race, ordering, shared state); a cause "
                     "you can show is a finding.")
    for repo, commands in sorted((deferred_unrun or {}).items()):
        if commands:
            lines.append("The owner skipped the full gate of %s, so these checks its tasks deferred to it never "
                         "ran: %s. They are NOT passed; say so in your verdict." % (repo, " ; ".join(commands)))
    for repo, commands in sorted((certification_deferred or {}).items()):
        if commands:
            lines.append("Owned by the certification of %s and not run here (not passed yet): %s."
                         % (repo, " ; ".join(commands)))
    lines.append(INLINE_REVIEW)
    # Not every auditor has Claude's skill loader (Codex, Antigravity): the skill is a plain file.
    lines.append("The rein-audit skill is the file %s: read it and follow its steps "
                 "(no skill loader is needed)." % AUDIT_SKILL)
    lines.append("Audit worktree (your working directory): %s" % audit_root)
    for path, files in changed.items():
        lines.append("Run the rein-audit skill on %s" % path)
        if (env_lines or {}).get(path):
            lines.append("  " + env_instruction(env_lines[path]))
        lines += ["  " + line for line in (project_briefs or {}).get(path) or []]
        if (gate_commands or {}).get(path):
            lines.append("  Mechanical checks: run `%s` -- not the test, lint or typecheck commands "
                         "themselves, and never with a shorter --timeout. A check that passed on this "
                        "exact state is reused (printed `cached`)." % gate_commands[path])
        # Files outside the audit worktree are listed absolute, so --files can name them.
        lines += ["  changed: %s" % (f if path == audit_root else os.path.join(path, f)) for f in files[:50]]
    record = ("  rein review record --root %s --change %s --verdict <APPROVED|CHANGES_REQUESTED> "
              "--reviewer <your name> --files <comma-separated changed files that still exist; "
              "absolute paths for files outside %s> --findings \"BLOCKING: <file:line> expected: ... observed: ... "
              "evidence: ... breaks: ...|IMPORTANT: ...\""
              % (shlex.quote(audit_root), shlex.quote(change), audit_root))
    if audit_base:
        # The record then refuses an APPROVED that leaves a changed file out, and names it.
        record = record.replace(" --verdict ", " --base %s --verdict " % shlex.quote(audit_base), 1).replace(
            "changed files that still exist;",
            "every changed file (a deleted one too, by name) plus any file you relied on for context;", 1)
    lines += ["Record the verdict with exactly this command, run in the audit worktree:", record,
              "Never record into any other checkout. If `rein` is not on PATH, run: python3 %s" % BIN,
              "Never push, merge, open a pull request or deploy."]
    lines += GUARDRAILS
    lines.append("Never read or print .env* files or credentials.")
    return "\n".join(lines)


# Untracked folders of agent tools: what a session or its subagents leave in a worktree, never the task's.
AGENT_TOOL_DIRS = (".claude/", ".codex/", ".agents/", ".gemini/", ".orca/", ".rein/")


def _leftover(path: str, name: str) -> bool:
    """An untracked entry that is not the worker's change: an agent tool's folder, or a nested git
    repository or worktree (a subagent's isolated checkout)."""
    if name.startswith(AGENT_TOOL_DIRS) or name.rstrip("/") + "/" in AGENT_TOOL_DIRS:
        return True
    full = os.path.join(path, name.rstrip("/"))
    return os.path.isdir(full) and os.path.exists(os.path.join(full, ".git"))


def _uncommitted(path: str) -> dict:
    """`{file: content id}` of every uncommitted file of a worktree the worker could have made: tracked
    files with changes and untracked files, without git-ignored ones and leftovers (`_leftover`).
    Raises LaneError when git cannot tell."""
    names = _lanes.tracked_dirty(path) + [n for n in _lanes.untracked(path) if not _leftover(path, n)]
    names = list(dict.fromkeys(names))[:2000]
    present = [n for n in names if os.path.isfile(os.path.join(path, n))]
    ids = {}
    if present:
        proc = subprocess.run(["git", "-C", path, "hash-object", "--no-filters", "--stdin-paths"],
                              input="\n".join(present) + "\n", capture_output=True, text=True, timeout=120)
        if proc.returncode != 0:
            raise _lanes.LaneError("git hash-object in %s failed: %s" % (path, proc.stderr.strip()[:300]))
        ids = dict(zip(present, proc.stdout.split()))
    return {n: ids.get(n, "deleted") for n in names}


def uncommitted_snapshot(path: str) -> dict:
    """What `_uncommitted` finds when a worker starts; {} when git cannot say."""
    try:
        return _uncommitted(path)
    except (_lanes.LaneError, OSError, subprocess.SubprocessError):
        return {}


def uncommitted_work(path: str, before=None) -> tuple:
    """`(0, "")` when every change of the worker in the worktree is committed; `(1, why)` when it left
    changed tracked files, or new files (with lanes only commits are integrated, so a gate judges
    committed work only); `(126, why)` when git could not tell. Not counted: git-ignored files,
    agent tools' folders, nested repositories, and files that were already uncommitted, with the
    same content, when the worktree was given to the task (`before`: an earlier gate's output,
    someone else's file)."""
    if isinstance(before, (list, tuple)):
        before = {n: None for n in before}  # an older state: names only
    before = before or {}
    try:
        now = _uncommitted(path)
    except (_lanes.LaneError, OSError, subprocess.SubprocessError) as exc:
        return 126, "the worktree's state could not be read: %s" % exc
    loose = [n for n, ident in now.items() if n not in before or (before[n] is not None and before[n] != ident)]
    if not loose:
        return 0, ""
    return 1, ("uncommitted work in %s: %s. Commit all of your work (or delete what is not part of it): with "
               "parallel lanes only commits are integrated, so the gate judges committed work only."
               % (path, ", ".join(loose[:10])))


def audit_gate_command(path: str, repo: str = "", env_root: str = "", *, task_base: str = "",
                       run_evidence: str = "") -> str:
    """The `rein gate` an auditor runs on a worktree: the same slots and env as Rein's own full gate
    before the audit, so every slot that passed there is a cache hit. `run_evidence` (this ship run's
    evidence directory) lets a repo whose global cache is off reuse those passes too."""
    argv = ["rein", "gate", path]
    if repo:
        argv += ["--repo", repo]
    if env_root:
        argv += ["--env-root", env_root]
    # Scoped by the integration handoff, as Rein's own gate was: the certification runs the full suite.
    tier = ["--tier", "task", "--base", task_base, "--defer-full-test"] if task_base else ["--tier", "full"]
    if run_evidence:
        tier += ["--run-evidence", run_evidence]
    return shlex.join(argv + tier)


def head_sha(path: str) -> str:
    """HEAD of a worktree, or "" when git cannot say."""
    try:
        return _git_lines(path, "rev-parse", "HEAD")[0]
    except (RuntimeError, IndexError, OSError):
        return ""


def is_ancestor(path: str, ref: str) -> bool:
    """`ref` is an ancestor of (or is) the worktree's HEAD; False when git cannot say."""
    try:
        proc = subprocess.run(["git", "-C", path, "merge-base", "--is-ancestor", ref, "HEAD"],
                              capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0


def fix_log(path: str, base: str) -> list:
    """`git log --oneline <base>..HEAD` of a worktree; [] when git cannot say."""
    try:
        return _git_lines(path, "log", "--oneline", "%s..HEAD" % base)
    except (RuntimeError, OSError):
        return []


def _git_lines(path: str, *args: str) -> list:
    proc = subprocess.run(["git", "-C", path, *args], capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout).strip()[:500] or "git %s failed" % args[0])
    return [line for line in proc.stdout.splitlines() if line.strip()]


def _worktree_dirty(path: str) -> bool:
    """Uncommitted edits or new files outside Rein's own `.rein/`."""
    try:
        lines = _git_lines(path, "status", "--porcelain", "--untracked-files=all")
    except (RuntimeError, OSError):
        return False
    return any(ln[3:].strip().strip('"') and not ln[3:].strip().strip('"').startswith(".rein")
               for ln in lines)


def changed_files(worktree_path: str, base_ref: str) -> list:
    """Everything the workers changed: commits since the base, uncommitted edits and new files.

    A worker that forgot to commit must not make its change invisible to the
    audit, so all three are united. Rein's own `.rein/` state is not a change.
    """
    return _affected.changed_files(worktree_path, base_ref)


def attempt_touched(path: str, launch_head: str) -> list:
    """The files a worker attempt changed since its launch HEAD; [] when that is not known."""
    if not path or not launch_head:
        return []
    try:
        return changed_files(path, launch_head)
    except (RuntimeError, OSError):
        return []


_PATHLIKE = re.compile(r"[\w@.\-/]+\.[A-Za-z0-9]+")


def _named_files(text: str, path: str, known: list) -> list:
    """The repo-relative files `text` names: among `known`, and any path-like word that is a file
    in the worktree `path` (a failing test the change never touched)."""
    found = [f for f in known if sd._names_file(text, f)]
    for word in _PATHLIKE.findall(text or ""):
        rel = word[len(path.rstrip("/")) + 1:] if path and word.startswith(path.rstrip("/") + "/") else word
        rel = rel[2:] if rel.startswith("./") else rel
        if rel and not rel.startswith("/") and ".." not in rel.split("/") and rel not in found \
                and path and os.path.isfile(os.path.join(path, rel)):
            found.append(rel)
    return found


def fix_verification(task, plan: dict, state, path: str, resolved: dict, default_repo: str = "") -> str:
    """The Verification an audit or gate fix task runs: the commands of the original tasks of its
    repo that touched the files its findings name, else the repo's affected tests for those files
    (its testOne), else its full test suite; "" when the repo has no test command at all."""
    text = task.audit_findings or task.last_failure or ""
    originals = [e for e in plan.get("tasks") or []
                 if (e.get("repo") or default_repo) == task.repo and e.get("id") in state.tasks
                 and not sd._is_fix(state.tasks[e["id"]])]
    known = sorted({f for e in originals for f in (state.tasks[e["id"]].touched or [])})
    named = _named_files(text, path, known)
    commands, owners = [], []
    for e in originals:
        if set(state.tasks[e["id"]].touched or []) & set(named):
            command, _ = task_verification_command(state.tasks[e["id"]].verification or "")
            # The candidate's own commands never stand in for evidence on the files the findings name:
            # the repo gate runs them once. (Each command is joined below in a subshell, which would
            # hide a candidate-level part from the split.)
            command = _vscope.split(command, resolved)[0] if command else ""
            if command:
                owners.append(e["id"])
                if command not in commands:
                    commands.append(command)
    if commands:
        # Each command in its own subshell: `a && b || c` would let c recover a's failure.
        joined = commands[0] if len(commands) == 1 else " && ".join("( %s )" % c for c in commands)
        return "`%s` (the Verification of %s, which touched %s)" % (
            joined, ", ".join(owners), ", ".join(named[:5]))
    tests = (resolved or {}).get("commands") or {}
    if named and path:
        info = _affected.compute(path, resolved or {}, named)
        if info.get("mode") == "run" and not verification_refusal(info["command"]):
            return "`%s` (the tests affected by %s)" % (info["command"], ", ".join(named[:5]))
    if tests.get("test") and not verification_refusal(tests["test"]):
        return "`%s` (the repo's full test suite)" % tests["test"]
    return ""


def gate_outer_bound(path: str, unit_only: bool, timeout: float, repo: str = "", tier: str = "") -> float:
    """What one `rein gate` may take at most: the sum of the budgets of the slots it will run
    (gate_run.slot_budget), never less than one `timeout`."""
    resolved = _detect.resolve(path, facts=False)
    commands = resolved.get("commands") or {}
    execution = _execution.settings(resolved)
    repo = repo or _gate_env.repo_name_of(path)
    slots = _gate_run.gate_slots(commands, integration=_gate_run.includes_release(tier, unit_only))
    if tier == "task":
        slots = [s for s in slots if s in _gate_run.TASK_SLOTS or s == "test"]
        if "test" not in slots and commands.get("testOne"):
            slots.append("test")
    total = 0.0
    for slot in slots:
        choices = [(slot, commands.get(slot) or "")]
        if tier == "task" and slot == "test":
            one = commands.get("testOne") or ""
            choices.extend((("testOne", one), ("affected", commands.get("testAffected") or one)))
        total += max(_gate_run.step_budget(repo, slot, configured, commands, timeout)
                     + _execution.overhead(execution, (name,)) for name, configured in choices)
    declared = _gate_declared.read(resolved)
    if declared["declared"] and not declared["errors"]:
        # What gate.alwaysRun and gate.areas add; every area, since the matched ones are the gate's to find.
        extra = declared["alwaysRun"] + ([c for found in declared["areas"].values() for c in found]
                                         if tier == "task" else [])
        for command in extra:
            total += _gate_run.step_budget(repo, "alwaysRun", command, commands, timeout)
    prepare = _gate_env.prepare_command(resolved, path, repo)
    if prepare:
        total += _gate_run.step_budget(repo, "prepare", prepare, commands, timeout)
        total += _execution.overhead(execution, ("prepare",))
    return max(total, timeout)


def _fit_blocks(blocks: list, cap: int) -> str:
    """`[(header, lines)]` joined within `cap` characters.

    Headers are never cut. A block that fits keeps all its lines; the rest
    share what is left evenly, and each keeps its decisive part (verify's
    selector: failure evidence first, the tail over the head)."""
    def render(parts):
        return "\n\n".join(("%s\n%s" % (h, "\n".join(ls))).rstrip() for h, ls in parts)

    whole = render(blocks)
    if len(whole) <= cap:
        return whole
    room = cap - sum(len(h) + 3 for h, _ in blocks)
    sizes = [sum(len(x) + 1 for x in ls) for _, ls in blocks]
    budget = [0] * len(blocks)
    left = list(range(len(blocks)))
    while left and room > 0:  # water-fill: small blocks keep everything, big ones share the rest
        share = room // len(left)
        small = [i for i in left if sizes[i] <= share]
        if not small:
            for i in left:
                budget[i] = share
            break
        for i in small:
            budget[i] = sizes[i]
            room -= sizes[i]
            left.remove(i)
    parts = []
    for (h, ls), size, b in zip(blocks, sizes, budget):
        if size > b:
            ls = _verify.failure_lines("\n".join(ls), cap=10 ** 6, max_chars=max(b, 0))
        parts.append((h, ls))
    return render(parts)[:cap]


def _red_results(results: dict) -> list:
    """`(slot, result)` of every gate slot that explains a verdict that is not green."""
    return [(slot, res) for slot, res in sorted(results.items()) if _gate.is_gate_slot(slot)
            and res.get("outcome") not in ("ok", "skipped")
            and not (res.get("outcome") == "proves_nothing"
                     and not (res.get("errorLines") or res.get("outputHead")))]


# Why a gate whose slots all passed may still be red (gate.decide_gate).
_SLOTLESS_RED = ("the render failed", "review gate not satisfied")


def _judged_slots(out: str) -> tuple:
    """`([(slot, result)] of the red slots that can be read, whether the report is whole)`."""
    try:
        data = json.loads(out or "")
        results, decision = data["report"]["results"], data.get("decision") or {}
        named = {str(f).split(" ", 1)[0] for f in decision.get("failed") or ()}
        slots = {s: r for s, r in results.items() if _gate.is_gate_slot(s)}
        good = {s: r for s, r in slots.items() if isinstance(r, dict) and isinstance(r.get("outcome"), str)}
        not_ok = {s for s, r in good.items() if r["outcome"] not in (_verify.OUTCOME_OK, _verify.OUTCOME_SKIPPED)}
        whole = len(good) == len(slots) and named <= not_ok and bool(
            not_ok or str(decision.get("reason") or "").startswith(_SLOTLESS_RED))
        return [(s, good[s]) for s in sorted(not_ok)], whole
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return [], False


def _slot_kind(slot: str, r: dict) -> str:
    return _triage.check_kind(slot, r["outcome"], r.get("errorLines"), r.get("outputHead"), r.get("infraLines"),
                              r.get("exitCode"), r.get("setupTrouble") is True)


def red_checks(out: str) -> list:
    """The failure_triage.check_kind of every red slot of a red `rein gate --json` report ([] when none
    is: a render or review rejection). What is missing, unreadable or contradictory is "unreadable",
    beside what can be read, which never speaks for it."""
    red, whole = _judged_slots(out)
    return ([] if whole else ["unreadable"]) + [_slot_kind(slot, r) for slot, r in red]


def red_defects(out: str) -> list:
    """The failure_triage.defect_ids of the slots that proved the code red."""
    return [found for slot, r in _judged_slots(out)[0] if _slot_kind(slot, r) == "code"
            for found in _triage.defect_ids(slot, r.get("errorLines"), r.get("outputHead"))]


def failure_detail(out: str) -> str:
    """What a failed gate tells the worker: the failing slots' decisive error lines.

    Built from the `rein gate --json` report when it parses. Only the slots the
    gate decides on count (`testOne`, `serve` and custom slots prove nothing).
    When no slot explains the verdict, the gate's own reason does. Anything
    else (timeout message, crash) keeps the plain tail."""
    out = out or ""
    try:
        data = json.loads(out)
        results = data["report"]["results"]
        decision = data.get("decision") if isinstance(data.get("decision"), dict) else {}
        blocks = []
        for slot, res in _red_results(results):
            lines = res.get("errorLines") or res.get("outputHead") or []
            if not lines and res.get("error"):
                lines = [str(res["error"])]
            blocks.append(("%s [%s] exit=%s $ %s" % (
                res.get("slot") or slot, res.get("outcome"), res.get("exitCode"), res.get("command")),
                [str(x) for x in lines]))
    except (ValueError, KeyError, TypeError, AttributeError):
        return out[-_TAIL:]
    if not blocks:
        reason = str(decision.get("reason") or "").strip()
        if reason:
            return "gate %s: %s" % (decision.get("decision") or "not green", reason)
        ran = ", ".join("%s [%s]" % (k, (v or {}).get("outcome")) for k, v in sorted(results.items()))
        return "the gate was not green but reported no failing check (%s)" % (ran or "nothing ran")
    return _fit_blocks(blocks, _FAILURE_CAP)


def _commands_in(value) -> list:
    if isinstance(value, str):
        value = [value]
    return [" ".join(v.split()) for v in value or () if isinstance(v, str) and v.strip()] if isinstance(
        value, (list, tuple)) else []


def gate_scope(task, path: str, base: str) -> tuple:
    """`(runner options, why)` for a task's gate, chosen from its criterion. An implementation task:
    the task tier (lint, typecheck, the tests its change reaches) from `base`. A `Type: verification`
    task: its own Verification (run by the driver) plus that task tier, with the repo's render
    demand kept; the candidate-level part of that Verification (`gate.fullVerify`, `commands.test`,
    `commands.build`) is deferred to one run per repo (verification_scope), so a Verification that is
    entirely that gets the task tier too. The full gate (every slot, `testIntegration` included) only
    when the plan says `Gate: full`; an unrecognised `Gate:` value runs the full gate too, never a
    smaller one."""
    value = str(getattr(task, "gate", "") or "").strip().lower()
    verification = task.type == "verification"
    full_why = ""
    if value == "full":
        full_why = "Gate: full in the plan"
    elif value:
        full_why = "unrecognised `Gate: %s` in the plan: the full gate runs rather than a smaller one" % value
    elif verification:
        command, why_not = task_verification_command(task.verification or "")
        resolved = _detect.resolve(path, facts=False) if path and os.path.isdir(path) else {}
        if not command:
            # Nothing of the criterion's own would run: the task tier alone proves too little.
            full_why = "its Verification will not run (%s): the full gate runs instead" % (why_not or "none")
        else:
            targeted, deferred = _vscope.split(command, resolved)
            if deferred and not targeted:
                return ({"tier": "task", "base": base, "keep_policy": True},
                        "verification task: its Verification is candidate-level (%s), deferred to one run per "
                        "repo; the task tier judges the task" % "; ".join(deferred))
    if full_why:
        # A verification task keeps the default, render-aware full gate; any other one the full tier.
        return ({} if verification else {"tier": "full"}), full_why
    if verification:
        return ({"tier": "task", "base": base, "keep_policy": True},
                "verification task: its Verification plus the task tier, render demand kept")
    return {"tier": "task", "base": base}, ""


def verification_runs(lines: list, resolved: dict) -> dict:
    """What a task with several Verification lines runs at its task gate: `commands` (the targeted part of
    each task-tier line, in order), `deferred` (their candidate-level parts, and every `[full]` command:
    owed at the repo's full gate), `why` (why nothing runs) and `error` (a test target the project cannot
    compose through `commands.testOne`: the task cannot be verified, which is never a pass)."""
    plan_ = _verify.expand_verifications(lines, (resolved or {}).get("commands") or {})
    out = {"commands": [], "deferred": [], "why": plan_["error"], "error": plan_["error"]}
    if plan_["error"]:
        return out
    for item in plan_["run"]:
        targeted, deferred = _vscope.split(item["command"], resolved)
        if targeted and targeted not in out["commands"]:
            out["commands"].append(targeted)
        out["deferred"] += [d for d in deferred if d not in out["deferred"]]
    out["deferred"] += [f["command"] for f in plan_["full"] if f["command"] not in out["deferred"]]
    out["why"] = "; ".join("%s (%s)" % (n["raw"], n["why"]) for n in plan_["notRun"]) or (
        "" if out["commands"] else "it has no task-tier line to run")
    return out


def task_verification_selects(task, path: str) -> bool:
    """Whether the project declares `gate.taskTest: affected` and this task's own Verification will run
    here, so that it can stand in for the project-wide test command at the task tier."""
    if not path or not os.path.isdir(path) or task.type in UNRUN_VERIFICATION_TYPES:
        return False
    resolved = _detect.resolve(path)
    gate_cfg = resolved.get("gate")
    if not isinstance(gate_cfg, dict) or gate_cfg.get("taskTest") != "affected":
        return False
    lines = list(getattr(task, "verifications", None) or [])
    if lines:
        runs = verification_runs(lines, resolved)
        return bool(runs["commands"]) and not runs["error"]
    command, _why = task_verification_command(task.verification or "")
    return bool(command) and bool(_vscope.split(command, resolved)[0])


def wait_snapshot(path: str) -> dict:
    """What a capacity wait starts on: the worktree's HEAD and tree state (gate_cache.tree_state)."""
    return {"head": head_sha(path), "tree": _gate_cache.tree_state(path)}


def revalidate_wait(path: str, recorded: dict) -> str:
    """Before an automatic re-run of a waiting gate: "" when there was no wait, else whether the
    worktree is still what the wait started on. A change is not refused: the gate judges the current
    state, and the log says so."""
    if not recorded:
        return ""
    now = wait_snapshot(path)
    if now == {k: recorded.get(k, "") for k in now}:
        return "inputs unchanged since the capacity wait started (head %s)" % (now["head"][:12] or "?")
    return ("inputs changed since the capacity wait started (head %s -> %s, tree %s); the gate re-runs "
            "on the current state" % ((recorded.get("head") or "?")[:12], (now["head"] or "?")[:12],
                                      "changed" if now["tree"] != recorded.get("tree") else "same"))


class GateCancelled(Exception):
    """The driver no longer needs this gate (its task timed out while gating)."""


def _gate_process(argv: list, timeout: float, cancel=None):
    """Run one `rein gate` to completion: a CompletedProcess, TimeoutExpired past `timeout`, or
    GateCancelled once `cancel` is set. Either way out, its whole process group is killed."""
    if cancel is None:
        return subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            start_new_session=True)
    deadline = time.monotonic() + timeout
    while True:
        try:
            out, err = proc.communicate(timeout=0.5)
            return subprocess.CompletedProcess(argv, proc.returncode, out, err)
        except subprocess.TimeoutExpired:
            stop = cancel.is_set()
            if stop or time.monotonic() >= deadline:
                # SIGTERM first: `rein gate` then kills the check it is running (its own group).
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
                    proc.communicate(timeout=5)
                except (ProcessLookupError, subprocess.TimeoutExpired, OSError, ValueError):
                    pass
                _verify._kill_group(proc)
                try:
                    proc.communicate(timeout=5)
                except (subprocess.TimeoutExpired, OSError, ValueError):
                    pass
                if stop:
                    raise GateCancelled()
                raise subprocess.TimeoutExpired(argv, timeout)


def default_gate_runner(path: str, unit_only: bool, timeout: float = 900.0, *,
                        repo: str = "", env_root: str = "", tier: str = "", base: str = "",
                        cancel=None, keep_policy: bool = False, defer_full_test: bool = False,
                        run_evidence: str = "", task_verification: bool = False) -> tuple:
    """`rein gate <path> --json [--unit-only] --timeout <s>`, with this process's Python and this checkout's bin.

    `timeout` is the per-command budget `rein gate` gives each configured command;
    the subprocess itself gets an outer bound so a hung gate cannot hang the driver.
    `repo` and `env_root` (the plan root) let it expand the worktree's `gate.env`. `tier`
    "task" (with the change's `base`) runs lint, typecheck and the affected tests; "full"
    runs every gate slot, the repo's pre-audit gate. `cancel` (a threading.Event) stops it.
    """
    argv = ([sys.executable, BIN, "gate", path, "--json"] + (["--unit-only"] if unit_only else [])
            + ["--timeout", "%g" % timeout])
    if repo:
        argv += ["--repo", repo]
    if env_root:
        argv += ["--env-root", env_root]
    if tier:
        argv += ["--tier", tier]
    if base:
        argv += ["--base", base]
    if keep_policy:
        argv.append("--keep-policy")
    if defer_full_test:
        argv.append("--defer-full-test")
    if task_verification:
        argv.append("--task-verification")
    if run_evidence:
        argv += ["--run-evidence", run_evidence]
    outer = gate_outer_bound(path, unit_only, timeout, repo, tier) + 60
    try:
        proc = _gate_process(argv, outer, cancel)
    except subprocess.TimeoutExpired:
        return 126, "gate timed out: `rein gate` exceeded %gs overall" % outer
    except GateCancelled:
        return 126, "gate cancelled: the driver no longer needs it"
    # The JSON report alone when stdout is one: a warning on stderr must not break its parse.
    # Anything else keeps the whole capture, and `failure_detail` falls back to its tail.
    stdout = proc.stdout or ""
    try:
        json.loads(stdout)
        return proc.returncode, stdout
    except ValueError:
        return proc.returncode, stdout + (proc.stderr or "")


# Task types whose Verification is a person looking, never a command the driver runs. A
# `Type: verification` task's backticked Verification IS run: it is the criterion's own check.
UNRUN_VERIFICATION_TYPES = ("manual",)

# The rule for which Verification the driver runs lives in the core (verify.py); ship keeps the names.
REFUSED_IN_VERIFICATION = _verify.REFUSED_IN_VERIFICATION
verification_refusal = _verify.verification_refusal
task_verification_command = _verify.task_verification_command


call_with = _gate_run.call_with  # older gate runners take three arguments


def run_task_verification(command: str, path: str, timeout: float, env: dict = None, *,
                          execution: object = None, execution_slot: str = "verification", cancel=None,
                          execution_report: dict | None = None, result: dict | None = None) -> tuple:
    """Run Verification in its worktree using the gate's result and exit contract.
    `result` gets its structured outcome and the same evidence a gate slot reports.

    Exit 75 means admission expired before the command started.
    """
    res = _verify.run_one("verification", command, path, timeout=timeout, env=env or None,
                          execution=execution, execution_slot=execution_slot, cancel=cancel, fresh=True)
    if execution_report is not None:
        execution_report.update(res.execution)
    if result is not None:
        result.update(outcome=res.outcome, errorLines=_verify.failure_lines(res.output or ""),
                      outputHead=list(res.output_head or []), exitCode=res.exit_code,
                      **_triage.capture_evidence(res.output or ""))
    if res.execution.get("executionState") == "queue_timeout":
        return _execution.QUEUE_EXIT, res.error
    if res.outcome == _verify.OUTCOME_OK:
        if (_verify._looks_like_synthetic_target_noise("\n".join(res.output_head))
                or _verify.selected_no_tests(res.output)):
            if result is not None:
                result["outcome"] = "proves_nothing"
            return 1, "the verification selected no tests"
        return 0, ""
    if res.outcome == _verify.OUTCOME_NOT_INVOCABLE:
        return 126, res.error or "the command could not be invoked"
    lines = _verify.failure_lines(res.output or "") or list(res.output_head or [])
    if res.outcome == _verify.OUTCOME_TIMEOUT:
        lines = ["timed out after %gs" % timeout] + lines
    elif "pytest" in command and res.exit_code == 5:
        if result is not None:
            result["outcome"] = "proves_nothing"
        lines = ["pytest selected no tests (exit 5): this verification confirms nothing"] + lines
    return 1, "\n".join(lines)


def verification_kind(result: dict, text: str) -> str:
    """The failure_triage.check_kind of a red `run_task_verification` (its `result`, else its text)."""
    return _triage.check_kind("verification", result.get("outcome") or "failed", result.get("errorLines", [text]),
                              result.get("outputHead"), result.get("infraLines"), result.get("exitCode"),
                              result.get("setupTrouble") is True)


def recheck_alone(tests, path: str, timeout: float, env: dict = None, cancel=None) -> tuple:
    """Run each failing test alone with the project's `testOne`: `(0, "")` when every one passes,
    `(1, the ones that still fail)`, `(126, why)` when there is no testOne to run them with, or one
    gave no verdict (the environment) and none failed on the code."""
    resolved = _detect.resolve(path, facts=False)
    template = str(((resolved or {}).get("commands") or {}).get("testOne") or "")
    execution = _execution.settings(resolved)
    if "{target}" not in template:
        return 126, "no testOne command with {target} is configured"
    failed, kinds = [], []
    for test in tests:
        result: dict = {}
        code, text = call_with(run_task_verification, template.replace("{target}", shlex.quote(test)),
                               path, timeout, env, execution=execution, execution_slot="testOne", cancel=cancel,
                               result=result)
        if code in (126, _execution.QUEUE_EXIT):
            return code, text
        if code:
            failed.append("FAILED %s (run alone)\n%s" % (test, text[:1500]))
            kinds.append(verification_kind(result, text))
    if _triage.is_blocked("", kinds):
        return 126, "no verdict on the code (%s): %s" % (", ".join(kinds), "\n".join(failed))
    return (1, "\n".join(failed)) if failed else (0, "")


def gate_step_reuse(out: str, command: str, env_digest: str, tree_before: str, tree_after: str) -> tuple:
    """`((code, text) or None, why)`: the result of the gate step that ran exactly `command`, to stand
    in for the task's Verification instead of a second run of the same thing. Only a step that ran
    for real (no cache hit, no reused evidence) and completed (ok or failed), on the tree state the
    Verification would run on (unchanged across the gate, `tree_before == tree_after`), with the same
    gate environment (`envDigest` of the report). `why` names the step reused, or why the one that
    matched was not; `(None, "")` when no gate step ran that command."""
    try:
        data = json.loads(out or "")
        report = data["report"]
        results = report["results"]
    except (ValueError, KeyError, TypeError):
        return None, ""
    matches = [r for r in results.values() if isinstance(r, dict) and r.get("slot") in _gate.GATE_SLOTS
               and (r.get("executedCommand") or r.get("command") or "").strip() == command.strip()]
    if not matches:
        return None, ""
    step = matches[0]
    name = step.get("slot")
    if step.get("outcome") not in (_verify.OUTCOME_OK, _verify.OUTCOME_FAILED):
        return None, "gate step %s did not complete (%s)" % (name, step.get("outcome"))
    if step.get("cached") or step.get("reusedEvidence"):
        return None, "gate step %s was itself a reuse (%s); the acceptance Verification needs a run" % (
            name, "cache hit" if step.get("cached") else "evidence reused by the execution engine")
    if not report.get("envDigest"):
        return None, "the gate report does not bind its environment (no envDigest)"
    if report.get("envDigest") != env_digest:
        return None, "gate step %s ran with a different gate environment" % name
    if not tree_before or not tree_after:
        return None, "the worktree's tree state is unknown"
    if tree_before != tree_after:
        return None, "the worktree changed while the gate ran (gate step %s judged another state)" % name
    if step.get("outcome") == _verify.OUTCOME_OK:
        return (0, ""), "verification reused gate step %s (same command, tree state and env)" % name
    lines = step.get("errorLines") or step.get("outputHead") or ["exit %s" % step.get("exitCode")]
    return (1, "\n".join(str(x) for x in lines)), (
        "verification reused gate step %s (same command, tree state and env): it failed" % name)


def _verification_block(command: str, code: int, text: str) -> str:
    return "task verification [%s] exit=%s $ %s\n%s" % (
        "failed" if code == 1 else "could not run", code, command, text)


def run_deferred(commands, path: str, timeout: float, env: dict, gate_out: str, tree_before: str, *,
                 cancel=None, say: Callable = lambda text: None) -> dict:
    """The candidate-level commands the done tasks deferred, run once each, in order, on the worktree
    after its full gate passed. A command the gate just ran uncached on this very tree (gate_step_reuse)
    is not run again. Stops at the first that is not green.

    `{"code", "reason", "checks", "waiting", "ran", "reused"}`: `code` 0 when every command passed (or was
    reused), 1 red, 126 could not run (`waiting` when the execution queue did not admit it); `ran` is
    `["exit N $ command"]`, `reused` what stood in for a run."""
    done = {"code": 0, "reason": "", "checks": None, "waiting": False, "ran": [], "reused": []}
    resolved = _detect.resolve(path, facts=False)
    execution = _execution.settings(resolved)
    digest, seen = _gate_cache.env_digest(env), set()
    for command in commands:
        command = (command or "").strip()
        key = _vscope.normalize(command)
        if not key or key in seen:
            continue
        seen.add(key)
        reused, why = gate_step_reuse(gate_out, command, digest, tree_before,
                                      _gate_cache.tree_state(path) if tree_before else "")
        if reused is not None and reused[0] == 0:
            done["reused"].append("%s: %s" % (command, why))
            say("deferred verification not run again: %s" % why)
            continue
        governed, report, result = False, {}, {}
        try:
            slot = _execution.verification_slot(execution, resolved.get("commands") or {}, command)
            governed = bool(_execution.mode_for(execution, slot))
            code, text = call_with(run_task_verification, command, path, timeout, env=env, execution=execution,
                                   execution_slot=slot, cancel=cancel, execution_report=report, result=result)
        except ValueError as exc:
            governed, code, text = True, 126, "could not run: %s" % exc
        except OSError as exc:
            code, text = 126, "could not run: %s" % exc
        say("deferred verification exit %s $ %s" % (code, command))
        done["ran"].append("exit %s $ %s" % (code, command))
        if code == 0:
            continue
        block = _verification_block(command, code, text)
        if code == _execution.QUEUE_EXIT or (code == 126 and (governed or (cancel is not None and cancel.is_set()))):
            done["waiting"] = code == _execution.QUEUE_EXIT
            done.update(code=126, checks=["blocked"], reason=(
                _execution.queue_detail([dict(report, slot="verification")]) if done["waiting"]
                else block[:_FAILURE_CAP]))
        elif code == 126:
            done.update(code=126, checks=["blocked"], reason=block[:_FAILURE_CAP])
        else:
            done.update(code=1, checks=[verification_kind(result, text)], reason=block[:_FAILURE_CAP])
        break
    return done


def launch_config(root: str) -> sd.ShipConfig:
    """The ShipConfig a launch obeys. An unreadable flow.config.json is an error here: the
    restrictions it may hold are unknown. (`rein gate` reads its config without this check.)"""
    path = os.path.join(root, _detect.CONFIG_NAME)
    if os.path.lexists(path):
        try:
            with open(path, encoding="utf-8") as fh:
                raw = json.load(fh)
        except (OSError, ValueError) as exc:
            return sd.ShipConfig(models_errors=["%s cannot be read: %s" % (path, exc)])
        if not isinstance(raw, dict):
            return sd.ShipConfig(models_errors=["%s must be an object" % path])
        if raw.get("ship") is not None and not isinstance(raw["ship"], dict):
            return sd.ShipConfig(models_errors=["%s: ship must be an object" % path])
    return sd.ShipConfig.from_flow_config(_detect.resolve(root, facts=False))


# --- preflight -----------------------------------------------------------------

def _load_plan(root: str, change: str) -> dict:
    plan_cfg = _detect.resolve(root, facts=False).get("plan") or {}
    return _plan.read_plan(root, source=plan_cfg.get("source", ""), change=change,
                           configured=plan_cfg.get("path", ""))


def preflight(root: str, change: str, client: OrcaClient, env: dict,
              terminal_required: bool = True) -> tuple:
    """`(context, errors)`; any error means nothing may be started.

    `terminal_required=False` skips the ORCA_TERMINAL_HANDLE check, for `--detach`,
    which creates the Orca terminal the driver will run in.
    """
    root = os.path.abspath(root)
    errors: list = []
    default_repo = os.path.basename(root)
    ctx = {"root": root, "default_repo": default_repo, "repos": {}}
    if terminal_required and not env.get("ORCA_TERMINAL_HANDLE"):
        errors.append("ORCA_TERMINAL_HANDLE is not set: run `rein ship` from inside an Orca terminal")
    try:
        caps = (client.status().get("runtime") or {}).get("capabilities") or []
        if CONTRACT not in caps:
            errors.append("this Orca does not advertise %s (update Orca)" % CONTRACT)
    except OrcaError as exc:
        errors.append("cannot reach Orca: %s" % exc)
    try:
        ctx["repos"] = {r.get("displayName"): r for r in client.repo_list().get("repos") or []}
    except OrcaError as exc:
        errors.append("cannot list Orca repos: %s" % exc)

    plan = _load_plan(root, change)
    ctx["plan"] = plan
    if not plan.get("exists"):
        return ctx, errors + [plan.get("error") or "no plan found"]
    pending = [t for t in plan["tasks"] if not t["checked"]]
    try:
        with open(plan["path"], encoding="utf-8", errors="replace") as fh:
            text = fh.read()
        findings = _plan_check.mechanical_findings(text)
        # Each task's verification in its own repo: Orca knows where every registered repo lives.
        known = {n: str(r.get("path") or "") for n, r in ctx["repos"].items() if n}
        findings += _plan_check.unbacked_findings(text, root, repo_paths=known)
        decision = _plan_check.decide_plan_check(findings, [t["id"] for t in pending])
        if decision["decision"] == _plan_check.DECISION_STOP:
            errors += ["plan-check BLOCKING: %s" % f.get("text") for f in decision["blocking"]]
    except OSError as exc:
        errors.append("cannot read the plan: %s" % exc)
    for t in pending:
        if not t["verification"].strip() and not t["humanReview"]:
            errors.append("task %s has neither a runnable verification nor human review" % t["id"])
    if ctx["repos"]:
        for t in pending:
            name = t["repo"] or default_repo
            if name not in ctx["repos"]:
                errors.append("task %s: repo %r is not registered in Orca (registered: %s)"
                              % (t["id"], name, ", ".join(sorted(n for n in ctx["repos"] if n)) or "none"))
    prof = _roles.profile("reviewer", PLUGIN)  # the auditor's brief; workers get WORKER_PREAMBLE
    ctx["reviewer_profile"] = prof["text"]
    if not prof["ok"]:
        errors.append(prof["error"])
    ctx["cfg"] = launch_config(root)
    errors += ctx["cfg"].models_errors
    return ctx, errors


# --- dry run -------------------------------------------------------------------

class DryRunRunner:
    """An OrcaClient runner that answers with empty successes and records each argv."""

    def __init__(self, repo_names, record: Callable[[str], None]):
        self.repo_names, self.record, self.n = list(repo_names), record, 0

    def __call__(self, argv):
        self.record(" ".join(a if len(a) <= 100 else a.splitlines()[0][:80] + " ..." for a in argv))
        a = [x for x in argv[1:] if x != "--json"]
        self.n += 1
        result: dict = {}
        if a[:1] == ["status"]:
            result = {"runtime": {"capabilities": [CONTRACT]}}
        elif a[:2] == ["repo", "list"]:
            result = {"repos": [{"id": "repo-%s" % n, "displayName": n} for n in self.repo_names]}
        elif a[:1] == ["account"]:
            # Synthetic capacity belongs only to this non-executing dry-run runner.
            result = {"rateLimits": {"claude": {"status": "ok", "updatedAt": time.time() * 1000,
                       "session": {"usedPercent": 0}, "weekly": {"usedPercent": 0}}}}
        elif a[1:2] == ["run-create"]:
            result = {"run": {"id": "run_dry"}}
        elif a[1:2] == ["task-create"]:
            result = {"task": {"id": "task_dry_%d" % self.n}}
        elif a[1:2] == ["worker-start"]:
            wt = "wt_dry_%d::/dry/%d" % (self.n, self.n)
            if "--worktree" in a and a[a.index("--worktree") + 1].startswith("id:"):
                wt = a[a.index("--worktree") + 1][3:]
            result = {"dispatchId": "dry_d_%d" % self.n, "effects": [{"kind": "worktree", "id": wt}]}
        return 0, json.dumps({"ok": True, "result": result})


def dry_run_client(root: str, change: str, record: Callable[[str], None]) -> OrcaClient:
    plan = _load_plan(os.path.abspath(root), change)
    names = {t["repo"] or os.path.basename(os.path.abspath(root)) for t in plan.get("tasks") or []}
    return OrcaClient(executable="orca", runner=DryRunRunner(sorted(names), record))


_GONE = ("succeeded", "failed", "stopped", "cancelled", "canceled", "abandoned", "exited", "terminated")


def settled_outcome(show: dict):
    """`"succeeded"`/`"failed"` once `worker-show` proves the worker is no longer running, else None.

    Positive proof only: a worker that is merely not listed, or a stop that was
    merely accepted, is not settled.
    """
    show = show if isinstance(show, dict) else {}
    worker, dispatch = show.get("worker") or {}, show.get("dispatch") or {}
    state = worker.get("state")
    if (worker.get("stage") == "settled" or dispatch.get("status") == "completed"
            or state in _GONE or dispatch.get("status") in _GONE):
        return "succeeded" if state == "succeeded" else "failed"
    return None


def _episode_stamp(episode) -> str:
    """Identity of a review episode: its path plus mtime, so a rewrite in the same second differs."""
    if not episode:
        return ""
    try:
        return "%s@%d" % (episode["path"], os.stat(episode["path"]).st_mtime_ns)
    except (OSError, KeyError):
        return str(episode.get("path", ""))


# --- the driver ----------------------------------------------------------------

AUDIT_LISTS = ("audit", "auditRisky")  # the ship.models keys an audit retry reads again


class GatePool:
    """Gates on background threads, so a 10-minute suite never blocks the driver loop.

    The driver's thread is the only one that touches the ship state: a job gets its
    inputs captured beforehand and returns a verdict, which `results()` hands back to
    the driver to feed. One job per key at a time (a task's attempt, a repo); a
    cancelled job's verdict is dropped. The pool outlives a driver across an Orca
    restart, so a resumed run does not start a second gate on the same worktree."""

    def __init__(self):
        self._lock = threading.Lock()
        self._running: dict = {}   # key -> cancel Event
        self._next: dict = {}      # key -> the job that starts once its cancelled one has exited
        self._landed: list = []
        self._wake = threading.Event()

    def submit(self, key, job) -> bool:
        with self._lock:
            if key in self._running:
                if not self._running[key].is_set():
                    return False
                self._next[key] = job  # never two at once on one worktree, never a lost rerun
                return True
            self._start(key, job)
            return True

    def _start(self, key, job) -> None:
        """Run `job` on its own thread. The caller holds the lock."""
        cancel = threading.Event()
        self._running[key] = cancel

        def work():
            try:
                verdict = job(cancel)
            except Exception as exc:  # a crashed gate is a setup problem, never a hung driver
                verdict = _crashed(key, exc)
            with self._lock:
                self._running.pop(key, None)
                if not cancel.is_set():
                    self._landed.append((key, verdict))
                following = self._next.pop(key, None)
                if following is not None:
                    self._start(key, following)
                self._wake.set()
        threading.Thread(target=work, name="rein-gate-%s" % "-".join(map(str, key)), daemon=True).start()

    def results(self) -> list:
        with self._lock:
            out, self._landed = self._landed, []
            self._wake.clear()
            return out

    def running(self) -> list:
        with self._lock:
            return list(self._running)

    def busy(self) -> bool:
        with self._lock:
            return bool(self._running or self._landed)

    def wait(self, timeout: float) -> bool:
        """Block until a verdict lands (True) or `timeout` passes (False)."""
        with self._lock:
            if self._landed:
                return True
        return self._wake.wait(timeout) and bool(self._landed)

    def cancel(self, key) -> None:
        with self._lock:
            cancel = self._running.get(key)
            self._next.pop(key, None)
        if cancel is not None:
            cancel.set()

    def shutdown(self, timeout: float = 10.0) -> None:
        """Cancel every running gate and give the threads a moment to kill their processes."""
        for key in self.running():
            self.cancel(key)
        deadline = time.monotonic() + timeout
        while self.running() and time.monotonic() < deadline:
            time.sleep(0.05)


def _crashed(key, exc):
    why = "the gate crashed: %s: %s" % (type(exc).__name__, exc)
    if key[0] == "repo":
        return sd.RepoGateVerdict(key[1], 126, why)
    return sd.GateVerdict(key[1], 126, why, key[2] if len(key) > 2 else "")


def rein_version() -> str:
    try:
        with open(os.path.join(PLUGIN, ".claude-plugin", "plugin.json"), encoding="utf-8") as fh:
            return str(json.load(fh).get("version") or "")
    except (OSError, ValueError, AttributeError):
        return ""


def audit_words(basis: str) -> str:
    """ship_decide.audit_basis in words."""
    which, _, how = (basis or "").partition(":")
    return "%s audit, %s" % ({"risky": "high-risk", "reaudit": "follow-up"}.get(which, which or "unclassified"), {
        "preferred": "by the preferred reviewer", "alternative": "by an authorized alternative, not the preferred reviewer",
        "pending": "pending: no reviewer could run"}.get(how, "reviewer choice not recorded"))


def refusal(strict: bool, model: str) -> str:
    """Why a launch Orca made was refused."""
    if strict and not model:
        return "without saying which model, and ship.requireReportedModel is on"
    return "which is not the model asked for (ship.requireReportedModel)" if strict else \
        "which ship.models does not authorize"


class _Driver:
    def __init__(self, ctx, state, client, gate_runner, clock, spath, dry_run, pool=None):
        self.pool = pool
        self.ctx, self.state, self.client = ctx, state, client
        self.gate_runner, self.clock, self.spath, self.dry_run = gate_runner, clock, spath, dry_run
        self.root, self.cfg, self.plan = ctx["root"], ctx["cfg"], ctx["plan"]
        self.change = state.change  # run_ship refuses a state that belongs to another change
        self.finished = False
        self.changed_by_wt: dict = {}
        self.ignored: set = set()
        self.noted: set = set()
        # The host-wide cap on live agent workers (worker_leases.py); none in a dry run or at 0.
        self.host_max = _leases.host_cap(getattr(self.cfg, "host_max_workers", _leases.DEFAULT_CAP))
        self.leases = None if dry_run or self.host_max == 0 else _leases.Registry()
        self.audit_host_wait = False
        self.warn_audit_exclude()

    def warn_audit_exclude(self) -> None:
        """Say which `ship.auditExclude` entries name no provider: they exclude nothing."""
        ignored = getattr(self.cfg, "audit_exclude_ignored", None) or []
        if ignored:
            self.say("warning: ship.auditExclude ignores %s: not a provider id (known: %s)"
                     % (", ".join(ignored), ", ".join(sd.AUDIT_PROVIDERS)))

    def reload_audit_exclude(self) -> None:
        """Read `ship.auditExclude` from the plan root again: the owner may have changed it before
        answering `retry` to an audit gate. The rest of the configuration stays as the run started."""
        root = getattr(self, "root", "")
        if not root or not os.path.isdir(root):
            return
        fresh = launch_config(root)
        self.cfg.models_errors = list(fresh.models_errors)
        if not fresh.models_errors:  # who may audit, as the owner left it; implementers stay as started
            kept = {k: v for k, v in self.cfg.models.items() if k not in AUDIT_LISTS}
            self.cfg.models = {**kept, **{k: v for k, v in fresh.models.items() if k in AUDIT_LISTS}}
        changed = fresh.audit_exclude != self.cfg.audit_exclude
        self.cfg.audit_exclude = list(fresh.audit_exclude)
        self.cfg.audit_exclude_ignored = list(fresh.audit_exclude_ignored)
        if changed:
            self.say("ship.auditExclude is now %s" % (", ".join(self.cfg.audit_exclude) or "empty"))
        self.warn_audit_exclude()

    # -- plumbing
    def say(self, text):
        print("ship: %s" % text, flush=True)

    def ring(self, text):
        """`say` plus a terminal bell: Orca turns it into a notification for a background tab."""
        print("ship: %s%s" % (text, "" if self.dry_run else "\a"), flush=True)

    def save(self):
        if not self.dry_run:
            ss.save(self.state, self.spath)

    def limits(self):
        try:
            return quota.checked_limits({"result": self.client.account_list()})
        except OrcaError as exc:
            self.say("could not read rate limits (%s); treating usage as unknown" % exc)
            return quota.checked_limits({})

    def note_quota_before(self, limits):
        """Persist the run's first usable quota snapshot; deltas are measured from it, across resumes."""
        known = any(not window.get('_quota_unusable') and window.get(w) is not None
                    for window in limits.values() for w in quota.WINDOWS)
        if known and not self.state.quota_before:
            self.state.quota_before = {p: dict(w) for p, w in limits.items()}
            self.save()

    def recover_exhausted_findings(self, event):
        """A "fix" on an audit_exhausted gate opened by an older Rein: it stored no findings.
        Take them from the latest review episode, and the changed files from the worktrees."""
        gate = self.state.gates.get(event.gate_id) or {}
        if (gate.get("kind") != "audit_exhausted" or event.resolution != "fix"
                or self.state.phase != "auditing" or self.state.pending_findings):
            return
        findings = []
        if self.state.audit_root:
            found = _gate.check_review(self.state.audit_root, self.change).get("findings") or []
            findings = ["%s: %s" % (f["severity"], f["text"]) for f in found]
        self.state.pending_findings = findings
        if not self.state.pending_changed_files:
            changes = self.compute_changes()
            if isinstance(changes, sd.ChangesComputed):
                self.state.pending_changed_files = list(changes.changed_files)
            else:
                self.state.pending_changed_files = list(self.state.changed_files)
        self.save()

    # -- the host-wide worker cap
    def lease_key(self, task_id: str) -> str:
        return "%s/%s" % (self.change, task_id)

    def active_leases(self):
        """The registry, unless there is no cap or the owner chose to go on without it."""
        leases = getattr(self, "leases", None)
        if leases is None or getattr(self.state, "host_cap_off", False):
            return None
        return leases

    def registry_unusable(self, exc) -> str:
        """Ask the owner once whether the run goes on without the host cap; the status line meanwhile."""
        leases = getattr(self, "leases", None)
        where = getattr(leases, "directory", "?")
        why = "the host worker registry is unusable at %s (%s)" % (where, exc)
        if not any(g.get("kind") == "host_registry" for g in list(self.state.gates.values()) + self.state.pending_gates):
            self.state.pending_gates.append({
                "task_id": None, "kind": "host_registry", "message_id": "", "options": ["continue", "stop"],
                "question": "The worker registry is unusable at %s (%s): continue without the host cap "
                            "(ship.hostMaxWorkers is not enforced for this run), or stop (nothing new starts; "
                            "the run ends once running workers settle)?" % (where, exc)})
            self.save()
            if hasattr(self, "open_pending") and getattr(self, "client", None) is not None:
                self.open_pending()
        return why

    def host_slots(self) -> tuple:
        """`(free, note)` for the next Tick: host worker slots this run may still fill, and who holds
        them; `(None, "")` without a cap. A registry Rein cannot read vouches for no slot: the owner
        is asked whether to go on without the cap."""
        leases = self.active_leases()
        if leases is None:
            return None, ""
        if getattr(self.state, "paused", False):
            # Nothing new starts while paused (the owner's `stop` to a broken registry among others):
            # the registry is not read, so its question is not asked again on every tick.
            return 0, "the run is paused"
        try:
            live = leases.live()
        except _leases.LeaseError as exc:
            return 0, self.registry_unusable(exc)
        return max(self.host_max - len(live), 0), _leases.describe(live, self.host_max)

    def take_host_slot(self, key: str, repo: str, task: str) -> str:
        """"" when this run now holds a host worker slot for `key`, else why not (a status line)."""
        leases = self.active_leases()
        if leases is None:
            return ""
        try:
            ok, holders = leases.acquire(key, self.host_max, change=self.change, repo=repo, task=task,
                                         plan=getattr(self.state, "plan_path", ""))
        except _leases.LeaseError as exc:
            return self.registry_unusable(exc)
        return "" if ok else _leases.describe(holders, self.host_max)

    def sync_leases(self) -> None:
        """Hold a lease for exactly the live agents of this run: release the others' (finished,
        stopped, gating), and record any live one without a lease (adopted after a restart)."""
        leases = self.active_leases()
        if leases is None:
            return
        want = {self.lease_key(t.id): t for t in self.state.tasks.values() if sd.holds_live_agent(self.state, t)}
        if self.state.audit_dispatch or self.state.audit_starting:
            want[self.lease_key("audit")] = None
        try:
            mine = set(leases.mine())
            for key in mine - set(want):
                leases.release(key)
            for key in set(want) - mine:
                t = want[key]
                leases.register(key, change=self.change, repo=t.repo if t else "", task=t.id if t else "audit")
        except _leases.LeaseError as exc:
            self.note_once(("leases", str(exc)[:80]), "host worker registry: %s" % exc)

    def release_leases(self) -> None:
        leases = getattr(self, "leases", None)
        if leases is None:
            return
        try:
            for key in leases.mine():
                leases.release(key)
        except _leases.LeaseError:
            pass  # the driver is ending: its owner lock going away frees them anyway
        leases.close()

    def feed(self, event):
        if isinstance(event, sd.GateResolved):
            self.recover_exhausted_findings(event)
        if isinstance(event, sd.WorkerDone) and event.outcome != "succeeded" and not event.dialog:
            # A worker that failed on its agent's startup dialog would fail the same way again.
            event = sd.WorkerDone(event.dispatch_id, event.outcome, self.worker_dialog(event.dispatch_id))
        queue = [event]
        while queue:
            rounds, before, current = self.state.audit_rounds, self.state, queue.pop(0)
            self.state, actions = sd.decide(before, current, self.cfg)
            if self.state.audit_rounds > rounds and self.state.phase == "fixing":
                self.state.fix_round_base = {r: head_sha(p) for r, p in self.state.worktree_paths.items()}
            self.save()
            self.observe(before, current)
            for action in actions:
                follow = self.execute(action)
                if follow is not None:
                    queue.append(follow)
            self.open_pending()
        self.cancel_stale_gates()
        self.sync_leases()

    # -- actions
    def execute(self, a):
        if isinstance(a, sd.Dispatch):
            self.dispatch(a)
        elif isinstance(a, sd.RunGate):
            task = self.state.tasks[a.task_id]
            self.tidy_setup_tabs(task.repo, self.task_path(task))
            return self.submit_gate(("task", a.task_id, task.dispatch_id), self.task_gate_job(a))
        elif isinstance(a, sd.Land):
            return self.land(a)
        elif isinstance(a, sd.RunRepoGate):
            self.tidy_setup_tabs(a.repo)
            return self.submit_gate(("repo", a.repo), self.repo_gate_job(a))
        elif isinstance(a, sd.CloseTask):
            if not _plan.close_task(self.state.plan_path, a.task_id):
                self.say("could not tick %s in %s" % (a.task_id, self.state.plan_path))
        elif isinstance(a, sd.Release):
            self.release(a.dispatch_id)
        elif isinstance(a, sd.StopWorker):
            return self.stop_worker(a)
        elif isinstance(a, sd.AbandonWorker):
            try:
                self.client.worker_abandon(a.dispatch_id)
            except OrcaError as exc:  # the owner already confirmed it is gone
                self.say("%s: could not abandon worker %s: %s" % (a.task_id, a.dispatch_id, exc))
            else:
                self.say("%s: worker %s abandoned (owner confirmed it is gone)" % (a.task_id, a.dispatch_id))
        elif isinstance(a, sd.OpenGate):
            pass  # decide queued it in state.pending_gates; open_pending() creates it in Orca
        elif isinstance(a, sd.ResendBrief):
            self.resend_brief(a)
        elif isinstance(a, sd.Relay):
            try:
                self.client.reply(a.message_id, a.body)
            except OrcaError as exc:
                if exc.code == "dispatch_inactive":  # the asker is gone: nobody can read the answer
                    self.say("dropped the answer to %s: its worker is no longer active (dispatch_inactive)"
                             % a.message_id)
                else:
                    self.say("could not relay the answer: %s" % exc)
        elif isinstance(a, sd.ComputeChanges):
            return self.compute_changes()
        elif isinstance(a, sd.StartAudit):
            self.start_audit(a)
        elif isinstance(a, sd.Brake):
            self.say("braked: %s" % a.reason)
        elif isinstance(a, sd.Finish):
            self.finished = True
        elif isinstance(a, sd.Say):
            self.say(a.text)
        return None

    def resend_brief(self, a) -> None:
        """Type the task's brief into its worker's terminal again (Orca typed it at launch, into a
        startup dialog that swallowed it)."""
        task = self.state.tasks.get(a.task_id)
        if task is None:
            return
        try:
            handle = next((str(r.get("agentTerminalHandle") or "") for r in self.rows()
                           if str(r.get("dispatchId") or "") == a.dispatch_id), "")
            if not handle:
                self.say("%s: Orca lists no terminal for worker %s; resend the brief by hand" % (task.id, a.dispatch_id))
                return
            self.client.terminal_send(handle, build_task_spec(task, self.plan, self.env_lines(task.repo), self.task_allowed_config(task),
                                                              self.project_brief(task.repo)))
        except OrcaError as exc:
            self.say("%s: could not resend the brief to %s: %s" % (task.id, a.dispatch_id, exc))
            return
        self.say("%s: brief re-sent to %s (%s)" % (task.id, a.dispatch_id, handle))

    def probe_activity(self) -> None:
        """Look for a sign of work from each running worker that has shown none yet: its worktree
        changed since launch (a commit or an edit), or Orca says it is parked on a prompt only a
        person can answer. Fed to decide, which asks the owner about a worker that never started."""
        for tid in list(self.state.tasks):
            t = self.state.tasks.get(tid)  # fresh each time: a feed below replaces the state
            if t is None or t.status != "running" or not t.dispatch_id or t.active:
                continue
            path = self.task_path(t)
            active = False
            if path and os.path.isdir(path):
                head = head_sha(path)
                if not t.launch_head and head:
                    t.launch_head = head  # first look: this is the baseline
                    if not t.gate_base:
                        t.gate_base = head
                    if not getattr(t, "lane", ""):
                        self._record_change_base(t.repo, head)
                    self.save()
                active = bool(head and head != t.launch_head) or _worktree_dirty(path)
            waiting, dialog = "", ""
            if not active:
                try:
                    show = self.client.worker_show(t.dispatch_id)
                except OrcaError:
                    show = {}
                found = ((show or {}).get("observation") or {}).get("agentWait")
                if found:
                    waiting = found if isinstance(found, str) else json.dumps(found, sort_keys=True)[:300]
                # Orca may not flag it: the worker's own screen says which dialog holds it.
                handle = str(((show or {}).get("worker") or {}).get("agentTerminalHandle") or "")
                dialog = _dialog.read(self.client, handle, path)
            if active or waiting or dialog:
                self.feed(sd.WorkerActivity(t.dispatch_id, active, waiting, dialog))

    def task_allowed_config(self, task) -> list:
        """The gate-config files `task` is authorized to change, named in its brief."""
        return gate_config_allowed(getattr(self, "plan", None) or {}, self.state, task,
                                   (getattr(self, "ctx", None) or {}).get("default_repo", ""))

    def root_protected(self) -> list:
        """The `gate.protected` globs the plan root declares for every repo of the change."""
        root = getattr(self, "root", "")
        if not root or not os.path.isdir(root):
            return []
        try:
            return _guard.declared_protected(_detect.resolve(root, facts=False))
        except Exception:  # noqa: BLE001 -- an unreadable root config protects nothing extra; the repo's own still applies
            return []

    def audit_guard_snapshot(self, repo: str) -> dict:
        """Before the auditor starts: the protected config of every worktree of the change, and the
        other checkouts as the task workers saw them. `audit_guard_verdict` compares against it when the
        verdict is read. A retained baseline (an audit the guard flagged) is kept, never re-taken."""
        if getattr(self, "dry_run", False):
            return {}
        if self.state.audit_guard_held:
            return copy.deepcopy(self.state.audit_guard_held)
        inherited = self.root_protected()
        config, bases = {}, {}
        for r, path in self.state.worktree_paths.items():
            if not path or not os.path.isdir(path):
                continue
            base, why = self.base_resolution(r)
            if not base:
                return {"error": "guard could not run: no integration base for %s: %s" % (r, why)}
            try:
                config[path] = _guard.config_snapshot(path, base, _detect.resolve(path, facts=False), inherited)
            except Exception as exc:  # noqa: BLE001 -- a look it cannot take is a guard that could not run, never "clean"
                return {"error": "guard could not run: %s: %s" % (type(exc).__name__, exc)}
            bases[path] = base
        outside = self.outside_snapshot(repo)
        # The other worktrees of this very run (not the auditor's own): their ordinary files are watched
        # like any checkout, with the root's `gate.outsideIgnore` and their own.
        mine = os.path.realpath(self.state.worktree_paths.get(repo, "") or "/nonexistent")
        others = [p for p in self.state.worktree_paths.values()
                  if p and os.path.exists(os.path.join(p, ".git")) and os.path.realpath(p) != mine]
        # Each with the ignores its task froze at launch (its repo's and the root's then), never the config
        # now in that worktree, which the worker may have edited. One never launched has only the root's.
        root = getattr(self, "root", "")
        globs = _guard.outside_ignore_globs(_detect.resolve(root, facts=False)) if root and os.path.isdir(root) else []
        by_path = {os.path.realpath(p): r for r, p in self.state.worktree_paths.items() if p}
        frozen = {}
        for real, owner in by_path.items():
            launched = [g for t in self.state.tasks.values() if t.repo == owner for g in (t.own_ignore or [])]
            frozen[real] = list(dict.fromkeys(launched)) if launched else list(globs)
        outside.update(_guard.outside_snapshot(others, globs, ignore_for=frozen))
        return {"config": config, "bases": bases, "outside": outside}

    def audit_guard_verdict(self) -> list:
        """What the auditor did that the guard forbids since `audit_guard_snapshot`, one line each; []
        when nothing. Unresolved activity outside counts: it could hide the auditor's write."""
        before = self.state.audit_guard_before
        if not before:
            return []
        if before.get("error"):
            return [before["error"]]
        problems, doubts, held, named = [], [], [], []
        for path, snap in (before.get("config") or {}).items():
            found, broken = _guard.run_guard(_guard.config_drift, snap, path, before["bases"][path])
            problems += found + ([broken] if broken else [])
        root = getattr(self, "root", "")
        agreed = _guard.load_accepts(root) if root else {}
        plan_file = getattr(self.state, "plan_path", "")
        outside, broken2 = _guard.run_guard(_guard.outside_changes, before.get("outside") or {},
                                            ignore=[plan_file] if plan_file else [], warnings=doubts,
                                            unresolved=held, accept=agreed, accepted=named,
                                            ticked=self.sibling_plans())
        problems += outside + ([broken2] if broken2 else []) + ["unresolved: %s" % h for h in held]
        for doubt in doubts:
            self.say("audit guard warning: %s" % doubt[:300])
        for n in named:
            self.say("audit guard: accepted by the owner, by name: %s %s" % (n["kind"], n["id"]))
        return problems

    def sibling_plans(self) -> dict:
        """`{plan_path: task ids done}` of the other ship runs under this plan root: a change of their plan
        that only ticks tasks they have done is theirs, never this run's worker's (guard.outside_changes
        `ticked`)."""
        root = getattr(self, "root", "")
        if not root:
            return {}
        folder = os.path.dirname(ss.state_path(root, self.change))
        mine = os.path.realpath(getattr(self.state, "plan_path", "") or "/nonexistent")
        plans = {}
        try:
            names = sorted(n for n in os.listdir(folder) if n.endswith(".json"))
        except OSError:
            return {}
        for name in names:
            if name == os.path.basename(ss.state_path(root, self.change)):
                continue
            try:
                with open(os.path.join(folder, name), encoding="utf-8") as fh:
                    data = json.load(fh)
                plan, tasks = data.get("plan_path"), data.get("tasks")
            except (OSError, ValueError, AttributeError):
                continue
            if not (isinstance(plan, str) and plan) or os.path.realpath(plan) == mine:
                continue
            tasks = tasks.values() if isinstance(tasks, dict) else (tasks if isinstance(tasks, list) else [])
            plans[plan] = sorted(str(t.get("id")) for t in tasks
                                 if isinstance(t, dict) and t.get("id") and t.get("status") == "done")
        return plans

    def outside_snapshot(self, repo: str) -> dict:
        """The checkouts of this plan's other repos, as the worker for `repo` is launched (guard.py):
        the repos its tasks name, the plan root's repo, and the siblings `gate.outsideWatch` declares
        (guard.watched_checkouts). Every other checkout Orca knows is some other session's; the
        worktree the worker uses is not one of them. The plan root's `gate.outsideIgnore` applies to
        each (their own is read from them)."""
        if getattr(self, "dry_run", False):
            return {}
        mine = os.path.realpath(self.state.worktree_paths.get(repo, "") or "/nonexistent")
        ctx = getattr(self, "ctx", None) or {}
        root = getattr(self, "root", "")
        resolved = _detect.resolve(root, facts=False) if root and os.path.isdir(root) else {}
        repos = ctx.get("repos") or {}
        names = {t.get("repo") or ctx.get("default_repo", "")
                 for t in ((getattr(self, "plan", None) or ctx.get("plan") or {}).get("tasks") or [])}
        names.add(ctx.get("default_repo", ""))
        top = _guard.git_toplevel(root) if root else ""
        if top:  # the plan's root by the checkout git says it is in, whatever its folder is called
            names.add(top)
        # `gate.outsideWatch` is read from the plan root and from the checkout of every repo a task names
        task_repos = [str((repos.get(n) or {}).get("path") or "") for n in names]
        paths = _guard.watched_checkouts(repos, sorted(n for n in names if n),
                                         ([root] if root else []) + [p for p in task_repos if p])
        globs = _guard.outside_ignore_globs(resolved) if resolved else []
        return _guard.outside_snapshot([p for p in paths if p and os.path.realpath(p) != mine], globs,
                                       ignore_for=self.frozen_ignores())

    def launch_ignores(self, repo: str) -> list:
        """`gate.outsideIgnore` of `repo`'s own checkout plus the plan root's, now (a worker is launching)."""
        root = getattr(self, "root", "")
        checkout = str(((getattr(self, "ctx", None) or {}).get("repos") or {}).get(repo, {}).get("path") or "")
        own = _guard._repo_outside_ignore(checkout) if checkout and os.path.isdir(checkout) else []
        top = _guard.outside_ignore_globs(_detect.resolve(root, facts=False)) if root and os.path.isdir(root) else []
        return list(dict.fromkeys(own + top))

    def frozen_ignores(self) -> dict:
        """`{checkout: globs}` as the tasks' own launch snapshots froze them: a later snapshot (the
        auditor's) must not re-read configs the workers could have edited, nor mix one repo's ignores
        into another's."""
        frozen = {}
        for task in self.state.tasks.values():
            for real, snap in (getattr(task, "outside_before", None) or {}).items():
                if isinstance(snap, dict) and not snap.get("error"):
                    frozen.setdefault(real, list(snap.get("ignore") or []))
        return frozen

    def task_path(self, task) -> str:
        """The worktree `task` works in: its lane's (ship.lanesPerRepo > 1), else its repo's trunk."""
        lane = getattr(task, "lane", "")
        if lane:
            return str((((getattr(self.state, "lanes", None) or {}).get(task.repo) or {}).get(lane) or {})
                       .get("path") or "")
        return (getattr(self.state, "worktree_paths", None) or {}).get(task.repo, "")

    def tidy_setup_tabs(self, repo: str, path: str = "") -> None:
        """Close the idle "Setup" tab Orca's setup run left in `repo`'s worktree (or `path`).

        A gate starting means the worktree's setup is over. Once per worktree per driver process;
        never in a dry run, and an Orca error is only reported."""
        path = path or (getattr(self.state, "worktree_paths", None) or {}).get(repo, "")
        tidied = self.__dict__.setdefault("tidied_worktrees", set())
        if getattr(self, "dry_run", False) or not path or path in tidied:
            return
        tidied.add(path)
        for handle in oc.close_idle_setup_tabs(self.client, path, say=self.say):
            self.say("closed the idle Setup tab %s of %s" % (handle, repo))

    def release(self, dispatch_id):
        try:
            self.client.worker_release(dispatch_id)
        except OrcaError as exc:
            self.say("could not release %s: %s" % (dispatch_id, exc))

    def orca_deps(self, task):
        """The CURRENT Orca task ids of this task's dependencies (a retried dependency has a new one)."""
        return [self.state.tasks[d].orca_task_id for d in task.deps
                if d in self.state.tasks and self.state.tasks[d].orca_task_id]

    def worktree_env(self, repo: str, path: str) -> dict:
        """The worktree's expanded `gate.env` (the plan root's declaration, the repo's on top)."""
        if not path:
            return {}
        return _gate_env.for_worktree(path, repo=repo, env_root=getattr(self, "root", ""))

    def env_lines(self, repo: str) -> list:
        """What the worker's brief exports: the literal values once the worktree exists, else a
        `rein env` the worker evaluates in its new worktree; [] when nothing is declared."""
        path = self.state.worktree_paths.get(repo, "")
        if path and getattr(getattr(self, "cfg", None), "lanes_per_repo", 1) <= 1 \
                and not (getattr(self.state, "lanes", None) or {}).get(repo):
            return _gate_env.export_lines(self.worktree_env(repo, path))
        # With lanes the brief may run in any worktree of the repo: each must use its own values
        # (its own test database), so the worker evaluates them where it runs.
        repo_path = str((self.ctx.get("repos", {}).get(repo) or {}).get("path") or "")
        declared = _gate_env.for_worktree(repo_path or self.root, repo=repo, env_root=self.root)
        if not declared:
            return []
        return ['eval "$(python3 %s env --repo %s --env-root %s)"'
                % (shlex.quote(BIN), shlex.quote(repo), shlex.quote(self.root))]

    def project_facts(self, repo: str) -> dict:
        """What the project declares for `repo`, read once per run from its main checkout (the config
        and rule files are committed, so a worker's worktree has the same) and without the environment
        lines, which change when the worktree exists (`project_brief_for` adds them)."""
        cache = self.__dict__.setdefault("_project_facts", {})
        if repo not in cache:
            info = (getattr(self, "ctx", None) or {}).get("repos", {}).get(repo) or {}
            path = str(info.get("path") or getattr(self, "root", "") or "")
            ref = str(info.get("worktreeBaseRef") or "")
            try:
                cache[repo] = _brief.gather(path, ref, (), ref, "the repo's worktreeBaseRef in Orca") if path else {}
            except Exception as exc:  # noqa: BLE001 -- a brief is a help: a failure to build one never stops a dispatch
                self.say("could not read the project facts of %s: %s" % (repo or "(plan root)", exc))
                cache[repo] = {}
        return cache[repo]

    def project_brief_for(self, repo: str) -> dict:
        return dict(self.project_facts(repo), env=list(self.env_lines(repo) or ()))

    def project_brief(self, repo: str) -> list:
        """The standing project brief every dispatch of `repo` carries; [] when it declares nothing."""
        facts = self.project_brief_for(repo)
        self.warn_local_rules(repo, facts)
        return _brief.render(facts)

    def warn_local_rules(self, repo: str, facts: dict) -> None:
        """Say once per repo, in the dispatch log, which rule files exist only in the owner's checkout
        (untracked or ignored): a worker's worktree is a checkout of the base ref and does not have them."""
        said = self.__dict__.setdefault("_local_rules_said", set())
        local = [r["path"] for r in facts.get("rules") or [] if r.get("reaches") is False]
        if local and repo not in said:
            said.add(repo)
            self.say("%s: rule files that exist only in the main checkout, not committed at the base ref, "
                     "will NOT reach workers: %s" % (repo or "(plan root)", ", ".join(local[:10])))

    def create_task(self, task):
        if sd._is_synthetic(task) and not task.verification:
            path = self.state.worktree_paths.get(task.repo, "")
            resolved = _detect.resolve(path, facts=False) if path and os.path.isdir(path) else {}
            task.verification = fix_verification(task, self.plan, self.state, path, resolved,
                                                 (getattr(self, "ctx", None) or {}).get("default_repo", ""))
        spec = build_task_spec(task, self.plan, self.env_lines(task.repo), self.task_allowed_config(task),
                               self.project_brief(task.repo))
        entry = next((t for t in self.plan.get("tasks") or [] if t["id"] == task.id), {})
        deps = self.orca_deps(task)
        task.orca_task_id = oc.task_id_of(self.client.task_create(
            spec, ("%s %s" % (task.id, entry.get("title") or "")).strip(), deps))
        task.orca_deps = deps
        self.save()

    @staticmethod
    def _row_worktree(row: dict) -> str:
        return str((row.get("resource") or {}).get("worktreeId")
                   or ((row.get("projection") or {}).get("workspace") or {}).get("id") or "")

    def _started_row(self, orca_task_id: str, rows=None):
        """The worker-list row Orca made for `orca_task_id`, or None. Raises OrcaError when Orca cannot say."""
        rows = self.rows() if rows is None else rows
        return next((r for r in rows if str(r.get("taskId") or "") == orca_task_id and r.get("dispatchId")), None)

    def _failed_start(self, task, rows):
        """The worker-list row of the start just attempted for `task` when Orca already reports it
        failed (it aborted the launch), else None."""
        if not task.starting:
            return None
        row = self._started_row(task.starting, rows)
        return row if row is not None and self.settled_row(row) == "failed" else None

    def _record_change_base(self, repo: str, head: str) -> None:
        """Keep where the change starts in `repo`: the worktree HEAD at the run's first launch there.
        Set once; the caller saves."""
        bases = getattr(self.state, "change_bases", None)
        if bases is not None and repo and head and repo not in bases:
            bases[repo] = head

    def _record_lane(self, task, wt: str) -> None:
        """Keep the worktree a lane task runs in, and that this task was the last to use it."""
        lanes = self.state.lanes.setdefault(task.repo, {})
        rec = dict(lanes.get(task.lane) or {})
        if wt:
            rec.update(id=wt, path=oc.worktree_path_of(wt))
        if rec.get("id"):
            rec["task"] = task.id
            lanes[task.lane] = rec

    def _record_worktree(self, repo: str, wt: str) -> None:
        if wt and repo not in self.state.worktrees:
            self.state.worktrees[repo] = wt
            self.state.worktree_paths[repo] = oc.worktree_path_of(wt)

    def worker_dialog(self, dispatch_id: str) -> str:
        """The startup dialog a worker's terminal shows, in the owner's words; "" when none."""
        task = sd._holder(self.state, dispatch_id)
        if task is None or getattr(self, "dry_run", False):
            return ""
        try:
            handle = next((str(r.get("agentTerminalHandle") or "") for r in self.rows()
                           if str(r.get("dispatchId") or "") == dispatch_id), "")
        except OrcaError:
            return ""
        return _dialog.read(self.client, handle, self.task_path(task))

    def adopt_started(self, task, rows=None, keep: bool = False) -> bool:
        """A worker-start whose answer was lost (a kill, a dropped connection): if Orca did start
        the worker, supervise it rather than starting a second one in a second worktree.

        True when adopted. When Orca lists no such worker the intent is cleared -- unless `keep`:
        right after the error Orca may not list it YET, so only a later look may give up on it.
        When Orca cannot be asked (OrcaError) it stays, for the next dispatch or resume."""
        if not task.starting:
            return False
        row = self._started_row(task.starting, rows)
        if row is None:
            if not keep:
                task.starting = ""
                self.save()
            return False
        provider = str(((row.get("projection") or {}).get("provider") or {}).get("id") or "")
        agent, model = self.launched_as(row, provider)
        # Judged before anything is saved, and `starting` is cleared in that same save: a kill at
        # any point leaves either the start still to be judged or the judged worker.
        task.starting, task.dispatch_id, task.status = "", str(row["dispatchId"]), "running"
        if getattr(task, "lane", ""):
            self._record_lane(task, self._row_worktree(row))
        else:
            self._record_worktree(task.repo, self._row_worktree(row))
        if agent:  # what runs, not what a later request asked for
            task.agent, task.model = agent, model  # "" when Orca does not say which model
        elif task.requested:
            asked, _, wanted = task.requested.partition("/")  # this start's, not a later choice's
            task.agent, task.model = asked, model or wanted
        if task.agent and task.agent not in self.state.launched_agents:
            self.state.launched_agents.append(task.agent)
        refused = self.mark_refused(task, agent, model)
        self.note_launch(task, agent, model)
        self.save()
        self.say("%s: adopted worker %s, started before the driver could record it" % (task.id, task.dispatch_id))
        if refused:
            self.stop_refused(task)
        return True

    def launched_as(self, row, provider="") -> tuple:
        """What Orca says the worker in this worker-list row runs: `(agent, model)`, "" when it does not say."""
        try:
            worker = self.client.worker_show(str(row["dispatchId"])).get("worker") or {}
            launch = oc.effective_launch_of(worker.get("startOptions") or {})
        except OrcaError as exc:
            if is_transient(exc):
                raise  # nothing was saved: the next look judges it
            launch = {}
        except AttributeError:
            launch = {}
        return str(launch.get("agent") or provider or ""), str(launch.get("model") or "")

    def mark_refused(self, task, agent, model) -> bool:
        """Mark (the caller saves) a worker Orca launched outside the list its launch was chosen
        from: its result is never taken. The owner's answer to the `timeout` gate stops it with
        proof, or fences it, before any other worker starts."""
        task.strict, task.allowed = self.restriction(task.strict, task.allowed, task.requested)
        if quota.authorized(task.allowed, agent, model, task.strict):
            return False
        task.refused, task.status = "%s/%s" % (agent or "an unknown agent", model or "?"), "gated"
        self.state.pending_gates.append({
            "task_id": task.id, "kind": "timeout", "message_id": "", "options": ["retry", "skip"],
            "question": "Orca launched %s for task %s, %s. Rein asked it to "
                        "stop and will not take its result. Check what it left in the worktree, then retry (a "
                        "fresh worker, once this one is confirmed stopped) or skip." % (
                            task.refused, task.id, refusal(task.strict, model))})
        return True

    def restriction(self, strict: bool, allowed: list, requested: str) -> tuple:
        """`(strict, allowed)` a launch is judged by: ship.requireReportedModel as it was saved with the
        launch or as it is now, and then at least the model asked for (none known: nothing passes)."""
        strict = strict or bool(getattr(getattr(self, "cfg", None), "require_reported_model", False))
        return strict, allowed or ([list(requested.partition("/")[::2])] if strict else [])

    def note_launch(self, task, agent, model) -> None:
        """Record how far Orca's answer confirms what this launch asked for (the caller saves)."""
        task.identity = "refused" if task.refused else quota.identity(task.requested, agent, model)
        self.record([_events.launched("implement", task.id, task.requested, "%s/%s" % (agent, model) if agent else "",
                                      task.identity, task.escalated, task.dispatches)])

    def record(self, events) -> None:
        if not getattr(self, "dry_run", False):
            _events.append(self.state.run_id, time.time(), events)

    def observe(self, before, event) -> None:
        try:
            self.record(_events.of(before, event, self.state, self.clock()))
        except Exception as exc:  # an observer never stops the run it watches
            self.say("could not record the event: %s" % exc)

    def stop_refused(self, task) -> None:
        try:
            self.client.worker_stop(task.dispatch_id)
        except OrcaError as exc:
            self.say("could not stop %s: %s" % (task.dispatch_id, exc))
        self.open_pending()

    def _setup_gate(self, task, question, dialog=False, quiet=False):
        task.dispatch_id = ""
        task.status = "gated"
        entry = {"task_id": task.id, "kind": "setup", "message_id": "", "options": ["retry", "skip"],
                 "question": question}
        if dialog:  # a start Orca aborted on an agent dialog: Rein probes with fresh starts meanwhile
            entry["dialog"] = True
        if quiet:  # the same question as the last probe's: no bell for it
            entry["quiet"] = True
        self.state.pending_gates.append(entry)
        self.save()
        self.open_pending()

    def _open_owner_terminal(self, task, path):
        """A terminal of the owner's with the task's agent in its worktree, once per task: the one
        place a startup dialog Orca aborted a launch on can be answered (Orca closes the terminals
        it launched itself). Rein types nothing into it. Returns why it could not, else ""."""
        if task.unblock_terminal or not task.agent or not path or getattr(self, "dry_run", False):
            return ""
        try:
            res = self.client.terminal_create("path:%s" % path, "rein: trust %s in %s" % (task.agent, task.repo),
                                              task.agent)
            task.unblock_terminal = oc.terminal_handle_of(res) or "(opened)"
        except OrcaError as exc:
            self.say("%s: could not open a terminal for the owner: %s" % (task.id, exc))
            return str(exc)[:200]
        return ""

    def probe_blocked_starts(self):
        """Ask for a fresh start of every task Orca aborted on an agent dialog once its probe is due:
        the owner answering the dialog is seen as the next launch no longer being aborted. The gate is
        resolved `retry` as the coordinator; the start that follows either runs or opens the next
        (quiet) gate. Nothing about the agent's trust is read or changed."""
        now = None
        for gid, gate in list(self.state.gates.items()):
            due = gate.get("probe_at")
            if not gate.get("dialog") or due is None:
                continue
            now = self.clock() if now is None else now
            if now < due:
                continue
            gate["probe_at"] = None
            gate["auto"] = True  # Rein's own retry: not a decision of the owner's
            self.save()
            try:
                self.client.gate_resolve(gid, "retry")
            except OrcaError as exc:
                gate["probe_at"] = now + 30
                gate.pop("auto", None)
                self.say("could not probe the blocked start of %s, will retry: %s" % (gate.get("task_id"), exc))

    TAIL_CHARS = 500

    def terminal_tail(self, handle: str) -> str:
        """The end of what an (exited) terminal showed, as one line for an owner question; "" when
        there is no handle or Orca cannot say. Shown to the owner only, never acted on."""
        if not handle or getattr(self, "dry_run", False):
            return ""
        try:
            res = self.client.terminal_show(handle)
        except Exception:  # OrcaError, or an Orca without `terminal show`: nothing is known
            return ""
        term = (res.get("terminal") or {}) if isinstance(res, dict) else {}
        preview = term.get("preview") if isinstance(term, dict) else ""
        text = " | ".join(line.strip() for line in _triage.clean(preview or "").splitlines() if line.strip())
        return text[-self.TAIL_CHARS:]

    def apply_launch_profile(self, task, a, fresh: bool, path: str = "") -> None:
        """`ship.launchProfile: lean`: put the lean settings in the worktree a Claude implementer is
        about to start in. Orca creates a fresh worktree in the same call that launches the agent,
        so the first worker of a repo starts on the default profile. A profile that cannot be put
        in place is said once and never stops the run."""
        if self.cfg.launch_profile != "lean" or a.agent != "claude" or getattr(self, "dry_run", False):
            return
        if fresh:
            self.note_once(("profile-fresh", a.repo), "%s: the lean launch profile starts with the next "
                           "worker in %s (Orca creates its worktree at launch)" % (task.id, a.repo))
            return
        path = path or self.state.worktree_paths.get(a.repo, "")
        if not path or not os.path.isdir(path):
            return
        try:
            rec = _profile.prepare(path, self.state.launch_profiles.get(path))
            if rec != self.state.launch_profiles.get(path):
                self.state.launch_profiles[path] = rec
                self.save()  # before the write: a crash in between still knows the owner's file
            _profile.write(path, rec)
        except (_profile.ProfileError, OSError) as exc:
            self.note_once(("profile", path), "%s: launch profile not applied, the worker starts on the "
                           "default one: %s" % (task.id, exc))

    def restore_launch_profiles(self) -> None:
        """Put back every settings file the lean profile replaced: before the auditor starts (it runs
        on the default profile) and when the run stops. A later implementer applies it again."""
        for path, rec in list(self.state.launch_profiles.items()):
            try:
                why = _profile.restore(path, rec) if os.path.isdir(path) else ""
            except OSError as exc:
                why = str(exc)
            if why:
                self.say("launch profile: %s" % why)
            del self.state.launch_profiles[path]
            self.save()

    def note_once(self, key: tuple, text: str) -> None:
        if key not in self.noted:
            self.noted.add(key)
            self.say(text)

    def lane_target(self, task, a) -> tuple:
        """`(worktree selector, base commit, fresh)` for a lane dispatch (ship.lanesPerRepo > 1).

        A task continuing its own earlier attempt keeps its lane as it is. Otherwise the lane starts at
        the trunk's exact HEAD: an existing clean lane is reset to it (its unmerged commits kept under a
        ref first), one whose dependency manifests changed is recreated, and one holding uncommitted files
        is retired (left on disk, untouched, reported at the end). Raises LaneError when there is no
        trunk to start from."""
        trunk = self.state.worktree_paths.get(a.repo, "")
        if getattr(self, "dry_run", False):
            return ("id:%s" % self.state.lanes[a.repo][a.lane]["id"]
                    if (self.state.lanes.get(a.repo) or {}).get(a.lane) else "new-top-level"), "", True
        if not trunk or not os.path.isdir(trunk):
            raise _lanes.LaneError("the %s trunk worktree does not exist yet" % a.repo)
        trunk_head = _lanes.head(trunk)
        lanes = self.state.lanes.setdefault(a.repo, {})
        rec = lanes.get(a.lane) or {}
        path = rec.get("path", "")
        if rec and rec.get("task") == task.id and task.lane_base and path and os.path.isdir(path) \
                and _lanes.ancestor(path, task.lane_base, _lanes.head(path)):
            return "id:%s" % rec["id"], task.lane_base, False  # its own earlier attempt: continue there
        if rec:
            action, why = _lanes.reuse_plan(path, trunk_head)
            if action == "reset":
                kept = _lanes.reset(path, self.change, a.lane, trunk_head)
                if kept:
                    self.say("%s lane %s: its unmerged commits are kept at %s" % (a.repo, a.lane, kept))
                return "id:%s" % rec["id"], trunk_head, False
            self.retire_lane(a.repo, a.lane, why, remove=action == "recreate")
        return "new-top-level", trunk_head, True

    def lane_worktree_name(self, repo: str, lane: str, base: str) -> str:
        """The Orca name of a new lane worktree: `<change>-<lane>`, plus its start commit when a retired
        worktree of that lane is still on disk under the plain name."""
        name = "%s-%s" % (self.change, lane)
        if any(r.get("repo") == repo and r.get("lane") == lane for r in getattr(self.state, "retired_lanes", ())):
            name += "-%s" % (base[:7] or "x")
        return name

    def retire_lane(self, repo: str, lane: str, why: str, remove: bool) -> None:
        """Stop using a lane worktree. `remove`: ask Orca to delete it (never forced: a dirty one stays)."""
        rec = (self.state.lanes.get(repo) or {}).pop(lane, None) or {}
        path = rec.get("path", "")
        if remove and rec.get("id"):
            try:
                self.client.worktree_rm("id:%s" % rec["id"])
                self.say("%s lane %s removed: %s" % (repo, lane, why))
                self.save()
                return
            except OrcaError as exc:
                why = "%s; Orca did not remove it (%s)" % (why, exc)
        self.state.retired_lanes.append({"repo": repo, "lane": lane, "path": path, "why": why[:300]})
        self.say("%s lane %s retired, left as it is at %s: %s" % (repo, lane, path or "?", why))
        self.save()

    def dispatch(self, a):
        task = self.state.tasks[a.task_id]
        if task.starting:  # an earlier start's answer was lost: never start a second worker blind
            try:
                if self.adopt_started(task):
                    return
            except OrcaError as exc:
                if is_transient(exc):
                    raise  # Orca is restarting: `starting` stays, and the resume looks again
                self._setup_gate(task, "Rein cannot tell whether Orca started the earlier worker for %s (%s). "
                                       "Check Orca, then retry or skip." % (task.id, exc))
                return
        busy = self.take_host_slot(self.lease_key(task.id), a.repo, task.id)
        if busy:
            # Another run took the last host slot since the Tick looked: back to pending, nothing spent.
            task.status, task.started_at, task.launched_at = "pending", 0.0, 0.0
            self.state.host_wait = "%s waiting for a host worker slot (%s)" % (task.id, busy)
            self.save()
            self.say(self.state.host_wait)
            return
        lane = getattr(a, "lane", "")
        worktree, lane_base, fresh = a.worktree, "", a.worktree == "new-top-level"
        base_moved = False
        if lane:
            # Resolved before an Orca task is created: a lane that cannot be prepared spends nothing.
            try:
                worktree, lane_base, fresh = self.lane_target(task, a)
                self.__dict__.setdefault("lane_failures", {}).pop(task.id, None)
            except (_lanes.LaneError, OSError) as exc:
                counts = self.__dict__.setdefault("lane_failures", {})  # this process only: a restart starts over
                failures = counts[task.id] = counts.get(task.id, 0) + 1
                task.status, task.started_at, task.launched_at = "pending", 0.0, 0.0
                # Whatever it starts next starts fresh: its lane's commits stay kept under their ref.
                task.lane, task.trunk_attempt, task.lane_base, task.gate_base = "", False, "", ""
                if failures >= LANE_FAILURES:
                    task.serial = True  # it runs alone on the trunk instead
                    counts.pop(task.id, None)
                    self.say("%s: no lane could be prepared %d times (%s); it runs alone on the trunk"
                             % (task.id, failures, exc))
                else:
                    self.say("%s: not started in a lane (%s); it waits" % (task.id, exc))
                self.save()  # its host lease is released by sync_leases: no live agent
                return
            if lane_base:
                # Saved with `starting`: a start adopted after a lost answer or a kill knows its base.
                base_moved = lane_base != task.lane_base
                if lane_base != task.lane_base:
                    task.gate_base = ""  # a fresh start from the trunk: its own change starts there
                task.lane_base = lane_base
        try:
            # Every worker start consumes an Orca task, so each dispatch gets a fresh one; so does a
            # task created against a dependency id that has since been replaced by a retry.
            if not task.orca_task_id or task.dispatches > 0 or task.orca_deps != self.orca_deps(task):
                self.create_task(task)
            task.dispatches += 1
            # Saved with the start it restricts.
            task.allowed, task.requested = [list(m) for m in a.allowed], "%s/%s" % (a.agent, a.model)
            task.strict, task.allowed = self.restriction(False, task.allowed, task.requested)
            task.identity, task.escalated = "", a.escalated
            task.starting = task.orca_task_id  # persisted before the start: a kill mid-start is recoverable
            # An external write already rejected or unresolved stays the base: a retry is not an acceptance.
            task.outside_before = copy.deepcopy(task.outside_held) if task.outside_held else self.outside_snapshot(a.repo)
            task.own_ignore = self.launch_ignores(a.repo)
            self.save()
            repo = self.ctx["repos"].get(a.repo) or {}
            # a reused worktree is already set up and named
            self.apply_launch_profile(task, a, fresh, self.task_path(task) if lane and not fresh else "")
            res = self.client.worker_start(
                task.orca_task_id, worktree=worktree, agent=a.agent, model=a.model,
                repo="id:%s" % repo["id"] if fresh and repo.get("id") else "",
                name=(self.lane_worktree_name(a.repo, lane, lane_base) if lane else self.change) if fresh else "",
                setup="run" if fresh else "", base_branch=lane_base if lane and fresh else "",
                timeout=START_TIMEOUT_SECONDS)
        except OrcaError as exc:
            failed = None
            try:  # Orca may have started it and lost only the answer; it may also list it only later
                rows = self.rows()
                failed = self._failed_start(task, rows)
                if failed is None and self.adopt_started(task, rows, keep=True):
                    return
            except OrcaError:
                pass  # `starting` stays set: the retry or the resume asks again
            handle = ""
            if failed is not None:
                # This start's own dispatch, already failed: the error is the whole story. It is not a
                # lost answer to adopt, nor a worker_done to recover and retry.
                task.starting = ""
                self._record_worktree(task.repo, self._row_worktree(failed))
                handle = str(failed.get("agentTerminalHandle") or "")
            handle = handle or next((r.split(" ", 1)[1] for r in oc.residual_resources_of(exc)
                                     if r.startswith("terminal ")), "")
            path = self.state.worktree_paths.get(task.repo, "")
            waits = _dialog.read(self.client, handle, path)
            blocker = oc.startup_blocker_of(exc)
            if blocker:
                # Orca aborted the launch on the agent's dialog: no live worker to read it from.
                task.blocked_dialog, task.probes = blocker, task.probes + 1
                why_not = self._open_owner_terminal(task, path)
                question = sd.aborted_launch_question(task, blocker, path, task.unblock_terminal, why_not)
            elif waits:
                question = sd.startup_question(task, waits, handle)
            else:
                question = "Orca could not start a worker for %s: %s" % (task.id, exc)
                shown = self.terminal_tail(handle)
                if shown:  # Orca's error rarely says why; what the agent printed often does
                    question += ". Its terminal last showed: %s" % shown
            residual = oc.residual_resources_of(exc)
            if residual:
                question += " (left behind in Orca: %s)" % ", ".join(residual)
            self._setup_gate(task, question, dialog=bool(blocker), quiet=bool(blocker) and task.probes > 1)
            return
        if task.blocked_dialog:
            self.say("%s: the start is no longer aborted on %s; the worker runs"
                     % (task.id, sd.blocker_words(task.blocked_dialog)))
            task.blocked_dialog, task.probes = "", 0
        task.starting = ""
        task.dispatch_id = oc.dispatch_id_of(res)
        wt = oc.worktree_of(res)
        if lane:
            self._record_lane(task, wt)
        elif wt and a.repo not in self.state.worktrees:
            self.state.worktrees[a.repo] = wt
            self.state.worktree_paths[a.repo] = oc.worktree_path_of(wt)
        # The stall window starts now, not when decide dispatched: a fresh worktree's setup ran first.
        path = self.task_path(task)
        task.launched_at = 0.0
        task.launch_head = head_sha(path) if path and os.path.isdir(path) and not getattr(self, "dry_run", False) else ""
        lanes_on = getattr(getattr(self, "cfg", None), "lanes_per_repo", 1) > 1 or bool(self.state.lanes)
        # Taken when the worktree is given to the task; a retry continuing there keeps it, so what an
        # earlier attempt left uncommitted is still the task's own.
        # Whatever reset its attempts (the owner's retry too): the same worktree and base is the same work.
        continuing = bool(path) and getattr(task, "untracked_where", "") == path and not base_moved
        if lanes_on and path and os.path.isdir(path) and not getattr(self, "dry_run", False) and not continuing:
            task.untracked_at_launch, task.untracked_where = uncommitted_snapshot(path), path
        if lane and lane_base and task.launch_head and not _lanes.ancestor(path, lane_base, task.launch_head):
            # Orca did not start the lane at the trunk's HEAD: its work would miss its dependencies and
            # never merge. Stopped at once; the owner decides (retry starts it again, skip fails it).
            try:
                self.client.worker_stop(task.dispatch_id)
            except OrcaError as exc:
                self.say("could not stop %s: %s" % (task.dispatch_id, exc))
            self.retire_lane(a.repo, lane, "it did not start at the trunk's HEAD", remove=False)
            # It keeps its lane name (it holds no trunk); a retry starts a new lane worktree. The
            # timeout path makes sure the worker has exited before anything starts again.
            task.lane_base, task.gate_base, task.status = "", "", "gated"
            self.state.pending_gates.append({
                "task_id": task.id, "kind": "timeout", "message_id": "", "options": ["retry", "skip"],
                "question": "Orca started %s's lane %s at %s, not at the trunk's HEAD %s (is --base-branch "
                            "supported?). retry = stop its worker and start a fresh one in a new lane; skip = "
                            "fail the task." % (task.id, lane, task.launch_head[:12], lane_base[:12])})
            self.save()
            self.open_pending()
            return
        if not task.gate_base:
            task.gate_base = task.launch_head  # the task's own change starts here, whatever its retries
        if not lane:
            self._record_change_base(a.repo, task.launch_head)
        launch = oc.effective_launch_of(res)
        agent, model = str(launch.get("agent") or ""), str(launch.get("model") or "")
        identity = quota.identity(task.requested, agent, model)
        if identity == "substituted":
            self.say("Orca launched %s/%s for %s, not %s" % (agent or a.agent, model or "?", task.id, task.requested))
            task.agent, task.model = agent or a.agent, model
        if task.agent and task.agent not in self.state.launched_agents:
            self.state.launched_agents.append(task.agent)  # the audit avoids the provider that really ran
        # A start that reports no agent ran the one it was asked for; a model it names is checked.
        refused = self.mark_refused(task, agent or a.agent, model)
        self.note_launch(task, agent, model)
        self.save()
        if refused:
            self.stop_refused(task)
            return
        self.say("%s dispatched to %s/%s (%s)%s" % (
            task.id, task.agent, task.model or "?", task.dispatch_id,
            "; model not verified: Orca did not report it" if identity == "unverified" else ""))

    def stop_worker(self, a):
        """Stop a timed-out worker and report whether Orca proves it is gone."""
        detail = ""
        try:
            self.client.worker_stop(a.dispatch_id)
        except OrcaError as exc:  # it may already have exited; the look below decides
            detail = "worker-stop failed: %s" % exc
        try:
            confirmed = settled_outcome(self.client.worker_show(a.dispatch_id)) is not None
        except OrcaError as exc:
            return sd.WorkerStopped(a.task_id, a.resolution, False, "worker-show failed: %s" % exc)
        self.say("%s: worker %s %s" % (a.task_id, a.dispatch_id, "stopped" if confirmed else "not confirmed stopped"))
        return sd.WorkerStopped(a.task_id, a.resolution, confirmed,
                                detail or "Orca still reports the worker as running")

    def open_pending(self):
        """Create every owner gate decide asked for and Orca does not have yet.

        Orca refuses a gate on a task whose supervised dispatch is active, so
        every gate lives on its own worker-less "holder" task. The holder is
        recorded in the entry before gate-create runs, so a failed gate-create
        (or a crash) retries on the same holder instead of creating another.
        A failed call leaves the request in `state.pending_gates`; the next
        call (every loop iteration, and on resume) tries again.
        """
        for entry in list(self.state.pending_gates):
            task_id = entry.get("task_id")
            kind = entry.get("kind")
            if kind == "human_review" and "Review sheet:" not in str(entry.get("question")):
                sheet = self.review_artifact(entry)
                if sheet:  # kept: a failed gate-create asks again with the same path
                    entry["question"] = "%s Review sheet: %s" % (entry.get("question"), sheet)
                    self.save()
            try:
                if not entry.get("holder_task"):
                    holder = oc.task_id_of(self.client.task_create(
                        spec="Rein ship owner decision (%s) for %s. No worker is ever started for this task."
                             % (kind, task_id or "run"),
                        title="gate %s %s" % (kind, task_id or "run"), deps=[]))
                    if not holder:
                        raise OrcaError("no_task_id", "task-create returned no task id")
                    entry["holder_task"] = holder
                    self.save()
                gate_id = oc.gate_id_of(self.client.gate_create(
                    entry["holder_task"], str(entry.get("question"))[:2000], entry.get("options") or []))
            except OrcaError as exc:
                self.say("could not open the %s gate, will retry: %s" % (kind, exc))
                continue
            self.state.gates[gate_id] = {"task_id": task_id, "kind": kind,
                                         "message_id": entry.get("message_id", ""), "audit": entry.get("audit", ""),
                                         "holder_task": entry["holder_task"], "opened_at": self.clock(),
                                         # kept for the auditor once the owner answers (owner_decisions)
                                         "question": str(entry.get("question") or "")[:DECISION_QUESTION_CAP]}
            self.record([dict({"event": "question", "kind": kind},
                              **({"class": entry.get("qclass") or "unclassified"} if kind == "question" else {}))])
            for extra in ("repo", "reason", "dispatch", "recheck", "qclass"):  # a repo gate's repo, a red one's failure, a stall's worker
                if entry.get(extra):
                    self.state.gates[gate_id][extra] = entry[extra]
            if entry.get("dialog"):  # an aborted start: probe it again after the (growing) interval
                task = self.state.tasks.get(task_id)
                base = self.cfg.trust_probe_seconds
                self.state.gates[gate_id]["dialog"] = True
                self.state.gates[gate_id]["probe_at"] = self.clock() + base * 2 ** min(max((task.probes if task else 1) - 1, 0), 4)
            self.state.pending_gates.remove(entry)
            self.save()
            if entry.get("quiet"):
                self.say("still waiting for the owner (%s): the same question as before" % kind)
            else:
                self.ring("waiting for the owner (%s): %s" % (kind, str(entry.get("question"))[:200]))

    def review_dir(self) -> str:
        """Where review artifacts live: `ship.reviewDir` (inside the plan root), else the plan's own
        change folder (`openspec/changes/<change>/`), else `.rein/review/<change>/`. Never a temp dir
        of the session: it sits with the plan."""
        root = os.path.abspath(self.root)
        configured = (self.cfg.review_dir or "").strip()
        if configured:
            path = os.path.normpath(os.path.join(root, configured))
            if path == root or path.startswith(root + os.sep):
                return path
            self.say("ship.reviewDir %r is outside the plan root; using the default" % configured)
        plan_dir = os.path.dirname(os.path.abspath(self.state.plan_path or ""))
        if os.path.basename(plan_dir) == self.change and os.path.basename(os.path.dirname(plan_dir)) == "changes" \
                and "openspec" in plan_dir.split(os.sep):
            return plan_dir
        return os.path.join(root, ".rein", "review", self.change)

    def review_artifact(self, entry) -> str:
        """Write the review sheet of the human_review gate `entry` is about; its path, or "" when it
        could not be written (the gate is asked all the same)."""
        task = self.state.tasks.get(entry.get("task_id"))
        if task is None or getattr(self, "dry_run", False):
            return ""
        plan_entry = next((t for t in (self.plan or {}).get("tasks") or [] if t.get("id") == task.id), {})
        worktree = self.task_path(task)
        base = task.launch_head
        commits = fix_log(worktree, base) if worktree and base and os.path.isdir(worktree) else []
        path = os.path.join(self.review_dir(), "review-%s.md" % task.id)
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(build_review_artifact(self.change, task, plan_entry, worktree, commits))
        except OSError as exc:
            self.say("could not write the review sheet %s: %s" % (path, exc))
            return ""
        return path

    def base_resolution(self, repo: str) -> tuple:
        """`(ref, why)`: what the repo's worktree branched from -- Orca's worktreeBaseRef, else the
        project's integration branch (`integration_ready.resolve_branch`); `("", why)` when neither is known."""
        ctx = getattr(self, "ctx", None) or {}
        entry = ctx.get("repos", {}).get(repo) or {}
        if entry.get("worktreeBaseRef"):
            return entry["worktreeBaseRef"], ""
        return default_base_ref(str(entry.get("path") or ""))

    def base_ref(self, repo: str) -> str:
        return self.base_resolution(repo)[0]

    def change_base(self, task) -> str:
        """What the guard judges a task's change against: an audit-fix task's own round start, else
        the change's base. Whole-change validation (the repo gate, integration) keeps the base too."""
        if sd._is_fix(task):
            base = (getattr(self.state, "fix_round_base", None) or {}).get(task.repo)
            if base:
                return base
        return self.base_ref(task.repo)

    def affected_base(self, task) -> tuple:
        """`(ref, why)`: where a task's affected tests are computed from. Only what THIS task changed:
        an audit-fix task's round start, else the worktree HEAD when its first worker was launched --
        earlier tasks of the repo share the worktree and were gated already. The change's base when
        that head is unknown or no longer an ancestor of HEAD (history was rewritten)."""
        if sd._is_fix(task):
            base = (getattr(self.state, "fix_round_base", None) or {}).get(task.repo)
            if base:
                return base, "the start of the audit fix round"
        change = self.base_ref(task.repo)
        head = getattr(task, "gate_base", "") or getattr(task, "launch_head", "") or ""
        path = self.task_path(task)
        if not head:
            return change, "no launch head is recorded for %s: the change's base" % task.id
        if not path or not is_ancestor(path, head):
            return change, ("the launch head %s of %s is not an ancestor of the worktree HEAD: the change's base"
                            % (head[:12], task.id))
        return head, "the worktree HEAD when %s was first launched" % task.id

    def task_base(self, task) -> str:
        return self.affected_base(task)[0]

    def gate_log_path(self) -> str:
        """Where this run's gates are kept (next to its state); "" in a dry run."""
        spath = getattr(self, "spath", "")
        return "" if getattr(self, "dry_run", False) or not spath else _gate_log.ship_log_path(spath)

    def run_evidence_dir(self) -> str:
        """This run's evidence store (next to its state): a pass of a gate is reused only within the run.
        "" in a dry run."""
        spath = getattr(self, "spath", "")
        if getattr(self, "dry_run", False) or not spath:
            return ""
        store = (spath[:-len(".json")] if spath.endswith(".json") else spath) + ".evidence"
        # Per run: a new `rein ship` of the same change never reuses an earlier run's passes.
        run_id = re.sub(r"[^A-Za-z0-9_.-]", "_", str(getattr(getattr(self, "state", None), "run_id", "") or ""))
        return os.path.join(store, run_id) if run_id else store

    def repo_gate_job(self, a):
        """A callable `job(cancel=None) -> RepoGateVerdict` for the repo gate before the audit.

        Everything it needs is captured here, on the driver's thread: the job may run on a
        background thread and never reads the ship state."""
        path = self.state.worktree_paths.get(a.repo, "")
        repo, runner, timeout = a.repo, self.gate_runner, self.cfg.gate_timeout_seconds
        root, say = getattr(self, "root", ""), self.say
        log, change = self.gate_log_path(), getattr(self, "change", "")
        evidence = self.run_evidence_dir()
        recheck, env = tuple(getattr(a, "recheck", ()) or ()), self.worktree_env(a.repo, path)
        wait_inputs = dict(((getattr(self.state, "repo_waits", None) or {}).get(repo) or {}).get("inputs") or {})
        options = {"tier": "full"}
        handoff, owned = "", False
        # Read from the state, not only from the action: a gate restarted after a kill (resume) or by
        # an older Rein's action must still run, or hand on, what the repo's tasks deferred.
        deferred = [] if recheck else list(getattr(a, "deferred", ()) or sd.repo_deferred(self.state, a.repo))
        if not recheck:
            ref, ref_why = self.base_resolution(repo)
            base = _ready.base_commit(path, ref)
            bindings = getattr(self.state, "integration_bases", {})
            command, why = _ready.resolve(path, base)
            if not ref:
                why = "no integration base: %s" % ref_why
            if command:
                # The certification runs the whole suite: this scoped run must not, even when the
                # affected selection says "full" (rein gate --defer-full-test).
                options = {"tier": "task", "base": base, "defer_full_test": True}
                owned = True
                handoff = "scoped by gate.integrationReady at %s: the full gate is the integration's" % base[:12]
                bindings[repo] = base
                self.save()
            else:
                handoff = "integration handoff unavailable (%s): the full gate runs here" % why
                if repo in bindings:
                    del bindings[repo]
                    self.save()
            self.say("%s: %s" % (repo, handoff))

        def job(cancel=None):
            began = time.monotonic()
            if not path:
                return sd.RepoGateVerdict(repo, 126, "no worktree is recorded for %s" % repo, recheck)
            revalidated = revalidate_wait(path, wait_inputs)
            if revalidated:
                say("%s full gate: %s" % (repo, revalidated))
            if recheck:
                code, text = call_with(recheck_alone, recheck, path, timeout, env, cancel=cancel)
                say("%s failing tests run alone: %s" % (repo, {0: "all pass", 1: "some still fail"}.get(
                    code, "could not run")))
                waiting = code == _execution.QUEUE_EXIT
                return sd.RepoGateVerdict(repo, 126 if waiting else code, text, recheck, waiting,
                                          inputs=wait_snapshot(path) if waiting else {},
                                          seconds=time.monotonic() - began)
            # Candidate-level commands the tasks deferred run here only when this gate is the repo's
            # whole verification; the tree state around the gate lets one of its steps stand in for one.
            own_run = bool(deferred) and not owned
            tree_before = _gate_cache.tree_state(path) if own_run else ""
            try:
                code, out = call_with(runner, path, True, timeout, repo=repo, env_root=root,
                                      cancel=cancel, run_evidence=evidence, **options)
            except OSError as exc:
                code, out = 126, "gate could not run: %s" % exc
            say("%s %s gate exit %s" % (repo, options["tier"], code))
            summary = _gate_log.summarize(out)
            waiting = code == 126 and _execution.admission_waiting(summary["slots"])
            checks = red_checks(out) if code else None
            reason = _execution.queue_detail(summary["slots"]) if waiting else (failure_detail(out) if code else "")
            ran = {}
            if own_run and code == 0:
                ran = run_deferred(deferred, path, timeout, env, out, tree_before, cancel=cancel,
                                   say=lambda text: say("%s %s" % (repo, text)))
                if ran["code"]:
                    code, waiting, reason, checks = ran["code"], ran["waiting"], ran["reason"], ran["checks"]
                elif ran["ran"]:
                    say("%s full gate green; the deferred verification ran once: %s" % (repo, "; ".join(ran["ran"])))
            if owned and deferred and code == 0:
                say("%s deferred to the integration's certification (gate.integrationReady), not run here and "
                    "not passed: %s" % (repo, "; ".join(deferred)))
            if log:
                entry = dict(summary, kind="repo", change=change, repo=repo, worktree=path, exit=code)
                entry.setdefault("tier", options["tier"])
                if not entry["slots"] and code and not ran.get("code"):
                    entry["error"] = (out or "")[-300:]
                if revalidated:
                    entry["waitInputs"] = revalidated
                if handoff:
                    entry["handoff"] = handoff
                if waiting:
                    entry["admission"] = reason if ran.get("waiting") else _execution.queue_detail(summary["slots"])
                if checks:
                    entry["checks"] = checks
                if owned and deferred:
                    entry["certificationOwns"] = deferred
                if ran.get("ran"):
                    entry["deferredRun"] = ran["ran"]
                if ran.get("reused"):
                    entry["deferredReused"] = ran["reused"]
                _gate_log.append(log, entry, root=path)
            return sd.RepoGateVerdict(repo, code, reason, admission_waiting=waiting,
                                      inputs=wait_snapshot(path) if waiting else {},
                                      checks=checks, seconds=time.monotonic() - began,
                                      deferred_to_certification=list(deferred) if owned and code == 0 else [])
        return job

    def run_repo_gate(self, a):
        """The repo's full gate before the audit: every gate slot, the whole suite."""
        return self.repo_gate_job(a)()

    def task_gate_job(self, a):
        """A callable `job(cancel=None) -> GateVerdict` for a task's gate and its own Verification.

        Inputs are captured now, on the driver's thread; the job never reads the ship state, so
        it may run on a background thread while the driver keeps handling events."""
        task = self.state.tasks[a.task_id]
        task_id, repo, dispatch_id = task.id, task.repo, getattr(task, "dispatch_id", "")
        lane = getattr(task, "lane", "")
        verification, task_type = task.verification, task.type
        task_lines = list(getattr(task, "verifications", None) or [])
        path = self.task_path(task)
        env = self.worktree_env(repo, path)
        # A task's gate: lint, typecheck and the tests its change reaches (the full suite runs once
        # per repo before the audit). A verification-type task keeps the default, render-aware gate.
        affected_base, base_why = self.affected_base(task)
        tier, scope_why = gate_scope(task, path, affected_base)
        if tier.get("tier") == "task" and task_verification_selects(task, path):
            tier = dict(tier, task_verification=True)  # gate.taskTest: affected, and a Verification will run
        runner, timeout, unit_only = self.gate_runner, self.cfg.gate_timeout_seconds, a.unit_only
        root, say, warn = getattr(self, "root", ""), self.say, self.ring
        # The guard: what the change since the task's base must not do. Gate config only where this
        # task, or one already done in this repo, declares it (`Gate config:`).
        guard_base = self.change_base(task)
        # A task is never judged against a branch nobody decided on: setup problem (126), with the reason.
        no_base = "" if (guard_base and affected_base) else "no integration base for %s: %s" % (
            repo, self.base_resolution(repo)[1])
        allowed = gate_config_allowed(getattr(self, "plan", None) or {}, self.state, task,
                                      (getattr(self, "ctx", None) or {}).get("default_repo", ""))
        log, change = self.gate_log_path(), getattr(self, "change", "")
        evidence = self.run_evidence_dir()
        outside_before = dict(getattr(task, "outside_before", None) or {})
        plan_file = getattr(self.state, "plan_path", "")
        launch_head = getattr(task, "launch_head", "")
        inherited = self.root_protected()
        wait_inputs = dict((getattr(task, "admission_wait", None) or {}).get("inputs") or {})
        # With lanes only commits move between worktrees: a lane is merged by its commits, and lanes
        # start from the trunk's HEAD. So the gate judges committed work only.
        untracked_before = getattr(task, "untracked_at_launch", None) or {}
        commits_only = (bool(lane) or getattr(getattr(self, "cfg", None), "lanes_per_repo", 1) > 1
                        or bool(getattr(self.state, "lanes", None)))

        def job(cancel=None):
            began = time.monotonic()
            held, flagged, vchecks, vdefects, policy = [], False, [], [], []
            if not path:
                return sd.GateVerdict(task_id, 126, "no worktree is recorded for %s" % repo, dispatch_id)
            if no_base:
                return sd.GateVerdict(task_id, 126, no_base, dispatch_id)
            if commits_only and not getattr(self, "dry_run", False):
                code, reason = uncommitted_work(path, untracked_before)
                if code:
                    return sd.GateVerdict(task_id, code, reason, dispatch_id, checks=["code"] if code == 1 else None)
            revalidated = revalidate_wait(path, wait_inputs)
            if revalidated:
                say("%s gate: %s" % (task_id, revalidated))
            # The tree state around the gate: a step that ran the Verification's very command on it
            # stands in for a second run (gate_step_reuse).
            tree_before = _gate_cache.tree_state(path) if verification.strip() else ""
            try:
                code, out = call_with(runner, path, unit_only, timeout, repo=repo, env_root=root,
                                      cancel=cancel, run_evidence=evidence, **tier)
            except OSError as exc:
                code, out = 126, "gate could not run: %s" % exc
            gate_code = code  # the gate's own: the Verification and the guard may change `code`
            say("%s gate exit %s" % (task_id, code))
            detail = failure_detail(out)
            entry = dict(_gate_log.summarize(out), kind="task", change=change, task=task_id, repo=repo,
                         dispatch=dispatch_id, worktree=path, gateExit=code)
            if lane:
                entry["lane"] = lane
            entry.setdefault("tier", tier.get("tier") or "default")
            if tier.get("base"):
                entry["base"], entry["baseReason"] = tier["base"], base_why
            if scope_why:
                entry["scope"] = scope_why
            if revalidated:
                entry["waitInputs"] = revalidated
            waiting = code == 126 and _execution.admission_waiting(entry["slots"])
            if not entry["slots"] and code:
                entry["error"] = (out or "")[-300:]
            if cancel is not None and cancel.is_set():
                if log:
                    _gate_log.append(log, dict(entry, exit=126, error="cancelled: the driver no longer needed it"))
                return sd.GateVerdict(task_id, 126, "the gate was cancelled", dispatch_id)
            command, why_not = task_verification_command(verification)
            multi = bool(task_lines)  # more than one line, a bare-path target or a `[full]` line
            runnable = (code != 126 and (verification.strip() or multi)
                        and task_type not in UNRUN_VERIFICATION_TYPES)
            deferred, sequence = [], []
            if runnable and multi:
                resolved = _detect.resolve(path)
                runs = verification_runs(task_lines, resolved)
                sequence, deferred, why_not = runs["commands"], runs["deferred"], runs["why"]
                command = sequence[0] if sequence else ""
                if runs["error"]:  # a target that cannot be composed: never a pass
                    why_not = ""
                    vchecks = ["blocked"]
                    entry["verification"] = "not run: %s" % runs["error"]
                    say("%s verification not run: %s" % (task_id, runs["error"]))
                    if code == 0:
                        code, detail = 126, runs["error"][:_FAILURE_CAP]
                    else:
                        detail = _fit_blocks([("gate", detail.split("\n")),
                                              ("task verification could not run", [runs["error"]])], _FAILURE_CAP)
                if deferred:
                    entry["verificationDeferred"] = list(entry.get("verificationDeferred") or []) + [
                        d for d in deferred if d not in (entry.get("verificationDeferred") or [])]
                    say("%s verification deferred to the candidate: %s (not run here, not passed)"
                        % (task_id, "; ".join(deferred)))
            elif runnable and command:
                # The candidate's own commands (the full suite, the build) run once per repo, not per task.
                resolved = _detect.resolve(path, facts=False)
                command, deferred = _vscope.split(command, resolved)
                if deferred:
                    # beside what the gate itself left to a certifier (gate.taskTest: deferred), if it did
                    entry["verificationDeferred"] = list(entry.get("verificationDeferred") or []) + [
                        d for d in deferred if d not in (entry.get("verificationDeferred") or [])]
                    say("%s verification deferred to the candidate: %s (not run here, not passed)"
                        % (task_id, "; ".join(deferred)))
                sequence = [command] if command else []
            if runnable and not sequence and not deferred:
                if why_not:
                    say("%s verification not run (%s): the gate alone decides" % (task_id, why_not))
            elif runnable and sequence:
                for command in sequence:
                    # The task's own check, not only the project's: done needs both.
                    execution = _execution.settings(resolved)
                    governed = execution is not None
                    verification_execution, vresult = {}, {}
                    reused, why_reuse = gate_step_reuse(out, command, _gate_cache.env_digest(env), tree_before,
                                                        _gate_cache.tree_state(path) if tree_before else "")
                    if why_reuse:
                        entry["verificationReuse"] = why_reuse if reused is not None else "not reused: %s" % why_reuse
                        say("%s %s" % (task_id, why_reuse if reused is not None else "verification not reused: %s"
                                       % why_reuse))
                    try:
                        slot = _execution.verification_slot(execution, resolved.get("commands") or {}, command)
                        governed = bool(_execution.mode_for(execution, slot))
                        if reused is not None:
                            vcode, vtext = reused
                        else:
                            vcode, vtext = call_with(run_task_verification, command, path, timeout, env=env,
                                                     execution=execution, execution_slot=slot, cancel=cancel,
                                                     execution_report=verification_execution, result=vresult)
                    except ValueError as exc:
                        governed = True
                        vcode, vtext = 126, "could not run: %s" % exc
                    except OSError as exc:
                        vcode, vtext = 126, "could not run: %s" % exc
                    say("%s verification exit %s" % (task_id, vcode))
                    entry["verification"] = "exit %s $ %s" % (vcode, command)
                    if multi:
                        entry.setdefault("verifications", []).append(entry["verification"])
                    if verification_execution:
                        entry["verificationExecution"] = verification_execution
                    if vcode == _execution.QUEUE_EXIT or (
                            vcode == 126 and (governed or multi or (cancel is not None and cancel.is_set()))):
                        vchecks = ["blocked"]
                        block = _verification_block(command, vcode, vtext)
                        if code == 0:
                            waiting = vcode == _execution.QUEUE_EXIT
                            code, detail = 126, block[:_FAILURE_CAP]
                            if waiting:
                                detail = _execution.queue_detail([dict(verification_execution, slot="verification")])
                        else:
                            detail = _fit_blocks([("gate", detail.split("\n")),
                                                  (block.split("\n", 1)[0], block.split("\n")[1:])], _FAILURE_CAP)
                    elif vcode == 126 and tier.get("keep_policy"):
                        # A verification task whose own check could not run: its task tier proves too little,
                        # so the full gate (the previous behavior) decides instead.
                        say("%s verification could not run ($ %s): %s; the full gate runs instead"
                            % (task_id, command, (vtext or "").splitlines()[0] if vtext else "not invocable"))
                        try:
                            code, out = call_with(runner, path, unit_only, timeout, repo=repo, env_root=root,
                                                  cancel=cancel, run_evidence=evidence)
                        except OSError as exc:
                            code, out = 126, "gate could not run: %s" % exc
                        gate_code = code
                        say("%s full gate exit %s" % (task_id, code))
                        detail = failure_detail(out)
                        entry.update(_gate_log.summarize(out), tier="default", gateExit=code,
                                     scope="its Verification could not run: the full gate decided")
                        # That full gate may itself meet no capacity: a mechanical wait, not a setup question.
                        waiting = code == 126 and _execution.admission_waiting(entry["slots"])
                    elif vcode == 126:
                        # Keep the legacy behavior for verification outside admission policy.
                        say("%s verification could not run ($ %s): %s; the gate alone decides"
                            % (task_id, command, (vtext or "").splitlines()[0] if vtext else "not invocable"))
                    elif vcode != 0:
                        if reused is None:  # a reused step is already among the gate's own checks
                            vchecks = [verification_kind(vresult, vtext)]
                            if vchecks == ["code"]:
                                vdefects = _triage.defect_ids("verification", vresult.get("errorLines", [vtext]),
                                                              vresult.get("outputHead"))
                        block = _verification_block(command, vcode, vtext)
                        if code == 0:
                            code, detail = vcode, block[:_FAILURE_CAP]
                        else:
                            detail = _fit_blocks([(block.split("\n", 1)[0], block.split("\n")[1:]),
                                                  ("gate", detail.split("\n"))], _FAILURE_CAP)
                    if vcode:  # the first line that does not pass ends the run: all of them must
                        break
            if code != 126:
                agreed = _guard.load_accepts(getattr(self, "root", "")) if getattr(self, "root", "") else {}
                unchecked, hook_ok = [], []
                problems, broken = _guard.run_guard(_guard.check, path, guard_base, _detect.resolve(path, facts=False), allowed,
                                                    inherited=inherited, accept_hooks=agreed.get("hooks") or (),
                                                    unchecked=unchecked, hook_accepted=hook_ok)
                # A pre-commit hook Rein could not re-run reliably is neither red nor green: the owner
                # answers (the `outside` gate: accept / retry / skip), and no retry is spent on it.
                held += ["pre-commit hook unchecked, %s" % u["text"] for u in unchecked]
                doubts = []
                named = []
                outside, broken2 = _guard.run_guard(_guard.outside_changes, outside_before,
                                                    ignore=[plan_file] if plan_file else [], warnings=doubts,
                                                    unresolved=held, accept=agreed, accepted=named,
                                                    ticked=self.sibling_plans())
                named_all = named + hook_ok
                if named_all:  # the owner named these (`rein accept-outside`): verified now, kept in the log
                    entry["guardAccepted"] = "; ".join(
                        "%s %s in %s" % (n["kind"], n["id"], n["checkout"]) for n in named_all)[:600]
                    for n in named:
                        warn("%s guard: accepted by the owner, by name: %s %s" % (task_id, n["kind"], n["id"]))
                problems += outside
                flagged = bool(outside or held)
                if held:  # could hide the worker's write: the owner answers before the task closes
                    entry["guardUnresolved"] = "; ".join(held)[:600]
                    for item in held:
                        warn("%s guard UNRESOLVED: %s" % (task_id, item[:300]))
                if doubts:  # not provably the worker's: the owner is told, the task is not failed
                    entry["guardWarning"] = "; ".join(doubts)[:600]
                    for doubt in doubts:
                        warn("%s guard warning: %s" % (task_id, doubt[:300]))
                broken = broken or broken2
                policy = ["policy"] if problems else ["blocked"] if broken else []
                if broken:  # the change cannot be vouched for: setup, never a crash of the gate job
                    entry["guard"] = broken[:600]
                    say("%s %s" % (task_id, broken[:300]))
                    if code == 0:
                        code, detail = 126, broken[:_FAILURE_CAP]
                    else:
                        detail = _fit_blocks([(broken, []), ("gate", detail.split("\n"))], _FAILURE_CAP)
                if problems:
                    entry["guard"] = "; ".join(problems)[:600]
                    say("%s guard: %s" % (task_id, "; ".join(problems)[:300]))
                    head, lines = "Rein's guard rejected the change:", ["- %s" % p for p in problems]
                    if code == 0:
                        code, detail = 1, _fit_blocks([(head, lines)], _FAILURE_CAP)
                    else:
                        detail = _fit_blocks([(head, lines), ("gate", detail.split("\n"))], _FAILURE_CAP)
            checks = (red_checks(out) if gate_code else []) + vchecks + policy if code else None
            if checks:
                entry["checks"] = checks
            if waiting and code == 126 and entry["slots"] and _execution.admission_waiting(entry["slots"]):
                detail = _execution.queue_detail(entry["slots"])
            if waiting:
                entry["admission"] = detail[:300]
            if log:
                _gate_log.append(log, dict(entry, exit=code), root=path)
            return sd.GateVerdict(task_id, code, detail, dispatch_id, touched=attempt_touched(path, launch_head),
                                  unresolved=held if code == 0 else [], outside_flagged=flagged,
                                  admission_waiting=waiting, inputs=wait_snapshot(path) if waiting else {},
                                  checks=checks, defects=(red_defects(out) if gate_code else []) + vdefects,
                                  seconds=time.monotonic() - began, deferred=list(deferred))
        return job

    def run_gate(self, a):
        return self.task_gate_job(a)()

    def submit_gate(self, key, job):
        """Run `job` on the gate pool and return None (its verdict is fed when it lands), or run it
        here and return the verdict when the driver has no pool (tests, a dry run)."""
        pool = getattr(self, "pool", None)
        if pool is None:
            return job()
        if not pool.submit(key, job):
            self.say("a gate for %s is already running; not starting another" % (key,))
        return None

    def collect_gates(self) -> bool:
        """Feed every gate verdict that landed; True when one did."""
        pool = getattr(self, "pool", None)
        if pool is None:
            return False
        landed = pool.results()
        for _key, verdict in landed:
            if verdict is not None:
                self.feed(verdict)
        return bool(landed)

    def cancel_stale_gates(self):
        """A task that left `gating` (its task timeout opened a gate) no longer needs its gate."""
        pool = getattr(self, "pool", None)
        if pool is None:
            return
        for key in pool.running():
            if key[0] == "task":
                task = self.state.tasks.get(key[1])
                if task is None or task.status != "gating" or task.dispatch_id != key[2]:
                    pool.cancel(key)

    def compute_changes(self):
        if self.state.audit_dispatch:
            return None
        flat, by_wt, errors = set(), {}, []
        for repo, wt in self.state.worktrees.items():
            path = self.state.worktree_paths.get(repo) or oc.worktree_path_of(wt)
            bindings = getattr(self.state, "integration_bases", {})
            base = bindings.get(repo) or (self.ctx["repos"].get(repo) or {}).get("worktreeBaseRef")
            if not base:
                base, why = default_base_ref(str((self.ctx["repos"].get(repo) or {}).get("path") or ""))
                if not base:  # auditing nothing would pass an unreviewed change
                    errors.append("%s (%s): no integration base to diff against: %s" % (repo, path, why))
                    continue
                self.say("warning: Orca has no worktreeBaseRef for %s; diffing %s against %s" % (repo, path, base))
            try:
                files = changed_files(path, base)
            except (RuntimeError, OSError) as exc:
                errors.append("%s (%s) against %s: %s" % (repo, path, base, exc))
                continue
            by_wt[path] = files
            flat.update("%s/%s" % (repo, f) for f in files)
        if errors:  # auditing nothing would pass an unreviewed change
            return sd.ChangesFailed("; ".join(errors))
        self.changed_by_wt = by_wt
        return sd.ChangesComputed(sorted(flat), self.limits())

    def start_audit(self, a):
        if not self.state.worktrees or self.state.audit_dispatch:
            if not self.state.worktrees:
                self.say("no worktree was used; nothing to audit")
                self.state.phase, self.finished = "done", True
            return
        if self.state.audit_starting:  # an earlier audit start's answer was lost: look again first
            try:
                if self.adopt_audit():
                    return
            except OrcaError as exc:
                if is_transient(exc):
                    raise
                self.state.pending_gates.append({
                    "task_id": None, "kind": "setup", "message_id": "", "audit": "", "options": ["retry", "skip"],
                    "question": "Rein cannot tell whether Orca started the earlier auditor (%s). Check Orca, "
                                "then retry or skip." % exc})
                self.save()
                self.open_pending()
                return
        busy = self.take_host_slot(self.lease_key("audit"), "", "audit")
        if busy:
            # The auditor is an agent worker too: it starts once a host slot frees up (the loop retries).
            if not self.audit_host_wait:
                self.say("the audit is waiting for a host worker slot (%s)" % busy)
            self.audit_host_wait = True
            self.state.audit_host_wait = "the audit is waiting for a host worker slot (%s)" % busy
            self.save()
            return
        self.audit_host_wait = False
        if self.state.audit_host_wait:
            self.state.audit_host_wait = ""
            self.save()
        self.restore_launch_profiles()  # the auditor runs on the default profile
        repo, first = next(iter(self.state.worktrees.items()))
        audit_root = self.state.worktree_paths.get(repo) or oc.worktree_path_of(first)
        fix_commits = {}
        if self.state.previous_blocking:
            for r, p in self.state.worktree_paths.items():
                base = self.state.fix_round_base.get(r)
                if base:
                    fix_commits[p] = {"base": base, "log": fix_log(p, base)}
        repo_of = {p: r for r, p in self.state.worktree_paths.items()}
        env_lines = {p: _gate_env.export_lines(self.worktree_env(repo_of.get(p, ""), p))
                     for p in self.changed_by_wt}
        gate_commands = {}
        for path in self.changed_by_wt:
            gate_repo = repo_of.get(path, "")
            scoped = getattr(self.state, "integration_bases", {}).get(gate_repo, "")
            gate_commands[path] = audit_gate_command(path, gate_repo, self.root, task_base=scoped,
                                                       run_evidence=self.run_evidence_dir())
        spec = build_audit_spec(self.plan, self.changed_by_wt, self.ctx["reviewer_profile"],
                                audit_root, self.change, self.state.previous_blocking, fix_commits,
                                env_lines, gate_commands, owner_decisions=self.state.owner_decisions,
                                deferred_unrun=getattr(self.state, "deferred_unrun", None),
                                certification_deferred=getattr(self.state, "certification_deferred", None),
                                audit_base=_ready.base_commit(audit_root, self.base_ref(repo)),
                                project_briefs={p: self.project_brief(repo_of.get(p, "")) for p in self.changed_by_wt})
        try:
            task_id = oc.task_id_of(self.client.task_create(
                spec, "%s audit round %d" % (self.change, self.state.audit_rounds + 1), []))
            # Persisted before the start, with what reading the verdict needs: a kill mid-start
            # is adopted on resume instead of starting a second auditor.
            self.state.audit_starting = task_id
            self.state.audit_allowed = [list(m) for m in a.allowed]
            self.state.audit_requested, self.state.audit_identity = "%s/%s" % (a.agent, a.model), ""
            self.state.audit_start_basis = self.state.audit_basis
            self.state.audit_strict, self.state.audit_allowed = self.restriction(
                False, self.state.audit_allowed, self.state.audit_requested)
            self.state.audit_root = audit_root
            self.state.audit_baseline = _episode_stamp(_gate.latest_episode(audit_root, self.change))
            self.state.audit_guard_before = self.audit_guard_snapshot(repo)
            self.save()
            res = self.client.worker_start(task_id, worktree="id:%s" % first, agent=a.agent, model=a.model,
                                           timeout=START_TIMEOUT_SECONDS)
        except OrcaError as exc:
            if self.state.audit_starting:
                try:  # kept when not listed yet: the resume or the owner's retry looks again
                    if self.adopt_audit(keep=True):
                        return
                except OrcaError:
                    pass
            if is_transient(exc):
                raise  # Orca is restarting: run_ship waits, and the resume adopts or restarts the audit
            if a.agent not in self.state.audit_excluded:
                self.state.audit_excluded.append(a.agent)
            self.state.audit_basis = self.state.audit_basis.split(":")[0] + ":pending"
            self.state.pending_gates.append({
                "task_id": None, "kind": "setup", "message_id": "", "audit": "", "options": ["retry", "skip"],
                "question": "Orca could not start the audit on %s/%s: %s. Retry picks another reviewer when one "
                            "is free; skip ends the audit unapproved." % (a.agent, a.model, exc)})
            self.save()
            self.open_pending()
            return
        self.state.audit_starting = ""
        self.state.audit_dispatch = oc.dispatch_id_of(res)
        self.state.audit_started_at = 0.0
        launch = oc.effective_launch_of(res)
        agent, model = str(launch.get("agent") or ""), str(launch.get("model") or "")
        identity = quota.identity(self.state.audit_requested, agent, model)
        if identity == "substituted":
            self.say("Orca launched %s/%s for the audit, not %s/%s%s" % (
                agent or a.agent, model or "?", a.agent, a.model,
                " -- it also implemented part of this change" if agent in self.state.launched_agents else ""))
        if self.refused_auditor(agent or a.agent, model):
            return
        self.save()
        self.say("audit started on %s/%s in %s (%s); %s%s" % (
            agent or a.agent, model or (a.model if identity == "unverified" else "?"), audit_root,
            self.state.audit_dispatch, audit_words(self.state.audit_basis),
            "; model not verified: Orca did not report it" if identity == "unverified" else ""))

    def refused_auditor(self, agent: str, model: str) -> bool:
        """Stop the auditor just started or adopted when the configuration does not allow it."""
        excluded = agent in self.cfg.audit_exclude
        self.state.audit_strict, self.state.audit_allowed = self.restriction(
            self.state.audit_strict, self.state.audit_allowed, self.state.audit_requested)
        refused = excluded or not quota.authorized(self.state.audit_allowed, agent, model, self.state.audit_strict)
        self.state.audit_identity = "refused" if refused else quota.identity(self.state.audit_requested, agent, model)
        self.record([_events.launched("audit", "", self.state.audit_requested, "%s/%s" % (agent, model) if agent else "",
                                      self.state.audit_identity, attempt=self.state.audit_rounds + 1)])
        self.state.audit_basis = self.state.audit_start_basis  # this auditor's, not a later choice's
        if self.state.audit_identity == "substituted" and self.state.audit_basis:
            self.state.audit_basis = sd.audit_basis((agent or self.state.audit_requested.split("/")[0], model), self.state.changed_files, self.cfg,
                                                    self.state.audit_rounds > 0)
        if refused:
            self.refuse_excluded_auditor(agent, model, "ship.auditExclude" if excluded else "ship.models")
        return refused

    def refuse_excluded_auditor(self, agent: str, model: str, key: str = "ship.auditExclude") -> None:
        """Orca launched an auditor that `key` does not allow: stop it, and ask the owner."""
        dispatch = self.state.audit_dispatch
        try:
            self.client.worker_stop(dispatch)
        except OrcaError as exc:  # released below either way; its verdict is never read
            self.say("could not stop the excluded auditor %s: %s" % (dispatch, exc))
        self.release(dispatch)
        self.state.audit_dispatch, self.state.audit_started_at = "", 0.0
        self.state.audit_basis = self.state.audit_basis.split(":")[0] + ":pending"
        self.state.pending_gates.append({
            "task_id": None, "kind": "setup", "message_id": "", "audit": "", "options": ["retry", "skip"],
            "question": "Orca launched %s/%s for the audit, %s; Rein stopped it and will not read its verdict. "
                        "Retry starts the audit again (%s), or skip ends the audit unapproved." % (
                            agent or "an unknown agent", model or "?",
                            "a provider ship.auditExclude excludes (%s)" % ", ".join(self.cfg.audit_exclude)
                            if key == "ship.auditExclude" else refusal(self.state.audit_strict, model),
                            "ship.requireReportedModel stays as it was when `rein ship` started: restart it to change that"
                            if key != "ship.auditExclude" and self.state.audit_strict else
                            "change %s in flow.config.json first if needed; Rein reads it again" % key)})
        self.save()
        self.say("stopped the auditor %s: %s is %s" % (
            dispatch, agent, "not authorized (%s)" % refusal(self.state.audit_strict, model) if key == "ship.models"
            else "excluded by ship.auditExclude"))
        self.open_pending()

    def adopt_audit(self, rows=None, keep: bool = False) -> bool:
        """The audit's worker-start answer was lost: supervise the auditor Orca did start, if any.
        `keep`: as for `adopt_started`, a miss right after the error does not give up the intent."""
        row = self._started_row(self.state.audit_starting, rows)
        if row is None and keep:
            return False
        provider = str((((row or {}).get("projection") or {}).get("provider") or {}).get("id") or "")
        launched = self.launched_as(row, provider) if row is not None else (provider, "")
        self.state.audit_starting = ""
        if row is not None:
            self.state.audit_dispatch = str(row["dispatchId"])
            self.state.audit_started_at = 0.0
            self.say("adopted audit worker %s, started before the driver could record it" % self.state.audit_dispatch)
            if self.refused_auditor(*launched):
                return True
        self.save()
        return row is not None

    # -- events from Orca
    def apply_answers(self):
        """Resolve, as the coordinator, the gates the owner answered through `rein answer` (the mailbox)."""
        answers = ss.read_answers(self.root, self.change)
        for a in [a for a in answers if a["gate"] == ss.STOP_WAIT]:
            ss.drop_answer(self.root, self.change, a["gate"])
            kind, _, name = a["resolution"].partition(":")
            self.say("the owner stopped the automatic capacity wait (%s)" % (a["resolution"] or "all"))
            self.feed(sd.WaitCancelled(task_id=name if kind == "task" else "", repo=name if kind == "repo" else ""))
        answers = [a for a in answers if a["gate"] != ss.STOP_WAIT]
        if not answers:
            return
        try:
            pending = {g.get("id") for g in oc.gates_of(self.client.gate_list()) if g.get("status") == "pending"}
        except OrcaError as exc:
            if ("answers", "list") not in self.noted:
                self.noted.add(("answers", "list"))
                self.say("could not read the gates to apply queued answers, will retry: %s" % exc)
            return
        for a in answers:
            gid = a["gate"]
            if gid not in self.state.gates or gid not in pending:
                ss.drop_answer(self.root, self.change, gid)  # already resolved or not this run's
                if gid not in self.state.gates:
                    self.say("dropped a queued answer for %s: it is not an open gate of this run" % gid)
                continue
            try:
                self.client.gate_resolve(gid, a["resolution"])  # no --from: this terminal is the coordinator
            except OrcaError as exc:
                if (gid, "answer") not in self.noted:
                    self.noted.add((gid, "answer"))
                    self.say("could not apply the queued answer for %s, will retry: %s" % (gid, exc))
                continue
            ss.drop_answer(self.root, self.change, gid)

    def poll_gates(self):
        """Feed every newly resolved gate; True when one was, so the loop acts on it before it waits."""
        fed = False
        for g in oc.gates_of(self.client.gate_list()):
            gid = g.get("id")
            if g.get("status") == "resolved" and gid in self.state.gates and gid not in self.ignored:
                held = self.state.gates[gid]
                if (held.get("kind") == "setup" and held.get("task_id") is None
                        and g.get("resolution") == "retry"):
                    self.reload_audit_exclude()  # an audit retry: the owner may have changed it
                self.feed(sd.GateResolved(gid, str(g.get("resolution") or "")))
                fed = True
                if gid in self.state.gates:  # decide refused this resolution; do not replay it forever
                    self.ignored.add(gid)
        return fed

    def rows(self):
        res = self.client.worker_list(self.state.run_id)
        return [w for w in res.get("workers") or [] if isinstance(w, dict)]

    def handle_delivery(self, res):
        for m in oc.messages_of(res):
            payload = oc.payload_of(m)
            did = str(payload.get("dispatchId") or "")
            if m.get("type") == "worker_done":
                self.worker_done(did, str(payload.get("outcome") or ""))
            elif m.get("type") in ("question", "escalation"):
                did = did or next((str(r.get("dispatchId") or "") for r in self.rows()
                                   if r.get("agentTerminalHandle") == m.get("from_handle")), "")
                if did:
                    self.feed(self.question_event(did, str(m.get("id") or ""), str(m.get("body") or "")[:_TAIL],
                                                  m.get("type") == "question"))
        delivery = oc.delivery_id_of(res)
        if delivery:
            self.client.check(wait=False, ack=delivery)

    def question_event(self, dispatch_id: str, message_id: str, text: str, answerable: bool = True):
        """The `Question` event for a worker's message: its class (what it prefixed, else none), and,
        for an operational question of a task worker that the project brief answers exactly, the
        answer. An unclassified question, any other class, the auditor and an escalation are as they
        always were: the owner is asked."""
        qclass, rest = _brief.classify(text)
        if qclass == "operational" and answerable and dispatch_id != self.state.audit_dispatch:
            holder = sd._holder(self.state, dispatch_id)
            if holder is not None and holder.status == "running":
                try:
                    found = _brief.lookup(self.project_brief_for(holder.repo), rest)
                except Exception as exc:  # noqa: BLE001 -- a lookup that fails is a question for the owner
                    self.say("project brief lookup failed (%s): the owner is asked instead" % exc)
                    found = None
                if found:
                    return sd.Question(dispatch_id, message_id, text, qclass, *found)
        return sd.Question(dispatch_id, message_id, text, qclass)

    def worker_done(self, dispatch_id, outcome):
        if not dispatch_id:
            return
        if dispatch_id != self.state.audit_dispatch:
            self.feed(sd.WorkerDone(dispatch_id, outcome))
            return
        verdict = self.read_verdict(outcome)
        self.state.audit_dispatch = ""
        self.save()
        self.release(dispatch_id)
        self.feed(verdict)

    def read_verdict(self, outcome):
        changed = list(self.state.changed_files)
        audit_root = self.state.audit_root
        episode = _gate.latest_episode(audit_root, self.change) if audit_root else None
        if outcome != "succeeded" or episode is None or _episode_stamp(episode) == self.state.audit_baseline:
            return sd.AuditVerdict("NO_VERDICT", 1, changed,
                                   ["the audit worker ended (%s) without recording a review episode in %s"
                                    % (outcome or "?", audit_root or "(no audit worktree)")])
        findings = _gate.check_review(audit_root, self.change).get("findings") or []
        blocking = sum(1 for f in findings if f["severity"] == "BLOCKING")
        guard = self.audit_guard_verdict()
        if guard:
            self.state.audit_guard_held = copy.deepcopy(self.state.audit_guard_before)
            self.say("audit guard: %s" % "; ".join(guard)[:600])
            log = self.gate_log_path()
            if log:
                _gate_log.append(log, {"kind": "audit", "change": self.change, "exit": 1, "slots": [],
                                       "verdict": str(episode.get("verdict")), "guard": "; ".join(guard)[:600]})
        else:
            self.state.audit_guard_held = {}
        return sd.AuditVerdict(str(episode.get("verdict")), blocking, changed,
                               ["%s: %s" % (f["severity"], f["text"]) for f in findings], guard)

    def probe_audit(self):
        """Ask Orca about the audit worker; a finished one whose message we missed is read now."""
        did = self.state.audit_dispatch
        if not did:
            return
        outcome = settled_outcome(self.client.worker_show(did))
        if outcome is not None:
            self.worker_done(did, outcome)

    def settled_row(self, row):
        """`"succeeded"`/`"failed"` when a `worker-list` row clearly says how its worker ended, else None.

        Like `settled_outcome`, positive proof only: a terminal dispatch status
        without a clear outcome is not settled (the task timeout covers it).
        """
        outcome = (row.get("projection") or {}).get("outcome") or row.get("workerState")
        return outcome if outcome in ("succeeded", "failed") else None

    def lost_completions(self, rows):
        """`WorkerDone` events for tasks whose worker Orca reports settled but whose done we never folded in.

        A task is waiting for its worker when it is running, or gated on a
        question (a worker whose ask expired goes on and finishes). Positive
        evidence only: a live row, or a worker Orca cannot be asked about, is
        left alone. Feeding the event moves the task out of those states, so
        the next poll finds nothing to recover.
        """
        events = []
        for t in self.state.tasks.values():
            if not t.dispatch_id or not (t.status == "running" or sd.holds_question(self.state, t)):
                continue
            row = rows.get(t.dispatch_id)
            if row is not None:
                outcome = self.settled_row(row)
            else:
                # Not listed is not the same as exited: only Orca's word that it settled counts.
                try:
                    outcome = settled_outcome(self.client.worker_show(t.dispatch_id))
                except OrcaError as exc:
                    outcome = None
                    self.say("%s: cannot look up %s (%s)" % (t.id, t.dispatch_id, exc))
                if outcome is None and (t.dispatch_id, "unconfirmed") not in self.noted:
                    self.noted.add((t.dispatch_id, "unconfirmed"))
                    self.say("%s: %s is not in worker-list and Orca does not confirm it exited; "
                             "leaving it be (the task timeout covers it)" % (t.id, t.dispatch_id))
            if outcome is not None:
                events.append(sd.WorkerDone(t.dispatch_id, outcome))
        return events

    def idle_poll(self):
        rows = self.rows()
        recovered = set()
        for event in self.lost_completions({str(r.get("dispatchId")): r for r in rows}):
            recovered.add(event.dispatch_id)
            self.say("recovered a lost worker_done for %s (%s)" % (event.dispatch_id, event.outcome))
            self.feed(event)
        # After the feed above: a recovered task's worker is held by `gating`, or already released.
        held = {t.dispatch_id for t in self.state.tasks.values()
                if t.dispatch_id and t.status in ("running", "gating", "gated", sd.WAITING)}
        for row in rows:
            action = (row.get("projection") or {}).get("nextAction")
            kind = action.get("kind") if isinstance(action, dict) else ""
            did = str(row.get("dispatchId") or "")
            if not kind or kind == "none" or did == self.state.audit_dispatch or did in recovered:
                continue  # a recovered worker was already released by decide; `rows` is a stale snapshot
            if kind not in SAFE_NEXT_ACTIONS:
                if (did, kind) not in self.noted:  # never acted on: only release/retain run
                    self.noted.add((did, kind))
                    self.say("ignoring unknown nextAction %r for %s" % (kind, did))
            elif did not in held and action.get("argv") == ["orchestration", "worker-%s" % kind, "--dispatch", did]:
                try:
                    self.client.call(*action["argv"])
                except OrcaError as exc:
                    self.say("could not %s %s: %s" % (kind, did, exc))
                    continue
                self.say("%s %s" % (kind, did))
        self.probe_activity()
        self.probe_audit()

    # -- start, resume, loop, finish
    def setup(self):
        resumed = bool(self.state.run_id)
        if not self.state.launched_agents and self.state.implementer_agents:
            # A state from before launched agents were recorded: what was asked is all it knows.
            self.state.launched_agents = list(self.state.implementer_agents)
        if self.state.run_id:
            self.client.run_use(self.state.run_id)
        else:
            self.state.run_id = oc.run_id_of(self.client.run_create("rein ship %s" % self.change))
            self.save()
        self.record([_events.started(self.state, resumed, rein_version())])
        pending = [t for t in self.state.tasks.values() if not t.orca_task_id and t.status != "done"]
        while pending:
            ready = [t for t in pending if all(not self.state.tasks.get(d) or self.state.tasks[d].orca_task_id
                                               or self.state.tasks[d].status == "done" for d in t.deps)]
            for t in ready or pending:
                self.create_task(t)
                pending.remove(t)

    def requeue_orphans(self):
        """A task `gated` with no gate (open or queued) was left by an interrupted run: ask again.

        Only `gated` counts. A `failed` task is also what a skipped one looks
        like, and reopening those would undo the owner's decision.
        """
        covered = {g.get("task_id") for g in list(self.state.gates.values()) + self.state.pending_gates}
        for t in self.state.tasks.values():
            if t.status == "gated" and t.id not in covered:
                if (getattr(t, "admission_wait", None) or {}).get("gate") == "admission":
                    # It was waiting for execution capacity (its owner gate was lost): a wait again, never
                    # a "timeout" whose retry would start a new implementer. The clock re-checks the budget.
                    t.status = sd.WAITING
                    t.admission_wait = {k: v for k, v in t.admission_wait.items() if k != "gate"}
                    t.admission_wait["next_at"] = 0.0
                    self.say("%s: restored its capacity wait (no new worker)" % t.id)
                    continue
                if getattr(t, "check_blocked", ""):
                    self.state.pending_gates.append({
                        "task_id": t.id, "kind": "task_gate", "message_id": "",
                        "options": list(sd.CHECK_OPTIONS), "question": sd.check_blocked_question(t)})
                    continue
                if t.dispatch_id:
                    # A worker may still be running (a lost timeout or question): retry/skip must
                    # stop it and see proof of exit, exactly like a timeout gate.
                    kind, options = "timeout", ["retry", "skip"]
                    question = ("Task %s was waiting on a decision that was lost. retry = stop its worker, if any, and "
                                "start a fresh one; skip = fail the task." % t.id)
                elif t.human_review:
                    kind, options = "human_review", ["approve", "reject"]
                    question = "Task %s needs human review before it can be closed." % t.id
                else:
                    kind, options = "setup", ["retry", "skip"]
                    question = "Task %s was waiting on a decision that was lost. Retry it, or skip it?" % t.id
                self.state.pending_gates.append({
                    "task_id": t.id, "kind": kind, "message_id": "", "options": options, "question": question})
            if t.status == sd.LANDING and (t.landing or {}).get("blocked") and t.id not in covered:
                # Its question about a merge that could not be done was lost: the merge is tried again
                # (idempotent), and asks again if it still cannot be done.
                t.landing = {k: v for k, v in t.landing.items() if k != "blocked"}
                self.say("%s: its merge into the trunk is tried again (its question was lost)" % t.id)
        for repo, status in list(self.state.repo_gates.items()):
            if status == "admission" and not any(g.get("kind") == "admission" and g.get("repo") == repo
                                                 for g in list(self.state.gates.values()) + self.state.pending_gates):
                self.state.repo_gates[repo] = sd.WAITING  # its owner gate was lost: wait again
                self.state.repo_waits[repo] = dict(self.state.repo_waits.get(repo) or {}, next_at=0.0)
        if self.state.phase == "braked" and not any(
                g.get("kind") == "brake" for g in list(self.state.gates.values()) + self.state.pending_gates):
            self.state.pending_gates.append({
                "task_id": None, "kind": "brake", "message_id": "",
                "options": ["retry", "pause"],
                "question": "The run was braked on quota. Retry once quota frees up, or pause?"})
        self.save()

    def supersede_old_exhausted_gates(self):
        """An audit_exhausted gate opened by an older Rein offers only accept/reject. Stop tracking it
        (Orca may keep it pending; it is never resolved with a verdict) and queue one that offers "fix"."""
        olds = [gid for gid, g in self.state.gates.items() if g.get("kind") == "audit_exhausted"]
        if not olds:
            return
        try:
            listed = {g.get("id"): g for g in oc.gates_of(self.client.gate_list()) if isinstance(g, dict)}
        except OrcaError as exc:
            self.say("could not read the gates to check the audit gate, will retry on the next resume: %s" % exc)
            return
        for gid in olds:
            orca = listed.get(gid)
            if orca is None or orca.get("status") != "pending" or "fix" in (orca.get("options") or []):
                continue
            del self.state.gates[gid]
            self.state.pending_gates.append({
                "task_id": None, "kind": "audit_exhausted", "message_id": "", "audit": "",
                "options": ["fix", "accept", "reject"], "question": str(orca.get("question") or "")})
            self.say("replaced the old audit gate %s with one that also offers \"fix\"" % gid)
        self.save()

    def resume(self, owner_restart: bool = True):
        if owner_restart:  # running `rein ship` again is the owner asking to continue; an automatic resume keeps a pause
            self.state.paused = False
        self.supersede_old_exhausted_gates()
        self.requeue_orphans()
        self.open_pending()
        self.apply_answers()
        listed = self.rows()
        rows = {str(r.get("dispatchId")): r for r in listed}
        events = self.lost_completions(rows)
        for t in self.state.tasks.values():
            if t.status == "running" and not t.dispatch_id:
                if t.starting and self.adopt_started(t, listed):
                    continue  # killed mid-start: Orca did start it
                t.starting = ""
                t.status = "pending"  # decided but never started
            elif t.status == "gating":
                t.started_at = 0.0  # resumed mid-gate: the re-run gate gets a fresh budget
                events.append(sd.RunGate(t.id, t.type != "verification"))
        self.save()
        for e in events:
            if isinstance(e, sd.RunGate):
                self.feed_gate(e)
            else:
                self.feed(e)
        for repo, status in list(self.state.repo_gates.items()):
            if self.state.phase in ("verifying", "running", "fixing") and status == "running":
                red = self.state.repo_gate_reds.get(repo, "")
                recheck = tuple(_triage.failing_tests(red)[:sd.RECHECK_CAP]) if red else ()
                follow = self.execute(sd.RunRepoGate(repo, recheck) if recheck else sd._run_repo_gate(self.state, repo))
                if follow is not None:
                    self.feed(follow)
        if self.state.phase == "auditing" and self.state.audit_starting and not self.state.audit_dispatch:
            self.adopt_audit(listed)
        if self.state.phase == "auditing":
            if self.state.audit_dispatch:
                self.probe_audit()
            elif any(g.get("kind") in sd.AUDIT_HOLDS and g.get("task_id") is None
                     for g in list(self.state.gates.values()) + self.state.pending_gates):
                self.ring("waiting for the owner about the audit; not restarting it")
            else:
                self.feed_changes()

    def feed_gate(self, run_gate):
        verdict = self.execute(run_gate)
        if verdict is not None:
            self.feed(verdict)

    def feed_changes(self):
        event = self.compute_changes()
        if event is not None:
            self.feed(event)

    def loop(self):
        idle = 0
        while not self.finished:
            self.collect_gates()
            if self.finished:
                break
            self.open_pending()
            self.probe_blocked_starts()
            limits = self.limits()
            self.note_quota_before(limits)
            free, note = self.host_slots()
            self.feed(sd.Tick(self.clock(), limits, free, note))
            if self.finished:
                break
            if (getattr(self, "audit_host_wait", False) and self.state.phase == "auditing"
                    and not self.state.audit_dispatch and not self.state.audit_starting):
                self.audit_host_wait = False
                self.feed_changes()  # the audit was held for a host slot: ask again
                if self.finished:
                    break
            self.apply_answers()
            if self.poll_gates() and not self.finished:
                continue  # the owner's answer may free work: Tick before waiting for the next message
            if self.finished:
                break
            pool = getattr(self, "pool", None)
            if pool is not None and pool.busy():
                # A gate runs in the background: look at it often, and at Orca in between.
                if pool.wait(GATE_POLL_SECONDS):
                    continue
                res = self.client.check(wait=True, timeout_ms=GATE_WAIT_MS)
            else:
                res = self.client.check(wait=True, timeout_ms=WAIT_MS)
            if oc.messages_of(res):
                idle = 0
                self.handle_delivery(res)
            else:
                idle += 1
                if res.get("connectionLost"):
                    time.sleep(2)
                if idle >= IDLE_POLLS:
                    idle = 0
                    self.idle_poll()

    def land(self, a):
        """Merge a lane task's commits into its repo's trunk (lanes.land) and answer with `Landed`."""
        task = self.state.tasks.get(a.task_id)
        if task is None or task.status != sd.LANDING:
            return None
        if getattr(self, "dry_run", False):
            return sd.Landed(task.id, "merged", "dry run")
        trunk = self.state.worktree_paths.get(task.repo, "")
        lane = self.task_path(task)
        began = time.monotonic()
        known_head = (task.landing or {}).get("head", "")  # an interrupted merge's lane head: no lane needed
        if not trunk or not os.path.isdir(trunk) or not known_head and (not lane or not os.path.isdir(lane)):
            outcome, detail, ref = "blocked", "the trunk or the lane worktree of %s is missing" % task.repo, ""
        else:
            def record(journal):
                task.landing = journal
                self.save()  # before the trunk is touched: a resume can tell what happened
            outcome, detail, ref = _lanes.land(trunk, lane, task.lane_base, self.change, task.id,
                                               dict(task.landing or {}), record)
        self.say("%s lane %s -> %s trunk: %s%s" % (task.id, task.lane, task.repo, outcome,
                                                   " (%s)" % detail[:200] if detail else ""))
        log = self.gate_log_path()
        if log:
            _gate_log.append(log, {"kind": "landing", "change": self.change, "task": task.id, "repo": task.repo,
                                   "lane": task.lane, "outcome": outcome, "detail": detail[:600], "ref": ref,
                                   "seconds": round(time.monotonic() - began, 3)})
        return sd.Landed(task.id, outcome, detail, ref)

    def cleanup_lanes(self) -> None:
        """At the end of a run: remove each lane worktree no task holds any more. Commits not in the
        trunk's history are kept under a ref first; a lane with uncommitted files is left as it is."""
        trunk_heads = {}
        for repo, lanes in list((self.state.lanes or {}).items()):
            trunk = self.state.worktree_paths.get(repo, "")
            for name, rec in list(lanes.items()):
                if any(t.repo == repo and t.lane == name and t.status not in ("done", "failed")
                       for t in self.state.tasks.values()):
                    continue
                path = rec.get("path", "")
                try:
                    if path and os.path.isdir(path):
                        if _lanes.tracked_dirty(path) or _lanes.untracked(path):
                            self.retire_lane(repo, name, "it holds uncommitted files", remove=False)
                            continue
                        head = _lanes.head(path)
                        if trunk and os.path.isdir(trunk):
                            trunk_heads.setdefault(repo, _lanes.head(trunk))
                        if not _lanes.ancestor(path, head, trunk_heads.get(repo, "")):
                            self.say("%s lane %s: its unmerged commits are kept at %s"
                                     % (repo, name, _lanes.keep(path, self.change, name, head)))
                except _lanes.LaneError as exc:
                    self.retire_lane(repo, name, str(exc), remove=False)
                    continue
                self.retire_lane(repo, name, "the run is over", remove=True)

    def finish(self):
        self.restore_launch_profiles()  # the owner's own sessions in these worktrees get their settings back
        self.release_leases()
        if self.state.phase == "done" and not getattr(self, "dry_run", False):
            self.cleanup_lanes()
        skipped = {t.id for t in sd.skipped_fix_tasks(self.state)}
        # A fix task the owner skipped is not a failure once a later audit approves the change.
        tasks = [t for t in self.state.tasks.values() if t.id not in skipped]
        approved = self.state.audit_result == "approved"
        ok = all(t.status == "done" for t in tasks) and approved
        result = self.state.audit_result
        summary = "rein ship %s: %d/%d tasks done, audit %s" % (
            self.change, sum(t.status == "done" for t in tasks), len(tasks),
            "approved" if approved else ("%s (not approved)" % result if result else "not approved"))
        if not self.state.audit_reviewed and self.state.audit_start_basis:  # an earlier REIN kept neither
            summary += " (no reviewer's verdict taken)"
        elif self.state.audit_basis:
            summary += " (%s%s)" % (audit_words(self.state.audit_basis), {
                "unverified": "; its model was not verified", "substituted": "; Orca launched another one",
            }.get(self.state.audit_identity, ""))
        owed = {r: c for r, c in (getattr(self.state, "certification_deferred", None) or {}).items() if c}
        if owed:  # never passed here: the certification of each repo runs them
            summary += "; " + "; ".join("deferred to %s's certification (not yet passed): %s" % (r, " ; ".join(c))
                                        for r, c in sorted(owed.items()))
        unrun = {r: c for r, c in (getattr(self.state, "deferred_unrun", None) or {}).items() if c}
        if unrun:  # the owner skipped the repo gate: nothing ran them
            summary += "; " + "; ".join("deferred checks of %s NOT run (its gate was skipped): %s" % (r, " ; ".join(c))
                                        for r, c in sorted(unrun.items()))
        if skipped:
            summary += "; %d audit-fix task%s skipped by the owner (%s)" % (
                len(skipped), "" if len(skipped) == 1 else "s", ", ".join(sorted(skipped)))
        if not approved and result != "rejected" and self.state.previous_blocking:
            summary += "; the blocking findings of the last audit were NOT verified as fixed: %s" % (
                "; ".join(self.state.previous_blocking))[:600]
        if self.state.phase == "done":  # a paused run is not in review: it will be resumed
            for repo, wt in self.state.worktrees.items():
                try:
                    self.client.worktree_set("id:%s" % wt, workspace_status="in-review", comment=summary)
                except OrcaError as exc:
                    self.say("could not mark %s in-review: %s" % (repo, exc))
        else:
            self.say("stopped before the audit; re-run `rein ship %s` to continue" % self.change)
        self.ring(summary)
        delta = {}
        try:
            delta = quota.usage_delta(self.state.quota_before, self.limits())
            for provider, windows in delta.items():
                self.say("usage %s: %s" % (provider, ", ".join(
                    "%s %s" % (w, "n/a" if v is None else "%+g%%" % v) for w, v in windows.items())))
        except Exception as exc:  # best effort, never crash a finished run
            self.say("usage report unavailable: %s" % exc)
        self.token_report(delta)
        pending = []
        if ok:
            bindings = getattr(self.state, "integration_bases", {})
            for repo, path in self.state.worktree_paths.items():
                self.state.delivery_heads[repo] = head_sha(path) if os.path.isdir(path) else ""
                self.state.delivery_repos[repo] = {"state": "reviewed", "detail": "approved; no integration handoff"}
                base = bindings.get(repo)
                if not base:
                    continue
                review_root = self.state.audit_root or path
                # Every repo is handed off and reported, even after one that could not be.
                if _ready.enqueue(path, base, self.change, review_root,
                                  lambda text, repo=repo: self.say("%s: %s" % (repo, text))):
                    self.state.delivery_repos[repo] = {"state": "queued", "detail": "queued at base %s" % base[:12]}
                else:
                    self.state.delivery_repos[repo]["detail"] = "approved; the integration handoff is pending"
                    pending.append(repo)
            states = [r["state"] for r in self.state.delivery_repos.values()]
            self.state.delivery = _delivery.least(states) or self.state.delivery
            self.save()
        done = sum(t.status == "done" for t in tasks)
        self.record([_events.finished(done, len(tasks), result, self.state.delivery, delta)])
        if self.state.delivery:
            self.say("delivery: %s%s" % (_delivery.label(self.state.delivery),
                                         "; `rein ship %s --status` refreshes it" % self.change
                                         if _delivery.rank(self.state.delivery) < _delivery.rank("integrated") else ""))
        if pending:
            self.say("integration handoff pending for %s; the rest were handed off" % ", ".join(pending))
            return 126
        return 0 if ok else 1

    def token_report(self, delta=None):
        # Quota use is per provider for the whole run, so every repo's ledger row carries the same figures.
        used = {p: w for p, w in (delta or {}).items() if any(v is not None for v in w.values())}
        for repo, path in self.state.worktree_paths.items():
            try:
                folder = os.path.join(_tr.PROJECTS, re.sub(r"[^A-Za-z0-9]", "-", path))
                summary = _tr.summarize(folder) if os.path.isdir(folder) else {}
                if not summary.get("agents_counted"):
                    self.say("tokens: no Claude transcripts for %s" % path)
                    continue
                summary["wf_id"], summary["change"] = "ship-%s-%s" % (self.state.run_id, repo), self.change
                if used:
                    summary["quota"] = used
                recorded = _tr.append_to_ledger(summary, _tr.LEDGER_PATH)
                print(_tr.render_text(summary, recorded), flush=True)
            except Exception as exc:
                self.say("tokens: report for %s failed: %s" % (path, exc))


def stop_wait(root: str, change: str, task: str = "", repo: str = "", now: Callable[[], float] = time.time) -> int:
    """`rein ship <change> --stop-wait [--task T | --repo R]`: queue the control that stops the
    automatic capacity waits of a running driver; each one it names becomes the owner's admission
    gate (retry | skip), with what the wait saw."""
    root = os.path.abspath(root)
    if not os.path.exists(ss.state_path(root, change)):
        print("ship: no ship run for %r under %s" % (change, root))
        return 1
    resolution = "task:%s" % task if task else ("repo:%s" % repo if repo else "all")
    ss.write_answer(root, change, ss.STOP_WAIT, resolution, now())
    print("ship: queued: the driver stops the automatic capacity wait (%s) and asks you instead" % resolution)
    return 0


def _ancestor_of(path: str, ancestor: str, descendant: str) -> bool:
    try:
        proc = subprocess.run(["git", "-C", path, "merge-base", "--is-ancestor", ancestor, descendant],
                              capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0


def default_base_ref(path: str) -> tuple:
    """`(ref, why)`: the ref of the project's integration branch in the checkout `path`, for a repo Orca
    reports no worktreeBaseRef for; `("", why)` when it cannot be decided. Never a guessed branch."""
    if not path or not os.path.isdir(path):
        return "", "no checkout of the repo is known"
    decided = _ready.resolve_branch(path)
    return decided["ref"], ("" if decided["ref"] else decided["reason"])


def recorded_change_base(state, repo: str, path: str) -> str:
    """Where the change starts in `repo`, as the run recorded it: the oldest of `change_bases` and the
    gate bases of the repo's tasks -- the one every other is built on (a run upgraded mid-way recorded
    `change_bases` only at a later launch). With no such one, `change_bases`, else the first gate base in
    plan order. "" when the run recorded neither."""
    recorded = (getattr(state, "change_bases", None) or {}).get(repo, "")
    candidates = [recorded] if recorded else []
    for task in (state.tasks or {}).values():
        sha = getattr(task, "gate_base", "") or getattr(task, "launch_head", "")
        if getattr(task, "repo", "") == repo and sha and sha not in candidates:
            candidates.append(sha)
    if len(candidates) > 1 and path:
        for sha in candidates:
            if all(_ancestor_of(path, sha, other) for other in candidates if other != sha):
                return sha
    return candidates[0] if candidates else ""


def change_commits(path: str, base: str, head: str):
    """The non-merge commits on the first-parent line from `base` to `head`: what the change itself
    committed (a worker that only pulled the integration branch committed none). None when git cannot say."""
    try:
        proc = subprocess.run(["git", "-C", path, "rev-list", "--no-merges", "--first-parent",
                               "%s..%s" % (base, head), "--"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return [line for line in proc.stdout.splitlines() if line.strip()]


def delivery_status(root: str, change: str, client=None, driver_alive=None) -> int:
    """`rein ship <change> --status`: where the change is now (delivery.py), per repo. Asks the
    project's queue (`<integrationReady> status <change>`), else proves integration by ancestry in
    origin/<integration branch>; never calls an approval or a queue entry integrated. The ship state
    is updated only when no driver runs it."""
    root = os.path.abspath(root)
    path = ss.state_path(root, change)
    try:
        state = ss.load(path)
    except ss.ShipStateCorrupt as exc:
        print("ship: %s" % exc)
        return 1
    if state is None:
        print("ship: no ship run for %r under %s" % (change, root))
        return 1
    checkouts, base_refs = {}, {}
    if client is not None:
        try:
            listed = [r for r in client.repo_list().get("repos") or [] if isinstance(r, dict)]
            checkouts = {r.get("displayName"): str(r.get("path") or "") for r in listed}
            base_refs = {r.get("displayName"): str(r.get("worktreeBaseRef") or "") for r in listed}
        except OrcaError:
            checkouts = {}
    approved = state.audit_result == "approved"
    floor = state.delivery or ("implemented" if sd._all_done(state) else "")
    lines = []
    for repo, wt in sorted(state.worktree_paths.items()):
        here = wt if wt and os.path.isdir(wt) else checkouts.get(repo, "")
        # The commits the run ended with, not whatever the worktree holds now (it may have been reset
        # or moved on since); the live HEAD only for a run that has not recorded its end.
        recorded = state.delivery_heads.get(repo, "")
        head = recorded or (head_sha(wt) if wt and os.path.isdir(wt) else "")
        repo_floor = (state.delivery_repos.get(repo) or {}).get("state") or floor
        if not here or not head:
            lines.append((repo, repo_floor, "no checkout or commit to check (the worktree is gone and Orca "
                                            "names no checkout)"))
            continue
        # The base the run recorded, never the live base ref alone: once the change is integrated,
        # that ref contains the head and the check below could never pass.
        change_base = (recorded_change_base(state, repo, here) or state.integration_bases.get(repo, "")
                       or _ready.base_commit(here, base_refs.get(repo) or default_base_ref(here)[0]))
        if change_base and _ready.base_commit(here, head) == _ready.base_commit(here, change_base):
            lines.append((repo, repo_floor, "the recorded head %s is the change's base: no commit of the "
                                            "change to prove integrated" % head[:12]))
            continue
        if change_base and change_commits(here, change_base, head) == []:
            lines.append((repo, repo_floor, "no commit of the change between its base %s and the recorded head "
                                            "%s (only merges on its first-parent line): nothing to prove "
                                            "integrated" % (change_base[:12], head[:12])))
            continue
        base = state.integration_bases.get(repo, "") if approved else ""
        found, detail = _delivery.repo_delivery(here, head, base, change, repo_floor)
        lines.append((repo, found, detail))
    overall = _delivery.least([s for _r, s, _d in lines]) or floor
    note = "" if approved or _delivery.rank(overall) < _delivery.rank("integrated") else         " (audit %s)" % (state.audit_result or "not approved")
    print("delivery %s: %s%s" % (change, _delivery.label(overall), note))
    for repo, found, detail in lines:
        print("  %s: %s -- %s" % (repo, found or "unknown", detail))
    alive = driver_alive if driver_alive is not None else (lambda c: _watch.driver_alive(c, root=root))
    if state.phase == "done" and not alive(change):
        if overall and overall != state.delivery:
            _events.append(state.run_id, time.time(), [{"event": "delivery", "state": overall}])
        state.delivery = overall
        for repo, found, detail in lines:
            state.delivery_repos[repo] = {"state": found, "detail": detail[:300]}
        ss.save(state, path)
    return 0


def ship_tab_title(change: str) -> str:
    return "rein ship %s" % change


def detach_ship(root: str, change: str, client: OrcaClient, *, override: tuple | None = None,
                allow_temp_root: bool = False) -> int:
    """Open a new Orca terminal in the plan repo that runs `rein ship <change>`, then return.

    Plan errors surface here (exit 126) before any terminal exists, and a live
    tab for the same change in the same worktree refuses (exit 1) so a second
    driver is never started. Starting nothing but the terminal: the loop runs there.
    """
    root = os.path.abspath(root)
    _, errors = preflight(root, change, client, {}, terminal_required=False)
    if errors:
        for e in errors:
            print("ship: preflight: %s" % e)
        return 126
    title = ship_tab_title(change)
    try:
        for t in oc.terminals_of(client.terminal_list("path:%s" % root)):
            same_tree = os.path.realpath(str(t.get("worktreePath") or "")) == os.path.realpath(root)
            if t.get("title") == title and same_tree and t.get("connected") is not False:
                print("ship: a '%s' tab already exists in %s; if its run finished, close that tab and try again"
                      % (title, root))
                return 1
        # Not a bare `rein`: it may not be on PATH in the new tab. This interpreter and checkout always work.
        argv = [sys.executable, BIN, "ship", change, "--root", root]
        if override:
            argv += ["--agent", override[0], "--model", override[1]]
        if allow_temp_root:  # the owner already accepted it for this run
            argv.append("--allow-temp-root")
        handle = oc.terminal_handle_of(client.terminal_create(
            "path:%s" % root, title, shlex.join(argv)))
    except OrcaError as exc:
        print("ship: could not open the Orca tab (%s)" % exc)
        return 1
    print("terminal: %s" % (handle or "(no handle reported)"))
    print("rein ship is running in the Orca tab '%s'; it needs no supervising agent. `rein watch %s --root %s` "
          "waits without model turns and exits on a question or the end; questions stay pending until answered."
          % (title, change, shlex.quote(root)))
    return 0


LANE_FAILURES = 3  # lanes that could not be prepared for one task before it runs on the trunk instead
START_TIMEOUT_SECONDS = 1800  # one worker-start, `--setup run` included; a hung CLI must not hang the driver
RESUME_POLL_SECONDS = 5
RESUME_WAIT_SECONDS = 600
RESUME_MAX = 3  # automatic resumes per incident
RESUME_INCIDENT_SECONDS = 1800  # a restart this long after the last resume is a new incident
STATUS_TIMEOUT_SECONDS = 15  # one `orca status` during the wait; a hung CLI counts as not back yet


def is_transient(exc: OrcaError) -> bool:
    """An Orca restart (auto-update, crash) looks like a closed connection or a missing runtime."""
    return (exc.code in ("runtime_unavailable", "unavailable")
            or (exc.code.startswith("exit_") and "connection" in exc.message.lower()))


def _wait_for_orca(client: OrcaClient, clock: Callable[[], float], sleep: Callable[[float], None]) -> bool:
    deadline = clock() + RESUME_WAIT_SECONDS
    while True:
        try:
            client.status(timeout=STATUS_TIMEOUT_SECONDS)
            return True
        except OrcaError:
            pass
        if clock() >= deadline:
            return False
        sleep(RESUME_POLL_SECONDS)


def run_ship(root: str, change: str, client: OrcaClient, gate_runner: Callable, *, env: dict,
             clock: Callable[[], float], dry_run: bool = False, override: tuple | None = None,
             state_path: str = "", sleep: Callable[[float], None] = time.sleep) -> int:
    ctx, errors = preflight(root, change, client, env)
    if errors:
        for e in errors:
            print("ship: preflight: %s" % e)
        return 126
    ctx["cfg"].override = override
    spath = state_path or ss.state_path(ctx["root"], change)
    plan = ctx["plan"]
    pool = None if dry_run else GatePool()  # gates run off the driver loop; it outlives a resume
    try:
        return _run_ship_loop(ctx, change, client, gate_runner, clock, dry_run, spath, plan, sleep, pool)
    finally:
        if pool is not None:
            pool.shutdown()


def _run_ship_loop(ctx, change, client, gate_runner, clock, dry_run, spath, plan, sleep, pool) -> int:
    resumes, last_resume, auto = 0, None, False
    while True:
        try:
            state = None if dry_run else ss.load(spath)
        except ss.ShipStateCorrupt as exc:
            print("ship: %s" % exc)
            return 126
        if state is not None and state.change != change:
            print("ship: %s belongs to change %r, not %r; move it aside or ship that change"
                  % (spath, state.change, change))
            return 126
        if state is None:
            state = ss.from_plan(plan, ctx["default_repo"], change)
        else:
            ss.reconcile(state, plan, ctx["default_repo"])
        state.driver_pid = os.getpid()  # `rein watch` / `rein done` tell this driver is alive by it
        driver = _Driver(ctx, state, client, gate_runner, clock, spath, dry_run, pool)
        try:
            driver.setup()
            driver.sync_leases()  # live workers a resumed run already has are counted at once
            if dry_run:
                driver.feed(sd.Tick(clock(), driver.limits()))
                driver.say("dry run: stopped after the first dispatch round; nothing was saved or gated")
                return 0
            if state.phase == "done":
                driver.finished = True
            else:
                driver.resume(owner_restart=not auto)
            driver.loop()
            return driver.finish()
        except OrcaError as exc:
            driver.save()
            if last_resume is not None and clock() - last_resume > RESUME_INCIDENT_SECONDS:
                resumes = 0  # the last restart was recovered long ago: this is a new incident
            if not dry_run and is_transient(exc) and resumes < RESUME_MAX:
                print("ship: Orca is restarting (%s); waiting to resume…" % exc.code, flush=True)
                if _wait_for_orca(client, clock, sleep):
                    resumes, last_resume, auto = resumes + 1, clock(), True
                    print("ship: Orca is back; resuming", flush=True)
                    continue
            print("ship: Orca failed (%s); state saved, re-run `rein ship %s` to resume" % (exc, change))
            return 126
        finally:
            driver.release_leases()  # a resume re-records the live ones (sync_leases after setup)
