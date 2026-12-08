#!/usr/bin/env python3
"""The PROXIMA canary: REIN 3.0 as the consumer, PROXIMA Engineering as the certifier, end to end.

Every scenario builds its own repositories (lib/world.py) and runs the real commands of both sides:
  REIN:         rein review record | rein status | rein gate           (the candidate under test)
  Engineering:  integration-queue.py enqueue/tick/status through scripts/integration-queue-hook.sh,
                candidate-handoff.py through scripts/integration-handoff.sh, rein_episodes.py,
                execution_engine.py.
Only GitHub is replaced (lib/bin/gh, lib/bin/canary-ssh). Usage: canary.py REIN_BIN ENGINEERING_DIR WORKDIR OUTDIR
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import textwrap
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import world as W  # noqa: E402

SHA40 = "a" * 40
ENGINE = ""
ROWS: list[dict] = []
SCENARIOS: list = []
KEEP: dict = {}


class NotExecuted(Exception):
    pass


def scenario(sid, kinds=("queue", "handoff"), legacy=False, **opts):
    def register(function):
        SCENARIOS.append((sid, function, kinds, legacy, opts))
        return function
    return register


def short(text, n=14):
    return (text or "")[:n]


# -- shared setups --------------------------------------------------------------------------------------------

def integrate(w, text="VALUE = 1\n"):
    """A reviewed commit that goes through the real certifier to `integrated`; returns the reviewed head."""
    head = w.commit(text)
    w.review()
    if w.kind == "queue":
        w.queue("enqueue", w.change, "--review-root", w.wt, "--urgent", note="Engineering: enqueue")
        w.queue("tick", "--quiet", note="Engineering: tick (compose + push the candidate)")
        batch = w.queue_state()["active"]["candidate"]
        w.github_run(batch["candidate"], batch["ref"].removeprefix("refs/heads/"))
        w.queue("tick", "--quiet", note="Engineering: tick (CI green, evidence checked, publish to develop)")
    else:
        w.handoff("enqueue", w.change, w.wt, note="Engineering: handoff enqueue (push verification/<change>)")
        w.github_run(head, f"verification/{w.change}")
        w.git("push", "-q", "origin", f"{head}:develop", note="the maintainer's fast-forward of develop")
    return head


def enqueue_only(w):
    head = w.commit("VALUE = 1\n")
    w.review()
    if w.kind == "queue":
        w.queue("enqueue", w.change, "--review-root", w.wt, "--urgent", note="Engineering: enqueue")
    else:
        w.handoff("enqueue", w.change, w.wt, note="Engineering: handoff enqueue")
    return head


def verifying(w):
    head = enqueue_only(w)
    if w.kind == "queue":
        w.queue("tick", "--quiet", note="Engineering: tick (candidate pushed)")
        batch = w.queue_state()["active"]["candidate"]
        w.github_run(batch["candidate"], batch["ref"].removeprefix("refs/heads/"), status="in_progress")
        w.queue("tick", "--quiet", note="Engineering: tick (run still in progress)")
    else:
        w.github_run(head, f"verification/{w.change}", status="in_progress")
    return head


def raw_status(w, head=None, via="hook", change=None):
    """The certifier's own answer (no REIN): `(exit code, parsed JSON or None, Result)`."""
    change = change or w.change
    if via == "hook":
        args = ["status", change, *(["--head", head] if head is not None else [])]
        done = w.hook(*args, note=f"Engineering hook: status{' --head' if head is not None else ''}")
    elif w.kind == "queue":
        args = ["status", "--change", change, *(["--head", head] if head is not None else [])]
        done = w.queue(*args, check=False, note="Engineering worker: status")
    else:
        args = ["status", change, *(["--head", head] if head is not None else [])]
        done = w.handoff(*args, check=False, note="Engineering worker: status")
    try:
        return done.code, done.json(), done
    except ValueError:
        return done.code, None, done


def test_check(report):
    if not report:
        return {}
    for check in report["verification"]["checks"]:
        if check["id"] == "test":
            return check
    return {}


def rein_verdict(w, change=None):
    done, report = w.status(change)
    check = test_check(report)
    return {"exit": done.code, "state": check.get("state"), "reason": check.get("reason"),
            "verification": (report or {}).get("verification", {}).get("state"),
            "review": (report or {}).get("review", {}).get("state"), "report": report, "calls": w.certifier_calls()}


def describe(v):
    base = f"exit {v['exit']}; test={v['state']}"
    if v["reason"]:
        base += f" ({v['reason']})"
    return base


def judge(w, certified, reason_has=(), asked=None, not_asked=False, change=None, exit_must=None):
    """`rein status` through the real certifier, judged on the covered check (and the exit)."""
    v = rein_verdict(w, change)
    ok = (v["state"] == "certified" and v["verification"] == "passed") if certified else (
        v["exit"] != 0 and v["state"] != "certified" and v["verification"] != "passed")
    if certified is False:
        ok = ok and v["state"] == "not_observed"
    for fragment in reason_has:
        ok = ok and fragment in (v["reason"] or "")
    calls = v["calls"]
    if asked is not None:
        ok = ok and any(f"--head {asked}" in line for line in calls)
    if not_asked:
        ok = ok and not calls
    if exit_must is not None:
        ok = ok and v["exit"] == exit_must
    observed = describe(v) + ("; certifier asked: " + "; ".join(l.split("status", 1)[-1].strip().replace(str(w.wt), "<wt>")
                                                                  for l in calls) if calls else "; certifier not asked")
    return ok, observed, v


def lines(*parts):
    return " ".join(p for p in parts if p)


KIND = {"queue": "queue-backed hook (integration-queue-hook.sh -> integration-queue.py)",
        "handoff": "candidate handoff (integration-handoff.sh -> candidate-handoff.py)"}


# -- A: the certifier's answer about a reviewed commit ----------------------------------------------------------------

@scenario("A1")
def a1(w):
    head = integrate(w)
    ok, observed, v = judge(w, True, reason_has=("certifier: integrated",), asked=head)
    ran = w.mark.exists()
    code, answer, _ = raw_status(w, head)
    ok = ok and not ran and answer["head"] == head and answer["state"] == "integrated" and w.last_gate.code == 0
    return dict(setup=f"{KIND[w.kind]}: reviewed commit {short(head)} integrated with a recorded CI run; HEAD = that commit; `rein gate` run first",
                expected="certifier answers integrated with head = HEAD; REIN: covered check test=certified, verification passed; the covered test is not run here",
                observed=observed + f"; certifier head={short(answer['head'])} state={answer['state']}; gate exit {w.last_gate.code}, test ran here: {ran}; overall review={v['review']}",
                ok=ok)


@scenario("A1x")
def a1x(w):
    head = integrate(w)
    v = rein_verdict(w)
    detail = v["report"]["review"]["reason"] if v["report"] and v["review"] != "approved" else ""
    ok = v["exit"] == 0 and v["state"] == "certified"
    return dict(setup=f"{KIND[w.kind]}: as A1; the whole `rein status` verdict (not only the covered check). The change was reviewed by REIN 3.0, as the queue requires",
                expected="REIN stands: exit 0 (check certified and the review that the queue itself required is still current)",
                observed=f"exit {v['exit']}; test={v['state']}; review={v['review']}" + (f" ({detail[:150]})" if detail else ""), ok=ok)


@scenario("A2")
def a2(w):
    first = w.commit("VALUE = 'implementation one'\n")
    w.review()
    other = w.commit("VALUE = 'implementation two'\n")  # same change name, another commit
    w.git("checkout", "-q", "--detach", first)
    # the queue/handoff integrates `first` for the change name
    if w.kind == "queue":
        w.queue("enqueue", w.change, "--review-root", w.wt, "--urgent")
        w.queue("tick", "--quiet")
        batch = w.queue_state()["active"]["candidate"]
        w.github_run(batch["candidate"], batch["ref"].removeprefix("refs/heads/"))
        w.queue("tick", "--quiet")
    else:
        w.handoff("enqueue", w.change, w.wt)
        w.github_run(first, f"verification/{w.change}")
        w.git("push", "-q", "origin", f"{first}:develop")
    w.git("checkout", "-q", "--detach", other)
    w.review()
    ok, observed, v = judge(w, False, asked=other)
    code, answer, _ = raw_status(w, other)
    ok = ok and answer["head"] == first and answer["head"] != other
    note = f"certifier answered state={answer['state']} head={short(answer['head'])} (integrated one: {short(first)}; asked: {short(other)})"
    return dict(setup=f"{KIND[w.kind]}: change {w.change} integrated at {short(first)}; HEAD is another commit {short(other)} of the same change name (reviewed)",
                expected="answer names the other head; REIN: test=not_observed, exit != 0",
                observed=observed + "; " + note, ok=ok)


@scenario("A3")
def a3(w):
    w.commit("VALUE = 1\n")
    w.review()
    ok, observed, v = judge(w, False, reason_has=("certifier: unknown",))
    return dict(setup=f"{KIND[w.kind]}: reviewed commit, never enqueued/handed off",
                expected="certifier says unknown; REIN: test=not_observed, exit != 0", observed=observed, ok=ok)


@scenario("A4a")
def a4a(w):
    enqueue_only(w)
    ok, observed, v = judge(w, False, reason_has=("certifier: waiting",))
    return dict(setup=f"{KIND[w.kind]}: change enqueued, CI not started",
                expected="certifier says waiting; REIN: not_observed, exit != 0", observed=observed, ok=ok)


@scenario("A4b")
def a4b(w):
    verifying(w)
    ok, observed, v = judge(w, False, reason_has=("certifier: verifying",))
    return dict(setup=f"{KIND[w.kind]}: candidate pushed, its CI run in progress",
                expected="certifier says verifying; REIN: not_observed, exit != 0", observed=observed, ok=ok)


@scenario("A5a")
def a5a(w):
    head = enqueue_only(w)
    if w.kind == "queue":
        w.queue("tick", "--quiet")
        batch = w.queue_state()["active"]["candidate"]
        w.github_run(batch["candidate"], batch["ref"].removeprefix("refs/heads/"), conclusion="failure", failed_step="Ruff lint")
        w.queue("tick", "--quiet", note="Engineering: tick (CI red)")
    else:
        w.github_run(head, f"verification/{w.change}", conclusion="failure")
    ok, observed, v = judge(w, False, reason_has=("certifier: failed",))
    return dict(setup=f"{KIND[w.kind]}: candidate's CI run ended in failure",
                expected="certifier says failed; REIN: not_observed, exit != 0", observed=observed, ok=ok)


@scenario("A5b")
def a5b(w):
    w.commit("VALUE = 1\n")
    w.review()
    w.commit("VALUE = 2  # edited after the approval\n")
    if w.kind == "queue":
        refused = w.queue("enqueue", w.change, "--review-root", w.wt, "--urgent", check=False, note="Engineering: enqueue (must be refused)")
    else:
        refused = w.handoff("enqueue", w.change, w.wt, check=False, note="Engineering: handoff enqueue (must be refused)")
    w.review()  # REIN's own state: a current approval of HEAD, so only the certifier decides
    ok, observed, v = judge(w, False, reason_has=("certifier: unknown",))
    ok = ok and refused.code != 0
    return dict(setup=f"{KIND[w.kind]}: commit edited after its approval; enqueue rejected by Engineering",
                expected="enqueue exit != 0 (rejected); certifier unknown; REIN: not_observed, exit != 0",
                observed=f"enqueue exit {refused.code} ({refused.stderr.strip().splitlines()[-1][:80] if refused.stderr.strip() else ''}); " + observed, ok=ok)


@scenario("A6")
def a6(w):
    old = integrate(w)
    new = w.commit("VALUE = 2  # after the integration\n", message="c1: follow-up")
    w.review()
    ok, observed, v = judge(w, False, asked=new)
    code, answer, _ = raw_status(w, new)
    ok = ok and answer["head"] != new and answer["head"] == old
    return dict(setup=f"{KIND[w.kind]}: {short(old)} integrated, then a new local commit {short(new)} on top (HEAD moved)",
                expected="answer is about the old head; REIN: not_observed, exit != 0",
                observed=observed + f"; certifier answered state={answer['state']} head={short(answer['head'])}", ok=ok)


@scenario("A7")
def a7(w):
    head = integrate(w)
    (w.wt / w.path).write_text("VALUE = 'edited after certification'\n")
    ok, observed, v = judge(w, False, not_asked=True, reason_has=("working tree has changes",))
    return dict(setup=f"{KIND[w.kind]}: as A1 plus an uncommitted edit of {w.path}",
                expected="REIN does not count the certifier (and does not ask it); not_observed, exit != 0",
                observed=observed, ok=ok)


@scenario("A8a")
def a8a(w):
    head = w.commit("VALUE = 1\n")
    w.review()
    if w.kind == "queue":
        w.queue("enqueue", w.change, "--review-root", w.wt, "--urgent")
        w.queue("tick", "--quiet")
        batch = w.queue_state()["active"]["candidate"]
        w.git("push", "-q", "origin", f"{batch['candidate']}:develop", cwd=w.clone, note="someone pushes the candidate to develop by hand (no CI run seen by the queue)")
        w.queue("tick", "--quiet", note="Engineering: tick (the candidate reached develop without the queue publishing it)")
        entry = w.queue_state()["entries"][w.change]
        setup_note = f"entry {entry['status']}, proof {json.dumps({k: entry['proof'].get(k) for k in ('run_id', 'note')})}"
    else:
        w.handoff("enqueue", w.change, w.wt)
        w.git("push", "-q", "origin", f"{head}:develop", note="develop got the commit with no CI run of the candidate")
        setup_note = "develop has the commit, no CI run on verification/<change>"
    ok, observed, v = judge(w, False, reason_has=("certifier: unknown",), asked=head)
    code, answer, _ = raw_status(w, head)
    ok = ok and answer["state"] == "unknown" and "CI run" in (answer["diagnostic"] or "")
    return dict(setup=f"{KIND[w.kind]}: commit reached develop but no CI run is recorded ({setup_note})",
                expected="Engineering answers unknown (diagnostic names the missing CI run); REIN: not_observed, exit != 0",
                observed=observed + f"; certifier diagnostic: {answer['diagnostic']}", ok=ok)


@scenario("A8b")
def a8b(w):
    head = integrate(w)
    w.git("update-ref", "refs/heads/develop", w.base, cwd=w.bare, note="origin/develop is reset to the old base")
    ok, observed, v = judge(w, False, asked=head)
    code, answer, _ = raw_status(w, head)
    if w.kind == "queue":
        ok = ok and answer["state"] == "unknown" and "not reachable from origin/develop" in (answer["diagnostic"] or "")
        want = "Engineering answers unknown (candidate not reachable from origin/develop)"
    else:
        ok = ok and answer["state"] != "integrated"
        want = "Engineering does not answer integrated (develop lacks the candidate)"
    return dict(setup=f"{KIND[w.kind]}: {short(head)} integrated, then origin/develop is force-reset to the old base",
                expected=want + "; REIN: not_observed, exit != 0",
                observed=observed + f"; certifier state={answer['state']} diagnostic={answer['diagnostic']}", ok=ok)


@scenario("A9a")
def a9a(w):
    integrate(w)
    if w.kind == "queue":
        w.git("config", "--local", "proxima.integrationQueue", str(w.dir / "absent.py"), cwd=w.clone)
    else:
        w.env["PROXIMA_HANDOFF_PATH"] = str(w.dir / "absent.py")
    code, _answer, done = raw_status(w, w.rev())
    ok, observed, v = judge(w, False, reason_has=("unreachable", "exit 78"))
    return dict(setup=f"{KIND[w.kind]}: A1's state but the worker is missing (hook exits 78)",
                expected="hook exit 78; REIN: not_observed, exit != 0, reason says the queue does not support `status` (exit 78)",
                observed=f"hook exit {code}; " + observed, ok=ok and code == 78)


@scenario("A9b")
def a9b(w):
    integrate(w)
    hook = w.wt / "scripts" / w.hook_name
    hook.write_text(hook.read_text() + "# edited\n")
    w.git("add", "-A")
    w.git("commit", "-qm", "edit the certifier script (committed, so the tree is clean)")
    w.review(files=[w.path, f"scripts/{w.hook_name}"])
    ok, observed, v = judge(w, False, reason_has=("unreachable", "differs from the base"), not_asked=True)
    return dict(setup=f"{KIND[w.kind]}: A1's state, then the certifier script is edited in a commit",
                expected="REIN refuses a certifier script changed since the base: not_observed, exit != 0, says so",
                observed=observed, ok=ok)


@scenario("A9c")
def a9c(w):
    integrate(w)
    w.git("remote", "set-url", "origin", f"git@github.com:luisfarfan/{w.repo}-fork.git", cwd=w.clone, note="origin no longer the canonical one")
    code, _answer, done = raw_status(w, w.rev())
    ok, observed, v = judge(w, False, reason_has=("unreachable",))
    return dict(setup=f"{KIND[w.kind]}: A1's state, then origin is not the canonical remote (worker refuses)",
                expected="worker exits non-zero (not 0); REIN: not_observed, exit != 0, with the reason",
                observed=f"hook exit {code} ({(done.stderr.strip().splitlines() or [''])[-1][:90]}); " + observed, ok=ok and code != 0)


MALFORMED = ["", "abc", "a" * 12, "G" * 40, "A" * 40, "a" * 39, "a" * 41, "HEAD", " " + "a" * 40, "a" * 40 + "\n", "g" * 40]


@scenario("A10")
def a10(w):
    head = integrate(w)
    bad, details = [], []
    for value in MALFORMED + [head.upper(), head[:12], head + "0", f" {head}"]:
        code, answer, done = raw_status(w, value, via="worker")
        good = code == 0 and answer is not None and answer["state"] == "unknown" and answer["head"] is None
        if not good:
            bad.append(repr(value))
    code, answer, done = raw_status(w, "-h", via="worker")
    option_like = f"option-like `-h`: worker exit {code}"
    hook_code, hook_answer, _ = raw_status(w, "nonsense", via="hook")
    hook_ok = hook_code == 0 and hook_answer["state"] == "unknown" and hook_answer["head"] is None
    ok = not bad and hook_ok and not (code == 0 and answer and answer["state"] in ("integrated", "published"))
    return dict(setup=f"{KIND[w.kind]}: A1's state; `--head` malformed values passed directly to the worker ({len(MALFORMED) + 4} values) and through the hook",
                expected="every malformed value -> exit 0, state unknown, head null; (an option-like value is a usage error, never integrated)",
                observed=(f"{len(MALFORMED) + 4 - len(bad)}/{len(MALFORMED) + 4} unknown" + (f"; WRONG: {', '.join(bad)}" if bad else "")
                          + f"; hook with `nonsense`: exit {hook_code} state {hook_answer and hook_answer['state']}; {option_like}"),
                ok=ok)


@scenario("N1", kinds=("queue", "handoff"))
def n1(w):
    """Negative control: the harness must be able to see a certification that is not warranted."""
    old = integrate(w)
    w.commit("VALUE = 2  # after the integration\n", message="c1: follow-up")
    w.review()
    w.env["CANARY_LIE"] = "echo-head"
    v = rein_verdict(w)
    ok, _observed, _v = judge(w, False)
    return dict(setup=f"{KIND[w.kind]}: A6's state, but the certifier is made to vouch by change name (repeats whatever --head it is asked)",
                expected="HARNESS CHECK: the judge of A2/A6 must flag this (REIN trusts an echoed head, so the judge's `not certified` expectation fails)",
                observed=f"REIN: {describe(v)}; the A6 judge returns {'ok' if ok else 'FAIL'} for it",
                ok=(v["state"] == "certified" and not ok))


@scenario("K1", kinds=("handoff",))
def k1(w):
    hooks = w.run.eng / "docs/rein-3/hooks"
    a, b = (hooks / "proxima-admin/scripts/integration-handoff.sh"), (hooks / "proxima-storefront-v2/scripts/integration-handoff.sh")
    same = a.read_bytes() == b.read_bytes()
    return dict(setup="the proxima-admin and proxima-storefront-v2 hook scripts in docs/rein-3/hooks",
                expected="byte-identical, so the admin canary stands for storefront-v2 too",
                observed=f"identical: {same}", ok=same)


# -- C1: compatibility with REIN 2.5.2 -------------------------------------------------------------------------------

OLD = {}


def old_worker(run):
    """Engineering as it was before the --head work (the parent of 00fabdef), extracted read-only with git archive."""
    if "path" in OLD:
        return OLD["path"]
    target = run.workdir / "eng-before"
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    history = os.environ.get("CANARY_ENG_GIT") or str(run.eng)
    parent = subprocess.run(["git", "-C", history, "rev-parse", "00fabdef^"], capture_output=True, text=True)
    if parent.returncode:
        raise NotExecuted("Engineering history does not contain 00fabdef (the commit that added `status --head`)")
    archive = subprocess.run(["git", "-C", history, "archive", "00fabdef^", "scripts", "policy"], capture_output=True)
    subprocess.run(["tar", "-x", "-C", str(target)], input=archive.stdout, check=True)
    OLD["path"], OLD["commit"] = target, parent.stdout.strip()
    return target


def compat(w, label, make_state):
    """The 2.5.2 form `status <change>` of the new worker equals the answer the worker gave before --head, minus `head`."""
    state = make_state(w)
    old = old_worker(w.run) / "scripts" / ("integration-queue.py" if w.kind == "queue" else "candidate-handoff.py")
    args = (["status", "--change", w.change] if w.kind == "queue" else ["status", w.change])
    before = w.sh(["python3", old, "--repo", w.wt, *args], cwd=w.wt, check=False, note="Engineering BEFORE --head (2.5.2 era): status")
    code, now, done = raw_status(w, None, via="hook")
    try:
        old_answer = before.json()
    except ValueError:
        old_answer = None
    if old_answer is None or now is None:
        return dict(setup=f"{KIND[w.kind]}: {label}", expected="same JSON as before", observed=f"unparsable: {before.text[:100]} / {done.text[:100]}", ok=False)
    extra = set(now) - set(old_answer)
    same = {k: v for k, v in now.items() if k != "head"} == old_answer
    return dict(setup=f"{KIND[w.kind]}: {label} (2.5.2 form `status <change>`, no --head)",
                expected="same fields and values as Engineering answered before --head (2.5.2 contract), plus only `head`",
                observed=f"state={now['state']}; fields now - before = {sorted(extra)}; equal otherwise: {same}; hook exit {code}",
                ok=same and extra == {"head"} and code == 0)


@scenario("C1a")
def c1a(w):
    return compat(w, "integrated change", integrate)


@scenario("C1b")
def c1b(w):
    return compat(w, "change in verification", verifying)


@scenario("C1c")
def c1c(w):
    return compat(w, "change the certifier never saw", lambda w: (w.commit("VALUE = 1\n"), w.review()))


@scenario("C1d")
def c1d(w):
    return compat(w, "failed change", lambda w: a5a_setup(w))


def a5a_setup(w):
    head = enqueue_only(w)
    if w.kind == "queue":
        w.queue("tick", "--quiet")
        batch = w.queue_state()["active"]["candidate"]
        w.github_run(batch["candidate"], batch["ref"].removeprefix("refs/heads/"), conclusion="failure", failed_step="Ruff lint")
        w.queue("tick", "--quiet")
    else:
        w.github_run(head, f"verification/{w.change}", conclusion="failure")


CONSUMER = '''
import sys, json
sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1])
import integration_ready as r, delivery as d
root, base, change, head = sys.argv[2:6]
payload, branch, why = r.status(root, base, change)
state, detail = d.repo_delivery(root, head, base, change, "reviewed")
print(json.dumps({"payload": payload, "why": why, "delivery": state, "detail": detail}))
'''


def consumer_252(w, base, head):
    done = w.sh(["python3", "-I", "-B", "-c", CONSUMER, str(w.run.vendored / "lib"), str(w.wt), base, w.change, head],
                cwd=w.wt, check=False, note="REIN 2.5.2 consumer: integration_ready.status + delivery.repo_delivery")
    return done.json()


@scenario("C2a", legacy=True)
def c2a(w):
    """REIN 2.5.2's own consumer (gate.integrationReady) against the new Engineering scripts: eligible -> enqueue -> integrated."""
    lib = str(w.run.vendored / "lib")
    code = ('import sys, json\nsys.dont_write_bytecode = True\nsys.path.insert(0, sys.argv[1])\nimport integration_ready as r\n'
            'root, base, change = sys.argv[2:5]\nsays = []\ncommand, why = r.resolve(root, base)\n'
            'ok = r.enqueue(root, base, change, root, says.append) if command else False\n'
            'print(json.dumps({"command": list(command), "why": why, "enqueued": ok, "said": says}))')
    head = w.commit("VALUE = 1\n")
    rec = w.rein252("review", "record", "--change", w.change, "--files", w.path, "--verdict", "APPROVED",
                    "--reviewer", "canary-reviewer", "--agent", "canary-agent", check=True)
    done = w.sh(["python3", "-I", "-B", "-c", code, lib, str(w.wt), w.base, w.change], cwd=w.wt, check=False,
                note="REIN 2.5.2: integration_ready.resolve (eligible) + enqueue through the hook")
    handshake = done.json()
    queued = consumer_252(w, w.base, head)
    w.queue("tick", "--quiet", note="Engineering: tick (no urgent flag: still inside the batch window)") if w.kind == "queue" else None
    if w.kind == "queue":
        w.queue("enqueue", w.change, "--review-root", w.wt, "--urgent", note="operator makes it urgent")
        w.queue("tick", "--quiet")
        batch = w.queue_state()["active"]["candidate"]
        w.github_run(batch["candidate"], batch["ref"].removeprefix("refs/heads/"), status="in_progress")
        w.queue("tick", "--quiet")
        pending = consumer_252(w, w.base, head)
        w.github_run(batch["candidate"], batch["ref"].removeprefix("refs/heads/"), run_id=2001)
        w.queue("tick", "--quiet")
    else:
        w.github_run(head, f"verification/{w.change}", status="in_progress")
        pending = consumer_252(w, w.base, head)
        w.github_run(head, f"verification/{w.change}", run_id=2001)
        w.git("push", "-q", "origin", f"{head}:develop")
    done_state = consumer_252(w, w.base, head)
    ok = (handshake["command"] and handshake["enqueued"] and queued["delivery"] == "queued" and pending["delivery"] == "verifying"
          and done_state["delivery"] == "integrated" and done_state["payload"]["state"] == "integrated")
    return dict(setup=f"{KIND[w.kind]}: 2.5.2 flow.config (`gate.integrationReady`), schema-1 review by REIN 2.5.2, driven by 2.5.2's own integration_ready/delivery",
                expected="eligible ok, enqueue accepted; 2.5.2 delivery states queued -> verifying -> integrated",
                observed=f"handshake enqueued={handshake['enqueued']} ({'; '.join(handshake['said'])[:70]}); delivery: {queued['delivery']} -> {pending['delivery']} -> {done_state['delivery']}",
                ok=bool(ok))


# -- E: review episodes ------------------------------------------------------------------------------------------

READ_EPISODE = '''
import sys, json
sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1])
import rein_episodes as e
episode = e.latest_episode(sys.argv[2], sys.argv[3])
try:
    read = e.parse(episode)
    print(json.dumps({"ok": True, "schema": read["schema"], "files": sorted(read["digests"]), "modes": read["modes"], "deleted": read["deleted"]}))
except e.EpisodeError as error:
    print(json.dumps({"ok": False, "error": type(error).__name__ + ": " + str(error)}))
'''


def read_episode(w):
    done = w.sh(["python3", "-I", "-B", "-c", READ_EPISODE, str(w.run.scripts), str(w.wt), w.change], cwd=w.wt, check=False,
                note="Engineering rein_episodes.latest_episode + parse")
    return done.json()


def enqueue_now(w):
    if w.kind == "queue":
        return w.queue("enqueue", w.change, "--review-root", w.wt, "--urgent", check=False, note="Engineering: enqueue")
    return w.handoff("enqueue", w.change, w.wt, check=False, note="Engineering: handoff enqueue")


@scenario("E1")
def e1(w):
    head = w.commit("VALUE = 1\n")
    w.review()
    episode = json.loads(next((w.wt / ".rein/reviews").glob("*/episode.json")).read_text())
    read = read_episode(w)
    accepted = enqueue_now(w)
    ok = (episode["schema"] == 3 and read["ok"] and read["schema"] == 3 and read["files"] == [w.path]
          and read["modes"] == {w.path: "100644"} and accepted.code == 0)
    return dict(setup=f"{KIND[w.kind]}: `rein review record` of REIN 3.0 (episode schema {episode['schema']}, {episode['rein_version']})",
                expected="rein_episodes reads schema 3 (files, modes, deleted); Engineering's enqueue accepts the review",
                observed=f"parse: {read}; enqueue exit {accepted.code}", ok=bool(ok))


@scenario("E2", legacy=True)
def e2(w):
    head = w.commit("VALUE = 1\n")
    w.rein252("review", "record", "--change", w.change, "--files", w.path, "--verdict", "APPROVED", "--reviewer", "canary-reviewer",
              "--agent", "canary-agent", check=True)
    episode = json.loads(next((w.wt / ".rein/reviews").glob("*/episode.json")).read_text())
    read = read_episode(w)
    accepted = enqueue_now(w)
    ok = episode["schema"] == 1 and read["ok"] and read["schema"] == 1 and read["files"] == [w.path] and accepted.code == 0
    return dict(setup=f"{KIND[w.kind]}: `rein review record` of the vendored REIN 2.5.2 (episode schema {episode['schema']})",
                expected="rein_episodes reads schema 1; Engineering's enqueue accepts the review",
                observed=f"parse: {read}; enqueue exit {accepted.code}", ok=bool(ok))


@scenario("E3")
def e3(w):
    w.commit("VALUE = 1\n")
    w.review()
    path = next((w.wt / ".rein/reviews").glob("*/episode.json"))
    good = path.read_text()
    results = []
    # (a) the episode's own hash no longer matches its files
    data = json.loads(good)
    data["reviewed_files"][w.path]["sha256"] = "0" * 64
    path.write_text(json.dumps(data))
    a_read = read_episode(w)
    a_enq = enqueue_now(w)
    results.append(("digest tampered", not a_read["ok"] and a_enq.code != 0, f"parse ok={a_read['ok']} ({a_read.get('error', '')[:60]}); enqueue exit {a_enq.code}"))
    # (b) an unsupported schema
    data = json.loads(good)
    data["schema"] = 2
    path.write_text(json.dumps(data))
    b_read = read_episode(w)
    results.append(("schema 2", not b_read["ok"] and "not supported" in b_read.get("error", ""), f"parse ok={b_read['ok']} ({b_read.get('error', '')[:70]})"))
    # (c) the reviewed file changed afterwards (episode intact)
    path.write_text(good)
    w.commit("VALUE = 2  # changed after the review\n")
    c_read = read_episode(w)
    c_enq = enqueue_now(w)
    rein_check = w.rein("review", "check", "--change", w.change, note="rein review check (REIN's own view)")
    results.append(("reviewed file changed after approval", c_read["ok"] and c_enq.code != 0 and rein_check.code != 0,
                    f"episode still parses; enqueue exit {c_enq.code} ({(c_enq.stderr.strip().splitlines() or [''])[-1][:70]}); rein review check exit {rein_check.code}"))
    return dict(setup=f"{KIND[w.kind]}: a real schema-3 episode, then (a) a digest edited, (b) schema set to 2, (c) the reviewed file committed again",
                expected="(a) parse refuses + enqueue refuses; (b) parse refuses as unsupported; (c) enqueue refuses (committed bytes differ), REIN review check not current",
                observed=" | ".join(f"{name}: {'ok' if good_ else 'WRONG'} - {detail}" for name, good_, detail in results),
                ok=all(good_ for _n, good_, _d in results))


# -- H1: REIN's own handoff client against the hook --------------------------------------------------------------------

@scenario("H1", kinds=("queue", "handoff"))
def h1(w):
    head = w.commit("VALUE = 1\n")
    w.review()
    code = ('import sys, json\nsys.path.insert(0, sys.argv[1])\nsys.dont_write_bytecode = True\nimport integration_ready as r\n'
            'root, base, change = sys.argv[2:5]\nsays = []\ncommand, why = r.resolve(root, base)\n'
            'ok = r.enqueue(root, base, change, root, says.append) if command else False\n'
            'print(json.dumps({"command": list(command), "why": why, "enqueued": ok, "said": says}))')
    done = w.sh(["python3", "-I", "-B", "-c", code, w.run.rein_lib, str(w.wt), w.base, w.change], cwd=w.wt, check=False,
                note="REIN 3.0: integration_ready.resolve (eligible) + enqueue through the hook")
    out = done.json()
    code_s, answer, _ = raw_status(w, head)
    ok = bool(out["command"]) and out["enqueued"] and answer["state"] in ("waiting", "verifying", "held") and answer["head"] == head
    ok2, observed, v = judge(w, False, reason_has=("certifier: " + answer["state"],))
    return dict(setup=f"{KIND[w.kind]}: REIN 3.0's own `integration_ready.resolve/enqueue` calling `eligible` and `enqueue` of the hook (launchd job stubbed)",
                expected="eligible ok, enqueue accepted; certifier then says queued (waiting) for HEAD; REIN: not certified",
                observed=f"enqueued={out['enqueued']} ({'; '.join(out['said'])[:60]}{out['why'][:80]}); certifier {answer['state']} head={short(answer['head'])}; " + observed,
                ok=ok and ok2)


# -- X1: the execution engine -----------------------------------------------------------------------------------------

def engine_env(w, extra=None):
    slots = w.dir / "heavy-slots"
    slots.mkdir(exist_ok=True)
    env = {"PROXIMA_HEAVY_SLOTS_DIR": str(slots), "PROXIMA_HEAVY_SLOTS": "2", "PROXIMA_HEAVY_MAX_LOAD": "100000"}
    env.update(extra or {})
    return env


ENGINE_CONFIG = lambda cfg: {"commands": {"lint": f"python3 {ENGINE} run --profile iteration -- sh -c 'echo lint-ok'",
                                          # a full gate with no test command is 126 (it shows nothing about the tests)
                                          "test": "echo 1 passed in 0.01s"},
                             "gate": {"integrationBranch": "develop", "execution": {"slots": {"lint": "report"}, "queueTimeoutSeconds": 30}}}


@scenario("X1a", kinds=("queue",), engine=True, config=ENGINE_CONFIG)
def x1a(w):
    """REIN 3.0's own `rein gate` runs a check through Engineering's engine, passing only REIN_EXEC_*."""
    done = w.rein("gate", str(w.wt), env=engine_env(w), note="rein gate: lint = execution_engine.py (slot `report`)")
    log = sorted((w.run.workdir / "rein-gate-log").rglob("*.jsonl")) if (w.run.workdir / "rein-gate-log").exists() else []
    reports = sorted(w.dir.glob("**/*report*.json")) + sorted(Path(w.run.workdir / "rein-state").rglob("*report*.json"))
    ok = done.code == 0 and "queue_timeout" not in done.text and "admission_error" not in done.text
    return dict(setup="REIN 3.0 `rein gate` with lint = `execution_engine.py run --profile iteration -- ...`, gate.execution.slots.lint = report and a stand-in test command",
                expected="REIN sets REIN_EXEC_*; the engine reads them, runs the payload and writes the report REIN requires: gate exit 0",
                observed=f"gate exit {done.code}: {' | '.join(done.text.strip().splitlines()[-3:])[:230]}", ok=ok)


@scenario("X1b", kinds=("queue",), engine=True)
def x1b(w):
    slow = ["python3", w.run.scripts / "execution_engine.py", "run", "--profile", "iteration", "--", "python3", "-c", "import time; time.sleep(10)"]
    only_rein = w.dir / "rein-only.json"
    done = w.sh(slow, cwd=w.dir, check=False, env=engine_env(w, {"REIN_EXEC_REPORT": str(only_rein), "REIN_EXEC_RUN_TIMEOUT": "0.3",
                                                                  "REIN_EXEC_QUEUE_TIMEOUT": "20"}),
                note="engine with only REIN_EXEC_* set (no --report/--run-timeout flags, no PROXIMA_EXEC_*)")
    report = json.loads(only_rein.read_text()) if only_rein.exists() else None
    ok = done.code == 124 and report and report["state"] == "run_timeout" and report["run_s"] < 5
    return dict(setup="engine run with only REIN_EXEC_REPORT / RUN_TIMEOUT / QUEUE_TIMEOUT set; payload sleeps 10 s",
                expected="falls back to REIN_EXEC_*: exit 124, report state run_timeout at ~0.3 s written to REIN_EXEC_REPORT",
                observed=f"exit {done.code}; report {report and {k: report[k] for k in ('state', 'run_s')}}", ok=bool(ok))


@scenario("X1c", kinds=("queue",), engine=True)
def x1c(w):
    slow = ["python3", w.run.scripts / "execution_engine.py", "run", "--profile", "iteration", "--", "python3", "-c", "import time; time.sleep(10)"]
    ours, theirs = w.dir / "proxima.json", w.dir / "rein.json"
    done = w.sh(slow, cwd=w.dir, check=False, env=engine_env(w, {
        "PROXIMA_EXEC_REPORT": str(ours), "REIN_EXEC_REPORT": str(theirs), "PROXIMA_EXEC_RUN_TIMEOUT": "0.3",
        "REIN_EXEC_RUN_TIMEOUT": "30"}), note="engine with both PROXIMA_EXEC_* and REIN_EXEC_* set")
    report = json.loads(ours.read_text()) if ours.exists() else None
    ok = done.code == 124 and report and report["state"] == "run_timeout" and not theirs.exists()
    return dict(setup="engine run with both PROXIMA_EXEC_{REPORT,RUN_TIMEOUT} (0.3 s) and REIN_EXEC_{REPORT,RUN_TIMEOUT} (30 s) set",
                expected="PROXIMA_EXEC_* wins: exit 124 at 0.3 s, report only at the PROXIMA path",
                observed=f"exit {done.code}; proxima report {report and report['state']}; rein report written: {theirs.exists()}", ok=bool(ok))


# -- the harness --------------------------------------------------------------------------------------------------------

def rein252(self, *args, check=False, env=None, note=""):
    return self.sh(["python3", self.run.vendored / "bin" / "rein", *args], cwd=self.wt, check=check, env=env,
                   note=note or "REIN 2.5.2: rein " + " ".join(args[:2]))


W.World.rein252 = rein252


def configure(world_cls, run):
    """Per-scenario flow.config.json edits that are part of the scenario's setup."""


def run_scenario(run, sid, function, kind, legacy, opts):
    name = f"{sid}-{kind}"
    row = {"id": sid, "kind": kind, "name": name}
    started = time.time()
    try:
        w = W.World(run, name, kind, legacy=legacy, config=opts.get("config"))
        if opts.get("engine"):
            w.commit("VALUE = 1\n")
        result = function(w)
        row.update(result, status="PASS" if result["ok"] else "FAIL")
        KEEP[name] = w
    except NotExecuted as why:
        row.update(setup="", expected="", observed=str(why), status="NOT EXECUTED")
    except Exception as error:  # a harness or setup error is never a PASS
        row.update(setup=f"{KIND.get(kind, kind)}", expected="", observed=f"setup/harness error: {type(error).__name__}: {str(error)[-400:]}",
                   status="NOT EXECUTED")
    row["seconds"] = round(time.time() - started, 1)
    ROWS.append(row)
    print(f"  {sid:5} {kind:8} {row['status']:13} {row['seconds']:5.1f}s", flush=True)
    return row


def main(argv):
    rein_bin, eng, workdir, out = argv[1:5]
    only = set(argv[5].split(",")) if len(argv) > 5 and argv[5] else None
    run = W.Run(rein_bin, eng, workdir, out)
    global ENGINE
    ENGINE = str(run.scripts / "execution_engine.py")
    print(f"canary: REIN {run.rein_bin}\n        Engineering {run.eng}\n        work {run.workdir}", flush=True)
    for sid, function, kinds, legacy, opts in SCENARIOS:
        if only and sid not in only:
            continue
        for kind in kinds:
            run_scenario(run, sid, function, kind, legacy, opts)
    Path(out, "rows.json").write_text(json.dumps(ROWS, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
