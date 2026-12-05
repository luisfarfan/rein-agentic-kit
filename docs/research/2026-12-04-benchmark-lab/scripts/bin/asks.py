#!/usr/bin/env python3
"""asks.py <stream.jsonl> [asks_log.jsonl]: prints 'yes' when the LAST paragraph of the last result text asks the
human for a decision/approval: it contains '?' or matches a word-bounded approval request. Every evaluation is
appended as {log, fired, last_paragraph} to asks_log (default: runs/<run>/asks.jsonl derived from the log name)."""
import json, os, re, sys
PAT = re.compile(r"\bshould i\b|\bdo you want\b|\bwould you like\b|\bshall i\b|\bquieres que\b|\bprefieres que\b|\bme confirmas\b|\bapruebas\b", re.I)


def last_result(path):
    res = None
    for l in open(path, errors="replace"):
        try:
            e = json.loads(l)
        except Exception:
            continue
        if isinstance(e, dict) and e.get("type") == "result":
            res = e
    return res


def last_paragraph(text):
    paras = [p for p in re.split(r"\n\s*\n", (text or "").strip()) if p.strip()]
    return paras[-1].strip() if paras else ""


def fires(res):
    if not res or res.get("subtype") != "success" or not isinstance(res.get("result"), str):
        return False, ""
    p = last_paragraph(res["result"])
    return ("?" in p or "¿" in p or bool(PAT.search(p))), p


def main():
    log = sys.argv[1]
    fired, p = fires(last_result(log))
    out = sys.argv[2] if len(sys.argv) > 2 else None
    if out is None:
        m = re.match(r"(.*?)\.[A-Za-z]\.\d+\.jsonl$", os.path.basename(log))
        if m:
            out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(log))), "runs", m.group(1), "asks.jsonl")
    if out and os.path.isdir(os.path.dirname(out)):
        with open(out, "a") as f:
            f.write(json.dumps({"log": os.path.basename(log), "fired": fired, "last_paragraph": p}, ensure_ascii=False) + "\n")
    print("yes" if fired else "no")


if __name__ == "__main__":
    main()
