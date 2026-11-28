"""Which tests a change can break: the per-task gate runs these, not the whole suite.

The full suite runs once per repo before the audit (the authoritative gate); a
task's gate only needs the tests its own change reaches. The strategy comes
from flow.config.json, per language, or is detected:

    "gate": {"affected": {"python": "pytest", "node": "vitest"}, "affectedMax": 40}

- `pytest`: changed test files, plus tests mapped from each changed module by
  name (`tests/**/test_<module>.py`, preferring a directory that mirrors the
  module's), plus tests that import the module (a grep of its dotted path).
  They run through `commands.testOne`, `{target}` receiving every file (a flag glued to it is repeated per file).
- `vitest` / `jest`: the runner's own dependency graph (`vitest related --run`,
  `jest --findRelatedTests`) over the changed source files. Detected only when the
  repo's test command (or the package script it names) is exactly one direct
  invocation of that runner, with no shell syntax, env assignment or cd.
- a command template with `{tests}` (mapped test files, e.g. sibling
  `*.spec.ts`) or `{files}` (changed source files).
- `testOne` (detected when only `commands.testOne` is known): mapped test files
  (sibling `*.spec.*`/`*.test.*`, and the python mapping) through `testOne`.
- `angular` (opt in): isolated changed specs, or a bounded TypeScript and
  Angular component resource graph, through the native Angular builder.
  Unknown inputs, shared setup and provider scope require the full suite.
- `full` (the default for anything else): the `test` slot.

Nothing selected runs nothing at task level (lint and typecheck still run).
More than `affectedMax` files, a change to dependencies or test configuration,
or a strategy that cannot be applied runs the full `test` slot instead.
"""

from __future__ import annotations

import json
import os
import posixpath
import re
import shlex
import subprocess

import angular_impact

DEFAULT_MAX = 40

_SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "env", "__pycache__", ".rein", "dist", "build",
              ".tox", ".nox", ".mypy_cache", ".pytest_cache", ".ruff_cache", "site-packages", ".next",
              "coverage", ".angular", ".turbo", ".cache"}
_JS_EXT = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".mts", ".cts", ".vue", ".svelte")
# A change to any of these can break any test: run the whole suite.
_PY_GLOBAL = ("pyproject.toml", "setup.cfg", "setup.py", "uv.lock", "poetry.lock", "Pipfile.lock",
              "pytest.ini", "tox.ini", "noxfile.py")
_PY_GLOBAL_PREFIX = ("requirements",)
_JS_GLOBAL_RE = re.compile(r"^(package\.json|package-lock\.json|pnpm-lock\.yaml|yarn\.lock|bun\.lockb?|"
                           r"tsconfig.*\.json|(vitest|vite|jest)\.config\..*|\.babelrc.*|babel\.config\..*)$")
_ALIASES = {"node": ("node", "typescript", "javascript", "ts", "js"), "python": ("python", "py")}
_EXEC = {"pnpm": "pnpm exec", "yarn": "yarn", "bun": "bunx", "npm": "npx"}

STRATEGIES = ("pytest", "vitest", "jest", "testOne", "angular", "full")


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
    """`(targets, full_reason)` for python: full_reason is set when only the full suite will do."""
    tests = _walk_tests(base, _is_py_test)
    test_set = set(tests)
    found = set()
    modules = []
    for path in changed:
        name = posixpath.basename(path)
        if name in _PY_GLOBAL or name.startswith(_PY_GLOBAL_PREFIX):
            return [], "%s changed: it can affect every test" % path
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
    dotted = [d for d in (_dotted(p) for p in modules) if d]
    if dotted:
        for t in tests:
            if t in found:
                continue
            text = _read(os.path.join(base, t))
            if any(_imports(text, d) for d in dotted):
                found.add(t)
    return sorted(found), ""


def _sibling_tests(base: str, changed: list) -> list:
    found = set()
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
        for candidate in ("%s.spec.%s" % (stem, ext), "%s.test.%s" % (stem, ext), "test_%s.%s" % (stem, ext)):
            rel = posixpath.join(directory, candidate) if directory else candidate
            if os.path.isfile(os.path.join(base, rel)):
                found.add(rel)
    return sorted(found)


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


def _is_script(word: str) -> bool:
    """`{target}` sits in a quoted string that holds more than the placeholder and flag-like glue:
    a script (`sh -c 'pytest {target}'`), one argument whatever the number of files."""
    return any("{target}" in seg and re.search(r"\s", seg.replace("{target}", ""))
               for seg in _quoted_segments(word))


def _fill(word: str, value: str, prequoted: bool = False) -> str:
    """`word` with `{target}` replaced by `value`, escaped for the quoting it sits in. `value` is a
    path, or with `prequoted` text already quoted for a shell (several paths for a script)."""
    out, quote, i = [], None, 0
    while i < len(word):
        if word.startswith("{target}", i):
            if quote == "'":
                out.append(value.replace("'", "'\\''"))
            elif quote == '"':
                out.append(re.sub(r'(["\\$`])', r"\\\1", value))
            else:
                out.append(value if prequoted else shlex.quote(value))
            i += len("{target}")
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


def _expand_script(word: str, targets: list) -> str:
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
            if "{target}" in content and re.search(r"\s", content.replace("{target}", "")):
                inner = expand_target(_unescape(content, c), targets)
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
            out.append(_fill(chunk, _quoted(targets), prequoted=True) if "{target}" in chunk else chunk)
            i = j
    return "".join(out)


def expand_target(template: str, targets: list) -> str:
    """`template` with its `{target}` given every file, judged per shell word. A word that is just
    `{target}` becomes the files joined by spaces (`pytest -q a b`); a word that carries it glued to
    something (`--include={target}`, `--include="{target}"`) is repeated whole per file, each file
    escaped for the quoting around it; one inside a quoted script (`sh -c 'pytest {target}'`) is
    replaced there once by all the files. Operators (`;`, `&&`, `|`...) and every other word stay as
    written."""
    out = []
    for text, is_word in _shell_words(template):
        if not is_word or "{target}" not in text:
            out.append(text)
        elif text == "{target}":
            out.append(_quoted(targets))
        elif _is_script(text):  # one script argument: the script is expanded as a command of its own
            out.append(_expand_script(text, targets))
        else:
            out.append(" ".join(_fill(text, t) for t in targets))
    return "".join(out)


def _relative(changed: list, sub: str) -> list:
    if not sub:
        return [posixpath.normpath(p) for p in changed]
    prefix = sub.rstrip("/") + "/"
    return [posixpath.normpath(p[len(prefix):]) for p in changed if p.startswith(prefix)]


_ANGULAR_SPEC = re.compile(r"src/(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+\.spec\.ts")
_ANGULAR_IMPORT = re.compile(r"\b(?:import|require)\s*\(\s*")
_ANGULAR_STATIC_ARGUMENT = re.compile(r"""(['"])(?:\\.|(?!\1).)*?\1\s*[),]""", re.S)
_ANGULAR_CONFIG_MATCHERS = (
    r'"runnerConfig"[[:space:]]*:[[:space:]]*(true|"[^"]+")',
    r'"?isolate"?[[:space:]]*:[[:space:]]*false',
)


_ANGULAR_LOADER_CHECK = """
const ts = require('typescript');
const fs = require('node:fs');

function dynamicLoader(node) {
  if (ts.isCallExpression(node)) {
    const call = node.expression;
    const bareImport = call.kind === ts.SyntaxKind.ImportKeyword || (ts.isIdentifier(call) && call.text === 'require');
    if (bareImport) {
      const target = node.arguments[0];
      if (!target || !(ts.isStringLiteral(target) || ts.isNoSubstitutionTemplateLiteral(target))) return true;
    }
    if (ts.isPropertyAccessExpression(call) &&
        (call.name.text === 'glob' && ts.isMetaProperty(call.expression) ||
         call.name.text === 'context' && ts.isIdentifier(call.expression) && call.expression.text === 'require')) return true;
  }
  return !!ts.forEachChild(node, child => dynamicLoader(child) || undefined);
}

for (const path of process.argv.slice(1)) {
  const source = ts.createSourceFile(path, fs.readFileSync(path, 'utf8'), ts.ScriptTarget.Latest);
  if (source.parseDiagnostics.length || dynamicLoader(source)) process.exit(1);
}
"""


def _angular_grep(base: str, matchers: list[str], paths: list[str]) -> set[str]:
    patterns = [arg for matcher in matchers for arg in ("-e", matcher)]
    found = subprocess.run(["git", "-C", base, "grep", "-I", "-l", "-z", "--untracked",
                            "--exclude-standard", "-E", *patterns, "--", *paths],
                           capture_output=True, check=False, timeout=5)
    if found.returncode not in (0, 1):
        raise OSError("could not inspect Angular test references")
    return {os.fsdecode(path) for path in found.stdout.split(b"\0") if path}


def _may_have_dynamic_angular_loader(path: str) -> bool:
    with open(path, encoding="utf-8") as source:
        content = source.read()
    if "import.meta.glob" in content or "require.context" in content:
        return True
    # Literal imports remain safe when Angular code wraps the argument onto
    # another line. Calls without arguments include prose such as "import()".
    return any(content[call.end():call.end() + 1] != ")"
               and not _ANGULAR_STATIC_ARGUMENT.match(content, call.end())
               for call in _ANGULAR_IMPORT.finditer(content))


def _angular_specs(base: str, changed: list[str]) -> tuple[list[str], str]:
    """Narrow Angular's native test discovery only for isolated test entry-point edits."""
    physical = os.path.realpath(base)
    if any(not _ANGULAR_SPEC.fullmatch(path) or not os.path.isfile(os.path.join(base, path))
           or os.path.realpath(os.path.join(base, path)) != os.path.join(physical, path)
           for path in changed):
        return [], "Angular source, template, configuration or missing paths require the full suite"
    if not changed:
        return [], ""
    targets = sorted(set(changed))
    names = sorted({posixpath.basename(path)[:-len(".ts")] for path in targets})
    try:
        matches = [*(re.escape(name) for name in names), *_ANGULAR_CONFIG_MATCHERS]
        references = _angular_grep(base, matches, ["*.ts", "*.tsx", "*.js", "*.mjs", "*.cjs", "*.json"])
        if references.difference(targets):
            return [], "an Angular spec may be shared or selected through custom test setup"
        candidates = _angular_grep(base, [r"(import|require)[[:space:]]*(\(|$)",
                                          r"import\.meta\.glob|require\.context"],
                                   ["src/*.ts", "src/*.tsx", "src/*.js", "src/*.mjs", "src/*.cjs"])
        suspects = sorted(path for path in candidates.difference(targets)
                          if _may_have_dynamic_angular_loader(os.path.join(base, path)))
        if suspects:
            parsed = subprocess.run(["node", "-e", _ANGULAR_LOADER_CHECK, "--", *suspects], cwd=base,
                                    capture_output=True, check=False, timeout=5)
            if parsed.returncode:
                return [], "Angular dynamic test dependencies require the full suite"
    except (OSError, subprocess.TimeoutExpired, UnicodeError):
        return [], "Angular spec references could not be checked"
    return targets, ""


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

    if how == "full":
        return full("no affected-test strategy for this repo (gate.affected)")
    if how == "angular":
        one = commands.get("testOne") or ""
        if "{target}" not in one or len(rel) != len(changed):
            return full("Angular test target or paths outside the configured project are uncertain")
        if len(rel) > min(DEFAULT_MAX, cap):
            return full("Angular change exceeds the input limit (%d paths)" % min(DEFAULT_MAX, cap))
        if all(_ANGULAR_SPEC.fullmatch(path) for path in rel):
            targets, why = _angular_specs(base, rel)
        else:
            if sub:
                return full("Angular source impact currently requires a workspace-root project")
            targets, why, evidence = angular_impact.source_targets(base, rel, base_ref)
            out["reason"] = evidence
        return full(why) if why else run(targets, expand_target(one, targets), one)
    if how in ("pytest", "testOne"):
        one = commands.get("testOne") or ""
        if "{target}" not in one:
            return full("commands.testOne with {target} is not configured")
        if how == "pytest":
            targets, why = _pytest_targets(base, rel)
        else:
            targets, why = _sibling_tests(base, rel), ""
            if any(p.endswith(".py") for p in rel):
                py, why = _pytest_targets(base, rel)
                targets = sorted(set(targets) | set(py))
        if why:
            return full(why)
        return run(targets, expand_target(one, targets), one)
    if how in ("vitest", "jest"):
        sources, why = _js_sources(base, rel)
        if why:
            return full(why)
        runner = _EXEC.get(str(resolved.get("packageManager") or ""), "npx")
        if how == "vitest":
            template = "%s%s vitest related --run {files}" % (prefix, runner)
        else:
            template = "%s%s jest --findRelatedTests {files}" % (prefix, runner)
        return run(sources, template.replace("{files}", _quoted(sources)), template)
    if "{tests}" in how or "{files}" in how:
        if "{tests}" in how:
            targets = _sibling_tests(base, rel)
            if any(p.endswith(".py") for p in rel):
                py, why = _pytest_targets(base, rel)
                if why:
                    return full(why)
                targets = sorted(set(targets) | set(py))
            return run(targets, how.replace("{tests}", _quoted(targets)), how)
        if any(not os.path.isfile(os.path.join(base, path)) for path in rel):
            return full("the affected-test command cannot represent removed or missing paths")
        return run(rel, how.replace("{files}", _quoted(rel)), how)
    return full("unknown gate.affected strategy %r" % how)


def _git_lines(root: str, *args: str) -> list:
    try:
        proc = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True)
    except OSError as exc:
        raise RuntimeError("git could not run: %s" % exc)
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout).strip()[:500] or "git %s failed" % args[0])
    return [line for line in proc.stdout.splitlines() if line.strip()]


def changed_files(root: str, base: str) -> list:
    """Everything changed in `root` since `base`: commits (`base...HEAD`), uncommitted edits and
    new files, repo-relative and sorted. Rein's own `.rein/` is not a change. RuntimeError when
    git cannot say (an unknown base, not a checkout)."""
    found = set(_git_lines(root, "diff", "--no-renames", "--name-only", "%s...HEAD" % base))
    found.update(_git_lines(root, "diff", "--no-renames", "--name-only", "HEAD"))
    found.update(_git_lines(root, "ls-files", "--others", "--exclude-standard"))
    return sorted(f for f in found if not f.startswith(".rein/"))
