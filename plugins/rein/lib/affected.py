"""Which tests a change can break: the per-task gate runs these, not the whole suite.

The full suite runs once per repo before the audit (the authoritative gate); a
task's gate only needs the tests its own change reaches. The strategy comes
from flow.config.json, per language, or is detected:

    "gate": {"affected": {"python": "pytest", "node": "vitest"}, "affectedMax": 40}

- `pytest`: changed test files, plus tests mapped from each changed module by
  name (`tests/**/test_<module>.py`, preferring a directory that mirrors the
  module's), plus tests that import the module (a grep of its dotted path).
  They run through `commands.testOne`, `{target}` receiving every file (a flag glued to it is repeated per file,
  as for `{tests}` and `{files}` below).
- `vitest` / `jest`: the runner's own dependency graph (`vitest related --run`,
  `jest --findRelatedTests`) over the changed source files. Detected only when the
  repo's test command (or the package script it names) is exactly one direct
  invocation of that runner, with no shell syntax, env assignment or cd.
- a command template with `{tests}` (mapped test files, e.g. sibling
  `*.spec.ts`) or `{files}` (changed source files).
- `testOne` (detected when only `commands.testOne` is known): mapped test files
  (sibling `*.spec.*`/`*.test.*`, the same names under `test/`, `tests/` or `__tests__/`, and the
  python mapping) through `testOne`.
- `full` (the default for anything else): the `test` slot.

A change of files that are not source (prose, data) selects nothing and runs no test at task level
(lint and typecheck still run). A changed source file the name mapper finds no test for runs the
full `test` slot: "no test is affected" would be a guess. More than `affectedMax` files, a change to dependencies or test configuration,
or a strategy that cannot be applied runs the full `test` slot instead.

"Nothing selected" is an answer only about files the mapper can reason about: Python and JS/TS
sources, and files that are plainly not code (prose, media). In a stack other than Python or Node
a changed file outside those (a Rust or Go source, a manifest, a script) runs the full `test` slot:
the sibling-file convention does not describe where such a stack keeps its tests.
"""

from __future__ import annotations

import hashlib
import json
import os
import posixpath
import re
import shlex

import gitcmd as _gitcmd

DEFAULT_MAX = 40
_TARGET_WORD = re.compile(r"(?:--[a-z][a-z0-9-]*=)?\{target\}")

_SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "env", "__pycache__", ".rein", "dist", "build",
              ".tox", ".nox", ".mypy_cache", ".pytest_cache", ".ruff_cache", "site-packages", ".next",
              "coverage", ".angular", ".turbo", ".cache"}
_JS_EXT = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".mts", ".cts", ".vue", ".svelte")
# A change to any of these can break any test: run the whole suite.
_PY_GLOBAL = ("pyproject.toml", "setup.cfg", "setup.py", "uv.lock", "poetry.lock", "Pipfile.lock",
              "pytest.ini", "tox.ini", "noxfile.py")
_PY_GLOBAL_PREFIX = ("requirements",)


def _py_global(name: str) -> bool:
    """A file whose change can affect every Python test: a manifest, a lockfile or the test config.
    `requirements*.txt` / `.in` are pip manifests; a module that happens to be called
    `requirements.py` is ordinary source (measured: one in proxima-api sent 56 task gates to the
    full suite)."""
    if name in _PY_GLOBAL:
        return True
    return name.startswith(_PY_GLOBAL_PREFIX) and not name.endswith(".py")
_JS_GLOBAL_RE = re.compile(r"^(package\.json|package-lock\.json|pnpm-lock\.yaml|yarn\.lock|bun\.lockb?|"
                           r"tsconfig.*\.json|(vitest|vite|jest)\.config\..*|\.babelrc.*|babel\.config\..*)$")
_ALIASES = {"node": ("node", "typescript", "javascript", "ts", "js"), "python": ("python", "py")}
_EXEC = {"pnpm": "pnpm exec", "yarn": "yarn", "bun": "bunx", "npm": "npx"}

# Files that plainly are not code: no test can depend on them through the mapper's reasoning. Nothing
# else outside Python/JS sources qualifies (a manifest, a script or a data file can be a test's input).
_NON_CODE_EXT = frozenset((".md", ".markdown", ".mdx", ".rst", ".txt", ".adoc", ".org", ".pdf",
                           ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico", ".svg",
                           ".woff", ".woff2", ".ttf", ".otf", ".eot", ".mp3", ".mp4", ".mov", ".wav"))
_NON_CODE_NAMES = frozenset(("LICENSE", "LICENCE", "NOTICE", "AUTHORS", "CONTRIBUTORS", "CODEOWNERS",
                             "README", "CHANGELOG", ".GITIGNORE", ".GITATTRIBUTES", ".EDITORCONFIG", ".GITKEEP"))
_TEST_DIRS = frozenset(("tests", "test", "fixtures", "testdata", "__snapshots__"))
_MAPPER_BASED = ("pytest", "testOne", "vitest", "jest")


def settings(resolved: dict) -> dict:
    block = (resolved or {}).get("gate")
    block = block if isinstance(block, dict) else {}
    cap = block.get("affectedMax")
    if isinstance(cap, bool) or not isinstance(cap, int) or cap < 1:
        cap = DEFAULT_MAX
    return {"affected": block.get("affected"), "max": cap}


def _language(resolved: dict) -> str:
    stack = str((resolved or {}).get("stack") or "")
    for lang, names in _ALIASES.items():
        if stack in names:
            return lang
    return stack


_SCRIPT_RE = re.compile(r"^(?:npm|pnpm|yarn|bun)(?:[ \t]+run)?[ \t]+([^\s]+)[ \t]*$")

# Shell syntax that makes a test command more than one invocation: none of these may appear in a
# command auto treats as the runner itself, nor in the package invocation it resolves.
SHELL_TOKENS = ("\n", "\r", ";", "&&", "||", "|", "&", "`", "$(", "<", ">")


def _has_shell_syntax(command: str) -> bool:
    return any(token in (command or "") for token in SHELL_TOKENS)


def _test_runner(commands: dict, base: str = "") -> str:
    """What `commands.test` really runs: a package script (`pnpm test`, `npm run test`) is read
    from `base`/package.json (its body must then be a direct invocation too); "" without one."""
    test = str(commands.get("test") or "")
    if not test.strip():
        return ""
    if _has_shell_syntax(test):
        return test  # never resolved as a script reference: `_runner` rejects it as it is
    test = test.strip()
    m = _SCRIPT_RE.match(test)
    if m and base:
        try:
            with open(os.path.join(base, "package.json"), encoding="utf-8") as fh:
                scripts = json.load(fh).get("scripts") or {}
        except (OSError, ValueError, AttributeError):
            scripts = {}
        if isinstance(scripts, dict) and isinstance(scripts.get(m.group(1)), str):
            return scripts[m.group(1)]
    return test


# The only test commands auto treats as the runner itself: ONE direct invocation of vitest or jest,
# optionally through npx/bunx, `pnpm|yarn|bun|npm exec [--]` or `pnpm|yarn <bin>`, with plain
# arguments. No shell syntax at all (&&, ;, |, redirects, subshells, $()/backticks, &), no env
# assignments, no cd: anything else is a command the related tests could not stand in for.
_DIRECT_RUNNER = re.compile(
    r"^(?:(?:npx|bunx)[ \t]+|(?:pnpm|yarn|bun|npm)[ \t]+exec[ \t]+(?:--[ \t]+)?|(?:pnpm|yarn)[ \t]+)?"
    r"(vitest|jest)(?:[ \t]+[^\s;&|<>()`$'\"\\]+)*$")


def _runner(command: str) -> str:
    """"vitest" or "jest" when `command` is exactly one direct invocation of it; "" otherwise.
    Any SHELL_TOKENS (a line break included: the shell runs each line) disqualifies it."""
    if _has_shell_syntax(command):
        return ""
    m = _DIRECT_RUNNER.match((command or "").strip(" \t"))
    return m.group(1) if m else ""


def strategy(resolved: dict, base: str = "") -> str:
    """The strategy name or command template for this repo; "full" when nothing applies.

    Auto picks `vitest related` / `jest --findRelatedTests` only when the repo's test command
    IS that runner: a repo tested through another runner (`ng test`, whose builder compiles
    templateUrl that bare vitest cannot) gets its own `testOne`, or the full suite."""
    cfg = settings(resolved)["affected"]
    lang = _language(resolved)
    value = ""
    if isinstance(cfg, str):
        value = cfg
    elif isinstance(cfg, dict):
        for name in _ALIASES.get(lang, (lang,)):
            if isinstance(cfg.get(name), str) and cfg[name].strip():
                value = cfg[name]
                break
    value = (value or "auto").strip()
    if value != "auto":
        return value
    commands = (resolved or {}).get("commands") or {}
    test = "%s %s" % (commands.get("test") or "", commands.get("testOne") or "")
    if lang == "python" and "pytest" in test:
        return "pytest"
    runner = _runner(_test_runner(commands, base))
    if runner:
        return runner
    if "{target}" in (commands.get("testOne") or ""):
        return "testOne"  # any runner: the mapped test files through its own testOne
    return "full"


def maps_stack(resolved: dict) -> bool:
    """Whether this project's tests are the kind the mapper reasons about (Python, Node): there the
    mapper's answer for any changed file stands as it always has."""
    return _language(resolved) in _ALIASES


def _mappable(path: str) -> bool:
    """A file the mapper can reason about: a Python or JS/TS source, or one that is plainly not code (and
    not inside a test, fixture or golden-file directory, where such a file is a test's own data)."""
    name = posixpath.basename(path)
    if name.endswith(".py") or name.endswith(_JS_EXT):
        return True
    folders = posixpath.dirname(path).split("/")
    if any(f.lower() in _TEST_DIRS or f.lower().startswith("golden") for f in folders):
        return False  # a test's input or expected output: prose and media there are data a test reads
    stem = name.upper().split(".", 1)[0] if not name.startswith(".") else name.upper()
    return (posixpath.splitext(name)[1].lower() in _NON_CODE_EXT or stem in _NON_CODE_NAMES
            or stem.startswith(("LICENSE", "LICENCE")))


def unmapped(resolved: dict, changed: list) -> list:
    """The changed files the mapper cannot reason about, for a project whose stack it does not map.
    Always empty for Python and Node, whose behaviour is unchanged."""
    if maps_stack(resolved):
        return []
    return sorted(p for p in changed if not _mappable(p))


def describe(resolved: dict, base: str = "") -> dict:
    """What the task gate does for this project, from the same decision `compute` makes:
    `{"strategy", "unmapped": "full" | "selection", "text"}`. `unmapped` is what happens to a changed
    file the mapper cannot reason about: the whole `test` slot runs ("full"), or the strategy's own
    selection stands ("selection"). The text is what `rein context` announces."""
    how = strategy(resolved, base)
    if how == "full":
        return {"strategy": how, "unmapped": "full", "text": "the task gate runs the whole suite"}
    if how in _MAPPER_BASED or "{tests}" in how:
        if maps_stack(resolved):
            return {"strategy": how, "unmapped": "selection",
                    "text": "the task gate runs only the tests the change reaches (%s); a changed source "
                            "file no test is mapped to runs the whole suite" % how}
        return {"strategy": how, "unmapped": "full",
                "text": "the task gate runs the whole suite unless every changed file is Python/JS source or "
                        "plainly not code (those select only the tests they reach)"}
    return {"strategy": how, "unmapped": "selection",
            "text": "the task gate runs the tests the declared strategy selects (%s)" % how}


# -- file helpers -------------------------------------------------------------

def _walk_tests(base: str, is_test) -> list:
    out = []
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS and not d.startswith(".")]
        for name in filenames:
            if is_test(name):
                out.append(os.path.relpath(os.path.join(dirpath, name), base).replace(os.sep, "/"))
    return sorted(out)


def _is_py_test(name: str) -> bool:
    return name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py"))


def _is_js_test(name: str) -> bool:
    return any(name.endswith(".spec" + e) or name.endswith(".test" + e) for e in _JS_EXT)


def _dotted(path: str) -> str:
    stem = path[:-3] if path.endswith(".py") else path
    parts = [p for p in stem.split("/") if p]
    if parts and parts[0] == "src":
        parts = parts[1:]
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _imports(text: str, dotted: str) -> bool:
    if not dotted:
        return False
    esc = re.escape(dotted)
    if re.search(r"^\s*(?:from|import)\s+%s(?:[\s.,]|$)" % esc, text, re.M):
        return True
    if "." not in dotted:
        return False
    parent, name = dotted.rsplit(".", 1)
    for m in re.finditer(r"^\s*from\s+%s\s+import\s+(\([^)]*\)|[^\n]*)" % re.escape(parent), text, re.M):
        if re.search(r"\b%s\b" % re.escape(name), m.group(1)):
            return True
    return False


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


# -- strategies ---------------------------------------------------------------

def _pytest_targets(base: str, changed: list) -> tuple:
    """`(targets, full_reason, orphans)` for python: full_reason is set when only the full suite will do;
    `orphans` are the changed modules no test is named for and no test imports."""
    tests = _walk_tests(base, _is_py_test)
    test_set = set(tests)
    found = set()
    modules = []
    for path in changed:
        name = posixpath.basename(path)
        if _py_global(name):
            return [], "%s changed: it can affect every test" % path, []
        if not path.endswith(".py"):
            continue
        if name == "conftest.py":
            folder = posixpath.dirname(path)
            found.update(t for t in tests if not folder or t.startswith(folder + "/"))
            continue
        if _is_py_test(name):
            if path in test_set:
                found.add(path)
            continue
        modules.append(path)
    reached = set()  # the modules some test is named for, or imports
    for path in modules:
        stem = posixpath.basename(path)[:-3]
        if stem == "__init__":
            stem = posixpath.basename(posixpath.dirname(path))
        named = [t for t in tests if posixpath.basename(t) in ("test_%s.py" % stem, "%s_test.py" % stem)]
        if named:
            src_dirs = {d for d in posixpath.dirname(path).split("/") if d and d != "src"}

            def score(t):
                return len(src_dirs & set(posixpath.dirname(t).split("/")))
            best = max(score(t) for t in named)
            found.update(t for t in named if score(t) == best)
            reached.add(path)
    dotted = {p: _dotted(p) for p in modules if _dotted(p)}
    if dotted:
        for t in tests:
            text = _read(os.path.join(base, t))
            hits = [p for p, d in dotted.items() if _imports(text, d)]
            if hits:
                found.add(t)
                reached.update(hits)
    return sorted(found), "", [p for p in modules if p not in reached]


_TEST_ROOTS = ("test", "tests", "__tests__")


def _sibling_tests(base: str, changed: list) -> tuple:
    """`(test files, orphans)`: each changed test file, and for each changed source file the tests named for
    it: next to it (`x.spec.ts`, `x.test.js`, `test_x.py`, `__tests__/x.test.js`) or under a top-level
    `test/`, `tests/` or `__tests__/` (flat, or mirroring the path below `src/`). `orphans` are the changed
    source files none was found for."""
    found, orphans = set(), []
    for path in changed:
        name = posixpath.basename(path)
        if _is_js_test(name) or _is_py_test(name):
            if os.path.isfile(os.path.join(base, path)):
                found.add(path)
            continue
        directory, _, _ = path.rpartition("/")
        stem, dot, ext = name.rpartition(".")
        if not dot:
            continue
        names = ("%s.spec.%s" % (stem, ext), "%s.test.%s" % (stem, ext), "test_%s.%s" % (stem, ext))
        below = directory.split("/", 1)[1] if directory.startswith("src/") else ("" if directory == "src" else directory)
        folders = [directory, posixpath.join(directory, "__tests__")]
        for top in _TEST_ROOTS:
            folders += [top, posixpath.join(top, below)]
        mine = {posixpath.normpath(posixpath.join(folder, candidate)) for folder in folders for candidate in names}
        mine = {rel for rel in mine if os.path.isfile(os.path.join(base, rel))}
        found.update(mine)
        if not mine and (name.endswith(".py") or name.endswith(_JS_EXT)):
            orphans.append(path)
    return sorted(found), orphans


def _js_sources(base: str, changed: list) -> tuple:
    """`(existing changed JS/TS files, full_reason)`."""
    out = []
    for path in changed:
        name = posixpath.basename(path)
        if _JS_GLOBAL_RE.match(name):
            return [], "%s changed: it can affect every test" % path
        if not path.endswith(_JS_EXT):
            continue
        if not os.path.isfile(os.path.join(base, path)):
            return [], "%s was deleted: its importers are not known" % path
        out.append(path)
    return sorted(out), ""


def _quoted(paths: list) -> str:
    return " ".join(shlex.quote(p) for p in paths)


_SHELL_OPERATORS = set(";&|()<>\n")


def _shell_words(template: str) -> list:
    """`template` as `(text, is_word)` pieces: runs of whitespace and shell operators (`; && | ( ) < >`)
    are not words; a word is what lies between them, quotes and escapes kept as written."""
    pieces, i, n = [], 0, len(template)
    while i < n:
        if template[i].isspace() or template[i] in _SHELL_OPERATORS:
            start = i
            while i < n and (template[i].isspace() or template[i] in _SHELL_OPERATORS):
                i += 1
            pieces.append((template[start:i], False))
            continue
        start, quote = i, None
        while i < n:
            c = template[i]
            if quote:
                if c == "\\" and quote == '"' and i + 1 < n:
                    i += 2
                    continue
                if c == quote:
                    quote = None
            elif c == "\\" and i + 1 < n:
                i += 2
                continue
            elif c in "'\"":
                quote = c
            elif c.isspace() or c in _SHELL_OPERATORS:
                break
            i += 1
        pieces.append((template[start:i], True))
    return pieces


def _quoted_segments(word: str) -> list:
    """The text between quotes in `word`, one entry per quoted run."""
    segments, quote, current = [], None, []
    i = 0
    while i < len(word):
        c = word[i]
        if quote:
            if c == "\\" and quote == '"' and i + 1 < len(word):
                current.append(word[i:i + 2])
                i += 2
                continue
            if c == quote:
                segments.append("".join(current))
                quote, current = None, []
            else:
                current.append(c)
        elif c == "\\" and i + 1 < len(word):
            i += 2
            continue
        elif c in "'\"":
            quote = c
        i += 1
    return segments


def _is_script(word: str, placeholder: str) -> bool:
    """The placeholder sits in a quoted string that holds more than itself and flag-like glue:
    a script (`sh -c 'pytest {target}'`), one argument whatever the number of files."""
    return any(placeholder in seg and re.search(r"\s", seg.replace(placeholder, ""))
               for seg in _quoted_segments(word))


def _fill(word: str, placeholder: str, value: str, prequoted: bool = False) -> str:
    """`word` with the placeholder replaced by `value`, escaped for the quoting it sits in. `value` is a
    path, or with `prequoted` text already quoted for a shell (several paths for a script)."""
    out, quote, i = [], None, 0
    while i < len(word):
        if word.startswith(placeholder, i):
            if quote == "'":
                out.append(value.replace("'", "'\\''"))
            elif quote == '"':
                out.append(re.sub(r'(["\\$`])', r"\\\1", value))
            else:
                out.append(value if prequoted else shlex.quote(value))
            i += len(placeholder)
            continue
        c = word[i]
        if quote:
            if c == "\\" and quote == '"' and i + 1 < len(word):
                out.append(word[i:i + 2])
                i += 2
                continue
            if c == quote:
                quote = None
        elif c == "\\" and i + 1 < len(word):
            out.append(word[i:i + 2])
            i += 2
            continue
        elif c in "'\"":
            quote = c
        out.append(c)
        i += 1
    return "".join(out)


def _unescape(content: str, quote: str) -> str:
    """The text a shell reads out of a quoted run: `"..."` drops the backslash before ", \\, $ and `."""
    return re.sub(r'\\(["\\$`])', r"\1", content) if quote == '"' else content


def _escape(text: str, quote: str) -> str:
    """`text` as the inside of a `quote`-quoted run."""
    return text.replace("'", "'\\''") if quote == "'" else re.sub(r'(["\\$`])', r"\\\1", text)


def _expand_script(word: str, placeholder: str, items: list) -> str:
    """A word with a quoted script (`sh -c 'ng test --include={target}'`): each script that holds the
    placeholder beside other words is expanded as a command line of its own (so a glued flag repeats,
    a loose placeholder joins), then quoted again for the quote around it."""
    out, i = [], 0
    while i < len(word):
        c = word[i]
        if c in "'\"":
            j = i + 1
            while j < len(word) and word[j] != c:
                j += 2 if (c == '"' and word[j] == "\\") else 1
            content = word[i + 1:j]
            if placeholder in content and re.search(r"\s", content.replace(placeholder, "")):
                inner = expand(_unescape(content, c), placeholder, items)
                out.append(c + _escape(inner, c) + c)
            else:
                out.append(word[i:j + 1])
            i = j + 1
        elif c == "\\" and i + 1 < len(word):
            out.append(word[i:i + 2])
            i += 2
        else:
            j = i
            while j < len(word) and word[j] not in "'\"\\":
                j += 1
            chunk = word[i:j]
            out.append(_fill(chunk, placeholder, _quoted(items), prequoted=True) if placeholder in chunk else chunk)
            i = j
    return "".join(out)


def expand(template: str, placeholder: str, items: list) -> str:
    """`template` with `placeholder` (`{target}`, `{tests}` or `{files}`) given every item, judged per shell
    word. A word that is just the placeholder becomes the items joined by spaces (`pytest -q a b`); a word
    that carries it glued to something (`--include={tests}`, `--include="{tests}"`) is repeated whole per
    item, each escaped for the quoting around it; one inside a quoted script (`sh -c 'pytest {target}'`)
    is replaced there once by all the items. Operators (`;`, `&&`, `|`...) and every other word stay as
    written."""
    out = []
    for text, is_word in _shell_words(template):
        if not is_word or placeholder not in text:
            out.append(text)
        elif text == placeholder:
            out.append(_quoted(items))
        elif _is_script(text, placeholder):  # one script argument: the script is expanded as a command of its own
            out.append(_expand_script(text, placeholder, items))
        else:
            out.append(" ".join(_fill(text, placeholder, item) for item in items))
    return "".join(out)


def split_target_template(template: str) -> tuple[str, str] | None:
    """Command prefix and optional flag prefix for an unquoted final target word."""
    before, sep, word = template.rpartition(" ")
    if before and _TARGET_WORD.fullmatch(word):
        return before + sep, word[:-len("{target}")]
    return None


def _mapped(base: str, changed: list) -> tuple:
    """`(targets, full_reason, orphans)` of the name mapper: sibling and test-folder files, plus the python
    mapping for `.py` files. A source file is an orphan only when neither finds it a test."""
    targets, orphans = _sibling_tests(base, changed)
    if any(p.endswith(".py") for p in changed):
        py, why, py_orphans = _pytest_targets(base, changed)
        if why:
            return [], why, []
        targets = sorted(set(targets) | set(py))
        orphans = [p for p in orphans if not p.endswith(".py") or p in py_orphans]
    return targets, "", orphans


def _relative(changed: list, sub: str) -> list:
    if not sub:
        return [posixpath.normpath(p) for p in changed]
    prefix = sub.rstrip("/") + "/"
    return [posixpath.normpath(p[len(prefix):]) for p in changed if p.startswith(prefix)]


def compute(root: str, resolved: dict, changed: list, *, base_ref: str = "") -> dict:
    """What the task-level test step runs for `changed` (paths relative to the repo root).

    `mode`: "none" (nothing selected: run no tests), "run" (`command` selects the
    affected tests), or "full" (the whole `test` slot, `reason` says why)."""
    resolved = resolved or {}
    commands = resolved.get("commands") or {}
    sub = str(resolved.get("subproject") or "")
    base = os.path.join(root, sub) if sub else root
    how = strategy(resolved, base)
    cap = settings(resolved)["max"]
    prefix = "cd %s && " % shlex.quote(sub) if sub else ""
    rel = _relative(changed, sub)
    out = {"strategy": how, "mode": "full", "command": "", "configured": "", "targets": [], "reason": ""}

    def full(reason):
        out.update(mode="full", reason=reason)
        return out

    def run(targets, command, configured):
        out.update(targets=targets)
        if not targets:
            out.update(mode="none", reason="no test is affected by the changed files")
            return out
        if len(targets) > cap:
            return full("%d affected files, more than gate.affectedMax (%d)" % (len(targets), cap))
        out.update(mode="run", command=command, configured=configured)
        return out

    def orphaned(orphans):
        """A changed source file no test is mapped to: "no test is affected" would be a guess."""
        if orphans:
            return full("%d changed source file(s) no test is mapped to (%s%s): the whole test command runs"
                        % (len(orphans), ", ".join(orphans[:5]), ", ..." if len(orphans) > 5 else ""))
        return None

    if how == "full":
        return full("no affected-test strategy for this repo (gate.affected)")
    if how in _MAPPER_BASED or "{tests}" in how:
        odd = unmapped(resolved, rel)
        if odd:
            return full("%d changed file(s) the affected-test mapper cannot map to a test (%s%s): "
                        "the whole test command runs" % (len(odd), ", ".join(odd[:5]),
                                                         ", ..." if len(odd) > 5 else ""))
    if how in ("pytest", "testOne"):
        one = commands.get("testOne") or ""
        if "{target}" not in one:
            return full("commands.testOne with {target} is not configured")
        targets, why, orphans = _pytest_targets(base, rel) if how == "pytest" else _mapped(base, rel)
        if why:
            return full(why)
        return orphaned(orphans) or run(targets, expand(one, "{target}", targets), one)
    if how in ("vitest", "jest"):
        sources, why = _js_sources(base, rel)
        if why:
            return full(why)
        runner = _EXEC.get(str(resolved.get("packageManager") or ""), "npx")
        if how == "vitest":
            template = "%s%s vitest related --run {files}" % (prefix, runner)
        else:
            template = "%s%s jest --findRelatedTests {files}" % (prefix, runner)
        return run(sources, expand(template, "{files}", sources), template)
    if "{tests}" in how or "{files}" in how:
        if "{tests}" in how:
            targets, why, orphans = _mapped(base, rel)
            if why:
                return full(why)
            return orphaned(orphans) or run(targets, expand(how, "{tests}", targets), how)
        if any(not os.path.isfile(os.path.join(base, path)) for path in rel):
            return full("the affected-test command cannot represent removed or missing paths")
        return run(rel, expand(how, "{files}", rel), how)
    return full("unknown gate.affected strategy %r" % how)


def _git_lines(root: str, *args: str) -> list:
    code, text = _gitcmd.run(root, *args)
    if code != 0:
        raise RuntimeError("git %s failed (exit %d)" % (args[0], code))
    return [line for line in text.splitlines() if line.strip()]


def changed_files(root: str, base: str) -> list:
    """Everything changed in `root` since `base`: commits (`base...HEAD`), uncommitted edits and
    new files, repo-relative and sorted. Rein's own `.rein/` is not a change. RuntimeError when
    git cannot say (an unknown base, not a checkout)."""
    found = set(_git_lines(root, "diff", "--no-renames", "--name-only", "%s...HEAD" % base))
    found.update(_git_lines(root, "diff", "--no-renames", "--name-only", "HEAD"))
    found.update(_git_lines(root, "ls-files", "--others", "--exclude-standard"))
    found.update(hidden_edits(root))
    return sorted(f for f in found if not f.startswith(".rein/"))


def hidden_edits(root: str) -> list:
    """Tracked files git was told not to look at (`update-index --assume-unchanged`, `--skip-worktree`) whose
    content is not what the index holds: no diff shows such an edit, so it is read here."""
    out = []
    code, raw = _gitcmd.run(root, "ls-files", "-v", "-z")
    if code != 0:
        raise RuntimeError("git ls-files failed (exit %d)" % code)
    # A sparse checkout marks every file it leaves out skip-worktree: absent there is not a deletion.
    sparse = _gitcmd.run(root, "config", "--bool", "core.sparseCheckout")[1].strip() == "true"
    flagged = [(e[:1], e[2:]) for e in raw.split("\0") if e[2:] and (e[:1].islower() or e[:1] == "S")]
    index = {}  # read once, by exact name: a pathspec would read `a?.py` as a pattern
    if flagged:
        for line in _gitcmd.run(root, "ls-files", "--stage", "-z")[1].split("\0"):
            meta, _, path = line.partition("\t")
            if path:
                index[path] = meta.split()[:2]
    for tag, name in flagged:
        present = os.path.lexists(os.path.join(root, name))
        if not present and sparse and tag in ("S", "s"):
            continue
        path = os.path.join(root, name)
        mode, held = (index.get(name, []) + ["", ""])[:2]
        if not present or not held:
            out.append(name)
        elif os.path.islink(path) or mode == "120000":  # a link is its text, never what it points at
            text = os.fsencode(os.readlink(path)) if os.path.islink(path) else None
            if text is None or mode != "120000" or hashlib.sha1(b"blob %d\0" % len(text) + text).hexdigest() != held:
                out.append(name)
        elif not os.path.isfile(path):  # a FIFO, a device, a directory where the file was
            out.append(name)
        elif (mode == "100755") != bool(os.stat(path).st_mode & 0o111) or (
                _gitcmd.run(root, "hash-object", "--", "./" + name)[1].strip() != held):
            out.append(name)
    return out
