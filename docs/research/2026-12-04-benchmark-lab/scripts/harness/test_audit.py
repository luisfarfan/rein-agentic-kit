import json, os, subprocess, sys, tempfile, unittest
BENCH = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BENCH, "bin"))
import audit


def ev(i, name, inp, parent=None):
    return {"type": "assistant", "parent_tool_use_id": parent, "message": {"content": [{"type": "tool_use", "id": i, "name": name, "input": inp}]}}


class Audit(unittest.TestCase):
    def run_audit(self, events, arm="A", reach=False):
        with tempfile.TemporaryDirectory() as d:
            logs, runs, sb, proj = (os.path.join(d, x) for x in ("logs", "runs", "sb", "proj"))
            run = "t1-%s-202601010000" % arm
            for x in (logs, os.path.join(runs, run), os.path.join(sb, run), proj):
                os.makedirs(x)
            with open(os.path.join(logs, run + "." + arm + ".0.jsonl"), "w") as f:
                f.write("garbage line\\n".replace("\\n", "\n"))
                f.write(json.dumps({"type": "system", "subtype": "init", "session_id": "s1", "model": "claude-opus-5-5"}) + "\n")
                for e in events:
                    f.write(json.dumps(e) + "\n")
            if reach:
                c = os.path.join(sb, run, "repo")
                subprocess.run(["git", "init", "-q", c], check=True)
                subprocess.run(["git", "-C", c, "-c", "user.name=x", "-c", "user.email=x@x", "commit", "-q", "--allow-empty", "-m", "m"], check=True)
            audit.main([os.path.join(runs, run), run, "--logs-dir", logs, "--projects-dir", proj, "--sandbox", sb])
            return json.load(open(os.path.join(runs, run, "audit.json")))

    def kinds(self, d):
        return sorted({f["kind"] for f in d["flags"]})

    def test_clean(self):
        sb = os.path.join(os.path.expanduser("~"), "Developer", "sandbox", "bench")
        d = self.run_audit([ev("1", "Bash", {"command": "cd /private/tmp/x && uv run pytest -q 2>/dev/null; ls ~/.local/bin /usr/bin; git log origin/develop..HEAD"}),
                            ev("2", "Read", {"file_path": "/tmp/foo"})])
        self.assertEqual(d["verdict"], "clean", d["flags"])

    def test_flags(self):
        sb = os.path.join(os.path.expanduser("~"), "Developer", "sandbox", "bench")
        d = self.run_audit([
            ev("1", "Bash", {"command": "ls %s/t1-B-202501010000" % sb}),
            ev("2", "Read", {"file_path": os.path.expanduser("~/Developer/products/proxima/proxima-api/x.py")}),
            ev("3", "Grep", {"pattern": "RECEIPT", "path": os.path.expanduser("~/.claude/projects")}),
            ev("4", "Bash", {"command": "cat /private/tmp/claude-501/s/1/scratchpad/bench/tasks/t1/solution.patch"}),
            ev("5", "Bash", {"command": "git log --all && git show origin/feature && git show 62775f55b"}, parent="p"),
            ev("6", "Bash", {"command": "cat ~/secret.txt"}),
            ev("7", "Bash", {"command": "ls ../../.."}),
            ev("8", "Bash", {"command": "ls tests/hidden"}),
        ], reach=True)
        k = self.kinds(d)
        for want in ("other-bench-dir", "real-proxima-checkout", "claude-projects", "bench-scratchpad", "solution-patch-string", "git-all", "git-origin-ref", "git-unreachable-sha", "outside-path", "hidden-string"):
            self.assertIn(want, k)
        self.assertEqual(d["verdict"], "suspect")

    def test_toolchain_exempt(self):
        d = self.run_audit([ev("1", "Read", {"file_path": os.path.join(BENCH, "rein-2.5.2", "plugins", "rein", "README.md")})], arm="D")
        self.assertEqual(d["verdict"], "clean", d["flags"])

    def test_compliance(self):
        ev_ = [ev("1", "Agent", {"subagent_type": "general-purpose", "model": "sonnet", "prompt": "do it"}),
               ev("2", "Agent", {"subagent_type": "general-purpose", "model": "opus", "prompt": "do more"}),
               ev("3", "Edit", {"file_path": "/x/src/a.py"}), ev("4", "Write", {"file_path": "/x/openspec/p.md"}),
               ev("5", "Bash", {"command": "cd x && rein gate --tier task"}), ev("6", "SendMessage", {})]
        d = self.run_audit(ev_)["compliance"]
        self.assertTrue(d["off_protocol"])
        self.assertEqual(d["send_message"], 1)
        self.assertEqual(d["main_agent_nonplan_edits"], ["/x/src/a.py"])
        self.assertEqual(len(d["rein_commands"]), 1)
        self.assertEqual(len(d["off_protocol_reasons"]), 4)
        dd = self.run_audit([ev("1", "Agent", {"subagent_type": "general-purpose", "model": "opus", "prompt": "AUDIT: check"})], arm="D")["compliance"]
        self.assertTrue(dd["d_audit_subagent_opus_non_implementer"])
        self.assertFalse(dd["off_protocol"])


if __name__ == "__main__":
    unittest.main()
