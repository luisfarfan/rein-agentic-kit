#!/usr/bin/env python3
"""Real token accounting for Claude Code agent runs, broken down PER MODEL.

Why this exists (measured, not assumed): the spend of a multi-agent workflow is
~90% `cache_read` -- every turn re-reads the whole accumulated context, so
cost ~= turns x context-size. Output tokens are ~0.3%, which is why "make the
model write less" optimizations do nothing. The workflow runtime's own
`budget.spent()` counts ONLY output, so it cannot be used to optimize.

This tool reads the `usage` field of Claude Code's JSONL transcripts (which
includes `cache_read_input_tokens`) and shows where the tokens actually go.

On a subscription plan the number that matters is not the grand total but the
tokens spent on OPUS -- that is the scarce quota you hit first. Hence the
per-model breakdown.

Usage:
    rein token-report                    # most recent workflow run
    rein token-report <dir|file.jsonl>   # a specific run
    rein token-report --json             # machine-readable
    rein token-report --record           # also append to the ledger
    rein token-report --no-record        # never touch the ledger
    rein token-report --record --change measure-itself  # label the row (D2)
    rein token-report --sessions [--days N | --since ISO]  # read-only aggregate of local Claude transcripts
    rein token-report --sessions --save FILE      # keep the aggregate (a baseline, and an anonymised export)
    rein token-report --sessions --compare FILE   # per-day figures next to a saved report
    rein token-report --prune DAYS [--yes]        # REIN's own old records: count them, or delete them
    rein token-report --sessions --findings-only  # just the findings; --case ID: skeleton of an experiment

The ledger (~/.claude/rein/runs.jsonl) is what makes cross-project, cross-session
history possible: raw transcripts get rotated away, a summarized record does not.
"""

from __future__ import annotations

import argparse
import datetime
import glob
import json
import os
import re
import statistics
import sys
from collections import defaultdict

import usage_report as _ur


def default_projects() -> str:
    """Where `--sessions` looks: $CLAUDE_CONFIG_DIR/projects when set, else ~/.claude/projects. Ship's
    own report keeps PROJECTS: its workers need not share the driver's config dir."""
    base = os.environ.get("CLAUDE_CONFIG_DIR")
    return os.path.join(os.path.expanduser(base), "projects") if base else os.path.expanduser("~/.claude/projects")


PROJECTS = os.path.expanduser("~/.claude/projects")
LEDGER_DIR = os.path.expanduser("~/.claude/rein")
LEDGER_PATH = os.path.join(LEDGER_DIR, "runs.jsonl")
BASELINE_PATH = os.path.join(LEDGER_DIR, "baseline.json")

# Metrics that actually predict cost. Anything else is decoration.
# - turns_per_agent : the runaway signal (a 200-turn agent is the whole bill)
# - ctx_max         : how big the re-read context got, per turn
# - opus_share      : the scarce quota on a subscription plan
KEY_METRICS = ("turns_per_agent", "ctx_max", "opus_share")


# ---------------------------------------------------------------- discovery --


def latest_workflow_dir() -> str | None:
    """Most recent `wf_*` dir across ALL projects.

    A run can be launched from any session or window (including a worktree), so
    the default is not scoped to the current project.
    """
    dirs = glob.glob(os.path.join(PROJECTS, "*", "*", "subagents", "workflows", "wf_*"))
    if not dirs:
        return None
    return max(dirs, key=os.path.getmtime)


def _iter_files(target: str) -> list[str]:
    if os.path.isfile(target):
        return [target]
    return sorted(
        glob.glob(os.path.join(target, "*.jsonl")),
        key=os.path.getmtime,
        reverse=True,
    )


def _provenance(target: str) -> dict[str, str]:
    """Pull project / session / workflow id out of the transcript path.

    Layout: ~/.claude/projects/<project>/<session>/subagents/workflows/<wf_id>/
    Anything that does not match degrades to empty strings rather than failing --
    the report still works on an arbitrary folder of transcripts.
    """
    real = os.path.realpath(target)
    parts = real.split(os.sep)
    out = {"project": "", "session": "", "wf_id": "", "path": real}
    if "workflows" in parts:
        i = parts.index("workflows")
        if i + 1 < len(parts) and parts[i + 1].startswith("wf_"):
            out["wf_id"] = parts[i + 1]
        # <project>/<session>/subagents/workflows
        if i >= 3:
            out["session"] = parts[i - 2]
            out["project"] = parts[i - 3]
    return out


def _short_model(model: str) -> str:
    """'claude-opus-5' -> 'opus-5'; 'claude-haiku-4-5-20251001' -> 'haiku-4-5'."""
    m = model.replace("claude-", "")
    kept: list[str] = []
    for part in m.split("-"):
        # Drop the trailing date stamp so families group together.
        if len(part) >= 8 and part.isdigit():
            break
        kept.append(part)
    return "-".join(kept) or model


# ------------------------------------------------------------------ analysis --


def _parse_iso_ts(raw) -> datetime.datetime | None:
    """Parse a transcript record's `timestamp` field (e.g.
    '2026-07-31T00:00:00.037Z') into an aware `datetime`, or `None` if it is
    missing or not a valid ISO-8601 string (D2: unparseable is absent, never
    a crash and never a fabricated time)."""
    if not isinstance(raw, str) or not raw:
        return None
    s = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    try:
        dt = datetime.datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        # A zone-less stamp is not comparable to the aware datetimes the rest
        # of this module works with. Assume UTC rather than crash (D2's
        # "absent is absent" governs missing/unparseable timestamps, not
        # ones that merely lack an explicit offset).
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt


# Claude Code writes ONE transcript record per content block of an assistant
# message (thinking, text, each tool_use), and every one of them repeats the same
# `message.id` and the same `usage`. Adding up records therefore counts a message
# once per block (measured: 2.07x too many records, 2.1x too many tokens). Every
# summary and ledger row carries this marker so a number is never compared with
# one produced by the old per-record counting.
COUNTING = "message-id"
MAX_DAYS = 36500


class _Msg:
    """One assistant message: the deduplicated unit everything is counted in."""

    __slots__ = ("mid", "model", "cr", "cw", "inp", "out", "ts", "trigger", "tools", "events")

    def __init__(self, mid, model, cr, cw, inp, out, ts, trigger):
        self.mid, self.model, self.cr, self.cw, self.inp, self.out = mid, model, cr, cw, inp, out
        self.ts, self.trigger = ts, trigger
        # tool_use block id -> (is_wait, is_watch); filled only by session scans.
        self.tools: dict = {}
        # tool_use id -> usage_report.Ev (reads, edits, verifications...); same scans only.
        self.events: dict = {}

    @property
    def ctx(self) -> int:
        """Context actually carried into this turn (everything but the output)."""
        return self.cr + self.cw + self.inp

    @property
    def total(self) -> int:
        return self.ctx + self.out


def _num(value) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _text(block: dict) -> str:
    return block["text"] if isinstance(block.get("text"), str) else ""


def _content_blocks(rec: dict) -> list:
    content = _dict(rec.get("message")).get("content")
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def _scan(path: str, *, window_start: datetime.datetime | None = None,
          window_end: datetime.datetime | None = None, sessions: bool = False,
          main: bool = False) -> dict:
    """Stream one transcript into deduplicated messages.

    A message id is kept once per file; when its records differ (a partial
    record written while streaming) the one with the largest total wins. Records
    without an id (older transcripts) count once each.

    `sessions=True` is the `--sessions` mode: it keeps only messages inside the
    window, skips the lines it does not need without parsing them, and (for
    `main` transcripts) also tracks who triggered each turn, which tool calls
    each message made, how the session started, and whether it invoked a REIN
    skill. Nothing from the conversation is retained, only those verdicts.
    """
    msgs: dict = {}
    anon = 0
    start_ts: datetime.datetime | None = None
    end_ts: datetime.datetime | None = None
    compactions: list = []
    trigger = "unknown"
    brief = None  # worker kind when the first user text is an Orca-dispatched REIN brief
    first_user_seen = False
    skill = False
    first_len = 0  # length of the first human message (only the number is kept)
    seq = 0  # file order of every record read: tool events and compactions are ordered by it
    compact_seqs: list = []
    commands: list = []  # (skill, record uuid) of slash-command skill calls
    errors: list = []  # (record uuid, allowlisted error) of API error records
    pending: dict = {}  # tool_use id -> verification event still waiting for its result

    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if sessions and start_ts is not None and not (
                '"usage"' in line or 'compact_boundary' in line or (main and '"user"' in line)
                or 'isApiErrorMessage' in line or (pending and any(t in line for t in pending))
            ):
                continue
            try:
                rec = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if not isinstance(rec, dict):
                continue
            ts = _parse_iso_ts(rec.get("timestamp"))
            if ts is not None:
                if start_ts is None:
                    start_ts = ts
                end_ts = ts
            rtype = rec.get("type")
            seq += 1

            if sessions and rtype == "system" and rec.get("subtype") == "compact_boundary":
                if ts is not None and window_start <= ts <= window_end:
                    uuid = rec.get("uuid")
                    compactions.append(uuid if isinstance(uuid, str) else None)
                    compact_seqs.append(seq)
                continue

            if sessions and rec.get("isApiErrorMessage") is True:
                if ts is not None and window_start <= ts <= window_end:
                    uuid = rec.get("uuid")
                    errors.append((uuid if isinstance(uuid, str) else None, _ur.api_error_kind(rec.get("error"))))
                continue

            if sessions and rtype == "user":
                blocks = _content_blocks(rec)
                for b in blocks:  # the result of a verification command: when it came back, and whether it failed
                    ev = pending.pop(b.get("tool_use_id"), None) if b.get("type") == "tool_result" and isinstance(b.get("tool_use_id"), str) else None
                    if ev is not None:
                        ev.done, ev.err = ts or True, b.get("is_error") is True
                if not main:
                    continue
                new = _user_trigger(rec, blocks)
                if new is not None:
                    trigger = new
                    if not first_user_seen and not rec.get("isMeta"):
                        first_user_seen = True
                        joined = "\n".join(_text(b) for b in blocks if b.get("type") == "text")
                        brief = _brief_kind(joined)
                        first_len = len(joined) if new == "human" else 0
                for b in blocks:
                    if b.get("type") == "text" and _is_skill_command(b.get("text")):
                        skill = True
                        if ts is not None and window_start <= ts <= window_end:
                            for tag in _COMMAND_TAG.findall(b["text"]):
                                if _ur.skill_name(tag):
                                    uuid = rec.get("uuid")
                                    commands.append((_ur.skill_name(tag), uuid if isinstance(uuid, str) else None))
                continue

            msg = rec.get("message")
            msg = msg if isinstance(msg, dict) else {}
            usage = msg.get("usage") or rec.get("usage")
            if not isinstance(usage, dict) or not usage:
                continue
            if sessions and (ts is None or not window_start <= ts <= window_end):
                continue
            model = msg.get("model") if isinstance(msg.get("model"), str) and msg.get("model") else "unknown"
            if sessions and model == "<synthetic>":
                continue
            fresh = (
                _num(usage.get("cache_read_input_tokens")), _num(usage.get("cache_creation_input_tokens")),
                _num(usage.get("input_tokens")), _num(usage.get("output_tokens")),
            )
            mid = msg.get("id")
            if isinstance(mid, str) and mid:
                key = mid
            else:
                mid, anon = None, anon + 1
                key = ("anon", anon)
            m = msgs.get(key)
            if m is None:
                m = msgs[key] = _Msg(mid, model, *fresh, ts, trigger)
            elif sum(fresh) > m.total:
                m.model, (m.cr, m.cw, m.inp, m.out) = model, fresh
            if sessions:
                for b in _content_blocks(rec):
                    if b.get("type") != "tool_use":
                        continue
                    tid = b.get("id") if isinstance(b.get("id"), str) else None
                    if main:
                        m.tools[tid if tid else ("anon", len(m.tools))] = _classify_tool(b)
                        if b.get("name") == "Skill" and _is_skill_name(_dict(b.get("input")).get("skill")):
                            skill = True
                    if tid and tid not in m.events:
                        ev = _ur.tool_event(b, seq, ts)
                        if ev is not None:
                            m.events[tid] = ev
                            if ev.kind == "verify":
                                pending[tid] = ev

    return {
        "msgs": list(msgs.values()), "start_ts": start_ts, "end_ts": end_ts,
        "compactions": compactions, "brief": brief, "skill": skill, "first_len": first_len,
        "compact_seqs": compact_seqs, "commands": commands, "errors": errors,
    }


def _claim(scans: list) -> int:
    """Keep every message id in ONE file, and return how many copies were dropped.

    A resumed or forked session starts as a copy of an earlier one, so the same
    ids (identical usage) are in two files. The owner is the file whose first
    timestamp is earliest -- the original, since a copy cannot start before what
    it copies -- with the file name as the tie-break. That makes the result
    independent of listing order and of mtimes; with equal timestamps the choice
    (and so the category) is arbitrary but stable. The owner takes the largest
    usage any copy has, since its own may be partial. A scan carries its `name`.
    """
    far = datetime.datetime.max.replace(tzinfo=datetime.timezone.utc)
    seen: set = set()
    dropped = 0
    largest: dict = {}
    for scan in scans:
        for m in scan["msgs"]:
            if m.mid is not None and (m.mid not in largest or m.total > largest[m.mid][0]):
                largest[m.mid] = (m.total, m.model, m.cr, m.cw, m.inp, m.out)
    for scan in sorted(scans, key=lambda s: (s["start_ts"] or far, s["name"])):
        kept = [m for m in scan["msgs"] if m.mid is None or m.mid not in seen]
        dropped += len(scan["msgs"]) - len(kept)
        for m in kept:
            if m.mid is not None:
                seen.add(m.mid)
                _, m.model, m.cr, m.cw, m.inp, m.out = largest[m.mid]
        scan["msgs"] = kept
    return dropped


def _aggregate(msgs: list) -> tuple:
    totals: dict[str, int] = defaultdict(int)
    by_model: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    ctx_max = 0
    for m in msgs:
        totals["cache_read"] += m.cr
        totals["cache_write"] += m.cw
        totals["input"] += m.inp
        totals["output"] += m.out
        ctx_max = max(ctx_max, m.ctx)
        bm = by_model[_short_model(m.model)]
        bm["turns"] += 1
        bm["total"] += m.total
        bm["cache_read"] += m.cr
    return totals, by_model, ctx_max


def _agent_record(path: str, scan: dict) -> dict:
    msgs = scan["msgs"]
    totals, by_model, ctx_max = _aggregate(msgs)
    # An agent can technically switch models mid-run; attribute it to the model
    # that did most of its turns.
    dominant = max(by_model.items(), key=lambda kv: kv[1]["turns"])[0] if by_model else "unknown"
    start_ts, end_ts = scan["start_ts"], scan["end_ts"]
    return {
        "file": os.path.basename(path),
        "turns": len(msgs),
        "totals": dict(totals),
        "total": sum(totals.values()),
        "ctx_max": ctx_max,
        "model": dominant,
        "by_model": {m: dict(v) for m, v in by_model.items()},
        # ISO strings (not datetimes) so this dict stays JSON-safe; `summarize`
        # re-parses them. First and last record IN FILE ORDER that carry a
        # parseable `timestamp` -- deliberately not min()/max(), so a transcript
        # whose timestamps are genuinely out of order surfaces as exactly that,
        # rather than being silently corrected into a valid span. `None` when no
        # line carried one (D2).
        "start_ts": start_ts.isoformat() if start_ts is not None else None,
        "end_ts": end_ts.isoformat() if end_ts is not None else None,
    }


def analyze(path: str) -> dict:
    """Token accounting for a single transcript (one agent), each message id once."""
    return _agent_record(path, _scan(path))


def summarize(target: str, limit: int | None = None) -> dict:
    """Aggregate every transcript under `target` into one run summary."""
    files = _iter_files(target)
    if limit:
        files = files[:limit]

    # Scan everything first so a message id that appears in several files is
    # counted once, in its owner (see `_claim`).
    scans = []
    for path in files:
        scan = _scan(path)
        scan["name"] = os.path.basename(path)
        scan["path"] = path
        scans.append(scan)
    _claim(scans)

    agents: list[dict] = []
    grand: dict[str, int] = defaultdict(int)
    grand_by_model: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    turns = 0
    ctx_max = 0
    # D1/D2: overlap is measured from each agent's own transcript timestamps,
    # never claimed from a status flag. `agent_min` is a SUM of per-agent
    # spans, so one agent with no usable span (missing, unparseable, or
    # last-seen-before-first-seen timestamps) invalidates the whole run's
    # duration figures -- summing a fabricated 0 alongside real spans would
    # understate the total and poison the overlap ratio computed from it.
    agent_spans_min: list[float] = []
    run_start: datetime.datetime | None = None
    run_end: datetime.datetime | None = None
    spans_valid = True

    for scan in scans:
        a = _agent_record(scan["path"], scan)
        if not a["turns"]:
            continue
        agents.append(
            {
                "file": a["file"],
                "model": a["model"],
                "turns": a["turns"],
                "total": a["total"],
                "cache_read": a["totals"].get("cache_read", 0),
                "ctx_max": a["ctx_max"],
            }
        )
        turns += a["turns"]
        ctx_max = max(ctx_max, a["ctx_max"])
        for key, val in a["totals"].items():
            grand[key] += val
        for model, mv in a["by_model"].items():
            for key, val in mv.items():
                grand_by_model[model][key] += val

        start_dt = _parse_iso_ts(a["start_ts"])
        end_dt = _parse_iso_ts(a["end_ts"])
        if start_dt is None or end_dt is None or end_dt < start_dt:
            spans_valid = False
        else:
            agent_spans_min.append((end_dt - start_dt).total_seconds() / 60.0)
            if run_start is None or start_dt < run_start:
                run_start = start_dt
            if run_end is None or end_dt > run_end:
                run_end = end_dt

    total = sum(grand.values())
    opus_total = sum(v["total"] for m, v in grand_by_model.items() if "opus" in m)

    # Sort loudest agent first: the runaway is what you are hunting.
    agents.sort(key=lambda a: -a["total"])

    prov = _provenance(target)
    summary = {
        "schema": 1,
        "counting": COUNTING,
        "project": prov["project"],
        "session": prov["session"],
        "wf_id": prov["wf_id"],
        "path": prov["path"],
        # File mtime, not wall clock: keeps the record stable if you re-analyze.
        "ts": _mtime_iso(target),
        "agents_counted": len(agents),
        "turns": turns,
        "totals": dict(grand),
        "total": total,
        "ctx_max": ctx_max,
        "turns_per_agent": round(turns / len(agents), 1) if agents else 0,
        "by_model": {m: dict(v) for m, v in grand_by_model.items()},
        "opus_tokens": opus_total,
        "opus_share": round(100 * opus_total / total, 2) if total else 0.0,
        "agents": agents,
    }

    # D2: absent is absent. Only set when EVERY counted agent yielded a real,
    # non-negative span, run_start/run_end were seen, and the wall clock is
    # actually positive -- otherwise these three keys are omitted entirely
    # rather than persisting a fabricated 0m/1.00x that would read as an
    # instant run and poison every average derived from the ledger.
    if spans_valid and agent_spans_min and run_start is not None and run_end is not None:
        wall_clock_min = (run_end - run_start).total_seconds() / 60.0
        if wall_clock_min > 0:
            agent_min = sum(agent_spans_min)
            summary["wall_clock_min"] = round(wall_clock_min, 2)
            summary["agent_min"] = round(agent_min, 2)
            summary["overlap"] = round(agent_min / wall_clock_min, 2)

    return summary


def _mtime_iso(target: str) -> str:
    try:
        ts = os.path.getmtime(target)
    except OSError:
        return ""
    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# -------------------------------------------------------------------- ledger --


def append_to_ledger(summary: dict, ledger_path: str = LEDGER_PATH) -> str:
    """Append (or replace) this run's record in the ledger.

    Keyed by `wf_id` so re-running the report does not duplicate a run. Runs with
    no `wf_id` (an ad-hoc folder of transcripts) are not recorded -- there is no
    stable identity to dedupe on.
    """
    wf_id = summary.get("wf_id")
    if not wf_id:
        return ""

    os.makedirs(os.path.dirname(ledger_path), exist_ok=True)

    record = {k: v for k, v in summary.items() if k != "agents"}
    # Keep a trimmed agent list: enough to spot a runaway, small enough to keep
    # the ledger cheap to read for the whole history.
    record["agents"] = [
        {k: a[k] for k in ("file", "model", "turns", "total", "ctx_max")} for a in summary.get("agents", [])
    ]

    existing: list[dict] = []
    if os.path.exists(ledger_path):
        with open(ledger_path, encoding="utf-8") as fh:
            for line in fh:
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if row.get("wf_id") != wf_id:
                    existing.append(row)

    existing.append(record)
    tmp = ledger_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        for row in existing:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    os.replace(tmp, ledger_path)
    return ledger_path


def read_ledger(ledger_path: str = LEDGER_PATH) -> list[dict]:
    if not os.path.exists(ledger_path):
        return []
    rows = []
    with open(ledger_path, encoding="utf-8") as fh:
        for line in fh:
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return rows


# ------------------------------------------------------------------ baseline --

# The metrics that matter, snapshotted at mark-time so `show` (and later, the
# delta in `rein ledger`) never has to re-open the ledger.
# `counting` is part of the snapshot: a baseline is only comparable with rows counted
# the same way (a row or baseline recorded before it existed reads back `None`).
BASELINE_FIELDS = ("wf_id", "ts", "project", "turns", "turns_per_agent", "ctx_max", "opus_share", "counting")


def mark_baseline(wf_id: str | None, ledger_path: str = LEDGER_PATH, baseline_path: str = BASELINE_PATH) -> dict:
    """Snapshot one ledger row as the baseline. Leaves the ledger itself untouched.

    `wf_id=None` picks the most recent row (by `ts`). Raises `ValueError` naming
    the id if an explicit `wf_id` is not in the ledger -- never stores a dangling
    reference.
    """
    rows = read_ledger(ledger_path)
    if not rows:
        raise ValueError(f"ledger is empty ({ledger_path}) -- nothing to mark as baseline")

    if wf_id:
        match = next((r for r in rows if r.get("wf_id") == wf_id), None)
        if match is None:
            raise ValueError(f"no run {wf_id!r} in the ledger ({ledger_path})")
    else:
        match = max(rows, key=lambda r: r.get("ts", ""))

    record = {k: match.get(k) for k in BASELINE_FIELDS}

    os.makedirs(os.path.dirname(baseline_path), exist_ok=True)
    tmp = baseline_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(record, fh, indent=2, ensure_ascii=False)
    os.replace(tmp, baseline_path)
    return record


class BaselineCorruptError(Exception):
    """The baseline file exists but is not valid JSON.

    Deliberately distinct from "no baseline marked" (a missing file, returned as
    `None`) -- a user who did mark a baseline should be told their file is
    broken, not that nothing was ever marked.
    """


def read_baseline(baseline_path: str = BASELINE_PATH) -> dict | None:
    """Return the baseline record, `None` if none was ever marked.

    Raises `BaselineCorruptError` if the file exists but cannot be parsed --
    callers must not treat that the same as "no baseline".
    """
    if not os.path.exists(baseline_path):
        return None
    with open(baseline_path, encoding="utf-8") as fh:
        try:
            data = json.load(fh)
        except json.JSONDecodeError as exc:
            raise BaselineCorruptError(f"baseline file unreadable: {baseline_path} -- re-run `rein baseline mark`") from exc
    if data is None:
        return None
    if not isinstance(data, dict):
        raise BaselineCorruptError(
            f"baseline file has an unexpected shape ({type(data).__name__}): {baseline_path} -- re-run `rein baseline mark`"
        )
    return data


def clear_baseline(baseline_path: str = BASELINE_PATH) -> bool:
    """Remove the marker. Returns whether anything was actually removed."""
    if not os.path.exists(baseline_path):
        return False
    os.remove(baseline_path)
    return True


def _pct_change(value: float | None, base: float | None) -> float | None:
    """Signed % change of `value` relative to `base`. None if `base` or `value` is missing, or `base` is zero."""
    if base in (None, 0) or value is None:
        return None
    return round(100 * (value - base) / base, 1)


def _fmt_delta(pct: float | None, base: float | None = None, value: float | None = 0) -> str:
    """Label the direction explicitly -- for these metrics lower is always better,
    so a bare signed number is not enough to read at a glance.

    `base` is only used to explain a `None` pct: missing baseline data reads
    differently from a baseline metric that was legitimately zero. `value` is
    the row's own metric -- if the row never recorded it (schema drift), there
    is no real number to compare and reporting one would be fabricated.
    """
    if value is None:
        return "n/a (row missing metric)"
    if pct is None:
        if base == 0:
            return "n/a (baseline 0)"
        return "n/a"
    tag = "better" if pct < 0 else "worse" if pct > 0 else "same"
    return f"{pct:+.1f}% {tag}"


def _counting_label(row: dict) -> str:
    return row.get("counting") or "per-record (legacy)"


def render_ledger(rows: list[dict], ledger_path: str = LEDGER_PATH, baseline: dict | None = None) -> str:
    lines: list[str] = [f"{len(rows)} run(s) in {ledger_path}\n"]

    baseline_wf_id = baseline.get("wf_id") if baseline else None
    baseline_ts = baseline.get("ts") or "" if baseline else ""
    baseline_project = baseline.get("project") if baseline else None
    # A baseline snapshotted before `project` was tracked has no way to say which
    # project it belongs to. The ledger is GLOBAL (all projects in one file), so
    # without a project to key on we cannot tell whether a delta is a real
    # improvement or a comparison against a completely unrelated project's run --
    # suppress deltas entirely rather than guess.
    baseline_stale = bool(baseline) and not baseline_project

    by_project: dict[str, list[dict]] = {}
    for r in rows:
        by_project.setdefault(r.get("project") or "(unknown)", []).append(r)

    for project, runs in sorted(by_project.items()):
        runs = sorted(runs, key=lambda r: r.get("ts", ""))
        total = sum(r.get("total", 0) for r in runs)
        opus = sum(r.get("opus_tokens", 0) for r in runs)
        lines.append(f"{project}   {len(runs)} run(s)   total={total:,}   opus={opus:,} ({100*opus/total if total else 0:.1f}%)")

        window = runs[-5:]
        # The baseline row must stay visible even if it has aged out of the last
        # 5 -- otherwise every later row gets a "vs baseline" delta while the
        # `[baseline]` tag itself is nowhere on screen.
        baseline_in_window = any(r.get("wf_id") == baseline_wf_id for r in window)
        show_baseline_here = (
            baseline_wf_id and project == baseline_project and not baseline_in_window
            and any(r.get("wf_id") == baseline_wf_id for r in runs)
        )
        if show_baseline_here:
            baseline_row = next(r for r in runs if r.get("wf_id") == baseline_wf_id)
            window = sorted([baseline_row, *window], key=lambda r: r.get("ts", ""))

        for r in window:
            # D2: a row recorded without --change (all 13 pre-existing rows,
            # and anyone who still runs token-report bare) has no "change" key
            # at all -- `.get` returns None, the tag is simply omitted, and the
            # row reads back exactly as it always did.
            change_tag = f"  [{r['change']}]" if r.get("change") else ""
            # D2/D3: a row recorded before this task (or one whose transcripts
            # had no usable timestamps) has no "wall_clock_min" key at all --
            # `.get` reads back `None`, and the duration/overlap tag is simply
            # omitted, exactly like the "change" tag above.
            duration_tag = (
                f"  wall={r['wall_clock_min']}m"
                f"  agent={r.get('agent_min', '?')}m"
                f"  overlap={r.get('overlap', '?')}x"
                if r.get("wall_clock_min") is not None else ""
            )
            line = (
                f"    {r.get('ts',''):<21} {r.get('wf_id','')[:14]:<14}{change_tag} "
                f"turns={r.get('turns',0):>4}  turns/agent={r.get('turns_per_agent',0):>5}  "
                f"ctx_max={r.get('ctx_max',0):>8,}  opus={r.get('opus_share',0):>5}%{duration_tag}"
            )
            is_baseline_row = bool(baseline_wf_id) and r.get("wf_id") == baseline_wf_id and project == baseline_project
            if is_baseline_row:
                line += "  [baseline]"
            elif (
                baseline
                and not baseline_stale
                and project == baseline_project
                and r.get("ts", "") > baseline_ts
                and r.get("counting") != baseline.get("counting")
            ):
                # Turns, totals and context peaks were counted per transcript record
                # before message ids were collapsed: a percentage between the two
                # methods would be an artifact of the method, not a change.
                line += (
                    f"\n        vs baseline: not comparable (counting: {_counting_label(r)} vs "
                    f"{_counting_label(baseline)} in the baseline) -- mark a new baseline"
                )
            elif (
                baseline
                and not baseline_stale
                and project == baseline_project
                and r.get("ts", "") > baseline_ts
            ):
                # Only runs recorded AFTER the baseline, in the SAME project, get a
                # delta -- comparing across projects or backwards in time would
                # fabricate a number that means nothing.
                d_turns = _fmt_delta(_pct_change(r.get("turns_per_agent"), baseline.get("turns_per_agent")), baseline.get("turns_per_agent"), r.get("turns_per_agent"))
                d_ctx = _fmt_delta(_pct_change(r.get("ctx_max"), baseline.get("ctx_max")), baseline.get("ctx_max"), r.get("ctx_max"))
                d_opus = _fmt_delta(_pct_change(r.get("opus_share"), baseline.get("opus_share")), baseline.get("opus_share"), r.get("opus_share"))
                line += f"\n        vs baseline: turns/agent {d_turns}  ctx_max {d_ctx}  opus_share {d_opus}"
            lines.append(line)
        if show_baseline_here:
            lines.append("        (baseline older than the runs shown above)")
        lines.append("")

    lines.append("The three numbers that predict cost: turns/agent, ctx_max/turn, opus share.")
    if any(r.get("counting") != COUNTING for r in rows):
        lines.append(
            "Rows without counting=message-id were recorded before duplicate message ids were collapsed: "
            "their tokens, turns and ctx are overstated and not comparable with newer rows."
        )
    if baseline_stale:
        lines.append(
            f"Baseline: {baseline_wf_id} ({baseline_ts}, project unknown -- marked before project tracking was added). "
            "Deltas suppressed -- re-run `rein baseline mark` to fix."
        )
    elif baseline:
        lines.append(f"Baseline: {baseline_wf_id} ({baseline_project}, {baseline_ts}). Deltas above are vs this run -- negative = better.")
    else:
        lines.append("Savings require a marked baseline -- without one this is a trend, not a saving.")
    return "\n".join(lines)


def _fmt_metric(value, fmt: str = "") -> str:
    """Render a baseline metric, or `n/a` when the marked row never had it
    (schema drift -- `mark_baseline` snapshots the key with value `None` rather
    than omitting it, so a plain `.get(k, default)` would never catch this)."""
    if value is None:
        return "n/a"
    return format(value, fmt) if fmt else str(value)


def render_baseline(baseline: dict | None) -> str:
    if not baseline:
        return "no baseline marked (run `rein baseline mark` after recording a run)"
    project = baseline.get("project") or "unknown project"
    return (
        f"baseline: {baseline.get('wf_id')}  ({project}, {baseline.get('ts', '')})\n"
        f"  turns={_fmt_metric(baseline.get('turns'))}  turns_per_agent={_fmt_metric(baseline.get('turns_per_agent'))}  "
        f"ctx_max={_fmt_metric(baseline.get('ctx_max'), ',')}  opus_share={_fmt_metric(baseline.get('opus_share'))}%  "
        f"counting={_counting_label(baseline)}"
    )


# ------------------------------------------------------------------ rendering --


def render_text(summary: dict, recorded: str = "") -> str:
    lines: list[str] = []
    total = summary["total"]
    lines.append(f"run: {summary['wf_id'] or summary['path']}")
    if summary["project"]:
        lines.append(f"project: {summary['project']}")
    lines.append(f"agents: {summary['agents_counted']}   turns: {summary['turns']}   (each message id counted once)")
    lines.append("")

    for a in summary["agents"]:
        cr_pct = 100 * a["cache_read"] / a["total"] if a["total"] else 0
        lines.append(
            f"  {a['file'][:14]:<14} {a['model']:<12} turns={a['turns']:>4}  "
            f"total={a['total']:>12,}  cache_read={cr_pct:>3.0f}%  ctx_max/turn={a['ctx_max']:>8,}"
        )

    lines.append("")
    lines.append(f"=== aggregate ({summary['agents_counted']} agents, {summary['turns']} turns) ===")
    for key, val in sorted(summary["totals"].items(), key=lambda kv: -kv[1]):
        pct = 100 * val / total if total else 0
        lines.append(f"  {key:<12} {val:>14,}  ({pct:>4.1f}%)")
    lines.append(f"  {'TOTAL':<12} {total:>14,}")

    if summary["turns"]:
        per_turn = total // summary["turns"]
        cr_turn = summary["totals"].get("cache_read", 0) // summary["turns"]
        lines.append("")
        lines.append(
            f"  per turn: {per_turn:,} tok (cache_read {cr_turn:,}). "
            f"Lever: fewer turns x smaller context."
        )

    lines.append("")
    lines.append("=== PER MODEL (this is what your subscription limits are made of) ===")
    for model, mv in sorted(summary["by_model"].items(), key=lambda kv: -kv[1]["total"]):
        share = 100 * mv["total"] / total if total else 0
        flag = "  <- SCARCE" if "opus" in model else ""
        lines.append(
            f"  {model:<14} turns={mv['turns']:>4}  total={mv['total']:>13,}  "
            f"({share:>4.1f}%)  cache_read={mv['cache_read']:>13,}{flag}"
        )

    lines.append("")
    lines.append(
        f"  -> OPUS tokens (the expensive quota): {summary['opus_tokens']:,} "
        f"({summary['opus_share']}% of total)"
    )
    lines.append(f"  -> turns/agent: {summary['turns_per_agent']}   ctx_max/turn: {summary['ctx_max']:,}")

    if recorded:
        lines.append("")
        lines.append(f"  recorded in ledger: {recorded}")

    return "\n".join(lines)


# ------------------------------------------------------------------ sessions --
#
# `rein token-report --sessions`: a read-only aggregate over the local Claude
# transcripts. Aggregates only -- no prompt, path, project, session id, account
# or tool argument is ever kept, let alone printed (the scan retains verdicts,
# not text). It never touches the ledger.

CATEGORIES = ("interactive", "plan-discover", "worker-implementation", "worker-audit", "subagent")

# An Orca-dispatched REIN brief. The wrapper carries a `Dispatch ID`; the brief
# itself is what ship.py builds: `build_task_spec` opens with WORKER_PREAMBLE
# (workers) and `build_audit_spec` ends with the `rein review record` command
# (auditors). tests/test_token_report.py pins both strings to ship.py.
_DISPATCH_MARK = "Dispatch ID"
_WORKER_MARK = "You are a Rein ship worker with exactly one task."
_AUDIT_MARK = "Record the verdict with exactly this command"

_COMMAND_TAG = re.compile(r"<command-name>([^<]*)</command-name>")
_KNOWN_ORIGINS = ("human", "task-notification", "peer")


def _brief_kind(text: str) -> str | None:
    if _DISPATCH_MARK not in text:
        return None
    if _WORKER_MARK in text:
        return "worker-implementation"
    if _AUDIT_MARK in text:
        return "worker-audit"
    return None


def _is_skill_name(raw) -> bool:
    """`rein-plan`, `rein:rein-plan`, `/rein:rein-discover`... -- with or without the prefix."""
    return _ur.skill_name(raw) is not None


def _is_skill_command(text) -> bool:
    return isinstance(text, str) and "<command-name>" in text and any(
        _is_skill_name(m) for m in _COMMAND_TAG.findall(text)
    )


def _user_trigger(rec: dict, blocks: list) -> str | None:
    """What a user-side record makes the trigger of the turns after it, or None
    when it does not change it (a tool result, injected meta text, the summary
    written by a compaction -- none of those is somebody starting a run)."""
    if rec.get("isMeta") or rec.get("isCompactSummary"):
        return None
    if any(b.get("type") == "tool_result" for b in blocks):
        return None
    origin = rec.get("origin")
    kind = origin.get("kind") if isinstance(origin, dict) else None
    if kind in _KNOWN_ORIGINS:
        return kind
    if kind is not None:
        return "unknown"
    text = "\n".join(_text(b) for b in blocks if b.get("type") == "text")
    if "<task-notification>" in text[:200]:
        return "task-notification"
    return "human" if text.strip() else "unknown"


# Pure waits and status polls. Deliberately narrow: a command only counts when
# every part of it is one of these, so anything that also does work never does.
_WAIT_TOOLS = {"TaskOutput", "BashOutput", "Monitor", "ScheduleWakeup"}
_REIN = r"(?:python3?\s+)?(?:\S*/)?rein\s+"
_WATCH_CMD = re.compile(_REIN + r"watch(?:\s.*)?$")
_WAIT_CMDS = (
    re.compile(r"sleep\s+[0-9.]+[smhd]?$"),
    _WATCH_CMD,
    re.compile(_REIN + r"ship\s.*(?<!\S)--status(?:\s.*)?$"),
    re.compile(r"gh\s+pr\s+checks(?:\s.*)?$"),
    re.compile(r"gh\s+run\s+(?:watch|view)(?:\s.*)?$"),
)
_PART_SPLIT = re.compile(r"\s*(?:&&|;|\n)\s*")
_QUIET_TAIL = re.compile(r"(?:\s+2>&1)?(?:\s*\|\s*(?:tail|head)(?:\s+-\w+(?:\s+\d+)?)?)?\s*$")
_SHELL_WORK = re.compile(r"[|&;<>`$(){}]")
# Literal arguments (`--jq '.status'`) may hold any character; a double-quoted one that
# could substitute (`$`, backtick) is not literal and stays visible to the check.
_LITERAL = re.compile(r"'[^']*'|\"[^\"$`]*\"")


def _wait_parts(command: str) -> list:
    """The patterns each `&&`/`;`/newline part of `command` matches, or [] when
    any part is not a pure wait."""
    hits = []
    for part in _PART_SPLIT.split(command.strip()):
        part = _QUIET_TAIL.sub("", part.strip(), count=1).strip()
        if not part or _SHELL_WORK.search(_LITERAL.sub("x", part)):
            return []
        match = next((p for p in _WAIT_CMDS if p.match(part)), None)
        if match is None:
            return []
        hits.append(match)
    return hits


def _classify_tool(block: dict) -> tuple:
    """(is_wait, is_watch) for one tool_use block."""
    name = block.get("name")
    if isinstance(name, str) and name in _WAIT_TOOLS:
        return True, False
    if name == "Bash":
        command = _dict(block.get("input")).get("command")
        hits = _wait_parts(command) if isinstance(command, str) else []
        return bool(hits), _WATCH_CMD in hits
    return False, False


_MODEL = re.compile(r"(?:claude-)?(?:opus|sonnet|haiku|fable)(?:-\d+)*")


def _public_model(model: str) -> str:
    """A known model's short name, else "other": a deployment name or ARN may hold an account id."""
    return _short_model(model) if _MODEL.fullmatch(model) else "other"


def _median(values: list) -> int:
    return int(round(statistics.median(values))) if values else 0


class _Bucket:
    """Sums over files, plus the per-file context figures the medians come from."""

    def __init__(self):
        self.files = self.turns = self.input = self.cache_read = self.cache_write = self.output = 0
        self.first: list = []
        self.peak: list = []

    def add_file(self, msgs: list) -> None:
        self.files += 1
        for m in msgs:
            self.turns += 1
            self.input += m.inp
            self.cache_read += m.cr
            self.cache_write += m.cw
            self.output += m.out
        self.first.append(msgs[0].ctx)  # the first turn INSIDE the window, in file order
        self.peak.append(max(m.ctx for m in msgs))

    def as_dict(self) -> dict:
        return {
            "files": self.files, "turns": self.turns, "input": self.input,
            "cache_read": self.cache_read, "cache_write": self.cache_write, "output": self.output,
            "total": self.input + self.cache_read + self.cache_write + self.output,
            "median_first_turn_in_window_ctx": _median(self.first),
            "median_max_ctx": _median(self.peak),
            "files_peak_ge_200k": sum(1 for p in self.peak if p >= _ur.LONG_CTX),
        }


def _session_files(projects_dir: str) -> list:
    """(path, is_main) for every candidate transcript: main sessions and subagents."""
    mains = glob.glob(os.path.join(projects_dir, "*", "*.jsonl"))
    subs = glob.glob(os.path.join(projects_dir, "*", "*", "subagents", "**", "*.jsonl"), recursive=True)
    return [(p, True) for p in sorted(mains)] + [(p, False) for p in sorted(subs)]


def sessions_report(days: float = 30, projects_dir: str | None = None, now: datetime.datetime | None = None, *,
                    since: datetime.datetime | None = None, events_dir: str | None = None,
                    gate_dir: str | None = None) -> dict:
    """Aggregate the local Claude transcripts of the last `days` days (or since `since`). Read-only.

    `events_dir` (ship events) and `gate_dir` (gate logs) are read only when given: the CLI passes
    the defaults, so a direct call never reads the real home by accident."""
    projects_dir = projects_dir or default_projects()
    now = now or datetime.datetime.now(datetime.timezone.utc)
    window_start = since if since is not None else now - datetime.timedelta(days=days)
    if since is not None:
        days = round((now - since).total_seconds() / 86400, 4)
    cutoff = window_start.timestamp()

    scans: list = []
    unreadable = 0
    for path, is_main in _session_files(projects_dir):
        try:
            if os.stat(path).st_mtime < cutoff:
                continue
            scan = _scan(path, window_start=window_start, window_end=now, sessions=True, main=is_main)
        except OSError:
            # Broken symlink, a file that vanished between listing and reading, a
            # directory named *.jsonl, a permission error: counted, never fatal.
            unreadable += 1
            continue
        scan["name"] = os.path.relpath(path, projects_dir)  # tie-break only, never reported
        scan["path"] = path  # to find a subagent's sidecar; never reported
        scan["category"] = (
            scan["brief"] or ("plan-discover" if scan["skill"] else "interactive")
        ) if is_main else "subagent"
        scan["main"] = is_main
        scans.append(scan)
    scanned = len(scans)
    duplicates = _claim(scans)

    cats: dict = {c: _Bucket() for c in CATEGORIES}
    models: dict = {}
    triggers: dict = defaultdict(lambda: {"turns": 0, "total": 0})
    wait = {"turns": 0, "total": 0, "rein_watch_turns": 0, "rein_watch_total": 0}
    main_turns = main_total = 0
    compaction_ids: set = set()
    compactions = {c: 0 for c in CATEGORIES}
    n_compactions = 0
    usage = _ur.Usage()

    for scan in scans:
        for uuid in scan["compactions"]:
            if uuid is None or uuid not in compaction_ids:
                compaction_ids.add(uuid)
                compactions[scan["category"]] += 1
                n_compactions += 1
        usage.add_errors(scan["errors"])
        new_commands = usage.add_commands(scan["commands"])
        msgs = scan["msgs"]
        if not msgs:
            continue
        cat = scan["category"]
        stats = _ur.file_stats(msgs, scan["compact_seqs"])
        if scan["main"]:
            usage.add_main(cat, msgs, stats, scan["first_len"], new_commands)
        else:
            raw = [m.model for m in msgs]
            observed = max(set(raw), key=raw.count)
            usage.add_sub(msgs, stats, _ur.read_sidecar(scan["path"]), _public_model(observed), observed)
        cats[cat].add_file(msgs)
        by_model: dict = defaultdict(list)
        for m in msgs:
            by_model[_public_model(m.model)].append(m)
        for model, group in by_model.items():
            models.setdefault((cat, model), _Bucket()).add_file(group)
        if not scan["main"]:
            continue
        for m in msgs:
            main_turns += 1
            main_total += m.total
            triggers[m.trigger]["turns"] += 1
            triggers[m.trigger]["total"] += m.total
            if m.tools and all(w for w, _ in m.tools.values()):
                wait["turns"] += 1
                wait["total"] += m.total
                if any(watch for _, watch in m.tools.values()):
                    wait["rein_watch_turns"] += 1
                    wait["rein_watch_total"] += m.total

    categories = {}
    for cat in CATEGORIES:
        if not cats[cat].files:
            continue
        row = cats[cat].as_dict()
        row["compactions"] = compactions[cat]
        row["models"] = {
            model: models[(c, model)].as_dict()
            for c, model in sorted(models, key=lambda k: -models[k].turns) if c == cat
        }
        categories[cat] = row

    sections = usage.as_dict()
    sections["ship"] = _ur.ship_events(events_dir, window_start, now) or {"evidence": "unavailable"}
    sections["gate"] = _ur.gate_logs(gate_dir, window_start, now) or {"evidence": "unavailable"}
    report = {
        "mode": "sessions",
        "counting": COUNTING,
        "report_schema": _ur.REPORT_SCHEMA,
        "window": {
            "days": days,
            "start": window_start.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "end": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        },
        "files": {"read": scanned, "unreadable": unreadable},
        "duplicate_messages_dropped": duplicates,
        "turns": sum(c["turns"] for c in categories.values()),
        "total": sum(c["total"] for c in categories.values()),
        "compactions": n_compactions,
        "categories": categories,
        # Two views of the SAME main-session turns. They overlap: never add them.
        "main_sessions": {
            "turns": main_turns,
            "total": main_total,
            "by_trigger": {k: triggers[k] for k in sorted(triggers, key=lambda k: -triggers[k]["total"])},
            "wait_turns": wait,
        },
        "usage": sections,
    }
    report["findings"] = _ur.findings(report)
    report["unavailable"] = _ur.unavailable(report)
    return report


def _h(n: int) -> str:
    for size, unit in ((10**9, "B"), (10**6, "M"), (10**3, "k")):
        if n >= size:
            return f"{n / size:.1f}{unit}"
    return str(n)


def render_sessions(report: dict) -> str:
    w, f = report["window"], report["files"]
    lines = [
        f"Local Claude transcripts, last {w['days']} day(s)  ({w['start']} .. {w['end']})",
        f"files read: {f['read']:,}   unreadable: {f['unreadable']:,}   "
        f"turns: {report['turns']:,} (each message id once; {report['duplicate_messages_dropped']:,} "
        f"copies in other files dropped)   compactions: {report['compactions']:,}",
        "",
    ]
    head = (f"  {'':<24}{'files':>6} {'turns':>8} {'input':>8} {'cache_read':>11} {'cache_write':>12} "
            f"{'output':>8} {'total':>8} {'1st-turn ctx':>13} {'max ctx':>8}")

    def row(label: str, r: dict) -> str:
        return (f"  {label:<24}{r['files']:>6,} {r['turns']:>8,} {_h(r['input']):>8} {_h(r['cache_read']):>11} "
                f"{_h(r['cache_write']):>12} {_h(r['output']):>8} {_h(r['total']):>8} "
                f"{_h(r['median_first_turn_in_window_ctx']):>13} {_h(r['median_max_ctx']):>8}")

    lines += ["=== BY CATEGORY ===", head]
    for cat, c in report["categories"].items():
        lines.append(row(cat, c))
    lines += ["", "=== BY CATEGORY AND MODEL ===", head]
    for cat, c in report["categories"].items():
        for model, r in c["models"].items():
            lines.append(row(f"{cat} / {model}", r))
    lines.append("  1st-turn ctx = median, per file, of the context of its first turn inside the window; "
                 "max ctx = median of each file's largest context.")

    ms = report["main_sessions"]
    lines += ["", f"=== MAIN SESSIONS BY TRIGGER ({ms['turns']:,} turns, {_h(ms['total'])} tokens) ==="]
    for kind, t in ms["by_trigger"].items():
        lines.append(f"  {kind:<20}{t['turns']:>9,} turns {_h(t['total']):>8} tokens")
    wt = ms["wait_turns"]
    lines += [
        "",
        "=== MAIN SESSIONS: WAITING TURNS (a separate view; overlaps the triggers above, do not add) ===",
        f"  wait turns (only waits/status polls)  {wt['turns']:>9,} turns {_h(wt['total']):>8} tokens",
        f"    of which `rein watch`               {wt['rein_watch_turns']:>9,} turns {_h(wt['rein_watch_total']):>8} tokens",
        "",
        "Notes:",
        "  - These are tokens processed per turn, not new tokens, billing or subscription quota.",
        "  - Cache reads dominate: every turn re-reads the whole context.",
        "  - Accounts cannot be attributed from transcripts.",
        "  - Only Claude Code transcripts on this machine; other providers are not included.",
        "  - Categories are heuristics (the first message of the session, skills it invoked); a wait turn is "
        "counted only when every tool call in it is a pure wait or status poll.",
    ]
    if "usage" in report:  # the analysis goes between the tables and the notes
        at = lines.index("Notes:") - 1
        lines[at:at] = [""] + _ur.render_usage(report)
    return "\n".join(lines)


# ----------------------------------------------------------------------- cli --


def _positive_int(raw: str) -> int:
    try:
        value = int(raw)
    except ValueError:
        value = 0
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be a positive integer, got {raw!r}")
    return value


def _since(raw: str) -> datetime.datetime:
    """An ISO date or datetime; a naive one is UTC."""
    text = raw.strip()
    try:
        dt = datetime.datetime.fromisoformat(text[:-1] + "+00:00" if text.endswith("Z") else text)
        return (dt if dt.tzinfo else dt.replace(tzinfo=datetime.timezone.utc)).astimezone(datetime.timezone.utc)
    except (ValueError, OverflowError):
        raise argparse.ArgumentTypeError(f"must be an ISO date or datetime, got {raw!r}")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="rein token-report", description=__doc__)
    p.add_argument(
        "target",
        nargs="?",
        default=None,
        help="transcript folder or .jsonl (default: most recent workflow run)",
    )
    p.add_argument("--limit", type=int, default=None, help="max transcripts to read")
    p.add_argument("--sessions", action="store_true",
                   help="read-only aggregate of the local Claude transcripts (never writes the ledger)")
    p.add_argument("--days", type=_positive_int, default=None, help="with --sessions: window in days (default 30)")
    p.add_argument("--since", type=_since, default=None, metavar="ISO",
                   help="with --sessions: window start, a date or datetime (naive = UTC); not with --days")
    p.add_argument("--projects-dir", default=default_projects(),
                   help="with --sessions: transcripts root (default: $CLAUDE_CONFIG_DIR/projects, else ~/.claude/projects)")
    p.add_argument("--events-dir", default=_ur.default_events_dir(),
                   help="with --sessions: Ship events folder (default: $REIN_EVENTS_DIR, else ~/.claude/rein/ship-events)")
    p.add_argument("--gate-log-dir", default=_ur.default_gate_dir(),
                   help="with --sessions: gate logs folder (default: $REIN_GATE_LOG_DIR, else ~/.claude/rein/verify/log)")
    p.add_argument("--save", default=None, metavar="FILE",
                   help="with --sessions: write the aggregate JSON to FILE (never overwrites): a baseline and an anonymised export")
    p.add_argument("--compare", default=None, metavar="FILE",
                   help="with --sessions: per-day figures next to a report saved with --save")
    p.add_argument("--case", default=None, metavar="ID",
                   help="with --sessions: Markdown skeleton of an experiment for the finding ID")
    p.add_argument("--findings-only", action="store_true", help="with --sessions: print only the findings")
    p.add_argument("--prune", type=_positive_int, default=None, metavar="DAYS",
                   help="count REIN's own records (Ship events, gate logs) older than DAYS; "
                        "with --yes, delete them")
    p.add_argument("--yes", action="store_true", help="with --prune: delete")
    p.add_argument("--json", action="store_true", dest="as_json", help="machine-readable output")
    p.add_argument("--record", action="store_true", help="force append to the ledger")
    p.add_argument("--no-record", action="store_true", help="never touch the ledger")
    p.add_argument("--ledger", default=LEDGER_PATH, help=f"ledger path (default: {LEDGER_PATH})")
    p.add_argument("--change", default="", help="label this run with a change name (D2) -- printed next to wf_id by `rein ledger`")
    p.add_argument(
        "--groups", default="",
        help="JSON-encoded task grouping for this run (e.g. '[[\"T001\"],[\"T002\"]]'), as the loop decided it -- "
             "recorded verbatim, never re-derived",
    )
    p.add_argument(
        "--parallel-path", default=None, choices=["true", "false"], dest="parallel_path",
        help="whether the loop's parallel path actually ran for this run (its own didTakeParallelPath verdict), "
             "as it decided it -- recorded verbatim, never re-derived. Omitted entirely when not passed, so a "
             "'groups=[[...]] overlap=1.00' row never reads as ambiguous between the path never firing and it "
             "firing but the runtime serialising the agents.",
    )
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.days is not None and args.days > MAX_DAYS:
        parser.error("--days must be at most %d" % MAX_DAYS)
    only_sessions = (("--days", args.days), ("--since", args.since), ("--save", args.save), ("--compare", args.compare),
                     ("--case", args.case), ("--findings-only", args.findings_only or None))
    for flag, value in only_sessions:
        if value is not None and not args.sessions:
            parser.error(f"{flag} needs --sessions")
    if args.yes and args.prune is None:
        parser.error("--yes needs --prune")
    if args.prune is not None:
        if args.sessions or args.target or args.record or args.prune > MAX_DAYS:
            parser.error("--prune takes a number of days up to %d, and only --yes" % MAX_DAYS)
        found = _ur.prune(args.prune, args.events_dir, args.gate_log_dir, datetime.datetime.now().timestamp(), args.yes)
        print("%s: %d Ship event file(s) and %d gate log(s) older than %d days%s" % (
            "deleted" if args.yes else "would delete", found["events"], found["gates"],
            args.prune, "" if args.yes else "; add --yes to delete them"))
        return 0
    if args.sessions:
        if args.target or args.record or args.change or args.groups or args.parallel_path is not None:
            parser.error("--sessions is a read-only aggregate: it takes no target and records nothing")
        if args.since is not None and args.days is not None:
            parser.error("--since and --days exclude each other")
        if args.compare and (args.case is not None or args.findings_only):
            parser.error("--compare goes with the full report, not --case or --findings-only")
        if args.case is not None and args.findings_only:
            parser.error("--case and --findings-only exclude each other")
        now = datetime.datetime.now(datetime.timezone.utc)
        if args.since is not None and not args.since < now:
            parser.error("--since must be in the past")
        if args.since is not None and (now - args.since).days > MAX_DAYS:
            parser.error("--since must be at most %d days ago" % MAX_DAYS)
        if not os.path.isdir(args.projects_dir):
            print(f"not found: {args.projects_dir}")
            return 1
        report = sessions_report(args.days or 30, args.projects_dir, now, since=args.since,
                                 events_dir=args.events_dir, gate_dir=args.gate_log_dir)
        comparison = None
        if args.compare:
            try:
                with open(args.compare, encoding="utf-8") as fh:
                    saved = json.load(fh)
            except OSError as exc:
                print(f"--compare: {exc.strerror or 'cannot read'}", file=sys.stderr)
                return 1
            except (ValueError, RecursionError):
                print("--compare: not a JSON report", file=sys.stderr)
                return 1
            try:
                comparison = _ur.compare(saved, report)
            except ValueError as exc:  # fixed messages: nothing from the file
                print(f"--compare: {exc}", file=sys.stderr)
                return 1
        if args.save:
            try:
                _ur.save_json(args.save, report)
            except FileExistsError:
                print("--save: refusing to overwrite an existing file", file=sys.stderr)
                return 1
            except OSError as exc:
                print(f"--save: {exc.strerror or 'cannot write'}", file=sys.stderr)
                return 1
            print("saved the aggregate report", file=sys.stderr)
        if args.case is not None:
            case = _ur.case_markdown(report, args.case)
            if case is None:
                ids = ", ".join(f["id"] for f in report["findings"]) or "none raised in this window"
                print(f"--case: no finding {args.case!r}; available: {ids}", file=sys.stderr)
                return 1
            print(case)
        elif args.findings_only:
            print(json.dumps(report["findings"], indent=2) if args.as_json else "\n".join(_ur.render_findings(report)))
        elif args.as_json:
            print(json.dumps(dict(report, comparison=comparison) if comparison else report, indent=2, ensure_ascii=False))
        else:
            print(render_sessions(report) + ("\n\n" + _ur.render_compare(comparison) if comparison else ""))
        return 0

    target = args.target or latest_workflow_dir()
    if not target:
        print("no workflow runs found under ~/.claude/projects (pass a folder or .jsonl)")
        return 1
    if not os.path.exists(target):
        print(f"not found: {target}")
        return 1

    summary = summarize(target, limit=args.limit)
    if not summary["agents_counted"]:
        print(f"no transcripts with usage data in {target}")
        return 1

    # D2: a ledger row names its change, or the history is unreadable. Absent
    # entirely (not even an empty string) when --change is not passed, so the
    # 13 existing rows -- and any row recorded without a label -- stay exactly
    # as they were: `.get("change")` reads back `None` on them, never "".
    if args.change:
        summary["change"] = args.change

    # AC4: the run's task grouping rides in from the loop's own decision
    # (parallelSummary.parallelGroups) rather than being re-derived here --
    # this module has no way to know how tasks were grouped, only that they
    # were. Malformed JSON is treated like an absent flag (D2): the row reads
    # back with no "groups" key rather than a garbage value.
    if args.groups:
        try:
            summary["groups"] = json.loads(args.groups)
        except json.JSONDecodeError:
            pass

    # Finding #3 (round 1): the loop's own didTakeParallelPath verdict, rides
    # through the same way `groups` does -- recorded exactly as the loop
    # decided it, never re-derived (this module has no way to tell "the
    # parallel path never fired" from "it fired and serialised" on its own).
    # Absent entirely when not passed, same D2 shape as `change`/`groups`.
    if args.parallel_path is not None:
        summary["parallel_path"] = args.parallel_path == "true"

    # Recording is the default: the ledger is only useful if it is complete.
    should_record = not args.no_record
    recorded = append_to_ledger(summary, args.ledger) if should_record else ""

    if args.as_json:
        print(json.dumps({**summary, "recorded": recorded}, indent=2, ensure_ascii=False))
    else:
        print(render_text(summary, recorded))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
