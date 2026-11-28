"""Bounded source and component-resource impact for Angular's unit-test builder."""
from __future__ import annotations

import json
import os
import re
import subprocess

SOURCE = re.compile(r"src/(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+\.(?:ts|html|css|scss|sass|less)")
SPEC = re.compile(r"src/(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+\.(?:spec|test)\.ts")
GLOBAL_SOURCE = re.compile(r"(?:^|/)(?:main(?:\.[^.]+)?\.ts|[^/]+\.d\.ts|[^/]+\.routes\.ts|"
                           r"routes\.ts|[^/]*\.config\.ts|[^/]*\.module\.ts|test-setup\.ts)$")

# The installed compiler owns TypeScript syntax and configured module resolution.
# Build no program, execute no project code, and fail closed on unsupported inputs.
_ANALYZE = r"""
const fs = require('node:fs');
const path = require('node:path');
const { isBuiltin } = require('node:module');
const root = fs.realpathSync(process.cwd());
const ts = require(path.join(root, 'node_modules', 'typescript'));
const src = path.join(root, 'src');
const translations = path.join(root, 'public', 'i18n');
const request = JSON.parse(fs.readFileSync(0, 'utf8'));
const changed = new Set(request.changed.map(name => path.join(root, name)));
const graph = new Map();
const testFiles = new Set();
let bytesRead = 0;

function requireKnown(condition, reason) {
  if (!condition) throw new Error(reason);
}

function read(file) {
  requireKnown(fs.realpathSync(file) === file && file.startsWith(root + path.sep), 'non-local or linked input');
  const size = fs.statSync(file).size;
  bytesRead += size;
  requireKnown(size <= 4 * 1024 * 1024 && bytesRead <= 96 * 1024 * 1024, 'source graph exceeds analysis budget');
  return fs.readFileSync(file, 'utf8');
}

function config(file) {
  const parsed = ts.parseConfigFileTextToJson(file, read(file));
  requireKnown(!parsed.error && parsed.config, 'unreadable Angular or TypeScript configuration');
  return parsed.config;
}

function requireIsolatedTests(options) {
  const builder = path.join(root, 'node_modules', '@angular', 'build');
  const version = JSON.parse(fs.readFileSync(path.join(builder, 'package.json'), 'utf8')).version;
  const major = String(version).split('.')[0];
  requireKnown(['21', '22'].includes(major), 'unverified Angular unit-test builder version');
  if (major === '22') {
    requireKnown(options.isolate === true && !options.runnerConfig, 'Angular tests must explicitly enable file isolation');
    return;
  }
  requireKnown(typeof options.runnerConfig === 'string' && options.isolate === undefined,
               'Angular tests must explicitly enable file isolation');
  const file = path.resolve(root, options.runnerConfig);
  // Angular 21's native Vitest plugin merges test runner config after its
  // non-isolated defaults. Accept only a static isolation declaration.
  requireKnown(file.endsWith('.mjs') &&
               /^\s*export\s+default\s*\{\s*test\s*:\s*\{\s*isolate\s*:\s*true\s*,?\s*\}\s*,?\s*\}\s*;?\s*$/.test(read(file)),
               'unsupported Vitest runner configuration');
}

function topology() {
  const projects = Object.entries(config(path.join(root, 'angular.json')).projects || {});
  requireKnown(projects.length === 1, 'multiple Angular projects');
  const [name, project] = projects[0];
  const targets = project.architect || project.targets || {};
  const test = targets.test || {};
  const build = targets.build || {};
  const options = test.options || {};
  const supported = new Set(['runner', 'runnerConfig', 'tsConfig', 'setupFiles', 'providersFile', 'isolate', 'watch', 'buildTarget']);
  requireKnown(project.sourceRoot === 'src' && !project.root &&
               test.builder === '@angular/build:unit-test' &&
               ['@angular/build:application', '@angular-devkit/build-angular:application'].includes(build.builder) &&
               !test.defaultConfiguration && !Object.keys(test.configurations || {}).length &&
               Object.keys(options).every(key => supported.has(key)) &&
               (!options.runner || options.runner === 'vitest') && options.isolate !== false &&
               (!options.buildTarget || ['::development', name + ':build:development'].includes(options.buildTarget)),
               'custom Angular unit-test discovery or builder topology');
  requireIsolatedTests(options);
  const development = (build.configurations || {}).development;
  const dev = {...build.options, ...development};
  requireKnown(development && !(dev.fileReplacements || []).length && !dev.preserveSymlinks &&
               !(dev.scripts || []).length, 'unknown development build, replacements, symlinks or global scripts');
  const styleChange = [...changed].some(file => /\.(css|scss|sass|less)$/.test(file));
  for (const entry of dev.styles || []) {
    const input = typeof entry === 'string' ? entry : entry.input;
    requireKnown(typeof input === 'string', 'unknown global Angular stylesheet');
    const style = path.resolve(root, input);
    requireKnown(!changed.has(style) && (!styleChange || !/@(?:import|use|forward)\b/.test(read(style))),
                 'global Angular stylesheet or stylesheet imports');
  }
  const configured = path.resolve(root, options.tsConfig || 'tsconfig.spec.json');
  const host = {...ts.sys, readFile: file => path.resolve(file).startsWith(root + path.sep) ? ts.sys.readFile(file) : undefined};
  const parsed = ts.parseJsonConfigFileContent(config(configured), host, path.dirname(configured));
  requireKnown(!parsed.errors.length && !(parsed.projectReferences || []).length && !parsed.options.preserveSymlinks &&
               !(parsed.options.plugins || []).length &&
               ts.getEmitModuleResolutionKind(parsed.options) === ts.ModuleResolutionKind.Bundler,
               'unsupported TypeScript resolution, plugin or project references');
  const aliases = Object.values(parsed.options.paths || {}).flat();
  const aliasBase = parsed.options.baseUrl || path.dirname(configured);
  requireKnown(aliases.every(value => path.resolve(aliasBase, value).startsWith(root + path.sep)) &&
               (!parsed.options.baseUrl || path.resolve(parsed.options.baseUrl).startsWith(root)),
               'TypeScript aliases leave the workspace');
  const externalPolyfills = new Set(['zone.js', 'zone.js/testing', '@angular/localize/init']);
  const localPolyfills = (dev.polyfills || []).filter(name => !externalPolyfills.has(name));
  requireKnown(localPolyfills.every(name => typeof name === 'string' &&
               path.resolve(root, name).startsWith(src + path.sep)), 'unknown global Angular polyfill');
  const setup = [...(options.setupFiles || []), ...(options.providersFile ? [options.providersFile] : []), ...localPolyfills]
    .map(file => path.resolve(root, file));
  return {parsed, setup};
}

function literal(node) {
  return node && (ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)) ? node.text : null;
}

function componentResources(source, angularSymbols, angularNamespaces, entry) {
  for (const statement of source.statements.filter(ts.isClassDeclaration)) {
    for (const decorator of ts.getDecorators(statement) || []) {
      const expression = decorator.expression;
      if (!ts.isCallExpression(expression)) continue;
      const callee = expression.expression;
      const name = ts.isIdentifier(callee) ? angularSymbols.get(callee.text) :
        ts.isPropertyAccessExpression(callee) && ts.isIdentifier(callee.expression) &&
        angularNamespaces.has(callee.expression.text) ? callee.name.text : null;
      if (name === 'Injectable' || name === 'NgModule') entry.scope = true;
      if (name !== 'Component' && name !== 'Directive') continue;
      const metadata = expression.arguments[0];
      if (!metadata || !ts.isObjectLiteralExpression(metadata)) {
        entry.scope = true;
        if (name === 'Component') entry.unknownTemplate = entry.unknownStyle = true;
        continue;
      }
      for (const property of metadata.properties) {
        if (!property.name || !(ts.isIdentifier(property.name) || ts.isStringLiteral(property.name))) {
          entry.scope = true;
          if (name === 'Component') entry.unknownTemplate = entry.unknownStyle = true;
          continue;
        }
        const key = property.name.text;
        if (key === 'providers' || key === 'viewProviders') entry.scope = true;
        if (!['templateUrl', 'styleUrl', 'styleUrls'].includes(key)) continue;
        const value = ts.isPropertyAssignment(property) ? property.initializer : null;
        const values = key === 'styleUrls' && value && ts.isArrayLiteralExpression(value) ?
          value.elements.map(literal) : [literal(value)];
        if (values.includes(null) || key === 'styleUrls' && !ts.isArrayLiteralExpression(value)) {
          if (key === 'templateUrl') entry.unknownTemplate = true;
          else entry.unknownStyle = true;
          continue;
        }
        for (const relative of values) {
          const file = path.resolve(path.dirname(source.fileName), relative);
          requireKnown(file.startsWith(src + path.sep) && fs.existsSync(file), 'unresolved component resource');
          entry.dependencies.add(file);
        }
      }
    }
  }
}

function analyze(file, resolveModule, resourceChange, previous = undefined) {
  if (previous === undefined && graph.has(file)) return graph.get(file);
  requireKnown(graph.size < 9000, 'source graph exceeds file budget');
  if (file.startsWith(translations + path.sep)) {
    requireKnown(fs.statSync(file).isFile(), 'translation import must resolve to a regular JSON file');
  }
  const text = previous === undefined ? read(file) : previous;
  const entry = {dependencies: new Set(), opaque: false, dynamic: false, scope: false,
                 unknownTemplate: false, unknownStyle: false};
  if (previous === undefined) graph.set(file, entry);

  if (!/\.[cm]?[jt]sx?$/.test(file)) {
    if (file.startsWith(translations + path.sep)) JSON.parse(text);
    if (/\.(css|scss|sass|less)$/.test(file)) {
      // Stylesheet preprocessors can resolve partials, aliases and load paths.
      if (resourceChange.style) entry.unknownStyle = /@(?:import|use|forward)\b/.test(text);
      if (resourceChange.template) entry.unknownTemplate = /@(?:import|use|forward)\b[^;\n]*\.html\b/.test(text);
    }
    return entry;
  }

  const source = ts.createSourceFile(file, text, ts.ScriptTarget.Latest, true);
  requireKnown(!source.parseDiagnostics.length, 'TypeScript parse failed');
  const angularSymbols = new Map();
  const angularNamespaces = new Set();
  const vitestNames = new Set(['vi']);
  const references = new Map();

  function add(node, staticModule = false) {
    const value = literal(node);
    if (value === null) entry.dynamic = true;
    else references.set(value, references.get(value) !== false && staticModule && ts.isStringLiteral(node));
  }

  function inspect(node) {
    if (ts.isModuleDeclaration(node) && (ts.isStringLiteral(node.name) ||
        node.flags & ts.NodeFlags.GlobalAugmentation)) entry.scope = true;
    if ((ts.isImportDeclaration(node) || ts.isExportDeclaration(node)) && node.moduleSpecifier) {
      const specifier = literal(node.moduleSpecifier);
      add(node.moduleSpecifier, true);
      const binding = node.importClause?.namedBindings;
      if (specifier === '@angular/core' && binding) {
        if (ts.isNamespaceImport(binding)) angularNamespaces.add(binding.name.text);
        else for (const part of binding.elements) angularSymbols.set(part.name.text, (part.propertyName || part.name).text);
      }
      if (specifier === 'vitest' && binding && ts.isNamedImports(binding)) {
        for (const part of binding.elements) if ((part.propertyName || part.name).text === 'vi') vitestNames.add(part.name.text);
      }
    }
    if (ts.isImportEqualsDeclaration(node) && ts.isExternalModuleReference(node.moduleReference)) {
      add(node.moduleReference.expression);
    }
    if (ts.isImportTypeNode(node) && ts.isLiteralTypeNode(node.argument)) add(node.argument.literal);
    if (ts.isPropertyAssignment(node) && (ts.isIdentifier(node.name) || ts.isStringLiteral(node.name)) &&
        ['provide', 'providedIn', 'useFactory', 'useClass', 'useExisting', 'useValue'].includes(node.name.text)) {
      entry.scope = true;
    }
    if (ts.isNewExpression(node)) {
      const callee = node.expression;
      if (ts.isIdentifier(callee) && (callee.text === 'InjectionToken' ||
          angularSymbols.get(callee.text) === 'InjectionToken')) entry.scope = true;
      if (ts.isPropertyAccessExpression(callee) && callee.name.text === 'InjectionToken') entry.scope = true;
    }
    if (ts.isCallExpression(node)) {
      const call = node.expression;
      if (call.kind === ts.SyntaxKind.ImportKeyword ||
          ts.isIdentifier(call) && call.text === 'require') add(node.arguments[0]);
      if (ts.isIdentifier(call) && ['eval', 'Function', 'requireAsync'].includes(call.text)) entry.dynamic = true;
      if (ts.isPropertyAccessExpression(call)) {
        const owner = call.expression;
        const name = call.name.text;
        if (name === 'glob' && ts.isMetaProperty(owner) ||
            ['context', 'resolve'].includes(name) && ts.isIdentifier(owner) && owner.text === 'require') {
          entry.dynamic = true;
        }
        if (name === 'getBuiltinModule' && ts.isIdentifier(owner) && owner.text === 'process') entry.opaque = true;
        if (['mock', 'doMock', 'unmock', 'doUnmock', 'importActual', 'importMock'].includes(name) &&
            ts.isIdentifier(owner) && vitestNames.has(owner.text)) {
          const first = node.arguments[0];
          if (!(first && ts.isCallExpression(first) && first.expression.kind === ts.SyntaxKind.ImportKeyword)) add(first);
        }
      }
    }
    ts.forEachChild(node, inspect);
  }
  inspect(source);
  componentResources(source, angularSymbols, angularNamespaces, entry);
  requireKnown(!source.referencedFiles.length && !source.typeReferenceDirectives.length,
               'local triple-slash references require the full suite');

  for (const [name, staticModule] of references) {
    if (/^(?:node:)?(?:fs(?:\/promises)?|child_process|module|worker_threads|vm)$/.test(name) ||
        /^(?:glob|fast-glob|globby|execa|tinyglobby|chokidar|typescript|vite|webpack|rollup|esbuild|@babel\/core|@angular\/compiler-cli|vitest\/node)(?:\/|$)/.test(name)) {
      entry.opaque = true;
    }
    if (isBuiltin(name)) continue;
    const resolved = resolveModule(name, file);
    requireKnown(resolved, 'unresolved TypeScript import: ' + name);
    if (resolved.startsWith(src + path.sep)) entry.dependencies.add(path.normalize(resolved));
    else if (staticModule && /^\.\.?\//.test(name) && name.endsWith('.json') &&
             resolved.startsWith(translations + path.sep) &&
             path.posix.normalize(name) === name.replace(/^\.\//, '') &&
             resolved === path.resolve(path.dirname(file), name)) {
      entry.dependencies.add(resolved);
    } else if (!resolved.includes(path.sep + 'node_modules' + path.sep)) {
      // Local test scripts outside src are open-ended inputs. Retain their owner
      // as an opaque test but avoid assuming production code can import them safely.
      entry.opaque = true;
      if (!testFiles.has(file)) entry.dynamic = true;
    }
  }
  return entry;
}

function closure(file, resolveModule, resourceChange, visited = new Set()) {
  if (visited.has(file)) return visited;
  visited.add(file);
  for (const dependency of analyze(file, resolveModule, resourceChange).dependencies) {
    closure(dependency, resolveModule, resourceChange, visited);
  }
  return visited;
}

function unknownResource(entry, changedResource) {
  return changedResource.template && entry.unknownTemplate || changedResource.style && entry.unknownStyle;
}

function reverseClosure(sources, reverse) {
  const pending = [...sources];
  const reached = new Set();
  while (pending.length) {
    const file = pending.pop();
    if (reached.has(file)) continue;
    reached.add(file);
    for (const consumer of reverse.get(file) || []) pending.push(consumer);
  }
  return reached;
}

try {
  const {parsed, setup} = topology();
  const specs = ts.sys.readDirectory(src, ['.ts'], [], ['**/*.spec.ts', '**/*.test.ts']).sort();
  requireKnown(specs.length > 0 && specs.length <= 4000, 'Angular test discovery is missing or too broad');
  const configured = new Set(parsed.fileNames);
  requireKnown(specs.every(spec => configured.has(spec)), 'Angular discoveries differ from the spec TypeScript project');
  for (const spec of specs) testFiles.add(spec);

  const cache = ts.createModuleResolutionCache(root, name => name, parsed.options);
  function resolveModule(name, file) {
    if (name.startsWith('.') || path.isAbsolute(name)) {
      requireKnown(path.resolve(path.dirname(file), name).startsWith(root + path.sep),
                   'relative TypeScript import leaves the workspace');
    }
    return ts.resolveModuleName(name, file, parsed.options, ts.sys, cache).resolvedModule?.resolvedFileName;
  }
  const resourceChange = {
    template: [...changed].some(file => file.endsWith('.html')),
    style: [...changed].some(file => /\.(css|scss|sass|less)$/.test(file)),
  };
  for (const [name, content] of Object.entries(request.previous)) {
    const file = path.join(root, name);
    const prior = analyze(file, resolveModule, resourceChange, content);
    requireKnown(!prior.scope && !prior.dynamic && !prior.unknownTemplate && !prior.unknownStyle,
                 'previous Angular provider, loader or resource scope may widen impact');
  }
  for (const setupFile of setup) {
    requireKnown(setupFile.startsWith(src + path.sep), 'non-local Angular test setup');
    const shared = closure(setupFile, resolveModule, resourceChange);
    requireKnown(![...shared].some(file => changed.has(file) || graph.get(file).dynamic || graph.get(file).opaque ||
                 unknownResource(graph.get(file), resourceChange)), 'shared Angular test setup dependencies');
  }

  const sourceGraph = new Set();
  for (const spec of specs) closure(spec, resolveModule, resourceChange, sourceGraph);

  const reverse = new Map();
  const opaqueSources = [];
  for (const file of sourceGraph) {
    const entry = graph.get(file);
    requireKnown(!entry.dynamic || testFiles.has(file), 'dynamic dependency in Angular source or test helpers');
    requireKnown(!unknownResource(entry, resourceChange),
                 'unresolved Angular template or stylesheet topology at ' + path.relative(root, file));
    if (changed.has(file)) {
      requireKnown(testFiles.has(file) || !entry.scope && !entry.unknownTemplate && !entry.unknownStyle,
                   'Angular provider or component scope can widen impact');
    }
    if (entry.opaque || entry.dynamic) opaqueSources.push(file);
    for (const dependency of entry.dependencies) {
      if (!reverse.has(dependency)) reverse.set(dependency, []);
      reverse.get(dependency).push(file);
    }
  }

  requireKnown([...changed].every(file => sourceGraph.has(file)), 'changed inputs have no proven Angular test dependency');
  const impacted = reverseClosure(changed, reverse);
  const opaqueConsumers = reverseClosure(opaqueSources, reverse);
  const targets = specs.filter(spec => impacted.has(spec) || opaqueConsumers.has(spec))
    .map(spec => path.relative(root, spec));
  const opaque = specs.filter(spec => !impacted.has(spec) && opaqueConsumers.has(spec)).length;
  process.stdout.write(JSON.stringify({targets, opaque}));
} catch (error) {
  process.stdout.write(JSON.stringify({reason: String(error.message || error)}));
}
"""


def _previous_sources(root: str, base: str, changed: list[str]) -> dict:
    def git(*args):
        return subprocess.run(["git", "-C", root, *args], check=True, capture_output=True, timeout=3).stdout

    ancestor = git("merge-base", "--", base, "HEAD").decode().strip()
    sources = [name for name in changed if name.endswith(".ts") and not SPEC.fullmatch(name)]
    if not sources:
        return {}
    # ls-tree distinguishes a newly added module from a failed read.
    known = set(git("ls-tree", "-z", "--name-only", ancestor, "--", *sources).decode().split("\0"))
    previous = {}
    total_size = 0
    for name in sources:
        if name not in known:
            continue
        reference = ancestor + ":" + name
        size = int(git("cat-file", "-s", reference))
        total_size += size
        if size > 4 * 1024 * 1024 or total_size > 16 * 1024 * 1024:
            raise ValueError("prior source exceeds its size budget")
        previous[name] = git("show", reference).decode()
    return previous


def source_targets(root: str, changed: list[str], base: str) -> tuple[list[str], str, str]:
    """Return selected specs, a fallback reason, and optional decision evidence."""
    root = os.path.realpath(root)
    for name in changed:
        path = os.path.join(root, name)
        if (not SOURCE.fullmatch(name) or GLOBAL_SOURCE.search(name)
                or not os.path.isfile(path) or os.path.realpath(path) != path):
            return [], "Angular routes, shared configuration, missing or unsupported paths require the full suite", ""

    specs_only = all(SPEC.fullmatch(name) for name in changed)
    if not base and not specs_only:
        return [], "Angular source impact needs a known comparison base", ""
    try:
        request = {"changed": changed, "previous": {} if specs_only else _previous_sources(root, base, changed)}
        proc = subprocess.run(
            ["node", "--max-old-space-size=320", "-e", _ANALYZE],
            cwd=root, env={k: v for k, v in os.environ.items() if k not in ("NODE_OPTIONS", "NODE_PATH")},
            input=json.dumps(request), text=True, capture_output=True, check=False, timeout=12,
        )
        result = json.loads(proc.stdout) if proc.returncode == 0 else {}
        if isinstance(result, dict) and isinstance(result.get("reason"), str):
            return [], result["reason"], ""
        targets = result.get("targets") if isinstance(result, dict) else None
        if targets and isinstance(targets, list) and all(
                isinstance(name, str) and SPEC.fullmatch(name) and os.path.isfile(os.path.join(root, name))
                for name in targets):
            return targets, "", "%d Angular specs, including %d with opaque file or process reads" % (
                len(targets), result.get("opaque", 0))
    except (OSError, subprocess.SubprocessError, ValueError, TypeError):
        pass
    return [], "Angular source impact could not be established within its analysis budget", ""
