"""One definition of risk, used by `rein status`, `rein plan --check`, Quick and Ship.

A change is risky when the plan declares `Risk` on any task, OR a file changed since the base (or a
`Paths:` glob of a task) falls in a path class built from the `Risk` vocabulary. The classes match
file names as well as directories, by word, on NFKC-casefolded segments: `src/authz/policy.py`,
`src/permissions.py`, `db/schema.sql` and `api/openapi.yaml` are risky; `author.py` and `block.py`
are not. `pipeline` is matched by path shape (CI, hooks, flow.config.json, Dockerfile, `*.tf`). The project's `review.riskyPaths` globs ADD to the classes; an empty list removes nothing.

`review.required` (`risk` | `always` | `never`) says whether `rein status` demands a review. Policy is
read from the base, never from the change that asks for the waiver (`base_config`); any difference in
flow.config.json between the base and the working tree (`config_changes`) makes the review required.
A malformed value is a configuration error, never an ignored key: callers turn it into exit 126.
Pure except `base_config`, which asks git.
"""

from __future__ import annotations

import json
import os
import re
import unicodedata

import gitcmd
import plan as _plan

MODES = ("risk", "always", "never")
DEFAULT = "risk"
VOCABULARY = ("money", "persistence", "permissions", "concurrency", "contract", "irreversible", "pipeline")

# class -> (words a path part must equal (or equal in the plural), stems it may start with)
_CLASSES = {
    "permissions": (("auth", "authn", "authz", "perm", "permission", "acl", "rbac", "session", "token",
                     "secret", "credential", "oauth", "login", "password", "passwd", "jwt", "security",
                     "crypto", "sso", "saml"), ("authoriz", "authenticat", "credential")),
    "money": (("payment", "billing", "invoice", "charge", "refund", "price", "ledger", "stripe", "paypal",
               "checkout", "payout", "wallet", "tax"), ()),
    "persistence": (("migration", "schema", "alembic", "prisma", "sql"), ("migrat",)),
    "concurrency": (("lock", "mutex", "queue", "worker"), ("concurren",)),
    "contract": (("openapi", "swagger", "proto", "graphql", "contract"), ()),
}
_CAMEL = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+")
_LOCKFILE = re.compile(r"(^|[-_.])lock(\.json|\.ya?ml|\.toml)?$", re.IGNORECASE)


def _segments(path: str) -> list:
    """The path's segments in compatibility form (NFKC: a full-width `ａｕｔｈ` is `auth`), case kept."""
    return [part for part in re.split(r"[/\\]", unicodedata.normalize("NFKC", str(path or ""))) if part]


def _words(path: str) -> set:
    """The case-folded words of a path: every segment split on punctuation, and again on case
    (`authService.ts` -> authservice, auth, service, ts). A lockfile's own `lock` is not a word."""
    words = set()
    for part in _segments(path):
        for chunk in re.split(r"[^A-Za-z0-9]+", part):
            if chunk and not (chunk.casefold() == "lock" and _LOCKFILE.search(part)):
                words.add(chunk.casefold())
                words.update(w.casefold() for w in _CAMEL.findall(chunk))
    return words


def _is_pipeline(path: str) -> bool:
    """Whether a path is what builds, checks or ships the project: CI definitions, commit hooks, REIN's own
    policy file, container and infrastructure definitions."""
    parts = [p.casefold() for p in _segments(path)]
    for i, part in enumerate(parts):
        if ((part == ".github" and parts[i + 1:i + 2] == ["workflows"]) or part in (".circleci", ".husky", ".lefthook")
                or part.startswith((".gitlab-ci", "lefthook.", ".lefthook.", ".pre-commit-config", "jenkinsfile",
                                    "dockerfile"))
                or part == "flow.config.json" or part.endswith((".tf", ".tfvars", ".dockerfile"))):
            return True
    return False


def classes_of(path: str) -> list:
    """The risk classes a file path falls in (`[]` when none)."""
    words = _words(path)
    out = []
    for name, (exact, stems) in _CLASSES.items():
        if any(w in exact or (w.endswith("s") and w[:-1] in exact) or (w.endswith("es") and w[:-2] in exact)
               or any(w.startswith(s) for s in stems) for w in words):
            out.append(name)
    return out + (["pipeline"] if _is_pipeline(path) else [])


def glob_classes(glob: str) -> list:
    """The risk classes a `Paths:` glob names (`auth/**`, `**/payments/*.py`)."""
    return classes_of(re.sub(r"[*?{}\[\],!]+", "/", str(glob or "")))


def risky_files(files, extra=()) -> list:
    """`[(file, classes)]` of the files that are risky: a path class, or a project `review.riskyPaths` glob."""
    out = []
    for name in files or ():
        found = classes_of(name)
        if not found and any(_plan.glob_covers(g, name) for g in extra or ()):
            found = ["review.riskyPaths"]
        if found:
            out.append((name, found))
    return out


def is_risky(files, extra=()) -> bool:
    return bool(risky_files(files, extra))


# ------------------------------------------------------------------ policy --


def read(cfg: dict) -> dict:
    """`{"mode", "extra", "declared", "errors"}` of a (resolved or raw) config; an absent key reads as `risk`."""
    block = (cfg or {}).get("review")
    errors: list = []
    out = {"mode": DEFAULT, "extra": [], "declared": False, "errors": errors}
    if block is None:
        return out
    if not isinstance(block, dict):
        errors.append("review must be an object, got %s" % type(block).__name__)
        return out
    if "required" in block:
        out["declared"] = True
        if block["required"] in MODES:
            out["mode"] = block["required"]
        else:
            errors.append("review.required must be one of %s, got %r" % (", ".join(MODES), block["required"]))
    if "riskyPaths" in block:
        paths = block["riskyPaths"]
        if isinstance(paths, list) and all(isinstance(p, str) and p.strip() for p in paths):
            out["extra"] = [p.strip() for p in paths]
        else:
            errors.append("review.riskyPaths must be a list of path globs")
    return out


def errors(cfg: dict) -> list:
    return read(cfg)["errors"]


def base_config(root: str, base: str):
    """flow.config.json as the commit `base` has it: a dict ({} when the commit has none), or None when it
    cannot be read or parsed. The change under judgement does not get to write its own policy."""
    code, text = gitcmd.run(root, "show", "%s:./flow.config.json" % base)
    if code != 0:
        return {}
    try:
        value = json.loads(text)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def work_config(root: str) -> dict:
    """flow.config.json of the working tree ({} when absent or unreadable)."""
    try:
        with open(os.path.join(root, "flow.config.json"), encoding="utf-8") as fh:
            value = json.load(fh)
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def config_changes(base_cfg: dict, work_cfg: dict) -> list:
    """The keys (`commands.test`, `gate.alwaysRun`, `review.required`...) the working tree's flow.config.json
    sets differently from the base's: every one of them is policy the change would be judged by."""
    base_cfg, work_cfg = base_cfg or {}, work_cfg or {}
    out = []
    for key in sorted(set(base_cfg) | set(work_cfg)):
        old, new = base_cfg.get(key), work_cfg.get(key)
        if old == new:
            continue
        if isinstance(old or {}, dict) and isinstance(new or {}, dict):
            old, new = old or {}, new or {}
            out += ["%s.%s" % (key, sub) for sub in sorted(set(old) | set(new)) if old.get(sub) != new.get(sub)]
        else:
            out.append(key)
    return out


# -------------------------------------------------------------------- plan --


def plan_risk(doc: dict) -> dict:
    """What a read plan says about risk: the tasks that declare `Risk` tokens (`declared`), the tasks that
    wrote `Risk: none` (`waived`), and the plan `Paths:` globs of tasks with neither that name a risk class."""
    declared, waived, paths = [], [], []
    for task in doc.get("tasks") or []:
        tid = task.get("id") or "?"
        if task.get("risk"):
            declared.append(tid)
        elif task.get("riskDeclared"):
            waived.append(tid)
        else:
            paths += [(tid, g) for g in _plan.split_paths(task.get("paths")) if glob_classes(g)]
    return {"declared": declared, "waived": waived, "paths": paths}


_FIELD_LIKE = re.compile(r"^[*_`\s]*(?:risks?|riesgos?)[*_`\s]*(?::|[-–—]\s)", re.IGNORECASE)
_ACCEPTANCE = re.compile(r"^[*_`\s]*(?:acceptance(?: criteria)?|criteria)[*_`\s]*:", re.IGNORECASE)


def lint(text: str) -> list:
    """`[(task id, what is wrong)]` for a task-level line that looks like `Risk` and is not read as one:
    `Risks:`, `Risk -`, `**Risk**:`, `Riesgo:`, or `Risk:` nested under `Acceptance`, which is a criterion."""
    found, task_id, task_indent, acceptance = [], "", 0, None
    for raw in (text or "").splitlines():
        m = _plan.TASK_RE.match(raw)
        if m:
            ident = _plan.ID_RE.match(m.group(3).strip())
            task_id, task_indent, acceptance = (ident.group(1).upper() if ident else "?"), len(m.group(1)), None
            continue
        b = _plan.BULLET_RE.match(raw)
        if not task_id or not b or len(b.group(1)) <= task_indent:
            continue
        indent, body = len(b.group(1)), b.group(2)
        if acceptance is not None and indent <= acceptance:
            acceptance = None
        if acceptance is None and _ACCEPTANCE.match(body):
            acceptance = indent
            continue
        exact = bool(re.match(r"^Risk\s*:", body, re.IGNORECASE))
        if acceptance is not None:
            if exact:
                found.append((task_id, "`%s` is nested under Acceptance, so it is a criterion, not the task's "
                                       "Risk: put it level with Acceptance" % body.strip()[:80]))
        elif _FIELD_LIKE.match(body) and not exact:
            found.append((task_id, "`%s` looks like Risk but is not exactly `Risk:`, so it is ignored"
                          % body.strip()[:80]))
    return found
