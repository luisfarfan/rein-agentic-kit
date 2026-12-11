"""Imported first by every test module that can reach a driver: the drivers' state home
(`REIN_STATE_DIR`: ship state, answers, quick records) and the gate log (`REIN_GATE_LOG_DIR`, what
`rein status` and FORJEN's `lab ingest --source rein` read) are temp dirs for the test process and every
CLI it spawns, never the real `~/.claude/rein/state` and `~/.claude/rein/verify/log`. `record(ws)` / `report(ws)` are where a quick task's record
and report file live for the workspace `ws`."""

import atexit
import hashlib
import os
import re
import shutil
import tempfile

if "REIN_STATE_DIR" not in os.environ:
    _home = tempfile.mkdtemp(prefix="rein-state-")
    os.environ["REIN_STATE_DIR"] = _home
    atexit.register(shutil.rmtree, _home, True)

if "REIN_GATE_LOG_DIR" not in os.environ:
    _log = tempfile.mkdtemp(prefix="rein-gate-log-")
    os.environ["REIN_GATE_LOG_DIR"] = _log
    atexit.register(shutil.rmtree, _log, True)


def folder(checkout: str) -> str:
    """The state folder of `checkout`, computed here on its own so a test does not trust the code it tests."""
    real = os.path.realpath(checkout)
    name = re.sub(r"[^A-Za-z0-9._-]", "-", os.path.basename(real.rstrip(os.sep))) or "root"
    path = os.path.join(os.environ["REIN_STATE_DIR"], "%s-%s" % (name, hashlib.sha256(real.encode()).hexdigest()[:16]))
    os.makedirs(path, exist_ok=True)  # a test writes its fixture record straight into it
    return path


def ship(root: str) -> str:
    """Where the ship runs of the plan root `root` are kept."""
    path = os.path.join(folder(root), "ship")
    os.makedirs(path, exist_ok=True)
    return path


def record(workspace: str) -> str:
    return os.path.join(folder(workspace), "quick.json")


def report(workspace: str) -> str:
    return os.path.join(folder(workspace), "quick-report.md")


def write_record(workspace: str, text: str) -> str:
    with open(record(workspace), "w", encoding="utf-8") as fh:
        fh.write(text)
    return record(workspace)
