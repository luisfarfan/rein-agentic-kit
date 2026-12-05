import json, re, sys, ast, os
diff, cov, label = sys.argv[1], sys.argv[2], sys.argv[3]
added = {}; cur = None
for l in open(diff):
    if l.startswith('+++ b/'): cur = l[6:].strip(); added.setdefault(cur, set())
    m = re.match(r'@@ -\S+ \+(\d+)(?:,(\d+))? @@', l)
    if m and cur:
        s, n = int(m.group(1)), int(m.group(2) or 1)
        added[cur].update(range(s, s + n))
data = json.load(open(cov))['files']
def body_lines(path):
    """lines inside function bodies (not module-level statements run at import)"""
    try: tree = ast.parse(open(path).read())
    except Exception: return set()
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out.update(range(n.body[0].lineno, (n.end_lineno or n.body[-1].lineno) + 1))
    return out
hits = {}
for f, d in data.items():
    ex = set(d['executed_lines']) & added.get(f, set()) & body_lines(f)
    if ex: hits[f] = len(ex)
print(f"{label} -> files with executed changed lines inside functions: {len(hits)}; "
      + "; ".join(f"{k.replace('src/modules/','')}:{v}" for k, v in sorted(hits.items(), key=lambda x: -x[1])[:6]))
