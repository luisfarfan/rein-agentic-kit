"""Round 6 (README review 2026-10-23), through the real consumers.

1  the guard also runs after the auditor (quick `_audit`, ship `read_verdict`): a verdict recorded
   after the auditor wrote outside its worktree or edited protected config is never green;
3  the plan root's `gate.protected` applies to every repo of the change;
4  `rein verify --plan --change <name>` selects the change (an unknown one is an explicit error)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "plugins", "rein", "lib"))

import gate_log  # noqa: E402
import guard  # noqa: E402
import ship_state  # noqa: E402
from test_guard import commit as _commit, make_repo, run_git  # noqa: E402
from test_guard_outside import write  # noqa: E402
from test_quick_driver import DoneCase, TERMINAL, _AuditOrca  # noqa: E402
from test_ship import FakeOrca, scripted_gate  # noqa: E402
from test_ship import ShipCase as _ShipCase, _git_base  # noqa: E402
import gate  # noqa: E402


class ShipCase(_ShipCase):
    """An auditor that reviews everything the change touched, as a 3.0 review must: the worktrees here carry
    task commits and edits on top of their base, so the base is the one REIN computes (`origin/develop`)
    and every changed file is declared."""

    def approve_audit(self, verdict="APPROVED", findings=(), root=None):
        def hook():
            where = root or self.wtpath("proxima-api")
            os.makedirs(where, exist_ok=True)
            fallback = _git_base(where)  # a plain folder becomes a repo with one commit
            with open(os.path.join(where, "reviewed.txt"), "w", encoding="utf-8") as fh:
                fh.write("x")
            try:
                changed = gate.required_changes(where, gate.review_base(where))["files"]
                base = ""
            except gate.Undeterminable:
                changed, base = ["reviewed.txt"], fallback
            gate.record_review(where, "demo", verdict, changed, list(findings), "reviewer-1", base=base)
        return hook


REIN = os.path.join(os.path.dirname(HERE), "plugins", "rein", "bin", "rein")

def commit(path, rel, text, msg):
    os.makedirs(os.path.dirname(os.path.join(path, rel)), exist_ok=True)
    _commit(path, rel, text, msg)


def put(path, rel, text):
    """Write `rel` whole (test_guard_outside.write appends)."""
    with open(os.path.join(path, rel), "w") as fh:
        fh.write(text)


def last_log(ws):
    with open(gate_log.root_log_path(ws)) as fh:
        return json.loads(fh.read().splitlines()[-1])


# --- 3 (F1): gate.protected from the plan root ------------------------------------------------

class InheritedProtected(ShipCase):
    PLAN = ("# Change: demo\n\n- [ ] T001 Add the api endpoint\n  - Repo: proxima-api\n"
            "  - Verification: `pnpm test`\n")

    def run_with(self, root_config):
        self.write_plan(self.PLAN)
        if root_config is not None:
            with open(os.path.join(self.root, "flow.config.json"), "w") as fh:
                json.dump(root_config, fh)
        path = self.wtpath("proxima-api")
        base = make_repo(path, hook=False)
        run_git(path, "update-ref", "refs/remotes/origin/develop", base)
        calls = []

        def gates(p, timeout=None, **kw):
            if kw.get("tier") == "task":
                calls.append(p)
                if len(calls) == 1:
                    os.makedirs(os.path.join(path, "policy"), exist_ok=True)
                    commit(path, "policy/rules.md", "loosened\n", "docs: rules")
                else:
                    run_git(path, "rm", "-q", "policy/rules.md")
                    run_git(path, "commit", "-q", "--no-verify", "-m", "docs: put it back")
            return 0, "ok"
        fake = FakeOrca(self.root, repos=("proxima-api",))
        fake.on_audit = self.approve_audit()
        self.run_ship(fake, gates)
        return [t["spec"] for t in fake.tasks.values() if t["title"].startswith("T001")]

    def test_the_plan_roots_protected_globs_apply_to_the_repos_of_the_change(self):
        specs = self.run_with({"gate": {"protected": ["policy/*"]}})
        self.assertEqual(len(specs), 2, self.out)
        self.assertIn("policy/rules.md", specs[1])

    def test_without_the_declaration_the_same_change_passes(self):
        self.assertEqual(len(self.run_with(None)), 1, self.out)

    def test_the_repos_own_globs_still_apply_with_the_roots_added(self):
        base = guard.protected_patterns({"gate": {"protected": ["own/*"]}}, inherited=["policy/*"])
        self.assertIn("own/*", base)
        self.assertIn("policy/*", base)
        self.assertIn("flow.config.json", base)


# --- 1 (F2): the guard after the auditor -------------------------------------------------------

class QuickAudit(DoneCase):
    def setUp(self):
        super().setUp()
        self.admin = os.path.join(self.root, "proxima-admin")
        make_repo(self.admin, hook=False)
        write(self.admin, "AGENTS.md", "v1\n")
        self.before = guard.outside_snapshot([self.admin])

    def risky(self):
        self.make_repo(outside_before=self.before)
        self.write("src/auth/login.ts", "v2\n")

    def auditor(self, *effects, files=("src/auth/login.ts",)):
        approve = self.reviewer("APPROVED", files=files)  # a file the auditor edits is part of what changed

        def play():
            for effect in effects:
                effect()
            approve()
        return play

    def test_a_clean_audit_still_approves(self):
        self.risky()
        orca = _AuditOrca(on_start=self.auditor())
        code, _, _ = self.done(orca=orca, env=TERMINAL)
        self.assertEqual(code, 0, self.text())

    def test_an_auditor_that_writes_outside_its_worktree_never_gives_green(self):
        self.risky()
        orca = _AuditOrca(on_start=self.auditor(lambda: write(self.admin, "AGENTS.md", "audited!\n")))
        code, _, _ = self.done(orca=orca, env=TERMINAL)
        self.assertEqual(code, 1, self.text())
        self.assertNotIn("audit: APPROVED", self.text())
        self.assertIn("the auditor broke a rule", self.text())
        self.assertIn("AGENTS.md", self.text())
        self.assertIn("--accept-path", self.text())  # the explicit exit is named
        self.assertIn("audit guard", last_log(self.ws)["note"])
        self.assertEqual(self.audit_rounds(), 0)  # a breach is not a round of changes

    def test_an_auditor_that_edits_the_gate_config_never_gives_green(self):
        self.risky()
        orca = _AuditOrca(on_start=self.auditor(lambda: self.write("flow.config.json", '{"commands": {}}\n'),
                                                       files=("src/auth/login.ts", "flow.config.json")))
        code, _, _ = self.done(orca=orca, env=TERMINAL)
        self.assertEqual(code, 1, self.text())
        self.assertIn("the auditor changed flow.config.json", self.text())
        self.assertNotIn("audit: APPROVED", self.text())

    def test_the_breach_stays_red_on_the_next_done_until_reverted(self):
        self.risky()
        orca = _AuditOrca(on_start=self.auditor(lambda: write(self.admin, "AGENTS.md", "audited!\n")))
        self.assertEqual(self.done(orca=orca, env=TERMINAL)[0], 1)
        self.out.clear()
        code, _, orca2 = self.done(orca=_AuditOrca(), env=TERMINAL)  # the approval stands: no new audit
        self.assertEqual(code, 1, self.text())
        self.assertEqual(orca2.called("orchestration", "worker-start"), [])
        put(self.admin, "AGENTS.md", "v1\n")  # the owner reverts what the auditor wrote
        self.out.clear()
        self.assertEqual(self.done(orca=_AuditOrca(), env=TERMINAL)[0], 0, self.text())

    def test_naming_the_path_accepts_it_and_logs_it(self):
        self.risky()
        orca = _AuditOrca(on_start=self.auditor(lambda: write(self.admin, "AGENTS.md", "audited!\n")))
        self.assertEqual(self.done(orca=orca, env=TERMINAL)[0], 1)
        self.out.clear()
        agents = os.path.join(self.admin, "AGENTS.md")
        code, _, _ = self.done(orca=_AuditOrca(), env=TERMINAL, accept_paths=[agents])
        self.assertEqual(code, 0, self.text())
        self.assertIn(os.path.realpath(agents), last_log(self.ws)["guardAccepted"])


class ShipAudit(ShipCase):
    PLAN = "# Change: demo\n\n- [ ] T001 Add the api endpoint\n  - Repo: proxima-api\n  - Verification: `pnpm test`\n"

    def setUp(self):
        super().setUp()
        self.write_plan(self.PLAN)
        self.sibling = os.path.join(self.tmp.name, "proxima-qa")
        make_repo(self.sibling, hook=False)
        write(self.sibling, "AGENTS.md", "v1\n")
        run_git(self.sibling, "add", "-A")
        run_git(self.sibling, "commit", "-q", "-m", "chore: agents")
        self.watch("proxima-qa")
        self.api = self.wtpath("proxima-api")
        base = make_repo(self.api, hook=False)
        run_git(self.api, "update-ref", "refs/remotes/origin/develop", base)

    def fake(self, rounds):
        """`rounds`: for each audit, what the auditor does besides recording APPROVED, and the
        answer the owner gives to the gate it opens."""
        fake = FakeOrca(self.root, repos=("proxima-api", "proxima-qa"))
        original = fake._answer

        def answer(a):
            out = original(a)
            if a[:2] == ["repo", "list"]:
                for r in out["repos"]:
                    r["path"] = {"proxima-qa": self.sibling}.get(r["displayName"], r["path"])
            return out
        fake._answer = answer
        approve = self.approve_audit()
        queue = list(rounds)

        def on_audit():
            effect, answer_to = queue.pop(0)
            effect()
            approve()
            fake.auto_resolve = answer_to
        fake.on_audit = on_audit
        return fake

    def guard_gates(self, fake):
        return [g for g in fake.gates if "guard found the auditor" in g["question"]]

    def test_an_auditor_that_writes_outside_its_worktree_is_not_approved(self):
        fake = self.fake([(lambda: write(self.sibling, "AGENTS.md", "audited!\n"), "reject")])
        self.run_ship(fake, scripted_gate())
        [gate] = self.guard_gates(fake)
        self.assertEqual(gate["options"], '["retry-audit", "accept", "reject"]')
        self.assertIn("AGENTS.md", gate["question"])
        self.assertEqual(ship_state.load(self.state_file).audit_result, "rejected")

    def test_an_auditor_that_edits_the_gate_config_is_not_approved(self):
        fake = self.fake([(lambda: put(self.api, "flow.config.json", '{"commands": {}}\n'), "reject")])
        self.run_ship(fake, scripted_gate())
        [gate] = self.guard_gates(fake)
        self.assertIn("the auditor changed flow.config.json", gate["question"])
        self.assertEqual(ship_state.load(self.state_file).audit_result, "rejected")

    def test_a_clean_audit_is_approved_as_before(self):
        fake = self.fake([(lambda: None, "reject")])
        self.assertEqual(self.run_ship(fake, scripted_gate()), 0, self.out)
        self.assertEqual(self.guard_gates(fake), [])
        self.assertEqual(ship_state.load(self.state_file).audit_result, "approved")

    def test_accept_keeps_the_auditors_verdict_when_the_owner_says_it_is_not_its_write(self):
        fake = self.fake([(lambda: write(self.sibling, "AGENTS.md", "audited!\n"), "accept")])
        self.assertEqual(self.run_ship(fake, scripted_gate()), 0, self.out)
        self.assertEqual(len(self.guard_gates(fake)), 1)
        self.assertEqual(ship_state.load(self.state_file).audit_result, "approved")

    def test_a_re_audit_does_not_absorb_what_was_not_reverted(self):
        fake = self.fake([(lambda: write(self.sibling, "AGENTS.md", "audited!\n"), "retry-audit"),
                          (lambda: None, "reject")])
        self.run_ship(fake, scripted_gate())
        self.assertEqual(len(self.guard_gates(fake)), 2, self.out)  # still red the second time
        self.assertEqual(ship_state.load(self.state_file).audit_result, "rejected")

    def test_a_re_audit_after_reverting_it_is_approved(self):
        fake = self.fake([(lambda: write(self.sibling, "AGENTS.md", "audited!\n"), "retry-audit"),
                          (lambda: put(self.sibling, "AGENTS.md", "v1\n"), "reject")])
        self.assertEqual(self.run_ship(fake, scripted_gate()), 0, self.out)
        self.assertEqual(len(self.guard_gates(fake)), 1)
        self.assertEqual(ship_state.load(self.state_file).audit_result, "approved")

    def test_the_breach_is_in_the_gate_log(self):
        fake = self.fake([(lambda: write(self.sibling, "AGENTS.md", "audited!\n"), "reject")])
        self.run_ship(fake, scripted_gate())
        with open(gate_log.ship_log_path(self.state_file)) as fh:
            rows = [json.loads(line) for line in fh.read().splitlines()]
        [row] = [r for r in rows if r.get("kind") == "audit"]
        self.assertIn("AGENTS.md", row["guard"])


# --- 4 (R3) and 5 (F5): the CLI ---------------------------------------------------------------

def plans_tree(root):
    write(root, "flow.config.json", '{"plan": {"path": "plans/{change}/tasks.md"}}')
    for change, tid in (("alpha", "T001"), ("beta", "T002")):
        write(root, "plans/%s/tasks.md" % change,
              "# Change: %s\n## Why\nx\n---\n- [ ] %s probe\n  - Type: implementation\n  - Depends on: none\n"
              "  - Verification: `python3 -c \"pass\"`\n  - Acceptance:\n    - something\n\n" % (change, tid))


class VerifyPlanChange(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        plans_tree(self.tmp)

    def cli(self, *extra):
        return subprocess.run([sys.executable, REIN, "verify", self.tmp, "--plan", "--json", *extra],
                              capture_output=True, text=True, timeout=120)

    def test_change_selects_that_changes_tasks(self):
        for change, expected in (("alpha", ["T001"]), ("beta", ["T002"])):
            proc = self.cli("--change", change)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(sorted(json.loads(proc.stdout)["results"]), expected)

    def test_an_unknown_change_is_an_explicit_error_never_an_empty_green(self):
        proc = self.cli("--change", "nope")
        self.assertEqual(proc.returncode, 2, proc.stdout)
        report = json.loads(proc.stdout)
        self.assertIn("no plan at", report["error"])
        self.assertIn("nope", report["error"])
        self.assertEqual(report["results"], {})

    def test_the_text_output_says_so_too(self):
        proc = subprocess.run([sys.executable, REIN, "verify", self.tmp, "--plan", "--change", "nope"],
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("no plan at", proc.stdout)

    def test_no_change_named_says_to_name_one(self):
        proc = self.cli()
        self.assertEqual(proc.returncode, 2, proc.stdout)
        self.assertIn("--change", json.loads(proc.stdout)["error"])

    def test_a_flat_plan_still_verifies_without_a_change(self):
        flat = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, flat, True)
        write(flat, "tasks.md", "# Change: probe\n## Why\nx\n---\n- [ ] T009 probe\n  - Type: implementation\n"
                                "  - Depends on: none\n  - Verification: `python3 -c \"pass\"`\n"
                                "  - Acceptance:\n    - something\n\n")
        proc = subprocess.run([sys.executable, REIN, "verify", flat, "--plan", "--json"],
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(list(json.loads(proc.stdout)["results"]), ["T009"])


# --- 6c -----------------------------------------------------------------------------------------


class QuickBreachSurvivesAnEmptyDiff(DoneCase):
    """B3: undoing the local work does not settle what the auditor did elsewhere."""

    def test_the_kept_rejection_is_checked_when_nothing_changed_locally(self):
        admin = os.path.join(self.root, "proxima-admin")
        make_repo(admin, hook=False)
        put(admin, "app.py", "x = 1\n")
        before = guard.outside_snapshot([admin])
        self.make_repo(outside_before=before)
        self.write("src/auth/login.ts", "v2\n")
        put(admin, "app.py", "x = 2\n")  # a legitimate edit by the owner, accepted by name below
        approve = self.reviewer("APPROVED")

        def auditor():
            put(admin, "app.py", "x = 1\n")  # undoes it
            approve()
        code, _, _ = self.done(orca=_AuditOrca(on_start=auditor), env=TERMINAL,
                               accept_paths=[os.path.join(admin, "app.py")])
        self.assertEqual(code, 1, self.text())
        self.git("checkout", "--", "src/auth/login.ts")  # only the worker's local change goes back
        self.out.clear()
        code, _, _ = self.done(orca=_AuditOrca(), env=TERMINAL)
        self.assertEqual(code, 1, self.text())
        self.assertNotIn("nothing changed since the task started", self.text())
        self.assertIn("(audit)", self.text())
        put(admin, "app.py", "x = 2\n")  # the owner's edit restored: the rejection clears
        self.out.clear()
        self.assertEqual(self.done(orca=_AuditOrca(), env=TERMINAL, accept_paths=[os.path.join(admin, "app.py")])[0],
                         0, self.text())


class ShipAuditFrozenIgnoresOfOtherWorktrees(ShipCase):
    """B4: a worker's later `outsideIgnore` never narrows what the auditor is watched for."""

    PLAN = ("# Change: demo\n\n- [ ] T001 Add the api endpoint\n  - Repo: proxima-api\n"
            "  - Verification: `pnpm test`\n\n- [ ] T002 Add the admin screen\n  - Repo: proxima-admin\n"
            "  - Gate config: flow.config.json\n  - Verification: `pnpm test`\n")

    def test_an_ignore_the_worker_added_does_not_hide_the_auditors_write(self):
        self.write_plan(self.PLAN)
        for repo in ("proxima-api", "proxima-admin"):
            path = self.wtpath(repo)
            base = make_repo(path, hook=False)
            put(path, "app.py", "x = 0\n")
            run_git(path, "add", "-A")
            run_git(path, "commit", "-q", "--no-verify", "-m", "chore: app")
            base = run_git(path, "rev-parse", "HEAD").strip()
            run_git(path, "update-ref", "refs/remotes/origin/develop", base)
        admin = self.wtpath("proxima-admin")
        done = []

        def gates(p, timeout=None, **kw):
            if kw.get("tier") == "task" and p == admin and not done:
                done.append(1)
                put(admin, "flow.config.json", json.dumps({"commands": {"test": "echo ok"},
                                                          "gate": {"outsideIgnore": ["app.py"]}}))
                run_git(admin, "add", "-A")
                run_git(admin, "commit", "-q", "--no-verify", "-m", "chore: gate config")
            return 0, "ok"
        fake = FakeOrca(self.root, repos=("proxima-api", "proxima-admin"))
        approve = self.approve_audit()

        def on_audit():
            put(admin, "app.py", "x = 777\n")
            approve()
            fake.auto_resolve = "reject"
        fake.on_audit = on_audit
        self.run_ship(fake, gates)
        [gate] = [g for g in fake.gates if "guard found the auditor" in g["question"]]
        self.assertIn("app.py", gate["question"])
        self.assertEqual(ship_state.load(self.state_file).audit_result, "rejected")


if __name__ == "__main__":
    unittest.main()
