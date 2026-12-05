"""Ship: the standing project brief in every dispatch, and the class of a worker's question.

The brief itself is project_brief.py's (tests/test_project_brief.py). Here: the driver carries it
into the task spec, the resend and the audit spec; an operational question the brief answers
exactly is answered from it, and every other question is the owner's, as it always was."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import unittest

from test_ship import PLAN, Drained, FakeOrca, ShipCase, scripted_gate  # sets sys.path
import project_brief as pb  # noqa: E402
import run_events  # noqa: E402
import ship  # noqa: E402
import ship_decide as sd  # noqa: E402
import ship_state as ss  # noqa: E402


class BriefOrca(FakeOrca):
    """A FakeOrca whose repos live in real folders (`paths`), so the driver can read their config."""
    paths: dict = {}

    def _answer(self, a):
        result = super()._answer(a)
        if a[0] == "repo":
            for repo in result["repos"]:
                repo["path"] = self.paths.get(repo["displayName"], repo["path"])
        return result


class BriefCase(ShipCase):
    def setUp(self):
        super().setUp()
        self.write_plan(PLAN.split("- [ ] T002")[0])  # T001 only
        self.api = os.path.join(self.tmp.name, "repos", "proxima-api")
        self.admin = os.path.join(self.tmp.name, "repos", "proxima-admin")
        for path in (self.api, self.admin):
            os.makedirs(path)
        with open(os.path.join(self.api, "flow.config.json"), "w", encoding="utf-8") as fh:
            json.dump({"commands": {"test": "pnpm test", "testOne": "pnpm test -- {target}", "lint": "pnpm lint"}}, fh)
        with open(os.path.join(self.api, "AGENTS.md"), "w", encoding="utf-8") as fh:
            fh.write("rules\n")
        for path in (self.api, self.admin):  # real checkouts: the guard watches them
            self.git(path, "init", "-q", "-b", "main")
            self.git(path, "add", "-A")
            self.git(path, "commit", "-q", "--allow-empty", "-m", "init")
        self.events = os.path.join(self.tmp.name, "events")  # this test's own: the module-wide one is shared
        saved = os.environ.get("REIN_EVENTS_DIR")
        os.environ["REIN_EVENTS_DIR"] = self.events
        self.addCleanup(lambda: os.environ.__setitem__("REIN_EVENTS_DIR", saved) if saved is not None
                        else os.environ.pop("REIN_EVENTS_DIR", None))

    @staticmethod
    def git(path, *args):
        subprocess.run(["git", "-C", path, *args], check=True, capture_output=True,
                       env=dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
                                GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t"))

    def fake(self, **kw):
        fake = BriefOrca(self.root, **kw)
        fake.paths = {"proxima-api": self.api, "proxima-admin": self.admin}
        return fake

    @staticmethod
    def ask(text, kind="question"):
        def deliver(f):
            did = next(iter(f.dispatches))
            return [{"id": "msg_q", "type": kind, "from_handle": "term_" + did, "subject": "?", "body": text,
                     "payload": json.dumps({"dispatchId": did})}]
        return deliver

    def run_with_question(self, text, kind="question"):
        fake = self.fake(autocomplete=False)
        fake.pending = [self.ask(text, kind), lambda f: []]
        with self.assertRaises(Drained):
            self.run_ship(fake, scripted_gate())
        return fake

    def fresh(self):
        """Another run in the same project. Never `setUp()` again: it would stack its patches of the
        module (ShipCase saves what it replaces), and the second restore would leave them in place."""
        shutil.rmtree(os.path.join(self.root, ".rein"), ignore_errors=True)
        shutil.rmtree(self.events, ignore_errors=True)

    def state(self):
        return ss.load(self.state_file)

    def run_event_lines(self):
        out = []
        for name in sorted(os.listdir(self.events)) if os.path.isdir(self.events) else []:
            with open(os.path.join(self.events, name), encoding="utf-8") as fh:
                out += [json.loads(line) for line in fh if line.strip()]
        return out


class TestTheSpecCarriesTheBrief(BriefCase):
    def test_a_dispatch_carries_the_brief_of_its_repo(self):
        fake = self.fake()
        fake.on_audit = self.approve_audit()
        self.run_ship(fake, scripted_gate())
        spec = next(t["spec"] for t in fake.tasks.values() if "Task T001" in t["spec"])
        self.assertIn(pb.HEADER, spec)
        self.assertIn("- test: `pnpm test` [flow.config.json]", spec)
        self.assertIn("- lint: `pnpm lint`", spec)
        self.assertIn("Rule files (binding; read them before editing): AGENTS.md", spec)
        self.assertLess(spec.index(pb.HEADER), spec.index("Task T001"))

    def test_the_audit_brief_carries_it_per_checkout(self):
        fake = self.fake()
        fake.on_audit = self.approve_audit()
        self.run_ship(fake, scripted_gate())
        audit = next(t["spec"] for t in fake.tasks.values() if "rein-audit" in t["spec"])
        self.assertIn("  " + pb.HEADER, audit)
        self.assertIn("  - test: `pnpm test`", audit)

    def test_a_spec_is_the_same_each_time_it_is_built(self):
        fake = self.fake()
        fake.on_audit = self.approve_audit()
        self.run_ship(fake, scripted_gate())
        spec = next(t["spec"] for t in fake.tasks.values() if "Task T001" in t["spec"])
        brief = spec[spec.index(pb.HEADER):spec.index("\n\nTask T001")]
        self.assertEqual(brief.split("\n"), pb.render(pb.gather(self.api, "origin/develop", [], "origin/develop",
                                                                "the repo's worktreeBaseRef in Orca")))

    def test_the_driver_says_which_rule_files_will_not_reach_workers(self):
        subprocess.run(["git", "-C", self.api, "init", "-q", "-b", "main"], check=True)
        with open(os.path.join(self.api, "CLAUDE.local.md"), "w", encoding="utf-8") as fh:
            fh.write("mine\n")
        fake = self.fake()
        fake.on_audit = self.approve_audit()
        self.run_ship(fake, scripted_gate())
        self.assertEqual(self.out.count("will NOT reach workers"), 1, self.out)
        self.assertIn("CLAUDE.local.md", self.out)
        spec = next(t["spec"] for t in fake.tasks.values() if "Task T001" in t["spec"])
        self.assertIn("Not in your worktree", spec)


def running_state(**state_kw):
    state = ss.ShipState(change="demo", plan_path="p.md", **state_kw)
    state.tasks["T001"] = ss.TaskState(id="T001", repo="r", deps=[], human_review=False, verification="x",
                                       type="implementation", status="running", dispatch_id="d1")
    return state


class TestNoFactsNoSection(unittest.TestCase):
    def task(self):
        return ss.TaskState(id="T001", repo="proxima-api", deps=[], human_review=False,
                            verification="pnpm test", type="implementation")

    def test_without_a_brief_the_spec_is_what_it_always_was(self):
        plain = ship.build_task_spec(self.task(), {"tasks": []})
        self.assertEqual(plain, ship.build_task_spec(self.task(), {"tasks": []}, project_brief=[]))
        self.assertEqual(plain, ship.build_task_spec(self.task(), {"tasks": []}, project_brief=pb.render({})))
        self.assertNotIn("Project brief", plain)
        self.assertTrue(plain.startswith(ship.WORKER_PREAMBLE + "\n\nTask T001"))

    def test_the_audit_spec_has_no_section_for_a_checkout_that_declares_nothing(self):
        spec = ship.build_audit_spec({"tasks": []}, {"/wt": ["a.py"]}, "profile", "/wt", "demo",
                                     project_briefs={"/wt": []})
        self.assertEqual(spec, ship.build_audit_spec({"tasks": []}, {"/wt": ["a.py"]}, "profile", "/wt", "demo"))

    def test_the_worker_is_told_the_three_classes(self):
        for word in ("operational", "scope", "product", "<class>: <text>"):
            self.assertIn(word, ship.WORKER_PREAMBLE)


class TestOperationalQuestions(BriefCase):
    def test_an_exact_declared_fact_is_answered_from_the_brief_and_the_owner_is_not_asked(self):
        fake = self.run_with_question("operational: What is the test command?")
        self.assertEqual(len(fake.replies), 1)
        self.assertEqual(fake.replies[0][0], "msg_q")
        self.assertIn("`pnpm test`", fake.replies[0][1])
        self.assertIn("flow.config.json commands.test", fake.replies[0][1])
        self.assertEqual(fake.gates, [], "no gate: the owner was not asked")
        self.assertEqual(self.state().tasks["T001"].status, "running")
        self.assertIn("answered an operational question from the project brief (test: flow.config.json commands.test)",
                      self.out)

    def test_the_auto_answer_is_recorded_with_its_class_and_fact_but_no_text(self):
        self.run_with_question("operational: how do I run one test?")
        found = [e for e in self.run_event_lines() if e.get("event") == "question"]
        self.assertEqual([(e["kind"], e["class"], e["auto"], e["fact"]) for e in found],
                         [("question", "operational", True, "testOne")])
        self.assertNotIn("pnpm", json.dumps(found))

    def test_an_operational_question_the_brief_does_not_settle_goes_to_the_owner(self):
        for text in ("operational: the build command?",           # not declared
                     "operational: what is the test command for the admin package?",  # more than the fact
                     "operational: why does pnpm fail with ERR_PNPM?"):
            self.fresh()
            fake = self.run_with_question(text)
            self.assertEqual(fake.replies, [], text)
            self.assertEqual([g["question"] for g in fake.gates], [text])
            self.assertEqual(self.state().tasks["T001"].status, "gated")

    def test_scope_and_product_questions_are_never_answered_from_the_brief(self):
        for text in ("scope: what is the test command?", "product: what is the test command?"):
            self.fresh()
            fake = self.run_with_question(text)
            self.assertEqual(fake.replies, [], text)
            self.assertEqual([g["question"] for g in fake.gates], [text])

    def test_an_unclassified_question_is_exactly_what_it_was(self):
        for text in ("What is the test command?", "REST or GraphQL?", "urgent: what is the test command"):
            self.fresh()
            fake = self.run_with_question(text)
            self.assertEqual(fake.replies, [], text)
            self.assertEqual([(g["question"], g["options"]) for g in fake.gates], [(text, "")], text)
            state = self.state()
            self.assertEqual(state.tasks["T001"].status, "gated")
            self.assertNotIn("qclass", list(state.gates.values())[0])
            self.assertEqual(state.pending_gates, [])

    def test_an_escalation_is_never_answered_from_the_brief(self):
        fake = self.run_with_question("operational: what is the test command?", kind="escalation")
        self.assertEqual(fake.replies, [])
        self.assertEqual(len(fake.gates), 1)

    def test_a_lookup_that_raises_is_a_question_for_the_owner(self):
        saved = pb.lookup
        pb.lookup = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
        self.addCleanup(setattr, pb, "lookup", saved)
        fake = self.run_with_question("operational: what is the test command?")
        self.assertEqual(fake.replies, [])
        self.assertEqual(len(fake.gates), 1)
        self.assertIn("the owner is asked instead", self.out)


class TestTheClassIsRecorded(BriefCase):
    def test_a_classified_question_records_its_class_in_the_event_the_gate_and_the_decision(self):
        fake = self.run_with_question("product: REST or GraphQL?")
        self.assertEqual(len(fake.gates), 1)
        gate = list(self.state().gates.values())[0]
        self.assertEqual(gate["qclass"], "product")
        events = [e for e in self.run_event_lines() if e.get("event") == "question"]
        self.assertEqual([(e["kind"], e["class"], "auto" in e) for e in events], [("question", "product", False)])

    def test_an_unclassified_question_is_counted_as_such(self):
        self.run_with_question("REST or GraphQL?")
        events = [e for e in self.run_event_lines() if e.get("event") == "question"]
        self.assertEqual([e["class"] for e in events], ["unclassified"])

    def test_the_owners_answer_keeps_the_class(self):
        fake = self.fake(autocomplete=False)
        fake.pending = [self.ask("scope: is the admin in?"), lambda f: [], lambda f: []]
        fake.auto_resolve = "yes"
        with self.assertRaises(Drained):
            self.run_ship(fake, scripted_gate())
        decisions = [d for d in self.state().owner_decisions if d["kind"] == "question"]
        self.assertEqual([(d["question"], d["answer"], d["class"]) for d in decisions],
                         [("scope: is the admin in?", "yes", "scope")])

    def test_the_audit_question_is_asked_of_the_owner_whatever_it_says(self):
        old = running_state(audit_dispatch="da", phase="auditing")
        new, actions = sd.decide(old, sd.Question("da", "m1", "operational: what is the test command?", "operational",
                                                  "reply", "src", "test"), sd.ShipConfig())
        self.assertFalse([a for a in actions if isinstance(a, sd.Relay)])
        self.assertEqual(new.pending_gates[0]["qclass"], "operational")


class TestDecide(unittest.TestCase):
    def running(self):
        return running_state()

    def test_an_auto_reply_relays_and_keeps_the_task_running(self):
        new, actions = sd.decide(self.running(), sd.Question("d1", "m1", "operational: ...", "operational",
                                                             "the answer", "src", "test"), sd.ShipConfig())
        self.assertEqual([a for a in actions if isinstance(a, sd.Relay)], [sd.Relay("m1", "the answer")])
        self.assertEqual(new.tasks["T001"].status, "running")
        self.assertEqual(new.pending_gates, [])

    def test_a_question_without_a_reply_opens_the_same_gate_as_before(self):
        plain, _ = sd.decide(self.running(), sd.Question("d1", "m1", "hi?"), sd.ShipConfig())
        self.assertEqual(plain.pending_gates, [{"task_id": "T001", "question": "hi?", "options": [], "kind": "question",
                                                "message_id": "m1", "audit": ""}])
        self.assertEqual(plain.tasks["T001"].status, "gated")

    def test_the_auto_answer_is_one_event_with_the_fact(self):
        old = self.running()
        event = sd.Question("d1", "m1", "operational: x", "operational", "a", "s", "lint")
        new, _ = sd.decide(old, event, sd.ShipConfig())
        self.assertEqual(run_events.of(old, event, new, 5.0),
                         [{"event": "question", "kind": "question", "class": "operational", "auto": True,
                           "fact": "lint"}])
        odd = sd.Question("d1", "m1", "operational: x", "operational", "a", "s", "/etc/passwd")
        self.assertEqual(run_events.of(old, odd, new, 5.0)[0]["fact"], "other")


if __name__ == "__main__":
    unittest.main()
