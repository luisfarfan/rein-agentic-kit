#!/usr/bin/env python3
"""Metrics extractor for headless `claude -p --output-format stream-json --verbose` runs.

Usage: metrics.py <stream.jsonl> [--samples s.tsv] [--json out.json] [--projects-dir DIR] [--window START,END]

--window (epoch seconds) clips transcript records to [START,END]; records are de-duplicated by uuid (a resumed
session appends to the same transcript, so a window is what separates the first session from its resumes).
With a window, tokens come from the transcripts (result.modelUsage is cumulative/unclipped).

Sources: the stream log (tokens per model from the LAST `result` event, tool calls, quota) and the
session transcripts ~/.claude/projects/*/<session_id>.jsonl (+ <session_id>/subagents/*.jsonl),
which carry timestamps. Without transcripts, falls back to stream events (no timestamps: wall_s =
result.duration_ms, durations/phases/parallelism are null).

HEURISTICS (cite by number)
H1 wall_s: max-min `timestamp` over all main+subagent transcript records; else result.duration_ms/1000.
H2 tokens: per model from last result.modelUsage; per agent/model summed from transcripts, deduped by
   message.id (a message split over several lines counts once; the line with max output_tokens wins).
H3 agent identity: subagent = one transcript file (agentId). Linked to its Agent/Task dispatch via
   `agentId: X` in the dispatch tool_result, toolUseResult.agentId, or stream task_started.tool_use_id.
   Stream-only mode keys agents by parent_tool_use_id.
H4 parallelism: max overlap of per-subagent [first,last] transcript timestamps (ends sorted before starts on ties).
H5 bash class (priority integration > test > lint > build > git-other > other), per shell segment
   (split on && || ; | newline); in `git` segments quoted strings are blanked so commit messages never match.
   integration: git merge|rebase|cherry-pick|worktree. test: pytest, unittest, `mise run test*`, `rein gate`,
   vitest, jest, ng test, playwright, npm/pnpm/yarn test. lint: ruff, flake8, pylint, mypy, pyright, tsc, eslint,
   `mise run lint|typecheck|check`, ng lint, prettier. build: `mise run build*`, npm run build, ng build,
   vite build, `make` (only as the command word of a shell segment), cargo/go/docker build.
H6 command duration = tool_use timestamp -> matching tool_result timestamp (includes model-side latency of
   result delivery, so slightly generous). Exit: "Exit code N" in result text; is_error without code -> 1; else 0.
H7 execution-engine: any result line containing `execution-engine` is kept raw; numbers following
   queue/queued/wait/run/ran/elapsed/duration keys (`key=12.3`, `key: 12.3s`, `"key": 12`) are extracted
   as queue_s / run_s (first match of each).
H8 phases (global clock, overlaps allowed, so sum may exceed wall_s). `seconds` = union of intervals,
   `span_s` = last end - first start. discover = [t0, first Edit/Write/NotebookEdit/MultiEdit by any agent].
   plan = edits to paths containing openspec/ or basename matching *plan* / tasks.md, or `rein plan-check`.
   implementation = other edits. verification = test/lint/build commands. audit = subagents whose dispatch
   is "AUDIT:" on its first line, or whose subagent_type contains review/audit (interval = subagent life). integration = git-integration
   commands. Edit intervals are tool_use -> tool_result (tiny), so use span_s for edit phases.
H9 duplicated work: files Read by >1 agent; identical (whitespace-normalized) test commands repeated with
   no edit by any agent between the runs (counted per repeat, ordered by timestamp).
H10 rework: Edit/Write/NotebookEdit calls after the first test command with exit 0.
H11 questions: last main assistant text (and result.result) flagged if its last 300 chars contain a '?'/'¿'
   at the end or phrases like "would you like", "should I", "do you want", "let me know", "which option".
H12 quota: first/last rate_limit_event unifiedWindows.seven_day.utilization.
H13 load: samples TSV (epoch, loadavg1, n_claude_procs, engine_queue) restricted to [t0-60, t_end].
"""
import argparse, glob, json, os, re, statistics, sys
from datetime import datetime

EDIT = {"Edit", "Write", "NotebookEdit", "MultiEdit"}
DISPATCH = {"Agent", "Task"}
CLASS_RE = [
    ("git-integration", re.compile(r"^\s*git\s+(?:-C\s+\S+\s+)?(merge|rebase|cherry-pick|worktree)\b")),
    ("test", re.compile(r"\bpytest\b|\bunittest\b|mise\s+run\s+test|\brein\s+gate\b|\bvitest\b|\bjest\b|\bng\s+test\b|\bplaywright\b|\b(npm|pnpm|yarn)\s+(run\s+)?test\b")),
    ("lint", re.compile(r"\bruff\b|\bflake8\b|\bpylint\b|\bmypy\b|\bpyright\b|\btsc\b|\beslint\b|mise\s+run\s+(lint|typecheck|check)|\bng\s+lint\b|\bprettier\b")),
    ("build", re.compile(r"mise\s+run\s+build|\b(npm|pnpm|yarn)\s+run\s+build\b|\bng\s+build\b|\bvite\s+build\b|^\s*(?:[A-Za-z_]\w*=\S*\s+)*make\b|\b(cargo|go|docker)\s+build\b")),
    ("git-other", re.compile(r"^\s*git\b")),
]
PRIO = ["git-integration", "test", "lint", "build", "git-other", "other"]
QWORDS = re.compile(r"""["']?(queue[ds]?(?:_s|_seconds)?|wait(?:ed)?|run(?:ning)?(?:_s|_seconds)?|ran|elapsed|duration)["']?\s*[=:]\s*([0-9]+(?:\.[0-9]+)?)\s*s?""", re.I)
QPHRASE = re.compile(r"(question|would you like|should i|do you want|let me know|which option|prefer)", re.I)


def ts_of(s):
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def read_jsonl(path):
    out = []
    with open(path, errors="replace") as f:
        for line in f:
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
    return out


def classify(cmd):
    best = "other"
    for seg in re.split(r"&&|\|\||;|\||\n", cmd or ""):
        c = "other"
        s = seg
        if re.match(r"^\s*git\b", s):
            s = re.sub(r"\"[^\"]*\"|'[^']*'", "''", s)
        for name, rx in CLASS_RE:
            if rx.search(s):
                c = name
                break
        if PRIO.index(c) < PRIO.index(best):
            best = c
    return best


def text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in content)
    return ""


def find_transcripts(sid, root):
    main = glob.glob(os.path.join(root, "*", sid + ".jsonl"))
    subs = glob.glob(os.path.join(root, "*", sid, "subagents", "*.jsonl"))
    return (main[0] if main else None), subs


def load_records(events, sid, root, window=None):
    """Return (records, source). record = dict(type, agent, ts, msg, extra)."""
    main, subs = find_transcripts(sid, root) if sid else (None, [])
    recs = []
    if main:
        seen_uuid = set()
        for path, forced in [(main, None)] + [(p, os.path.basename(p)[len("agent-"):-6] if os.path.basename(p).startswith("agent-") else os.path.basename(p)[:-6]) for p in subs]:
            for d in read_jsonl(path):
                if d.get("type") not in ("user", "assistant") or not isinstance(d.get("message"), dict):
                    continue
                u = d.get("uuid")
                if u:
                    if u in seen_uuid:
                        continue
                    seen_uuid.add(u)
                ts = ts_of(d.get("timestamp", ""))
                if window and (ts is None or ts < window[0] or ts > window[1]):
                    continue
                agent = forced or (d.get("agentId") if d.get("isSidechain") else None) or "main"
                recs.append(dict(type=d["type"], agent=agent, ts=ts, msg=d["message"], tur=d.get("toolUseResult")))
        recs.sort(key=lambda r: (r["ts"] is None, r["ts"] or 0))
        return recs, "transcripts"
    for d in events:
        if d.get("type") in ("user", "assistant") and isinstance(d.get("message"), dict):
            recs.append(dict(type=d["type"], agent=d.get("parent_tool_use_id") or "main", ts=None, msg=d["message"], tur=d.get("tool_use_result")))
    return recs, "stream"


def union_s(iv):
    iv = sorted(i for i in iv if i[0] is not None and i[1] is not None)
    tot, cur = 0.0, None
    for a, b in iv:
        if cur is None or a > cur[1]:
            if cur:
                tot += cur[1] - cur[0]
            cur = [a, b]
        else:
            cur[1] = max(cur[1], b)
    return tot + (cur[1] - cur[0] if cur else 0.0)


def phase(iv):
    iv = [i for i in iv if i[0] is not None]
    if not iv:
        return dict(seconds=0, span_s=0, n=0)
    return dict(seconds=round(union_s(iv), 3), span_s=round(max(i[1] for i in iv) - min(i[0] for i in iv), 3), n=len(iv))


def engine_info(text):
    lines = [l for l in (text or "").splitlines() if "execution-engine" in l]
    if not lines:
        return None
    info = {"raw": lines[:3]}
    for l in lines:
        for k, v in QWORDS.findall(l):
            kk = "queue_s" if k.lower().startswith(("queue", "wait")) else "run_s"
            info.setdefault(kk, float(v))
    return info


def looks_like_question(t):
    tail = (t or "").strip()[-300:]
    return bool(tail) and (tail.endswith(("?", "¿")) or bool(QPHRASE.search(tail[-150:])) and "?" in tail)


def analyze(stream_path, samples=None, projects_dir=None, window=None):
    events = read_jsonl(stream_path)
    root = projects_dir or os.path.expanduser("~/.claude/projects")
    init = next((e for e in events if e.get("type") == "system" and e.get("subtype") == "init"), {})
    sid = init.get("session_id") or next((e.get("session_id") for e in events if e.get("session_id")), None)
    results = [e for e in events if e.get("type") == "result"]
    result = results[-1] if results else {}
    recs, source = load_records(events, sid, root, window)

    # tool_use_id -> agentId (H3)
    tu2agent = {e["tool_use_id"]: e["task_id"] for e in events if e.get("subtype") == "task_started" and e.get("tool_use_id")}
    tools, results_by_id, seen_msg = [], {}, {}
    for i, r in enumerate(recs):
        content = r["msg"].get("content")
        if not isinstance(content, list):
            continue
        for b in content:
            if not isinstance(b, dict):
                continue
            if r["type"] == "assistant" and b.get("type") == "tool_use":
                tools.append(dict(id=b.get("id"), name=b.get("name"), input=b.get("input") or {}, agent=r["agent"], ts=r["ts"], seq=i))
            elif r["type"] == "user" and b.get("type") == "tool_result":
                txt = text_of(b.get("content"))
                results_by_id[b.get("tool_use_id")] = dict(ts=r["ts"], text=txt, is_error=bool(b.get("is_error")))
                aid = (r["tur"] or {}).get("agentId") if isinstance(r["tur"], dict) else None
                m = re.search(r"agentId:\s*([A-Za-z0-9_-]+)", txt)
                aid = aid or (m.group(1) if m else None)
                if aid:
                    tu2agent[b.get("tool_use_id")] = aid
        if r["type"] == "assistant" and r["msg"].get("usage"):
            key = (r["agent"], r["msg"].get("id") or i)
            u = r["msg"]["usage"]
            if key not in seen_msg or (u.get("output_tokens") or 0) >= (seen_msg[key][1].get("output_tokens") or 0):
                seen_msg[key] = (r["msg"].get("model") or "?", u)
    for r in recs:
        r["agent"] = tu2agent.get(r["agent"], r["agent"])
    for t in tools:
        t["agent"] = tu2agent.get(t["agent"], t["agent"])
        res = results_by_id.get(t["id"], {})
        t["end"] = res.get("ts") or t["ts"]
        t["text"], t["is_error"] = res.get("text", ""), res.get("is_error", False)

    # tokens (H2)
    def tok(u):
        return dict(input=u.get("input_tokens", 0), output=u.get("output_tokens", 0), cache_read=u.get("cache_read_input_tokens", 0), cache_creation=u.get("cache_creation_input_tokens", 0))
    add = lambda a, b: {k: a.get(k, 0) + b[k] for k in b}
    by_agent = {}
    for (ag, _), (model, u) in seen_msg.items():
        ag = tu2agent.get(ag, ag)
        d = by_agent.setdefault(ag, {})
        d[model] = add(d.get(model, {}), tok(u))
    by_model = {m: dict(input=v.get("inputTokens", 0), output=v.get("outputTokens", 0), cache_read=v.get("cacheReadInputTokens", 0), cache_creation=v.get("cacheCreationInputTokens", 0), cost_usd=v.get("costUSD")) for m, v in (result.get("modelUsage") or {}).items()}
    if not by_model or (window and source == "transcripts"):
        by_model = {}
        for d in by_agent.values():
            for m, v in d.items():
                by_model[m] = add(by_model.get(m, {}), v)

    # wall (H1)
    tss = [r["ts"] for r in recs if r["ts"] is not None]
    t0, t1 = (min(tss), max(tss)) if tss else (None, None)
    wall = round(t1 - t0, 3) if tss and t1 > t0 else (result.get("duration_ms") or 0) / 1000.0

    # agents (H3/H4)
    disp = [t for t in tools if t["name"] in DISPATCH]
    life = {}
    for r in recs:
        if r["agent"] != "main" and r["ts"] is not None:
            a = life.setdefault(r["agent"], [r["ts"], r["ts"]])
            a[0], a[1] = min(a[0], r["ts"]), max(a[1], r["ts"])
    agent_ids = {r["agent"] for r in recs if r["agent"] != "main"}
    dinfo = {}
    for d in disp:
        aid = tu2agent.get(d["id"])
        dinfo[aid or d["id"]] = dict(subagent_type=d["input"].get("subagent_type"), model=d["input"].get("model"), prompt=str(d["input"].get("prompt", "")))
    par = None
    if life:
        ev = sorted([(a, 1) for a, b in life.values()] + [(b, -1) for a, b in life.values()], key=lambda x: (x[0], x[1]))
        cur = par = 0
        for _, k in ev:
            cur += k
            par = max(par, cur)
    agents = dict(subagents=len(agent_ids), dispatches=len(disp), parallelism=par,
                  list=[dict(agent=a, **{k: v for k, v in dinfo.get(a, {}).items() if k != "prompt"}, models=sorted(by_agent.get(a, {})), start=life.get(a, [None])[0], end=life.get(a, [None, None])[1]) for a in sorted(agent_ids)])

    # bash classification (H5-H7)
    cmds = []
    for t in tools:
        if t["name"] != "Bash":
            continue
        cmd = t["input"].get("command", "")
        cl = classify(cmd)
        m = re.search(r"Exit code (\d+)", t["text"])
        c = dict(cmd=cmd[:300], cls=cl, agent=t["agent"], ts=t["ts"], end=t["end"], seq=t["seq"],
                 duration_s=round(t["end"] - t["ts"], 3) if t["ts"] is not None and t["end"] is not None else None,
                 exit=int(m.group(1)) if m else (1 if t["is_error"] else 0))
        eng = engine_info(t["text"])
        if eng:
            c["engine"] = eng
        if re.search(r"\brein\s+plan-check\b", cmd):
            c["plan"] = True
        cmds.append(c)
    counts = {}
    for t in tools:
        counts[t["name"]] = counts.get(t["name"], 0) + 1
    bash_classes = {}
    for c in cmds:
        bash_classes[c["cls"]] = bash_classes.get(c["cls"], 0) + 1
    checked = [dict((k, v) for k, v in c.items() if k not in ("seq", "end")) for c in cmds if c["cls"] in ("test", "lint", "build")]

    # phases (H8)
    edits = [t for t in tools if t["name"] in EDIT]
    path = lambda t: t["input"].get("file_path") or t["input"].get("notebook_path") or ""
    is_plan = lambda p: "openspec/" in p or re.search(r"plan", os.path.basename(p), re.I) or os.path.basename(p) == "tasks.md"
    iv = lambda t: (t["ts"], t["end"])
    first_edit = min((t["ts"] for t in edits if t["ts"] is not None), default=None)
    plan_iv = [iv(t) for t in edits if is_plan(path(t))] + [(c["ts"], c["end"]) for c in cmds if c.get("plan")]
    audit_agents = [a for a, i in dinfo.items() if (i["prompt"].lstrip().split("\n", 1)[0].startswith("AUDIT:")) or re.search(r"review|audit", i.get("subagent_type") or "", re.I)]
    phases = dict(
        note="overlaps allowed; seconds=union of intervals, span_s=first start to last end",
        discover=phase([(t0, first_edit if first_edit is not None else t1)] if t0 is not None else []),
        plan=phase(plan_iv),
        implementation=phase([iv(t) for t in edits if not is_plan(path(t))]),
        verification=phase([(c["ts"], c["end"]) for c in cmds if c["cls"] in ("test", "lint", "build")]),
        audit=phase([tuple(life[a]) for a in audit_agents if a in life]),
        integration=phase([(c["ts"], c["end"]) for c in cmds if c["cls"] == "git-integration"]))
    phases["audit"]["agents"] = len(audit_agents)

    # duplicated work (H9) & rework (H10)
    readers = {}
    for t in tools:
        if t["name"] == "Read" and t["input"].get("file_path"):
            readers.setdefault(t["input"]["file_path"], set()).add(t["agent"])
    dup_reads = {p: sorted(a) for p, a in readers.items() if len(a) > 1}
    order = lambda x: (x["ts"] is None, x["ts"] or 0, x["seq"])
    timeline = sorted([dict(k="edit", ts=t["ts"], seq=t["seq"]) for t in edits] + [dict(k="cmd", ts=c["ts"], seq=c["seq"], c=c) for c in cmds if c["cls"] == "test"], key=order)
    last_run, dup_tests, green, rework = {}, [], False, 0
    for x in timeline:
        if x["k"] == "edit":
            last_run.clear()
            rework += green
        else:
            n = " ".join(x["c"]["cmd"].split())
            if n in last_run:
                dup_tests.append(n)
            last_run[n] = True
            green = green or x["c"]["exit"] == 0

    # questions (H11)
    last_main = next((text_of([b for b in r["msg"]["content"] if isinstance(b, dict) and b.get("type") == "text"]) for r in reversed(recs) if r["type"] == "assistant" and r["agent"] == "main" and isinstance(r["msg"].get("content"), list) and any(isinstance(b, dict) and b.get("type") == "text" for b in r["msg"]["content"])), "")
    final = result.get("result") if isinstance(result.get("result"), str) else last_main
    q = looks_like_question(final) or looks_like_question(last_main)

    util = [w["seven_day"]["utilization"] for e in events if e.get("type") == "rate_limit_event" for w in [(e.get("rate_limit_info") or {}).get("unifiedWindows") or {}] if isinstance(w.get("seven_day"), dict) and "utilization" in w["seven_day"]]
    out = dict(session_id=sid, source=source, model=init.get("model"), num_turns=result.get("num_turns"), duration_ms=result.get("duration_ms"),
               wall_s=wall, start=t0, end=t1, tokens_by_model=by_model, tokens_by_agent=by_agent, agents=agents, tool_calls=counts,
               bash_classes=bash_classes, checked_commands=checked, phases=phases,
               first_edit=dict(ts=first_edit, offset_s=round(first_edit - t0, 3) if first_edit is not None and t0 is not None else None),
               duplicated=dict(files_read_by_multiple_agents=dup_reads, repeated_test_commands=dup_tests),
               rework_edits_after_first_green=rework, question_flag=dict(flag=q, final_text_tail=(final or "")[-200:]),
               quota=dict(first=util[0] if util else None, last=util[-1] if util else None), load=None)
    if samples and os.path.exists(samples):
        rows = []
        for l in open(samples):
            p = l.split("\t") if "\t" in l else l.split()
            try:
                rows.append([float(x) for x in p[:3]] + [float(p[3]) if len(p) > 3 else 0.0])
            except ValueError:
                pass
        lo, hi = (t0 - 60, t1) if t0 is not None else (-1, 1e18)
        rows = [r for r in rows if lo <= r[0] <= hi]
        if rows:
            col = lambda i: [r[i] for r in rows]
            out["load"] = dict(n=len(rows), loadavg_median=statistics.median(col(1)), loadavg_max=max(col(1)), claude_procs_median=statistics.median(col(2)), claude_procs_max=max(col(2)), engine_queue_max=max(col(3)))
    return out


def summary(m):
    L = [f"session {m['session_id']} src={m['source']} wall={m['wall_s']}s turns={m['num_turns']}"]
    for mod, v in m["tokens_by_model"].items():
        L.append(f"  {mod}: in={v['input']} out={v['output']} cr={v['cache_read']} cc={v['cache_creation']}")
    a = m["agents"]
    L.append(f"agents: sub={a['subagents']} dispatches={a['dispatches']} parallelism={a['parallelism']}")
    L.append("tools: " + ", ".join(f"{k}={v}" for k, v in sorted(m["tool_calls"].items())) + " | bash: " + json.dumps(m["bash_classes"]))
    L.append("phases(s): " + ", ".join(f"{k}={v['seconds']}" for k, v in m["phases"].items() if isinstance(v, dict)) + f" first_edit+{m['first_edit']['offset_s']}s")
    d = m["duplicated"]
    L.append(f"dup reads={len(d['files_read_by_multiple_agents'])} dup tests={len(d['repeated_test_commands'])} rework={m['rework_edits_after_first_green']} question={m['question_flag']['flag']}")
    L.append(f"quota 7d: {m['quota']['first']} -> {m['quota']['last']}; load: {m['load']}")
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("stream")
    ap.add_argument("--samples")
    ap.add_argument("--json")
    ap.add_argument("--projects-dir")
    ap.add_argument("--window", help="START,END epoch seconds")
    a = ap.parse_args(argv)
    w = tuple(float(x) for x in a.window.split(",")) if a.window else None
    m = analyze(a.stream, a.samples, a.projects_dir, w)
    print(summary(m))
    if a.json:
        with open(a.json, "w") as f:
            json.dump(m, f, indent=1)


if __name__ == "__main__":
    main()
