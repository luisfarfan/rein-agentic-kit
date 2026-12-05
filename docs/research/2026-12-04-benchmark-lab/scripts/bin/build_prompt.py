#!/usr/bin/env python3
"""build_prompt.py <ARCHITECTURES.md> <arm> <run_dir> <repo> <requirement.md> <out>

Builds a run's prompt from the published briefs (the fenced blocks of ARCHITECTURES.md), so every run
gets exactly the published text: common header + arm block (E reuses A's) + the task's requirement.
"""
import re
import sys

arch, arm, run_dir, repo, req, out = sys.argv[1:7]
text = open(arch, encoding="utf-8").read()


def block(heading_prefix):
    m = re.search(r"^## " + re.escape(heading_prefix) + r".*?\n```\n(.*?)\n```", text, re.S | re.M)
    if not m:
        raise SystemExit(f"no brief block under '## {heading_prefix}'")
    return m.group(1)


header = block("Common header")
arm_block = {"A": block("A."), "B": block("B."), "D": block("D."), "E": block("A.")}[arm]
clone = f"{run_dir}/{repo}"
header = header.replace("{CLONE}", clone).replace("{REPO}", repo).replace("{RUN_DIR}", run_dir)
requirement = open(req, encoding="utf-8").read().strip()
prompt = f"{header}\n\n{arm_block}\n\n# Requirement\n\n{requirement}\n"
open(out, "w", encoding="utf-8").write(prompt)
print(out, len(prompt.split()), "words")
