#!/usr/bin/env python3
"""What a developer could change, from local data only: the analysis behind
`rein token-report --sessions`.

Everything here is anonymous and read-only. Each figure is labelled `observed`
(read from a record), `inferred` (a heuristic) or `unavailable` (None, never 0).
Every string that reaches the report is a constant or comes from an allowlist; no
prompt, path, project, id, command or tool argument is kept (the scan keeps
verdicts and numbers, paths and commands only as in-memory hashes). It imports
nothing from token_report, which calls it.
"""

from __future__ import annotations

import datetime
import glob
import json
import math
import os
import re
import stat
import statistics
import tempfile
from collections import defaultdict

REPORT_SCHEMA = 2  # 2: mise commands count as verifications; a subagent's tokens go to the model of each turn
LONG_CTX = 200_000  # tokens of context from which a turn counts as long-context
SMALL_TURNS = 3     # a subagent with this many turns or fewer is "small"
LONG_PROMPT = 3000  # characters of a first human message that "already settles" a task

# Thresholds of the findings. Each area needs a minimum sample before any rule speaks.
MIN_SUBAGENTS, NOT_NAMED_OPUS, MISMATCHES, SMALL_COUNT, SMALL_SHARE = 5, 5, 3, 10, 25.0
MIN_TOKENS, OPUS_SHARE, LONG_SHARE = 10_000_000, 80.0, 20.0
MIN_READS, REREAD_SHARE, LONG_PROMPT_SESSIONS = 50, 15.0, 3
MIN_VERIFS, REPEAT_SHARE, SLOW_MINUTES = 10, 20.0, 60.0
MIN_RUNS, SMALL_RUN_SHARE = 5, 50.0
MIN_LAUNCHES, RELAUNCHES, UNREADABLE, SUBSTITUTED, UNVERIFIED, QUESTIONS, API_ERRORS = 5, 3, 3, 1, 3, 3, 5
MIN_GATE_SLOTS, GATE_BAD_SHARE = 10, 20.0

NOT_OBSERVABLE = (
    "planning, implementation and supervision split inside a native session",
    "Codex and Antigravity transcripts (only Claude Code transcripts are read)",
    "which account or plan a turn used",
    "quota per token (tokens processed are not subscription quota)",
    "native integration and delivery outside Ship",
    "human waiting time outside Ship questions",
    "how many Ship workers really ran at once (a plan's size says only what could have)",
    "correctness or quality of any result",
    "files read through Bash, and what a Bash command really changed (writes are guessed from its text)",
    "whether the consumer's own harness (its instructions, its CI) caused a pattern: no finding is attributed to it",
    "why a model was not named, or why a session was long",
)

API_ERRORS_KNOWN = ("rate_limit", "overloaded", "authentication_failed", "billing_error",
                    "invalid_request", "server_error", "unknown")
SKILLS = ("rein-discover", "rein-plan")
LAUNCH = ("named", "not_named", "unknown")
MODALITIES = ("ship-worker", "ship-auditor", "orchestrator", "native+delegation", "native")
DELIVERY = ("implemented", "reviewed", "queued", "verifying", "integrated", "published")
IDENTITY = ("reported", "substituted", "unverified", "refused")
OUTCOMES = ("green", "red", "blocked", "waiting")
KINDS = ("code", "infra", "unclear", "blocked", "unreadable", "timeout", "unproven", "policy")
NEXT = ("none", "rerun", "worker", "escalate", "ask", "wait")
VERDICTS = ("APPROVED", "CHANGES_REQUESTED", "NO_VERDICT")  # anything else is "other"
BASIS = tuple("%s:%s" % (a, b) for a in ("risky", "normal", "reaudit") for b in ("preferred", "alternative", "pending"))
QUESTION_KINDS = ("question", "retry_exhausted", "task_gate", "outside", "timeout", "stalled", "setup", "brake",
                  "human_review", "admission", "host_registry", "repo_gate", "repo_gate_red", "repo_gate_inconclusive",
                  "audit_exhausted", "audit_failed", "audit_guard", "audit_timeout")
SLOTS = ("lint", "typecheck", "build", "test", "testIntegration")
SLOT_OUTCOMES = ("ok", "failed", "not_invocable", "timeout", "skipped", "inconclusive", "proves_nothing")


def default_events_dir() -> str:
    return os.environ.get("REIN_EVENTS_DIR") or os.path.expanduser("~/.claude/rein/ship-events")


def default_gate_dir() -> str:
    return os.environ.get("REIN_GATE_LOG_DIR") or os.path.expanduser("~/.claude/rein/verify/log")


def _num(v):
    try:
        return v if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None
    except OverflowError:  # an integer too large for a float
        return None


def _int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _pct(a, b):
    return round(100 * a / b, 1) if b else None


def _have(section):
    """A section that was measured; the `{"evidence": "unavailable"}` placeholder is not."""
    return section if isinstance(section, dict) and section.get("evidence") != "unavailable" else None


def _pick(value, allowed, other="other"):
    return value if isinstance(value, str) and value in allowed else other


# ------------------------------------------------------------ tool events --
# One small event per tool call that matters, tied to the message that made it, so a
# resumed or forked copy of a session never counts it twice (`token_report._claim`).


class Ev:
    __slots__ = ("seq", "kind", "key", "ts", "done", "err")

    def __init__(self, seq, kind, key, ts):
        self.seq, self.kind, self.key, self.ts, self.done, self.err = seq, kind, key, ts, None, None


_EDIT = {"Edit": "file_path", "Write": "file_path", "MultiEdit": "file_path", "NotebookEdit": "notebook_path"}
_ORCH = re.compile(r"(?<![\w-])rein\s+(?:ship|quick)\b")
_VSPLIT = re.compile(r"\s*(?:&&|\|\||[|;\n])\s*")
# mise and its own options; `--dry-run` and `--help` run nothing, so they never match.
_MISE_OPTS = r"(?:(?:-[CEPjot]|--(?:cd|env|jobs|output|tool))\s+\S+\s+|(?!-[CEPjotnh]\s|--(?:cd|env|jobs|output|tool|dry-run|help)\s)-\S+\s+)*"
_MISE = r"(?:\S*/)?mise\s+" + _MISE_OPTS
# Only the task's name says what it does: these words, unless a later word says it's something else.
_MISE_CHECK = (_MISE + r"(?:(?:run|r)\s+" + _MISE_OPTS + r")?"
               r"(?!\S*[:_-](?:watch|fix|format|fmt|gen|generate|seed|setup|data|install|update|clean|up|down|dev|serve|"
               r"deploy|publish|release|upload)(?![a-z]))"
               r"(?:tests?|unit|integration|e2e|lint|type-?check|check|verify|build|ci|smoke|nightly)(?:[:_-][\w:.-]+)?(?=[\s)&]|$)")
_WRAP = re.compile(r"^(?:[({]\s*|(?:" + _MISE + r"(?:exec|x)\s+(?:(?!--\s)\S+\s+)*--|"
                   r"[A-Za-z_]\w*=\S*|env|timeout\s+\S+|time|nice|uv\s+run|poetry\s+run|pipenv\s+run|bundle\s+exec|npx|python3?\s+-m)\s+)*")
_VERIFY = re.compile(
    r"(?:\S*/)?(?:pytest|py\.test|unittest|ruff|mypy|pyright|flake8|pylint|vitest|jest|tsc|eslint|rspec|phpunit)\b"
    r"|(?:pnpm|yarn|npm)\s+(?:exec\s+)?(?:vitest|jest|tsc|eslint)\b"
    r"|(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?(?:test|lint|build|typecheck|type-check|check)\b"
    r"|go\s+(?:test|vet|build)\b|cargo\s+(?:test|build|clippy|check)\b|ng\s+(?:test|build|lint)\b"
    r"|(?:make|just)\s+(?:test|lint|check|build|verify)\b|(?:mvn|\./gradlew|gradle)\s+(?:test|verify|build|check)\b"
    r"|dotnet\s+(?:test|build)\b|flutter\s+(?:test|analyze|build)\b"
    r"|(?:python3?\s+)?(?:\S*/)?rein\s+gate\b|python3?\s+(?:\S+/)?test\w*\.py\b"
    r"|" + _MISE_CHECK
)


def skill_name(raw):
    """`rein:rein-plan`, `/rein-discover`... -> the bare skill name, or None."""
    if not isinstance(raw, str):
        return None
    name = raw.strip().lstrip("/")
    name = name[5:] if name.startswith("rein:") else name
    return name if name in SKILLS else None


_REDIRECT = re.compile(r"\s*\d?>&?\s*\S+")
# A shell command that may change files: what comes after it is a new state to check.
_WRITES = re.compile(r"(?<![\d>&])>{1,2}(?!&)\s*(?!/dev/null)\S|<<|\btee\b|\bsed\s+(?:-\w+\s+)*-i|\bperl\s+-\S*i|"
                     r"\b(?:mv|cp|rm|patch|touch|install)\b|"
                     r"\bgit\s+(?:-C\s+\S+\s+)?(?:apply|checkout|switch|restore|reset|merge|rebase|pull|stash|cherry-pick|commit)\b|"
                     r"\bmise\s+(?:run|r)\s+(?:\S*[:_-])?(?:gen|generate|fix|format|fmt|seed|update|migrate)\b|"
                     r"--fix\b|--write\b|python3?\s+-c\b|python3?\s+(?!-m)\S+\.py\b")


def verification_parts(command: str) -> frozenset:
    """Heuristic: the `&&`/`;`/pipe parts that start with a test, lint, typecheck or build tool, without
    redirections. What surrounds them (`cd`, `| tail -30`) changes between two runs of the same check."""
    parts = (_REDIRECT.sub("", " ".join(part.split())) for part in _VSPLIT.split(command))
    return frozenset(p for p in parts if _VERIFY.match(_WRAP.sub("", p.strip(), count=1)))


def is_verification(command: str) -> bool:
    return bool(verification_parts(command))


def tool_event(block: dict, seq: int, ts):
    """The Ev for one tool_use block, or None. Keys hold hashes, never the path or command."""
    name = block.get("name")
    inp = block.get("input") if isinstance(block.get("input"), dict) else {}
    if name == "Read":
        p = inp.get("file_path")
        if isinstance(p, str):
            return Ev(seq, "read", (hash(p), str(inp.get("offset")), str(inp.get("limit")), str(inp.get("pages"))), ts)
    elif name in _EDIT:
        p = inp.get(_EDIT[name])
        return Ev(seq, "edit", hash(p) if isinstance(p, str) else None, ts)
    elif name in ("Agent", "Task"):
        return Ev(seq, "agent", None, ts)
    elif name == "Skill":
        if skill_name(inp.get("skill")):
            return Ev(seq, "skill", skill_name(inp.get("skill")), ts)
    elif name == "Bash" and isinstance(inp.get("command"), str):
        cmd = inp["command"]
        if _ORCH.search(cmd):
            return Ev(seq, "orch", None, ts)
        if inp.get("run_in_background") is not True and is_verification(cmd):
            return Ev(seq, "verify", (hash(verification_parts(cmd)), bool(_WRITES.search(cmd))), ts)
        if _WRITES.search(cmd):
            return Ev(seq, "shell-write", None, ts)
    return None


def api_error_kind(raw) -> str:
    return _pick(raw, API_ERRORS_KNOWN)


def file_stats(msgs: list, compact_seqs: list) -> dict:
    """Reads, re-reads, verifications and flags of one file, from the messages it OWNS."""
    evs = [e for m in msgs for e in m.events.values()] + [Ev(s, "compact", None, None) for s in compact_seqs]
    out = {"reads": 0, "rereads": 0, "verifs": [], "repeated": 0, "repeated_max": 0, "agent": False, "orch": False, "skills": []}
    seen: set = set()
    again: set = set()      # checks run since the last edit or possible shell write
    again_max: set = set()  # the same, ignoring shell writes (their text only hints at a change)
    for e in sorted(evs, key=lambda e: e.seq):
        if e.kind == "read":
            out["reads"] += 1
            out["rereads"] += e.key in seen
            seen.add(e.key)
        elif e.kind == "edit":  # any edit makes an identical verification new again
            seen = set() if e.key is None else {k for k in seen if k[0] != e.key}
            again.clear()
            again_max.clear()
        elif e.kind == "shell-write":
            seen.clear()
            again.clear()
        elif e.kind == "compact":
            seen.clear()
        elif e.kind == "verify":
            key, writes = e.key
            if writes:
                seen.clear()
                again.clear()
            out["repeated"] += key in again
            out["repeated_max"] += key in again_max
            again.add(key)
            again_max.add(key)
            elapsed = (e.done - e.ts).total_seconds() if isinstance(e.done, datetime.datetime) and e.ts else None
            out["verifs"].append((elapsed if elapsed is not None and elapsed >= 0 else None,
                                  None if e.done is None else bool(e.err)))
        elif e.kind == "skill":
            out["skills"].append(e.key)
        else:
            out[e.kind] = True
    return out


def read_sidecar(path: str) -> dict:
    """How a subagent's model was chosen, from `agent-<id>.meta.json` (only `model`, `modelNotNamed`).
    A resolved id without the flag is `unknown`: real sidecars show it for both named and unnamed launches."""
    try:
        with open(path[:-len(".jsonl")] + ".meta.json", encoding="utf-8") as fh:
            meta = json.load(fh)
    except (OSError, ValueError, RecursionError):
        meta = None
    meta = meta if isinstance(meta, dict) else {}
    model = meta.get("model") if isinstance(meta.get("model"), str) and meta.get("model") else None
    if meta.get("modelNotNamed") is True or model == "inherit":
        named = "not_named"
    elif model and model.isalpha():
        named = "named"
    else:
        named = "unknown"
    return {"named": named, "requested": None if model in (None, "inherit") else model}


def _family(model: str) -> str:
    parts = model.lower().replace("claude-", "").split("-")
    return "-".join(p for p in parts if not (len(p) >= 8 and p.isdigit()))


def same_model(a: str, b: str) -> bool:
    """Equal, or one is an alias (`opus`) of the other's id (`claude-opus-5-5`), as quota._same_model."""
    a, b = a.lower(), b.lower()
    return a == b or _family(a) == _family(b) or any(
        s.isalpha() and f.startswith("claude-%s-" % s) for s, f in ((a, b), (b, a)))


# ------------------------------------------------------------ accumulation --


def _zero(*keys):
    return {k: 0 for k in keys}


class Usage:
    """Sums over files. Every method takes the messages a file OWNS, after `_claim`."""

    def __init__(self):
        self.models = defaultdict(lambda: {**{k: {"launches": 0, "tokens": 0} for k in LAUNCH}, "compared": 0, "mismatched": 0})
        self.modality = {k: {"sessions": 0, "turns": 0, "total": 0, "opus_tokens": 0} for k in MODALITIES}
        self.subs = self.several = self.small = self.small_tokens = self.lc_turns = self.lc_tokens = self.total = 0
        self.reads = self.rereads = self.repeated = self.repeated_max = self.failed = self.with_result = 0
        self.elapsed: list = []
        self.verifs = 0
        self.errors = _zero(*API_ERRORS_KNOWN, "other")
        self.skills = _zero(*SKILLS)
        self.long_prompt = 0
        self._seen: set = set()

    def _common(self, msgs, stats):
        for m in msgs:
            self.total += m.total
            if m.ctx >= LONG_CTX:
                self.lc_turns += 1
                self.lc_tokens += m.total
        self.reads += stats["reads"]
        self.rereads += stats["rereads"]
        self.repeated += stats["repeated"]
        self.repeated_max += stats["repeated_max"]
        for elapsed, err in stats["verifs"]:
            self.verifs += 1
            self.with_result += err is not None
            self.failed += bool(err)
            if elapsed is not None:
                self.elapsed.append(elapsed)

    def add_errors(self, errors: list) -> None:
        for uuid, kind in errors:
            if uuid is None or uuid not in self._seen:
                self._seen.add(uuid)
                self.errors[kind] += 1

    def add_commands(self, commands: list) -> list:
        """Count slash-command skill calls once per record uuid; return the names new to this file."""
        new = []
        for name, uuid in commands:
            if uuid is None or ("cmd", uuid) not in self._seen:
                self._seen.add(("cmd", uuid))
                self.skills[name] += 1
                new.append(name)
        return new

    def add_main(self, category, msgs, stats, first_len, new_commands) -> None:
        self._common(msgs, stats)
        modality = {"worker-implementation": "ship-worker", "worker-audit": "ship-auditor"}.get(category) or (
            "orchestrator" if stats["orch"] else "native+delegation" if stats["agent"] else "native")
        row = self.modality[modality]
        row["sessions"] += 1
        row["turns"] += len(msgs)
        row["total"] += sum(m.total for m in msgs)
        row["opus_tokens"] += sum(m.total for m in msgs if "opus" in m.model.lower())
        for name in stats["skills"]:
            self.skills[name] += 1
        if first_len >= LONG_PROMPT and "rein-discover" in stats["skills"] + new_commands:
            self.long_prompt += 1

    def add_sub(self, msgs, stats, launch, by_model: dict) -> None:
        """`by_model`: the messages under each public model name. Tokens go to the model that processed
        them; the launch counts once, under the known model with most turns (the first one, on a tie)."""
        self._common(msgs, stats)
        self.subs += 1
        tokens = sum(m.total for m in msgs)
        for model, group in by_model.items():
            self.models[model][launch["named"]]["tokens"] += sum(m.total for m in group)
        row = self.models[max(by_model, key=lambda k: (k != "unknown", len(by_model[k])))]
        row[launch["named"]]["launches"] += 1
        served = {m.model for m in msgs} - {"unknown"}
        self.several += len({_family(s) for s in served}) > 1
        if launch["requested"] and served:
            row["compared"] += 1
            row["mismatched"] += not any(same_model(launch["requested"], s) for s in served)
        if len(msgs) <= SMALL_TURNS:
            self.small += 1
            self.small_tokens += tokens
        for name in stats["skills"]:
            self.skills[name] += 1

    def as_dict(self) -> dict:
        timed = self.elapsed
        return {
            "subagent_models": {
                "evidence": "observed", "launches": self.subs, "several_models": self.several,
                "note": "named/not_named come from the sidecar; a resolved id without the flag is unknown. Tokens are "
                        "those each model processed; a launch counts once, under the known model with most turns, and "
                        "differs from its request only if the requested model never ran",
                "by_model": {m: self.models[m] for m in sorted(self.models)},
            },
            "modality": {"evidence": "inferred", **self.modality},
            "long_context": {
                "evidence": "observed", "threshold": LONG_CTX, "turns": self.lc_turns,
                "tokens": self.lc_tokens, "share_pct": _pct(self.lc_tokens, self.total),
            },
            "small_subagents": {
                "evidence": "observed", "max_turns": SMALL_TURNS, "count": self.small,
                "tokens": self.small_tokens, "of_subagents": self.subs,
            },
            "repeated_investigation": {
                "evidence": "inferred", "reads": self.reads, "rereads": self.rereads,
                "discover_after_long_prompt_sessions": self.long_prompt, "long_prompt_chars": LONG_PROMPT,
                "note": "Read tool only; reads done through Bash are not visible",
            },
            "verifications": {
                "evidence": "inferred", "count": self.verifs, "timed": len(timed),
                "minutes": round(sum(timed) / 60, 1) if timed else None,
                "median_seconds": int(statistics.median(timed)) if timed else None,
                "with_result": self.with_result, "failed": self.failed if self.with_result else None,
                "repeated": self.repeated, "repeated_max": self.repeated_max,
                "note": "wall time includes permission waits; background runs are excluded; "
                        "repeated = the same checks in one session with no edit or possible shell write in between, "
                        "repeated_max ignores shell writes: the real figure is most likely between them, but other "
                        "sessions may have changed the files",
            },
            "api_errors": {"evidence": "observed", "total": sum(self.errors.values()), "by_error": dict(self.errors)},
            "skills": {"evidence": "observed", **self.skills},
        }


# ------------------------------------------------------------- REIN records --


def _lines(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                yield line
    except OSError:
        return


def ship_events(dirpath, start: datetime.datetime, end: datetime.datetime):
    """Aggregate `<run>.jsonl` ship events inside the window, one run counted once, or None when the folder is absent."""
    if not dirpath or not os.path.isdir(dirpath):
        return None
    lo, hi = start.timestamp(), end.timestamp()
    runs: dict = {}
    c = {"ignored": 0, "launch": _zero("implement", "audit"), "identity": _zero(*IDENTITY), "escalated": 0,
         "retries": 0, "checks": 0, "outcome": _zero(*OUTCOMES), "kinds": _zero(*KINDS), "next": _zero(*NEXT),
         "relaunch_no_code": 0, "relaunch_kinds": set(), "worker_failed": 0, "seconds": [],
         "questions": _zero(*QUESTION_KINDS, "other"), "waited": [], "answers": 0,
         "verdict": _zero(*VERDICTS, "other"), "basis": _zero(*BASIS, "other"), "blocking": 0}
    for path in sorted(glob.glob(os.path.join(dirpath, "*.jsonl"))):
        try:
            if os.stat(path).st_mtime < lo:
                continue
        except OSError:
            continue
        for line in _lines(path):
            if not line.strip():
                continue
            try:
                e = json.loads(line)
            except (ValueError, RecursionError):
                e = None
            at = _num(e.get("at")) if isinstance(e, dict) else None
            if at is None or e.get("v") != 1 or not isinstance(e.get("event"), str):
                c["ignored"] += 1
                continue
            if not lo <= at <= hi:
                continue
            run = e.get("run") if isinstance(e.get("run"), str) and e.get("run") else path
            r = runs.setdefault(run, {"starts": [], "rank": -1})
            ev = e["event"]
            if ev == "start":
                r["starts"].append((at, e))
            elif ev == "launch":
                role = _pick(e.get("role"), ("implement", "audit"), None)
                if role:
                    c["launch"][role] += 1
                    ident = _pick(e.get("identity"), IDENTITY, None)
                    if ident:
                        c["identity"][ident] += 1
                    c["escalated"] += e.get("escalated") is True
                    c["retries"] += (_int(e.get("attempt")) or 1) > 1
            elif ev == "check":
                kinds = [k for k in e.get("kinds") or [] if k in KINDS] if isinstance(e.get("kinds"), list) else []
                c["checks"] += 1
                c["outcome"][_pick(e.get("outcome"), OUTCOMES, "blocked")] += 1
                nxt = _pick(e.get("next"), NEXT, "none")
                c["next"][nxt] += 1
                for k in set(kinds):
                    c["kinds"][k] += 1
                # No kinds (a red failing test run alone) says nothing either way; a guard rejection is the worker's.
                if nxt == "worker" and kinds and not {"code", "policy"} & set(kinds):
                    c["relaunch_no_code"] += 1
                    c["relaunch_kinds"].add(frozenset(kinds))
                if _num(e.get("seconds")) is not None and e["seconds"] >= 0:
                    c["seconds"].append(e["seconds"])
            elif ev == "worker_failed":
                c["worker_failed"] += e.get("next") == "worker"
            elif ev == "question":
                c["questions"][_pick(e.get("kind"), QUESTION_KINDS)] += 1
            elif ev == "answer":
                c["answers"] += 1
                if _num(e.get("waited")) is not None and e["waited"] >= 0:
                    c["waited"].append(e["waited"])
            elif ev == "audit":
                c["verdict"][_pick(e.get("verdict"), VERDICTS)] += 1
                c["basis"][_pick(e.get("basis"), BASIS)] += 1
                c["blocking"] += _int(e.get("blocking")) or 0
            elif ev in ("delivery", "finish"):
                state = e.get("state") if ev == "delivery" else e.get("delivery")
                if state in DELIVERY:
                    r["rank"] = max(r["rank"], DELIVERY.index(state))
    size = _zero("known", "small", "sequential", "small_or_sequential")
    for r in runs.values():
        if not r["starts"]:
            continue
        first = min(r["starts"], key=lambda s: s[0])[1]  # a resume repeats the size: use the first start
        # 2.3.0 wrote `width`, counted by dependency level, where 1 could still be parallel: not read.
        tasks, parallel = _int(first.get("tasks")), _int(first.get("parallel"))
        a, b = tasks is not None and tasks <= 2, parallel is not None and parallel <= 1
        if parallel is None:  # small ones too, or only the runs that fit the finding would be left
            continue
        size["known"] += 1
        size["small"] += a
        size["sequential"] += b
        size["small_or_sequential"] += a or b
    implement = c["launch"]["implement"]
    relaunched = c["relaunch_no_code"] + c["worker_failed"]
    return {
        "evidence": "observed", "runs": len(runs), "ignored_lines": c["ignored"],
        "resumed_runs": sum(1 for r in runs.values() if len(r["starts"]) > 1 or any(s.get("resumed") is True for _, s in r["starts"])),
        "size": size,
        "launches": {**c["launch"], "identity": c["identity"], "escalated": c["escalated"], "retries": c["retries"]},
        "checks": {"total": c["checks"], "outcome": c["outcome"], "kinds": c["kinds"], "next": c["next"],
                   "seconds_total": round(sum(c["seconds"])) if c["seconds"] else None, "timed": len(c["seconds"])},
        "workers_relaunched_without_code": {
            "after_check": c["relaunch_no_code"], "worker_failed": c["worker_failed"],
            "per_implement_launch": round(relaunched / implement, 3) if implement else None,
            "kinds_seen": sorted({k for ks in c["relaunch_kinds"] for k in ks}),
        },
        "questions": c["questions"],
        "answers": {"count": c["answers"], "timed": len(c["waited"]),
                    "wait_minutes": round(sum(c["waited"]) / 60, 1) if c["waited"] else None},
        "audits": {"verdict": c["verdict"], "basis": c["basis"], "blocking": c["blocking"]},
        "delivery": {s: sum(1 for r in runs.values() if r["rank"] == i) for i, s in enumerate(DELIVERY)},
    }


def gate_logs(dirpath, start: datetime.datetime, end: datetime.datetime):
    """Per-slot totals of `rein gate` logs inside the window (per host, not per project), or None when absent."""
    if not dirpath or not os.path.isdir(dirpath):
        return None
    lo, hi = start.timestamp(), end.timestamp()
    slots = {s: {**_zero("runs", "cached", "failed", "not_invocable", "timeout"), "run_ms": 0, "queue_ms": 0}
             for s in (*SLOTS, "custom")}
    gates = bad = 0
    for path in glob.glob(os.path.join(dirpath, "*.jsonl")):
        try:
            if os.stat(path).st_mtime < lo:
                continue
        except OSError:
            continue
        for line in _lines(path):
            try:
                e = json.loads(line)
            except (ValueError, RecursionError):
                continue
            at = _num(e.get("at")) if isinstance(e, dict) else None
            if at is None or not lo <= at <= hi:
                continue
            gates += 1
            bad += _int(e.get("exit")) not in (0, None)
            for s in e.get("slots") if isinstance(e.get("slots"), list) else []:
                if not isinstance(s, dict):
                    continue
                row = slots[_pick(s.get("slot"), SLOTS, "custom")]
                outcome = _pick(s.get("outcome"), SLOT_OUTCOMES)
                row["runs"] += 1
                row["cached"] += s.get("cached") is True
                for k in ("failed", "not_invocable", "timeout"):
                    row[k] += outcome == k
                if s.get("cached") is not True:
                    row["run_ms"] += max(_num(s.get("runMs") if "runMs" in s else s.get("elapsedMs")) or 0, 0)
                row["queue_ms"] += max(_num(s.get("queueMs")) or 0, 0)
    out = {}
    for name, r in slots.items():
        if r["runs"]:
            out[name] = {**{k: r[k] for k in ("runs", "cached", "failed", "not_invocable", "timeout")},
                         "run_minutes": round(r["run_ms"] / 60000, 1), "queue_minutes": round(r["queue_ms"] / 60000, 1)}
    return {"evidence": "observed", "scope": "per host, not per project: includes REIN's own tests and headless checkouts",
            "gates": gates, "gates_exit_nonzero": bad, "slots": out}


# ----------------------------------------------------------------- findings --


def _finding(id_, origin, certainty, evidence, recommendation, measure):
    return {"id": id_, "origin": origin, "certainty": certainty, "evidence": evidence,
            "recommendation": recommendation, "measure": measure}


def _opus_tokens(report) -> int:
    return sum(r["total"] for c in report.get("categories", {}).values()
               for m, r in c["models"].items() if "opus" in m)


def _not_named_opus(usage) -> tuple:
    rows = [r["not_named"] for m, r in usage["subagent_models"]["by_model"].items() if "opus" in m]
    return sum(r["launches"] for r in rows), sum(r["tokens"] for r in rows)


def _insufficient(area, n, needed, unit):
    return _finding("insufficient-data-" + area, "unknown", "insufficient-data",
                    "%d %s seen in the window; the rules for this area need at least %d" % (n, unit, needed),
                    "Read this area again over a longer window before drawing a conclusion.",
                    "re-run with a longer --days or --since and compare")


def findings(report: dict) -> list:
    """Advice from simple thresholds. Not savings, waste, quality or cause: only what the numbers show."""
    u, out = report.get("usage") or {}, []
    if not u:
        return out
    total = report.get("total") or 0
    subs = u["subagent_models"]["launches"]
    if 0 < subs < MIN_SUBAGENTS:
        out.append(_insufficient("subagents", subs, MIN_SUBAGENTS, "subagents"))
    if subs >= MIN_SUBAGENTS:
        n, tokens = _not_named_opus(u)
        if n >= NOT_NAMED_OPUS:
            out.append(_finding(
                "subagents-without-named-model-on-opus", "workflow", "demonstrated",
                "%d subagents were launched without naming a model and ran on Opus for most turns; Opus processed %s "
                "tokens in subagents launched that way (not all of it avoidable)" % (n, format(tokens, ",")),
                "Consider naming a model when a subagent's task may not need Opus.",
                "run one such task on the cheaper model with the same acceptance checks and compare correctness and rework; tokens are not quota"))
        compared = sum(r["compared"] for r in u["subagent_models"]["by_model"].values())
        miss = sum(r["mismatched"] for r in u["subagent_models"]["by_model"].values())
        if miss >= MISMATCHES:
            out.append(_finding(
                "launch-model-differs-from-observed", "unknown", "demonstrated",
                "%d of %d subagents with a launch model did not run on it in any turn" % (miss, compared),
                "Check how the launch model is resolved before relying on it.",
                "compare the sidecar model with the model in the transcript for a few launches"))
        sm = u["small_subagents"]
        if sm["count"] >= SMALL_COUNT and (_pct(sm["count"], subs) or 0) >= SMALL_SHARE:
            out.append(_finding(
                "many-tiny-subagents", "workflow", "hypothesis",
                "%d of %d subagents (%s%%) ended within %d turns (%s tokens processed, mostly startup context)"
                % (sm["count"], subs, _pct(sm["count"], subs), sm["max_turns"], format(sm["tokens"], ",")),
                "For work this small, doing it in the main session may be enough.",
                "compare tokens and time of the same small task done natively and delegated"))
    if 0 < total < MIN_TOKENS:
        out.append(_insufficient("tokens", total, MIN_TOKENS, "tokens"))
    if total >= MIN_TOKENS:
        share = _pct(_opus_tokens(report), total)
        if share is not None and share >= OPUS_SHARE:
            out.append(_finding(
                "opus-carries-most-tokens", "unknown", "correlation",
                "Opus processed %s%% of the %s tokens (tokens processed, not quota)" % (share, format(total, ",")),
                "Check which responsibilities need Opus and which a cheaper model may cover.",
                "split the share by modality and by named versus not-named subagents, then try one responsibility on another model"))
        lc = u["long_context"]
        if (lc["share_pct"] or 0) >= LONG_SHARE:
            out.append(_finding(
                "long-context-turns", "unknown", "correlation",
                "%s%% of tokens were processed in turns with a context of %s or more (%d turns)"
                % (lc["share_pct"], format(lc["threshold"], ","), lc["turns"]),
                "Consider ending or compacting long sessions at task boundaries.",
                "compare a long session against the same work split in two, on correctness and rework"))
    ri = u["repeated_investigation"]
    if 0 < ri["reads"] < MIN_READS:
        out.append(_insufficient("reads", ri["reads"], MIN_READS, "Read calls"))
    if ri["reads"] >= MIN_READS and (_pct(ri["rereads"], ri["reads"]) or 0) >= REREAD_SHARE:
        out.append(_finding(
            "repeated-file-reads", "workflow", "hypothesis",
            "%d of %d Read calls (%s%%) repeated a read with no edit or compaction in between (Read tool only)"
            % (ri["rereads"], ri["reads"], _pct(ri["rereads"], ri["reads"])),
            "Consider carrying findings forward instead of reading the same range again.",
            "check whether the repeated reads happen after a compaction or in delegated agents"))
    if ri["discover_after_long_prompt_sessions"] >= LONG_PROMPT_SESSIONS:
        out.append(_finding(
            "discover-after-long-prompt", "workflow", "hypothesis",
            "%d sessions invoked rein-discover after a first message of %d characters or more"
            % (ri["discover_after_long_prompt_sessions"], ri["long_prompt_chars"]),
            "A prompt that already settles findings and decisions may only need a spot-check before implementing.",
            "read a few of those sessions to see whether Discover found anything the prompt lacked"))
    v = u["verifications"]
    if 0 < v["count"] < MIN_VERIFS:
        out.append(_insufficient("verification", v["count"], MIN_VERIFS, "verification commands"))
    if v["count"] >= MIN_VERIFS:
        low, high = _pct(v["repeated"], v["count"]) or 0, _pct(v["repeated_max"], v["count"]) or 0
        if high >= REPEAT_SHARE:
            sure = low >= REPEAT_SHARE
            out.append(_finding(
                "repeated-verifications", "unknown", "hypothesis" if sure else "insufficient-data",
                "between %d and %d of %d verification commands (%s%% to %s%%) repeated the same checks with no edit in "
                "between; the range is how far shell commands may have changed files"
                % (v["repeated"], v["repeated_max"], v["count"], low, high),
                "Consider whether a repeated check adds evidence; an unchanged tree gives the same answer." if sure else
                "Measure before changing anything: the two ends of the range say different things.",
                "compare the tree state (git rev-parse, git status) before each check in a few sessions"))
        if (v["minutes"] or 0) >= SLOW_MINUTES:
            out.append(_finding(
                "verification-time", "unknown", "hypothesis",
                "%s minutes of wall time across %d timed verification commands (includes permission waits)"
                % (v["minutes"], v["timed"]),
                "Consider whether the slowest checks can run narrower or in the background.",
                "separate permission waits from run time with the gate logs before concluding"))
    out += _ship_findings(_have(u.get("ship")))
    out += _gate_findings(_have(u.get("gate")))
    err = u["api_errors"]
    if err["total"] >= API_ERRORS:
        provider = sum(err["by_error"][k] for k in ("rate_limit", "overloaded", "server_error"))
        out.append(_finding(
            "api-errors-recurring", "provider" if provider * 2 > err["total"] else "unknown", "demonstrated",
            "%d API error records, by kind: %s" % (err["total"], ", ".join(
                "%s %d" % (k, n) for k, n in err["by_error"].items() if n)),
            "Consider retry or backoff settings, or timing heavy work away from the busiest hours.",
            "check whether the errors cluster around parallel launches"))
    return out


def _ship_findings(s) -> list:
    if not s:
        return []
    out = []
    known = s["size"]["known"]
    if s["runs"] and known < MIN_RUNS:
        out.append(_insufficient("ship", known, MIN_RUNS, "Ship runs with a known size"))
    if known >= MIN_RUNS and (_pct(s["size"]["small_or_sequential"], known) or 0) >= SMALL_RUN_SHARE:
        out.append(_finding(
            "ship-runs-small-or-sequential", "workflow", "hypothesis",
            "%d of %d Ship runs with a recorded size had 2 tasks or fewer, or a plan where no two "
            "tasks could overlap (what the plan allows, not what ran)"
            % (s["size"]["small_or_sequential"], known),
            "For work that small, native execution may be enough; Ship adds durable state and recovery.",
            "compare tokens and time of a small run native and through Ship"))
    w = s["workers_relaunched_without_code"]
    relaunched = w["after_check"] + w["worker_failed"]
    implement = s["launches"]["implement"]
    if 0 < implement < MIN_LAUNCHES:
        out.append(_insufficient("ship-launches", implement, MIN_LAUNCHES, "worker launches"))
    if implement >= MIN_LAUNCHES and relaunched >= RELAUNCHES:
        out.append(_finding(
            "workers-relaunched-without-code-evidence", "unknown", "demonstrated",
            "after %d checks that proved no code defect and %d worker failures, the task went back for another worker "
            "(%d worker launches)" % (w["after_check"], w["worker_failed"], implement),
            "Consider rerunning the check, or asking, before a new worker when the evidence is not about code.",
            "read the kinds of those checks to see which one repeats"))
    n = s["checks"]["kinds"]["unreadable"]
    if n >= UNREADABLE:
        out.append(_finding("unreadable-gate-reports", "rein", "demonstrated",
                            "%d checks had an unreadable gate report" % n,
                            "Consider fixing how the gate report is read before judging the code behind it.",
                            "reproduce one unreadable report with a deterministic fixture"))
    ident = s["launches"]["identity"]
    if ident["substituted"] >= SUBSTITUTED:
        out.append(_finding("agent-identity-substituted", "unknown", "demonstrated",
                            "%d launches reported a different agent or model than requested" % ident["substituted"],
                            "Consider checking what the provider launched before trusting the result's model.",
                            "compare requested and reported identity on those launches"))
    if ident["unverified"] + ident["refused"] >= UNVERIFIED:
        out.append(_finding("agent-identity-unverified-or-refused", "unknown", "demonstrated",
                            "%d launches had an unverified identity and %d were refused" % (ident["unverified"], ident["refused"]),
                            "Consider whether the provider reports the launched model at all.",
                            "check which providers return an empty reported identity"))
    kind, count = max(s["questions"].items(), key=lambda kv: kv[1])
    if count >= QUESTIONS:
        out.append(_finding("recurring-gate-question", "unknown", "correlation",
                            "%d Ship questions of kind %s (all kinds: %s)" % (count, kind, ", ".join(
                                "%s %d" % kv for kv in s["questions"].items() if kv[1])),
                            "Consider whether that question can be settled earlier, in the task or the plan.",
                            "read a few of those questions before changing how the gate asks"))
    return out


def _gate_findings(g) -> list:
    if not g or not g["slots"]:
        return []
    n = sum(r["runs"] for r in g["slots"].values())
    if n < MIN_GATE_SLOTS:
        return [_insufficient("gate", n, MIN_GATE_SLOTS, "gate slot runs")]
    bad = sum(r["failed"] + r["timeout"] + r["not_invocable"] for r in g["slots"].values())
    if (_pct(bad, n) or 0) < GATE_BAD_SHARE:
        return []
    return [_finding(
        "gate-slots-failing", "unknown", "correlation",
        "%d of %d gate slot runs (%s%%) failed, timed out or could not be invoked (this host, all projects)" % (bad, n, _pct(bad, n)),
        "Consider reading which slot fails most before deciding whether the cause is the code or the setup.",
        "split by slot and by project with `rein gate-log`")]


# ------------------------------------------------------------ compare, case --

FIGURES = (
    ("tokens_per_day", "tokens/day"), ("opus_share_pct", "opus share of tokens %"),
    ("subagent_share_pct", "subagent share of tokens %"),
    ("not_named_opus_subagent_share_pct", "not-named Opus subagent share of all tokens %"),
    ("long_context_share_pct", "long-context share of tokens %"),
    ("verification_minutes_per_day", "verification minutes/day"),
    ("repeated_verifications_per_day", "repeated verifications/day"),
    ("compactions_per_day", "compactions/day"), ("small_subagents_per_day", "small subagents/day"),
    ("relaunched_without_code_per_launch", "Ship workers relaunched without code evidence per launch"),
)


def unavailable(report: dict) -> list:
    """What this report cannot say: the fixed list plus what this run lacked."""
    u, out = report.get("usage") or {}, []
    if not _have(u.get("ship")):
        out.append("Ship events (no events folder)")
    if not _have(u.get("gate")):
        out.append("gate logs (no log folder)")
    unknown = sum(r["unknown"]["launches"] for r in u["subagent_models"]["by_model"].values())
    if unknown:
        out.append("how the model was chosen for %d subagents (no sidecar, or a resolved id without the flag)" % unknown)
    v = u["verifications"]
    if v["count"] > v["timed"]:
        out.append("elapsed time of %d verification commands (no result record)" % (v["count"] - v["timed"]))
    return out + list(NOT_OBSERVABLE)


def figures(r: dict) -> dict:
    """Per-day and share figures of one saved or fresh report; None when it did not record them."""
    u = r.get("usage") or {}
    days = _num((r.get("window") or {}).get("days")) or None
    total = r.get("total") or 0

    def per_day(v):
        return round(v / days, 2) if v is not None and days else None

    def named(v):
        return (_pct(v, total) if total else None) if v is not None else None

    opus = _opus_tokens(r) if r.get("categories") is not None else None
    sub = (r.get("categories") or {}).get("subagent", {}).get("total", 0) if r.get("categories") is not None else None
    verif, ship = u.get("verifications") or {}, u.get("ship") or {}
    nn = _not_named_opus(u)[1] if u.get("subagent_models") else None
    return {
        "tokens_per_day": per_day(total) if r.get("total") is not None else None,
        "opus_share_pct": named(opus), "subagent_share_pct": named(sub),
        "not_named_opus_subagent_share_pct": named(nn),
        "long_context_share_pct": (u.get("long_context") or {}).get("share_pct"),
        "verification_minutes_per_day": per_day(verif.get("minutes")),
        "repeated_verifications_per_day": per_day(verif.get("repeated")) if verif else None,
        "compactions_per_day": per_day(r.get("compactions")),
        "small_subagents_per_day": per_day((u.get("small_subagents") or {}).get("count")),
        "relaunched_without_code_per_launch": (ship.get("workers_relaunched_without_code") or {}).get("per_implement_launch"),
    }


def _window(r):
    w = r.get("window") or {}
    try:
        return tuple(datetime.datetime.strptime(w[k], "%Y-%m-%dT%H:%M:%SZ") for k in ("start", "end"))
    except (KeyError, TypeError, ValueError):
        return None


def compare(old: dict, new: dict) -> dict:
    """Side-by-side figures, or ValueError when the two reports are not comparable."""
    for r in (old, new):
        if not isinstance(r, dict) or r.get("mode") != "sessions":
            raise ValueError("not a --sessions report")
    if old.get("counting") != new.get("counting") or old.get("report_schema") != new.get("report_schema"):
        raise ValueError("not comparable: counting or report_schema differ")
    try:  # the file may hold anything: only numbers leave it
        a, b = ({k: _num(v) for k, v in figures(r).items()} for r in (old, new))
        notes, wa, wb = [], _window(old), _window(new)
    except (TypeError, AttributeError, KeyError, ValueError, OverflowError, RecursionError):
        raise ValueError("the saved report is malformed") from None
    if wa and wb:
        if wa[0] < wb[1] and wb[0] < wa[1]:
            notes.append("the two windows overlap, so the same sessions are in both")
        la, lb = (wa[1] - wa[0]).total_seconds(), (wb[1] - wb[0]).total_seconds()
        if abs(la - lb) > 0.05 * max(la, lb):
            notes.append("the windows differ in length (%.1f vs %.1f days); figures are per day" % (la / 86400, lb / 86400))
    return {"figures": {k: {"saved": a[k], "now": b[k]} for k, _ in FIGURES}, "notes": notes,
            "statement": "A change between the two is not a cause, and no change is judged here."}


def case_markdown(report: dict, case_id: str):
    """A Markdown skeleton to turn one finding into an isolated experiment; None for an unknown id."""
    f = next((x for x in report.get("findings", []) if x["id"] == case_id), None)
    if f is None:
        return None
    return "\n".join([
        "# Case: %s" % f["id"], "",
        "Origin: %s. Certainty: %s." % (f["origin"], f["certainty"]), "",
        "## Evidence (aggregate, anonymised)", f["evidence"], "",
        "## Hypothesis (fill in)", "- If we change: ...", "- then this measure moves: ...", "",
        "## Synthetic fixture to build",
        "A small invented project and task that reproduces the pattern. Never real code, prompts or transcripts.", "",
        "## Arms",
        "- A: the current version as it runs today.",
        "- B: the candidate. Starting point: %s" % f["recommendation"],
        "- Same model, effort and conditions in both arms; run each arm more than once.", "",
        "## Acceptance checks",
        "The same checks for both arms, written before the runs and hidden from the workers.", "",
        "## Measures",
        "1. Correctness (the acceptance checks) first.", "2. Rework (extra rounds, repeated fixes).",
        "3. Time to a verifiable result.", "4. Tokens by model (tokens processed, not quota).",
        "Before concluding: %s" % f["measure"], "",
        "## Deterministic test",
        "If a unit test can prove the mechanism, prefer it to live runs: ...", "",
        "## Reviewer", "An independent reviewer who did not run either arm reads the results.", "",
        "## Decision", "Approved by a person: ______. REIN never changes itself.", ""])


def save_json(path: str, report: dict) -> None:
    """Write the aggregate atomically; FileExistsError when `path` already exists (never overwritten)."""
    if os.path.exists(path):
        raise FileExistsError(path)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(path)), prefix=".usage-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2, ensure_ascii=False)
        os.link(tmp, path)
    finally:
        os.unlink(tmp)


# ---------------------------------------------------------------- retention --

_OWN_FILES = (("events", re.compile(r"[0-9a-f]{12}\.jsonl$")), ("gates", re.compile(r".+-[0-9a-f]{16}\.jsonl$")))


def prune(days: int, events_dir: str, gate_dir: str, now: float, delete: bool) -> dict:
    """REIN's own records last written more than `days` days ago: how many, deleted when `delete`.

    Whole regular files with the names REIN gives them. Never the ledger (`rein baseline` compares with
    its rows), Claude's transcripts, gate caches, baselines or saved reports."""
    cutoff, out = now - days * 86400, {"events": 0, "gates": 0}
    for (what, name), folder in zip(_OWN_FILES, (events_dir, gate_dir)):
        for path in glob.glob(os.path.join(folder, "*.jsonl")):
            try:
                found = os.lstat(path)
                if name.match(os.path.basename(path)) and stat.S_ISREG(found.st_mode) and found.st_mtime < cutoff:
                    if delete:
                        os.unlink(path)
                    out[what] += 1
            except OSError:
                continue
    return out


# ---------------------------------------------------------------- rendering --


def _v(x) -> str:
    return "n/a" if x is None else format(x, ",") if isinstance(x, int) else str(x)


def render_findings(report: dict) -> list:
    lines = ["=== FINDINGS (advice from thresholds; not savings, waste, quality or cause) ==="]
    for f in report.get("findings", []):
        lines += ["  [%s]  origin=%s  certainty=%s" % (f["id"], f["origin"], f["certainty"]),
                  "    evidence: %s" % f["evidence"], "    recommendation: %s" % f["recommendation"],
                  "    measure: %s" % f["measure"]]
    if len(lines) == 1:
        lines.append("  none raised in this window")
    return lines


def render_usage(report: dict) -> list:
    u = report.get("usage") or {}
    sm, lc, ri, v = u["subagent_models"], u["long_context"], u["repeated_investigation"], u["verifications"]
    by = {k: sum(r[k]["launches"] for r in sm["by_model"].values()) for k in LAUNCH}
    lines = ["=== USAGE (observed = read from a record, inferred = heuristic) ===",
             "  subagents (observed): %s launched (%d used several models); model named %s / not named %s / unknown %s; "
             "requested model never ran %s" % (
                 _v(sm["launches"]), sm["several_models"], by["named"], by["not_named"], by["unknown"],
                 sum(r["mismatched"] for r in sm["by_model"].values()))]
    for m, r in sm["by_model"].items():
        lines.append("    %-12s named %s (%s tok)  not named %s (%s tok)  unknown %s (%s tok)" % (
            m, r["named"]["launches"], _v(r["named"]["tokens"]), r["not_named"]["launches"],
            _v(r["not_named"]["tokens"]), r["unknown"]["launches"], _v(r["unknown"]["tokens"])))
    mod = u["modality"]
    lines.append("  modality (inferred): " + ("; ".join(
        "%s %d sessions %s tok (opus %s)" % (k, mod[k]["sessions"], _v(mod[k]["total"]), _v(mod[k]["opus_tokens"]))
        for k in MODALITIES if mod[k]["sessions"]) or "no main sessions"))
    lines += [
        "  long context (observed): %s%% of tokens in turns with context >= %s (%d turns)" % (
            _v(lc["share_pct"]), _v(lc["threshold"]), lc["turns"]),
        "  small subagents (observed): %d of %d with <= %d turns, %s tokens" % (
            u["small_subagents"]["count"], u["small_subagents"]["of_subagents"], u["small_subagents"]["max_turns"],
            _v(u["small_subagents"]["tokens"])),
        "  repeated investigation (inferred): %d of %d Read calls repeated (Bash reads invisible); "
        "%d sessions ran rein-discover after a first message >= %d chars" % (
            ri["rereads"], ri["reads"], ri["discover_after_long_prompt_sessions"], ri["long_prompt_chars"]),
        "  verification (inferred): %d commands, %s min (wall time incl. permission waits, background excluded), "
        "failed %s, repeated between %d and %d" % (
            v["count"], _v(v["minutes"]), _v(v["failed"]), v["repeated"], v["repeated_max"]),
        "  api errors (observed): %d %s" % (u["api_errors"]["total"], {k: n for k, n in u["api_errors"]["by_error"].items() if n}),
        "  skills (observed): rein-discover %d, rein-plan %d" % (u["skills"]["rein-discover"], u["skills"]["rein-plan"])]
    s, g = _have(u.get("ship")), _have(u.get("gate"))
    if s is None:
        lines.append("  ship events: unavailable (no events folder)")
    else:
        w = s["workers_relaunched_without_code"]
        lines.append("  ship events (observed): %d runs (%d resumed), %d small or sequential of %s sized; worker launches %d, "
                     "relaunched without code evidence %d (per launch %s); delivery %s" % (
                         s["runs"], s["resumed_runs"], s["size"]["small_or_sequential"],
                         s["size"]["known"], s["launches"]["implement"],
                         w["after_check"] + w["worker_failed"], _v(w["per_implement_launch"]),
                         {k: n for k, n in s["delivery"].items() if n}))
    if g is None:
        lines.append("  gate logs: unavailable (no log folder)")
    else:
        lines.append("  gate logs (observed, per host, not per project; includes REIN's own tests): %d gates, %d exit != 0" % (
            g["gates"], g["gates_exit_nonzero"]))
        for k, r in g["slots"].items():
            lines.append("    %-15s runs %d cached %d failed %d timeout %d not_invocable %d  run %s min  queue %s min" % (
                k, r["runs"], r["cached"], r["failed"], r["timeout"], r["not_invocable"], r["run_minutes"], r["queue_minutes"]))
    lines += [""] + render_findings(report) + ["", "=== NOT OBSERVABLE ==="] + ["  - " + x for x in report.get("unavailable", [])]
    return lines


def render_compare(cmp: dict) -> str:
    lines = ["=== COMPARISON (saved vs now, per day) ===", "  %-60s %12s %12s" % ("", "saved", "now")]
    for key, label in FIGURES:
        f = cmp["figures"][key]
        lines.append("  %-60s %12s %12s" % (label, _v(f["saved"]), _v(f["now"])))
    return "\n".join(lines + ["  n/a = not recorded on that side"] + ["  note: " + n for n in cmp["notes"]] + ["  " + cmp["statement"]])
