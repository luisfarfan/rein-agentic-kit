"""The standing project brief: what the project already declares, said to every worker once.

Workers kept asking what the project knows (how to run the tests, which branch is the integration
branch, which rule files bind them): 46% of the 65 free-text questions measured were environment or
tooling. This module builds a short, deterministic section from facts that exist already -- the
resolved commands (`detect.resolve`), the integration branch, the environment lines the driver
passes, and the agent rule files in the repo -- and answers the one kind of question the brief
settles exactly. Core: it imports no driver module; the Ship and Quick drivers call it.

Nothing is invented. A fact the project does not declare is left out, and a project that declares
nothing gets no section at all (`render` returns []). `lookup` answers only a question that, once
normalised, is one of a few canonical phrasings of a declared fact; anything else is the owner's.
"""

from __future__ import annotations

import os
import re
import subprocess
import unicodedata

import detect as _detect
import integration_ready as _ready

MAX_LINES = 40         # the whole section, header included
INLINE_CAP = 300       # a command longer than this is named, never cut: a half command misleads
NAMES_CAP = 12         # rule files named per line
FIELD_CAP = 120        # a branch, a source or a file name longer than this is left out of the brief
RULE_SCAN_CAP = 60     # files read from a rules folder
SLOTS = ("install", "test", "testOne", "lint", "typecheck", "build")
RULE_FILES = ("AGENTS.md", "CLAUDE.md", ".claude/CLAUDE.md", "GEMINI.md", "CLAUDE.local.md",
              ".github/copilot-instructions.md", ".cursorrules")
RULE_DIRS = (".claude/rules", ".cursor/rules")
CLASSES = ("operational", "scope", "product")
HEADER = "Project brief (what this project declares; binding. Do not ask the owner for what is here):"

_CLASS = re.compile(r"^\s*(?:[\[(]\s*(operational|scope|product)\s*[\])]\s*[:\-—]?"
                    r"|(operational|scope|product)\s*[:\-—])\s*(.*)$", re.IGNORECASE | re.DOTALL)


def _git(root: str, *args: str) -> tuple:
    try:
        proc = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return 1, ""
    return proc.returncode, proc.stdout


def _inline(value) -> str:
    """The command as one line, or "" when it cannot be said whole (empty, multi-line, too long)."""
    if not isinstance(value, str):
        return ""
    value = value.strip()
    if not value or "\n" in value or len(value) > INLINE_CAP:
        return ""
    return value


def _short(value) -> str:
    return value if isinstance(value, str) and value.strip() and len(value) <= FIELD_CAP and "\n" not in value else ""


def rule_files(root: str, ref: str = "") -> list:
    """`[{"path", "reaches"}]` for the agent rule files of a checkout, sorted by path.

    `reaches` is True when the file is committed at `ref` (a worker's worktree is a checkout of it:
    what is untracked or ignored in the owner's checkout is not there), False when it exists only
    in the checkout, and None when git cannot say. `ref` that does not resolve falls back to HEAD."""
    root = os.path.abspath(root)
    local = set()
    for name in RULE_FILES:
        if os.path.isfile(os.path.join(root, name)):
            local.add(name)
    for folder in RULE_DIRS:
        base = os.path.join(root, folder)
        seen = 0
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames.sort()
            for fname in sorted(filenames):
                if seen >= RULE_SCAN_CAP:
                    break
                seen += 1
                local.add(os.path.relpath(os.path.join(dirpath, fname), root).replace(os.sep, "/"))
    target = "HEAD"
    if ref:
        code, _ = _git(root, "rev-parse", "--verify", "-q", ref + "^{commit}")
        target = ref if code == 0 else "HEAD"
    code, listed = _git(root, "ls-tree", "-r", "--name-only", target, "--", *RULE_FILES, *RULE_DIRS)
    known = code == 0
    committed = {line for line in listed.splitlines() if line}
    names = sorted(local | committed)
    return [{"path": n, "reaches": (n in committed) if known else None} for n in names]


def gather(root: str, integration: str = "", env_lines=(), ref: str = "", integration_source: str = "") -> dict:
    """The project's declared facts, as a plain dict. Reads defensively: whatever is absent or not
    the expected shape is left out. `integration` is the branch the caller knows; the config's
    `worktree.baseBranch` stands in when it gives none; `integration_source` says where the caller
    read it. `ref` is where a worker's worktree starts."""
    try:
        resolved = _detect.resolve(root)
    except Exception:  # noqa: BLE001 -- an unreadable project declares nothing; it never stops a dispatch
        resolved = {}
    resolved = resolved if isinstance(resolved, dict) else {}
    commands = resolved.get("commands") if isinstance(resolved.get("commands"), dict) else {}
    sources = resolved.get("commandSources") if isinstance(resolved.get("commandSources"), dict) else {}
    facts = {"commands": {}, "integration": "", "integrationSource": "", "env": [], "rules": []}
    for slot in SLOTS:
        raw = commands.get(slot)
        if isinstance(raw, str) and raw.strip():
            facts["commands"][slot] = {"cmd": raw.strip(), "source": str(sources.get(slot) or "")}
    worktree = resolved.get("worktree") if isinstance(resolved.get("worktree"), dict) else {}
    branch, how = integration or "", integration_source
    if not branch:
        # The one rule every caller shares; a branch it cannot decide (or finds ambiguous) is left out.
        try:
            decided = _ready.resolve_branch(root, resolved.get("gate") and {"gate": resolved["gate"]} or {},
                                            with_ref=False)
        except Exception:  # noqa: BLE001
            decided = {}
        branch = decided.get("name") or ""
        how = "integration_ready.resolve_branch (%s)" % decided.get("source") if branch else ""
        if not branch and decided.get("source") != "ambiguous":
            branch, how = worktree.get("baseBranch") or "", "flow.config.json worktree.baseBranch"
    facts["integration"] = branch.strip() if isinstance(branch, str) else ""
    if facts["integration"]:
        facts["integrationSource"] = how
    facts["env"] = [str(x) for x in env_lines or () if str(x).strip()]
    try:
        facts["rules"] = rule_files(root, ref)
    except Exception:  # noqa: BLE001
        facts["rules"] = []
    return facts


def _names(paths: list) -> str:
    shown = paths[:NAMES_CAP]
    more = len(paths) - len(shown)
    return ", ".join(shown) + (" (+%d more)" % more if more > 0 else "")


def render(facts: dict) -> list:
    """The brief's lines: [] when the project declares nothing, else at most MAX_LINES, in a fixed order."""
    facts = facts if isinstance(facts, dict) else {}
    body = []
    if _short(facts.get("integration")):
        body.append("Integration branch: %s" % facts["integration"])
    if facts.get("env"):
        body.append("Test environment: declared (`gate.env`); run the environment line this message gives "
                    "before any test command.")
    commands = facts.get("commands") if isinstance(facts.get("commands"), dict) else {}
    lines = []
    for slot in SLOTS:
        entry = commands.get(slot)
        if not isinstance(entry, dict):
            continue
        cmd, source = _inline(entry.get("cmd")), _short(entry.get("source"))
        tag = " [%s]" % source if source else ""
        if not cmd:
            lines.append("- %s: (too long to show; read it from the project's config)%s" % (slot, tag))
        elif slot == "testOne":
            hint = " (runs one test: put it where {target} is)" if "{target}" in cmd else " (runs one test)"
            lines.append("- testOne: `%s`%s%s" % (cmd, hint, tag))
        else:
            lines.append("- %s: `%s`%s" % (slot, cmd, tag))
    if lines:
        body += ["Commands:"] + lines
    rules = [r for r in facts.get("rules") or [] if isinstance(r, dict) and _short(r.get("path"))]
    here = [r["path"] for r in rules if r.get("reaches") is not False]
    local = [r["path"] for r in rules if r.get("reaches") is False]
    if here:
        body.append("Rule files (binding; read them before editing): %s" % _names(here))
    if local:
        body.append("Not in your worktree (they exist only, uncommitted, in the owner's checkout): %s. "
                    "Do not assume what they say; ask a `scope:` or `product:` question if it matters."
                    % _names(local))
    if not body:
        return []
    out = [HEADER] + body
    if len(out) > MAX_LINES:
        out = out[:MAX_LINES - 1] + ["(brief cut at %d lines)" % MAX_LINES]
    return out


# --- the question class and the one lookup the brief answers ------------------------------------

def classify(text: str) -> tuple:
    """`(class, question)`: the class the worker prefixed (`operational: ...`, `[scope] ...`) and the
    question without it. Anything else is `("", text)` -- unclassified, and handled as it always was."""
    match = _CLASS.match(text or "")
    if not match:
        return "", text or ""
    return (match.group(1) or match.group(2)).lower(), match.group(3).strip()


def _norm(text: str) -> str:
    folded = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii").lower()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", folded).split())


_PHRASES = {
    "test": ("what is the test command", "which command runs the tests", "what command runs the tests",
             "how do i run the tests", "how do i run tests", "how are the tests run"),
    "testOne": ("how do i run one test", "how do i run a single test", "how do i run a single test file",
                "which command runs one test", "what is the testone command"),
    "lint": ("what is the lint command", "how do i run lint", "how do i run the linter",
             "which command runs the linter"),
    "typecheck": ("what is the typecheck command", "how do i run the typecheck", "how do i typecheck",
                  "which command runs the typecheck"),
    "build": ("what is the build command", "how do i build", "how do i run the build",
              "which command builds the project"),
    "install": ("what is the install command", "how do i install dependencies",
                "which command installs dependencies", "how do i install the dependencies"),
}
_FACT_PHRASES = {
    "integration": ("what is the integration branch", "which branch is the integration branch",
                    "what is the base branch"),
    "env": ("how do i set the test environment", "what is the test environment",
            "which environment do the tests need", "what environment do i need for the tests"),
}
_LOOKUP = {_norm(p): key for table in (_PHRASES, _FACT_PHRASES) for key, ps in table.items() for p in ps}


def _source_label(source: str, key: str) -> str:
    if source == "flow.config.json":
        return "flow.config.json commands.%s" % key
    return "%s (%s)" % (key, source or "autodetect")


def lookup(facts: dict, question: str) -> tuple:
    """`(reply, source, fact)` when `question` (class already removed) is exactly a canonical phrasing of a
    declared fact, else None. Never a guess: a question with anything extra, or a fact the project
    does not declare (or cannot be shown whole), is None and goes to the owner."""
    key = _LOOKUP.get(_norm(question))
    facts = facts if isinstance(facts, dict) else {}
    if key is None:
        return None
    if key == "integration":
        branch = str(facts.get("integration") or "").strip()
        if not branch:
            return None
        return ("From the project brief: the integration branch is `%s`." % branch,
                str(facts.get("integrationSource") or "integration branch"), key)
    if key == "env":
        env = [e for e in facts.get("env") or () if isinstance(e, str) and e.strip()]
        if not env:
            return None
        return ("From the project brief: run `%s` in your shell before any test command (in the same command "
                "when your shell does not keep variables); every test you run must use it." % " && ".join(env),
                "gate.env", key)
    entry = (facts.get("commands") or {}).get(key)
    cmd = _inline(entry.get("cmd")) if isinstance(entry, dict) else ""
    if not cmd:
        return None
    extra = " Put the test in place of {target}." if key == "testOne" and "{target}" in cmd else ""
    label = _source_label(str(entry.get("source") or ""), key)
    return ("From the project brief (%s): the %s command is `%s`.%s" % (label, key, cmd, extra), label, key)
