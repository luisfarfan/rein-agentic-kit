"""Tests for token accounting and the run ledger.

The numbers this module produces are the evidence every claim in this repo rests
on. If the accounting is wrong, so is everything else -- hence real assertions on
hand-built transcripts rather than smoke tests.
"""

import contextlib
import datetime
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "plugins", "rein", "lib"))

import ship  # noqa: E402
import ship_decide as sd  # noqa: E402
import token_report as tr  # noqa: E402


def turn(model: str, cache_read: int = 0, cache_write: int = 0, inp: int = 0, out: int = 0) -> str:
    return json.dumps(
        {
            "message": {
                "model": model,
                "usage": {
                    "cache_read_input_tokens": cache_read,
                    "cache_creation_input_tokens": cache_write,
                    "input_tokens": inp,
                    "output_tokens": out,
                },
            }
        }
    )


class Run:
    """A fake workflow run laid out exactly like Claude Code's transcript tree."""

    def __init__(self, agents: dict[str, list[str]], wf_id: str = "wf_test123"):
        self.agents, self.wf_id = agents, wf_id

    def __enter__(self) -> str:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = os.path.join(self.tmp.name, "projects", "-proj", "sess-1", "subagents", "workflows", self.wf_id)
        os.makedirs(self.dir)
        for name, turns in self.agents.items():
            with open(os.path.join(self.dir, f"{name}.jsonl"), "w", encoding="utf-8") as fh:
                fh.write("\n".join(turns) + "\n")
        return self.dir

    def __exit__(self, *exc):
        self.tmp.cleanup()


class TestAnalysis(unittest.TestCase):
    def test_totals_and_context_peak(self):
        with Run({"agent-a": [turn("claude-sonnet-5", cache_read=100, cache_write=10, inp=5, out=1),
                              turn("claude-sonnet-5", cache_read=300, out=2)]}) as d:
            s = tr.summarize(d)
        self.assertEqual(s["turns"], 2)
        self.assertEqual(s["totals"]["cache_read"], 400)
        self.assertEqual(s["total"], 418)
        # ctx_max excludes output: it is what gets re-read, not what was written.
        self.assertEqual(s["ctx_max"], 300)

    def test_provenance_from_transcript_path(self):
        with Run({"agent-a": [turn("claude-haiku-4-5", out=1)]}, wf_id="wf_abc") as d:
            s = tr.summarize(d)
        self.assertEqual(s["wf_id"], "wf_abc")
        self.assertEqual(s["session"], "sess-1")
        self.assertEqual(s["project"], "-proj")

    def test_opus_share_is_the_headline_metric(self):
        with Run({"a": [turn("claude-opus-5", cache_read=900, out=0)],
                  "b": [turn("claude-sonnet-5", cache_read=100, out=0)]}) as d:
            s = tr.summarize(d)
        self.assertEqual(s["opus_tokens"], 900)
        self.assertEqual(s["opus_share"], 90.0)

    def test_turns_per_agent_surfaces_runaway(self):
        with Run({"short": [turn("claude-sonnet-5", out=1)] * 2,
                  "runaway": [turn("claude-sonnet-5", cache_read=1000, out=1)] * 8}) as d:
            s = tr.summarize(d)
        self.assertEqual(s["turns_per_agent"], 5.0)
        # Loudest agent first: the runaway is what you are looking for.
        self.assertEqual(s["agents"][0]["file"], "runaway.jsonl")
        self.assertEqual(s["agents"][0]["turns"], 8)

    def test_agent_attributed_to_its_dominant_model(self):
        with Run({"a": [turn("claude-haiku-4-5", out=1)] + [turn("claude-sonnet-5", out=1)] * 3}) as d:
            s = tr.summarize(d)
        self.assertEqual(s["agents"][0]["model"], "sonnet-5")

    def test_model_names_group_across_date_suffixes(self):
        self.assertEqual(tr._short_model("claude-haiku-4-5-20251001"), "haiku-4-5")
        self.assertEqual(tr._short_model("claude-opus-5"), "opus-5")

    def test_malformed_lines_and_turns_without_usage_are_skipped(self):
        with Run({"a": ["{ not json", json.dumps({"message": {"model": "claude-opus-5"}}),
                        turn("claude-opus-5", cache_read=50, out=1)]}) as d:
            s = tr.summarize(d)
        self.assertEqual(s["turns"], 1)
        self.assertEqual(s["total"], 51)


class TestLedger(unittest.TestCase):
    def _ledger(self) -> str:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        return os.path.join(self.tmp.name, "runs.jsonl")

    def test_append_then_reanalyze_replaces_not_duplicates(self):
        path = self._ledger()
        with Run({"a": [turn("claude-opus-5", cache_read=10, out=1)]}, wf_id="wf_1") as d:
            tr.append_to_ledger(tr.summarize(d), path)
            tr.append_to_ledger(tr.summarize(d), path)
        rows = tr.read_ledger(path)
        self.assertEqual(len(rows), 1, "re-running the report must not duplicate a run")
        self.assertEqual(rows[0]["wf_id"], "wf_1")

    def test_distinct_runs_accumulate(self):
        path = self._ledger()
        for wf in ("wf_1", "wf_2"):
            with Run({"a": [turn("claude-opus-5", out=1)]}, wf_id=wf) as d:
                tr.append_to_ledger(tr.summarize(d), path)
        self.assertEqual({r["wf_id"] for r in tr.read_ledger(path)}, {"wf_1", "wf_2"})

    def test_run_without_identity_is_not_recorded(self):
        """An ad-hoc folder has no stable id, so it cannot be deduped -- skip it."""
        path = self._ledger()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with open(os.path.join(tmp.name, "a.jsonl"), "w", encoding="utf-8") as fh:
            fh.write(turn("claude-opus-5", out=1) + "\n")
        self.assertEqual(tr.append_to_ledger(tr.summarize(tmp.name), path), "")
        self.assertEqual(tr.read_ledger(path), [])

    def test_ledger_record_keeps_agents_but_trimmed(self):
        path = self._ledger()
        with Run({"a": [turn("claude-opus-5", cache_read=10, out=1)]}, wf_id="wf_1") as d:
            tr.append_to_ledger(tr.summarize(d), path)
        agent = tr.read_ledger(path)[0]["agents"][0]
        self.assertEqual(set(agent), {"file", "model", "turns", "total", "ctx_max"})

    def test_corrupt_ledger_line_does_not_lose_the_rest(self):
        path = self._ledger()
        with open(path, "w", encoding="utf-8") as fh:
            fh.write('{"wf_id": "wf_old", "total": 1}\n{ corrupt\n')
        self.assertEqual(len(tr.read_ledger(path)), 1)

    def test_change_label_is_recorded_when_present_in_summary(self):
        """append_to_ledger copies every summary key except 'agents' verbatim --
        a 'change' key set by the CLI's --change flag rides along for free."""
        path = self._ledger()
        with Run({"a": [turn("claude-opus-5", out=1)]}, wf_id="wf_1") as d:
            summary = tr.summarize(d)
            summary["change"] = "measure-itself"
            tr.append_to_ledger(summary, path)
        self.assertEqual(tr.read_ledger(path)[0]["change"], "measure-itself")

    def test_row_without_change_reads_back_cleanly(self):
        """D2: the 13 pre-existing rows (and any row recorded without --change)
        must not be invalidated -- no 'change' key at all, not even empty string."""
        path = self._ledger()
        with Run({"a": [turn("claude-opus-5", out=1)]}, wf_id="wf_old") as d:
            tr.append_to_ledger(tr.summarize(d), path)
        row = tr.read_ledger(path)[0]
        self.assertNotIn("change", row)
        self.assertIsNone(row.get("change"))


class TestChangeFlag(unittest.TestCase):
    def test_build_parser_accepts_change(self):
        args = tr.build_parser().parse_args(["--change", "measure-itself"])
        self.assertEqual(args.change, "measure-itself")

    def test_change_defaults_to_empty(self):
        args = tr.build_parser().parse_args([])
        self.assertEqual(args.change, "")

    def test_main_records_change_label_into_the_ledger(self):
        ledger = os.path.join(tempfile.mkdtemp(), "runs.jsonl")
        self.addCleanup(lambda: shutil.rmtree(os.path.dirname(ledger), ignore_errors=True))
        with Run({"a": [turn("claude-opus-5", out=1)]}, wf_id="wf_ch1") as d:
            with contextlib.redirect_stdout(io.StringIO()) as buf:
                code = tr.main([d, "--change", "measure-itself", "--ledger", ledger, "--json"])
        # asserted, not just silenced: the report the caller sees carries the label
        self.assertEqual(json.loads(buf.getvalue())["change"], "measure-itself")
        self.assertEqual(code, 0)
        rows = tr.read_ledger(ledger)
        self.assertEqual(rows[0]["change"], "measure-itself")

    def test_main_without_change_still_records_and_reads_back(self):
        ledger = os.path.join(tempfile.mkdtemp(), "runs.jsonl")
        self.addCleanup(lambda: shutil.rmtree(os.path.dirname(ledger), ignore_errors=True))
        with Run({"a": [turn("claude-opus-5", out=1)]}, wf_id="wf_nolabel") as d:
            with contextlib.redirect_stdout(io.StringIO()):
                code = tr.main([d, "--ledger", ledger, "--json"])
        self.assertEqual(code, 0)
        rows = tr.read_ledger(ledger)
        self.assertNotIn("change", rows[0])


class TestRenderLedgerShowsChange(unittest.TestCase):
    def test_change_label_appears_next_to_wf_id(self):
        rows = [{
            "wf_id": "wf_labeled", "project": "-proj", "ts": "2026-07-31T00:00:00Z",
            "turns": 10, "turns_per_agent": 5.0, "ctx_max": 1000, "opus_share": 0.0,
            "total": 100, "opus_tokens": 0, "change": "measure-itself",
        }]
        out = tr.render_ledger(rows, "/tmp/runs.jsonl", None)
        self.assertIn("wf_labeled", out)
        self.assertIn("[measure-itself]", out)

    def test_row_without_change_renders_without_a_tag(self):
        rows = [{
            "wf_id": "wf_ca4b1e78", "project": "-proj", "ts": "2026-07-30T00:00:00Z",
            "turns": 242, "turns_per_agent": 30.0, "ctx_max": 5000, "opus_share": 10.0,
            "total": 100, "opus_tokens": 0,
        }]
        out = tr.render_ledger(rows, "/tmp/runs.jsonl", None)
        self.assertIn("wf_ca4b1e78", out)
        self.assertNotIn("[", out.split("wf_ca4b1e78")[1].split("\n")[0])


# ------------------------------------------------- message-id counting (Part 1) --

T0 = "2026-07-01T00:00:{:02d}.000Z"


def rec(mid, model="claude-sonnet-5", cr=0, cw=0, inp=0, out=0, ts=None, blocks=None, uuid=None):
    """One assistant record, as Claude Code writes it: ONE PER CONTENT BLOCK, each
    repeating the message id and the usage."""
    r = {
        "type": "assistant",
        "message": {
            "id": mid, "model": model, "content": blocks or [{"type": "text", "text": "x"}],
            "usage": {"cache_read_input_tokens": cr, "cache_creation_input_tokens": cw,
                      "input_tokens": inp, "output_tokens": out},
        },
    }
    if mid is None:
        del r["message"]["id"]
    if ts:
        r["timestamp"] = ts
    if uuid:
        r["uuid"] = uuid
    return json.dumps(r)


class TestMessageIdCounting(unittest.TestCase):
    def test_blocks_of_one_message_count_once(self):
        with Run({"a": [rec("m1", cr=100, inp=5, out=1)] * 3 + [rec("m2", cr=300, out=2)]}) as d:
            a = tr.analyze(os.path.join(d, "a.jsonl"))
            s = tr.summarize(d)
        self.assertEqual((a["turns"], a["total"], a["ctx_max"]), (2, 408, 300))
        self.assertEqual((s["turns"], s["total"], s["ctx_max"]), (2, 408, 300))
        self.assertEqual(s["by_model"]["sonnet-5"], {"turns": 2, "total": 408, "cache_read": 400})

    def test_duplicates_that_differ_keep_the_largest_total(self):
        with Run({"a": [rec("m1", cr=100, out=1), rec("m1", cr=100, out=40), rec("m1", cr=100, out=7)]}) as d:
            a = tr.analyze(os.path.join(d, "a.jsonl"))
        self.assertEqual((a["turns"], a["totals"]["output"], a["total"]), (1, 40, 140))

    def test_records_without_an_id_still_count_once_each(self):
        with Run({"a": [rec(None, cr=10, out=1)] * 3}) as d:
            self.assertEqual(tr.analyze(os.path.join(d, "a.jsonl"))["turns"], 3)

    def test_timestamps_keep_their_semantics(self):
        with Run({"a": [rec("m1", ts=T0.format(5)), rec("m1", ts=T0.format(9)), rec("m2", ts=T0.format(7))]}) as d:
            a = tr.analyze(os.path.join(d, "a.jsonl"))
        self.assertTrue(a["start_ts"].startswith("2026-07-01T00:00:05"))
        self.assertTrue(a["end_ts"].startswith("2026-07-01T00:00:07"))  # last record IN FILE ORDER

    def test_summarize_counts_an_id_found_in_several_files_once(self):
        shared = [rec("m1", cr=100, out=1, ts=T0.format(1)), rec("m2", cr=200, out=1, ts=T0.format(2))]
        with Run({"fork": shared + [rec("m3", cr=50, out=1, ts=T0.format(9))], "orig": shared}) as d:
            s = tr.summarize(d)
        self.assertEqual((s["turns"], s["total"]), (3, 353))
        # The tie on start time goes to the file name, not to listing order or mtime.
        self.assertEqual({a["file"]: a["turns"] for a in s["agents"]}, {"fork.jsonl": 3})

    def test_the_earliest_file_owns_a_shared_id(self):
        later = [rec("m1", cr=100, out=1, ts=T0.format(30)), rec("m9", cr=7, out=1, ts=T0.format(31))]
        earlier = [rec("m0", cr=1, out=1, ts=T0.format(1)), rec("m1", cr=100, out=1, ts=T0.format(2))]
        with Run({"a-later": later, "z-earlier": earlier}) as d:
            os.utime(os.path.join(d, "z-earlier.jsonl"), (1, 1))  # mtime must not decide it
            s = tr.summarize(d)
        self.assertEqual({a["file"]: a["turns"] for a in s["agents"]}, {"z-earlier.jsonl": 2, "a-later.jsonl": 1})

    def test_summary_and_ledger_rows_carry_the_counting_marker(self):
        path = os.path.join(tempfile.mkdtemp(), "runs.jsonl")
        self.addCleanup(lambda: shutil.rmtree(os.path.dirname(path), ignore_errors=True))
        with Run({"a": [rec("m1", out=1)]}, wf_id="wf_m") as d:
            s = tr.summarize(d)
            tr.append_to_ledger(s, path)
        self.assertEqual((s["schema"], s["counting"]), (1, "message-id"))
        self.assertEqual(tr.read_ledger(path)[0]["counting"], "message-id")


class TestCountingComparability(unittest.TestCase):
    ROW = {"wf_id": "wf_new", "project": "-p", "ts": "2026-08-02T00:00:00Z", "turns": 10, "turns_per_agent": 5.0,
           "ctx_max": 1000, "opus_share": 10.0, "total": 100, "opus_tokens": 10}
    BASE = {"wf_id": "wf_base", "project": "-p", "ts": "2026-08-01T00:00:00Z", "turns": 20, "turns_per_agent": 10.0,
            "ctx_max": 2000, "opus_share": 20.0}

    def render(self, row_counting, base_counting):
        row, base = dict(self.ROW), dict(self.BASE)
        if row_counting:
            row["counting"] = row_counting
        if base_counting:
            base["counting"] = base_counting
        return tr.render_ledger([{**base, "total": 200, "opus_tokens": 0}, row], "/tmp/runs.jsonl", base)

    def test_new_row_against_a_legacy_baseline_is_not_comparable(self):
        out = self.render("message-id", None)
        self.assertIn("vs baseline: not comparable", out)
        self.assertNotIn("% better", out)
        self.assertNotIn("% worse", out)

    def test_legacy_row_against_a_new_baseline_is_not_comparable(self):
        out = self.render(None, "message-id")
        self.assertIn("vs baseline: not comparable", out)
        self.assertNotIn("% better", out)

    def test_same_counting_still_shows_the_delta(self):
        for counting in (None, "message-id"):
            out = self.render(counting, counting)
            self.assertIn("-50.0% better", out)
            self.assertNotIn("vs baseline: not comparable", out)

    def test_baseline_snapshot_keeps_the_marker_and_old_ones_still_load(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        ledger, base = os.path.join(tmp, "runs.jsonl"), os.path.join(tmp, "baseline.json")
        with open(ledger, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({**self.BASE, "counting": "message-id"}) + "\n")
        self.assertEqual(tr.mark_baseline("wf_base", ledger, base)["counting"], "message-id")
        with open(base, "w", encoding="utf-8") as fh:  # a baseline written before the marker existed
            json.dump(self.BASE, fh)
        self.assertIn("legacy", tr.render_baseline(tr.read_baseline(base)))


# ------------------------------------------------------ --sessions (Part 2) --

NOW = datetime.datetime(2026, 7, 31, 12, 0, 0, tzinfo=datetime.timezone.utc)


def day(n, sec=0):
    """A timestamp n days before NOW."""
    return (NOW - datetime.timedelta(days=n)).replace(second=sec).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def user(text="hello", ts=None, origin="absent", meta=False, tool_result=False, compact=False):
    content = [{"type": "tool_result", "tool_use_id": "t", "content": "ok"}] if tool_result else text
    r = {"type": "user", "message": {"role": "user", "content": content}}
    if origin != "absent":
        r["origin"] = {"kind": origin} if origin else None
    if meta:
        r["isMeta"] = True
    if compact:
        r["isCompactSummary"] = True
    if ts:
        r["timestamp"] = ts
    return json.dumps(r)


def tool(name, **inp):
    return {"type": "tool_use", "id": "tu_" + name + str(sorted(inp.items())), "name": name, "input": inp}


def bash(command):
    return tool("Bash", command=command)


def compact_boundary(ts, uuid):
    return json.dumps({"type": "system", "subtype": "compact_boundary", "timestamp": ts, "uuid": uuid})


class Projects:
    """A fake ~/.claude/projects tree: main sessions and subagents."""

    def __init__(self, files: dict[str, list[str]]):
        self.files = files

    def __enter__(self) -> str:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "projects")
        for rel, lines in self.files.items():
            path = os.path.join(self.root, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("\n".join(lines) + "\n")
            os.utime(path, (NOW.timestamp(), NOW.timestamp()))
        return self.root

    def __exit__(self, *exc):
        self.tmp.cleanup()


def report(root, days=30):
    return tr.sessions_report(days, root, now=NOW)


class TestSessionsSources(unittest.TestCase):
    def test_main_sessions_and_all_subagents_are_read_by_mtime(self):
        with Projects({
            "-p/s1.jsonl": [rec("m1", cr=10, out=1, ts=day(1))],
            "-p/s1/subagents/agent-a.jsonl": [rec("a1", cr=20, out=1, ts=day(1))],
            "-p/s1/subagents/workflows/wf_1/agent-b.jsonl": [rec("b1", cr=30, out=1, ts=day(1))],
            "-p/old.jsonl": [rec("o1", cr=999, ts=day(1))],
        }) as root:
            old = os.path.join(root, "-p", "old.jsonl")
            os.utime(old, (NOW.timestamp() - 40 * 86400,) * 2)
            rep = report(root)
        self.assertEqual(rep["categories"]["interactive"]["cache_read"], 10)
        self.assertEqual(rep["categories"]["subagent"]["cache_read"], 50)
        self.assertEqual(rep["categories"]["subagent"]["files"], 2)
        self.assertEqual(rep["files"], {"read": 3, "unreadable": 0})

    def test_only_messages_inside_the_window_count(self):
        with Projects({"-p/s.jsonl": [
            rec("early", cr=1000, ts=day(45)),     # the session started before the window
            rec("in1", cr=10, out=1, ts=day(3)),
            rec("in2", cr=40, out=1, ts=day(2)),
            rec("nots", cr=5000),                  # no timestamp: cannot be placed in the window
        ]}) as root:
            c = report(root)["categories"]["interactive"]
        self.assertEqual((c["turns"], c["cache_read"]), (2, 50))
        # "first turn" is the first one INSIDE the window, not the session's first.
        self.assertEqual(c["median_first_turn_in_window_ctx"], 10)
        self.assertEqual(c["median_max_ctx"], 40)

    def test_synthetic_messages_are_skipped(self):
        with Projects({"-p/s.jsonl": [rec("s1", model="<synthetic>", cr=500, ts=day(1)),
                                      rec("r1", cr=7, ts=day(1))]}) as root:
            rep = report(root)
        self.assertEqual(rep["turns"], 1)
        self.assertNotIn("<synthetic>", json.dumps(rep))

    def test_blocks_dedupe_within_a_file_and_ids_across_files(self):
        with Projects({
            "-p/orig.jsonl": [rec("m1", cr=100, out=1, ts=day(2, 1))] * 3,
            "-p/fork.jsonl": [rec("m1", cr=100, out=1, ts=day(2, 1)), rec("m2", cr=5, out=1, ts=day(1))],
            "-p/orig/subagents/agent-x.jsonl": [rec("m1", cr=100, out=1, ts=day(2, 1))],
        }) as root:
            rep = report(root)
        self.assertEqual(rep["turns"], 2)
        self.assertEqual(rep["duplicate_messages_dropped"], 2)

    def test_subagents_group_by_the_model_that_ran(self):
        with Projects({"-p/s/subagents/a.jsonl": [rec("a1", model="claude-opus-5", cr=9, ts=day(1)),
                                                  rec("a2", model="claude-haiku-4-5-20251001", cr=3, ts=day(1))]}) as root:
            models = report(root)["categories"]["subagent"]["models"]
        self.assertEqual(set(models), {"opus-5", "haiku-4-5"})
        self.assertEqual(models["opus-5"]["cache_read"], 9)
        self.assertEqual(models["opus-5"]["files"], 1)

    def test_malformed_lines_are_tolerated(self):
        with Projects({"-p/s.jsonl": ["{ nope", "[1, 2]", rec("m1", cr=4, ts=day(1))]}) as root:
            self.assertEqual(report(root)["turns"], 1)

    def test_unreadable_files_are_counted_not_fatal(self):
        with Projects({"-p/ok.jsonl": [rec("m1", cr=4, ts=day(1))],
                       "-p/gone.jsonl": [rec("m2", cr=8, ts=day(1))]}) as root:
            os.symlink(os.path.join(root, "nowhere.jsonl"), os.path.join(root, "-p", "broken.jsonl"))
            os.makedirs(os.path.join(root, "-p", "isdir.jsonl"))
            real_scan = tr._scan

            def vanish(path, **kw):  # the file is listed, then removed before it is read
                if path.endswith("gone.jsonl"):
                    raise FileNotFoundError(path)
                return real_scan(path, **kw)

            with mock.patch.object(tr, "_scan", vanish):
                rep = report(root)
        self.assertEqual(rep["turns"], 1)
        self.assertEqual(rep["files"], {"read": 1, "unreadable": 3})


def real_briefs():
    """The briefs Orca delivers, built by the real ship.py builders and wrapped like a dispatch."""
    task = sd.TaskState(id="T1", repo="api", deps=[], human_review=False, verification="make test",
                        type="implementation")
    worker = ship.build_task_spec(task, {"tasks": [{"id": "T1", "title": "Do it"}]})
    audit = ship.build_audit_spec({}, {"/wt": ["a.py"]}, "You review completed changes.", audit_root="/wt", change="c")
    wrap = "Task ID: t1\nDispatch ID: d1\nWhen done call worker_done.\n\n"
    return wrap + worker, wrap + audit


class TestSessionsRobustness(unittest.TestCase):
    TS = (NOW - datetime.timedelta(days=1)).isoformat()

    def test_malformed_records_never_crash_the_report(self):
        def user(content):
            return json.dumps({"type": "user", "timestamp": self.TS, "message": content})
        bad_tool = [{"type": "tool_use", "id": ["x"], "name": n, "input": "oops"} for n in ("Bash", "Skill", ["x"])]
        lines = [user("text"), user({"content": [{"type": "text", "text": 7}]}),
                 json.dumps({"type": "assistant", "timestamp": self.TS, "message": "oops"}),
                 json.dumps({"type": "system", "subtype": "compact_boundary", "timestamp": self.TS, "uuid": ["x"]}),
                 rec("a", inp=5, ts=self.TS, blocks=bad_tool)]
        with Projects({"p/s.jsonl": lines}) as root:
            out = report(root)
        self.assertEqual((out["turns"], out["total"], out["compactions"]), (1, 5, 1))

    def test_unknown_model_names_are_not_printed(self):
        arn = "arn:aws:bedrock:us-east-1:123456789012:inference-profile/claude-opus-5-5"
        with Projects({"p/s.jsonl": [rec("a", model=arn, inp=5, ts=self.TS),
                                     rec("b", model="claude-haiku-4-5-20251001", inp=5, ts=self.TS)]}) as root:
            out = report(root)
        self.assertNotIn("123456789012", json.dumps(out))
        self.assertEqual(set(out["categories"]["interactive"]["models"]), {"other", "haiku-4-5"})

    def test_the_owner_takes_the_largest_usage_of_any_copy(self):
        early = (NOW - datetime.timedelta(days=2)).isoformat()
        with Projects({"p/a.jsonl": [rec("a", inp=1, out=1, ts=early)],
                       "p/b.jsonl": [rec("a", inp=1, out=100, ts=self.TS)]}) as root:
            out = report(root)
        self.assertEqual((out["turns"], out["total"]), (1, 101))

    def test_the_window_ends_now_and_days_is_bounded(self):
        future = (NOW + datetime.timedelta(days=90)).isoformat()
        with Projects({"p/s.jsonl": [rec("a", inp=5, ts=self.TS), rec("b", inp=7, ts=future)]}) as root:
            self.assertEqual(report(root)["total"], 5)
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            tr.main(["--sessions", "--days", "999999999"])


class TestSessionCategories(unittest.TestCase):
    def test_markers_are_pinned_to_the_real_brief_builders(self):
        worker, audit = real_briefs()
        self.assertEqual(tr._brief_kind(worker), "worker-implementation")
        self.assertEqual(tr._brief_kind(audit), "worker-audit")
        self.assertTrue(ship.WORKER_PREAMBLE.startswith(tr._WORKER_MARK))
        self.assertIsNone(tr._brief_kind(worker.replace("Dispatch ID", "x")))  # not dispatched by Orca

    def categories(self, files):
        with Projects(files) as root:
            return set(report(root)["categories"])

    def test_each_category(self):
        worker, audit = real_briefs()
        plain = [rec("m", cr=1, ts=day(1))]
        cases = {
            "worker-implementation": [user(worker, ts=day(1))] + plain,
            "worker-audit": [user(audit, ts=day(1))] + plain,
            "interactive": [user("fix the bug", ts=day(1))] + plain,
        }
        for want, lines in cases.items():
            with self.subTest(want):
                self.assertEqual(self.categories({"-p/s.jsonl": lines}), {want})
        self.assertEqual(self.categories({"-p/s/subagents/a.jsonl": [user(worker, ts=day(1))] + plain}), {"subagent"})

    def test_plan_and_discover_by_skill_call_or_command_tag_with_or_without_prefix(self):
        for name in ("rein-plan", "rein:rein-plan", "rein-discover", "rein:rein-discover"):
            with self.subTest(skill=name):
                lines = [user("go", ts=day(1)), rec("m", cr=1, ts=day(1), blocks=[tool("Skill", skill=name)])]
                self.assertEqual(self.categories({"-p/s.jsonl": lines}), {"plan-discover"})
        for tag in ("/rein-plan", "/rein:rein-discover"):
            with self.subTest(tag=tag):
                lines = [user(f"<command-message>x</command-message><command-name>{tag}</command-name>", ts=day(1)),
                         rec("m", cr=1, ts=day(1))]
                self.assertEqual(self.categories({"-p/s.jsonl": lines}), {"plan-discover"})
        other = [user("go", ts=day(1)), rec("m", cr=1, ts=day(1), blocks=[tool("Skill", skill="rein:rein-ship")])]
        self.assertEqual(self.categories({"-p/s.jsonl": other}), {"interactive"})


class TestSessionTriggersAndWaits(unittest.TestCase):
    def run_main(self, lines):
        with Projects({"-p/s.jsonl": lines}) as root:
            return report(root)["main_sessions"]

    def test_trigger_is_the_latest_real_user_input(self):
        lines = [
            rec("m0", out=1, ts=day(9)),                                   # before any user input
            user("do it", ts=day(8), origin="human"),
            rec("m1", out=1, ts=day(8, 1)),
            user(ts=day(8, 2), tool_result=True, origin="peer"),           # a tool result changes nothing
            rec("m2", out=1, ts=day(8, 3)),
            user("<task-notification>done</task-notification>", ts=day(7), origin=None),
            rec("m3", out=1, ts=day(7, 1)),
            user("injected reminder", ts=day(6), meta=True),               # meta text changes nothing
            rec("m4", out=1, ts=day(6, 1)),
            user("a real question", ts=day(5)),                            # null origin: plain text is human
            rec("m5", out=1, ts=day(5, 1)),
            user("hi from a peer", ts=day(4), origin="peer"),
            rec("m6", out=1, ts=day(4, 1)),
            user("This session is being continued...", ts=day(3), compact=True),
            rec("m7", out=1, ts=day(3, 1)),
            user("x", ts=day(2), origin="something-new"),
            rec("m8", out=1, ts=day(2, 1)),
        ]
        by = {k: v["turns"] for k, v in self.run_main(lines)["by_trigger"].items()}
        self.assertEqual(by["unknown"], 2)            # m0 (no input yet) and m8 (unrecognised origin)
        self.assertEqual(by["human"], 3)              # m1, m2 (tool result) and m5
        self.assertEqual(by["task-notification"], 2)  # m3, m4 (meta did not reset it)
        self.assertEqual(by["peer"], 2)               # m6, m7 (the compaction summary is not input)
        self.assertEqual(sum(by.values()), 9)

    def test_tool_use_blocks_are_joined_before_waits_are_classified(self):
        lines = [
            user("go", ts=day(1)),
            # same message id, two records: a wait block, then real work -> NOT a wait turn
            rec("w1", out=1, ts=day(1, 1), blocks=[tool("Monitor", id="a")]),
            rec("w1", out=1, ts=day(1, 1), blocks=[bash("ls -la")]),
            # a thinking-only record followed by the wait call -> a wait turn
            rec("w2", out=1, ts=day(1, 2), blocks=[{"type": "thinking", "thinking": "hmm"}]),
            rec("w2", out=1, ts=day(1, 2), blocks=[tool("TaskOutput", task_id="t")]),
            # waits only, one of them `rein watch` -> a wait turn and a watch turn
            rec("w3", out=1, ts=day(1, 3), blocks=[bash("sleep 30")]),
            rec("w3", out=1, ts=day(1, 3), blocks=[bash("rein watch ship-1")]),
            # no tool call at all -> not a wait
            rec("w4", out=1, ts=day(1, 4)),
        ]
        wait = self.run_main(lines)["wait_turns"]
        self.assertEqual((wait["turns"], wait["rein_watch_turns"]), (2, 1))

    def test_pure_waits_and_status_polls(self):
        for cmd in ("sleep 30", "sleep 2m", "rein watch ship-1 --json", "python3 /x/bin/rein watch c",
                    "rein ship my-change --status", "gh pr checks 12", "gh run watch 99", "gh run view 99",
                    "sleep 5 && gh pr checks 3", "rein watch c 2>&1 | tail -20",
                    "gh run view 9 --json status --jq '.status'"):
            with self.subTest(cmd=cmd):
                self.assertTrue(tr._classify_tool(bash(cmd))[0])
        for name in ("TaskOutput", "BashOutput", "Monitor", "ScheduleWakeup"):
            self.assertTrue(tr._classify_tool(tool(name))[0])

    def test_compound_commands_with_other_work_do_not_count(self):
        for cmd in ("sleep 5; ls", "sleep 5 && make test", "rein watch c && git push", "gh pr checks 3 | grep fail",
                    "rein watch c > out.txt", "gh run view 1 --log; rm -rf x", "sleep $(cat n)", "echo sleep 5",
                    "cd /x && sleep 5", "rein ship c --dry-run", "gh pr merge 3", "sleep 5 || true"):
            with self.subTest(cmd=cmd):
                self.assertEqual(tr._classify_tool(bash(cmd)), (False, False))
        self.assertEqual(tr._classify_tool(tool("Read", file_path="/x")), (False, False))

    def test_compactions_are_counted_once_per_boundary(self):
        shared = compact_boundary(day(2), "u1")
        with Projects({
            "-p/a.jsonl": [rec("m", cr=1, ts=day(3)), shared, compact_boundary(day(1), "u2"),
                           compact_boundary(day(50), "u3")],  # outside the window
            "-p/b.jsonl": [shared],                           # a fork copies the boundary
        }) as root:
            self.assertEqual(report(root)["compactions"], 2)


class TestSessionsOutput(unittest.TestCase):
    SECRET = ("SECRET-PROMPT", "SECRET-ARG", "-secret-project", "secret-session-id", "/secret/path")

    def tree(self):
        p, a, proj, sess, path = self.SECRET
        return {
            f"{proj}/{sess}.jsonl": [
                user(f"{p} {path}", ts=day(1)),
                rec("m1", cr=10, out=1, ts=day(1), blocks=[bash(f"echo {a} {path}")]),
            ],
            f"{proj}/{sess}/subagents/agent-1.jsonl": [rec("s1", cr=3, out=1, ts=day(1))],
        }

    def test_json_holds_aggregates_only(self):
        with Projects(self.tree()) as root:
            out = json.dumps(report(root))
            text = tr.render_sessions(report(root))
        for secret in self.SECRET + (root, "agent-1", "projects"):
            self.assertNotIn(secret, out)
            self.assertNotIn(secret, text)
        self.assertEqual(
            set(json.loads(out)),
            {"mode", "counting", "report_schema", "window", "files", "duplicate_messages_dropped", "turns", "total",
             "compactions", "categories", "main_sessions", "usage", "findings", "unavailable"},
        )

    def test_cli_json_reads_the_projects_dir_and_never_writes_the_ledger(self):
        ledger = os.path.join(tempfile.mkdtemp(), "runs.jsonl")
        self.addCleanup(lambda: shutil.rmtree(os.path.dirname(ledger), ignore_errors=True))
        empty = tempfile.mkdtemp()  # the real ship events and gate logs are never read by a test
        self.addCleanup(lambda: shutil.rmtree(empty, ignore_errors=True))
        with Projects(self.tree()) as root:
            with contextlib.redirect_stdout(io.StringIO()) as buf:
                code = tr.main(["--sessions", "--days", "36500", "--projects-dir", root, "--ledger", ledger, "--json",
                                "--events-dir", empty, "--gate-log-dir", empty])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(buf.getvalue())["window"]["days"], 36500)
        self.assertEqual(os.listdir(os.path.dirname(ledger)), [])  # no ledger, no baseline, nothing
        self.assertEqual(os.listdir(empty), [])

    def test_text_output_ends_with_the_notes(self):
        with Projects(self.tree()) as root:
            text = tr.render_sessions(report(root))
        tail = text.split("Notes:")[1]
        for phrase in ("not new tokens", "Cache reads dominate", "Accounts cannot be attributed",
                       "other providers are not included", "heuristics"):
            self.assertIn(phrase, tail)
        self.assertIn("do not add", text)  # waits and triggers are separate views

    def test_options_are_validated(self):
        for argv in (["--sessions", "--days", "0"], ["--sessions", "--days", "-3"], ["--sessions", "--days", "x"],
                     ["--days", "5"], ["--sessions", "--record"], ["--sessions", "some-dir"]):
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as ctx:
                    tr.main(argv)
                self.assertEqual(ctx.exception.code, 2)
        self.assertIsNone(tr.build_parser().parse_args(["--sessions"]).days)
        for config, root in (("", tr.PROJECTS), ("/cfg", "/cfg/projects")):
            with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": config}):
                self.assertEqual(tr.build_parser().parse_args(["--sessions"]).projects_dir, root)


if __name__ == "__main__":
    unittest.main()
