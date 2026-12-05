#!/usr/bin/env python3
"""sid.py <stream.jsonl>: print the session_id of the first init event (non-JSON lines are skipped); rc 1 if none."""
import json, sys
try:
    with open(sys.argv[1], errors="replace") as f:
        for l in f:
            try:
                e = json.loads(l)
            except ValueError:
                continue
            if isinstance(e, dict) and e.get("type") == "system" and e.get("subtype") == "init" and e.get("session_id"):
                print(e["session_id"]); sys.exit(0)
except OSError:
    pass
sys.exit(1)
