"""Where a change is between approval and the integration branch, said in one shared vocabulary.

implemented -> reviewed -> queued -> verifying -> integrated -> published

`implemented`: every task is done. `reviewed`: the independent audit approved it. `queued`: the
project's integration queue accepted it (`gate.integrationReady enqueue`). `verifying` / `integrated`
come only from the queue's own `status` verb, or -- when the queue cannot say (exit 78, no handoff)
-- from the change's commits being in origin/<integration branch>. `published` only when the
project's status reports it. An approval or a queue entry is never shown as integrated.
"""

from __future__ import annotations

import json
import os

import integration_ready as _ready

STATES = ("implemented", "reviewed", "queued", "verifying", "integrated", "published")
# `unknown` (the queue has no entry for the change: a handoff that never completed) and any state this
# vocabulary does not know prove nothing: the run's own floor stands (`repo_delivery`).
_FROM_STATUS = {"waiting": "queued", "held": "queued", "failed": "queued", "stalled": "queued",
                "verifying": "verifying", "integrated": "integrated", "published": "published"}


def rank(state: str) -> int:
    return STATES.index(state) if state in STATES else -1


def least(states) -> str:
    """The least advanced state: a change is only as far as its slowest repo."""
    known = [s for s in states if s in STATES]
    return min(known, key=rank) if known else ""


def label(state: str) -> str:
    """The state as an owner reads it: anything before `integrated` says it is not integrated yet."""
    if not state:
        return "unknown"
    if rank(state) < rank("integrated"):
        return "%s (not integrated yet)" % state
    return state


def from_status(payload: dict) -> tuple:
    """`(delivery state, detail)` from the queue's `status` JSON; the state is "" when the queue does not
    say it holds the change."""
    queue_state = str(payload.get("state") or "unknown")
    parts = ["queue: %s" % queue_state]
    for key in ("candidate", "run", "diagnostic"):
        if payload.get(key):
            parts.append("%s %s" % (key, str(payload[key])[:200]))
    return _FROM_STATUS.get(queue_state, ""), "; ".join(parts)


def configured_branch(path: str) -> str:
    """`gate.integrationBranch` of the checkout's flow.config.json, else develop."""
    try:
        with open(os.path.join(path or "", "flow.config.json"), encoding="utf-8") as fh:
            return _ready.integration_branch(json.load(fh))
    except (OSError, ValueError):
        return _ready.DEFAULT_BRANCH


def repo_delivery(path: str, head: str, base: str, change: str, floor: str) -> tuple:
    """`(state, detail)` of one repo of a change. `base` is the exact base it was handed off on ("" when
    it was not); `floor` is what the run itself established (implemented, reviewed or queued)."""
    branch = configured_branch(path)
    why = ""
    if base:
        payload, status_branch, why = _ready.status(path, base, change)
        branch = status_branch or branch  # the base's own config when it was read, else the checkout's
        if payload is not None:
            state, detail = from_status(payload)
            if state:
                return (state if rank(state) >= rank(floor) else floor), detail
            why = detail  # the queue does not hold it: never queued on its word, ancestry may still prove it
    found, proof = _ready.contains(path, head, branch)
    if found:
        return "integrated", "ancestry: %s" % proof
    detail = "%s%s" % ("status unavailable (%s); " % why if base else "", proof)
    return floor, detail
