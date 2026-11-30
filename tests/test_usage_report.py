"""Tests for the usage analysis behind `rein token-report --sessions`.

Synthetic transcripts, sidecars, event files and gate logs in temp dirs; the real
~/.claude is never read. The numbers are the point: every count is asserted on
hand-built data, on both sides of every threshold.
"""

from __future__ import annotations

import ast
import contextlib
import datetime
import io
import json
import os
import re
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "plugins", "rein", "lib"))

import token_report as tr  # noqa: E402
import usage_report as ur  # noqa: E402

LIB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "plugins", "rein", "lib")
NOW = datetime.datetime(2026, 7, 31, 12, 0, 0, tzinfo=datetime.timezone.utc)
BIG = 250_000


def at(sec=0, days=1, base=NOW):
    return (base - datetime.timedelta(days=days) + datetime.timedelta(seconds=sec)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def a(mid, blocks=None, sec=0, cr=1000, model="claude-opus-5-5", uuid=None, base=NOW, **extra):
    r = {"type": "assistant", "timestamp": at(sec, base=base), "message": {
        "id": mid, "model": model, "content": blocks or [{"type": "text", "text": "x"}],
        "usage": {"cache_read_input_tokens": cr, "cache_creation_input_tokens": 0, "input_tokens": 0, "output_tokens": 0}}}
    if uuid:
        r["uuid"] = uuid
    r.update(extra)
    return json.dumps(r)


def tu(tid, name, **inp):
    return {"type": "tool_use", "id": tid, "name": name, "input": inp}


def result(tid, sec, err=False, base=NOW):
    return json.dumps({"type": "user", "timestamp": at(sec, base=base), "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": tid, "content": "ok", "is_error": err}]}})


def human(text, sec=0, base=NOW):
    return json.dumps({"type": "user", "timestamp": at(sec, base=base), "message": {"role": "user", "content": text}})


def boundary(sec, uuid, base=NOW):
    return json.dumps({"type": "system", "subtype": "compact_boundary", "timestamp": at(sec, base=base), "uuid": uuid})


def slurp(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def spit(path, text):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


class Tree:
    """A fake projects tree; `files` maps a relative path to lines (or to raw text)."""

    def __init__(self, files, mtime=NOW.timestamp()):
        self.files, self.mtime = files, mtime

    def __enter__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "projects")
        for rel, body in self.files.items():
            path = os.path.join(self.root, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(body if isinstance(body, str) else "\n".join(body) + "\n")
            if self.mtime:
                os.utime(path, (self.mtime, self.mtime))
        return self.root

    def __exit__(self, *exc):
        self.tmp.cleanup()


def rep(root, **kw):
    return tr.sessions_report(30, root, NOW, **kw)


def main_file(*lines):
    return {"-p/s1.jsonl": list(lines)}


def usage_of(files, **kw):
    with Tree(files) as root:
        return rep(root, **kw)["usage"]


def sub(name, lines, meta=None, parent="-p/s1"):
    out = {f"{parent}/subagents/{name}.jsonl": lines}
    if meta is not None:
        out[f"{parent}/subagents/{name}.meta.json"] = meta if isinstance(meta, str) else json.dumps(meta)
    return out


class TestSidecars(unittest.TestCase):
    def models(self, **launch):
        files = {"-p/s1.jsonl": [a("m0")]}
        for i, (meta, model) in enumerate(launch.values()):
            files.update(sub(f"agent-{i}", [a(f"s{i}", model=model, cr=100 * (i + 1))], meta))
        return usage_of(files)["subagent_models"]

    def test_named_not_named_unknown_and_tokens(self):
        sm = self.models(
            named=({"model": "opus"}, "claude-opus-5-5"),
            inherit=({"model": "inherit"}, "claude-opus-5-5"),
            flagged=({"model": "claude-opus-5-5", "modelNotNamed": True, "launchedWithDefaults": True}, "claude-opus-5-5"),
            resolved_only=({"model": "claude-opus-5-5"}, "claude-opus-5-5"),
            missing=(None, "claude-opus-5-5"),
            corrupt=("{not json", "claude-opus-5-5"),
            not_a_dict=("[1, 2]", "claude-opus-5-5"),
            neither=({"agentType": "x"}, "claude-opus-5-5"),
        )
        row = sm["by_model"]["opus-5-5"]
        self.assertEqual(sm["launches"], 8)
        self.assertEqual(row["named"], {"launches": 1, "tokens": 100})
        self.assertEqual(row["not_named"], {"launches": 2, "tokens": 200 + 300})
        self.assertEqual(row["unknown"]["launches"], 5)
        self.assertEqual(row["unknown"]["tokens"], 400 + 500 + 600 + 700 + 800)

    def test_requested_versus_observed_model(self):
        sm = self.models(
            alias_same=({"model": "opus"}, "claude-opus-5-5"),
            full_same=({"model": "claude-opus-5-5"}, "claude-opus-5-5"),
            dated=({"model": "claude-haiku-4-5"}, "claude-haiku-4-5-20251001"),
            differs=({"model": "sonnet"}, "claude-opus-5-5"),
            no_model=({"agentType": "x"}, "claude-opus-5-5"),
            inherit=({"model": "inherit"}, "claude-opus-5-5"),
        )
        opus, haiku = sm["by_model"]["opus-5-5"], sm["by_model"]["haiku-4-5"]
        self.assertEqual((opus["compared"], opus["mismatched"]), (3, 1))
        self.assertEqual((haiku["compared"], haiku["mismatched"]), (1, 0))

    def test_tokens_go_to_the_model_that_processed_them_and_a_launch_counts_once(self):
        opus, sonnet = "claude-opus-5-5", "claude-sonnet-5-5"
        files = {"-p/s1.jsonl": [a("m0")]}
        # more Sonnet turns, more Opus tokens
        files.update(sub("agent-1", [a("s1", model=sonnet, cr=10), a("s2", model=sonnet, cr=20), a("s3", model=opus, cr=5000)],
                         {"model": "sonnet"}))
        # a tie goes to the first model seen, on every run
        files.update(sub("agent-2", [a("t1", model=opus, cr=100), a("t2", model=sonnet, cr=7)], {"model": "inherit"}))
        # two spellings of one model are one model
        files.update(sub("agent-3", [a("u1", model="claude-haiku-4-5", cr=1),
                                     a("u2", model="claude-haiku-4-5-20251001", cr=1)], {"model": "opus"}))
        usage = usage_of(files)
        sm = usage["subagent_models"]
        rows = sm["by_model"]
        self.assertEqual((sm["launches"], sm["several_models"]), (3, 2))
        self.assertEqual(rows["sonnet-5-5"]["named"], {"launches": 1, "tokens": 30})
        self.assertEqual(rows["opus-5-5"]["named"], {"launches": 0, "tokens": 5000})
        self.assertEqual(rows["opus-5-5"]["not_named"], {"launches": 1, "tokens": 100})
        self.assertEqual(rows["sonnet-5-5"]["not_named"], {"launches": 0, "tokens": 7})
        self.assertEqual(sum(r[k]["launches"] for r in rows.values() for k in ur.LAUNCH), 3)
        # the requested model did run in the first one; it never ran in the third
        self.assertEqual((rows["sonnet-5-5"]["compared"], rows["sonnet-5-5"]["mismatched"]), (1, 0))
        self.assertEqual((rows["haiku-4-5"]["compared"], rows["haiku-4-5"]["mismatched"]), (1, 1))

    def test_an_unknown_model_is_neither_other_nor_a_mismatch(self):
        sm = self.models(gone=({"model": "opus"}, None), private=({"model": "opus"}, "acme-deployment"))
        self.assertEqual(sm["by_model"]["unknown"]["named"], {"launches": 1, "tokens": 100})
        self.assertEqual(sm["by_model"]["unknown"]["compared"], 0)
        self.assertEqual((sm["by_model"]["other"]["compared"], sm["by_model"]["other"]["mismatched"]), (1, 1))
        self.assertEqual(sm["several_models"], 0)

    def test_an_unknown_turn_does_not_make_a_second_model(self):
        files = {**main_file(a("m0")), **sub("agent-1", [a("s1", model=None, cr=1), a("s2", model=None, cr=1),
                                                          a("s3", cr=9)], {"model": "opus"})}
        sm = usage_of(files)["subagent_models"]
        self.assertEqual(sm["several_models"], 0)
        self.assertEqual(sm["by_model"]["opus-5-5"], {"named": {"launches": 1, "tokens": 9}, "not_named": {"launches": 0, "tokens": 0},
                                                       "unknown": {"launches": 0, "tokens": 0}, "compared": 1, "mismatched": 0})
        self.assertEqual(sm["by_model"]["unknown"]["named"], {"launches": 0, "tokens": 2})

    def test_same_model_matches_quota(self):
        import quota
        for x, y in (("opus", "claude-opus-5-5"), ("claude-opus-5-5", "opus"), ("sonnet", "claude-opus-5-5"),
                     ("OPUS", "claude-opus-5-5"), ("claude-opus-5-5", "claude-opus-5-5")):
            self.assertEqual(ur.same_model(x, y), quota._same_model("claude", x, y), (x, y))

    def test_only_two_keys_are_read(self):
        with Tree({"-p/s1/subagents/agent-1.jsonl": [a("s1")], "-p/s1/subagents/agent-1.meta.json": json.dumps(
                {"model": "opus", "agentType": "SECRET", "description": "SECRET", "worktreePath": "/SECRET"})}) as root:
            got = ur.read_sidecar(os.path.join(root, "-p/s1/subagents/agent-1.jsonl"))
        self.assertEqual(got, {"named": "named", "requested": "opus"})


class TestCopiesCountToolDerivedFiguresOnce(unittest.TestCase):
    def files(self):
        shared = [
            a("m1", [tu("r1", "Read", file_path="/x.py"), tu("v1", "Bash", command="pytest -q")], sec=1, uuid="u1"),
            result("v1", 31),
            a("m2", [tu("r2", "Read", file_path="/x.py"), tu("a1", "Agent", prompt="p"),
                     tu("k1", "Skill", skill="rein:rein-discover")], sec=40, uuid="u2"),
            a("m3", sec=50, uuid="u3", isApiErrorMessage=True, error="rate_limit", model="<synthetic>"),
            boundary(60, "c1"),
            json.dumps({"type": "user", "timestamp": at(61), "uuid": "cmd1", "message": {"content":
                        "<command-name>/rein:rein-plan</command-name>"}}),
        ]
        return {
            "-p/a.jsonl": shared,
            # a resumed copy: the same records again, then one new verification
            "-p/b.jsonl": shared + [a("m4", [tu("v2", "Bash", command="pytest -q")], sec=100), result("v2", 105)],
        }

    def test_each_count_belongs_to_the_owner_only(self):
        u = usage_of(self.files())
        self.assertEqual(u["repeated_investigation"]["reads"], 2)
        self.assertEqual(u["repeated_investigation"]["rereads"], 1)
        self.assertEqual(u["verifications"]["count"], 2)  # v1 once, v2 once; not 3
        self.assertEqual(u["verifications"]["timed"], 2)
        self.assertEqual(u["skills"], {"evidence": "observed", "rein-discover": 1, "rein-plan": 1})
        self.assertEqual(u["api_errors"]["total"], 1)
        self.assertEqual(sum(r["sessions"] for k, r in u["modality"].items() if k != "evidence"), 2)
        self.assertEqual(u["modality"]["native+delegation"]["sessions"], 1)  # the Agent call is the owner's

    def test_a_repeat_across_the_copy_boundary_is_not_invented(self):
        # b's own part has no earlier read in b: nothing is carried over from a's copy.
        u = usage_of(self.files())
        self.assertEqual(u["verifications"]["repeated"], 0)

    def test_compactions_and_messages_keep_their_existing_semantics(self):
        with Tree(self.files()) as root:
            r = rep(root)
        self.assertEqual(r["compactions"], 1)
        self.assertEqual(r["duplicate_messages_dropped"], 2)


class TestModality(unittest.TestCase):
    def kinds(self, files):
        mod = usage_of(files)["modality"]
        return {k: v["sessions"] for k, v in mod.items() if k != "evidence" and v["sessions"]}

    def test_each_modality(self):
        worker = human("Dispatch ID x\n" + tr._WORKER_MARK, 0)
        auditor = human("Dispatch ID x\n" + tr._AUDIT_MARK, 0)
        files = {
            "-p/w.jsonl": [worker, a("w1", sec=1)],
            "-p/au.jsonl": [auditor, a("a1", sec=1)],
            "-p/o.jsonl": [human("go"), a("o1", [tu("t", "Bash", command="python3 plugins/rein/bin/rein ship plan.md")], sec=1)],
            "-p/q.jsonl": [human("go"), a("q1", [tu("t", "Bash", command="rein quick start")], sec=1)],
            "-p/d.jsonl": [human("go"), a("d1", [tu("t", "Task", prompt="p")], sec=1)],
            "-p/n.jsonl": [human("go"), a("n1", [tu("t", "Bash", command="ls")], sec=1)],
        }
        self.assertEqual(self.kinds(files), {"ship-worker": 1, "ship-auditor": 1, "orchestrator": 2,
                                             "native+delegation": 1, "native": 1})

    def test_orchestrator_wins_over_delegation_and_counts_tokens(self):
        files = {"-p/o.jsonl": [human("go"),
                                a("o1", [tu("t1", "Agent", prompt="p")], sec=1, cr=100),
                                a("o2", [tu("t2", "Bash", command="rein ship x")], sec=2, cr=200, model="claude-sonnet-5-5")]}
        row = usage_of(files)["modality"]["orchestrator"]
        self.assertEqual((row["sessions"], row["turns"], row["total"], row["opus_tokens"]), (1, 2, 300, 100))

    def test_subagent_files_have_no_modality(self):
        files = {**main_file(human("go"), a("m1")), **sub("agent-1", [a("s1", [tu("t", "Agent", prompt="p")])])}
        self.assertEqual(self.kinds(files), {"native": 1})


class TestRereads(unittest.TestCase):
    def count(self, *steps):
        """steps: tool blocks, or a 'compact' marker, each in its own message."""
        lines = []
        for i, step in enumerate(steps):
            if step == "compact":
                lines.append(boundary(i * 2 + 1, f"c{i}"))
            else:
                lines.append(a(f"m{i}", [step], sec=i * 2 + 1))
        ri = usage_of(main_file(*lines))["repeated_investigation"]
        return ri["reads"], ri["rereads"]

    def read(self, i, path="/x.py", **kw):
        return tu(f"t{i}", "Read", file_path=path, **kw)

    def test_same_range_again_is_a_reread(self):
        self.assertEqual(self.count(self.read(0), self.read(1)), (2, 1))
        self.assertEqual(self.count(self.read(0), self.read(1), self.read(2)), (3, 2))

    def test_other_range_or_path_is_not(self):
        self.assertEqual(self.count(self.read(0), self.read(1, offset=10)), (2, 0))
        self.assertEqual(self.count(self.read(0), self.read(1, "/y.py")), (2, 0))
        self.assertEqual(self.count(self.read(0, limit=5), self.read(1, limit=5)), (2, 1))

    def test_an_edit_of_that_path_in_between_resets_it(self):
        for edit in (tu("e", "Edit", file_path="/x.py"), tu("e", "Write", file_path="/x.py"),
                     tu("e", "MultiEdit", file_path="/x.py")):
            self.assertEqual(self.count(self.read(0), edit, self.read(1)), (2, 0), edit["name"])
        self.assertEqual(self.count(self.read(0, "/n.ipynb"), tu("e", "NotebookEdit", notebook_path="/n.ipynb"),
                                    self.read(1, "/n.ipynb")), (2, 0))

    def test_an_edit_of_another_path_does_not(self):
        self.assertEqual(self.count(self.read(0), tu("e", "Edit", file_path="/y.py"), self.read(1)), (2, 1))

    def test_a_compaction_in_between_resets_everything(self):
        self.assertEqual(self.count(self.read(0), "compact", self.read(1)), (2, 0))

    def test_files_are_independent_and_unreadable_blocks_ignored(self):
        files = {"-p/a.jsonl": [a("m1", [self.read(0)], sec=1)], "-p/b.jsonl": [a("m2", [self.read(1)], sec=2)]}
        self.assertEqual(usage_of(files)["repeated_investigation"]["rereads"], 0)
        self.assertEqual(self.count({"type": "tool_use", "id": "t", "name": "Read", "input": {"file_path": 3}}), (0, 0))

    def test_the_same_block_repeated_in_a_record_is_one_call(self):
        line = a("m1", [self.read(0)], sec=1)
        self.assertEqual(usage_of(main_file(line, line, line))["repeated_investigation"]["reads"], 1)


class TestVerifications(unittest.TestCase):
    POSITIVE = ("pytest -q", "python3 -m unittest discover -s tests -q", "cd app && npm test", "pnpm run lint",
                "yarn build", "npx vitest run", "tsc --noEmit", "ruff check .", "mypy src", "go test ./...",
                "cargo clippy", "cargo test", "ng test --watch=false", "make test", "python3 plugins/rein/bin/rein gate",
                "FOO=1 pytest", "uv run pytest", "npm run typecheck | tail -5", "jest", "cargo build --release",
                ".venv/bin/pytest", "rein gate --tier task", "eslint src", "npm run build", "go vet ./...")
    NEGATIVE = ("git commit -m 'run pytest'", "echo pytest", "ls", "grep -r pytest .", "cat package.json",
                "npm install", "python3 script.py", "rein ship plan.md", "git status && git diff")

    def test_command_patterns(self):
        for cmd in self.POSITIVE:
            self.assertTrue(ur.is_verification(cmd), cmd)
        for cmd in self.NEGATIVE:
            self.assertFalse(ur.is_verification(cmd), cmd)

    MISE = ("mise run test", "mise run test:unit", "mise run test:affected", "mise run test:one -- tests/example.py",
            "mise run test:architecture", "mise run test:contract", "mise run test:integration", "mise run test:e2e",
            "mise run lint", "mise run typecheck", "mise run verify", "mise run ci", "mise run smoke",
            "mise run nightly", "mise run e2e", "mise run lint:gate", "mise run build", "mise r check", "mise test",
            "mise run test:affected -- origin/develop", "mise exec -- pytest tests/", "mise exec -- pnpm test",
            "mise x node@22 python@3.12 -- npm test", "mise exec -- uv run pytest -q", "~/.local/bin/mise run test",
            "cd app && mise run test 2>&1 | tail -20", "CI=1 mise run verify > /tmp/out.log", "time mise run ci",
            "timeout 600 mise run test", "mise -C app run --force test", "mise run -j 4 test", "git status; mise run lint",
            "(mise run test)", "env CI=1 mise run test", "mise run test; echo $?", "mise run verify)")
    NOT_MISE = ("mise run dev", "mise run seed", "mise run deploy", "mise run", "mise install", "mise trust", "mise ls",
                "mise tasks", "mise run test:watch", "mise run test:db:seed", "mise run ci:deploy", "mise run build:publish",
                "mise run lint:fix", "mise run gen:contract", "mise run testing-notes", "mise run ci-deploy",
                "mise run contract", "mise run dev -- test", "mise run deploy -- verify", "mise run --dry-run test",
                "mise run --help test", "mise exec -- python script.py", "mise exec -- node server.js test",
                "echo mise run test", "git commit -m 'mise run test'", "grep 'mise run test' README.md",
                "mise run verify`", 'mise run verify", "x"', "mise run test:unit`", "mise run lint,", "mise use pytest", "mise which pytest", "mise tasks info test")

    def test_mise_tasks_that_check_and_tasks_that_do_not(self):
        for cmd in self.MISE:
            self.assertTrue(ur.is_verification(cmd), cmd)
        for cmd in self.NOT_MISE:
            self.assertFalse(ur.is_verification(cmd), cmd)

    def test_mise_repeats_need_the_same_task_and_arguments_and_no_generated_change(self):
        def repeats(first, *rest):
            v = self.figures(*(a("m%d" % i, [tu("t%d" % i, "Bash", command=c)], sec=i)
                               for i, c in enumerate((first, *rest))))
            return v["repeated"], v["repeated_max"]
        self.assertEqual(repeats("mise run test", "cd x && mise run test 2>&1 | tail"), (1, 1))
        self.assertEqual(repeats("mise run test:one -- a.py", "mise run test:one -- b.py"), (0, 0))
        # equivalent perhaps, but nothing shows they checked the same thing
        self.assertEqual(repeats("mise run test", "mise exec -- pytest"), (0, 0))
        for writes in ("mise run gen:api", "mise run lint:fix", "mise run format", "mise run seed"):
            self.assertEqual(repeats("mise run test", writes, "mise run test"), (0, 1), writes)

    def figures(self, *lines):
        return usage_of(main_file(*lines))["verifications"]

    def test_elapsed_failure_and_background(self):
        v = self.figures(
            a("m1", [tu("t1", "Bash", command="pytest")], sec=10), result("t1", 100),
            a("m2", [tu("t2", "Bash", command="ruff check .")], sec=200), result("t2", 320, err=True),
            a("m3", [tu("t3", "Bash", command="pytest", run_in_background=True)], sec=400),
            a("m4", [tu("t4", "Bash", command="make test")], sec=500),  # no result record
        )
        self.assertEqual(v["count"], 3)  # the background run is excluded
        self.assertEqual(v["timed"], 2)
        self.assertEqual(v["minutes"], 3.5)  # (90 + 120) s
        self.assertEqual(v["median_seconds"], 105)
        self.assertEqual((v["with_result"], v["failed"]), (2, 1))

    def test_nothing_timed_is_none_not_zero(self):
        v = self.figures(a("m1", [tu("t1", "Bash", command="pytest")], sec=10))
        self.assertEqual((v["count"], v["timed"]), (1, 0))
        self.assertIsNone(v["minutes"])
        self.assertIsNone(v["median_seconds"])
        self.assertIsNone(v["failed"])
        none = self.figures(a("m1"))
        self.assertEqual(none["count"], 0)
        self.assertIsNone(none["minutes"])

    def test_repeats_are_a_range_and_ignore_what_surrounds_the_check(self):
        def repeats(*middle, again="pytest -q"):
            v = self.figures(a("m1", [tu("t1", "Bash", command="cd /x && pytest -q 2>&1 | tail -30")], sec=1), *middle,
                          a("m9", [tu("t9", "Bash", command=again)], sec=50))
            return v["repeated"], v["repeated_max"]

        def bash(command):
            return a("m5", [tu("t5", "Bash", command=command)], sec=20)
        self.assertEqual(repeats(), (1, 1), "another tail, the same check")
        for harmless in ("git status", "ls > /dev/null", "git diff 2>&1 | head"):
            self.assertEqual(repeats(bash(harmless)), (1, 1), harmless)
        for writes in ("sed -i '' s/a/b/ x.py", "echo x > y.py", "cat <<E > y", "git checkout z", "ruff check --fix"):
            self.assertEqual(repeats(bash(writes)), (0, 1), writes)
        self.assertEqual(repeats(again="echo x > y.py && pytest -q"), (0, 1))
        self.assertEqual(repeats(a("m5", [tu("t5", "Edit", file_path="/x/y.py")], sec=20)), (0, 0))
        self.assertEqual(repeats(again="pytest -x"), (0, 0))

    def test_the_same_command_again_is_repeated_unless_something_was_edited(self):
        def run(*middle):
            return self.figures(a("m1", [tu("t1", "Bash", command="pytest -q")], sec=1),
                                *middle, a("m9", [tu("t9", "Bash", command="pytest -q")], sec=50))["repeated"]
        self.assertEqual(run(), 1)
        self.assertEqual(run(a("m2", [tu("e", "Edit", file_path="/x.py")], sec=10)), 0)
        self.assertEqual(run(a("m2", [tu("t2", "Bash", command="ruff check")], sec=10)), 1)
        self.assertEqual(self.figures(a("m1", [tu("t1", "Bash", command="pytest -q")]),
                                      a("m2", [tu("t2", "Bash", command="pytest -x")], sec=5))["repeated"], 0)

    def test_results_are_matched_in_subagents_too(self):
        files = sub("agent-1", [a("s1", [tu("t1", "Bash", command="pytest")], sec=10), result("t1", 40)])
        v = usage_of({**main_file(a("m1")), **files})["verifications"]
        self.assertEqual((v["count"], v["timed"], v["minutes"]), (1, 1, 0.5))


class TestLongContextAndSmallSubagents(unittest.TestCase):
    def test_long_context_share_and_files_over_the_line(self):
        files = {**main_file(a("m1", cr=BIG, sec=1), a("m2", cr=1000, sec=2)),
                 **sub("agent-1", [a("s1", cr=ur.LONG_CTX, sec=1)]), **sub("agent-2", [a("s2", cr=ur.LONG_CTX - 1, sec=1)])}
        with Tree(files) as root:
            r = rep(root)
        lc = r["usage"]["long_context"]
        self.assertEqual((lc["turns"], lc["tokens"], lc["threshold"]), (2, BIG + ur.LONG_CTX, ur.LONG_CTX))
        total = BIG + 1000 + ur.LONG_CTX + ur.LONG_CTX - 1
        self.assertEqual(lc["share_pct"], round(100 * (BIG + ur.LONG_CTX) / total, 1))
        self.assertEqual(r["categories"]["interactive"]["files_peak_ge_200k"], 1)
        self.assertEqual(r["categories"]["subagent"]["files_peak_ge_200k"], 1)

    def test_no_tokens_means_no_share(self):
        self.assertIsNone(usage_of({})["long_context"]["share_pct"])

    def test_small_subagents(self):
        files = {**main_file(a("m1")),
                 **sub("agent-1", [a(f"s{i}", cr=10, sec=i) for i in range(3)]),
                 **sub("agent-2", [a(f"t{i}", cr=10, sec=i) for i in range(4)])}
        sm = usage_of(files)["small_subagents"]
        self.assertEqual((sm["count"], sm["tokens"], sm["of_subagents"], sm["max_turns"]), (1, 30, 2, 3))


class TestApiErrors(unittest.TestCase):
    def err(self, mid, error, uuid=None, sec=0, flag=True):
        return a(mid, model="<synthetic>", uuid=uuid, sec=sec, isApiErrorMessage=flag, error=error)

    def test_allowlist_dedupe_window_and_flag(self):
        lines = [self.err("e1", "rate_limit", "u1"), self.err("e1", "rate_limit", "u1"),
                 self.err("e2", "SECRET error text", "u2"), self.err("e3", "server_error", "u3"),
                 self.err("e4", None, "u4"), self.err("e5", "rate_limit", "u5", flag="yes"),
                 json.dumps({"type": "assistant", "timestamp": at(0, days=40), "isApiErrorMessage": True,
                             "error": "rate_limit", "uuid": "old", "message": {"model": "<synthetic>", "usage": {"input_tokens": 1}}})]
        with Tree(main_file(*lines)) as root:
            r = rep(root)
        e = r["usage"]["api_errors"]
        self.assertEqual(e["total"], 4)
        self.assertEqual({k: v for k, v in e["by_error"].items() if v}, {"rate_limit": 1, "other": 2, "server_error": 1})
        self.assertNotIn("SECRET", json.dumps(r))
        self.assertEqual(r["turns"], 0)  # error records are not turns

    def test_the_same_uuid_in_two_files_counts_once(self):
        files = {"-p/a.jsonl": [self.err("e1", "overloaded", "u1")], "-p/b.jsonl": [self.err("e1", "overloaded", "u1")]}
        self.assertEqual(usage_of(files)["api_errors"]["by_error"]["overloaded"], 1)


class TestSkills(unittest.TestCase):
    def test_skill_calls_and_commands_are_counted_separately(self):
        cmd = json.dumps({"type": "user", "timestamp": at(5), "uuid": "c1", "message": {"content":
                          "<command-name>/rein:rein-discover</command-name>"}})
        files = main_file(human("go"), a("m1", [tu("k1", "Skill", skill="rein-plan"), tu("k2", "Skill", skill="other")], sec=1),
                          a("m2", [tu("k3", "Skill", skill="rein:rein-plan")], sec=2), cmd, cmd)
        s = usage_of(files)["skills"]
        self.assertEqual((s["rein-discover"], s["rein-plan"]), (1, 2))

    def test_discover_after_a_long_first_prompt(self):
        def sessions(first, extra=()):
            lines = [first, a("m1", [tu("k", "Skill", skill="rein-discover")], sec=1), *extra]
            return usage_of(main_file(*lines))["repeated_investigation"]["discover_after_long_prompt_sessions"]
        self.assertEqual(sessions(human("x" * ur.LONG_PROMPT)), 1)
        self.assertEqual(sessions(human("x" * (ur.LONG_PROMPT - 1))), 0)
        self.assertEqual(sessions(human("<task-notification>" + "x" * ur.LONG_PROMPT + "</task-notification>")), 0)
        self.assertEqual(sessions(human("short"), [human("y" * 5000, 3)]), 0)  # only the FIRST message counts
        no_discover = usage_of(main_file(human("x" * 5000), a("m1", sec=1)))["repeated_investigation"]
        self.assertEqual(no_discover["discover_after_long_prompt_sessions"], 0)


class EventsDir:
    def __init__(self, runs: dict):
        self.runs = runs

    def __enter__(self):
        self.tmp = tempfile.TemporaryDirectory()
        for name, lines in self.runs.items():
            with open(os.path.join(self.tmp.name, name + ".jsonl"), "w", encoding="utf-8") as fh:
                fh.write("\n".join(x if isinstance(x, str) else json.dumps(x) for x in lines) + "\n")
        return self.tmp.name

    def __exit__(self, *exc):
        self.tmp.cleanup()


def ev(event, run="r1", back=3600, **kw):
    return {"v": 1, "at": NOW.timestamp() - back, "run": run, "event": event, **kw}


def ship(runs, **kw):
    with EventsDir(runs) as d:
        return ur.ship_events(d, NOW - datetime.timedelta(days=30), NOW)


class TestShipEvents(unittest.TestCase):
    def test_a_run_with_resumes_is_counted_once(self):
        s = ship({"r1": [
            ev("start", tasks=1, repos=1, edges=0, parallel=1, resumed=False, rein="1"),
            ev("launch", role="implement", task="h", requested="claude/opus", reported="claude/opus",
               identity="reported", escalated=False, attempt=1),
            ev("start", back=1800, tasks=1, repos=1, edges=0, parallel=1, resumed=True, rein="1"),
            ev("finish", back=900, done=1, tasks=1, audit="x", delivery="integrated", quota={}),
            ev("finish", back=60, done=1, tasks=1, audit="x", delivery="published", quota={}),
        ], "r2": [ev("start", run="r2", tasks=6, repos=2, edges=3, parallel=3, resumed=False, rein="1"),
                  ev("delivery", run="r2", state="queued")]})
        self.assertEqual((s["runs"], s["resumed_runs"]), (2, 1))
        self.assertEqual(s["size"], {"known": 2, "small": 1, "sequential": 1, "small_or_sequential": 1})
        self.assertEqual(s["delivery"]["published"], 1)  # the furthest state, once per run
        self.assertEqual(s["delivery"]["queued"], 1)
        self.assertEqual(s["delivery"]["integrated"], 0)
        self.assertEqual(s["launches"]["implement"], 1)

    def test_a_plan_whose_parallelism_is_not_known_is_never_called_sequential(self):
        def size(**start):
            return ship({"r1": [ev("start", **start)]})["size"]
        self.assertEqual(size(tasks=5, parallel=1), {"known": 1, "small": 0, "sequential": 1, "small_or_sequential": 1})
        self.assertEqual(size(tasks=5, parallel=2), {"known": 1, "small": 0, "sequential": 0, "small_or_sequential": 0})
        # 2.3.0 wrote `width`, counted by dependency level: its 1 could be a parallel plan
        self.assertEqual(size(tasks=5, width=1), {"known": 0, "small": 0, "sequential": 0, "small_or_sequential": 0})
        # nor is a small one kept: dropping only the large ones would leave just the runs that fit the finding
        self.assertEqual(size(tasks=2, width=1), {"known": 0, "small": 0, "sequential": 0, "small_or_sequential": 0})

    def test_runs_of_unknown_parallelism_never_skew_the_finding(self):
        def found(*starts):
            s = ship({"r%d" % i: [ev("start", run="r%d" % i, **st)] for i, st in enumerate(starts)})
            return {f["id"] for f in ur._ship_findings(s)}
        name = "ship-runs-small-or-sequential"
        old_large, old_small = dict(tasks=6, width=3), dict(tasks=1, width=1)
        self.assertEqual(found(*[old_large] * 9, old_small), {"insufficient-data-ship"})
        self.assertEqual(found(*[old_large] * 5, *[old_small] * 5), {"insufficient-data-ship"})
        self.assertEqual(found(*[old_large] * 9, dict(tasks=6, parallel=1)), {"insufficient-data-ship"})
        self.assertIn(name, found(*[dict(tasks=6, parallel=1)] * ur.MIN_RUNS))
        self.assertNotIn(name, found(*[dict(tasks=6, parallel=2)] * ur.MIN_RUNS))

    def test_bad_lines_unknown_events_and_out_of_window_events(self):
        s = ship({"r1": [
            "not json", "[1]", json.dumps({"v": 2, "at": NOW.timestamp() - 5, "event": "start"}),
            json.dumps({"v": 1, "event": "start"}), "",
            ev("SECRET_EVENT", detail="SECRET"),
            ev("check", scope="task", task="h", outcome="red", kinds=["code"], next="worker", seconds=3.0, back=40 * 86400),
            ev("check", scope="task", task="h", outcome="red", kinds=["code"], next="rerun", seconds=2.0),
            ev("check", at=NOW.timestamp() + 86400),  # in the future
        ]})
        self.assertEqual(s["ignored_lines"], 4)
        self.assertEqual(s["checks"]["total"], 1)
        self.assertEqual(s["checks"]["next"]["rerun"], 1)
        self.assertEqual(s["checks"]["next"]["worker"], 0)
        self.assertNotIn("SECRET", json.dumps(s))

    def test_workers_relaunched_without_code_evidence(self):
        s = ship({"r1": [
            ev("launch", role="implement", task="h", requested="a/m", reported="a/m", identity="reported", escalated=False, attempt=1),
            ev("launch", role="implement", task="h", requested="a/m", reported="a/m", identity="reported", escalated=True, attempt=2),
            ev("launch", role="audit", task="h", requested="a/m", reported="", identity="refused", escalated=False, attempt=1),
            ev("check", scope="task", task="h", outcome="red", kinds=["infra"], next="worker", seconds=None),
            ev("check", scope="task", task="h", outcome="red", kinds=["code", "infra"], next="worker", seconds=5),
            ev("check", scope="task", task="h", outcome="red", kinds=[], next="worker", seconds=7),
            ev("check", scope="repo", task="h", outcome="green", kinds=["unreadable"], next="none", seconds=1),
            ev("worker_failed", task="h", next="worker"),
        ]})
        w = s["workers_relaunched_without_code"]
        self.assertEqual((w["after_check"], w["worker_failed"]), (1, 1), "no kinds says nothing either way")
        self.assertEqual(w["per_implement_launch"], 1.0)
        self.assertEqual(w["kinds_seen"], ["infra"])
        self.assertEqual((s["launches"]["escalated"], s["launches"]["retries"]), (1, 1))
        self.assertEqual(s["launches"]["identity"]["refused"], 1)
        self.assertEqual((s["checks"]["kinds"]["infra"], s["checks"]["kinds"]["unreadable"]), (2, 1))
        self.assertEqual((s["checks"]["timed"], s["checks"]["seconds_total"]), (3, 13))

    def test_questions_answers_and_audits_use_allowlists(self):
        s = ship({"r1": [
            ev("question", kind="task_gate"), ev("question", kind="task_gate"), ev("question", kind="SECRET_KIND"),
            ev("answer", kind="task_gate", waited=120), ev("answer", kind="x", waited=None),
            ev("audit", round=1, verdict="APPROVED", blocking=0, basis="risky:preferred"),
            ev("audit", round=2, verdict="SECRET_VERDICT", blocking=2, basis="SECRET_BASIS"),
            ev("delivery", state="SECRET_STATE"),
        ]})
        self.assertEqual({k: v for k, v in s["questions"].items() if v}, {"task_gate": 2, "other": 1})
        self.assertEqual(s["answers"], {"count": 2, "timed": 1, "wait_minutes": 2.0})
        self.assertEqual({k: v for k, v in s["audits"]["verdict"].items() if v}, {"APPROVED": 1, "other": 1})
        self.assertEqual({k: v for k, v in s["audits"]["basis"].items() if v}, {"risky:preferred": 1, "other": 1})
        self.assertEqual(sum(s["delivery"].values()), 0)
        self.assertNotIn("SECRET", json.dumps(s))

    def test_missing_folder_is_unavailable_not_zero(self):
        self.assertIsNone(ur.ship_events(None, NOW, NOW))
        self.assertIsNone(ur.ship_events("/nonexistent/events", NOW - datetime.timedelta(days=1), NOW))
        with Tree({}) as root:
            r = rep(root)
        self.assertEqual(r["usage"]["ship"], {"evidence": "unavailable"})
        self.assertEqual(r["usage"]["gate"], {"evidence": "unavailable"})
        self.assertTrue(any("Ship events" in x for x in r["unavailable"]))
        self.assertTrue(any("gate logs" in x for x in r["unavailable"]))

    def test_an_empty_folder_is_a_real_zero(self):
        with EventsDir({}) as d, Tree({}) as root:
            r = rep(root, events_dir=d)
        self.assertEqual(r["usage"]["ship"]["runs"], 0)
        self.assertIsNone(r["usage"]["ship"]["workers_relaunched_without_code"]["per_implement_launch"])
        self.assertFalse(any("Ship events" in x for x in r["unavailable"]))

    def test_old_files_are_skipped_by_mtime(self):
        with EventsDir({"r1": [ev("start", tasks=1, width=1)]}) as d:
            os.utime(os.path.join(d, "r1.jsonl"), (1, 1))
            self.assertEqual(ur.ship_events(d, NOW - datetime.timedelta(days=30), NOW)["runs"], 0)


class TestGateLogs(unittest.TestCase):
    def logs(self, entries, mtime=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = os.path.join(tmp.name, "x-1.jsonl")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(json.dumps(e) if not isinstance(e, str) else e for e in entries) + "\n")
        if mtime:
            os.utime(path, (mtime, mtime))
        return ur.gate_logs(tmp.name, NOW - datetime.timedelta(days=30), NOW)

    def test_per_slot_totals(self):
        t = NOW.timestamp() - 100
        g = self.logs([
            {"at": t, "kind": "task", "exit": 1, "slots": [
                {"slot": "test", "outcome": "failed", "elapsedMs": 60000, "runMs": 30000, "queueMs": 6000, "cached": False},
                {"slot": "lint", "outcome": "ok", "elapsedMs": 1000, "cached": True},
                {"slot": "SECRET_SLOT", "outcome": "SECRET_OUTCOME", "elapsedMs": 60000, "command": "SECRET_CMD"}]},
            {"at": t, "kind": "repo", "exit": 0, "slots": [{"slot": "test", "outcome": "timeout", "elapsedMs": 120000},
                                                            {"slot": "typecheck", "outcome": "not_invocable"}]},
            {"at": t - 40 * 86400, "slots": [{"slot": "test", "outcome": "failed"}]},  # outside the window
            "garbage",
        ])
        self.assertEqual((g["gates"], g["gates_exit_nonzero"]), (2, 1))
        test = g["slots"]["test"]
        self.assertEqual((test["runs"], test["failed"], test["timeout"], test["cached"]), (2, 1, 1, 0))
        self.assertEqual((test["run_minutes"], test["queue_minutes"]), (2.5, 0.1))
        self.assertEqual(g["slots"]["lint"]["cached"], 1)
        self.assertEqual(g["slots"]["lint"]["run_minutes"], 0.0)  # a cached slot did not run
        self.assertEqual(g["slots"]["typecheck"]["not_invocable"], 1)
        self.assertEqual(g["slots"]["custom"]["runs"], 1)
        self.assertNotIn("SECRET", json.dumps(g))
        self.assertIn("per host", g["scope"])

    def test_stale_files_are_skipped(self):
        g = self.logs([{"at": NOW.timestamp() - 5, "exit": 0, "slots": [{"slot": "test", "outcome": "ok"}]}], mtime=1)
        self.assertEqual((g["gates"], g["slots"]), (0, {}))


# ----------------------------------------------------------------- findings --


def blank(total=0):
    u = ur.Usage().as_dict()
    u["ship"], u["gate"] = {"evidence": "unavailable"}, {"evidence": "unavailable"}
    return {"total": total, "categories": {}, "usage": u}


def ids(report):
    return {f["id"] for f in ur.findings(report)}


class TestFindings(unittest.TestCase):
    def test_nothing_used_means_no_finding_at_all(self):
        self.assertEqual(ur.findings(blank()), [])

    def edge(self, build, finding, below, at_line):
        """`build(n)` makes a report from a number; `below` must not raise `finding`, `at_line` must."""
        self.assertNotIn(finding, ids(build(below)), f"{finding} below its threshold")
        self.assertIn(finding, ids(build(at_line)), f"{finding} at its threshold")

    def subs(self, launches=20, not_named=0, mismatched=0, small=0, tokens=1000):
        r = blank()
        r["usage"]["subagent_models"]["launches"] = launches
        row = {k: {"launches": 0, "tokens": 0} for k in ur.LAUNCH}
        row["not_named"] = {"launches": not_named, "tokens": tokens}
        row.update(compared=launches, mismatched=mismatched)
        r["usage"]["subagent_models"]["by_model"] = {"opus-5-5": row}
        r["usage"]["small_subagents"].update(count=small, tokens=5, of_subagents=launches)
        return r

    def test_not_named_opus_subagents_are_demonstrated(self):
        self.edge(lambda n: self.subs(not_named=n), "subagents-without-named-model-on-opus",
                  ur.NOT_NAMED_OPUS - 1, ur.NOT_NAMED_OPUS)
        f = next(f for f in ur.findings(self.subs(not_named=7)) if f["id"] == "subagents-without-named-model-on-opus")
        self.assertEqual((f["certainty"], f["origin"]), ("demonstrated", "workflow"))
        self.assertIn("7 subagents", f["evidence"])
        self.assertIn("not quota", f["measure"])
        # a model that is not opus does not count
        r = self.subs(not_named=9)
        r["usage"]["subagent_models"]["by_model"] = {"sonnet-5-5": r["usage"]["subagent_models"]["by_model"]["opus-5-5"]}
        self.assertNotIn("subagents-without-named-model-on-opus", ids(r))

    def test_model_mismatch(self):
        self.edge(lambda n: self.subs(mismatched=n), "launch-model-differs-from-observed",
                  ur.MISMATCHES - 1, ur.MISMATCHES)

    def test_tiny_subagents_need_count_and_share(self):
        self.edge(lambda n: self.subs(launches=20, small=n), "many-tiny-subagents", ur.SMALL_COUNT - 1, ur.SMALL_COUNT)
        self.assertNotIn("many-tiny-subagents", ids(self.subs(launches=200, small=ur.SMALL_COUNT)))  # 5% only
        self.assertIn("many-tiny-subagents", ids(self.subs(launches=40, small=ur.SMALL_COUNT)))  # 25%

    def test_insufficient_data_only_for_an_area_that_was_used(self):
        self.assertNotIn("insufficient-data-subagents", ids(self.subs(launches=0)))
        self.assertIn("insufficient-data-subagents", ids(self.subs(launches=ur.MIN_SUBAGENTS - 1)))
        self.assertNotIn("insufficient-data-subagents", ids(self.subs(launches=ur.MIN_SUBAGENTS)))
        f = next(f for f in ur.findings(self.subs(launches=2)) if f["id"] == "insufficient-data-subagents")
        self.assertEqual((f["certainty"], f["origin"]), ("insufficient-data", "unknown"))

    def tokens(self, share, total=ur.MIN_TOKENS, long_share=None):
        r = blank(total)
        r["categories"] = {"interactive": {"models": {
            "opus-5-5": {"total": int(total * share / 100)}, "sonnet-5-5": {"total": total - int(total * share / 100)}}}}
        if long_share is not None:
            r["usage"]["long_context"].update(share_pct=long_share, turns=3)
        return r

    def test_opus_share_and_long_context_are_correlations(self):
        self.edge(lambda s: self.tokens(s), "opus-carries-most-tokens", ur.OPUS_SHARE - 1, ur.OPUS_SHARE)
        self.edge(lambda s: self.tokens(0, long_share=s), "long-context-turns", ur.LONG_SHARE - 0.1, ur.LONG_SHARE)
        f = next(f for f in ur.findings(self.tokens(90)) if f["id"] == "opus-carries-most-tokens")
        self.assertEqual(f["certainty"], "correlation")
        self.assertIn("not quota", f["evidence"])
        self.assertNotIn("opus-carries-most-tokens", ids(self.tokens(100, total=ur.MIN_TOKENS - 1)))
        self.assertIn("insufficient-data-tokens", ids(self.tokens(100, total=ur.MIN_TOKENS - 1)))
        self.assertNotIn("insufficient-data-tokens", ids(self.tokens(0, total=0)))

    def test_rereads_and_discover_after_long_prompt(self):
        def reads(n):
            r = blank()
            r["usage"]["repeated_investigation"].update(reads=ur.MIN_READS, rereads=n)
            return r
        self.edge(reads, "repeated-file-reads", int(ur.MIN_READS * ur.REREAD_SHARE / 100) - 1,
                  int(ur.MIN_READS * ur.REREAD_SHARE / 100) + 1)
        small = blank()
        small["usage"]["repeated_investigation"].update(reads=ur.MIN_READS - 1, rereads=ur.MIN_READS - 1)
        self.assertEqual(ids(small), {"insufficient-data-reads"})

        def discover(n):
            r = blank()
            r["usage"]["repeated_investigation"]["discover_after_long_prompt_sessions"] = n
            return r
        self.edge(discover, "discover-after-long-prompt", ur.LONG_PROMPT_SESSIONS - 1, ur.LONG_PROMPT_SESSIONS)

    def test_a_range_that_says_two_things_is_insufficient_data(self):
        for low, want in ((0, "insufficient-data"), (9, "hypothesis")):
            r = blank()
            r["usage"]["verifications"].update(count=10, repeated=low, repeated_max=9, minutes=1.0, timed=10)
            [f] = [f for f in ur.findings(r) if f["id"] == "repeated-verifications"]
            self.assertEqual(f["certainty"], want)

    def test_verifications_repeats_and_time(self):
        def repeats(n):
            r = blank()
            r["usage"]["verifications"].update(count=ur.MIN_VERIFS, repeated=n, repeated_max=n, minutes=1.0, timed=ur.MIN_VERIFS)
            return r
        self.edge(repeats, "repeated-verifications", 1, int(ur.MIN_VERIFS * ur.REPEAT_SHARE / 100))

        def slow(m):
            r = blank()
            r["usage"]["verifications"].update(count=ur.MIN_VERIFS, minutes=m, timed=ur.MIN_VERIFS)
            return r
        self.edge(slow, "verification-time", ur.SLOW_MINUTES - 0.1, ur.SLOW_MINUTES)
        small = blank()
        small["usage"]["verifications"].update(count=ur.MIN_VERIFS - 1, minutes=999.0, timed=3)
        self.assertEqual(ids(small), {"insufficient-data-verification"})

    def ship(self, **o):
        r = blank()
        with EventsDir({}) as d:
            s = ur.ship_events(d, NOW - datetime.timedelta(days=1), NOW)
        r["usage"]["ship"] = s
        for path, v in o.items():
            node = s
            *head, last = path.split("__")
            for k in head:
                node = node[k]
            node[last] = v
        return r

    def test_small_or_sequential_ship_runs(self):
        def build(n):
            return self.ship(runs=ur.MIN_RUNS, size__known=ur.MIN_RUNS, size__small_or_sequential=n)
        self.edge(build, "ship-runs-small-or-sequential", ur.MIN_RUNS // 2, (ur.MIN_RUNS + 1) // 2)
        self.assertEqual(ids(self.ship(runs=2, size__known=2, size__small_or_sequential=2)), {"insufficient-data-ship"})
        self.assertEqual(ids(self.ship()), set())  # no runs at all: the area was not used

    def test_workers_relaunched_without_code_by_kinds(self):
        def build(n, kinds=("infra",)):
            return self.ship(launches__implement=ur.MIN_LAUNCHES, workers_relaunched_without_code__after_check=n,
                             workers_relaunched_without_code__kinds_seen=list(kinds))
        self.edge(build, "workers-relaunched-without-code-evidence", ur.RELAUNCHES - 1, ur.RELAUNCHES)

        def origin(kinds):
            f = next(f for f in ur.findings(build(ur.RELAUNCHES, kinds)) if f["id"].startswith("workers-relaunched"))
            return f["origin"], f["certainty"]
        for kinds in (["infra", "timeout"], ["unreadable"], []):  # a kind is no cause: a hang may be the code's
            self.assertEqual(origin(kinds), ("unknown", "demonstrated"))
        f = next(f for f in ur.findings(self.ship(launches__implement=9, workers_relaunched_without_code__after_check=1,
                                                  workers_relaunched_without_code__worker_failed=9))
                 if f["id"].startswith("workers-relaunched"))
        self.assertIn("after 1 checks", f["evidence"])
        self.assertIn("9 worker failures", f["evidence"])
        few = self.ship(launches__implement=ur.MIN_LAUNCHES - 1, workers_relaunched_without_code__worker_failed=9)
        self.assertEqual(ids(few), {"insufficient-data-ship-launches"})

    def test_unreadable_reports_and_identity(self):
        self.edge(lambda n: self.ship(checks__kinds__unreadable=n), "unreadable-gate-reports",
                  ur.UNREADABLE - 1, ur.UNREADABLE)
        self.edge(lambda n: self.ship(launches__identity__substituted=n), "agent-identity-substituted",
                  ur.SUBSTITUTED - 1, ur.SUBSTITUTED)
        f = next(f for f in ur.findings(self.ship(launches__identity__substituted=1)) if f["id"] == "agent-identity-substituted")
        self.assertEqual((f["certainty"], f["origin"]), ("demonstrated", "unknown"))
        self.edge(lambda n: self.ship(launches__identity__unverified=n), "agent-identity-unverified-or-refused",
                  ur.UNVERIFIED - 1, ur.UNVERIFIED)
        self.assertIn("agent-identity-unverified-or-refused", ids(self.ship(launches__identity__refused=ur.UNVERIFIED)))

    def test_recurring_questions(self):
        self.edge(lambda n: self.ship(questions__setup=n), "recurring-gate-question", ur.QUESTIONS - 1, ur.QUESTIONS)

    def gate(self, bad, runs=ur.MIN_GATE_SLOTS, infra=0, code=0):
        r = self.ship(checks__kinds__infra=infra, checks__kinds__code=code)
        r["usage"]["gate"] = {"evidence": "observed", "gates": 1, "gates_exit_nonzero": 1, "slots": {
            "test": {"runs": runs, "cached": 0, "failed": bad, "not_invocable": 0, "timeout": 0,
                     "run_minutes": 1.0, "queue_minutes": 0.0}}}
        return r

    def test_failing_gate_slots_say_nothing_about_the_cause(self):
        self.edge(self.gate, "gate-slots-failing", int(ur.MIN_GATE_SLOTS * ur.GATE_BAD_SHARE / 100) - 1,
                  int(ur.MIN_GATE_SLOTS * ur.GATE_BAD_SHARE / 100))
        origin = lambda r: next(f for f in ur.findings(r) if f["id"] == "gate-slots-failing")["origin"]  # noqa: E731
        self.assertEqual(origin(self.gate(5)), "unknown")
        self.assertEqual(origin(self.gate(5, infra=3, code=1)), "unknown", "Ship's checks are not this host's")
        self.assertEqual(origin(self.gate(5, infra=1, code=3)), "unknown")
        self.assertEqual(ids(self.gate(5, runs=ur.MIN_GATE_SLOTS - 1)), {"insufficient-data-gate"})

    def test_api_errors_origin(self):
        def build(n, kind="rate_limit"):
            r = blank()
            r["usage"]["api_errors"].update(total=n, by_error={**r["usage"]["api_errors"]["by_error"], kind: n})
            return r
        self.edge(build, "api-errors-recurring", ur.API_ERRORS - 1, ur.API_ERRORS)
        f = lambda r: next(f for f in ur.findings(r) if f["id"] == "api-errors-recurring")  # noqa: E731
        self.assertEqual(f(build(9))["origin"], "provider")
        self.assertEqual(f(build(9, "authentication_failed"))["origin"], "unknown")

    def everything(self):
        r = self.subs(launches=20, not_named=9, mismatched=4, small=9)
        r["total"] = 10 * ur.MIN_TOKENS
        r["categories"] = {"interactive": {"models": {"opus-5-5": {"total": r["total"]}}}}
        u = r["usage"]
        u["long_context"].update(share_pct=90.0, turns=5)
        u["repeated_investigation"].update(reads=100, rereads=50, discover_after_long_prompt_sessions=5)
        u["verifications"].update(count=50, repeated=40, repeated_max=45, minutes=500.0, timed=50)
        u["api_errors"].update(total=9, by_error={**u["api_errors"]["by_error"], "rate_limit": 9})
        with EventsDir({}) as d:
            s = ur.ship_events(d, NOW - datetime.timedelta(days=1), NOW)
        s.update(runs=10)
        s["size"].update(known=10, small_or_sequential=9)
        s["launches"].update(implement=10)
        s["launches"]["identity"].update(substituted=2, unverified=4)
        s["checks"]["kinds"]["unreadable"] = 5
        s["workers_relaunched_without_code"].update(after_check=4, kinds_seen=["unreadable"])
        s["questions"]["brake"] = 6
        u["ship"] = s
        u["gate"] = {"evidence": "observed", "gates": 9, "gates_exit_nonzero": 9, "slots": {
            "test": {"runs": 20, "cached": 0, "failed": 10, "not_invocable": 0, "timeout": 0, "run_minutes": 1, "queue_minutes": 0}}}
        return r

    def test_every_finding_is_well_formed_and_worded_as_advice(self):
        found = ur.findings(self.everything())
        self.assertGreaterEqual(len(found), 16)
        self.assertEqual(len({f["id"] for f in found}), len(found))
        banned = re.compile(r"\b(waste|wasted|saving|savings|always|never|must|forbid|ban|worse|better)\b", re.I)
        demonstrated = {"subagents-without-named-model-on-opus", "launch-model-differs-from-observed",
                        "workers-relaunched-without-code-evidence", "unreadable-gate-reports",
                        "agent-identity-substituted", "agent-identity-unverified-or-refused", "api-errors-recurring"}
        for f in found:
            self.assertEqual(set(f), {"id", "origin", "certainty", "evidence", "recommendation", "measure"})
            self.assertRegex(f["id"], r"^[a-z0-9]+(-[a-z0-9]+)*$")
            self.assertIn(f["origin"], ("workflow", "rein", "harness", "provider", "environment", "unknown"))
            self.assertIn(f["certainty"], ("demonstrated", "correlation", "hypothesis", "insufficient-data"))
            for key in ("evidence", "recommendation", "measure"):
                self.assertTrue(f[key])
                self.assertIsNone(banned.search(f[key]), (f["id"], key))
            self.assertRegex(f["recommendation"], r"^(Consider|Check|Read|A prompt|For work)")
            self.assertEqual(f["certainty"] == "demonstrated", f["id"] in demonstrated, f["id"])
        self.assertTrue(demonstrated <= {f["id"] for f in found})


class TestFindingsEndToEnd(unittest.TestCase):
    def test_a_report_carries_findings_and_the_unavailable_list(self):
        files = {**main_file(human("go"), a("m1", sec=1))}
        for i in range(ur.NOT_NAMED_OPUS):
            files.update(sub(f"agent-{i}", [a(f"s{i}", sec=1, cr=10)], {"model": "claude-opus-5-5", "modelNotNamed": True}))
        with Tree(files) as root:
            r = rep(root)
        self.assertEqual({f["id"] for f in r["findings"] if f["certainty"] != "insufficient-data"},
                         {"subagents-without-named-model-on-opus"})
        self.assertEqual(r["report_schema"], 2)
        self.assertIsInstance(r["unavailable"], list)
        self.assertIn(ur.NOT_OBSERVABLE[0], r["unavailable"])
        self.assertEqual(r["usage"]["subagent_models"]["evidence"], "observed")
        self.assertEqual(r["usage"]["verifications"]["evidence"], "inferred")
        for name in ("modality", "repeated_investigation"):
            self.assertEqual(r["usage"][name]["evidence"], "inferred")


# ---------------------------------------------------------------------- cli --


def stamped(base, sec=0):
    return (base + datetime.timedelta(seconds=sec)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


class CliCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.events = os.path.join(self.tmp.name, "events")
        self.gates = os.path.join(self.tmp.name, "gates")
        self.out = os.path.join(self.tmp.name, "out")
        for d in (self.events, self.gates, self.out):
            os.mkdir(d)
        env = mock.patch.dict(os.environ, {"REIN_EVENTS_DIR": self.events, "REIN_GATE_LOG_DIR": self.gates})
        env.start()
        self.addCleanup(env.stop)
        self.base = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=2)

    def quiet(self):
        t = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=2)
        return Tree({"-p/s1.jsonl": [json.dumps({"type": "user", "timestamp": stamped(t), "message": {"content": "go"}})]}, mtime=None)

    def tree(self, extra=None):
        t = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=2)
        lines = [json.dumps({"type": "user", "timestamp": stamped(t), "message": {"content": "go"}}),
                 json.dumps({"type": "assistant", "timestamp": stamped(t, 1), "message": {
                     "id": "m1", "model": "claude-opus-5-5", "content": [tu("t1", "Bash", command="pytest")],
                     "usage": {"cache_read_input_tokens": 500, "cache_creation_input_tokens": 0, "input_tokens": 0, "output_tokens": 0}}}),
                 json.dumps({"type": "user", "timestamp": stamped(t, 31), "message": {"content": [
                     {"type": "tool_result", "tool_use_id": "t1", "content": "ok"}]}})]
        return Tree({"-p/s1.jsonl": lines, **(extra or {})}, mtime=None)

    def run_cli(self, root, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = tr.main(["--sessions", "--projects-dir", root, *argv])
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue(), err.getvalue()

    def listing(self):
        return sorted(os.listdir(self.out)), sorted(os.listdir(self.events)), sorted(os.listdir(self.gates))


class TestCli(CliCase):
    def test_json_text_and_nothing_written_without_save(self):
        with self.tree() as root:
            code, out, _ = self.run_cli(root, "--json")
            code_t, text, _ = self.run_cli(root)
            code_f, only, _ = self.run_cli(root, "--findings-only")
        self.assertEqual((code, code_t, code_f), (0, 0, 0))
        report = json.loads(out)
        for key in ("report_schema", "usage", "findings", "unavailable"):
            self.assertIn(key, report)
        self.assertEqual(report["usage"]["verifications"]["count"], 1)
        for header in ("=== USAGE", "=== FINDINGS", "=== NOT OBSERVABLE", "Notes:"):
            self.assertIn(header, text)
        self.assertLess(text.index("=== USAGE"), text.index("=== FINDINGS"))
        self.assertLess(text.index("=== FINDINGS"), text.index("=== NOT OBSERVABLE"))
        self.assertLess(text.index("=== NOT OBSERVABLE"), text.index("Notes:"))
        self.assertIn("=== BY CATEGORY ===", text)
        self.assertTrue(only.startswith("=== FINDINGS"))
        self.assertNotIn("BY CATEGORY", only)
        self.assertEqual(self.listing(), ([], [], []))

    def test_findings_only_json(self):
        with self.quiet() as root:
            code, out, _ = self.run_cli(root, "--findings-only", "--json")
        self.assertEqual((code, json.loads(out)), (0, []))

    def test_save_writes_the_same_json_once_and_never_overwrites(self):
        target = os.path.join(self.out, "base.json")
        with self.tree() as root:
            code, out, _ = self.run_cli(root, "--json", "--save", target)
            first = slurp(target)
            code2, out2, err2 = self.run_cli(root, "--json", "--save", target)
        self.assertEqual(code, 0)
        saved, printed = json.loads(first), json.loads(out)
        for r in (saved, printed):
            r.pop("window")
        self.assertEqual(saved, printed)
        self.assertEqual((code2, out2), (1, ""))
        self.assertIn("refusing to overwrite", err2)
        self.assertEqual(slurp(target), first)
        self.assertEqual(os.listdir(self.out), ["base.json"])  # no temp file left behind
        self.assertEqual(os.stat(target).st_mode & 0o077, 0)  # private

    def test_a_failed_save_leaves_nothing(self):
        with self.tree() as root, mock.patch.object(ur.json, "dump", side_effect=OSError("disk")):
            code, _, err = self.run_cli(root, "--save", os.path.join(self.out, "x.json"))
        self.assertEqual(code, 1)
        self.assertEqual(os.listdir(self.out), [])
        with self.tree() as root:
            code, _, _ = self.run_cli(root, "--save", os.path.join(self.out, "missing-dir", "x.json"))
        self.assertEqual(code, 1)

    def test_since_and_days(self):
        with self.tree() as root:
            code, out, _ = self.run_cli(root, "--json", "--since", (self.base - datetime.timedelta(days=1)).strftime("%Y-%m-%d"))
            w = json.loads(out)["window"]
            self.assertEqual(code, 0)
            self.assertIsInstance(w["days"], float)
            self.assertTrue(1.0 < w["days"] < 4.0)
            self.assertEqual(w["start"][:10], (self.base - datetime.timedelta(days=1)).strftime("%Y-%m-%d"))
            # a naive datetime is UTC
            code, out, _ = self.run_cli(root, "--json", "--since", "2020-01-01T00:00:00")
            self.assertEqual(json.loads(out)["window"]["start"], "2020-01-01T00:00:00Z")
            code, out, _ = self.run_cli(root, "--json", "--since", "2020-01-01T00:00:00+02:00")
            self.assertEqual(json.loads(out)["window"]["start"], "2019-12-31T22:00:00Z")
            for argv in (["--since", "2020-01-01", "--days", "3"], ["--since", "2999-01-01"], ["--since", "yesterday"],
                         ["--since", "1900-01-01"]):
                self.assertEqual(self.run_cli(root, *argv)[0], 2, argv)
            code, out, _ = self.run_cli(root, "--json", "--days", "1")
            self.assertEqual(json.loads(out)["window"]["days"], 1)
        for argv in (["--since", "2020-01-01"], ["--save", "x"], ["--compare", "x"], ["--case", "x"], ["--findings-only"]):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as ctx:
                tr.main(argv)
            self.assertEqual(ctx.exception.code, 2, argv)

    def test_compare_prints_figures_side_by_side_and_adds_comparison(self):
        base = os.path.join(self.out, "base.json")
        with self.tree() as root:
            self.assertEqual(self.run_cli(root, "--days", "3", "--save", base)[0], 0)
            code, out, _ = self.run_cli(root, "--days", "10", "--compare", base)
            code_j, outj, _ = self.run_cli(root, "--days", "10", "--compare", base, "--json")
        self.assertEqual((code, code_j), (0, 0))
        self.assertIn("=== COMPARISON", out)
        self.assertIn("not a cause", out)
        self.assertNotRegex(out.split("=== COMPARISON")[1], r"\b(better|worse)\b")
        self.assertIn("overlap", out)
        self.assertIn("differ in length", out)
        self.assertIn("n/a", out)  # no Ship events and no tokens-per-day on one side are not zero
        cmp = json.loads(outj)["comparison"]
        self.assertEqual(set(cmp["figures"]), {k for k, _ in ur.FIGURES})
        self.assertEqual(cmp["figures"]["tokens_per_day"]["saved"], round(500 / 3, 2))
        self.assertEqual(cmp["figures"]["tokens_per_day"]["now"], 50.0)
        self.assertIsNone(cmp["figures"]["relaunched_without_code_per_launch"]["now"])

    def test_compare_refuses_what_it_cannot_compare(self):
        def saved(**changes):
            path = os.path.join(self.out, "s%d.json" % len(os.listdir(self.out)))
            with open(path, "w", encoding="utf-8") as fh:
                json.dump({"mode": "sessions", "counting": tr.COUNTING, "report_schema": ur.REPORT_SCHEMA, **changes}, fh)
            return path
        cases = {
            "counting": saved(counting="per-record"), "schema": saved(report_schema=1), "no schema": saved(report_schema=None),
            "mode": saved(mode="run"), "missing": os.path.join(self.out, "nope.json"),
        }
        bad = os.path.join(self.out, "bad.json")
        spit(bad, "{oops")
        cases["corrupt"] = bad
        arr = os.path.join(self.out, "arr.json")
        spit(arr, "[1]")
        cases["array"] = arr
        with self.tree() as root:
            for name, path in cases.items():
                code, out, err = self.run_cli(root, "--compare", path)
                self.assertEqual((code, out), (1, ""), name)
                self.assertTrue(err.startswith("--compare:"), name)
            self.assertIn("counting or report_schema differ", self.run_cli(root, "--compare", cases["counting"])[2])

    def test_compare_figures_are_n_a_when_a_side_lacks_them(self):
        new = {"mode": "sessions", "counting": "m", "report_schema": 1, "total": 100, "compactions": 2,
               "window": {"days": 2, "start": "2026-07-01T00:00:00Z", "end": "2026-07-03T00:00:00Z"},
               "categories": {"subagent": {"total": 40, "models": {"opus-5-5": {"total": 80}}}}, "usage": ur.Usage().as_dict()}
        old = {k: new[k] for k in ("mode", "counting", "report_schema", "window", "total")}
        cmp = ur.compare(old, new)["figures"]
        self.assertEqual(cmp["tokens_per_day"], {"saved": 50.0, "now": 50.0})
        self.assertIsNone(cmp["compactions_per_day"]["saved"])
        self.assertEqual(cmp["compactions_per_day"]["now"], 1.0)
        self.assertEqual(cmp["opus_share_pct"], {"saved": None, "now": 80.0})
        self.assertIsNone(cmp["long_context_share_pct"]["saved"])
        self.assertIsNone(cmp["verification_minutes_per_day"]["now"])  # nothing timed: unavailable, not 0
        self.assertEqual(cmp["small_subagents_per_day"]["now"], 0.0)

    def test_case_skeleton_and_unknown_id(self):
        files = {}
        for i in range(ur.NOT_NAMED_OPUS):
            files.update(sub(f"agent-{i}", [a(f"s{i}", sec=1, cr=10, base=self.base)],
                             {"model": "claude-opus-5-5", "modelNotNamed": True}))
        with self.tree(files) as root:
            code, md, _ = self.run_cli(root, "--case", "subagents-without-named-model-on-opus")
            bad_code, bad_out, bad_err = self.run_cli(root, "--case", "nope")
            both = self.run_cli(root, "--case", "x", "--findings-only")[0]
        self.assertEqual(code, 0)
        for heading in ("# Case: subagents-without-named-model-on-opus", "Origin: workflow", "Certainty: demonstrated",
                        "## Evidence", "## Hypothesis", "## Synthetic fixture to build", "## Arms", "## Acceptance checks",
                        "hidden from the workers", "## Measures", "Correctness", "Rework", "Time to a verifiable result",
                        "Tokens by model", "## Deterministic test", "## Reviewer", "independent reviewer",
                        "## Decision", "Approved by a person", "REIN never changes itself", "Never real code"):
            self.assertIn(heading.lower(), md.lower(), heading)
        self.assertEqual((bad_code, bad_out), (1, ""))
        self.assertIn("subagents-without-named-model-on-opus", bad_err)
        self.assertEqual(both, 2)

    def test_case_with_no_findings_says_so(self):
        with self.quiet() as root:
            code, out, err = self.run_cli(root, "--case", "anything")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("none raised", err)

    def test_the_transcripts_root_follows_claude_config_dir(self):
        cfg = os.path.join(self.tmp.name, "cfg")
        os.makedirs(os.path.join(cfg, "projects", "-p"))
        t = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=1)
        with open(os.path.join(cfg, "projects", "-p", "s.jsonl"), "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"type": "assistant", "timestamp": stamped(t), "message": {
                "id": "m1", "model": "claude-opus-5-5", "usage": {"cache_read_input_tokens": 7}}}) + "\n")
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": cfg}):
            self.assertEqual(tr.default_projects(), os.path.join(cfg, "projects"))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(tr.main(["--sessions", "--json"]), 0)
            self.assertEqual(json.loads(out.getvalue())["total"], 7)
            self.assertEqual(tr.build_parser().parse_args(["--sessions"]).projects_dir, os.path.join(cfg, "projects"))
        with mock.patch.dict(os.environ):
            os.environ.pop("CLAUDE_CONFIG_DIR", None)
            self.assertEqual(tr.default_projects(), os.path.expanduser("~/.claude/projects"))
        self.assertIsInstance(tr.PROJECTS, str)
        self.assertTrue(tr.LEDGER_PATH.startswith(os.path.expanduser("~/.claude/rein")))


# ------------------------------------------------------------------ privacy --

SECRETS = ("SEC_PROMPT", "SEC_PATH", "SEC_CMD", "-sec-project", "sec-session", "SEC_AGENT", "123456789012", "SEC_MODEL",
           "SEC_ERR", "SEC_EVENT", "SEC_VERDICT", "SEC_STATE", "SEC_TASK", "SEC_RUN", "SEC_SLOT", "SEC_KIND", "SEC_ID",
           "SEC_BASIS", "SEC_ROLE", "SEC_OUT", "SEC_DESC", "SEC_WT", "SEC_BRANCH", "SEC_TOOLARG", "SEC_SKILL")
ARN = "arn:aws:bedrock:us-east-1:123456789012:inference-profile/SEC_MODEL"


class TestPrune(unittest.TestCase):
    def test_only_reins_own_old_records_and_only_with_yes(self):
        with tempfile.TemporaryDirectory() as root:
            events, gates, ledger = (os.path.join(root, n) for n in ("events", "gates", "runs.jsonl"))
            os.makedirs(events), os.makedirs(gates)
            old, now = time.time() - 40 * 86400, time.time()
            keep = [os.path.join(events, "b" * 12 + ".jsonl"), os.path.join(events, "notes.jsonl"),
                    os.path.join(gates, "mine.jsonl")]
            gone = [os.path.join(events, "a" * 12 + ".jsonl"), os.path.join(gates, "repo-" + "0" * 16 + ".jsonl")]
            for path in keep + gone:
                spit(path, "{}\n")
                if path != keep[0]:
                    os.utime(path, (old, old))
            spit(ledger, "row\n")
            victim = os.path.join(root, "victim")
            spit(victim, "PRECIOUS")
            os.utime(victim, (old, old))
            os.symlink(victim, os.path.join(events, "c" * 12 + ".jsonl"))
            os.mkdir(os.path.join(events, "d" * 12 + ".jsonl"))
            os.mkfifo(os.path.join(events, "e" * 12 + ".jsonl"))
            for odd in "de":
                os.utime(os.path.join(events, odd * 12 + ".jsonl"), (old, old))
            want = {"events": 1, "gates": 1}
            self.assertEqual(ur.prune(30, events, gates, now, False), want)
            self.assertTrue(all(map(os.path.exists, keep + gone)))
            self.assertEqual(ur.prune(30, events, gates, now, True), want)
            self.assertEqual([os.path.exists(p) for p in keep + gone], [True] * 3 + [False] * 2)
            self.assertEqual((slurp(ledger), slurp(victim)), ("row\n", "PRECIOUS"))


class TestHostileFiles(CliCase):
    def test_an_extreme_since_is_refused(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
            tr.main(["--sessions", "--since", "0001-01-01T00:00:00+14:00"])
        self.assertEqual(caught.exception.code, 2)

    def test_compare_prints_only_numbers_and_never_crashes(self):
        now = blank(100)
        now.update(mode="sessions", counting="c", report_schema=1, window={}, categories={})

        def saved(**kw):
            return json.loads(json.dumps(dict(now, **kw)))
        leak = saved()
        leak["usage"]["long_context"]["share_pct"] = "SECRETX"
        leak["usage"]["ship"] = {"workers_relaunched_without_code": {"per_implement_launch": "SECRETX"}}
        out = ur.compare(leak, now)
        self.assertNotIn("SECRETX", json.dumps(out) + ur.render_compare(out))
        for bad in (saved(counting="SECRETX"), saved(report_schema="SECRETX"),
                    saved(compactions="SECRETX", window={"days": 1}), saved(usage=["SECRETX"]), saved(window="SECRETX"), saved(categories=["SECRETX"]), [], "SECRETX"):
            with self.assertRaises(ValueError) as caught:
                ur.compare(bad, now)
            self.assertNotIn("SECRETX", str(caught.exception))

    def test_one_bad_line_never_stops_the_report(self):
        with tempfile.TemporaryDirectory() as root:
            spit(os.path.join(root, "a.jsonl"), '{"v": 1, "event": "start", "at": %s}\n%s\n' % ("9" * 400, "[" * 100000))
            end = datetime.datetime.now(datetime.timezone.utc)
            found = ur.ship_events(root, end - datetime.timedelta(days=1), end)
            self.assertEqual((found["runs"], found["ignored_lines"]), (0, 2))
            ur.gate_logs(root, end - datetime.timedelta(days=1), end)


class TestPrivacy(CliCase):
    def seed(self):
        t = self.base
        sess = [
            json.dumps({"type": "user", "timestamp": stamped(t), "message": {"content": "SEC_PROMPT /SEC_PATH/x " + "SEC_PROMPT " * 400}}),
            json.dumps({"type": "assistant", "timestamp": stamped(t, 1), "message": {
                "id": "m1", "model": ARN, "content": [
                    tu("r1", "Read", file_path="/SEC_PATH/a.py", offset=3), tu("r2", "Read", file_path="/SEC_PATH/a.py", offset=3),
                    tu("v1", "Bash", command="pytest SEC_CMD /SEC_PATH"), tu("o1", "Bash", command="echo SEC_CMD"),
                    tu("g1", "Agent", prompt="SEC_PROMPT", model="SEC_MODEL", description="SEC_DESC", subagent_type="SEC_AGENT"),
                    tu("k1", "Skill", skill="rein-discover", args="SEC_SKILL"), tu("x1", "Mystery", arg="SEC_TOOLARG")],
                "usage": {"cache_read_input_tokens": 900, "output_tokens": 1}}}),
            json.dumps({"type": "user", "timestamp": stamped(t, 40), "message": {"content": [
                {"type": "tool_result", "tool_use_id": "v1", "content": "SEC_ERR SEC_PATH", "is_error": True}]}}),
            json.dumps({"type": "assistant", "timestamp": stamped(t, 50), "isApiErrorMessage": True, "uuid": "e1",
                        "error": "SEC_ERR", "message": {"id": "e", "model": "<synthetic>", "usage": {"input_tokens": 1},
                                                         "content": [{"type": "text", "text": "SEC_ERR"}]}}),
        ]
        subs = [json.dumps({"type": "assistant", "timestamp": stamped(t, 2), "message": {
            "id": "s1", "model": ARN, "usage": {"cache_read_input_tokens": 50}}})]
        meta = {"agentType": "SEC_AGENT", "model": ARN, "description": "SEC_DESC", "worktreePath": "/SEC_PATH",
                "worktreeBranch": "SEC_BRANCH", "toolUseId": "SEC_ID", "modelNotNamed": True}
        files = {"-sec-project/sec-session.jsonl": sess,
                 "-sec-project/sec-session/subagents/agent-SEC_AGENT.jsonl": subs,
                 "-sec-project/sec-session/subagents/agent-SEC_AGENT.meta.json": json.dumps(meta)}
        at_ = self.base.timestamp()
        events = [
            {"v": 1, "at": at_, "run": "SEC_RUN", "event": "start", "tasks": 1, "width": 1, "repos": 1, "edges": 0,
             "resumed": False, "rein": "SEC_ID"},
            {"v": 1, "at": at_, "run": "SEC_RUN", "event": "launch", "role": "SEC_ROLE", "task": "SEC_TASK",
             "requested": "SEC_MODEL", "reported": ARN, "identity": "SEC_ID", "escalated": False, "attempt": 1},
            {"v": 1, "at": at_, "run": "SEC_RUN", "event": "launch", "role": "implement", "task": "SEC_TASK",
             "requested": "SEC_MODEL", "reported": ARN, "identity": "substituted", "escalated": False, "attempt": 1},
            {"v": 1, "at": at_, "run": "SEC_RUN", "event": "check", "scope": "SEC_ID", "task": "SEC_TASK",
             "outcome": "SEC_OUT", "kinds": ["SEC_KIND", "infra"], "next": "SEC_ID", "seconds": 1},
            {"v": 1, "at": at_, "run": "SEC_RUN", "event": "SEC_EVENT", "detail": "SEC_PROMPT"},
            {"v": 1, "at": at_, "run": "SEC_RUN", "event": "question", "kind": "SEC_KIND"},
            {"v": 1, "at": at_, "run": "SEC_RUN", "event": "audit", "round": 1, "verdict": "SEC_VERDICT", "blocking": 1, "basis": "SEC_BASIS"},
            {"v": 1, "at": at_, "run": "SEC_RUN", "event": "delivery", "state": "SEC_STATE"},
            {"v": 1, "at": at_, "run": "SEC_RUN", "event": "finish", "done": 1, "tasks": 1, "audit": "SEC_VERDICT",
             "delivery": "SEC_STATE", "quota": {"SEC_ID": {"SEC_WT": 3}}},
        ]
        with open(os.path.join(self.events, "SEC_RUN.jsonl"), "w", encoding="utf-8") as fh:
            fh.write("\n".join(json.dumps(e) for e in events) + "\n")
        with open(os.path.join(self.gates, "SEC_PATH-1.jsonl"), "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"at": at_, "kind": "SEC_KIND", "task": "SEC_TASK", "repo": "/SEC_PATH", "exit": 1, "env": ["SEC_ID"],
                                 "slots": [{"slot": "SEC_SLOT", "outcome": "SEC_OUT", "command": "SEC_CMD", "elapsedMs": 5},
                                           {"slot": "test", "outcome": "failed", "command": "SEC_CMD", "elapsedMs": 5}]}) + "\n")
        return Tree(files, mtime=None)

    def test_no_free_text_reaches_json_text_findings_or_case(self):
        with self.seed() as root:
            code, out, _ = self.run_cli(root, "--json")
            _, text, _ = self.run_cli(root)
            _, only, _ = self.run_cli(root, "--findings-only")
            report = json.loads(out)
            cases = [self.run_cli(root, "--case", f["id"])[1] for f in report["findings"]]
            save = os.path.join(self.out, "saved.json")
            self.run_cli(root, "--save", save)
            saved = slurp(save)
            compare = self.run_cli(root, "--compare", save)[1]
        self.assertEqual(code, 0)
        self.assertGreater(len(report["findings"]), 0)
        self.assertTrue(cases)
        self.assertEqual(report["usage"]["ship"]["runs"], 1)
        self.assertEqual(report["usage"]["gate"]["gates"], 1)
        self.assertEqual(report["usage"]["subagent_models"]["by_model"]["other"]["not_named"]["launches"], 1)
        self.assertEqual(report["usage"]["api_errors"]["by_error"]["other"], 1)
        everything = [out, text, only, saved, compare, *cases]
        for secret in (*SECRETS, self.tmp.name, "agent-SEC", "projects", "SEC_"):
            for blob in everything:
                self.assertNotIn(secret, blob)

    def test_the_modules_import_no_network_library(self):
        banned = {"socket", "urllib", "http", "requests", "ssl", "ftplib", "smtplib", "xmlrpc", "asyncio", "subprocess"}
        for name in ("token_report.py", "usage_report.py"):
            with open(os.path.join(LIB, name), encoding="utf-8") as fh:
                tree = ast.parse(fh.read())
            for node in ast.walk(tree):
                mods = [x.name for x in node.names] if isinstance(node, ast.Import) else (
                    [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
                for mod in mods:
                    self.assertNotIn(mod.split(".")[0], banned, f"{name} imports {mod}")


if __name__ == "__main__":
    unittest.main()
