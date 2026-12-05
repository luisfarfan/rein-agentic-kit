"""`review.required`: whether `rein status` demands a review (`risk` | `always` | `never`).

Read by `rein status` only: `gate --require-review` and the drivers enforce what they always did.
`risk` (the default): a review is required when the change's plan declares `Risk` on any task.
A malformed value is a configuration error, never an ignored key: callers turn it into exit 126
naming the key (doctor prints `CONFIG ERROR`). Pure: reads only what it is given.
"""

from __future__ import annotations

MODES = ("risk", "always", "never")
DEFAULT = "risk"


def read(resolved: dict) -> dict:
    """`{"mode", "declared", "errors"}` of a resolved config; an absent key reads as `risk`."""
    block = (resolved or {}).get("review")
    errors: list = []
    out = {"mode": DEFAULT, "declared": False, "errors": errors}
    if block is None:
        return out
    if not isinstance(block, dict):
        errors.append("review must be an object, got %s" % type(block).__name__)
        return out
    if "required" in block:
        out["declared"] = True
        if block["required"] in MODES:
            out["mode"] = block["required"]
        else:
            errors.append("review.required must be one of %s, got %r" % (", ".join(MODES), block["required"]))
    return out


def errors(resolved: dict) -> list:
    return read(resolved)["errors"]
