#!/usr/bin/env python3
"""capped.py <seconds> <cmd...>: run cmd in its own process group; kill the whole group at the cap (rc 124)."""
import os, signal, subprocess, sys
cap = int(sys.argv[1]); p = subprocess.Popen(sys.argv[2:], start_new_session=True)
try:
    sys.exit(p.wait(timeout=cap))
except subprocess.TimeoutExpired:
    os.killpg(p.pid, signal.SIGTERM)
    try: p.wait(timeout=30)
    except subprocess.TimeoutExpired: os.killpg(p.pid, signal.SIGKILL)
    sys.exit(124)
