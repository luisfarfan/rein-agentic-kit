"""Candidate heavy-Verification detectors D0..D3. Pure Python. Reads REIN lib and the PROXIMA clones read-only.
Each detector: f(line) -> bool (True = flagged HEAVY / not-targeted). line = {'repo','cmd'}."""
import sys, os, re, json, glob, shlex, statistics, collections
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '..', '..', '..')), 'plugins', 'rein', 'lib'))
import detect, verification_scope as vs

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.environ.get('LAB_PRODUCT_ROOT', '')  # the product workspace to evaluate; unset = none
_CTX_FILE = os.path.join(HERE, 'repo_ctx.json')  # real repos' resolved commands: lab-only, never committed
CTX = json.load(open(_CTX_FILE)) if os.path.exists(_CTX_FILE) else {}

# ---------------------------------------------------------------- D0: REIN 2.5.2, the real function
_resolved = {}
def _res(repo):
    if repo not in _resolved: _resolved[repo] = detect.resolve(os.path.join(ROOT, repo))
    return _resolved[repo]
def d0(line):
    _t, deferred = vs.split(line['cmd'], _res(line['repo']))
    return bool(deferred)

# ---------------------------------------------------------------- D1: alias resolution + structural rules
ENV = re.compile(r'''^(?:[A-Za-z_][A-Za-z0-9_]*=(?:"[^"]*"|'[^']*'|[^\s'"]*)\s+)+''')
PATHISH = re.compile(r'[/\\]|\.(?:py|ts|tsx|js|mjs|cjs|rs|go|dart|java|rb|spec|test)\b|::')
NARROW_FLAG = re.compile(r'(?:^|\s)(?:--include[= ]|--filter[= ]|--grep[= ]|-g\s|-k\s|-t\s|-run[= ]|--testNamePattern|--test-name-pattern|--lf\b|--ff\b|related\b|--list\b|--only\b)')
HEAVY_NAMES = {'ci', 'validate', 'verify', 'all', 'check:all', 'test:all', 'test:e2e', 'e2e', 'nightly'}  # package/mise task names that are whole-repo by convention
BUILD_RX = re.compile(r'\b(?:ng|astro|vite|next|nuxt|webpack|rollup)\s+build\b|\b(?:go|cargo|gradlew?|mvn)\s+(?:build|assemble|package)\b|\bdocker\s+build\b|\bflutter\s+build\b|\bcdk\s+synth\b|\b(?:pnpm|npm|yarn|bun)\s+(?:-{1,2}\S+\s+(?:\S+\s+)?)*(?:run\s+)?build(?::\w+)?(?:\s|$)')
RUNNER_NAMES = r'(?:pytest|py\.test|vitest|jest|mocha|playwright\s+test|cypress\s+run|ng\s+test|flutter\s+test|cargo\s+test|go\s+test|unittest|node\s+--test|test-harness\.sh)'

def _norm(s): return ' '.join((s or '').split())

def _split_parts(text):
    """Quote-aware split on && || ; | and newlines (outside '...' and "..."). Shell keywords (if/then/else/fi/do/done) are dropped."""
    text = text.replace('\\\n', ' ')
    parts, cur, q, i = [], [], '', 0
    while i < len(text):
        ch = text[i]
        if q:
            cur.append(ch)
            if ch == '\\' and q == '"' and i + 1 < len(text): cur.append(text[i + 1]); i += 1
            elif ch == q: q = ''
        elif ch in '\'"': q = ch; cur.append(ch)
        elif ch == '\\' and i + 1 < len(text): cur.append(ch); cur.append(text[i + 1]); i += 1
        elif text.startswith('&&', i) or text.startswith('||', i): parts.append(''.join(cur)); cur = []; i += 1
        elif ch in ';|\n': parts.append(''.join(cur)); cur = []
        else: cur.append(ch)
        i += 1
    parts.append(''.join(cur))
    out = []
    for p in parts:
        p = re.sub(r'^(?:if|then|else|elif|do|while|fi|done|case|esac)\b\s*', '', p.strip()).strip()
        if p and p not in ('fi', 'done', 'esac'): out.append(p)
    return out

def _unwrap(part):
    """Peel env assignments, `exec`, the execution-engine wrapper, `sh -c '...'`. Returns (env_text, inner, trailing_args)."""
    p = part.strip()
    env = ''
    m = ENV.match(p)
    if m: env, p = m.group(0), p[m.end():]
    p = re.sub(r'^exec\s+', '', p)
    m = re.match(r'''^(?:python3?\s+)?"?\$\{?engine\}?"?\s+run\s+(?:--(?:profile|iteration-workers)\s+\S+\s+)*--\s+(.*)$''', p, re.S)
    if m: p = re.sub(r'^exec\s+', '', m.group(1).strip())
    m = re.match(r'''^(?:sh|bash)\s+-c\s+(?:(')(.*?)'|(")(.*?)")(.*)$''', p, re.S)
    if m: return env, (m.group(2) if m.group(1) else m.group(4)), m.group(5).strip(), True
    return env, p, '', (p != part.strip() and p != ENV.sub('', part.strip()).strip() and p != re.sub(r'^exec\s+', '', ENV.sub('', part.strip()).strip()))

def _narrowing(args):
    """True if the argument string names a test file / id / filter."""
    return bool(NARROW_FLAG.search(' ' + args)) or any(PATHISH.search(t) and not t.startswith('--workers') and not t.startswith('--config') and not t.startswith('-c') for t in args.split() if not t.startswith('-') or '=' in t and t.startswith('--include'))

def _pytest_scope_narrow(args):
    if re.search(r'(?:^|\s)-k\s|--lf|--ff', ' ' + args): return True
    pos, toks, i = [], args.split(), 0
    skip = {'-k', '-m', '-n', '-p', '-c', '--maxfail', '--tb', '--dist', '--timeout', '--cov', '-o', '--ignore', '--deselect', '--durations', '-W', '--rootdir'}
    while i < len(toks):
        t = toks[i]
        if t in skip: i += 2; continue
        if t.startswith('-'): i += 1; continue
        pos.append(t); i += 1
    if not pos: return False
    for t in pos:
        t = t.split('::')[0]
        if t.endswith('.py') or '::' in t: return True
        if len([s for s in t.strip('/').split('/') if s]) >= 3: return True   # a domain sub-directory
    return False

def _task_lookup(ctx, name):
    m = ctx['mise']
    if name in m: return m[name]
    for k, v in m.items():
        al = v.get('alias') or []
        if isinstance(al, str): al = [al]
        if name in al: return v
    return None

def _script_body(repo, rel, nlines=60):
    f = os.path.join(ROOT, repo, rel)
    if not os.path.isfile(f): return None
    try: txt = open(f, errors='replace').read().splitlines()
    except Exception: return None
    return '\n'.join([x for x in txt if x.strip() and not x.strip().startswith('#')][:nlines])

def _is_suite_cmd(part, ctx):
    cfg = ctx['flow_commands']; fv = ctx['flow_gate'].get('fullVerify')
    cands = [cfg.get('test'), cfg.get('build')] + ([fv] if isinstance(fv, str) else list(fv or []))
    n = _norm(part)
    return any(isinstance(c, str) and '{' not in c and _norm(c) == n for c in cands)

def heavy_text(text, repo, depth=0, trail=None):
    """Return a reason string if running `text` (a command line or script body) is heavy, else ''."""
    ctx = CTX.get(repo)
    if ctx is None or depth > 4: return ''
    for part in _split_parts(text):
        r = _part(part, repo, ctx, depth)
        if r: return r
    return ''

def _part(part, repo, ctx, depth):
    env, p, trail, wrapped = _unwrap(part)
    m = re.match(r"""^[A-Za-z_]\w*=(?:'(.*)'|"(.*)")$""", p, re.S)   # var='cmd && cmd': the value is a command line
    if m and re.search(r'\s', m.group(1) or m.group(2) or ''):
        return heavy_text(m.group(1) or m.group(2), repo, depth)
    if wrapped:   # engine / sh -c: same depth; trailing words are $0/$1 of sh -c, forwarded only if the script uses "$@"
        return heavy_text(env + p + ((' ' + trail) if ('$@' in p and trail) else ''), repo, depth)
    envtxt = env
    low = p.lower()
    env_narrow = bool(re.search(r'PYTEST_ADDOPTS=\S*\s*-k|PYTEST_ADDOPTS=[\'"][^\'"]*-k\s', envtxt))
    if _is_suite_cmd(p, ctx) and not env_narrow: return 'equals repo suite/build/fullVerify'
    if re.match(r'^cd\s', p): return ''
    if re.search(r'\brein(?:\.py)?\s+gate\b|bin/rein\s+gate', low): return 'nested rein gate'
    # env-narrowed runner (PYTEST_ADDOPTS='-k x')
    # e2e
    m = re.search(r'\b(playwright\s+test|cypress\s+run)\b(.*)$', p)
    if m:
        args = m.group(2)
        if re.search(r'--list\b|--grep|(?:^|\s)-g\s', args): return ''
        toks, pos, i = args.split(), [], 0
        while i < len(toks):
            if toks[i] in ('--config', '-c', '--workers', '-j', '--project', '--reporter'): i += 2; continue
            if toks[i].startswith('-') or toks[i] in ('"$@"', '$@', '"$1"'): i += 1; continue
            pos.append(toks[i]); i += 1
        # a spec file or a bare spec-name filter narrows; a directory or nothing does not
        if any(re.search(r'\.(?:ts|js|mjs)$', t) or '/' not in t for t in pos): return ''
        return 'e2e runner without a spec file'
    # builds
    if BUILD_RX.search(low): return 'build'
    if re.match(r'^(?:npx\s+|pnpm\s+exec\s+)?tsc\b', p) and '--noemit' not in low and '-p ' not in low and '--build' not in low:
        return 'tsc emit (build)'
    # direct test runners
    m = re.search(r'(?:^|\s)(?:python3?\s+-m\s+)?(pytest)\b(.*)$', p)
    if m and 'rein' not in p.split('pytest')[0][-20:]:
        if env_narrow or _pytest_scope_narrow(m.group(2)): return ''
        return 'pytest without file/test id'
    if re.search(r'\bunittest\b', low):
        return '' if re.search(r'unittest\s+(?:\S+\.)+\w+|-p\s', low) else 'unittest discover'
    m = re.search(r'\b(vitest|jest)\b(.*)$', p)
    if m:
        args = m.group(2)
        if _narrowing(args.replace('run', '', 1)): return ''
        return m.group(1) + ' without file'
    m = re.search(r'\bng\s+test\b(.*)$', p)
    if m: return '' if NARROW_FLAG.search(' ' + m.group(1)) else 'ng test without --include/--filter'
    if re.search(r'\bflutter\s+test\b', low): return '' if re.search(r'flutter\s+test\s+[^-\s]', low) else 'flutter test whole'
    m = re.search(r'\bgo\s+test\b(.*)$', p)
    if m: return '' if re.search(r'-run[= ]', m.group(1)) or not re.search(r'\./\.\.\.', m.group(1)) else 'go test ./...'
    if re.search(r'\bcargo\s+test\b', low): return '' if re.search(r'cargo\s+test\s+[a-z_:]+(?:\s|$)', low) and False else 'cargo test whole'
    if re.search(r'test-harness\.sh', low): return 'test harness'
    # mise tasks
    m = re.match(r'^mise\s+run\s+(\S+)(.*)$', p)
    if m:
        name, rest = m.group(1), m.group(2)
        args = rest.split(' -- ', 1)[1] if ' -- ' in rest else (rest.split('--', 1)[1] if rest.strip().startswith('--') else '')
        if env_narrow: return ''
        t = _task_lookup(ctx, name)
        if t is None:
            return 'task name %s (unresolved)' % name if name in HEAVY_NAMES else ''
        run = t['run'] if isinstance(t['run'], str) else '; '.join(t['run'] or [])
        # arguments are appended to the run command; narrowing only counts if they reach the runner
        forwarded = '$@' in run or 'sh -c' not in run
        if args and forwarded and _narrowing(args): return ''
        for d in list(t['depends']) + list(t['depends_post']):
            r = _part('mise run ' + d, repo, ctx, depth + 1) if depth < 2 else ''
            if r and not re.match(r'^(?:lint|gen)', d): return 'depends %s: %s' % (d, r)
        r = heavy_text(run, repo, depth + 1)
        if r: return 'mise %s: %s' % (name, r)
        if name in HEAVY_NAMES and not run.strip() and not (t['depends'] or t['depends_post']): return 'task name %s' % name
        return ''
    # package scripts
    m = re.match(r'^(?:pnpm|npm|yarn|bun)\s+(?:-s\s+)?(?:run\s+)?([\w:.\-]+)(.*)$', p)
    if m and not re.match(r'^(?:pnpm|npm|yarn|bun)\s+(?:exec|dlx|x)\b', p):
        name, rest = m.group(1), m.group(2)
        if name in ('install', 'i', 'ci', 'add') and not rest.strip(): return 'task name ci' if name == 'ci' else ''
        body = ctx['pkg'].get(name)
        if body is None:
            return 'script name %s (unresolved)' % name if name in HEAVY_NAMES else ''
        args = rest.split(' -- ', 1)[1] if ' -- ' in rest else rest
        if body and depth < 2:
            r = heavy_text(body + ' ' + args if args.strip() else body, repo, depth + 1)
            if r: return 'pkg %s: %s' % (name, r)
        if name in HEAVY_NAMES and not body: return 'script name %s' % name
        return ''
    # scripts: sh scripts/x.sh / ./scripts/x.sh
    m = re.match(r'^(?:sh|bash|zsh)\s+(\S+\.sh)\b(.*)$', p) or re.match(r'^\./?(scripts/\S+)(.*)$', p)
    if m and depth < 2:
        body = _script_body(repo, m.group(1))
        if body:
            r = heavy_text(body, repo, depth + 1)
            if r: return 'script %s: %s' % (m.group(1), r)
    # node/tsx/python script whose own name says verify/ci/test: scan its body for a whole-suite runner
    m = re.match(r'^(?:node(?:\s+--\S+)*|tsx|python3?|uv\s+run\s+python)\s+(\S+\.(?:cjs|mjs|js|ts|py))\b(.*)$', p)
    if m and depth < 3 and re.search(r'(?:^|/)(?:ci|verify|test)[\w\-/]*|(?:verify|test)[\w\-]*\.', m.group(1)):
        f = os.path.join(ROOT, repo, m.group(1))
        if os.path.isfile(f):
            body = open(f, errors='replace').read()
            if re.search(r"""['"]ng['"],\s*['"]test['"]|\bng\s+test\b|\bvitest\s+run\b|playwright\s+test|\bpytest\b|['"]test['"],\s*['"]--""", body):
                if not (m.group(2) and _narrowing(m.group(2))): return 'script %s runs a runner' % m.group(1)
    return ''

def d1(line):
    return bool(heavy_text(line['cmd'], line['repo']))
def d1_reason(line):
    return heavy_text(line['cmd'], line['repo'])

# ---------------------------------------------------------------- D2: D1 + measured gate-log duration per command family
def canon(cmd):
    c = ENV.sub('', cmd.strip())
    c = re.sub(r'\{(?:target|files|tests)\}', '<p>', c)
    out = []
    toks = c.split()
    i = 0
    while i < len(toks):
        t = toks[i]
        if t in ('--include', '--filter', '-k', '-t', '--grep'): out.append('<n>'); i += 2; continue
        if re.match(r'^--(?:include|filter|grep)=', t): out.append('<n>'); i += 1; continue
        if t == '--': i += 1; continue
        if PATHISH.search(t) and not t.startswith('-') and not t.startswith('-c'): out.append('<p>')
        elif t.startswith('--') and '=' in t and not t.startswith(('--watch', '--config')): out.append(t.split('=')[0] + '=<v>')
        else: out.append(t)
        i += 1
    # collapse repeated markers
    res = []
    for t in out:
        if res and res[-1] == t and t in ('<p>', '<n>'): continue
        res.append(t)
    return ' '.join(res)

_FAM = None
def families():
    global _FAM
    if _FAM is not None: return _FAM
    by_repo, by_any = collections.defaultdict(list), collections.defaultdict(list)
    for f in glob.glob(os.path.join(HERE, '..', 'R2', 'snap', '*.jsonl')):
        for l in open(f):
            try: d = json.loads(l)
            except Exception: continue
            repo = d.get('repo') or ''
            if not repo.startswith(os.environ.get('LAB_REPO_PREFIX', 'product-')): continue   # drop REIN's own test fixtures (80% of the directory)
            for s in d.get('slots', []):
                if s.get('cached') or s.get('outcome') not in ('ok', 'failed') or not s.get('command'): continue
                if s.get('slot') in ('lint', 'prepare', 'typecheck'): continue
                k = canon(s['command'])
                by_repo[(repo, k)].append(s['elapsedMs'] / 1000.0); by_any[k].append(s['elapsedMs'] / 1000.0)
    _FAM = ({k: (statistics.median(v), len(v)) for k, v in by_repo.items()}, {k: (statistics.median(v), len(v)) for k, v in by_any.items()})
    return _FAM

def family_median(line, min_n=3):
    """Median seconds of the line's first part in gate logs, or None. Looks up (repo, family) then family."""
    byrepo, byany = families()
    parts = [p for p in _split_parts(line['cmd']) if not re.match(r'^(?:cd|grep|test|!|git|echo)\b', p)]
    best = None
    for p in parts:
        k = canon(p)
        v = byrepo.get((line['repo'], k)) or byany.get(k)
        if v and v[1] >= min_n: best = max(best or 0, v[0])
    return best
def make_d2(thr):
    return lambda line: d1(line) or ((family_median(line) or 0) > thr)
def make_dur(thr):
    return lambda line: (family_median(line) or 0) > thr

# ---------------------------------------------------------------- D3: plan-time rule: must name a test file or test id
TESTFILE = re.compile(r'(?:^|[\s=\'"/])[\w./\-\*\[\]]*(?:test_[\w\-]+\.py|[\w\-]+_test\.py|[\w\-]+\.(?:spec|test)\.[jt]sx?|[\w\-]+_test\.(?:go|dart|rs)|tests?/[\w/\-]+\.(?:py|ts|js|rs|dart))\b|::\w|(?:^|\s)(?:--include|--filter|--grep|-k|-t|-run|--testNamePattern)(?:[= ]|$)')
TESTISH = re.compile(r'\b(?:pytest|vitest|jest|mocha|playwright|cypress|ng\s+test|flutter\s+test|cargo\s+test|go\s+test|unittest|test[:\w\-]*|verify|ci|validate|build|check|e2e|rein\s+gate)\b')
def d3_literal(line):
    """Flag unless the first part naming anything names a test file/id (what plan-check could enforce on EVERY Verification)."""
    return not TESTFILE.search(line['cmd'])
def d3_scoped(line):
    """Flag only Verifications that invoke a runner/wrapper/build and name no test file/id."""
    parts = _split_parts(line['cmd'])
    run_parts = [p for p in parts if TESTISH.search(p) and not re.match(r'^(?:grep|test\s|!|git|echo|jq|cd|openspec|terraform|cdk|curl)', p)]
    if not run_parts: return False
    return not any(TESTFILE.search(p) for p in run_parts)

DETECTORS = {'D0': d0, 'D1': d1, 'D2_60': make_d2(60), 'D2_120': make_d2(120), 'D2_300': make_d2(300),
             'DUR_60': make_dur(60), 'DUR_120': make_dur(120), 'DUR_300': make_dur(300), 'D3': d3_literal, 'D3s': d3_scoped}

# ---------------------------------------------------------------- helper for synthetic fixtures (tests): build a ctx from a directory
def ctx_from_path(path):
    import tomllib
    ctx = {'path': path}
    try:
        with open(os.path.join(path, 'flow.config.json')) as fh: cfg = json.load(fh)
    except Exception: cfg = {}
    ctx['flow_commands'] = cfg.get('commands') or {}
    g = cfg.get('gate') or {}
    ctx['flow_gate'] = {k: g.get(k) for k in ('fullVerify', 'affected', 'prepare') if k in g}
    mise = {}
    try:
        with open(os.path.join(path, 'mise.toml'), 'rb') as fh: t = tomllib.load(fh)
        for n, v in (t.get('tasks') or {}).items():
            if isinstance(v, dict):
                mise[n] = {'run': v.get('run'), 'depends': v.get('depends') or [], 'depends_post': v.get('depends_post') or [],
                           'alias': v.get('alias') or [], 'description': v.get('description', '')}
    except Exception: pass
    ctx['mise'] = mise
    try:
        with open(os.path.join(path, 'package.json')) as fh: ctx['pkg'] = json.load(fh).get('scripts', {})
    except Exception: ctx['pkg'] = {}
    return ctx

def d1_for_dir(cmd, path):
    """D1 against an arbitrary directory (used by the fixture tests)."""
    global ROOT
    name = os.path.basename(path.rstrip('/'))
    old = ROOT
    ROOT = os.path.dirname(path.rstrip('/'))
    CTX[name] = ctx_from_path(path)
    try: return bool(heavy_text(cmd, name))
    finally: ROOT = old; CTX.pop(name, None)
