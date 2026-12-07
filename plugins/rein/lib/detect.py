#!/usr/bin/env python3
"""Stack detection + command resolution for a project.

Why a CLI and not agent exploration: the whole point of this kit is that context
re-reads are the bill. An agent that greps around to figure out "is this pnpm or
npm, vitest or jest" burns turns to rediscover something deterministic. One
`rein context` call answers it in a single bash round-trip.

Precedence (highest wins):
  1. flow.config.json          -- explicit intent, always wins
  2. task runner               -- justfile / Makefile / Taskfile: the project
                                  already declared how it is built
  3. autodetect                -- manifest files + dependencies

Nothing here fails hard: an unknown stack yields empty commands and `stack:
"unknown"`, and the caller degrades to asking the user or exploring.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import threading

import affected as _affected
import config_keys as _config_keys
import gate_declared as _gate_declared
import gitcmd as _gitcmd
import integration_ready as _ready
import risk as _risk

CONFIG_NAME = "flow.config.json"

# Frontend frameworks are a SUBTYPE of node, not a stack of their own -- they
# share node's commands but additionally require real rendered verification
# ("the tests pass but the UI is broken" is the failure this kit exists to catch).
FRONTEND_MARKERS = ("next", "vite", "astro", "@sveltejs/kit", "nuxt", "nuxt3", "@remix-run", "react-scripts")
# Infrastructure-AS-CODE only. A Dockerfile was here and did not belong: it is a
# BUILD artifact that any ordinary app has, so once phase 2 turned subtypes into
# a policy, every containerised app was told it was infrastructure and forbidden
# from running deploy/apply/destroy. These four declare infrastructure itself.
INFRA_FILES = ("serverless.yml", "serverless.ts", "sst.config.ts", "template.yaml")
# Terraform is the canonical plan-only case and DESTRUCTIVE_OPS names its verbs,
# so matching it by extension is not optional: detecting the ops but not the repo
# would leave the guarantee unreachable exactly where it matters most.
INFRA_GLOBS = ("*.tf", "*.tfvars")

# An infra task "verified" by actually mutating real infrastructure is not
# verified, it is an incident. These are always forbidden in plan-only mode.
DESTRUCTIVE_OPS = ("deploy", "apply", "destroy")


class DetectReadError(RuntimeError):
    """`resolve_strict` met a file or folder that exists but could not be read (or parsed)."""


# Strict mode is per thread: the ship driver resolves on gate threads while others stay tolerant.
_STRICT = threading.local()


def _strict_mode() -> bool:
    return bool(getattr(_STRICT, "on", False))


def _unreadable(path: str, exc: Exception) -> None:
    """Tolerant mode (`resolve`): an unreadable input counts as absent. Strict mode
    (`resolve_strict`): it raises -- though a path that does not exist is still just absent."""
    if _strict_mode() and os.path.lexists(path):
        raise DetectReadError("cannot read %s: %s" % (path, exc))


def _read_json(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        _unreadable(path, exc)
        return {}


def _read_text(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError as exc:
        _unreadable(path, exc)
        return ""


def _exists(root: str, *names: str) -> str:
    for n in names:
        p = os.path.join(root, n)
        if os.path.exists(p):
            return n
    return ""


def _is_set(commands: dict, slot: str) -> bool:
    """Whether a command slot is genuinely configured.

    An EMPTY STRING means "not set" everywhere else in this system -- it is the
    documented idiom in flow.config.example.json, and loop.js treats a falsy
    command as absent. Key-presence checks disagreed with that and silently
    dropped the plan-only prohibition for an infra project that had `"test": ""`.
    """
    return bool((commands.get(slot) or "").strip())


_INFRA_MAX_DEPTH = 2
_INFRA_SKIP_DIRS = (".git", "node_modules", "vendor", ".venv", "dist", "build", ".terraform")


def _infra_files(root: str) -> list[str]:
    """Infra markers by exact name and by extension, a bounded depth down.

    Root-only matching is not enough here: `terraform/`, `infra/` and
    `envs/prod/` are the ORDINARY layouts, so a root-only probe would leave the
    plan-only guarantee unreachable for most real infra repos while looking
    fixed. Depth is bounded at two levels on purpose: it reaches `envs/prod/` and
    `deploy/terraform/` -- the layouts named above -- while a full walk would make
    every `rein context` pay for a recursive scan of the whole tree. Deeper than
    that, set `subtypes` in flow.config.json.
    """
    import glob as _glob

    found = [n for n in INFRA_FILES if _exists(root, n)]
    for pattern in INFRA_GLOBS:
        if _glob.glob(os.path.join(root, pattern)):
            found.append(pattern)

    def scan(rel: str, depth: int):
        path = os.path.join(root, rel) if rel else root
        for name in INFRA_FILES:
            if rel and os.path.exists(os.path.join(path, name)):
                found.append(f"{rel}/{name}")
        for pattern in INFRA_GLOBS:
            if rel and _glob.glob(os.path.join(path, pattern)):
                found.append(f"{rel}/{pattern}")
        if depth <= 0:
            return
        try:
            entries = sorted(os.listdir(path))
        except OSError as exc:
            _unreadable(path, exc)
            return
        for entry in entries:
            if entry in _INFRA_SKIP_DIRS or entry.startswith("."):
                continue
            child = os.path.join(path, entry)
            if os.path.isdir(child):
                scan(f"{rel}/{entry}" if rel else entry, depth - 1)

    scan("", _INFRA_MAX_DEPTH)
    return found


# ------------------------------------------------------------- task runners --


def _just_targets(root: str) -> list[str]:
    text = _read_text(os.path.join(root, "justfile")) or _read_text(os.path.join(root, "Justfile"))
    if not text:
        return []
    # `name:` or `name arg:` at column 0, skipping comments and assignments.
    return re.findall(r"^([a-zA-Z][\w-]*)(?:\s+[^:\n]*)?:(?!=)", text, re.MULTILINE)


def _make_targets(root: str) -> list[str]:
    text = _read_text(os.path.join(root, "Makefile")) or _read_text(os.path.join(root, "makefile"))
    if not text:
        return []
    return re.findall(r"^([a-zA-Z][\w-]*):(?!=)", text, re.MULTILINE)


def _mise_targets(root: str) -> list[str]:
    """Task names declared under `[tasks]` in a mise config file.

    Regex-based, like the other task runners here -- not a real TOML parser.
    A malformed or unreadable file simply yields no matches (never raises),
    which is exactly the degrade-to-autodetection behaviour the other three
    runners already get for free from `_read_text`'s own OSError guard.
    """
    name = _exists(root, "mise.toml", ".mise.toml", os.path.join(".config", "mise", "config.toml"))
    if not name:
        return []
    text = _read_text(os.path.join(root, name))
    if not text:
        return []
    names: list[str] = []
    # `[tasks.name]` / `[tasks."name"]` section headers.
    names += re.findall(r'^\[tasks\."?([\w:-]+)"?\]\s*$', text, re.MULTILINE)
    # The flat `[tasks]` table: `name = ...` lines up to the next section.
    body = re.search(r"^\[tasks\]\s*$(.*?)(?=^\[|\Z)", text, re.MULTILINE | re.DOTALL)
    if body:
        names += re.findall(r'^\s*"?([\w:-]+)"?\s*=', body.group(1), re.MULTILINE)
    return names


def _task_runner(root: str) -> tuple[str, list[str]]:
    """(runner_prefix, available_targets). Empty prefix means no runner."""
    if _exists(root, "justfile", "Justfile"):
        return "just", _just_targets(root)
    if _exists(root, "Taskfile.yml", "Taskfile.yaml"):
        text = _read_text(os.path.join(root, _exists(root, "Taskfile.yml", "Taskfile.yaml")))
        return "task", re.findall(r"^\s{2}([a-zA-Z][\w-]*):", text, re.MULTILINE)
    if _exists(root, "Makefile", "makefile"):
        return "make", _make_targets(root)
    if _exists(root, "mise.toml", ".mise.toml", os.path.join(".config", "mise", "config.toml")):
        return "mise", _mise_targets(root)
    return "", []


# Command slot -> target names a project might plausibly use for it.
# `check` is deliberately NOT here, and the omission is the decision.
#
# A task-runner target named `check` is an AGGREGATE whose contents the runner
# does not declare: in one repo it is lint + types, in another it adds tests,
# in a third it is a deploy dry-run. Mapping it to a rein slot would be a
# guess about someone else's build, and a wrong guess routes the loop's gate
# at the wrong command -- the class of mistake `verify` exists to expose.
#
# A project that wants it says so: `flow.config.json` names slots explicitly
# and always wins, which is how make-montages resolves `check` -> `just check`.
_SLOT_ALIASES = {
    "test": ("test", "tests", "test-all", "check-test", "pytest", "test-python", "test-unit"),
    "lint": ("lint", "fmt-check", "ruff", "eslint", "check-lint"),
    "typecheck": ("typecheck", "types", "mypy", "tsc", "check-types"),
    "build": ("build", "compile", "dist"),
}


def _from_task_runner(runner: str, targets: list[str]) -> dict[str, str]:
    found: dict[str, str] = {}
    lowered = {t.lower(): t for t in targets}
    # mise invokes a declared task as `mise run <task>`, unlike just/task/make
    # where the target name follows the runner directly.
    prefix = f"{runner} run" if runner == "mise" else runner
    for slot, aliases in _SLOT_ALIASES.items():
        for alias in aliases:
            if alias in lowered:
                found[slot] = f"{prefix} {lowered[alias]}"
                break
    return found


# ---------------------------------------------------------------- monorepo --

_SUBPROJECT_MARKERS = ("pyproject.toml", "setup.py", "requirements.txt", "Cargo.toml", "go.mod", "package.json")


def _find_subprojects(root: str) -> list[str]:
    """Directories one or two levels down that carry their own language
    manifest -- only consulted when `root` itself has none.

    Bounded and dir-skipped the same way `_infra_files` is, and for the same
    reason: an unbounded walk would make every `rein context` pay for a
    recursive scan of the whole tree. A directory that matches is not
    descended into further -- its own subdirectories belong to THAT
    sub-project, not to this scan.
    """

    found: list[str] = []

    def scan(rel: str, depth: int):
        path = os.path.join(root, rel)
        if _exists(path, *_SUBPROJECT_MARKERS):
            found.append(rel)
            return
        if depth <= 0:
            return
        try:
            entries = sorted(os.listdir(path))
        except OSError as exc:
            _unreadable(path, exc)
            return
        for entry in entries:
            if entry in _INFRA_SKIP_DIRS or entry.startswith("."):
                continue
            child = os.path.join(path, entry)
            if os.path.isdir(child):
                scan(f"{rel}/{entry}" if rel else entry, depth - 1)

    try:
        top_entries = sorted(os.listdir(root))
    except OSError as exc:
        _unreadable(root, exc)
        return []
    for entry in top_entries:
        if entry in _INFRA_SKIP_DIRS or entry.startswith("."):
            continue
        child = os.path.join(root, entry)
        if os.path.isdir(child):
            scan(entry, _INFRA_MAX_DEPTH - 1)

    return found


def _normalize_subproject_path(value: str) -> str:
    """`./apps/api/` and `apps/api` must name the same sub-project -- an
    operator following the kit's own `subprojects[].path` hint with a
    trailing slash or a leading `./` must not be treated as a typo.
    """
    v = value.strip()
    if v.startswith("./"):
        v = v[2:]
    return v.rstrip("/")


def _resolve_subproject(root: str, rel: str) -> dict:
    """A sub-project's own stack + commands, resolved the same way a
    single-project repo is -- without the root-only extras (capabilities,
    verify policy, worktree, ...) that make no sense per sub-project and
    would just repeat themselves N times in `subprojects`.
    """
    sub_root = os.path.join(root, rel)
    auto = _autodetect(sub_root)
    runner, targets = _task_runner(sub_root)
    runner_cmds = _from_task_runner(runner, targets) if runner else {}
    cfg = _config_keys.usable(_read_json(os.path.join(sub_root, CONFIG_NAME)))
    cfg_cmds = cfg.get("commands") or {}
    commands = {**_without_guessed_test_one(auto.get("commands", {}), runner_cmds, cfg_cmds), **runner_cmds, **cfg_cmds}
    return {
        "path": rel,
        "stack": cfg.get("stack") or auto["stack"],
        "packageManager": auto.get("packageManager", ""),
        "commands": commands,
        # Carried so a chosen sub-project's own subtypes (e.g. "frontend")
        # drive the ROOT's verify policy / serve block instead of the
        # manifest-less root's empty ones (finding 6) -- not surfaced in
        # `subprojects[]`'s own consumers, which only ever read path/stack/commands.
        "subtypes": cfg.get("subtypes") or auto.get("subtypes", []),
    }


# --------------------------------------------------------------- autodetect --


def _package_manager(root: str) -> str:
    if _exists(root, "pnpm-lock.yaml"):
        return "pnpm"
    if _exists(root, "yarn.lock"):
        return "yarn"
    if _exists(root, "bun.lockb", "bun.lock"):
        return "bun"
    return "npm"


def _pm_runner(pm: str) -> str:
    """The CLI prefix used to invoke a package.json script for this package manager."""
    return {"pnpm": "pnpm", "yarn": "yarn", "bun": "bun run"}.get(pm, "npm run")


def _dep_matches(dep: str, marker: str) -> bool:
    """Exact dependency match, or a scoped package under it.

    NOT a substring test: "vite" is a substring of "vitest", so every Node
    project using the most popular test runner was classified frontend, and once
    phase 2 turned subtypes into a POLICY that meant a CLI library got an
    unsatisfiable rendered contract. "next" likewise matches next-auth and
    nextra. The prefix form is only for scoped families like @remix-run/react.
    """
    return dep == marker or dep.startswith(marker + "/")


def _detect_node(root: str) -> dict:
    pkg = _read_json(os.path.join(root, "package.json"))
    scripts = pkg.get("scripts") or {}
    deps = {**(pkg.get("dependencies") or {}), **(pkg.get("devDependencies") or {})}

    pm = _package_manager(root)
    runner = _pm_runner(pm)

    commands: dict[str, str] = {}
    for slot in ("test", "lint", "typecheck", "build"):
        if slot in scripts:
            commands[slot] = f"{runner} {slot}"
    if "typecheck" not in commands and "tsc" in deps:
        commands["typecheck"] = "npx tsc --noEmit"

    # The bounded verification: ONE test file, never the suite.
    if re.search(r"\bng\s+test\b", str(scripts.get("test") or "")):
        # Angular's builder compiles templateUrl/styleUrl; bare vitest/jest on a spec cannot,
        # even when vitest is in the deps as the builder's runner.
        exec_ = {"pnpm": "pnpm exec", "yarn": "yarn", "bun": "bunx"}.get(pm, "npx")
        commands.setdefault("testOne", f"{exec_} ng test --watch=false --include={{target}}")
    elif "vitest" in deps:
        commands.setdefault("testOne", "npx vitest run {target}")
    elif "jest" in deps:
        commands.setdefault("testOne", "npx jest {target}")
    elif "test" in commands:
        commands.setdefault("testOne", commands["test"] + " {target}")

    subtypes = sorted({m for m in FRONTEND_MARKERS if any(_dep_matches(d, m) for d in deps)})
    return {
        "stack": "node",
        "packageManager": pm,
        "commands": commands,
        "subtypes": ["frontend"] + subtypes if subtypes else [],
    }


def _declares_pytest(root: str, pyproject: str) -> bool:
    """Whether the project says it uses pytest: named in pyproject.toml, a requirements file, setup.cfg or
    tox.ini, or by its own files (pytest.ini, a conftest.py at the root or under tests/)."""
    if _exists(root, "pytest.ini", "conftest.py", os.path.join("tests", "conftest.py"),
               os.path.join("test", "conftest.py")):
        return True
    try:
        names = sorted(n for n in os.listdir(root) if n.startswith("requirements") and n.endswith((".txt", ".in")))
    except OSError:
        names = []
    return "pytest" in pyproject or any("pytest" in _read_text(os.path.join(root, n))
                                        for n in names + ["setup.cfg", "tox.ini"])


def _without_guessed_test_one(auto_cmds: dict, runner_cmds: dict, cfg_cmds: dict) -> dict:
    """`auto_cmds` minus a Python `testOne` REIN guessed, when the project's own task runner defines `test`:
    what `make test` runs is not known, so no single-test command can be assumed to match it."""
    guessed = str(auto_cmds.get("testOne") or "")
    if ("test" in runner_cmds and "test" not in cfg_cmds and "testOne" not in runner_cmds
            and re.search(r"\b(?:pytest|unittest)\b", guessed)):
        return {slot: cmd for slot, cmd in auto_cmds.items() if slot != "testOne"}
    return auto_cmds


def _detect_python(root: str) -> dict:
    text = _read_text(os.path.join(root, "pyproject.toml"))
    if _exists(root, "uv.lock"):
        pm, run = "uv", "uv run "
    elif _exists(root, "poetry.lock"):
        pm, run = "poetry", "poetry run "
    else:
        pm, run = "pip", ""

    if _declares_pytest(root, text):
        commands = {"test": f"{run}pytest -q", "testOne": f"{run}pytest -q {{target}}"}
    else:  # nothing says pytest: the standard library's runner, which every Python has
        python = f"{run}python" if run else "python3"
        commands = {"test": f"{python} -m unittest discover", "testOne": f"{python} -m unittest {{target}}"}
    if "ruff" in text:
        commands["lint"] = f"{run}ruff check ."
    if "mypy" in text:
        commands["typecheck"] = f"{run}mypy ."
    elif "pyright" in text:
        commands["typecheck"] = f"{run}pyright"
    return {"stack": "python", "packageManager": pm, "commands": commands, "subtypes": []}


def _detect_rust(_root: str) -> dict:
    return {
        "stack": "rust",
        "packageManager": "cargo",
        "commands": {
            "test": "cargo test",
            "testOne": "cargo test {target}",
            "lint": "cargo clippy -- -D warnings",
            "typecheck": "cargo check",
            "build": "cargo build",
        },
        "subtypes": [],
    }


def _detect_go(_root: str) -> dict:
    return {
        "stack": "go",
        "packageManager": "go",
        "commands": {
            "test": "go test ./...",
            "testOne": "go test {target}",
            "lint": "go vet ./...",
            "build": "go build ./...",
        },
        "subtypes": [],
    }


def _autodetect(root: str) -> dict:
    if _exists(root, "pyproject.toml", "setup.py", "requirements.txt"):
        base = _detect_python(root)
    elif _exists(root, "Cargo.toml"):
        base = _detect_rust(root)
    elif _exists(root, "go.mod"):
        base = _detect_go(root)
    elif _exists(root, "package.json"):
        base = _detect_node(root)
    else:
        # No language manifest is NOT "nothing to detect". A terraform or
        # serverless repo is exactly this shape, and it is the one that most
        # needs the plan-only prohibition -- so fall through to the infra probe
        # instead of returning early. Returning here made auto-detected
        # plan-only unreachable for the archetypal infra repo.
        base = {"stack": "unknown", "packageManager": "", "commands": {}, "subtypes": []}

    # A python repo can still have a package.json driving a frontend, and vice
    # versa. Detect the secondary stack rather than pretending it is not there.
    if base["stack"] not in ("node", "unknown") and _exists(root, "package.json"):
        node = _detect_node(root)
        base["subtypes"] = sorted(set(base["subtypes"]) | set(node["subtypes"]) | {"node"})

    infra = _infra_files(root)
    if infra:
        base["subtypes"] = sorted(set(base["subtypes"]) | {"infra"})
    return base


# ------------------------------------------------------------------ resolve --


# ------------------------------------------------------- project boundary --
#
# What the project has around REIN, by presence only: REIN attests, the project enforces. Nothing here
# runs a project command, and nothing is written; a pipeline's content is never interpreted.

_CI_FILES = (".gitlab-ci.yml", ".circleci/config.yml", "azure-pipelines.yml", "bitbucket-pipelines.yml", "Jenkinsfile")
_HOOK_FILES = ("lefthook.yml", ".lefthook.yml", "lefthook.yaml", ".lefthook.yaml", ".pre-commit-config.yaml")


def _ci_files(root: str) -> list[str]:
    found = []
    workflows = os.path.join(root, ".github", "workflows")
    try:
        names = sorted(os.listdir(workflows))
    except OSError:
        names = []
    for name in names:
        if name.endswith((".yml", ".yaml")) and os.path.isfile(os.path.join(workflows, name)):
            found.append(".github/workflows/" + name)
    found += [f for f in _CI_FILES if os.path.isfile(os.path.join(root, f))]
    return found


def _hooks_path(root: str) -> str:
    """The repo's own `core.hooksPath` ("" when unset): the repository's config only, so a user's global
    setting is not mistaken for something the project ships. Read-only."""
    code, out = _gitcmd.run(root, "config", "--local", "--get", "core.hooksPath", timeout=10)
    value = out.strip() if code == 0 else ""
    return "" if value in ("", ".git/hooks") else value


def _hook_files(root: str) -> list[str]:
    found = [f for f in _HOOK_FILES if os.path.isfile(os.path.join(root, f))]
    if os.path.isdir(os.path.join(root, ".husky")):
        found.append(".husky/")
    hooks_path = _hooks_path(root)
    if hooks_path:
        found.append("core.hooksPath=" + hooks_path)
    return found


def _boundary(root: str, gate: dict) -> dict:
    ci, hooks = _ci_files(root), _hook_files(root)
    queue = _ready.certifier({"gate": gate})["command"]
    return {
        "ci": {"present": bool(ci), "files": ci},
        "hooks": {"present": bool(hooks), "files": hooks},
        "queue": {"present": bool(queue)},
    }


def _integration_branch(root: str, cfg: dict) -> dict:
    """`{"name", "source"}` (+ `reason` when no branch could be decided) by `integration_ready.resolve_branch`,
    the rule every caller that needs the integration branch shares."""
    decided = _ready.resolve_branch(root, cfg, with_ref=False)
    out = {"name": decided["name"], "source": decided["source"]}
    if decided["reason"]:
        out["reason"] = decided["reason"]
    return out


# -------------------------------------------------- recorded verification --


def _history_repo(root: str) -> str:
    """The name a gate keys this repo's recorded passes under ("" outside a git checkout, which keeps none)."""
    import gate_cache
    import gate_env

    return gate_env.repo_name_of(root) if gate_cache.is_git(root) else ""


def _median(values: list) -> float:
    ordered = sorted(values)
    mid = len(ordered) // 2
    return float(ordered[mid]) if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2.0


def _verified(root: str, commands: dict) -> dict:
    """Per command slot: when its last pass was recorded and the median of the recent passes' seconds,
    or "never". Read from the duration history a gate keeps; nothing is run."""
    import datetime
    import gate_cache

    repo = _history_repo(root)
    out = {}
    for slot in sorted(commands):
        command = commands.get(slot)
        if not isinstance(command, str) or not command.strip():
            continue
        passes = gate_cache.recent_passes(repo, slot, command) if repo else []
        if not passes:
            out[slot] = "never"
            continue
        at = gate_cache.last_pass_at(repo, slot, command)
        stamp = (datetime.datetime.fromtimestamp(at, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                 if at else "unknown")
        out[slot] = {"lastPassAt": stamp, "medianSeconds": round(_median(passes), 1), "passes": len(passes)}
    return out


# ---------------------------------------------------- uncovered manifests --

_WALK_DEPTH = 4
_WALK_BUDGET = 5000  # directories looked at, at most: a pathological tree costs a bounded look
_WALK_SKIP = ("node_modules", "target", "dist", "build", "vendor", "vendored", "__pycache__")
# stack -> the manifest that makes a directory a project of its own
_STACK_MANIFEST = {"rust": "Cargo.toml", "node": "package.json", "python": "pyproject.toml", "go": "go.mod"}


def _nested_manifests(root: str, manifest: str) -> list[str]:
    """Directories (relative) below `root`, at most _WALK_DEPTH deep, holding `manifest`. Dot-directories
    (.git, .venv, .deps, worktrees) and the usual build and vendor directories are not entered."""
    found, seen = [], 0
    stack = [(root, 0)]
    while stack and seen < _WALK_BUDGET:
        path, depth = stack.pop()
        seen += 1
        try:
            entries = sorted(os.scandir(path), key=lambda e: e.name)
        except OSError:
            continue
        for entry in entries:
            try:
                if not entry.is_dir(follow_symlinks=False):
                    continue
            except OSError:
                continue
            if entry.name.startswith(".") or entry.name in _WALK_SKIP:
                continue
            if os.path.isfile(os.path.join(entry.path, manifest)):
                found.append(os.path.relpath(entry.path, root))
            if depth + 1 < _WALK_DEPTH:
                stack.append((entry.path, depth + 1))
    return sorted(found)


def _workspace_globs(root: str) -> list[str]:
    """The workspace globs a node root declares (package.json `workspaces`, pnpm-workspace.yaml)."""
    globs: list[str] = []
    declared = _read_json(os.path.join(root, "package.json")).get("workspaces")
    if isinstance(declared, dict):
        declared = declared.get("packages")
    if isinstance(declared, list):
        globs += [g for g in declared if isinstance(g, str)]
    for line in _read_text(os.path.join(root, "pnpm-workspace.yaml")).splitlines():
        item = re.match(r"\s*-\s*['\"]?([^'\"#]+?)['\"]?\s*(#.*)?$", line)
        if item:
            globs.append(item.group(1))
    return [g.strip().strip("/") for g in globs if g.strip() and not g.strip().startswith("!")]


def _in_workspace(rel: str, globs: list[str]) -> bool:
    import fnmatch

    def match(parts: list, want: list) -> bool:
        if not want:
            return not parts
        if want[0] == "**":
            return any(match(parts[i:], want[1:]) for i in range(len(parts) + 1))
        return bool(parts) and fnmatch.fnmatchcase(parts[0], want[0]) and match(parts[1:], want[1:])

    return any(match(rel.split(os.sep), glob.split("/")) for glob in globs)


def _uncovered(root: str, stack: str, commands: dict, sources: dict) -> tuple:
    """`(manifest, [nested directories])` the detected test command does not reach: projects of the detected
    stack below a root that does not declare them as its own (Rust: no `[workspace]`; Node: outside the
    declared workspaces). Only for a command REIN autodetected: a declared one may cover more than it shows."""
    manifest = _STACK_MANIFEST.get(stack)
    if not manifest or not (commands.get("test") or "").strip() or sources.get("test") != "autodetect":
        return "", []
    if stack == "rust" and re.search(r"^\s*\[workspace\]", _read_text(os.path.join(root, manifest)), re.M):
        return manifest, []
    nested = _nested_manifests(root, manifest)
    if stack == "node":
        globs = _workspace_globs(root)
        nested = [d for d in nested if not _in_workspace(d, globs)]
    return manifest, nested


# Test commands whose runner REIN reads by itself (gate_run._COUNTED); any other may still wrap one.
_KNOWN_RUNNER = re.compile(r"\b(?:cargo\s+(?:\S+\s+)*test|go\s+test|pytest|unittest|node\s+(?:\S+\s+)*--test|"
                           r"jest|vitest|mocha|phpunit|rspec)\b")


def _unknown(root: str, result: dict, boundary: dict) -> list[dict]:
    """What REIN could not determine, each with what follows from it: one fixed rule per capability."""
    commands, gate = result["commands"], result["gate"]
    out = []

    def add(what, consequence):
        out.append({"what": what, "consequence": consequence})

    if not (commands.get("test") or "").strip():
        add("test command", "rein gate cannot verify; rein status exits 126")
    if not boundary["ci"]["present"] and not boundary["queue"]["present"]:
        add("CI and integration queue", "certification is local and nothing enforces it")
    if (commands.get("test") or "").strip() and not gate.get("affected"):
        # Said by the code that decides it: what is announced is what the task gate does.
        described = _affected.describe(result, os.path.join(root, result.get("subproject") or ""))
        consequence = described["text"]
        passed = result["verified"].get("test")
        if isinstance(passed, dict) and described["unmapped"] == "full":
            consequence += " (median %gs over its last %d pass(es))" % (passed["medianSeconds"], passed["passes"])
        add("gate.affected strategy", consequence)
    branch = result["integrationBranch"]
    if not branch["name"]:
        add("integration branch", branch.get("reason") or "no integration branch could be decided")
    else:
        import gate as _gate  # gate imports this module
        try:
            _gate.change_base(root)
        except _gate.CannotTell as exc:  # e.g. one branch and no upstream: the branch is known, the change is not
            add("base of the change", "rein gate and rein status exit 126: %s" % exc)
        except _gate.Undeterminable:
            pass
    if (commands.get("test") or "").strip() and not gate.get("testEvidence") and not isinstance(
            result["verified"].get("test"), dict) and not _KNOWN_RUNNER.search(commands["test"]):
        add("test evidence", "`%s` is not a runner REIN reads: unless its output carries a known runner's "
            "summary, rein gate and rein status exit 126 until gate.testEvidence is declared" % commands["test"])
    elif (commands.get("test") or "").strip():
        import gate_log as _gate_log
        last = [slot for entry in _gate_log.read(_gate_log.root_log_path(root))[-1:]
                for slot in entry.get("slots") or [] if isinstance(slot, dict)]
        unseen = [slot.get("slot") for slot in last if slot.get("outcome") == "not_observed"]
        if unseen:
            add("test evidence", "the last gate could not tell that `%s` ran any test (unrecognised runner): "
                "rein gate and rein status exit 126 until gate.testEvidence is declared" % ", ".join(unseen))
    manifest, nested = _uncovered(root, result["stack"], commands, result["commandSources"])
    if nested:
        add("nested %s" % manifest, "%d nested %s are not run by `%s`: %s%s" % (
            len(nested), manifest, commands["test"], ", ".join(sorted(nested)[:8]),
            " (+%d more)" % (len(nested) - 8) if len(nested) > 8 else ""))
    return out


# ------------------------------------------------------------------- states --


def _missing_program(command: str) -> str:
    """The program a detected command starts with, when it is not on PATH ("" when it is, or cannot be told):
    past a leading `cd <dir> &&` and `NAME=value` words."""
    try:
        words = shlex.split(re.sub(r"^\s*cd\s+\S+\s*&&\s*", "", str(command or "")))
    except ValueError:
        return ""
    words = [w for w in words if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w)]
    if not words or "/" in words[0] or shutil.which(words[0]):
        return ""
    return words[0]


def _states(result: dict) -> dict:
    """Each fact REIN reports, in one of five states: `detected` (inferred from files), `declared` (from
    flow.config.json), `verified` (REIN ran it green on this machine: the history `verified` reports),
    `unknown` (it could not be determined: `consequence` says what follows) or `unavailable` (determined
    absent). A view over the fields above, not a second source: nothing here is stored or read back."""
    commands, sources, passed, gate = result["commands"], result["commandSources"], result["verified"], result["gate"]
    boundary, branch = result["boundary"], result["integrationBranch"]
    consequence = {item["what"]: item["consequence"] for item in result["unknown"]}

    slots = {}
    for slot in sorted(commands):
        if not _is_set(commands, slot):
            continue
        state = ("verified" if isinstance(passed.get(slot), dict)
                 else "declared" if sources.get(slot) == "flow.config.json" else "detected")
        slots[slot] = {"state": state, "command": commands[slot]}
        missing = _missing_program(commands[slot]) if state != "declared" else ""
        if missing:  # not declared, and the program it starts with is not on this PATH (a past green run
            # with another PATH does not make it startable now)
            slots[slot] = {"state": "unavailable", "command": commands[slot],
                           "consequence": "`%s` is not on PATH: this command cannot start (exit 126)" % missing}
    lacking = {"testOne": "a plan's test target cannot be run on its own",
               "lint": "rein gate has no lint step", "typecheck": "rein gate has no typecheck step"}
    for slot in ("test", "testOne", "lint", "typecheck"):
        if not _is_set(commands, slot):
            slots[slot] = {"state": "unknown", "consequence": consequence.get("test command") if slot == "test"
                           else lacking[slot]}

    out = {"commands": slots}
    for name, found, nothing in (
        ("ci", boundary["ci"], "no CI definition in the repository"),
        ("hooks", boundary["hooks"], "no commit hook to re-run"),
    ):
        out[name] = ({"state": "detected", "files": found["files"]} if found["present"]
                     else {"state": "unavailable", "consequence": nothing})
    if boundary["queue"]["present"]:
        out["certifier"] = {"state": "declared", "value": _ready.certifier({"gate": gate})["command"]}
    elif boundary["ci"]["present"]:
        out["certifier"] = {"state": "unknown", "consequence": "a pipeline exists but REIN does not read it: "
                            "declare gate.certifier to name what certifies"}
    else:
        out["certifier"] = {"state": "unavailable", "consequence": consequence.get("CI and integration queue", "")}
    if branch["name"]:
        out["integrationBranch"] = {"state": "declared" if branch["source"] == "config" else "detected",
                                    "value": branch["name"], "source": branch["source"]}
    else:
        out["integrationBranch"] = {"state": "unknown", "consequence": consequence.get("integration branch", "")}
    if not _is_set(commands, "test"):
        out["testSelector"] = {"state": "unavailable", "consequence": "there is no test command to select from"}
    elif gate.get("affected"):
        out["testSelector"] = {"state": "declared", "value": gate["affected"]}
    else:
        out["testSelector"] = {"state": "unknown", "consequence": consequence.get("gate.affected strategy", "")}
    return out


# ------------------------------------------------------------- verify policy --


def _has_playwright_dependency(text: str) -> bool:
    """Line-based dependency match: a `#` comment mentioning playwright (in a
    pyproject.toml or requirements.txt) must not name a tool nobody installed.
    """
    for line in text.splitlines():
        code = line.split("#", 1)[0]
        if re.search(r"\bplaywright\b", code, re.IGNORECASE):
            return True
    return False


def _mcp_chrome_configured(root: str) -> bool:
    # `.mcp.json` is the project-committed MCP config; `.claude/settings.json`
    # and `.claude/settings.local.json` are the more common real-world places
    # a project configures the claude-in-chrome MCP (settings.local.json is
    # typically gitignored, but still project-local and reproducible for
    # whoever generated it, unlike the operator's home-directory `~/.claude.json`).
    for rel in (".mcp.json", os.path.join(".claude", "settings.json"), os.path.join(".claude", "settings.local.json")):
        cfg = _read_json(os.path.join(root, rel))
        servers = cfg.get("mcpServers") or {}
        if any("chrome" in k.lower() for k in servers):
            return True
    return False


def _browser_tools(root: str) -> list[str]:
    """Which rendered-verification tools this PROJECT can actually reach.

    Deliberately project-local only (never the operator's machine or home
    directory): the same `rein context` call must give the same answer for
    everyone who clones the project, and it must be reproducible in a throwaway
    temp tree for tests. Naming a tool nobody here can use is worse than
    naming none.

    Plugin-provided skills (e.g. this kit's own `browser-testing-with-devtools`,
    shipped from a plugin rather than `.claude/skills/`) are deliberately NOT
    probed here: plugin installation state lives outside the repo (typically
    `~/.claude/plugins`), so checking for it would break the "same answer for
    everyone who clones the project" invariant this function exists to uphold.
    """
    tools: list[str] = []

    pkg = _read_json(os.path.join(root, "package.json"))
    deps = {**(pkg.get("dependencies") or {}), **(pkg.get("devDependencies") or {})}
    pyproject = _read_text(os.path.join(root, "pyproject.toml"))
    requirements = _read_text(os.path.join(root, "requirements.txt"))
    has_playwright = (
        "playwright" in deps
        or "@playwright/test" in deps
        or _has_playwright_dependency(pyproject)
        or _has_playwright_dependency(requirements)
        or os.path.exists(os.path.join(root, "node_modules", ".bin", "playwright"))
    )
    if has_playwright:
        tools.append("playwright")

    if _mcp_chrome_configured(root):
        tools.append("claude-in-chrome")

    skills_dir = os.path.join(root, ".claude", "skills")
    browser_skill_names = ("browser-testing", "browser-testing-with-devtools")
    if any(os.path.isdir(os.path.join(skills_dir, n)) for n in browser_skill_names):
        tools.append("browser-testing")

    return tools


_PORT_FLAG_RE = re.compile(r"(?:--port|-p)[=\s]+(\d+)")


def _serve(
    root: str, subtypes: list[str], commands: dict[str, str], cfg: dict, subproject: str = ""
) -> tuple[dict | None, list[str]]:
    """How to run a frontend project so a real page can be rendered and checked.

    Returns None for non-frontend projects: there is nothing to serve, so no
    `serve` block should appear at all rather than an empty placeholder.

    `commands["serve"]` (set via flow.config.json's `commands.serve`) is the
    highest-precedence source -- same precedence rule as every other command
    slot ("flow.config.json -- explicit intent, always wins"). Without this,
    a frontend whose dev server is not an npm script (static site, a Django/
    Rails-served front end, docker compose) could never be configured: the
    `serve` slot would stay in `missingCommands` with no way to satisfy it.

    `subproject`, when a monorepo root has one chosen, gets the SAME `cd
    <path> &&` treatment `test`/`testOne`/`lint`/`typecheck` already get
    (round-2 finding 1) -- otherwise `loop.js` starts this command from the
    monorepo ROOT (which by definition has no package.json of its own) and
    every rendered verification for a frontend sub-project fails at boot.
    Deliberately NOT applied to `cfg_command`: an operator-supplied
    `commands.serve` is explicit intent and already runs from wherever the
    operator wrote it to run from (same reasoning as flow.config.json always
    winning on precedence).
    """
    if "frontend" not in subtypes:
        return None, []

    pkg = _read_json(os.path.join(root, "package.json"))
    scripts = pkg.get("scripts") or {}
    runner = _pm_runner(_package_manager(root))

    cfg_command = (commands.get("serve") or "").strip()
    cd_prefix = f"cd {shlex.quote(subproject)} && " if subproject else ""

    script_body = ""
    if cfg_command:
        script_body = cfg_command
        command = cfg_command
    elif "dev" in scripts:
        script_body = scripts["dev"]
        command = f"{cd_prefix}{runner} dev"
    elif "start" in scripts:
        script_body = scripts["start"]
        command = f"{cd_prefix}{runner} start"
    else:
        command = ""

    cfg_url = ((cfg.get("verify") or {}).get("url") or "").strip()
    warnings: list[str] = []
    if cfg_url:
        url = cfg_url
    else:
        inspected = script_body or ""
        port, provenance = _port_from(inspected) if inspected else ("", "")
        fallback, known_framework = _framework_port(subtypes)
        # The framework default only applies when the framework's own dev server
        # is what runs: commands.serve means it deliberately is not.
        framework_applies = known_framework and not cfg_command

        if provenance in ("env", "flag"):
            chosen, guessed = port, False
        elif provenance == "flag-compound" and framework_applies:
            # A sibling process's port is worse than the framework's own default.
            chosen, guessed = str(fallback), False
        elif port:
            chosen, guessed = port, True
        else:
            chosen, guessed = str(fallback), not framework_applies
        url = f"http://localhost:{chosen}"
        # A port is a GUESS when it came from the bare-number heuristic, or when
        # nothing in the command gave one and no framework default legitimately
        # applies. `npm run dev` on Vite needs no warning -- 5173 IS that
        # framework's default. But a config-supplied `commands.serve` means the
        # server is deliberately NOT the framework's dev server, so the
        # framework's port stops being a safe assumption.

        # `commands.serve` exists precisely for servers that are NOT npm scripts,
        # so there is no framework default to fall back on and no port to read.
        # Handing the implementer a URL nothing listens on is worse than admitting
        # the guess: it and the reviewer would both be told to render a dead link.
        # Deliberately NOT warned for package.json scripts -- `npm run dev` never
        # carries a port flag, and a warning on every ordinary frontend project is
        # noise that teaches people to ignore warnings.
        if command and guessed:
            why = (
                f"port {chosen} was inferred from a bare number in {inspected!r}"
                if port
                else f"no port could be read from {inspected!r}"
            )
            warnings.append(
                f"serve.url {url!r} is a guess: {why}. "
                f"Set verify.url in flow.config.json if the server does not listen there."
            )

    return {"command": command, "url": url}, warnings


# Dev-server defaults, so an ordinary frontend project gets the RIGHT url without
# any configuration. 3000 for everything was simply wrong for half of these.
_FRAMEWORK_PORTS = {
    "vite": 5173,
    "@sveltejs/kit": 5173,
    "astro": 4321,
    "next": 3000,
    "nuxt": 3000,
    "nuxt3": 3000,
    "@remix-run": 3000,
    "react-scripts": 3000,
}


def _framework_port(subtypes: list[str]) -> tuple[int, bool]:
    """(port, known). `known` is False when 3000 is a bare last resort.

    Reachable via config-supplied `subtypes: ["frontend"]`, which names no
    framework -- detection alone always yields a marker we have a default for.
    """
    for marker in subtypes:
        if marker in _FRAMEWORK_PORTS:
            return _FRAMEWORK_PORTS[marker], True
    return 3000, False


# `PORT=4000 next dev` / `cross-env PORT=3001 react-scripts start` is the
# mainstream way a package.json script moves off the default port. It is an
# assignment, so a blanket "assignment values are never ports" rule silently
# broke exactly the case that matters -- match it explicitly, first.
# Bare PORT=, or the two framework-public prefixes -- NOT any *_PORT=. A
# wildcard prefix read DB_PORT=5432 and REDIS_PORT=6379 as the dev server's
# port: the same "a non-server number became the server port" defect as
# NODE_OPTIONS=--max-old-space-size=4096, reintroduced through the prefix.
_PORT_ENV_RE = re.compile(r"(?:^|\s)(?:NEXT_PUBLIC_|VITE_)?PORT=(\d{2,5})(?!\S)")
# In a PARALLEL script the first --port may belong to a SIBLING process: with
# `concurrently "json-server --port 3001" "vite"` something really does listen
# on 3001, so a render check there passes against the wrong process.
# Sequential forms (`&&`, `||`, a pipe) have no sibling -- the last command is
# the only long-running process, so its flag IS the server's own port. Treating
# them as ambiguous silently discarded `tsc && vite --port 4000`.
# A lone `&` is only a background operator when it is not part of `&&` and not
# part of a `>&` fd-duplication redirect (`2>&1`, `1>&2`) -- that `&` never
# starts a sibling process, so `node server.js --port 3000 2>&1` is not compound.
_COMPOUND_RE = re.compile(r"(?<![&>])&(?!&)|concurrently|npm-run-all|run-p|run-s")


def _port_from(text: str) -> tuple[str, str]:
    """(port, provenance) -- how much the port can be trusted, not just its value.

    provenance is one of:
      "env"           PORT=<n> assignment            -- certain
      "flag"          --port/-p <n>                  -- certain
      "flag-compound" a flag inside a compound script -- may be a sibling's port
      "bare"          a lone number on the line      -- a guess
      ""              nothing found
    Other assignment values are excluded outright: NODE_OPTIONS=--max-old-space-size=4096
    is never a port, and reading it as one sent both agents to a dead URL.
    """
    env = _PORT_ENV_RE.search(text)
    if env and 1 <= int(env.group(1)) <= 65535:
        return env.group(1), "env"
    flag = _PORT_FLAG_RE.search(text)
    if flag:
        return flag.group(1), "flag-compound" if _COMPOUND_RE.search(text) else "flag"
    for candidate in re.findall(r"(?<![\w.:=-])(\d{2,5})(?![\w.=])", text):
        if 1 <= int(candidate) <= 65535:
            return candidate, "bare"
    return "", ""


_VALID_VERIFY_MODES = {"rendered", "plan-only", "unit"}


# `unit` is the weakest mode: it demands a passing suite and nothing else.
# `rendered` additionally demands an observed browser render; `plan-only`
# additionally forbids destructive ops against real infrastructure. Moving TO
# unit from either is the only downgrade this needs to recognise -- going the
# other way is a project asking for more, which never needs permission.
def _is_downgrade(detected: str, requested: str) -> bool:
    return requested == "unit" and detected in ("rendered", "plan-only")


def _verify_policy(root: str, subtypes: list[str], commands: dict[str, str], cfg: dict) -> tuple[dict, list[str]]:
    cfg_verify = cfg.get("verify") or {}
    raw_mode = str(cfg_verify.get("mode") or "").strip()

    # Absent, empty, or the documented sentinel "auto" all mean "not set --
    # fall through to detection". This is what flow.config.example.json
    # ships (`"mode": "auto"`), and treating any-truthy-value-in-cfg as an
    # override previously made that shipped example silently resolve to an
    # empty verifyPolicy for frontend projects (loop.js's policy blocks only
    # branch on 'rendered'/'plan-only', so 'auto' produced neither).
    bad_mode = ""
    mode = ""
    if raw_mode and raw_mode != "auto":
        if raw_mode in _VALID_VERIFY_MODES:
            mode = raw_mode
        else:
            bad_mode = raw_mode  # surfaced below instead of failing open

    # What the project IS, independent of what its config asks for. Kept
    # separate from `mode` so a config that asks for less can be recognised as
    # asking for less.
    if "frontend" in subtypes:
        detected = "rendered"
    elif "infra" in subtypes and not _is_set(commands, "test"):
        detected = "plan-only"
    else:
        detected = "unit"

    if not mode:
        mode = detected


    requires: list[str] = []
    forbids: list[str] = []
    tools: list[str] = []
    warnings: list[str] = []

    # A mode weaker than the detected one is never taken: `verify.mode: "unit"` once sat on an Astro
    # app two lines below the `subtypes: ["frontend", "astro"]` it contradicted and turned off the one
    # gate that catches "the tests pass but the UI is broken". Asking for MORE needs nothing.
    if _is_downgrade(detected, mode):
        warnings.append(
            f"verify.mode {mode!r} is weaker than the detected {detected!r}, so {detected!r} applies. "
            f"If detection is wrong, set `subtypes` in flow.config.json"
        )
        mode = detected

    if bad_mode:
        warnings.append(
            f"verify.mode {bad_mode!r} is not one of {sorted(_VALID_VERIFY_MODES)} "
            f"(or 'auto') -- falling back to detected mode {mode!r}"
        )

    if mode == "rendered":
        requires = ["a real browser render must be observed, not just a passing test suite"]
        tools = _browser_tools(root)
        if not tools:
            # Rendered mode with nothing to render WITH is an unsatisfiable
            # instruction: the implementer burns its step budget, or writes an
            # unobserved "renders correctly" that the reviewer then accepts as
            # the very evidence it was told to demand. Say so instead.
            warnings.append(
                "verify.mode is 'rendered' but no browser tool was found in this project "
                "(Playwright dependency, chrome MCP server, or a project-local browser skill). "
                "Install one, or set verify.mode to 'unit' in flow.config.json to opt out."
            )
    elif mode == "plan-only":
        forbids = list(DESTRUCTIVE_OPS)

    # warnings are returned as a sibling of the policy dict (see resolve()),
    # never merged into it: loop.js's CONTEXT_SCHEMA declares verifyPolicy
    # with additionalProperties: false and exactly {mode, requires, forbids,
    # tools} because the Prepare agent copies config.verifyPolicy LITERALLY
    # into ctx.verifyPolicy. A fifth key here would make that literal copy
    # violate the schema on any project with a typo'd verify.mode.
    result = {"mode": mode, "requires": requires, "forbids": forbids, "tools": tools}
    return result, warnings


def resolve_strict(root: str = ".") -> dict:
    """`resolve`, but an input that exists and cannot be read or parsed (or a folder that cannot be
    listed) raises DetectReadError instead of counting as absent. For a caller that must not mistake
    an incomplete look for a clean one -- the guard rebuilding a change's base. Only this thread is
    strict, and only for this call."""
    previous = _strict_mode()
    _STRICT.on = True
    try:
        return resolve(root, facts=False)
    finally:
        _STRICT.on = previous


def resolve(root: str = ".", facts: bool = True) -> dict:
    """Full resolution with precedence applied. Never raises.

    `facts` adds what REIN knows about the project around itself (`boundary`,
    `integrationBranch`, `verified`, `unknown`, `states`). Those ask git and read the duration history -- a handful
    of subprocesses -- which is nothing for one `rein context`, and too much for a driver that resolves the
    same tree many times a minute and reads only commands and config: it passes `facts=False`."""
    root = os.path.abspath(root)
    auto = _autodetect(root)
    runner, targets = _task_runner(root)
    runner_cmds = _from_task_runner(runner, targets) if runner else {}
    raw_cfg = _read_json(os.path.join(root, CONFIG_NAME))
    # What is read below is the config without the values of a wrong type (config_keys.usable): the errors
    # for them are reported at the end, and every command refuses on them before it acts.
    cfg = _config_keys.usable(raw_cfg)
    cfg_cmds = cfg.get("commands") or {}

    # A monorepo is a root with no language manifest of its own but real
    # projects one or two levels down (see the "monorepo" section above).
    # "unknown" would send the operator to the wrong problem (D1); reporting
    # what is actually there does not.
    subprojects: list[dict] = []
    all_candidates: list[dict] = []
    subproject_choice = ""
    subproject_invalid = ""
    subproject_subtypes: list[str] = []
    stack_override = ""
    auto_cmds = auto.get("commands", {})
    if auto["stack"] == "unknown":
        found = _find_subprojects(root)
        if found:
            all_candidates = [_resolve_subproject(root, rel) for rel in found]
            if len(found) > 1:
                # Two or more real candidates -- exposed as a genuine choice
                # (D2 does not apply: "one" is not the case here).
                subprojects = all_candidates
                stack_override = "monorepo"

            # The configured choice (if any) is read BEFORE the single- vs
            # multi-candidate split, so an explicit `subproject` is never
            # discarded just because the depth-2 scan happened to find only
            # one directory (D1: config beats autodetect, always).
            raw_choice = str(cfg.get("subproject") or "").strip()
            normalized_choice = _normalize_subproject_path(raw_choice) if raw_choice else ""
            chosen = None
            if normalized_choice:
                chosen = next((s for s in all_candidates if s["path"] == normalized_choice), None)
                if chosen is None:
                    # Not one of the DISCOVERED candidates (may be outside the
                    # depth-2 scan) -- only trust it if it is a real directory
                    # that actually carries a manifest. A path that names
                    # nothing real must not silently reproduce the "zero
                    # commands, wrong problem" dead end this change removes.
                    candidate_root = os.path.join(root, normalized_choice)
                    if os.path.isdir(candidate_root) and _exists(candidate_root, *_SUBPROJECT_MARKERS):
                        chosen = _resolve_subproject(root, normalized_choice)
                if chosen is None:
                    subproject_invalid = raw_choice
                    auto_cmds = {}

            if chosen is None and not subproject_invalid and len(found) == 1:
                # D2: one is not many. No config choice was made, and there is
                # EXACTLY ONE manifest-bearing directory -- a list of one is
                # not a choice. Resolve it directly: its own stack (never
                # "monorepo"), its own commands, carried with `cd` so they
                # run from the root exactly like an explicit `subproject`
                # choice.
                normalized_choice = found[0]
                chosen = all_candidates[0]

            if chosen is not None:
                subproject_choice = normalized_choice
                subproject_subtypes = chosen.get("subtypes", [])
                if len(found) == 1:
                    stack_override = chosen["stack"]
                # Carry the path so the command runs from the repo root, not
                # from inside the sub-project. shlex.quote (finding 3):
                # `normalized_choice` is an operator-supplied path that
                # reaches `shell=True` in verify.run_one -- unquoted, a
                # sub-project directory containing a space (which passes the
                # isdir + manifest check above) yields a broken,
                # confusingly-shell-parsed command.
                auto_cmds = {
                    slot: f"cd {shlex.quote(normalized_choice)} && {cmd}"
                    for slot, cmd in chosen["commands"].items()
                }
            elif not subproject_invalid and len(found) > 1:
                # Two or more real candidates and no config choice -- the kit
                # must not guess between them (D1).
                auto_cmds = {}

    # Precedence: config > task runner > autodetect (a chosen sub-project
    # stands in for "autodetect" here -- it IS the root's resolution once a
    # sub-project has been named).
    commands = {**_without_guessed_test_one(auto_cmds, runner_cmds, cfg_cmds), **runner_cmds, **cfg_cmds}
    sources = {}
    for slot in commands:
        if slot in cfg_cmds:
            sources[slot] = "flow.config.json"
        elif slot in runner_cmds:
            sources[slot] = runner or "task-runner"
        elif subproject_choice:
            sources[slot] = "subproject"
        else:
            sources[slot] = "autodetect"

    plan_cfg = cfg.get("plan") if isinstance(cfg.get("plan"), dict) else {}
    plan = {"path": str(plan_cfg.get("path") or "")}
    # A chosen sub-project's subtypes drive the ROOT's verify policy / serve
    # block (finding 6): the manifest-less monorepo root has none of its own,
    # so falling through to `auto.get("subtypes")` here would silently keep
    # `mode: unit` and no `serve` for a frontend sub-project forever.
    verify_subtypes_root = os.path.join(root, subproject_choice) if subproject_choice else root
    subtypes = cfg.get("subtypes") or (subproject_subtypes if subproject_choice else auto.get("subtypes", []))
    serve, serve_warnings = _serve(verify_subtypes_root, subtypes, commands, cfg, subproject_choice)
    verify_policy, verify_warnings = _verify_policy(verify_subtypes_root, subtypes, commands, cfg)
    verify_warnings = serve_warnings + verify_warnings
    if subproject_invalid:
        valid_paths = ", ".join(s["path"] for s in all_candidates) or "(none discovered)"
        verify_warnings.append(
            f'flow.config.json "subproject" {subproject_invalid!r} does not name a real sub-project '
            f"(no such directory, or it carries none of {_SUBPROJECT_MARKERS}) -- "
            f"valid subprojects[].path values: {valid_paths}"
        )

    missing_commands = [s for s in ("test", "testOne", "lint", "typecheck") if not _is_set(commands, s)]
    if subprojects and not subproject_choice:
        missing_commands.append(
            'choose a sub-project: set "subproject" in flow.config.json to one of subprojects[].path'
        )
    if serve is not None and not serve["command"]:
        missing_commands.append("serve")

    result = {
        "root": root,
        "configFound": bool(cfg),
        "stack": cfg.get("stack") or stack_override or auto["stack"],
        "subtypes": subtypes,
        "packageManager": auto.get("packageManager", ""),
        "taskRunner": runner,
        "commands": commands,
        "commandSources": sources,
        # The sub-project the commands `cd` into ("" at the root): affected-test paths are relative to it.
        "subproject": subproject_choice,
        "missingCommands": missing_commands,
        "plan": plan,
        # Only `worktree.baseBranch` is read (the integration-branch fallback in project_brief).
        "worktree": cfg.get("worktree") if isinstance(cfg.get("worktree"), dict) else {},
        "ship": cfg.get("ship") if isinstance(cfg.get("ship"), dict) else {},
        # Gate tuning (env per worktree, affected tests, ...): read by gate_env / gate_run.
        "gate": cfg.get("gate") if isinstance(cfg.get("gate"), dict) else {},
        "verifyPolicy": verify_policy,
    }
    if facts:
        boundary = _boundary(root, result["gate"])
        result.update({
            "boundary": boundary,
            # The raw file: a malformed gate.integrationBranch is refused by the resolver, never dropped.
            "integrationBranch": _integration_branch(root, raw_cfg if isinstance(raw_cfg, dict) else {}),
            "verified": _verified(root, commands),
        })
        result["unknown"] = _unknown(root, result, boundary)
        result["states"] = _states(result)
    if subprojects:
        result["subprojects"] = subprojects
    if serve is not None:
        result["serve"] = serve
    if verify_warnings:
        result["verifyWarnings"] = verify_warnings
    # A key 3.0 does not read, or does not know: reported here and refused by every command that reads
    # the file (a key ignored in silence can switch a policy off). Present only when there is one.
    config_errors = _config_keys.errors(raw_cfg)
    config_path = os.path.join(root, "flow.config.json")
    if os.path.lexists(config_path):
        # A file that is there but cannot be parsed is not "no config": its policy is unknown.
        try:
            with open(config_path, encoding="utf-8") as fh:
                parsed = json.load(fh)
            if not isinstance(parsed, dict):
                config_errors = ["flow.config.json is not a JSON object"]
        except (OSError, ValueError) as exc:
            config_errors = ["flow.config.json cannot be read as JSON (%s)" % exc]
    # What the gate (`gate.alwaysRun`, `areas`, `testEvidence`, `certifier`) and the review policy
    # (`review.required`, `riskyPaths`) readers refuse is a configuration error too, so every command that
    # reads the file refuses with the same exit (126). `gateErrors` and `reviewErrors` keep saying which reader
    # found it; `configErrors` holds each problem once.
    gate_errors = _gate_declared.errors(result)
    if gate_errors:
        result["gateErrors"] = gate_errors
    # `review.required` is read by `rein status`; present only when the config declares a review block.
    review_errors = []
    if "review" in cfg:
        result["review"] = cfg["review"]
        review_errors = _risk.errors(result)
        if review_errors:
            result["reviewErrors"] = review_errors
    for problem in gate_errors + review_errors:
        if problem not in config_errors:
            config_errors = config_errors + [problem]
    if config_errors:
        result["configErrors"] = config_errors
    return result


def read_plan(root: str = ".", change: str = "", path: str = "", cfg: dict = None) -> dict:
    """The plan of `root`: `path` (a `--plan` file), else the resolved `plan.path`, else `<root>/tasks.md`.
    A config with a removed or unknown key is refused: where the plan is comes from it."""
    import plan as _plan

    cfg = cfg if cfg is not None else resolve(root, facts=False)
    if _config_keys.problem(cfg):
        return _plan.no_plan(change, "", _config_keys.problem(cfg))
    return _plan.read_plan(root, change=change, configured=path or (cfg.get("plan") or {}).get("path", ""))


if __name__ == "__main__":
    import sys

    print(json.dumps(resolve(sys.argv[1] if len(sys.argv) > 1 else "."), indent=2))
