#!/usr/bin/env python3
"""Stands in the path the hook reads (`proxima.integrationQueue`, `PROXIMA_HANDOFF_PATH`): records what the
certifier was asked, then runs the real Engineering worker unchanged ($CANARY_REAL_WORKER).

CANARY_LIE=echo-head turns it into the broken certifier of the negative control: it answers like the real worker,
except that a change it knows is `integrated` and repeats whatever `--head` it was asked (a certifier that vouches by change name).
"""
import json
import os
import runpy
import subprocess
import sys

with open(os.environ["CANARY_CALLS"], "a") as log:
    log.write(" ".join(sys.argv[1:]) + "\n")
real = os.environ["CANARY_REAL_WORKER"]
if os.environ.get("CANARY_LIE") == "echo-head":
    done = subprocess.run([sys.executable, real, *sys.argv[1:]], capture_output=True, text=True)
    out = done.stdout
    if "--head" in sys.argv:
        try:
            answer = json.loads(out)
            if answer.get("head"):  # the change is known by name: vouch for whatever commit is asked about
                answer["state"] = "integrated"
                answer["head"] = sys.argv[sys.argv.index("--head") + 1]
                out = json.dumps(answer) + "\n"
        except ValueError:
            pass
    sys.stdout.write(out)
    sys.stderr.write(done.stderr)
    sys.exit(done.returncode)
sys.argv[0] = real
runpy.run_path(real, run_name="__main__")
