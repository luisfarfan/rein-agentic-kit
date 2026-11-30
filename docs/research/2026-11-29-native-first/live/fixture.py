import os,subprocess,sys,json
B=sys.argv[1]
TASK='''# Task (already researched; decisions are final)

Two independent repositories sit in this folder. Neither imports the other.

## rein-bench-ledger: `ledger.py`
- `allocate(total_cents, weights)` returns a list of ints that sums exactly to `total_cents`.
- Method: largest remainder, integer arithmetic only (no floats). Ties go to the lowest index.
- A negative total is the negation of the positive allocation.
- Raise `ValueError` when weights is empty, any weight is negative, or all are zero.
- Reject non-int totals or weights (including bool) with `TypeError`.
- Found: the current version uses `round()` on floats, so it loses cents.

## rein-bench-catalog: `catalog.py`
- `parse_price(text)` returns integer cents. Input examples: `"S/ 1,234.50"`, `"1234.5"`, `"-3"`, `"S/-0.05"`.
- Optional `S/` prefix, optional minus after it, optional comma thousands separators (they must be
  in correct groups of three), at most two decimals. Surrounding and prefix spaces are allowed.
- ASCII digits only. Anything else raises `ValueError`; a non-string raises `TypeError`.
- Found: the current version goes through `float`, so it loses precision and accepts `nan`.

Acceptance: extend each repo's `tests/` with the cases above, keep the standard library only, and
`python3 -m unittest discover -s tests -q` passes in both. Commit in each repo. Do not push.
'''
LEDGER='''def allocate(total_cents, weights):
    total = sum(weights)
    return [round(total_cents * w / total) for w in weights]
'''
CAT='''def parse_price(text):
    return int(float(text.replace("S/", "").replace(",", "")) * 100)
'''
def git(cwd,*a): subprocess.run(["git","-c","user.name=bench","-c","user.email=bench@example.invalid",*a],cwd=cwd,check=True,capture_output=True)
for arm in "ABC":
    for name,mod,src,t in (("ledger","ledger",LEDGER,"self.assertEqual(ledger.allocate(100, [1, 1]), [50, 50])"),("catalog","catalog",CAT,"self.assertEqual(catalog.parse_price('12'), 1200)")):
        r=os.path.join(B,arm,"rein-bench-"+name); os.makedirs(r+"/tests")
        open(r+"/%s.py"%mod,"w").write(src)
        open(r+"/tests/test_%s.py"%mod,"w").write("import os\nimport sys\nimport unittest\n\nsys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))\nimport %s  # noqa: E402\n\n\nclass T(unittest.TestCase):\n    def test_basic(self):\n        %s\n"%(mod,t))
        open(r+"/.gitignore","w").write("__pycache__/\n.rein/\n.claude/settings.local.json\n")
        open(r+"/flow.config.json","w").write(json.dumps({"stack":"python","commands":{"test":"python3 -m unittest discover -s tests -q","testOne":"python3 -m unittest {target}","lint":"","typecheck":""},"ship":{"models":{"implement":["claude/sonnet"],"audit":["claude/sonnet"]}}},indent=1)+"\n")
        git(r,"init","-q","-b","main"); git(r,"add","-A"); git(r,"commit","-q","-m","base")
        git(r,"config","user.name","bench"); git(r,"config","user.email","bench@example.invalid")
    open(os.path.join(B,arm,"TASK.md"),"w").write(TASK)
