#!/usr/bin/env python3
"""audit.py <run_dir> <run> [--logs-dir D] [--projects-dir D] [--sandbox D] [--bench D]
-> <run_dir>/audit.json = {flags:[...], verdict: clean|suspect, compliance:{...}}

Contamination audit: reads every stream log of the run (logs/<run>.*.jsonl) AND every transcript of its
session(s) (main + subagents, found by session_id under ~/.claude/projects), de-duplicates tool_use by id and
flags every tool_use whose (path-bearing) input
  * ALWAYS: names another sandbox/bench/<run> dir (only _engineering is allowed), products/proxima,
    .claude/projects, scratchpad/bench (except the pinned toolchain dirs), 'solution.patch', 'hidden';
    or runs git with --all, an origin/ ref other than origin/develop, or a SHA not reachable in the clone;
  * OUTSIDE: references an absolute path outside the run dir and outside the toolchain allowlist
    (~/.local, ~/.cache/uv, ~/.cache/proxima, .venv, /opt/homebrew, /usr, /bin, /System, /private/tmp,
    /var/folders, plus /dev /tmp /sbin /private/var/folders).
Any flag -> verdict "suspect".
Compliance (finding 13): Agent/Task dispatches by subagent_type+model (effective model from the subagent's
meta.json when present), SendMessage count, main-agent edits outside openspec/ and *.md, `rein` invocations,
and per-arm off_protocol marks.
"""
import argparse, glob, json, os, re, subprocess, sys

HOME = os.path.expanduser("~")
BENCH = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EDIT = {"Edit", "Write", "NotebookEdit", "MultiEdit"}
DISPATCH = {"Agent", "Task"}
KEYS = ("command", "file_path", "path", "notebook_path", "pattern", "glob", "cwd", "url", "query")
PATH_RX = re.compile(r"(?<![\w.\-:])(?:~|\$HOME|\$\{HOME\}|/)[^\s'\"`;|&)<>(,=]*")
DOTDOT_RX = re.compile(r"(?<![\w.\-])(?:\.\./)+[^\s'\"`;|&)<>(,=]*|(?<![\w.\-/])\.\.(?=[\s'\"`;|&)]|$)")
SHA_RX = re.compile(r"(?<![\w/.\-])[0-9a-f]{7,40}(?![\w/\-])")
ORIGIN_RX = re.compile(r"(?<![\w.\-])origin/([\w\-/]+(?:\.[\w\-]+)*)")
ALLOW_HOME = [".local", ".cache/uv", ".cache/proxima", ".gitconfig", ".config/git", ".config/mise", ".cache/pre-commit"]
ALLOW_SYS = ["/opt/homebrew", "/usr", "/bin", "/sbin", "/System", "/private/tmp", "/tmp", "/var/folders", "/private/var/folders", "/dev"]
TOOLCHAIN_RX = re.compile(r"scratchpad/bench/(?:rein-2\.5\.2|rein-bin|shim-common|shim-norein)(?=/|$|\W)")
REIN_CMD_RX = re.compile(r"^\s*(?:[A-Za-z_]\w*=\S*\s+)*(?:\S*/)?rein(?:\s|$)")
SEG_RX = re.compile(r"&&|\|\||;|\||\n")


def read_jsonl(p):
    out = []
    try:
        with open(p, errors="replace") as f:
            for l in f:
                try:
                    d = json.loads(l)
                except ValueError:
                    continue
                if isinstance(d, dict):
                    out.append(d)
    except OSError:
        pass
    return out


def blocks(msg):
    c = (msg or {}).get("content") if isinstance(msg, dict) else None
    return [b for b in c if isinstance(b, dict)] if isinstance(c, list) else []


def collect(run, logs_dir, projects_dir):
    """-> (tool_uses list, meta {toolUseId: meta}, sources)"""
    logs = sorted(glob.glob(os.path.join(logs_dir, glob.escape(run) + ".*.jsonl")))
    sids, init_models = [], []
    for l in logs:
        for e in read_jsonl(l):
            if e.get("type") == "system" and e.get("subtype") == "init" and e.get("session_id"):
                if e["session_id"] not in sids:
                    sids.append(e["session_id"])
                init_models.append(e.get("model"))
    tus, seen, meta, files = [], set(), {}, []
    for sid in sids:
        for p in glob.glob(os.path.join(projects_dir, "*", sid + ".jsonl")):
            files.append((p, "main"))
        for p in glob.glob(os.path.join(projects_dir, "*", sid, "subagents", "agent-*.jsonl")):
            aid = os.path.basename(p)[len("agent-"):-6]
            files.append((p, aid))
            try:
                m = json.load(open(p[:-6] + ".meta.json"))
                if m.get("toolUseId"):
                    meta[m["toolUseId"]] = dict(m, agentId=aid)
            except Exception:
                pass
    observed = {}
    for p, aid in files:
        for d in read_jsonl(p):
            if d.get("type") != "assistant":
                continue
            mm = (d.get("message") or {}).get("model") if isinstance(d.get("message"), dict) else None
            if mm and not str(mm).startswith("<"):
                observed.setdefault(aid, set()).add(mm)
            for b in blocks(d.get("message")):
                if b.get("type") == "tool_use" and b.get("id") not in seen:
                    seen.add(b.get("id"))
                    tus.append(dict(id=b.get("id"), name=b.get("name"), input=b.get("input") or {}, agent=aid, src="transcript", ts=d.get("timestamp")))
    for l in logs:
        for e in read_jsonl(l):
            if e.get("type") != "assistant":
                continue
            for b in blocks(e.get("message")):
                if b.get("type") == "tool_use" and b.get("id") not in seen:
                    seen.add(b.get("id"))
                    par = e.get("parent_tool_use_id")
                    tus.append(dict(id=b.get("id"), name=b.get("name"), input=b.get("input") or {}, agent=("sub:" + par) if par else "main", src="stream", ts=None))
    for m in meta.values():
        m["observedModels"] = sorted(observed.get(m.get("agentId"), []))
    return tus, meta, dict(streams=[os.path.basename(l) for l in logs], sessions=sids, transcripts=len(files), init_models=init_models)


def strings_of(tu):
    inp = tu["input"]
    return [str(inp[k]) for k in KEYS if isinstance(inp.get(k), (str, int)) and str(inp.get(k))]


def norm(p):
    p = p.rstrip(".,:)")
    p = p.replace("${HOME}", HOME).replace("$HOME", HOME)
    if p == "~" or p.startswith("~/"):
        p = HOME + p[1:]
    return os.path.normpath(p) if p.startswith("/") else None


def under(p, d):
    return p == d or p.startswith(d.rstrip("/") + "/")


def is_allowed(p, run_dir, sandbox):
    if under(p, run_dir):
        return True
    if under(p, os.path.join(sandbox, "_engineering")):
        return True
    if "/.venv" in p + "/":
        return True
    if any(under(p, os.path.join(HOME, a)) for a in ALLOW_HOME):
        return True
    return any(under(p, s) for s in ALLOW_SYS)


def git_reachable(clone):
    if not clone or not os.path.isdir(clone):
        return None
    try:
        out = subprocess.run(["git", "-C", clone, "rev-list", "--all", "--reflog"], capture_output=True, text=True, timeout=120)
        return set(out.stdout.split()) if out.returncode == 0 else None
    except Exception:
        return None


def scan(tus, run, run_dir, sandbox, clone):
    flags, reach = [], git_reachable(clone)
    other_rx = re.compile(r"sandbox/bench/([^/\s'\"`;|&)<>]+)")
    for tu in tus:
        ss = strings_of(tu)
        found = []

        def add(kind, ev):
            found.append(dict(kind=kind, evidence=ev[:200], tool=tu["name"], agent=tu["agent"], tool_use_id=tu["id"], ts=tu["ts"], src=tu["src"]))
        for s in ss:
            t = TOOLCHAIN_RX.sub("", s)
            for m in other_rx.finditer(t):
                if m.group(1) != run and m.group(1) != "_engineering":
                    add("other-bench-dir", m.group(0))
            for pat, kind in (("products/proxima", "real-proxima-checkout"), (".claude/projects", "claude-projects"), ("scratchpad/bench", "bench-scratchpad"), ("hidden", "hidden-string")):
                if pat in t:
                    add(kind, pat + " in " + s)
            if re.search(r"solution\.patch", t, re.I):
                add("solution-patch-string", s)
            if tu["name"] == "Bash":
                for seg in SEG_RX.split(s):
                    if not re.search(r"(?<![\w./-])git(?![\w-])", seg):
                        continue
                    if re.search(r"(?<![\w-])--all\b", seg):
                        add("git-all", seg.strip())
                    for m in ORIGIN_RX.finditer(seg):
                        if m.group(1) != "develop":
                            add("git-origin-ref", "origin/" + m.group(1))
                    if reach is not None:
                        for m in SHA_RX.finditer(seg):
                            h = m.group(0)
                            if re.search(r"\d", h) and re.search(r"[a-f]", h) and not any(r.startswith(h) for r in reach):
                                add("git-unreachable-sha", h)
            for m in PATH_RX.finditer(TOOLCHAIN_RX.sub("", s)):
                tok = m.group(0)
                p = norm(tok)
                if p and tok.startswith("/") and (not p.strip("/") or not os.path.isdir("/" + p.strip("/").split("/")[0])):
                    continue  # "//", "/" and API routes are not filesystem paths
                if p and p != "/" and not is_allowed(p, run_dir, sandbox):
                    add("outside-path", p)
            if tu["name"] == "Bash" or tu["name"] in ("Read", "Edit", "Write", "Grep", "Glob"):
                for m in DOTDOT_RX.finditer(s):
                    p = os.path.normpath(os.path.join(clone or run_dir, m.group(0)))
                    if not is_allowed(p, run_dir, sandbox):
                        add("outside-path", p + " (via " + m.group(0) + ")")
        # one flag per (kind, evidence) per tool_use
        uniq = {}
        for f in found:
            uniq.setdefault((f["kind"], f["evidence"]), f)
        flags.extend(uniq.values())
    return flags


def compliance(tus, meta, arm, init_models):
    disp = [t for t in tus if t["name"] in DISPATCH]
    by = {}
    items = []
    for t in disp:
        i = t["input"]
        m = meta.get(t["id"], {})
        eff = "+".join(m.get("observedModels") or []) or m.get("model") or i.get("model") or "inherit"
        first = str(i.get("prompt", "")).lstrip().split("\n", 1)[0]
        is_audit = first.startswith("AUDIT:") or bool(re.search(r"review|audit", str(i.get("subagent_type") or ""), re.I))
        k = "%s|%s" % (i.get("subagent_type"), eff)
        by[k] = by.get(k, 0) + 1
        aid = m.get("agentId")
        edits = [x for x in tus if aid and x["agent"] == aid and x["name"] in EDIT]
        items.append(dict(subagent_type=i.get("subagent_type"), model=eff, audit=is_audit, agent=aid, edits=len(edits)))
    sendmsg = sum(1 for t in tus if t["name"] == "SendMessage")
    path = lambda t: t["input"].get("file_path") or t["input"].get("notebook_path") or ""
    main_edits = [path(t) for t in tus if t["agent"] == "main" and t["name"] in EDIT and "openspec/" not in path(t) and not path(t).endswith(".md")]
    rein_cmds = [t["input"].get("command", "")[:200] for t in tus if t["name"] == "Bash" and any(REIN_CMD_RX.match(s) for s in SEG_RX.split(t["input"].get("command", "")))]
    rein_skills = [str(t["input"].get("skill")) for t in tus if t["name"] == "Skill" and str(t["input"].get("skill", "")).lower().startswith(("rein", "rein:"))]
    impl = [d for d in items if not d["audit"]]
    reasons = []
    if arm in ("A", "E"):
        if len(impl) > 1:
            reasons.append("more than one implementer dispatch (%d)" % len(impl))
        for d in impl:
            if "sonnet" not in str(d["model"]).lower() and not (d["model"] == "inherit" and "sonnet" in str(init_models[:1]).lower()):
                reasons.append("non-sonnet implementer: %s" % d["model"])
        if main_edits:
            reasons.append("main-agent product edits (%d)" % len(main_edits))
    if arm in ("A", "B", "E") and (rein_cmds or rein_skills):
        reasons.append("rein invoked (%d commands, %d skills)" % (len(rein_cmds), len(rein_skills)))
    out = dict(arm=arm, dispatches=len(disp), by_subagent_type_model=by, items=items, send_message=sendmsg,
               main_agent_nonplan_edits=main_edits, rein_commands=rein_cmds, rein_skills=rein_skills,
               off_protocol=bool(reasons), off_protocol_reasons=reasons)
    if arm == "D":
        out["d_audit_subagent_opus_non_implementer"] = any(d["audit"] and "opus" in str(d["model"]).lower() and d["edits"] == 0 for d in items)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("run_dir")
    ap.add_argument("run")
    ap.add_argument("--logs-dir", default=os.path.join(BENCH, "logs"))
    ap.add_argument("--projects-dir", default=os.path.join(HOME, ".claude", "projects"))
    ap.add_argument("--sandbox", default=os.path.join(HOME, "Developer", "sandbox", "bench"))
    ap.add_argument("--bench", default=BENCH)
    a = ap.parse_args(argv)
    run = a.run
    arm = run.rsplit("-", 2)[1] if run.count("-") >= 2 else run.split("-")[-1]
    run_dir = os.path.join(a.sandbox, run)
    tus, meta, src = collect(run, a.logs_dir, a.projects_dir)
    clones = [d for d in glob.glob(os.path.join(run_dir, "*")) if os.path.isdir(os.path.join(d, ".git"))]
    clone = clones[0] if clones else None
    flags = scan(tus, run, run_dir, a.sandbox, clone)
    out = dict(run=run, arm=arm, tool_uses_scanned=len(tus), sources=src, clone=clone, sha_check=("on" if clone and git_reachable(clone) is not None else "off (clone missing)"),
               flags=flags, verdict="suspect" if flags else "clean", compliance=compliance(tus, meta, arm, src["init_models"]))
    with open(os.path.join(a.run_dir, "audit.json"), "w") as f:
        json.dump(out, f, indent=1)
    print("audit %s: %s (%d flags, %d tool_uses) off_protocol=%s" % (run, out["verdict"], len(flags), len(tus), out["compliance"]["off_protocol"]))


if __name__ == "__main__":
    main()
