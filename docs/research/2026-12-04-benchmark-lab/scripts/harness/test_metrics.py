import json, os, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import metrics

BENCH = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROBE = os.path.join(BENCH, "logs", "probe3.jsonl")


def tu(i, name, inp, ts, agent=None):
    d = {"type": "assistant", "timestamp": ts, "isSidechain": bool(agent), "message": {"id": "m" + i, "model": "claude-x", "usage": {"input_tokens": 1, "output_tokens": 2, "cache_read_input_tokens": 3, "cache_creation_input_tokens": 4}, "content": [{"type": "tool_use", "id": i, "name": name, "input": inp}]}}
    if agent:
        d["agentId"] = agent
    return d


def tr(i, text, ts, err=False, agent=None):
    d = {"type": "user", "timestamp": ts, "isSidechain": bool(agent), "message": {"content": [{"type": "tool_result", "tool_use_id": i, "content": text, "is_error": err}]}}
    if agent:
        d["agentId"] = agent
    return d


class Classify(unittest.TestCase):
    def test_classes(self):
        c = metrics.classify
        self.assertEqual(c("cd x && pytest -q"), "test")
        self.assertEqual(c("mise run test:unit"), "test")
        self.assertEqual(c("rein gate"), "test")
        self.assertEqual(c("git commit -m 'fix pytest'"), "git-other")
        self.assertEqual(c("git rebase main"), "git-integration")
        self.assertEqual(c("ruff check ."), "lint")
        self.assertEqual(c("ng build"), "build")
        self.assertEqual(c("ls"), "other")
        self.assertEqual(c("make test"), "build")
        self.assertEqual(c("cd x && make"), "build")
        self.assertEqual(c("echo make it so"), "other")
        self.assertEqual(c("ls src/make"), "other")

    def test_engine(self):
        e = metrics.engine_info("x\nexecution-engine: queue_s=1.5 run_s=20.25\n")
        self.assertEqual((e["queue_s"], e["run_s"]), (1.5, 20.25))
        self.assertIsNone(metrics.engine_info("nothing"))


@unittest.skipUnless(os.path.exists(PROBE), "probe3 log missing")
class Probe3(unittest.TestCase):
    def test_probe3(self):
        m = metrics.analyze(PROBE)
        self.assertEqual(m["agents"]["dispatches"], 1)
        self.assertEqual(m["tool_calls"], {"Agent": 1})
        self.assertEqual(m["quota"]["first"], 0.27)
        self.assertEqual(m["tokens_by_model"]["claude-haiku-5-5"]["output"], 185)
        if m["source"] == "transcripts":
            self.assertEqual(m["agents"]["subagents"], 1)
            self.assertEqual(m["agents"]["list"][0]["subagent_type"], "general-purpose")
            tot = sum(v["output"] for d in m["tokens_by_agent"].values() for v in d.values())
            self.assertEqual(tot, 185)
            self.assertGreater(m["wall_s"], 0)


class Synthetic(unittest.TestCase):
    def test_synthetic(self):
        sid = "sess1"
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "p", sid, "subagents"))
            T = lambda s: "2026-01-01T00:00:%06.3fZ" % s
            main = [
                tu("a", "Read", {"file_path": "/f.py"}, T(0)), tr("a", "ok", T(1)),
                tu("d", "Agent", {"subagent_type": "reviewer", "model": "haiku", "prompt": "please review the diff"}, T(2)),
                tr("d", "Async agent launched\nagentId: sub1", T(3)),
                tu("e1", "Write", {"file_path": "openspec/plan.md"}, T(4)), tr("e1", "ok", T(4.1)),
                tu("e2", "Edit", {"file_path": "/f.py"}, T(5)), tr("e2", "ok", T(5.1)),
                tu("t1", "Bash", {"command": "pytest"}, T(6)), tr("t1", "Exit code 1\nexecution-engine: queue=2s run=3s", T(10), err=True),
                tu("t2", "Bash", {"command": "pytest"}, T(11)), tr("t2", "1 passed", T(12)),
                tu("t3", "Bash", {"command": "pytest"}, T(13)), tr("t3", "1 passed", T(14)),
                tu("e3", "Edit", {"file_path": "/f.py"}, T(15)), tr("e3", "ok", T(15.1)),
                {"type": "assistant", "timestamp": T(20), "message": {"id": "z", "model": "claude-x", "usage": {"output_tokens": 1}, "content": [{"type": "text", "text": "Should I deploy?"}]}},
            ]
            sub = [tu("s1", "Read", {"file_path": "/f.py"}, T(3.5), "sub1"), tr("s1", "ok", T(4), agent="sub1")]
            for path, rows in [(os.path.join(root, "p", sid + ".jsonl"), main), (os.path.join(root, "p", sid, "subagents", "agent-sub1.jsonl"), sub)]:
                with open(path, "w") as f:
                    f.write("\n".join(json.dumps(r) for r in rows))
            stream = os.path.join(root, "s.jsonl")
            with open(stream, "w") as f:
                f.write(json.dumps({"type": "system", "subtype": "init", "session_id": sid}) + "\n")
                f.write(json.dumps({"type": "result", "duration_ms": 1, "modelUsage": {}}) + "\n")
            m = metrics.analyze(stream, projects_dir=root)
        self.assertEqual(m["wall_s"], 20)
        self.assertEqual(m["agents"]["subagents"], 1)
        self.assertEqual(m["agents"]["parallelism"], 1)
        self.assertEqual(m["agents"]["list"][0]["subagent_type"], "reviewer")
        self.assertEqual(m["first_edit"]["offset_s"], 4)
        self.assertEqual(m["phases"]["discover"]["seconds"], 4)
        self.assertEqual(m["phases"]["plan"]["n"], 1)
        self.assertEqual(m["phases"]["implementation"]["n"], 2)
        self.assertEqual(m["phases"]["audit"]["agents"], 1)
        self.assertEqual(m["duplicated"]["files_read_by_multiple_agents"], {"/f.py": ["main", "sub1"]})
        self.assertEqual(len(m["duplicated"]["repeated_test_commands"]), 2)
        self.assertEqual(m["rework_edits_after_first_green"], 1)
        self.assertEqual(m["checked_commands"][0]["exit"], 1)
        self.assertEqual(m["checked_commands"][0]["duration_s"], 4)
        self.assertEqual(m["checked_commands"][0]["engine"]["queue_s"], 2)
        self.assertTrue(m["question_flag"]["flag"])
        self.assertEqual(m["tokens_by_agent"]["main"]["claude-x"]["input"], 8)


class Resume(unittest.TestCase):
    """A resumed session appends to the same transcript: windows must split it with no double counting."""

    def test_resume_window(self):
        sid = "sess2"
        T = lambda s: "2026-01-01T00:%02d:%02dZ" % divmod(s, 60)
        a = lambda i, n, ts, u: dict(tu(i, "Bash", {"command": "pytest"}, ts), uuid="u" + i, message=dict(tu(i, "Bash", {"command": "pytest"}, ts)["message"], id="m" + i, usage={"input_tokens": 1, "output_tokens": n}))
        rows = [a("1", 10, T(0), 0), dict(tr("1", "ok", T(5)), uuid="r1"), a("2", 20, T(100), 0), dict(tr("2", "ok", T(105)), uuid="r2"),
                a("2", 20, T(100), 0)]  # exact duplicate line (same uuid) must not count twice
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "p"))
            with open(os.path.join(root, "p", sid + ".jsonl"), "w") as f:
                f.write("\n".join(json.dumps(r) for r in rows))
            stream = os.path.join(root, "s.jsonl")
            with open(stream, "w") as f:
                f.write(json.dumps({"type": "system", "subtype": "init", "session_id": sid}) + "\n" + json.dumps({"type": "result", "duration_ms": 1}) + "\n")
            base = 1767225600  # 2026-01-01T00:00:00Z
            m_all = metrics.analyze(stream, projects_dir=root)
            m1 = metrics.analyze(stream, projects_dir=root, window=(base, base + 50))
            m2 = metrics.analyze(stream, projects_dir=root, window=(base + 51, base + 200))
        out = lambda m: sum(v["output"] for v in m["tokens_by_model"].values())
        self.assertEqual(out(m_all), 30)
        self.assertEqual((out(m1), out(m2)), (10, 20))
        self.assertEqual(m1["tool_calls"], {"Bash": 1})
        self.assertEqual(m2["tool_calls"], {"Bash": 1})
        self.assertEqual(m1["wall_s"] + m2["wall_s"], 10)


class Audit(unittest.TestCase):
    def test_audit_phase_rule(self):
        sid = "sess3"
        T = lambda s: "2026-01-01T00:00:%06.3fZ" % s
        main = [tu("d1", "Agent", {"subagent_type": "general-purpose", "prompt": "AUDIT: look at the diff"}, T(1)), tr("d1", "agentId: s1", T(2)),
                tu("d2", "Agent", {"subagent_type": "general-purpose", "prompt": "implement; then review and revise your work"}, T(3)), tr("d2", "agentId: s2", T(4)),
                tu("d3", "Agent", {"subagent_type": "code-reviewer", "prompt": "x"}, T(5)), tr("d3", "agentId: s3", T(6))]
        subs = {s_: [tu("x" + s_, "Read", {"file_path": "/a"}, T(7), s_), tr("x" + s_, "ok", T(8), agent=s_)] for s_ in ("s1", "s2", "s3")}
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "p", sid, "subagents"))
            with open(os.path.join(root, "p", sid + ".jsonl"), "w") as f:
                f.write("\n".join(json.dumps(r) for r in main))
            for k, v in subs.items():
                with open(os.path.join(root, "p", sid, "subagents", "agent-%s.jsonl" % k), "w") as f:
                    f.write("\n".join(json.dumps(r) for r in v))
            stream = os.path.join(root, "s.jsonl")
            with open(stream, "w") as f:
                f.write(json.dumps({"type": "system", "subtype": "init", "session_id": sid}) + "\n")
            m = metrics.analyze(stream, projects_dir=root)
        self.assertEqual(m["phases"]["audit"]["agents"], 2)


if __name__ == "__main__":
    unittest.main()
