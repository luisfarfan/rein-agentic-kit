"""Model choice per responsibility, and checks that fail without spending a worker."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

LIB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "plugins", "rein", "lib")
sys.path.insert(0, LIB)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import failure_triage as triage  # noqa: E402
import gate_execution as execution  # noqa: E402
import quick  # noqa: E402
import quick_driver  # noqa: E402
import quota  # noqa: E402
import ship  # noqa: E402
import ship_decide as sd  # noqa: E402
import ship_state as ss  # noqa: E402
from test_ship_hunt import PLAN, FakeOrca, ShipCase, _flag, scripted_gate  # noqa: E402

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
        self.assertEqual(dispatched(state_of(code_reds=5, failing=['x']), cfg), ("codex", "mine"))


class Escalation(unittest.TestCase):
    CFG = config(escalate=["claude/opus"])

    def test_only_repeated_code_failures_escalate(self):
        self.assertEqual(dispatched(state_of(code_reds=1, failing=['x']), self.CFG), quota.SONNET)
        self.assertEqual(dispatched(state_of(code_reds=2, failing=['x']), self.CFG), quota.OPUS)
        self.assertEqual(dispatched(state_of(code_reds=9, failing=['x']), CFG), quota.SONNET, "opt-in")

    def test_it_needs_measured_capacity(self):
        limits = {"claude": {"session": 95.0, "weekly": 10.0}, "codex": OK["codex"]}
        self.assertEqual(dispatched(state_of(code_reds=2, failing=['x']), self.CFG, limits), quota.CODEX)

    def test_what_counts_as_a_code_failure(self):
        for checks, count in ((["code"], 1), (["infra", "code"], 1), (["code", "policy"], 0),
                              (["timeout"], 0), (["unproven"], 0), ([], 0)):
            new, _ = sd.decide(state_of(status="gating"),
                               sd.GateVerdict("1", 1, "test [failed] exit=1", checks=checks,
                                              defects=["x"] * ("code" in checks)), self.CFG)
            self.assertEqual((new.tasks["1"].status, new.tasks["1"].code_reds), ("pending", count), checks)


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

    def test_a_risky_only_list_never_falls_back_to_the_built_in_reviewers(self):
        hot = {"claude": {"session": 95.0, "weekly": 95.0}, "codex": OK["codex"]}
        cfg = config(auditRisky=["claude/opus"])
        self.assertEqual(sd.audit_model(["src/auth/x.py"], [], cfg, hot), ("", ""))
        state = state_of(status="done")
        state.phase = "auditing"
        _, [gate] = sd.decide(state, sd.ChangesComputed(["src/auth/x.py"], hot), cfg)
        self.assertEqual(gate.kind, "setup")
        self.assertIn("ship.models", gate.question)

    def test_a_reload_error_never_starts_an_audit(self):
        cfg = config(audit=["codex/m"])
        cfg.models_errors = ["ship.models.audit: bad"]
        state = state_of(status="done")
        state.phase = "auditing"
        _, [gate] = sd.decide(state, sd.ChangesComputed(["x.py"], OK), cfg)
        self.assertEqual((gate.kind, "ship.models.audit: bad" in gate.question), ("setup", True))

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

    def test_each_failed_check_is_judged_on_its_own(self):
        infra = "E  ConnectionRefusedError: Connection refused"
        for slot, outcome, text, want in (
                ("test", "failed", infra, "infra"), ("test", "failed", "assert 1 == 2", "code"),
                ("test", "failed", infra + "\nTypeError: x", "unclear"),
                ("test", "failed", "AssertionError: health: Connection refused", "infra"),
                ("lint", "failed", infra, "infra"), ("test", "timeout", infra, "timeout"),
                ("test", "not_invocable", "", "blocked"), ("test", "proves_nothing", "", "unproven"),
                ("verification", "failed", "AssertionError: request timed out after 5s", "code")):
            self.assertEqual(triage.check_kind(slot, outcome, text.splitlines()), want, (slot, outcome, text))
        self.assertEqual(triage.check_kind("test", "failed", ["Expected: 1"], ["redis ECONNREFUSED"]), "unclear")
        self.assertEqual(triage.check_kind("test", "failed", [], [infra]), "infra")
        self.assertTrue(triage.is_blocked(INFRA), "no structured result: only the text is left")
        self.assertFalse(triage.is_blocked("render failed: Connection refused", []), "a parsed report, no red slot")
        for checks, asks in ((["infra"], True), (["infra", "timeout"], True), (["infra", "blocked"], True),
                             (["unclear"], True), (["timeout"], False), (["unproven"], False),
                             (["infra", "code"], False), (["infra", "policy"], False)):
            self.assertEqual(triage.is_blocked(INFRA, checks), asks, checks)

    def test_output_never_stands_for_another_check(self):
        infra = "E  ConnectionRefusedError: Connection refused"
        for noise in ("unit [failed] exit=1", "test [failed] exit=1 $ pytest", "lint [failed] exit=1 $ ruff"):
            out = json.dumps({"report": {"results": {"test": {
                "slot": "test", "outcome": "failed", "exitCode": 1, "command": "x",
                "errorLines": [noise, infra]}}}, "decision": {}})
            checks = ship.red_checks(out)
            self.assertEqual(checks, ["infra"], noise)
            new, [gate] = sd.decide(state_of(status="gating", dispatch_id="d1", rechecked=True),
                                    sd.GateVerdict("1", 1, ship.failure_detail(out), "d1", checks=checks), CFG)
            self.assertEqual((gate.kind, new.tasks["1"].code_reds), ("task_gate", 0), noise)
        self.assertEqual(ship.red_checks("not json"), ["unreadable"])

    def test_a_verification_reports_its_structured_outcome(self):
        with tempfile.TemporaryDirectory() as root:
            for command, timeout, want in (("sleep 5", 0.5, "timeout"), ("echo timed out after 5s; exit 2", 20, "failed"),
                                           ("sh -c 'exit 5' pytest", 20, "proves_nothing"),
                                           ("echo collected 0 items", 20, "proves_nothing")):
                result = {}
                code, _ = ship.run_task_verification(command, root, timeout, result=result)
                self.assertEqual((code, result["outcome"]), (1, want), command)

    def test_a_hung_check_is_a_blocked_check_not_a_worker_timeout(self):
        state = state_of(status="gating", dispatch_id="d1", started_at=1.0)
        new, actions = sd.decide(state, sd.Tick(10_000.0, OK), CFG)
        self.assertEqual([a.kind for a in actions], ["task_gate"])
        self.assertTrue(new.tasks["1"].check_blocked)

    def test_a_setup_gate_of_an_earlier_rein_reruns_the_check(self):
        state = state_of(status="gated", dispatch_id="d1")
        state.gates["g"] = {"task_id": "1", "kind": "setup", "message_id": ""}
        new, actions = sd.decide(state, sd.GateResolved("g", "retry"), CFG)
        self.assertEqual((actions, new.tasks["1"].status), ([sd.RunGate("1", True)], "gating"))

    def test_a_rerun_waits_for_the_cancelled_check_to_exit(self):
        pool, release, started = ship.GatePool(), threading.Event(), threading.Event()
        key, active, most = ("task", "1", "d1"), [0], [0]

        def job(name, wait):
            def run(cancel):
                active[0] += 1
                most[0] = max(most[0], active[0])
                if wait:
                    started.set()
                    release.wait(5)
                active[0] -= 1
                return name
            return run
        self.assertTrue(pool.submit(key, job("old", True)))
        self.assertTrue(started.wait(5))
        self.assertFalse(pool.submit(key, job("duplicate", False)))
        pool.cancel(key)
        self.assertTrue(pool.submit(key, job("new", False)))
        release.set()
        deadline = time.monotonic() + 5
        landed = []
        while not landed and time.monotonic() < deadline:  # the cancelled job wakes the driver too
            pool.wait(0.1)
            landed = pool.results()
        self.assertEqual((landed, most[0]), ([(key, "new")], 1))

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


class Launches(unittest.TestCase):
    def test_only_the_list_of_that_launch_counts(self):
        sonnet = [["claude", "sonnet"]]  # as a saved state holds it
        for allowed, agent, model, ok in (
                (sonnet, "claude", "claude-sonnet-5-5", True), (sonnet, "claude", "", True),
                (sonnet, "claude", "opus", False), (sonnet, "", "", False),
                ([["claude", "claude-opus-5-5"]], "claude", "opus", True),
                ([["claude", "claude-opus-5-5"]], "claude", "claude-opus-4-8", False),
                ([["codex", "gpt"]], "codex", "gpt-9-max", False), ([], "antigravity", "x", True)):
            self.assertEqual(quota.authorized(allowed, agent, model), ok, (allowed, agent, model))

    def test_each_launch_carries_the_list_it_was_chosen_from(self):
        cfg = config(implement=["codex/m"], escalate=["codex/m", "claude/opus"])

        def carried(state, event, cfg):
            before = [list(state.tasks["1"].allowed), list(state.audit_allowed)]
            new, actions = sd.decide(state, event, cfg)
            self.assertEqual([new.tasks["1"].allowed, new.audit_allowed], before, "only the driver saves them")
            return next(a.allowed for a in actions if isinstance(a, (sd.Dispatch, sd.StartAudit)))
        tick = sd.Tick(10_000.0, OK)
        self.assertEqual(carried(state_of(), tick, cfg), [["codex", "m"]])
        self.assertEqual(carried(state_of(code_reds=2, failing=['x']), tick, cfg), [["codex", "m"], ["claude", "opus"]])
        cfg.override = ("codex", "mine")
        self.assertEqual(carried(state_of(allowed=[["x", "y"]]), tick, cfg), [])
        state = state_of(status="done")
        state.phase = "auditing"
        self.assertEqual(carried(state, sd.ChangesComputed(["x.py"], OK), config(audit=["codex/m"])),
                         [["codex", "m"]])

    def test_a_retry_judges_the_earlier_start_by_its_own_list(self):
        for launch, refused in (({"agent": "codex", "model": "m"}, False),
                                ({"agent": "claude", "model": "opus"}, True)):
            for allowed in ([["claude", "opus"]], []):  # escalated meanwhile, or restarted with --agent
                driver, _, _ = self.adopting(launch)
                task = driver.state.tasks["1"]
                driver.rows = lambda: [{"taskId": "t1", "dispatchId": "d9"}]
                driver.dispatch(sd.Dispatch("1", "a", "id:w", "claude", "opus", allowed))
                self.assertEqual((bool(task.refused), task.agent, task.allowed),
                                 (refused, launch["agent"], [["codex", "m"]]))
                driver.client.worker_start.assert_not_called()

    def test_an_audit_retry_judges_the_earlier_auditor_by_its_own_list(self):
        driver, _, _ = self.adopting({"agent": "claude", "model": "opus"})
        driver.cfg = config(audit=["codex/m"], auditRisky=["claude/opus"])
        driver.rows = lambda: [{"taskId": "t9", "dispatchId": "d9"}]
        driver.state.worktrees = {"a": "w"}
        driver.state.audit_starting, driver.state.audit_allowed = "t9", [["claude", "opus"]]
        driver.start_audit(sd.StartAudit("codex", "m", [["codex", "m"]]))
        self.assertEqual((driver.state.audit_dispatch, driver.state.pending_gates), ("d9", []))
        driver.client.worker_stop.assert_not_called()

    def adopting(self, launch, error=None):
        state = state_of(starting="t1", allowed=[["codex", "m"]], agent="codex", model="m")
        driver = ship._Driver.__new__(ship._Driver)
        driver.state, driver.say, driver.open_pending = state, lambda text: None, lambda: None
        saved = []

        def save():
            task = state.tasks["1"]
            saved.append((task.starting, task.dispatch_id, task.status, bool(task.refused)))
        driver.save = save
        driver.client = mock.Mock()
        driver.client.worker_show.side_effect = error
        driver.client.worker_show.return_value = {"worker": {"startOptions": {"launch": {"effective": launch}}}}
        row = {"taskId": "t1", "dispatchId": "d9"}
        return driver, saved, lambda: driver.adopt_started(state.tasks["1"], [row])

    def test_no_save_ever_shows_an_adopted_worker_before_it_is_judged(self):
        for launch in ({"agent": "antigravity", "model": "x"}, {}):
            driver, saved, adopt = self.adopting(launch)
            self.assertTrue(adopt())
            self.assertEqual(saved, [("", "d9", "gated", True)])
            driver.client.worker_stop.assert_called_once_with("d9")
        _, saved, adopt = self.adopting({"agent": "codex", "model": "m"})
        adopt()
        self.assertEqual(saved, [("", "d9", "running", False)])

    def test_the_audit_policy_survives_a_bare_main_repository(self):
        with tempfile.TemporaryDirectory() as tmp:
            git = lambda cwd, *a: subprocess.run(  # noqa: E731
                ["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=cwd, check=True, capture_output=True)
            src, proj = os.path.join(tmp, "src"), os.path.join(tmp, "proj")
            os.makedirs(src)
            os.makedirs(proj)
            git(src, "init", "-q")
            git(src, "commit", "-q", "--allow-empty", "-m", "x")
            git(src, "worktree", "add", "-q", os.path.join(tmp, "linked"), "-b", "a")
            git(proj, "clone", "-q", "--bare", src, ".git")
            git(os.path.join(proj, ".git"), "worktree", "add", "-q", os.path.join(tmp, "wt"), "-b", "b")
            same = lambda a, b: self.assertEqual(os.path.realpath(a), os.path.realpath(b))  # noqa: E731
            same(quick_driver._main_checkout(os.path.join(tmp, "linked")), src)
            same(quick_driver._main_checkout(os.path.join(tmp, "wt")), os.path.join(tmp, "wt"))
            self.assertEqual([quick_driver._has_checkout(d) for d in (src, proj)], [True, False])

    def test_a_refused_worker_result_is_never_taken_until_it_is_stopped(self):
        state = state_of(status="gated", dispatch_id="d1", refused="antigravity/x")
        state.gates["g"] = {"task_id": "1", "kind": "timeout", "message_id": ""}
        new, actions = sd.decide(state, sd.WorkerDone("d1", "succeeded"), CFG)
        self.assertEqual((actions, new.tasks["1"].status, list(new.gates)), ([], "gated", ["g"]))
        new, actions = sd.decide(new, sd.GateResolved("g", "retry"), CFG)
        self.assertEqual(actions, [sd.StopWorker("1", "d1", "retry")])
        new, _ = sd.decide(new, sd.WorkerStopped("1", "retry", True, ""), CFG)
        self.assertEqual((new.tasks["1"].status, new.tasks["1"].refused), ("pending", ""))

    def test_an_unreadable_policy_blocks_launches_but_absence_does_not(self):
        with tempfile.TemporaryDirectory() as root:
            self.assertEqual(ship.launch_config(root).models_errors, [])
            for text in ("{", "[]", '{"ship": []}'):
                with open(os.path.join(root, "flow.config.json"), "w") as fh:
                    fh.write(text)
                try:
                    problems = ship.launch_config(root).models_errors
                except Exception as exc:  # noqa: BLE001
                    self.fail("%s: %r" % (text, exc))
                self.assertTrue(problems, text)

    def test_execution_names_agree_whatever_was_inherited(self):
        old, new = "PROXIMA_EXEC_FRESH", "REIN_EXEC_FRESH"
        for inherited, own, value in (({old: "1"}, None, "1"), ({new: "1"}, {}, "1"),
                                      ({old: "1", new: "2"}, None, "2"), ({new: "1"}, {old: "3"}, "3")):
            with mock.patch.dict(os.environ, inherited):
                env = execution.child_env(own)
            self.assertEqual((env[old], env[new]), (value, value))


class SwappedLaunches(ShipCase):
    """Orca may launch something else than REIN asked for (the whole driver, on a fake Orca)."""

    def swapped(self, models, audit):
        self.write_plan(PLAN.split("- [ ] T002")[0])
        with open(os.path.join(self.root, "flow.config.json"), "w", encoding="utf-8") as fh:
            json.dump({"ship": {"models": models}}, fh)

        class Swap(FakeOrca):
            def _answer(self, argv):
                res = super()._answer(argv)
                if argv[:2] == ["orchestration", "worker-start"] and \
                        ("audit" in self.tasks[_flag(argv, "--task")]["title"]) == audit:
                    res["launch"]["effective"] = {"agent": "antigravity", "model": "gemini"}
                return res
        fake = Swap(self.root)
        fake.on_audit = self.approve_audit()
        fake.auto_resolve = "skip"
        fake.show_status = "completed"
        return fake, self.run_ship(fake, scripted_gate())

    def test_an_unlisted_implementer_is_stopped_and_its_work_never_taken(self):
        fake, _ = self.swapped({"implement": ["codex/m"]}, audit=False)
        self.assertTrue(fake.stopped, self.out)
        self.assertIn("ship.models does not authorize", " ".join(g["question"] for g in fake.gates))
        self.assertNotIn("audit approved", self.out)

    def test_an_unlisted_auditor_is_stopped_and_its_verdict_never_taken(self):
        fake, _ = self.swapped({"audit": ["codex/m"], "auditRisky": ["codex/m"]}, audit=True)
        self.assertTrue(fake.stopped, self.out)
        self.assertIn("ship.models does not authorize", " ".join(g["question"] for g in fake.gates))
        self.assertNotIn("audit approved", self.out)


if __name__ == "__main__":
    unittest.main()
