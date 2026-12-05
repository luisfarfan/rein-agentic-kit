#!/usr/bin/env python3
"""run_metrics.py <runs/RUN_DIR> [--logs-dir D] [--projects-dir D] -> RUN_DIR/metrics.json

Reads the run's own timestamp files (start, end, cert1.start/.end, recovery.start/.end, cert2.end; epoch s)
and builds NON-OVERLAPPING intervals: arm, cert1, recovery, cert2 (cert2 starts when recovery ends). Calls
metrics.analyze on the arm window and on the recovery window separately, so the resumed session (same
session_id, same transcript) is never counted twice. totals = arm + recovery (tokens, tool calls, wall);
time_to_certified = arm + cert1 (+ recovery + cert2 when present).
Stream logs: logs/<run>.<arm>.<i>.jsonl (arm phase, first session + resumes) and logs/<run>.<arm>.recovery.jsonl.
"""
import argparse, glob, json, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import metrics

BENCH = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def rd(p, name):
    try:
        return float(open(os.path.join(p, name)).read().strip())
    except Exception:
        return None


def idx(l):
    m = re.findall(r"\.(\d+)\.jsonl$", l)
    return int(m[0]) if m else 99


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("run_dir")
    ap.add_argument("--logs-dir", default=os.path.join(BENCH, "logs"))
    ap.add_argument("--projects-dir")
    a = ap.parse_args(argv)
    P = a.run_dir.rstrip("/")
    run = os.path.basename(P)
    t = {k: rd(P, k) for k in ("start", "end", "cert1.start", "cert1.end", "cert1b.start", "cert1b.end", "recovery.start", "recovery.end", "cert2.end")}
    iv = {"arm": (t["start"], t["end"]), "cert1": (t["cert1.start"], t["cert1.end"]), "cert1b": (t["cert1b.start"], t["cert1b.end"]),
          "recovery": (t["recovery.start"], t["recovery.end"]), "cert2": (t["recovery.end"], t["cert2.end"])}
    iv = {k: v for k, v in iv.items() if v[0] is not None and v[1] is not None and v[1] >= v[0]}
    # make intervals non-overlapping, in chronological order
    prev = None
    for k in sorted(iv, key=lambda k: iv[k][0]):
        s, e = iv[k]
        if prev is not None and s < prev:
            s = min(prev, e)
        iv[k] = (s, e)
        prev = e
    dur = {k: round(v[1] - v[0], 3) for k, v in iv.items()}
    logs = glob.glob(os.path.join(a.logs_dir, glob.escape(run) + ".*.jsonl"))
    rec_logs = sorted(l for l in logs if l.endswith(".recovery.jsonl"))
    arm_logs = sorted((l for l in logs if not l.endswith(".recovery.jsonl")), key=idx)
    samples = os.path.join(P, "samples.tsv")
    out = {"run": run, "intervals": {k: {"start": v[0], "end": v[1], "seconds": dur[k]} for k, v in iv.items()}}

    def one(logs_, name):
        if name not in iv or not logs_:
            return None
        m = metrics.analyze(logs_[0], samples, a.projects_dir, window=iv[name])
        m["window"] = list(iv[name])
        m["streams"] = [os.path.basename(l) for l in logs_]
        m["wall_s"] = dur[name]  # harness clock, not first-to-last record
        res = [e for e in metrics.read_jsonl(logs_[-1]) if e.get("type") == "result"]
        if res:  # a session can emit several `result` events: the last one counts
            m["num_turns"] = res[-1].get("num_turns")
            fin = res[-1].get("result") if isinstance(res[-1].get("result"), str) else ""
            m["question_flag"] = dict(m["question_flag"], final_text_tail=fin[-200:])
        return m

    out["arm"] = one(arm_logs, "arm")
    out["recovery"] = one(rec_logs, "recovery")
    parts = [x for x in (out["arm"], out["recovery"]) if x]
    tok, calls = {}, {}
    for m in parts:
        for mod, v in m["tokens_by_model"].items():
            d = tok.setdefault(mod, {"input": 0, "output": 0, "cache_read": 0, "cache_creation": 0})
            for k in d:
                d[k] += v.get(k, 0) or 0
        for k, v in m["tool_calls"].items():
            calls[k] = calls.get(k, 0) + v
    ttc = sum(dur.get(k, 0) for k in ("arm", "cert1", "cert1b", "recovery", "cert2"))
    out["totals"] = {"tokens_by_model": tok, "tool_calls": calls, "agent_wall_s": round(sum(dur.get(k, 0) for k in ("arm", "recovery")), 3),
                     "time_to_certified_s": round(ttc, 3), "components_s": dur}
    with open(os.path.join(P, "metrics.json"), "w") as f:
        json.dump(out, f, indent=1)
    print(json.dumps(out["totals"]))


if __name__ == "__main__":
    main()
