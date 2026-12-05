"""Every gate Rein runs, kept where it can be read afterwards.

A run's per-task gates and per-repo full gates were only lines in the driver's tab: which
tier ran, which slots, how long each took, which were reused from the cache and which
`gate.env` names were applied could not be audited once the tab was gone. Each gate now
appends one JSON line:

- the ship driver, next to the change's state: `<root>/.rein/ship/<change>.gates.jsonl`
  (archived with it by `rein done`);
- `rein gate` and `rein quick done`, per checkout: `~/.claude/rein/verify/log/<name>-<hash>.jsonl`
  (`$REIN_GATE_LOG_DIR` moves it).

Values of the environment are never written, only names.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time

import gate_cache as _gate_cache
import verify as _verify
from version import VERSION

_LOCK = threading.Lock()
SLOT_FIELDS = ("outcome", "exitCode", "elapsedMs", "budgetSeconds", "command",
               "executionState", "queueMs", "runMs", "evidenceKey", "reusedEvidence", "deferred", "zeroTests",
               "zeroRunner")


def ship_state_path(repo_root: str, change: str) -> str:
    """One file per change: `<root>/.rein/ship/<change>.json`. Lives here, not in the driver, so
    `rein gate-log --change` can find the log without loading it; `ship_state.state_path` is this."""
    name = re.sub(r"[^A-Za-z0-9._-]", "_", change or "")
    if name in ("", ".", ".."):
        name = "_" + name
    return os.path.join(repo_root, ".rein", "ship", name + ".json")


def ship_log_path(state_file: str) -> str:
    """The change's gate log, next to its state file."""
    return (state_file[:-len(".json")] if state_file.endswith(".json") else state_file) + ".gates.jsonl"


def root_log_path(root: str) -> str:
    folder = os.environ.get("REIN_GATE_LOG_DIR") or os.path.join(_verify.STATE_DIR, "log")
    abs_root = os.path.abspath(root)
    digest = hashlib.sha256(abs_root.encode("utf-8")).hexdigest()[:16]
    base = "".join(c if c.isalnum() or c in "-_." else "-" for c in os.path.basename(abs_root.rstrip(os.sep)))
    return os.path.join(folder, "%s-%s.jsonl" % (base or "root", digest))


def summarize(report) -> dict:
    """What a gate report says about itself: tier, slots (with time, cache and budget), env names,
    affected tests and the decision. `report` is `rein gate --json` output (text or parsed), or a
    bare `gate_run` report; anything unreadable gives no slots."""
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
        slot = {"slot": res.get("slot") or name, "cached": bool(res.get("cached"))}
        slot.update({k: res.get(k) for k in SLOT_FIELDS if k in res})
        slots.append(slot)
    out = {"slots": slots}
    # A check a slot left to a named certifier is listed where `rein status` already reads it: under
    # `certificationOwns` (the integration's) or `verificationDeferred` (the repo's full gate).
    for slot in slots:
        left = slot.get("deferred")
        if isinstance(left, dict) and left.get("command"):
            out.setdefault(left.get("key") or "verificationDeferred", []).append(left["command"])
    for key in ("tier", "env", "affected", "declared"):
        if key in inner:
            out[key] = inner[key]
    if decision:
        out["decision"] = decision.get("decision")
        out["reason"] = str(decision.get("reason") or "")[:300]
    return out


def tree_fields(root: str) -> dict:
    """`treeState` and `head` of the checkout a gate just judged, so `rein status` can tell which tree an
    entry is about. Empty when git cannot say (the entry is then "not attributable", never guessed)."""
    try:
        state = _gate_cache.tree_state(root)
        head = _gate_cache._git(root, "rev-parse", "HEAD") if state else None
    except Exception:  # a log entry is never worth failing the gate it describes
        return {}
    if not state:
        return {}
    return dict({"treeState": state}, **({"head": head.decode("utf-8", "replace").strip()} if head else {}))


def append(path: str, entry: dict, root: str = "") -> None:
    """Add one line; a log that cannot be written never fails the gate it describes.

    With `root`, the entry also records the tree state of that checkout (`treeState`, `head`)."""
    if root and "treeState" not in entry:
        entry = dict(entry, **tree_fields(root))
    line = json.dumps(dict(entry, at=entry.get("at") or time.time(),
                           reinVersion=entry.get("reinVersion") or VERSION), sort_keys=True)
    try:
        with _LOCK:
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
    except OSError:
        pass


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
