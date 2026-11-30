"""What REIN 2.3 guarantees about failed checks, escalation, model identity, audits and its own records.

Deterministic: no agent, no network. tests/test_check_evidence.py covers the same path on real pytest."""

from __future__ import annotations

import ast
import glob
import json
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
LIB = os.path.join(os.path.dirname(HERE), "plugins", "rein", "lib")
sys.path.insert(0, HERE)
sys.path.insert(0, LIB)

import failure_triage as triage  # noqa: E402
import gate_run  # noqa: E402
import quota  # noqa: E402
import run_events  # noqa: E402
import ship  # noqa: E402
import ship_decide as sd  # noqa: E402
import token_report  # noqa: E402
import verify  # noqa: E402
from test_model_policy import OK, config, dispatched, state_of  # noqa: E402
from test_ship import PLAN, FakeOrca, ShipCase, _flag, gate_report, scripted_gate  # noqa: E402

REFUSED = "could not connect to server: Connection refused"
TS = "src/app.ts(3,4): error TS2322: Type 'string' is not assignable to type 'number'."


def kind(slot, *lines, **kw):
    return triage.check_kind(slot, "failed", list(lines), **kw)


class Classification(unittest.TestCase):
    def test_infrastructure_in_the_middle_of_a_long_output_reaches_the_verdict(self):
        text = "\n".join(["line %d" % i for i in range(400)] + [REFUSED] + ["line %d" % i for i in range(400)]
                         + ["E   assert 500 == 200", "1 failed"])
        self.assertNotIn(REFUSED, "\n".join(verify.failure_lines(text)), "the excerpt alone loses it")

        def run(slot, command, root, timeout, **kw):
            return verify.CommandResult(slot, command, True, "failed", 1, text.splitlines()[:5], 1, output=text)
        report = gate_run.run_steps("/", [("test", "x", "x")], lambda s, c: 1, run=run)
        self.assertEqual(report["results"]["test"]["infraLines"], [REFUSED])
        self.assertEqual(ship.red_checks(json.dumps({"report": report, "decision": {}})), ["unclear"])

    def test_a_static_check_the_environment_broke_is_not_code(self):
        for slot in triage.STATIC:
            for line in ("npm error code ENOTFOUND", "Error: ENOSPC: no space left on device, write",
                         "dial tcp proxy.golang.org:443: i/o timeout", "Could not resolve host: registry.example.org"):
                self.assertEqual(kind(slot, line, "    at write (node:fs:923:3)"), "infra", (slot, line))

    def test_a_compiler_diagnostic_is_code_whatever_else_failed(self):
        for line in (TS, "app/x.py:3: error: Incompatible types  [assignment]", "  3:14  error  'x' is never used  no-unused-vars"):
            self.assertEqual(kind("build", line, infra_seen=["ECONNREFUSED"]), "code", line)
        self.assertEqual(kind("build", TS, "npm error ENOTFOUND"), "unclear", "both in the failure itself")

    def test_an_unknown_failure_is_never_a_proven_defect(self):
        for slot, line in (("build", "Error: spawn failed"), ("build", "failed to reach registry.example.org:443"),
                           ("test", "boom"), ("test", "ModuleNotFoundError: No module named 'x'"),
                           ("test", "httpx.ConnectTimeout: timed out"), ("test", "APIConnectionError: x"),
                           ("typecheck", "src/a.ts(1,2): error TS2307: Cannot find module 'react'"),
                           ("lint", "src/a.py:1:1: warning: deprecated rule")):
            self.assertEqual(kind(slot, line), "unproven", (slot, line))
        self.assertFalse(triage.is_code(["unproven"]))

    def test_a_check_that_did_not_finish_or_says_nothing_is_unclear(self):
        self.assertEqual(kind("test"), "unclear")
        self.assertEqual(kind("build", "FATAL ERROR: JavaScript heap out of memory"), "unclear")
        for code in (-9, 127, 134, 137, 143):
            self.assertEqual(kind("test", "E   assert 1 == 2", exit_code=code), "unclear", code)

    def test_real_defects_stay_code(self):
        for slot, line in (("test", "E   assert 1 == 2"), ("test", "AssertionError: x"),
                           ("test", "    Expected: 1\n    Received: 2"), ("test", "    - Expected\n    + Received"),
                           ("test", "    x_test.go:9: got 1, want 2"), ("build", TS),
                           ("test", "assertion `left == right` failed")):
            self.assertEqual(kind(slot, line, exit_code=1), "code", (slot, line))

    def test_an_incomplete_report_never_lets_another_check_speak_for_it(self):
        ok = {"slot": "test", "outcome": "ok"}
        bad = {"slot": "test", "outcome": "failed", "exitCode": 1, "errorLines": ["E   assert 1 == 2"]}

        def checks(results, failed=()):
            return ship.red_checks(json.dumps({"report": {"results": results}, "decision": {"failed": list(failed)}}))
        self.assertEqual(checks({}), ["unreadable"])
        self.assertEqual(checks({"test": ok}, ["lint [failed] exit=1"]), ["unreadable"])
        self.assertEqual(checks({"lint": {}, "test": bad}), ["unreadable", "code"])
        self.assertEqual(checks({"lint": [], "test": ok}), ["unreadable"])
        self.assertEqual(checks({"test": bad}, ["test [failed] exit=1"]), ["code"])
        for report in (lambda: checks({"test": ok}), lambda: checks({"test": ok}, ["test [failed] exit=1"])):
            self.assertEqual(report(), ["unreadable"], "every slot passed, yet the gate is red")
        for why in ("the render failed: blank", "review gate not satisfied: none"):
            self.assertEqual(ship.red_checks(json.dumps({"report": {"results": {"test": ok}},
                                                         "decision": {"failed": [], "reason": why}})), [])
        self.assertEqual(ship.red_defects(json.dumps({"report": {"results": {
            "lint": dict(bad, slot="lint", outcome="odd"), "test": bad}}})), triage.defect_ids("test", bad["errorLines"]))
        for text in ("", "Traceback (most recent call last)", "[]", '{"report": null}'):
            self.assertEqual(ship.red_checks(text), ["unreadable"], text)
        self.assertTrue(triage.is_blocked("", ["unreadable", "unproven"]))
        self.assertFalse(triage.is_blocked("", ["unreadable", "code"]), "a proven defect is still one")


def gating(**kw):
    return state_of(status="gating", dispatch_id="d1", agent="claude", model="sonnet", **kw)


def verdict(text, *checks, defects=None):
    found = triage.defect_ids("test", text.splitlines()) if "code" in checks and defects is None else defects or []
    return sd.GateVerdict("1", 1, text, "d1", checks=list(checks), defects=found)


class RealisticOutput(unittest.TestCase):
    """What the first independent audit of 2.3.0 found, in both directions."""

    def test_a_broken_environment_is_never_a_proven_defect(self):
        for slot, text in (
                ("build", "/repo/node_modules/rollup/dist/native.js:59\n\t\tthrow new Error(\nError: Cannot find module "
                          "@rollup/rollup-darwin-arm64"),
                ("build", "/repo/scripts/build.js:12\n    throw new Error('x')"),
                ("build", 'main.go:5:2: example.org/x: Get "https://proxy.golang.org/x": dial tcp: lookup '
                          'proxy.golang.org: no such host'),
                ("test", "docker.errors.DockerException: Error while fetching server API version"),
                ("test", "PrismaClientInitializationError: Can't reach database server at `db:5432`"),
                ("test", "urllib.error.URLError: <urlopen error [Errno 8] nodename nor servname provided>"),
                ("test", "ssl.SSLCertVerificationError: certificate verify failed"),
                ("test", "botocore.exceptions.NoCredentialsError: Unable to locate credentials"),
                ("test", "requests.exceptions.HTTPError: 503 Server Error"), ("test", "TypeError: fetch failed"),
                ("test", "Received SIGTERM, shutting down"), ("test", "Expected environment is not ready"),
                ("test", "KeyError: 'DATABASE_URL'"),
                ("test", "TypeError: crypto.hash is not a function"),
                ("build", "x.py:12: DeprecationWarning: old\nerror: command 'gcc' failed: No such file or directory"),
                ("build", "/v/site-packages/s.py:9: SetuptoolsDeprecationWarning: old"),
                ("test", "ERR_PNPM_UNSUPPORTED_ENGINE Unsupported environment\nExpected version: >=20\nGot: v18.0.0"),
                ("test", "Received signal: SIGTERM"),
                ("build", 'gen.go:12: running "protoc": exec: "protoc": executable file not found in $PATH'),
                ("lint", "scripts/lint.sh:12: command not found: ruff"), ("build", "gen.py:33: Connection refused"),
                ("build", "src/gen.ts:10: Can't reach database server"),
                ("build", "main.go:5:2: missing go.sum entry for module providing package example.org/x"),
                ("build", "main.go:5:2: module lookup disabled by GOPROXY=off"),
                ("build", "x.c:1:10: fatal error: openssl/ssl.h: No such file or directory"),
                ("build", "src/T.java:3: error: package org.junit does not exist"),
                ("typecheck", 'a.py:1: error: Library stubs not installed for "requests"  [import-untyped]'),
                ("typecheck", '  /x/a.py:1:8 - error: Import "x" could not be resolved (reportMissingImports)'),
                ("typecheck", "src/a.ts(1,1): error TS2580: Cannot find name 'require'."),
                ("lint", "  1:8  error  Unable to resolve path to module 'lodash'  import/no-unresolved"),
                ("build", "error[E0463]: can't find crate for `std`"),
                ("typecheck", "src/a.ts(1,1): error TS2307: Cannot find module '@acme/shared'.\n"
                              "src/a.ts(3,9): error TS7006: Parameter 'x' implicitly has an 'any' type."),
                ("build", "error[E0432]: unresolved import `x`\nerror[E0282]: type annotations needed"),
                ("build", "src/a.tsx(1,1): error TS7026: JSX element implicitly has type 'any'"),
                ("build", "src/a.tsx(1,1): error TS2875: This JSX tag requires 'react/jsx-runtime'"),
                ("build", "src/a.test.ts(1,1): error TS2593: Cannot find name 'test'. Do you need to install types?"),
                ("lint", "  0:0  error  Parsing error: file not in the project, either change it or include this file"),
                ("lint", "  1:1  error  Definition for rule 'react-hooks/x' not found  react-hooks/x"),
                ("lint", "  1:1  error  Resolve error: typescript with invalid interface  import/named"),
                ("lint", "a.py:1:0: F0001: No module named x (fatal)"), ("lint", "a.py:1:0: F0002: Fatal error (astroid)"),
                ("build", "error[E0514]: found crate `x` compiled by an incompatible version of rustc"),
                ("build", "error[E0282]: type annotations needed\n  --> /h/.cargo/registry/src/time-0.3.34/a.rs:83:9"),
                ("build", "../../go/pkg/mod/example.org/x@v1/a.go:3:4: undefined: foo"),
                ("build", "./a.go:3:4: undefined: max\nnote: module requires Go 1.22"),
                ("build", "SyntaxError: Unexpected token '??='")):
            self.assertNotEqual(kind(slot, *text.splitlines()), "code", (slot, text))

    def test_a_diagnostic_that_quotes_an_environment_failure_is_still_one(self):
        for line in ("""src/a.ts(3,5): error TS2345: Argument '"ECONNREFUSED"' is not assignable""",
                     "  3:7  error  'ENOTFOUND' is assigned a value but never used  no-unused-vars",
                     "src/a.py:3:1: F841 Local variable `MemoryError` is assigned", "./a.go:3:4: undefined: foo",
                     "error[E0308]: mismatched types", "src/a.py:3: error: Incompatible types  [assignment]",
                     "  /x/a.py:3:5 - error: Operator not supported (reportOperatorIssue)"):
            self.assertEqual(kind("build", "# pkg", line, "Found 1 error."), "code", line)
        self.assertEqual(kind("build", "./a.go:3:4: undefined: foo", "proxy: i/o timeout"), "unclear")

    def test_two_failures_share_an_id_only_for_the_same_proven_defect(self):
        def ids(text):
            return set(triage.defect_ids("test", text.splitlines()))
        for a, b in (("FAIL: test_a (t.T.test_a)\nFAILED (failures=1)", "FAIL: test_b (t.T.test_b)\nFAILED (failures=1)"),
                     ("--- FAIL: TestX/a (0.00s)\nFAIL\tex/pkg\t0.2s", "--- FAIL: TestX/b (0.00s)\nFAIL\tex/pkg\t0.2s"),
                     ("FAIL src/a.test.ts\n  ● suite › adds", "FAIL src/a.test.ts\n  ● suite › takes"),
                     ("FAILED t.py::a - assert 1 == 2\nERROR t.py::db - OperationalError: locked",
                      "FAILED t.py::b - assert 3 == 4\nERROR t.py::db - OperationalError: locked"),
                     ("FAILED t.py::a - assert 1 == 2\nFAILED t.py::db - OperationalError: locked",
                      "FAILED t.py::b - assert 3 == 4\nFAILED t.py::db - OperationalError: locked")):
            self.assertFalse(ids(a) & ids(b), (a, b))
        self.assertTrue(ids("FAILED t.py::a - assert 1 == 2") & ids("FAILED t.py::a - AssertionError: 5\nother"))
        self.assertTrue(ids("--- FAIL: TestX (0.01s)") & ids("--- FAIL: TestX (1.20s)"), "only the timing differs")
        self.assertEqual(triage.failing_tests("FAILED (failures=1)"), [], "never run alone as a test")

    def test_large_or_hostile_output_stays_fast(self):
        began = time.monotonic()
        for text in ("a" * 500 + "\n", "FAIL " + " > " * 160 + "\n", "./" * 250 + "\n", "got " * 120 + "\n"):
            triage.infra_lines(text * 5000)
            kind("build", *[text.strip()] * 60)
            triage.defect_ids("test", [text.strip()] * 60)
        self.assertLess(time.monotonic() - began, 10)


class SetupTroubleInALongOutput(unittest.TestCase):
    """One missing package may cause hundreds of findings: the excerpt keeps the last ones only."""

    CASES = (("src/a.ts(1,1): error TS2307: Cannot find module '@acme/shared'.",
              "src/a.ts(%d,9): error TS7006: Parameter 'x' implicitly has an 'any' type."),
             ("  1:8  error  Unable to resolve path to module 'x'  import/no-unresolved",
              "  %d:3  error  Unsafe call of a value typed any  @typescript-eslint/no-unsafe-call"),
             ("error[E0432]: unresolved import `x`", "error[E0282]: type annotations needed (%d)"))

    def test_it_is_seen_wherever_it_is_by_the_gate_and_the_verification(self):
        for setup, finding in self.CASES:
            for before in (0, 60, 200):
                lines = [finding % n for n in range(1, 201)]
                whole = lines[:before] + [setup] + lines[before:]
                with self.subTest(setup=setup, before=before), tempfile.TemporaryDirectory() as root:
                    self.assertEqual(self.gate(root, whole), (["unproven"], []))
                    result = {}
                    ship.run_task_verification("sh c.sh", root, 20, result=result)
                    self.assertTrue(result["setupTrouble"])
        with tempfile.TemporaryDirectory() as root:  # and real findings alone still prove a defect
            checks, defects = self.gate(root, [self.CASES[0][1] % n for n in range(200)])
            self.assertEqual((checks, len(defects)), (["code"], 1))

    def test_windows_line_endings_hide_nothing(self):
        setup, finding = self.CASES[0]
        noise = ["line %d" % n for n in range(400)]
        for slot, lines, field, want in (
                ("typecheck", [setup] + [finding % n for n in range(400)], "setupTrouble", "unproven"),
                ("test", noise + [REFUSED] + noise + ["E   assert 500 == 200"], "infraLines", "unclear")):
            for end in ("\n", "\r\n"):
                with self.subTest(slot=slot, end=end), tempfile.TemporaryDirectory() as root:
                    self.assertEqual(self.gate(root, lines, end, slot), ([want], []))
                    result = {}
                    ship.run_task_verification("sh c.sh", root, 20, result=result)
                    self.assertTrue(result[field])
                    if slot == "test":
                        self.assertEqual(ship.verification_kind(result, ""), want)

    def gate(self, root, lines, end="\n", slot="typecheck"):
        with open(os.path.join(root, "out.txt"), "w", encoding="utf-8", newline="") as fh:
            fh.write(end.join(lines) + end)
        with open(os.path.join(root, "c.sh"), "w", encoding="utf-8") as fh:
            fh.write("cat out.txt; exit 1\n")
        with open(os.path.join(root, "flow.config.json"), "w", encoding="utf-8") as fh:
            json.dump({"stack": "python", "commands": {
                "lint": "", "typecheck": "", "test": "true", slot: "sh c.sh"}}, fh)
        with mock.patch.dict(os.environ, {"REIN_GATE_LOG_DIR": os.path.join(root, "log")}):
            _, out = ship.default_gate_runner(root, True, 30)
        return ship.red_checks(out), ship.red_defects(out)

    def test_an_echoed_local_binary_is_no_setup_trouble(self):
        self.assertEqual(kind("typecheck", "$ node_modules/.bin/tsc -p .", TS), "code")


class RerunOnlyTheCheck(unittest.TestCase):
    def test_infrastructure_reruns_the_check_once_then_asks(self):
        new, actions = sd.decide(gating(attempts=1), verdict(REFUSED, "infra"), sd.ShipConfig())
        self.assertEqual(actions[-1], sd.RunGate("1", True))
        task = new.tasks["1"]
        self.assertEqual((task.status, task.attempts, task.dispatch_id, task.code_reds), ("gating", 1, "d1", 0))
        again, [gate] = sd.decide(new, verdict(REFUSED, "infra"), sd.ShipConfig())
        self.assertEqual((gate.kind, again.tasks["1"].status, again.tasks["1"].attempts), ("task_gate", "gated", 1))

    def test_incomplete_or_mixed_evidence_asks_at_once(self):
        for checks in (["unclear"], ["unreadable"], ["infra", "unclear"], ["infra", "blocked"], ["infra", "timeout"]):
            _, [gate] = sd.decide(gating(), verdict("x", *checks), sd.ShipConfig())
            self.assertEqual(gate.kind, "task_gate", checks)

    def test_the_repo_gate_reruns_once_then_the_owner_decides(self):
        state = gating()
        state.phase, state.repo_gates = "verifying", {"a": "running"}
        red = sd.RepoGateVerdict("a", 1, REFUSED, checks=["infra"])
        state, actions = sd.decide(state, red, sd.ShipConfig())
        self.assertEqual((actions[-1], state.repo_gates), (sd.RunRepoGate("a"), {"a": "running"}))
        state, [gate] = sd.decide(state, red, sd.ShipConfig())
        self.assertEqual(gate.kind, "repo_gate_inconclusive")
        self.assertFalse([t for t in state.tasks if t.startswith("GATE")], "no worker")

    def test_a_repo_build_the_environment_broke_never_starts_a_fix_worker(self):
        state = gating()
        state.phase, state.repo_gates = "verifying", {"a": "running"}
        state, [gate] = sd.decide(state, sd.RepoGateVerdict("a", 1, "build [failed] exit=137", checks=["unclear"]),
                                  sd.ShipConfig())
        self.assertEqual((gate.kind, list(state.tasks)), ("repo_gate_inconclusive", ["1"]))

    def test_a_failing_test_the_environment_breaks_alone_proves_nothing(self):
        with tempfile.TemporaryDirectory() as root:
            with open(os.path.join(root, "flow.config.json"), "w", encoding="utf-8") as fh:
                json.dump({"commands": {"test": "true", "testOne": "sh {target}"}}, fh)
            for name, body in (("down.sh", "echo '%s'; exit 1" % REFUSED), ("bug.sh", "echo 'AssertionError: x'; exit 1")):
                with open(os.path.join(root, name), "w", encoding="utf-8") as fh:
                    fh.write(body + "\n")
            self.assertEqual(ship.recheck_alone(("down.sh",), root, 20)[0], 126)
            self.assertEqual(ship.recheck_alone(("down.sh", "bug.sh"), root, 20)[0], 1)


class Escalation(unittest.TestCase):
    CFG = config(escalate=["claude/opus"])
    A, B = "FAILED t.py::test_a - assert 1 == 2", "FAILED t.py::test_b - assert 3 == 4"

    def red(self, state, text, cfg=None, checks=("code",)):
        state.tasks["1"].status, state.tasks["1"].dispatch_id = "gating", "d1"
        return sd.decide(state, verdict(text, *checks), cfg or self.CFG)

    def test_two_different_failures_of_a_flaky_suite_do_not_escalate(self):
        state, _ = self.red(gating(), self.A)
        state, _ = self.red(state, self.B)
        self.assertEqual((state.tasks["1"].status, state.tasks["1"].code_reds), ("pending", 1))
        self.assertEqual(dispatched(state, self.CFG), quota.SONNET)

    def test_the_same_test_failing_again_escalates_even_with_other_words(self):
        state, _ = self.red(gating(), self.A)
        state, _ = self.red(state, self.A.replace("1 == 2", "7 == 2") + "\n" + self.B)
        self.assertEqual(dispatched(state, self.CFG), quota.OPUS)

    def twice(self, cfg, checks=("code",), **kw):
        state, _ = self.red(gating(**kw), self.A, cfg, checks)
        return self.red(state, self.A, cfg, checks)

    def test_the_identical_defect_goes_to_the_authorized_model_once(self):
        state, actions = self.twice(self.CFG)
        self.assertFalse([a for a in actions if isinstance(a, sd.OpenGate)])
        state, actions = sd.decide(state, sd.Tick(10_000.0, OK), self.CFG)
        task = state.tasks["1"]
        self.assertEqual((task.agent, task.model), quota.OPUS)
        self.assertTrue(next(a for a in actions if isinstance(a, sd.Dispatch)).escalated)
        self.assertFalse(task.escalated, "only the driver saves it, with the start")
        task.escalated = True
        self.assertIn("test_a", task.last_failure, "it continues from the failure")
        state, actions = self.red(state, self.A)
        self.assertEqual((state.tasks["1"].status, actions[-1].kind), ("failed", "retry_exhausted"))

    def test_without_authorization_the_owner_is_asked(self):
        forced = config(escalate=["claude/opus"])
        forced.override = ("codex", "mine")
        for cfg in (sd.ShipConfig(), forced, config(escalate=["claude/sonnet"])):
            state, actions = self.twice(cfg)
            self.assertEqual((state.tasks["1"].status, actions[-1].kind), ("failed", "retry_exhausted"))

    def test_without_measured_capacity_the_same_model_never_tries_again(self):
        state, _ = self.twice(self.CFG)
        hot = {"claude": {"session": 95.0, "weekly": 10.0}, "codex": OK["codex"]}
        for limits in (hot, {"claude": {"session": None, "weekly": None}, "codex": OK["codex"]}):
            new, actions = sd.decide(state, sd.Tick(10_000.0, limits), self.CFG)
            self.assertFalse([a for a in actions if isinstance(a, sd.Dispatch)])
            self.assertEqual((new.tasks["1"].status, actions[-1].kind), ("failed", "retry_exhausted"))
            self.assertIn("measured capacity", actions[-1].question)

    def test_retries_stay_bounded(self):
        state, actions = self.twice(self.CFG, attempts=1)
        self.assertEqual((state.tasks["1"].status, actions[-1].kind), ("failed", "retry_exhausted"))

    def test_a_failure_beside_the_defect_never_makes_two_defects_the_same(self):
        db, cfg, state = "FAILED t.py::test_db - ConnectionRefusedError", self.CFG, gating()
        for lint in ("a.py:1:1: F401 x", "b.py:9:1: E711 y"):
            state.tasks["1"].status, state.tasks["1"].dispatch_id = "gating", "d1"
            state, _ = sd.decide(state, verdict(db + "\n" + lint, "code", "infra",
                                                defects=triage.defect_ids("lint", [lint])), cfg)
        self.assertEqual((state.tasks["1"].code_reds, dispatched(state, cfg)), (1, quota.SONNET))

    def test_only_the_latest_red_counts(self):
        state, _ = self.twice(self.CFG)
        state, _ = sd.decide(state, sd.Tick(10_000.0, OK), self.CFG)
        state, _ = self.red(state, "boom", checks=("unproven",))
        self.assertEqual((state.tasks["1"].status, state.tasks["1"].code_reds), ("failed", 0))
        state, _ = self.red(gating(), self.A)
        state, _ = self.red(state, "boom", checks=("unproven",))
        state.tasks["1"].attempts = 0
        self.assertEqual(dispatched(state, self.CFG), quota.SONNET)
        self.assertEqual(dispatched(state_of(code_reds=2), self.CFG), quota.SONNET, "counted by an earlier REIN")

    def test_a_start_that_never_happened_keeps_the_brake(self):
        state, _ = self.twice(self.CFG)
        state, _ = sd.decide(state, sd.Tick(10_000.0, OK), self.CFG)
        state.tasks["1"].status = "pending"  # the driver found no host slot
        hot = {"claude": {"session": 95.0, "weekly": 10.0}, "codex": OK["codex"]}
        new, actions = sd.decide(state, sd.Tick(10_001.0, hot), self.CFG)
        self.assertEqual((new.tasks["1"].status, actions[-1].kind), ("failed", "retry_exhausted"))
        for auto, kept in ((True, True), (False, False)):  # Rein's own dialog probe, the owner's retry
            state.tasks["1"].status, state.tasks["1"].dispatch_id = "gated", ""
            state.gates = {"g": {"task_id": "1", "kind": "setup", "auto": auto}}
            new, _ = sd.decide(state, sd.GateResolved("g", "retry"), self.CFG)
            self.assertEqual(new.tasks["1"].needs_stronger, kept)

    def test_a_start_that_never_happened_does_not_hide_the_model_that_failed(self):
        for failed in (("claude", "sonnet"), ("codex", "m")):
            cfg = config(escalate=["/".join(failed), "claude/opus"])
            state, _ = self.twice(cfg)
            state.tasks["1"].failed_on = list(failed)
            for now in (1.0, 2.0, 3.0):
                state, actions = sd.decide(state, sd.Tick(now, OK), cfg)
                self.assertEqual([(a.agent, a.model) for a in actions if isinstance(a, sd.Dispatch)], [quota.OPUS])
                state.tasks["1"].status = "pending"

    def test_what_is_not_a_proven_defect_never_escalates(self):
        for checks in (("unproven",), ("timeout",), ("policy", "code")):
            state, actions = self.twice(self.CFG, checks)
            self.assertEqual((state.tasks["1"].code_reds, actions[-1].kind), (0, "retry_exhausted"), checks)


class Identity(unittest.TestCase):
    def test_a_requested_model_is_not_an_observed_one(self):
        for agent, model, want in (("claude", "claude-sonnet-5-5", "reported"), ("claude", "sonnet", "reported"),
                                   ("claude", "", "unverified"), ("", "", "unverified"),
                                   ("claude", "opus", "substituted"), ("codex", "", "substituted")):
            self.assertEqual(quota.identity("claude/sonnet", agent, model), want, (agent, model))
        self.assertEqual(quota.identity("", "claude", "sonnet"), "unverified", "a launch saved by an earlier REIN")

    def test_strict_refuses_only_what_cannot_be_confirmed(self):
        for allowed, model, ok in (([["claude", "sonnet"]], "", False), ([], "", False),
                                   ([["claude", "sonnet"]], "claude-sonnet-5-5", True),
                                   ([["claude", "sonnet"]], "opus", False)):
            self.assertEqual(quota.authorized(allowed, "claude", model, True), ok, (allowed, model))
        self.assertTrue(quota.authorized([], "claude", ""), "off by default")

    def test_strict_is_opt_in_and_a_bad_value_launches_nothing(self):
        for block, want, errors in (({}, False, 0), ({"requireReportedModel": True}, True, 0),
                                    ({"requireReportedModel": "yes"}, False, 1), ({"requireReportedModel": None}, False, 1)):
            cfg = sd.ShipConfig.from_flow_config({"ship": block})
            self.assertEqual((cfg.require_reported_model, len(cfg.models_errors)), (want, errors), block)


class AuditPolicy(unittest.TestCase):
    def basis(self, cfg, files, limits=OK, rounds=0):
        state = state_of(status="done")
        state.phase, state.audit_rounds = "auditing", rounds
        return sd.decide(state, sd.ChangesComputed(files, limits), cfg)[0].audit_basis

    def test_a_fallback_is_never_silent(self):
        hot = {"claude": {"session": 95.0, "weekly": 95.0}, "codex": OK["codex"]}
        risky, both = ["src/auth/x.py"], config(auditRisky=["claude/opus"], audit=["codex/m"])
        for cfg, files, limits, rounds, want in (
                (sd.ShipConfig(), risky, OK, 0, "risky:preferred"),
                (sd.ShipConfig(), risky, hot, 0, "risky:alternative"),
                (both, risky, OK, 0, "risky:preferred"), (both, risky, hot, 0, "risky:alternative"),
                (config(auditRisky=["claude/opus"]), risky, hot, 0, "risky:pending"),
                (both, ["x.py"], OK, 0, "normal:preferred"), (both, risky, OK, 1, "reaudit:preferred")):
            self.assertEqual(self.basis(cfg, files, limits, rounds), want)
        for basis in ("risky:preferred", "risky:alternative", "risky:pending"):
            self.assertIn("high-risk", ship.audit_words(basis))
        self.assertIn("not recorded", ship.audit_words(""))


class EscalationOfALostStart(unittest.TestCase):
    def test_the_adopted_worker_is_what_failed_not_a_later_decision(self):
        cfg = config(implement=["codex/m"], escalate=["codex/m", "claude/opus"])
        hot = {"claude": {"session": 95.0, "weekly": 10.0}, "codex": OK["codex"]}
        first, second = (triage.defect_ids("test", ["FAILED t.py::a - assert 1 == %d" % n]) for n in (2, 3))
        state = state_of(agent="codex", model="m", failed_on=["codex", "m"], code_reds=2, failing=first)
        driver = ship._Driver.__new__(ship._Driver)
        driver.cfg, driver.say, recorded = cfg, lambda text: None, []
        driver.save = driver.open_pending = lambda: None
        driver.record, driver.client = recorded.extend, mock.Mock()
        driver.client.worker_show.return_value = {"worker": {"startOptions": {"launch": {"effective": {
            "agent": "codex", "model": "m"}}}}}
        driver.rows = lambda: [{"taskId": "t1", "dispatchId": "d1"}]
        state, [lost] = sd.decide(state, sd.Tick(1.0, hot), cfg)
        task = state.tasks["1"]
        self.assertEqual((lost.model, lost.escalated), ("m", False))
        task.starting, task.requested, task.status = "t1", "codex/m", "pending"  # saved, then its answer was lost
        state, [retry] = sd.decide(state, sd.Tick(2.0, OK), cfg)
        self.assertEqual((retry.model, retry.escalated), ("opus", True))
        driver.state = state
        driver.dispatch(retry)
        driver.client.worker_start.assert_not_called()
        self.assertEqual([(e["requested"], e["escalated"]) for e in recorded], [("codex/other", False)])
        state.tasks["1"].status = "gating"
        state, _ = sd.decide(state, verdict("again", "code", defects=second), cfg)
        self.assertEqual((state.tasks["1"].failed_on, state.tasks["1"].failed_escalated), (["codex", "m"], False))
        self.assertEqual(dispatched(state, cfg), quota.OPUS)

    def test_an_unknown_model_rules_out_its_whole_agent(self):
        cfg = config(escalate=["codex/m", "claude/opus"])
        self.assertEqual(dispatched(state_of(code_reds=2, failing=["x"], failed_on=["codex", ""]), cfg), quota.OPUS)


class AuditorCredit(unittest.TestCase):
    """Whose audit it was, by the auditor that ran: through adoption, substitution and another round."""

    def driver(self, launch, **state):
        driver = ship._Driver.__new__(ship._Driver)
        driver.state, driver.say = state_of(status="done"), lambda text: None
        values = dict(phase="auditing", audit_starting="t9", audit_requested="claude/sonnet",
                      audit_start_basis="normal:preferred", changed_files=["x.py"])
        for key, value in dict(values, **state).items():
            setattr(driver.state, key, value)
        driver.cfg = sd.ShipConfig()
        driver.save = driver.open_pending = lambda: None
        driver.record, driver.client = lambda events: None, mock.Mock()
        driver.client.worker_show.return_value = {"worker": {"startOptions": {"launch": {"effective": launch}}}}
        driver.adopt_audit([{"taskId": "t9", "dispatchId": "d9"}])
        return driver.state

    def test_an_adopted_auditor_keeps_its_own_basis(self):
        for later in ("normal:pending", "normal:alternative"):  # its start failed, or the owner retried
            state = self.driver({"agent": "claude", "model": "claude-sonnet-5-5"}, audit_basis=later)
            event = sd.AuditVerdict("APPROVED", 0, [], [])
            new, _ = sd.decide(state, event, sd.ShipConfig())
            [found] = run_events.of(state, event, new, 1.0)
            self.assertEqual((found["basis"], new.audit_basis, new.audit_reviewed),
                             ("normal:preferred", "normal:preferred", True))

    def test_a_substituted_auditor_is_not_the_preferred_one(self):
        state = self.driver({"agent": "codex", "model": "x"}, audit_basis="normal:preferred")
        self.assertEqual((state.audit_identity, state.audit_basis), ("substituted", "normal:alternative"))

    def test_the_next_round_does_not_inherit_the_last_reviewer(self):
        state = state_of(status="done")
        state.phase, state.audit_basis, state.audit_reviewed, state.audit_rounds = "auditing", "normal:preferred", True, 1
        new, _ = sd.decide(state, sd.ChangesFailed("git"), sd.ShipConfig())
        self.assertEqual((new.audit_reviewed, new.audit_basis), (False, ""))
        state.phase, state.worktrees = "fixing", {}
        new, actions = sd.decide(state, sd.Tick(1.0, OK), sd.ShipConfig())
        self.assertIn(sd.ComputeChanges(), actions)
        self.assertEqual((new.audit_reviewed, new.audit_basis), (False, ""))


class Adoption(unittest.TestCase):
    def adopt(self, launch, strict_now=False, **task):
        driver = ship._Driver.__new__(ship._Driver)
        values = dict(starting="t1", requested="claude/sonnet", agent="claude", model="sonnet")
        driver.state, driver.say = state_of(**dict(values, **task)), lambda text: None
        driver.cfg = sd.ShipConfig(require_reported_model=strict_now)
        driver.save = driver.open_pending = lambda: None
        driver.record, driver.client = lambda events: None, mock.Mock()
        driver.client.worker_show.return_value = {"worker": {"startOptions": {"launch": {"effective": launch}}}}
        driver.adopt_started(driver.state.tasks["1"], [{"taskId": "t1", "dispatchId": "d9"}])
        return driver.state.tasks["1"]

    def test_what_runs_is_asked_even_without_a_list(self):
        task = self.adopt({"agent": "claude", "model": "opus"})
        self.assertEqual((task.model, task.identity, task.status), ("opus", "substituted", "running"))

    def test_strict_now_applies_to_a_start_saved_without_it(self):
        sonnet = {"agent": "claude", "model": "sonnet"}
        for launch, task, refused in (({"agent": "claude"}, {}, True), (dict(sonnet, model="opus"), {}, True),
                                      (sonnet, {}, False), (sonnet, {"requested": ""}, True)):
            self.assertEqual(bool(self.adopt(launch, True, **task).refused), refused, (launch, task))
        self.assertTrue(self.adopt({"agent": "claude"}, False, strict=True).refused, "nor is it dropped")


class Records(ShipCase):
    """The whole driver on a fake Orca, and what it leaves behind."""

    def setUp(self):
        super().setUp()
        self.events = os.path.join(self.tmp.name, "events")
        patch = mock.patch.dict(os.environ, {"REIN_EVENTS_DIR": self.events})
        patch.start()
        self.addCleanup(patch.stop)

    def run_it(self, gates, launch=None, flow=None, **fake_kw):
        self.write_plan(PLAN.split("- [ ] T002")[0])
        if flow:
            with open(os.path.join(self.root, "flow.config.json"), "w", encoding="utf-8") as fh:
                json.dump(flow, fh)

        class Fake(FakeOrca):
            def _answer(self, argv):
                res = super()._answer(argv)
                if launch is not None and argv[:2] == ["orchestration", "worker-start"]:
                    res["launch"]["effective"] = dict(launch)
                return res
        fake = Fake(self.root)
        fake.on_audit = self.approve_audit()
        for key, value in fake_kw.items():
            setattr(fake, key, value)
        self.code = self.run_ship(fake, gates)
        return fake

    def recorded(self):
        out = []
        for path in glob.glob(os.path.join(self.events, "*.jsonl")):
            with open(path, encoding="utf-8") as fh:
                out += [json.loads(line) for line in fh]
        return out

    def of(self, name):
        return [e for e in self.recorded() if e["event"] == name]

    def test_an_infrastructure_failure_costs_no_worker(self):
        answers = [(1, gate_report(1, REFUSED, "build"))]

        def gates(path, unit_only, timeout=None, tier="", **kw):
            return answers.pop(0) if answers and tier != "full" else (0, gate_report(0, "ok"))
        fake = self.run_it(gates)
        self.assertEqual(self.code, 0, self.out)
        self.assertEqual(len([e for e in self.of("launch") if e["role"] == "implement"]), 1)
        self.assertEqual([(e["outcome"], e["kinds"], e["next"]) for e in self.of("check") if e["scope"] == "task"],
                         [("blocked", ["infra"], "rerun"), ("green", [], "none")])
        self.assertEqual(fake.gates, [], "nothing to ask")

    def test_an_unreported_model_is_said_and_recorded_as_unverified(self):
        self.run_it(scripted_gate(), launch={"agent": "codex"}, flow={"ship": {"models": {
            "implement": ["codex/m"], "audit": ["codex/m"], "auditRisky": ["codex/m"]}}})
        self.assertEqual(self.code, 0, self.out)
        self.assertEqual({(e["role"], e["identity"], e["reported"]) for e in self.of("launch")},
                         {("implement", "unverified", "codex/"), ("audit", "unverified", "codex/")})
        self.assertIn("model not verified", self.out)
        self.assertNotIn("None", self.out)
        self.assertIn("its model was not verified", self.out)

    def test_strict_never_takes_the_result_of_an_unreported_model(self):
        fake = self.run_it(scripted_gate(), launch={"agent": "codex"}, auto_resolve="skip", show_status="completed",
                           flow={"ship": {"requireReportedModel": True, "models": {"implement": ["codex/m"]}}})
        self.assertTrue(fake.stopped, self.out)
        self.assertIn("ship.requireReportedModel", " ".join(g["question"] for g in fake.gates))
        self.assertNotEqual(self.code, 0)
        self.assertEqual({e["identity"] for e in self.of("launch")}, {"refused"})

    def test_a_refused_audit_is_credited_to_nobody(self):
        fake = self.run_it(scripted_gate(), launch={"agent": "codex", "model": "x"}, auto_resolve="skip",
                           show_status="completed", flow={"ship": {"models": {
                               "implement": ["codex/x"], "audit": ["codex/m"], "auditRisky": ["codex/m"]}}})
        self.assertTrue(fake.stopped, self.out)
        self.assertIn("no reviewer's verdict taken", self.out)
        self.assertNotIn("by the preferred reviewer)", self.out)
        self.assertEqual(self.of("audit"), [])

    def test_records_explain_the_run_and_name_nothing(self):
        self.run_it(scripted_gate(1))
        rows = self.recorded()
        self.assertEqual([e["event"] for e in rows][0], "start")
        self.assertEqual({k: rows[0][k] for k in ("tasks", "repos", "edges", "parallel", "resumed")},
                         {"tasks": 1, "repos": 1, "edges": 0, "parallel": 1, "resumed": False})
        self.assertEqual([e["verdict"] for e in self.of("audit")], ["APPROVED"])
        self.assertEqual(self.of("finish")[-1]["audit"], "approved")
        text = json.dumps(rows)
        for private in ("demo", "T001", "proxima", self.tmp.name, "gate output", os.path.expanduser("~")):
            self.assertNotIn(private, text)
        self.assertEqual({len(e["run"]) for e in rows}, {12})
        [path] = glob.glob(os.path.join(self.events, "*.jsonl"))
        self.assertEqual(os.stat(path).st_mode & 0o077, 0, "only the owner reads it")

    def test_the_report_reads_what_the_driver_writes(self):
        self.run_it(scripted_gate(1))
        os.makedirs(os.path.join(self.tmp.name, "projects"), exist_ok=True)
        report = token_report.sessions_report(1, os.path.join(self.tmp.name, "projects"), events_dir=self.events)
        shipped = report["usage"]["ship"]
        self.assertEqual((shipped["runs"], shipped["ignored_lines"], shipped["launches"]["implement"],
                          shipped["launches"]["audit"]), (1, 0, 2, 1))
        self.assertEqual((shipped["size"]["small"], shipped["audits"]["verdict"]["APPROVED"],
                          shipped["delivery"]["reviewed"]), (1, 1, 1))

    def test_they_can_be_turned_off_and_never_stop_a_run(self):
        with mock.patch.dict(os.environ, {"REIN_EVENTS": "0"}):
            self.run_it(scripted_gate())
        self.assertEqual((self.code, os.path.exists(self.events)), (0, False), self.out)
        os.remove(self.state_file)
        with open(self.events, "w", encoding="utf-8"):
            pass  # a file where the folder should be
        with mock.patch.object(run_events, "of", side_effect=RuntimeError("boom")):
            self.run_it(scripted_gate())
        self.assertEqual(self.code, 0, self.out)


class Hygiene(unittest.TestCase):
    def test_waiting_records_nothing(self):
        state = state_of(status="running", dispatch_id="d1", started_at=1.0)
        new, _ = sd.decide(state, sd.Tick(2.0, OK), sd.ShipConfig())
        self.assertEqual(run_events.of(state, sd.Tick(2.0, OK), new, 2.0), [])

    def test_a_wait_is_recorded_once(self):
        state = gating()
        for expected in (1, 0, 0):
            event = sd.GateVerdict("1", 126, "queue", "d1", admission_waiting=True)
            new, _ = sd.decide(state, event, sd.ShipConfig())
            self.assertEqual(len(run_events.of(state, event, new, 1.0)), expected)
            state, state.tasks["1"].status = new, "gating"

    def test_a_verdict_counts_when_it_is_taken_and_only_by_known_names(self):
        state = state_of(status="done")
        state.phase, state.audit_basis = "auditing", "normal:preferred"

        def step(state, event):
            new, _ = sd.decide(state, event, sd.ShipConfig())
            return new, [e for e in run_events.of(state, event, new, 1.0) if e["event"] == "audit"]
        _, [odd] = step(state, sd.AuditVerdict("SECRETX /Users/x", 1, [], []))
        self.assertEqual(odd["verdict"], "other")
        held, none = step(state, sd.AuditVerdict("APPROVED", 0, [], [], ["it wrote outside"]))
        self.assertEqual((none, held.audit_reviewed), ([], False))
        held.gates, held.pending_gates = {"g": {"task_id": None, "kind": "audit_guard"}}, []
        for answer, want in (("accept", ["APPROVED"]), ("reject", [])):
            new, found = step(held, sd.GateResolved("g", answer))
            self.assertEqual(([e["verdict"] for e in found], new.audit_reviewed), (want, bool(want)))

    def test_a_private_model_name_never_reaches_a_record(self):
        for name in ("claude/acme-corp-prod", "codex/123456789012", "claude/claude-sonnet-123456789012",
                     "claude/sonnet-12-34-56-78-90-12"):
            self.assertEqual(run_events._public(name).split("/")[1], "other", name)
        self.assertEqual(run_events._public("claude/claude-sonnet-5-5"), "claude/claude-sonnet-5-5")
        e = run_events.launched("audit", "", "claude/arn:aws:bedrock:us:123456789012:x", "my-host/secret", "substituted")
        self.assertEqual((e["requested"], e["reported"]), ("claude/other", "other/other"))

    def test_parallel_counts_tasks_that_could_overlap_in_different_repos(self):
        def t(tid, repo, *deps, review=False):
            return sd.TaskState(id=tid, repo=repo, deps=list(deps), human_review=review, verification="", type="")
        for expected, why, tasks in (
            (0, "no tasks", []),
            (1, "one repo runs one task at a time", [t("1", "a"), t("2", "a"), t("3", "a", "1")]),
            (2, "across levels: 2 and 3 overlap once 1 is done", [t("1", "api"), t("2", "api"), t("3", "admin", "1")]),
            (3, "independent", [t("1", "a"), t("2", "b"), t("3", "c")]),
            (2, "fan-out after a first task", [t("1", "a"), t("2", "b", "1"), t("3", "c", "1")]),
            (1, "a chain across repos", [t("1", "a"), t("2", "b", "1"), t("3", "c", "2")]),
            (1, "a transitive dependency through a third task", [t("3", "b", "2"), t("2", "a", "1"), t("1", "a")]),
            (1, "a review with no worker takes no slot", [t("1", "a"), t("2", "b", review=True)]),
            (1, "but still carries the dependency", [t("1", "a"), t("2", "x", "1", review=True), t("3", "b", "2")]),
            (1, "a cycle never hangs", [t("1", "a", "2"), t("2", "b", "1")]),
            (2, "a plan that is refused before it runs; here it must only not fail", [t("1", "a", "gone"), t("2", "b")]),
        ):
            self.assertEqual(run_events.parallel(tasks), expected, why)

    def test_nothing_here_can_reach_the_network(self):
        for name in ("run_events", "usage_report", "token_report", "failure_triage"):
            with open(os.path.join(LIB, name + ".py"), encoding="utf-8") as fh:
                tree = ast.parse(fh.read())
            used = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
            used |= {(n.module or "").split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
            self.assertFalse(used & {"socket", "urllib", "http", "ssl", "ftplib", "smtplib", "subprocess"}, name)


if __name__ == "__main__":
    unittest.main()
