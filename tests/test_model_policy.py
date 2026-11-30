"""Model choice per responsibility, and checks that fail without spending a worker."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest

LIB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "plugins", "rein", "lib")
sys.path.insert(0, LIB)

import quick  # noqa: E402
import quota  # noqa: E402
import ship  # noqa: E402
import ship_decide as sd  # noqa: E402
import ship_state as ss  # noqa: E402

OK = {"claude": {"session": 10.0, "weekly": 10.0}, "codex": {"session": 5.0, "weekly": 5.0}}
BUSY = {"claude": {"session": 10.0, "weekly": 70.0}, "codex": {"session": 5.0, "weekly": 5.0}}
CFG = sd.ShipConfig()
INFRA = "test [failed] exit=1 $ pytest\nE  ConnectionRefusedError: Connection refused"


def config(**models):
    return sd.ShipConfig.from_flow_config({"ship": {"models": models}})


def state_of(**kw):
    values = dict(id="1", repo="a", deps=[], human_review=False, verification="", type="implementation")
    values.update(kw)
    state = ss.ShipState(change="c", plan_path="p.md")
    state.tasks["1"] = ss.TaskState(**values)
    return state


def dispatched(state, cfg, limits=OK):
    _, actions = sd.decide(state, sd.Tick(10_000.0, limits), cfg)
    [found] = [a for a in actions if isinstance(a, sd.Dispatch)]
    return found.agent, found.model


class ModelsConfig(unittest.TestCase):
    def test_absent_keeps_the_built_in_routing(self):
        cfg = sd.ShipConfig.from_flow_config({"ship": {}})
        self.assertEqual((cfg.models, cfg.models_errors), ({}, []))
        self.assertEqual(dispatched(state_of(), cfg), quota.SONNET)
        self.assertEqual(sd.audit_model(["src/auth/x.py"], ["codex"], cfg, OK), quota.OPUS)

    def test_anything_malformed_is_an_error_never_a_fallback(self):
        for bad in ([], "claude/opus", {"implement": []}, {"implement": "codex/x"}, {"implement": ["codex"]},
                    {"implement": [3]}, {"implement": ["nobody/x"]}, {"implment": ["codex/x"]}):
            cfg = sd.ShipConfig.from_flow_config({"ship": {"models": bad}})
            self.assertTrue(cfg.models_errors, bad)

    def test_a_comment_key_and_case_are_accepted(self):
        models, problems = quota.parse_models({"$comment": "x", "audit": ["Codex/m", "codex/m"]})
        self.assertEqual((models, problems), ({"audit": [("codex", "m")]}, []))


class Implementers(unittest.TestCase):
    def test_the_preferred_order_and_the_claude_reserve(self):
        cfg = config(implement=["claude/haiku", "codex/mini"])
        self.assertEqual(dispatched(state_of(), cfg), ("claude", "haiku"))
        self.assertEqual(dispatched(state_of(), cfg, BUSY), ("codex", "mini"))

    def test_a_claude_only_list_never_starts_another_provider(self):
        self.assertEqual(dispatched(state_of(), config(implement=["claude/sonnet"]), BUSY), quota.SONNET)

    def test_the_owner_choice_wins(self):
        cfg = config(implement=["claude/haiku"], escalate=["claude/opus"])
        cfg.override = ("codex", "mine")
        self.assertEqual(dispatched(state_of(code_reds=5), cfg), ("codex", "mine"))


class Escalation(unittest.TestCase):
    CFG = config(escalate=["claude/opus"])

    def test_only_repeated_code_failures_escalate(self):
        self.assertEqual(dispatched(state_of(code_reds=1), self.CFG), quota.SONNET)
        self.assertEqual(dispatched(state_of(code_reds=2), self.CFG), quota.OPUS)
        self.assertEqual(dispatched(state_of(code_reds=9), CFG), quota.SONNET, "opt-in")

    def test_it_needs_measured_capacity(self):
        limits = {"claude": {"session": 95.0, "weekly": 10.0}, "codex": OK["codex"]}
        self.assertEqual(dispatched(state_of(code_reds=2), self.CFG, limits), quota.CODEX)

    def test_what_counts_as_a_code_failure(self):
        cases = (("test [failed] exit=1 $ pytest\nassert 1 == 2", 1),
                 ("the task wrote outside its worktree: x", 0), ("worker failed", 0))
        for reason, count in cases:
            new, _ = sd.decide(state_of(status="gating"), sd.GateVerdict("1", 1, reason), self.CFG)
            self.assertEqual(new.tasks["1"].code_reds, count, reason)


class Auditors(unittest.TestCase):
    def test_risky_and_normal_audits_use_their_own_lists(self):
        cfg = config(audit=["codex/mini", "claude/sonnet"], auditRisky=["claude/opus"])
        self.assertEqual(sd.audit_model(["src/auth/x.py"], ["codex"], cfg, OK), quota.OPUS)
        self.assertEqual(sd.audit_model(["x.py"], ["claude"], cfg, OK), ("codex", "mini"))
        self.assertEqual(sd.audit_model(["x.py"], ["codex"], cfg, OK), quota.SONNET, "prefers a fresh provider")
        self.assertEqual(sd.audit_model(["src/auth/x.py"], ["claude"], cfg, OK, reaudit=True), ("codex", "mini"))

    def test_an_audit_only_list_is_a_restriction_for_risky_changes_too(self):
        cfg = config(audit=["codex/mini"])
        self.assertEqual(sd.audit_model(["src/auth/x.py"], ["claude"], cfg, OK), ("codex", "mini"))

    def test_exclusions_and_unavailable_claude_still_apply(self):
        cfg = config(audit=["codex/mini"], auditRisky=["claude/opus"])
        self.assertEqual(sd.audit_model(["src/auth/x.py"], [], cfg, OK, exclude=["claude"]), ("codex", "mini"))
        self.assertEqual(sd.audit_model(["x.py"], [], cfg, OK, exclude=["codex"]), ("", ""))

    def test_quick_uses_the_configured_reviewers(self):
        self.assertEqual(quick.reviewer(OK), quota.OPUS)
        models = {"auditRisky": [("codex", "big")], "audit": [("claude", "sonnet")]}
        self.assertEqual(quick.reviewer(OK, 90.0, models), ("codex", "big"))
        self.assertIsNone(quick.reviewer({}, 90.0, models))


class BlockedChecks(unittest.TestCase):
    def gated(self, code=126, reason="no docker"):
        state = state_of(status="gating", dispatch_id="d1", attempts=1, agent="claude")
        return sd.decide(state, sd.GateVerdict("1", code, reason, "d1"), CFG)

    def answer(self, resolution):
        state, _ = self.gated()
        state.pending_gates = []
        state.gates["g"] = {"task_id": "1", "kind": "task_gate", "message_id": ""}
        return sd.decide(state, sd.GateResolved("g", resolution), CFG)

    def test_neither_an_unrunnable_check_nor_infrastructure_starts_a_worker(self):
        for code, reason in ((126, "no docker"), (1, INFRA)):
            new, actions = self.gated(code, reason)
            [gate] = actions
            self.assertEqual((gate.kind, gate.options), ("task_gate", ["retry", "fix", "skip"]))
            task = new.tasks["1"]
            self.assertEqual((task.status, task.attempts, task.dispatch_id, task.code_reds),
                             ("gated", 1, "d1", 0))

    def test_a_deterministic_red_beside_infrastructure_is_the_code(self):
        new, actions = self.gated(1, "lint [failed] exit=1 $ ruff\n" + INFRA)
        self.assertEqual(new.tasks["1"].status, "pending")
        self.assertFalse([a for a in actions if isinstance(a, sd.OpenGate)])

    def test_retry_runs_only_the_check_of_the_same_attempt(self):
        new, actions = self.answer("retry")
        self.assertEqual(actions, [sd.RunGate("1", True)])
        task = new.tasks["1"]
        self.assertEqual((task.status, task.dispatch_id, task.attempts, task.check_blocked),
                         ("gating", "d1", 1, ""))

    def test_fix_is_the_only_answer_that_starts_a_worker(self):
        new, actions = self.answer("fix")
        self.assertIn(sd.Release("d1"), actions)
        task = new.tasks["1"]
        self.assertEqual((task.status, task.last_failure, task.check_blocked), ("pending", "no docker", ""))
        new, _ = self.answer("skip")
        self.assertEqual(new.tasks["1"].status, "failed")

    def test_silence_or_an_unknown_answer_changes_nothing(self):
        new, actions = self.answer("approve")
        self.assertEqual((new.tasks["1"].status, actions, list(new.gates)), ("gated", [], ["g"]))

    def test_a_question_lost_in_a_restart_is_asked_again_not_turned_into_a_worker(self):
        state, _ = self.gated()
        state.pending_gates = []
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "state.json")
            ss.save(state, path)
            driver = ship._Driver.__new__(ship._Driver)
            driver.state, driver.save, driver.say = ss.load(path), lambda: None, lambda text: None
            driver.requeue_orphans()
        [gate] = driver.state.pending_gates
        self.assertEqual((gate["kind"], gate["options"]), ("task_gate", ["retry", "fix", "skip"]))
        self.assertIn("no docker", gate["question"])


if __name__ == "__main__":
    unittest.main()
