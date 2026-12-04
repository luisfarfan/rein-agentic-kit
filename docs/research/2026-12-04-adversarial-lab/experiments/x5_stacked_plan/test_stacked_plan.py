"""X5: what REIN 2.5.2 does with a STACKED plan (change B's branch cut from change A's, A not integrated).

Deterministic: temporary git repos, a bare local "origin", a shell queue script that mimics
the consumer's candidate-handoff (develop must be an ancestor of HEAD); no agents, no Orca, no network.
REIN's lib and tests are imported read-only.

The stack uses the REAL series' sizes (the api stack-change-1,2,4,5,8): files added by each change
vs its predecessor 55, 34, 14, 10, 3  ->  files vs develop 55, 89, 103, 113, 116.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest

REIN = os.environ.get("REIN_ROOT", os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '..', '..', '..')))
sys.path.insert(0, os.path.join(REIN, "tests"))
sys.path.insert(0, os.path.join(REIN, "plugins", "rein", "lib"))

for k, v in (("GIT_AUTHOR_NAME", "t"), ("GIT_AUTHOR_EMAIL", "t@e.x"), ("GIT_COMMITTER_NAME", "t"),
             ("GIT_COMMITTER_EMAIL", "t@e.x"), ("GIT_CONFIG_GLOBAL", "/dev/null"), ("GIT_CONFIG_SYSTEM", "/dev/null")):
    os.environ[k] = v

import delivery  # noqa: E402
import gate_run  # noqa: E402
import guard  # noqa: E402
import integration_ready as ready  # noqa: E402
import ship  # noqa: E402
import ship_decide as sd  # noqa: E402
import ship_state as ss  # noqa: E402
from test_deferred_verification import gate_report  # noqa: E402

OWN = [55, 34, 14, 10, 3]
CUM = [sum(OWN[:i + 1]) for i in range(len(OWN))]
assert CUM == [55, 89, 103, 113, 116]
REPORT: dict = {}

RESOLVED = {"stack": "python", "commands": {"test": "pytest", "testOne": "pytest {target}"},
            "gate": {"affected": {"python": "pytest"}, "affectedMax": 40}}
OK_LIMITS = {"claude": {"session": 10.0, "weekly": 10.0}}
SHIP_CFG = {"ship": {"models": {"implement": ["claude/sonnet"], "audit": ["claude/sonnet"],
                                "auditRisky": ["claude/opus"]},
                     "largeChangeFiles": 25, "riskyPaths": ["**/auth/**", "**/payments/**", "**/migrations/**"]}}

# What the consumer's candidate-handoff.enqueue does that matters here (read from the plan repo/scripts):
# fetch develop; refuse unless develop is an ancestor of HEAD; the candidate is merge-base(develop, HEAD)..HEAD.
QUEUE = """#!/bin/sh
case "$1" in
  eligible) exit 0 ;;
  enqueue)
    git fetch -q --no-tags origin +refs/heads/develop:refs/remotes/origin/develop || exit 1
    base=$(git rev-parse refs/remotes/origin/develop); head=$(git rev-parse HEAD)
    if ! git merge-base --is-ancestor "$base" "$head"; then
      echo "develop moved to $base: rebase onto it, review what the rebase changed and enqueue again" >&2; exit 1
    fi
    git diff --name-only "$(git merge-base "$base" "$head")" "$head" | wc -l | tr -d ' ' > "$QUEUE_LOG/$2"
    exit 0 ;;
  status) exit 78 ;;
esac
"""


def git(path, *args, check=True):
    p = subprocess.run(["git", "-C", path, *args], capture_output=True, text=True)
    if check and p.returncode:
        raise RuntimeError("git %s: %s" % (args, p.stderr))
    return p.stdout.strip()


def fname(change, k):
    return "tests/test_%s.py" % hashlib.sha1(("%d-%d" % (change, k)).encode()).hexdigest()[:10]


def write(root, rel, text="x = 1\n"):
    full = os.path.join(root, rel)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w", encoding="utf-8") as fh:
        fh.write(text)


class World(unittest.TestCase):
    """origin (bare) + seed (pushes develop) + repo (the clone every change worktree hangs from)."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = os.path.realpath(tmp.name)
        self.origin = os.path.join(self.tmp, "origin.git")
        self.seed = os.path.join(self.tmp, "seed")
        self.repo = os.path.join(self.tmp, "repo")
        self.qlog = os.path.join(self.tmp, "queue-log")
        os.makedirs(self.qlog)
        os.environ["QUEUE_LOG"] = self.qlog
        subprocess.run(["git", "init", "-q", "--bare", "-b", "develop", self.origin], check=True)
        os.makedirs(self.seed)
        git(self.seed, "init", "-q", "-b", "develop")
        self.flow = {"gate": {"integrationReady": ["sh", "scripts/queue.sh"],
                              "affected": {"python": "pytest"}}, **SHIP_CFG}
        write(self.seed, "flow.config.json", json.dumps(self.flow))
        write(self.seed, "scripts/queue.sh", QUEUE)
        write(self.seed, "tests/test_base.py")
        git(self.seed, "add", ".")
        git(self.seed, "commit", "-qm", "base")
        git(self.seed, "remote", "add", "origin", self.origin)
        git(self.seed, "push", "-q", "origin", "develop")
        subprocess.run(["git", "clone", "-q", self.origin, self.repo], check=True)
        self.stack = []

    # ---- fixtures ---------------------------------------------------------------------------
    def build_stack(self, owns=OWN, extra=None):
        """Change i's worktree is cut from change i-1's branch (Orca's base ref stays origin/develop)."""
        prev = "origin/develop"
        extra = extra or {}
        for i, n in enumerate(owns):
            path = os.path.join(self.tmp, "wt%d" % i)
            git(self.repo, "worktree", "add", "-q", "-b", "change-%d" % i, path, prev)
            launch = git(path, "rev-parse", "HEAD")  # what REIN records as the first-launch head
            files = [fname(i, k) for k in range(n)]
            for f in files:
                write(path, f)
            for rel, text in extra.get(i, {}).items():
                write(path, rel, text)
                files.append(rel)
            git(path, "add", ".")
            git(path, "commit", "-qm", "change %d" % i)
            self.stack.append({"i": i, "path": path, "launch": launch, "files": files, "branch": "change-%d" % i,
                               "tip": git(path, "rev-parse", "HEAD")})
            prev = "change-%d" % i
        return self.stack

    def advance_develop(self, name="unrelated.txt"):
        git(self.seed, "pull", "-q", "origin", "develop")
        write(self.seed, name, "u\n")
        git(self.seed, "add", ".")
        git(self.seed, "commit", "-qm", "develop moves")
        git(self.seed, "push", "-q", "origin", "develop")
        git(self.repo, "fetch", "-q", "origin")

    def land(self, i, how):
        """Change i reaches origin/develop, by merge commit or squash."""
        git(self.repo, "push", "-q", "origin", "change-%d" % i, "--force")
        git(self.seed, "fetch", "-q", "origin")
        git(self.seed, "checkout", "-q", "develop")
        git(self.seed, "pull", "-q", "origin", "develop")
        if how == "merge":
            git(self.seed, "merge", "-q", "--no-ff", "-m", "merge %d" % i, "origin/change-%d" % i)
        else:
            git(self.seed, "merge", "-q", "--squash", "origin/change-%d" % i)
            git(self.seed, "commit", "-qm", "squash %d" % i)
        git(self.seed, "push", "-q", "origin", "develop")
        git(self.repo, "fetch", "-q", "origin")

    def driver(self, change, task_id="T1", **task_kw):
        drv = ship._Driver.__new__(ship._Driver)
        drv.state = ss.ShipState(change="c%d" % change["i"], plan_path="")
        drv.state.tasks[task_id] = ss.TaskState(id=task_id, repo="api", deps=[], human_review=False,
                                                verification="", type="implementation", status="gating",
                                                dispatch_id="d1", **task_kw)
        drv.state.worktrees = {"api": "wt%d" % change["i"]}
        drv.state.worktree_paths = {"api": change["path"]}
        drv.ctx = {"repos": {"api": {"worktreeBaseRef": "origin/develop"}}}
        drv.cfg = sd.ShipConfig.from_flow_config(self.flow)
        drv.said = []
        drv.say = drv.said.append
        drv.limits = lambda: OK_LIMITS
        drv.save = lambda: None
        drv.gate_log_path = lambda: ""
        drv.worktree_env = lambda repo, path: {}
        return drv

    def repo_gate_options(self, change):
        drv = self.driver(change)
        seen = []

        def runner(path, unit_only, timeout=900.0, **kw):
            seen.append(kw)
            return 0, gate_report()
        drv.gate_runner = runner
        drv.repo_gate_job(sd.RunRepoGate("api"))()
        return drv, seen[0], drv.said

    def affected(self, change, base, defer=False):
        return gate_run.plan(change["path"], RESOLVED, tier="task", base=base, defer_full_test=defer)

    def own(self, change):
        return set(change["files"])


class A_TaskTier(World):
    def test_a1_task_affected_is_cut_from_the_launch_head_so_a_stack_is_not_inflated(self):
        """(a) 2.5.2 selects a task's affected tests from the worktree HEAD at its first launch (= the
        predecessor's tip in a stack): only the task's own files count, as for an unstacked change."""
        rows = []
        for ch in self.build_stack():
            drv = self.driver(ch, gate_base=ch["launch"])
            base, why = drv.affected_base(drv.state.tasks["T1"])
            self.assertEqual(base, ch["launch"])
            plan = self.affected(ch, base)
            rows.append((ch["i"], len(plan["affected"]["targets"]), plan["affected"]["mode"]))
            self.assertEqual(len(ship.changed_files(ch["path"], base)), OWN[ch["i"]])
        REPORT["a1_task_affected_with_launch_head"] = rows
        # Only the first change (55 own files in ONE task here) is over affectedMax=40 -- as it would be unstacked.
        self.assertEqual([m for _i, _n, m in rows], ["full", "run", "run", "run", "run"])

    def test_a2_without_a_recorded_head_or_after_a_rewrite_the_base_is_develop_and_the_stack_counts_whole(self):
        """(a) Fallback: no launch head (older state) or head no longer an ancestor -> origin/develop ->
        cumulative counts (55, 89, 103, 113, 116 > affectedMax 40 -> `full` suite)."""
        rows = []
        for ch in self.build_stack():
            drv = self.driver(ch)  # no gate_base / launch_head recorded
            base, why = drv.affected_base(drv.state.tasks["T1"])
            self.assertEqual(base, "origin/develop")
            plan = self.affected(ch, base)
            rows.append((ch["i"], len(plan["affected"]["targets"]), plan["affected"]["mode"]))
        REPORT["a2_task_affected_fallback_develop"] = rows
        self.assertEqual([n for _i, n, _m in rows], CUM)
        self.assertTrue(all(m == "full" for _i, _n, m in rows))

    def test_a3_rebasing_the_stack_after_a_predecessor_moved_drops_the_launch_head(self):
        """(a)/(f) A rebased (force-pushed) -> B must be rebased on the new A; B's recorded launch head
        (old A tip) is no longer an ancestor -> REIN falls back to origin/develop for affected."""
        a, b = self.build_stack(OWN[:2])
        self.advance_develop()
        git(a["path"], "rebase", "-q", "origin/develop")                      # A rebased
        git(b["path"], "rebase", "-q", "--onto", "change-0", a["tip"])        # B moved onto new A
        drv = self.driver(b, gate_base=b["launch"])
        base, why = drv.affected_base(drv.state.tasks["T1"])
        REPORT["a3_after_predecessor_rebase"] = {"base": base, "why": why}
        self.assertEqual(base, "origin/develop")
        self.assertIn("not an ancestor", why)


class B_RepoGate(World):
    def test_b1_with_a_handoff_the_repo_gate_is_scoped_to_develop_and_defers_the_suite(self):
        """(b) gate.integrationReady resolves at origin/develop (nothing in lib knows the parent), so each
        change's repo gate is tier=task --base <develop> --defer-full-test; the affected set is the whole
        stack (> affectedMax) -> the test step is deferred, not run, per change."""
        rows = []
        for ch in self.build_stack():
            drv, opts, said = self.repo_gate_options(ch)
            self.assertEqual(opts["tier"], "task")
            self.assertTrue(opts["defer_full_test"])
            self.assertEqual(opts["base"], git(ch["path"], "rev-parse", "origin/develop"))
            plan = self.affected(ch, opts["base"], defer=True)
            rows.append((ch["i"], len(plan["affected"]["targets"]), plan["affected"]["mode"],
                         [s[0] for s in plan["steps"]], sorted(plan["skipped"])))
            self.assertEqual(drv.state.integration_bases["api"], opts["base"])
        REPORT["b1_repo_gate_with_handoff"] = rows
        self.assertEqual([n for _i, n, *_ in rows], CUM)
        self.assertTrue(all(m == "full" and "test" not in steps and skipped == ["test"]
                            for _i, _n, m, steps, skipped in rows))

    def test_b2_without_a_handoff_every_change_runs_the_whole_suite_in_its_worktree(self):
        """(b) A repo with no gate.integrationReady (the plan repo): tier full per change."""
        self.flow["gate"].pop("integrationReady")
        write(self.seed, "flow.config.json", json.dumps(self.flow))
        git(self.seed, "add", ".")
        git(self.seed, "commit", "-qm", "no handoff")
        git(self.seed, "push", "-q", "origin", "develop")
        git(self.repo, "fetch", "-q", "origin")
        runs = 0
        for ch in self.build_stack(OWN[:3]):
            _drv, opts, said = self.repo_gate_options(ch)
            self.assertEqual(opts["tier"], "full")
            self.assertNotIn("defer_full_test", opts)
            self.assertTrue(any("integration handoff unavailable" in s for s in said))
            runs += 1
        REPORT["b2_full_gates_without_handoff"] = runs
        self.assertEqual(runs, 3)

    def test_b3_a_predecessor_that_edits_the_handoff_script_disables_the_handoff_for_every_successor(self):
        """(b)/(d) _handoff compares the WORKTREE's flow.config.json/script with develop: A's edit is B's
        'differs from the base' -> the full gate runs here for B and all later changes."""
        ch = self.build_stack(OWN[:2], extra={0: {"scripts/queue.sh": QUEUE + "# edited by A\n"}})
        for c in ch:
            command, why = ready.resolve(c["path"], ready.base_commit(c["path"], "origin/develop"))
            self.assertEqual(command, ())
            self.assertIn("differs from the base", why)
        REPORT["b3_handoff_script_edited_by_A"] = why

    def test_b4_the_guard_charges_a_predecessors_declared_gate_config_to_the_successor(self):
        """(wrong scope) The guard judges a task against the change's base (origin/develop). A's declared
        flow.config.json edit is in B's diff; B declares nothing -> 'it changes flow.config.json ... revert'."""
        flow = dict(self.flow, commands={"test": "pytest"})
        ch = self.build_stack(OWN[:2], extra={0: {"flow.config.json": json.dumps(flow)}})
        b = ch[1]
        vs_develop = guard.check(b["path"], "origin/develop", RESOLVED, allowed=())
        vs_a = guard.check(b["path"], ch[0]["tip"], RESOLVED, allowed=())
        REPORT["b4_guard"] = {"vs_develop": [p[:60] for p in vs_develop], "vs_A_tip": vs_a}
        self.assertTrue(any("flow.config.json" in p for p in vs_develop))
        self.assertEqual(vs_a, [])


class C_Audit(World):
    def changed(self, ch, base):
        return ship.changed_files(ch["path"], base)

    def choice(self, files):
        cfg = sd.ShipConfig.from_flow_config(self.flow)
        (agent, model), _allowed = sd.audit_choice(["api/" + f for f in files], ["claude"], cfg, OK_LIMITS)
        return "%s/%s" % (agent, model)

    def test_c1_the_audit_receives_the_cumulative_diff_and_is_routed_opus_by_the_predecessors_files(self):
        rows = []
        for ch in self.build_stack():
            drv = self.driver(ch)
            ev = drv.compute_changes()
            cum = [f[len("api/"):] for f in ev.changed_files]
            own_only = self.changed(ch, ch["launch"])
            rows.append({"change": ch["i"], "audit_files": len(cum), "own_files": len(own_only),
                         "inflation": round(len(cum) / len(own_only), 1),
                         "audited_as": self.choice(cum), "own_alone_would_be": self.choice(own_only)})
            self.assertEqual(len(cum), CUM[ch["i"]])
            self.assertEqual(len(own_only), OWN[ch["i"]])
        REPORT["c1_audit_scope"] = rows
        self.assertEqual([r["audited_as"] for r in rows], ["claude/opus"] * 5)
        self.assertEqual([r["own_alone_would_be"] for r in rows],
                         ["claude/opus", "claude/opus", "claude/sonnet", "claude/sonnet", "claude/sonnet"])

    def test_c2_a_risky_path_in_a_predecessor_makes_a_three_file_successor_a_risky_audit(self):
        ch = self.build_stack([2, 3], extra={0: {"src/migrations/0001_x.py": "# m\n"}})
        drv = self.driver(ch[1])
        cum = [f[4:] for f in drv.compute_changes().changed_files]
        own = self.changed(ch[1], ch[1]["launch"])
        REPORT["c2_risky"] = {"own": self.choice(own), "stacked": self.choice(cum), "stacked_files": len(cum),
                              "own_files": len(own)}
        self.assertEqual(self.choice(own), "claude/sonnet")
        self.assertEqual(self.choice(cum), "claude/opus")

    def test_c3_the_audit_brief_lists_at_most_50_files_so_most_of_a_stack_is_not_named(self):
        rows = []
        for ch in self.build_stack():
            drv = self.driver(ch)
            drv.compute_changes()
            spec = ship.build_audit_spec({"why": "w"}, drv.changed_by_wt, "profile", ch["path"], "c", [])
            listed = {l.split("changed: ", 1)[1] for l in spec.splitlines() if l.strip().startswith("changed: ")}
            own_listed = len(listed & self.own(ch))
            rows.append({"change": ch["i"], "listed": len(listed), "diff": CUM[ch["i"]],
                         "own": OWN[ch["i"]], "own_listed": own_listed})
            self.assertLessEqual(len(listed), 50)
        REPORT["c3_audit_brief_listing"] = rows
        self.assertEqual([r["listed"] for r in rows], [50, 50, 50, 50, 50])

    def test_c4_worktreebaseref_at_the_predecessor_would_scope_the_audit_but_costs_the_handoff(self):
        """Config knob (no REIN change): base ref = predecessor branch -> own-only diff, no scoped gate."""
        a, b = self.build_stack(OWN[:2])
        drv = self.driver(b)
        drv.ctx = {"repos": {"api": {"worktreeBaseRef": "change-0"}}}
        ev = drv.compute_changes()
        self.assertEqual(len(ev.changed_files), OWN[1])
        drv2 = self.driver(b)
        drv2.ctx = {"repos": {"api": {"worktreeBaseRef": "change-0"}}}
        seen = []
        drv2.gate_runner = lambda path, unit_only, timeout=900.0, **kw: (seen.append(kw) or (0, gate_report()))
        drv2.repo_gate_job(sd.RunRepoGate("api"))()
        REPORT["c4_base_at_predecessor"] = {"audit_files": len(ev.changed_files), "gate_tier": seen[0]["tier"],
                                            "say": [s for s in drv2.said if "handoff" in s]}
        self.assertEqual(seen[0]["tier"], "full")
        self.assertNotIn("defer_full_test", seen[0])
        self.assertIn("is not yet in origin/develop", " ".join(drv2.said))
        self.assertNotIn("api", drv2.state.integration_bases)


class D_Handoff(World):
    def test_d1_resolve_succeeds_at_develop_and_fails_at_the_predecessor_tip(self):
        rows = []
        for ch in self.build_stack(OWN[:3]):
            at_dev = ready.resolve(ch["path"], ready.base_commit(ch["path"], "origin/develop"))
            at_pred = ready.resolve(ch["path"], ch["launch"]) if ch["i"] else None
            rows.append((ch["i"], bool(at_dev[0]), at_pred and at_pred[1]))
            self.assertEqual(at_dev, (("sh", "scripts/queue.sh"), ""))
            if ch["i"]:
                self.assertIn("is not yet in origin/develop", at_pred[1])
        REPORT["d1_resolve"] = rows


class E_Enqueue(World):
    def enqueue(self, ch):
        said = []
        base = ready.base_commit(ch["path"], "origin/develop")
        ok = ready.enqueue(ch["path"], base, "stack-change-%d" % ch["i"], ch["path"], said.append)
        return ok, said, base

    def test_e1_each_change_hands_the_cumulative_stack_to_the_queue_while_develop_has_not_moved(self):
        rows = []
        for ch in self.build_stack():
            ok, said, _ = self.enqueue(ch)
            with open(os.path.join(self.qlog, "stack-change-%d" % ch["i"])) as fh:
                candidate = int(fh.read())
            rows.append({"change": ch["i"], "accepted": ok, "candidate_files": candidate, "own": OWN[ch["i"]]})
        REPORT["e1_enqueue_unmoved"] = rows
        self.assertTrue(all(r["accepted"] for r in rows))
        self.assertEqual([r["candidate_files"] for r in rows], CUM)

    def test_e2_once_develop_moves_every_successor_is_refused_and_finish_returns_126(self):
        ch = self.build_stack(OWN[:2])
        self.advance_develop()
        ok, said, _ = self.enqueue(ch[1])
        REPORT["e2_enqueue_after_develop_moved"] = said
        self.assertFalse(ok)
        self.assertIn("integration handoff pending", said[0])
        self.assertIn("rebase onto it", said[0])

    def test_e3_the_50_file_cap_of_the_audit_brief_vs_a_queue_that_demands_review_coverage_of_every_path(self):
        """EMULATION of the consumer integration-candidate.source_review (read, not run): every path in
        merge-base(develop, head)..head needs review coverage. If the auditor's --files follow the brief's
        `changed:` list (<= 50), a stack past 50 files has paths with no coverage."""
        rows = []
        for ch in self.build_stack():
            drv = self.driver(ch)
            drv.compute_changes()
            spec = ship.build_audit_spec({"why": "w"}, drv.changed_by_wt, "profile", ch["path"], "c", [])
            listed = {l.split("changed: ", 1)[1] for l in spec.splitlines() if l.strip().startswith("changed: ")}
            diff = set(ship.changed_files(ch["path"], "origin/develop"))
            rows.append({"change": ch["i"], "paths": len(diff), "uncovered_if_brief_list": len(diff - listed)})
        REPORT["e3_review_coverage_emulation"] = rows
        self.assertEqual([r["uncovered_if_brief_list"] for r in rows], [5, 39, 53, 63, 66])

    def test_e4_delivery_is_never_integrated_by_ancestry_until_the_tip_lands(self):
        ch = self.build_stack(OWN[:2])
        a, b = ch
        base = ready.base_commit(b["path"], "origin/develop")
        head = git(b["path"], "rev-parse", "HEAD")
        state0 = delivery.repo_delivery(b["path"], head, base, "chg-b", "reviewed")
        self.land(0, "merge")
        state_a = delivery.repo_delivery(b["path"], head, base, "chg-b", "reviewed")
        git(b["path"], "fetch", "-q", "origin")
        self.land(1, "merge")
        state_both = delivery.repo_delivery(b["path"], head, base, "chg-b", "reviewed")
        REPORT["e4_delivery_merge"] = [state0[0], state_a[0], state_both[0]]
        self.assertEqual([state0[0], state_a[0], state_both[0]], ["reviewed", "reviewed", "integrated"])

    def test_e5_with_squash_merges_the_stack_tip_can_never_be_proven_integrated_by_ancestry(self):
        a, b = self.build_stack(OWN[:2])
        base = ready.base_commit(b["path"], "origin/develop")
        head = git(b["path"], "rev-parse", "HEAD")
        self.land(0, "squash")
        self.land(1, "squash")
        out = delivery.repo_delivery(b["path"], head, base, "chg-b", "reviewed")
        REPORT["e5_delivery_squash"] = out[0]
        self.assertEqual(out[0], "reviewed")


class F_PredecessorLands(World):
    def test_f1_merge_commit_of_A_shrinks_B_diff_but_a_stale_base_binding_and_the_queue_still_say_rebase(self):
        a, b = self.build_stack(OWN[:2])
        drv, opts, _ = self.repo_gate_options(b)        # binds integration_bases[api] = old develop SHA
        stale = drv.state.integration_bases["api"]
        self.land(0, "merge")
        git(b["path"], "fetch", "-q", "origin")
        fresh = len(ship.changed_files(b["path"], "origin/develop"))   # live ref: merge-base moved to A's tip
        drv.compute_changes()                                            # binding wins over the live ref
        bound = len(drv.changed_by_wt[b["path"]])
        ok, said = ready.enqueue(b["path"], stale, "chg-b", b["path"], (m := []).append), m
        REPORT["f1_merge_commit"] = {"diff_vs_live_develop": fresh, "diff_vs_stale_binding": bound,
                                     "enqueue_ok": ok, "say": said[0][:90]}
        self.assertEqual((fresh, bound), (OWN[1], CUM[1]))
        self.assertFalse(ok)
        self.assertIn("rebase onto it", said[0])
        git(b["path"], "rebase", "-q", "origin/develop")
        ok2 = ready.enqueue(b["path"], stale, "chg-b", b["path"], lambda m: None)
        self.assertTrue(ok2)
        with open(os.path.join(self.qlog, "chg-b")) as fh:
            self.assertEqual(int(fh.read()), OWN[1])

    def test_f2_squash_of_A_leaves_B_diff_cumulative_until_B_is_rebased_onto_develop(self):
        a, b = self.build_stack(OWN[:2])
        self.land(0, "squash")
        git(b["path"], "fetch", "-q", "origin")
        before = len(ship.changed_files(b["path"], "origin/develop"))
        git(b["path"], "rebase", "-q", "--onto", "origin/develop", "change-0")
        after = len(ship.changed_files(b["path"], "origin/develop"))
        REPORT["f2_squash"] = {"diff_before_rebase": before, "diff_after_rebase_onto": after}
        self.assertEqual((before, after), (CUM[1], OWN[1]))


def tearDownModule():
    out = os.environ.get("X5_REPORT", os.path.join(os.path.dirname(os.path.abspath(__file__)), "report.json"))
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(REPORT, fh, indent=1, default=str)


if __name__ == "__main__":
    unittest.main()
