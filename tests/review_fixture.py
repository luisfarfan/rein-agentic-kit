"""Review episodes as REIN 2.5.2 wrote them: no `rein_version`, no `base`.

A REIN-written episode without a base never approves (it cannot be compared with the files that
changed). Tests whose subject is something else -- closing a worktree, a quick audit's flow -- and
that need an approval to stand use this explicit legacy fixture instead of a repository with a base.
"""

from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "plugins", "rein", "lib"))

import gate  # noqa: E402


def strip_version(episode: dict) -> dict:
    with open(episode["path"], encoding="utf-8") as fh:
        data = json.load(fh)
    data.pop("rein_version", None)
    with open(episode["path"], "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, sort_keys=True)
        fh.write("\n")
    episode.pop("rein_version", None)
    return episode


def record_legacy(record_review, *args, **kwargs) -> dict:
    """`record_review(*args, **kwargs)`, then rewritten as a 2.5.2 episode."""
    return strip_version(record_review(*args, **kwargs))
