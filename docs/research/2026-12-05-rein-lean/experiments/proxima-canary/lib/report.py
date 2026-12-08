#!/usr/bin/env python3
"""Print the canary's table (one row per scenario) and the Engineering test counts; exit 1 on any FAIL.

Usage: report.py OUTDIR
"""
import json
import sys
import textwrap
from pathlib import Path

out = Path(sys.argv[1])
rows = json.loads((out / "rows.json").read_text())
tests = json.loads((out / "engineering-tests.json").read_text()) if (out / "engineering-tests.json").exists() else []
order = {"queue": "queue", "handoff": "handoff"}
widths = (8, 34, 34, 60, 8)
head = ("id", "set up", "expected", "observed", "result")


def line(cells):
    wrapped = [textwrap.wrap(str(c), w) or [""] for c, w in zip(cells, widths)]
    height = max(len(c) for c in wrapped)
    return ["| " + " | ".join((c[i] if i < len(c) else "").ljust(w) for c, w in zip(wrapped, widths)) + " |" for i in range(height)]


rule = "+-" + "-+-".join("-" * w for w in widths) + "-+"
text = [rule, *line(head), rule]
md = ["| id | set up | expected | observed | result |", "|---|---|---|---|---|"]
for row in rows:
    label = f"{row['id']} {'Q' if row['kind'] == 'queue' else 'H'}"
    text += line((label, row.get("setup", ""), row.get("expected", ""), row.get("observed", ""), row["status"])) + [rule]
    esc = lambda s: str(s).replace("|", "\\|").replace("\n", " ")
    md.append(f"| {label} | {esc(row.get('setup', ''))} | {esc(row.get('expected', ''))} | {esc(row.get('observed', ''))} | **{row['status']}** |")
counts = {k: sum(1 for r in rows if r["status"] == k) for k in ("PASS", "FAIL", "NOT EXECUTED")}
summary = f"scenarios: {len(rows)} rows  PASS {counts['PASS']}  FAIL {counts['FAIL']}  NOT EXECUTED {counts['NOT EXECUTED']}   (Q = queue-backed hook, H = candidate handoff)"
text.append(summary)
if tests:
    text += ["", "Engineering's own tests (run from a copy; REIN3_LIB = REIN 3.0's lib):"]
    md += ["", "### Engineering's own tests", "", "| file | episode schema | tests run | failures | errors | skipped | result |", "|---|---|---|---|---|---|---|"]
    for t in tests:
        text.append(f"  {t['file']:34} schema {t['schema']}  ran {t['ran']}  failures {t['failures']} errors {t['errors']} skipped {t['skipped']}  {t['result']}")
        md.append(f"| {t['file']} | {t['schema']} | {t['ran']} | {t['failures']} | {t['errors']} | {t['skipped']} | **{t['result']}** |")
    text.append(f"  total tests run: {sum(t['ran'] or 0 for t in tests)}; files failing: {sum(1 for t in tests if t['result'] != 'PASS')}")
print("\n".join(text))
(out / "table.txt").write_text("\n".join(text) + "\n")
(out / "table.md").write_text("\n".join(md) + "\n\n" + summary + "\n")
bad = counts["FAIL"] or counts["NOT EXECUTED"] or any(t["result"] != "PASS" for t in tests)
sys.exit(1 if counts["FAIL"] or any(t["result"] != "PASS" for t in tests) else 0)
