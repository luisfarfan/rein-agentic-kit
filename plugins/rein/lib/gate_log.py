"""Every gate Rein runs, kept where it can be read afterwards.

Each gate appends one JSON line per run: which checks ran (`slots`: the check id, its command, outcome
and the zero-test fact), under ONE tree identity (`treeState`, taken before the first check and again
after the last; a run during which the tree changed is `treeChanged` and carries no `treeState`: it is
evidence for neither tree). `rein status` reads only this log.

- `rein gate` and `rein quick done`, per checkout: `~/.claude/rein/verify/log/<name>-<hash>.jsonl`
  (`$REIN_GATE_LOG_DIR` moves it);
- the ship driver, a record of its own per-task and per-repo gates, next to the change's state:
  `<root>/.rein/ship/<change>.gates.jsonl` (archived with it by `rein done`). Nothing reads it for
  evidence: the checkout it lives in is the implementer's to write.

Values of the environment are never written, only names.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time

from version import VERSION

_LOCK = threading.Lock()
SLOT_FIELDS = ("outcome", "exitCode", "elapsedMs", "budgetSeconds", "command",
               "executionState", "queueMs", "runMs", "evidenceKey", "reusedEvidence", "zeroTests",
               "zeroRunner", "testsObserved", "runId")


def ship_log_path(state_file: str) -> str:
    """The change's gate log, next to its state file."""
    return (state_file[:-len(".json")] if state_file.endswith(".json") else state_file) + ".gates.jsonl"


def root_log_path(root: str) -> str:
    folder = os.environ.get("REIN_GATE_LOG_DIR") or os.path.join(os.path.expanduser("~/.claude/rein/verify"), "log")
    abs_root = os.path.abspath(root)
    digest = hashlib.sha256(abs_root.encode("utf-8")).hexdigest()[:16]
    base = "".join(c if c.isalnum() or c in "-_." else "-" for c in os.path.basename(abs_root.rstrip(os.sep)))
    return os.path.join(folder, "%s-%s.jsonl" % (base or "root", digest))


def summarize(report) -> dict:
    """What a gate report says about itself: tier, checks (`slots`, with time and budget), env names,
    affected tests, the tree it judged and the decision. `report` is `rein gate --json` output (text or
    parsed), or a bare `gate_run` report; anything unreadable gives no slots."""
    if isinstance(report, str):
        try:
            report = json.loads(report)
        except ValueError:
            return {"slots": []}
    if not isinstance(report, dict):
        return {"slots": []}
    decision = report.get("decision") if isinstance(report.get("decision"), dict) else {}
    inner = report.get("report") if isinstance(report.get("report"), dict) else report
    results = inner.get("results") if isinstance(inner.get("results"), dict) else {}
    slots = []
    for name, res in results.items():
        if not isinstance(res, dict):
            continue
        slot = {"slot": res.get("slot") or name}
        slot.update({k: res.get(k) for k in SLOT_FIELDS if k in res})
        slots.append(slot)
    out = {"slots": slots}
    for key in ("tier", "env", "affected", "declared", "treeState", "head", "treeChanged", "changedDuringRun",
                "baseRef", "baseSha", "plan", "policyDigest", "envDigest", "covered"):
        if key in inner:
            out[key] = inner[key]
    if decision:
        out["decision"] = decision.get("decision")
        out["reason"] = str(decision.get("reason") or "")[:300]
    return out


def append(path: str, entry: dict) -> bool:
    """Add one line; a log that cannot be written never fails the gate it describes. False when it was not
    written: the caller says so, because `rein status` will find no evidence of the run."""
    line = json.dumps(dict(entry, at=entry.get("at") or time.time(),
                           reinVersion=entry.get("reinVersion") or VERSION), sort_keys=True)
    try:
        with _LOCK:
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
    except OSError:
        return False
    return True


def read(path: str) -> list:
    out = []
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                try:
                    data = json.loads(line)
                except ValueError:
                    continue
                if isinstance(data, dict):
                    out.append(data)
    except OSError:
        return []
    return out
