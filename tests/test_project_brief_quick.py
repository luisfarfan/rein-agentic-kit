"""Quick: the project brief in the agent's first message, and the class of its questions.

`rein quick ask "<class>: <question>"`: an operational question the project brief states exactly is
answered at once, in the agent's own output, and recorded as answered by the brief (never as a
decision of the owner). Every other question is recorded and waits for the owner, as it always did."""

from __future__ import annotations

import _state  # noqa: F401  (isolates the drivers' state home)
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "plugins", "rein", "lib"))

import project_brief as pb  # noqa: E402
import quick  # noqa: E402
import quick_inbox  # noqa: E402
from orca_client import OrcaClient  # noqa: E402
from test_quick_inbox import Case, Orca  # noqa: E402


class TestBrief(unittest.TestCase):
    def test_a_project_that_declares_nothing_leaves_the_message_as_it_was(self):
        self.assertEqual(quick.build_brief("x"), quick.build_brief("x", project_brief=[]))
        self.assertNotIn("Project brief", quick.build_brief("x"))

    def test_the_section_follows_the_task_and_the_agent_is_told_the_classes(self):
        lines = ["Project brief (x)", "Commands:", "- test: `make t`"]
        brief = quick.build_brief("arregla x", project_brief=lines)
        self.assertTrue(brief.startswith("arregla x\nIteramos juntos"))
        self.assertIn("\n".join(lines), brief)
        self.assertLess(brief.index("Iteramos juntos"), brief.index(lines[0]))
        self.assertLess(brief.index(lines[-1]), brief.index("Corre solo los tests afectados"))
        for word in ("operational", "scope", "product", "<clase>: <pregunta>"):
            self.assertIn(word, brief)


class Config:
    def write(self, case, commands):
        with open(os.path.join(case.ws, "flow.config.json"), "w") as fh:
            json.dump({"commands": commands}, fh)


class TestAsk(Case, Config):
    def ask(self, text):
        return quick_inbox.ask(self.ws, text, now=lambda: 50.0, say=self.out.append)

    def test_an_exact_declared_fact_is_answered_at_once_and_marked_as_the_briefs(self):
        self.write(self, {"test": "make test"})
        self.assertEqual(self.ask("operational: what is the test command?"), 0)
        [q] = self.record()["questions"]
        self.assertEqual(q["class"], "operational")
        self.assertIn("`make test`", q["answer"])
        self.assertEqual(q["auto"], {"source": "flow.config.json commands.test", "fact": "test"})
        self.assertEqual(q["answered_at"], 50.0)
        self.assertEqual(quick_inbox.open_questions(self.record()), [], "the owner has nothing to answer")
        self.assertIn("respondida desde el brief del proyecto (flow.config.json commands.test)", self.text())
        self.assertIn("el dueño no fue consultado", self.text())
        self.assertIn("`make test`", self.text())

    def test_the_brief_answer_is_not_an_owner_decision(self):
        self.write(self, {"test": "make test"})
        self.ask("operational: what is the test command?")
        self.ask("product: REST or GraphQL?")
        quick_inbox.answer(self.ws, "REST", OrcaClient(executable="ORCA", runner=Orca()), now=lambda: 60.0,
                           say=self.out.append)
        decisions = quick.owner_decisions(self.record())
        self.assertEqual([(d["question"], d["answer"]) for d in decisions], [("product: REST or GraphQL?", "REST")])

    def test_an_operational_question_the_brief_does_not_settle_is_the_owners(self):
        self.write(self, {"test": "make test"})
        for text in ("operational: what is the build command?", "operational: why does make test hang?"):
            self.setUp()
            self.write(self, {"test": "make test"})
            self.assertEqual(self.ask(text), 0)
            [q] = self.record()["questions"]
            self.assertEqual((q["answer"], q["class"]), (None, "operational"), text)
            self.assertNotIn("auto", q)
            self.assertIn("registrada", self.text())

    def test_scope_and_product_are_never_answered_from_the_brief(self):
        self.write(self, {"test": "make test"})
        for text in ("scope: what is the test command?", "product: what is the test command?"):
            self.setUp()
            self.write(self, {"test": "make test"})
            self.ask(text)
            [q] = self.record()["questions"]
            self.assertIsNone(q["answer"], text)
            self.assertEqual(q["class"], text.split(":")[0])

    def test_an_unclassified_question_is_recorded_exactly_as_before(self):
        self.write(self, {"test": "make test"})
        self.assertEqual(self.ask("what is the test command?"), 0)
        self.assertEqual(self.record()["questions"], [{"id": "q1", "text": "what is the test command?",
                                                       "asked_at": 50.0, "answer": None, "answered_at": None}])
        self.assertIn("pregunta q1 registrada: el orquestador avisa al dueño. Detente y espera su respuesta",
                      self.text())

    def test_without_a_declared_command_it_goes_to_the_owner(self):
        self.ask("operational: what is the test command?")
        [q] = self.record()["questions"]
        self.assertIsNone(q["answer"])


if __name__ == "__main__":
    unittest.main()
