"""Optional project-owned certifier: the handoff from independent approval to integration.

`gate.certifier` in the repo's flow.config.json is `{"command": [<prefix words>], "covers": [<check>...]}`.
`command` is a prefix the project owns (`<prefix> eligible <base>`, `<prefix> enqueue <change> <review_root>`,
`<prefix> status <change>`); `covers` names the checks it certifies instead of this machine: a slot (`test`,
`testIntegration`), a group (`alwaysRun`, `areas`, `full`) or one check id (`full#2`). `certifier()` is the one
reader of that key.
It is used only as it is at an exact base already published on the integration branch
(`resolve_branch`: `gate.integrationBranch`, else the remote's default branch, else the only local
branch of a repo without a remote; never a guess between two): config and scripts unchanged since that base. Every way it is
unavailable comes back with its reason, so no caller falls back in silence.
"""

import json
import os
import re
import subprocess
from pathlib import Path

import gitcmd as _gitcmd
import risk as _risk

# Not a default: the one branch whose presence on the remote makes a different default ambiguous.
AMBIGUITY_WITNESS = "develop"
# `source` of a repo with no remote and no single local branch: only a declaration can name the branch.
UNDECLARED = "undeclared"
STATUS_UNSUPPORTED = 78
STATUS_STATES = ("waiting", "held", "verifying", "integrated", "failed", "stalled", "unknown")
TAIL = 300

# What `gate.certifier.covers` may name: the check ids gate_run requirements gives, and their groups
# (`full#2`, `alwaysRun#1`, `verify#3`, `areas:<glob>#1`). Kept equal to gate_run's by a test.
COVERABLE_SLOTS = ("lint", "typecheck", "build", "test", "testIntegration")
COVERABLE_GROUPS = ("alwaysRun", "areas", "full", "verify")
_COVER_ID = re.compile(r"^(?:(?:alwaysRun|full|verify)#[1-9][0-9]*|areas:.+#[1-9][0-9]*)$")


def covers_name(name: str) -> bool:
    """Whether `name` can ever select a check: a slot, a group, or one check id."""
    return name in COVERABLE_SLOTS or name in COVERABLE_GROUPS or bool(_COVER_ID.match(name))


def certifier(cfg):
    """`{"command": [...], "covers": [...], "errors": [...]}` of a config's `gate.certifier`; nothing declared
    reads as empty command and covers."""
    gate = (cfg or {}).get("gate")
    gate = gate if isinstance(gate, dict) else {}
    errors, out = [], {"command": [], "covers": [], "errors": []}
    block = gate.get("certifier")
    if block is not None:
        words = block.get("command") if isinstance(block, dict) else None
        covers = block.get("covers", []) if isinstance(block, dict) else None
        if not isinstance(block, dict):
            errors.append("gate.certifier must be an object {command, covers}")
        elif not isinstance(words, list) or not words or any(not isinstance(w, str) or not w or "\0" in w for w in words):
            errors.append("gate.certifier.command must be a non-empty list of words")
        elif not isinstance(covers, list) or any(not isinstance(c, str) or not c.strip() for c in covers):
            errors.append("gate.certifier.covers must be a list of check names")
        elif not covers:
            errors.append("gate.certifier.covers must name at least one check it certifies (a certifier that "
                          "covers nothing certifies nothing): a slot (%s), a group (%s) or one check id such as "
                          "full#2" % (", ".join(COVERABLE_SLOTS), ", ".join(COVERABLE_GROUPS)))
        elif [c for c in covers if not covers_name(c.strip())]:
            errors.append("gate.certifier.covers names no check: %s (a slot: %s; a group: %s; or one check id: "
                          "alwaysRun#1, full#2, verify#3, areas:<glob>#1)" % (
                              ", ".join(repr(c.strip()) for c in covers if not covers_name(c.strip())),
                              ", ".join(COVERABLE_SLOTS), ", ".join(COVERABLE_GROUPS)))
        else:
            out.update(command=list(words), covers=[c.strip() for c in covers])
    out["errors"] = errors
    return out


def _git(root, *args, timeout=10):
    """`(code, stdout)` of `git --no-replace-objects <args>` in `root`: a replace ref never changes a commit's identity here."""
    return _gitcmd.run(root, "--no-replace-objects", *args, timeout=timeout)


def base_commit(root, ref):
    if not root or not ref:
        return ""
    code, out = _git(root, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}")
    return out.strip() if code == 0 else ""


def _branch_ref(branch):
    branch = str(branch or "").strip()
    return branch if branch.startswith("refs/heads/") else "refs/heads/" + branch


def _ref_exists(git, root, ref):
    return git(root, "rev-parse", "--verify", "--quiet", ref)[0] == 0


def _unresolved(source, reason):
    return {"name": "", "source": source, "reason": reason, "ref": ""}


def resolve_branch(root, config=None, git=None, with_ref=True):
    """Which branch is the project's integration branch, and how that was decided:
    `{"name", "source", "reason", "ref"}`. The one rule every caller shares; it never guesses.

    1. `gate.integrationBranch` of `config` (the parsed flow.config.json; read from `root` when None):
       source `config`;
    2. else the remote's default branch (`origin/HEAD`): source `remote-default`;
    3. else, with no remote at all, the only local branch: source `current`. Several local branches and none
       declared is `undeclared`; a remote without a default is `unresolved`.
    A branch decided by 2 or 3 that is not `develop`, while `origin/develop` exists, is ambiguous (a
    repo that integrates on develop whose host default is main): `name` "" and source `ambiguous`,
    with the reason. Likewise a malformed declaration, or nothing to decide from (`unresolved`).
    `name` "" means no caller may proceed on a branch. `ref` is what to compare against: origin/<name>
    when the remote has it, else the local branch ("" when `name` is). Read-only: git is only asked.
    `git(root, *args) -> (code, stdout)` is for callers that already have one. `with_ref` False skips the
    one git call that finds `ref`, for a caller that only needs the name."""
    git = git or (lambda root, *args: _gitcmd.run(root, *args, timeout=10))
    if config is None:
        config = _risk.work_config(str(root or ""))
    gate = config.get("gate") if isinstance(config, dict) else None
    declared = gate.get("integrationBranch") if isinstance(gate, dict) else None
    name, source = "", ""
    if declared is not None:
        if not isinstance(declared, str) or not declared.strip() or "\0" in declared or ".." in declared:
            return _unresolved("ambiguous", "gate.integrationBranch is malformed (a branch name is required)")
        name, source = declared.strip(), "config"
    else:
        code, out = git(root, "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD")
        head = out.strip()
        if code == 0 and head:
            name, source = (head[len("origin/"):] if head.startswith("origin/") else head), "remote-default"
        else:
            remotes = git(root, "remote")[1].strip()
            if remotes:
                here = git(root, "rev-parse", "--abbrev-ref", "HEAD")[1].strip()
                if (here and here not in ("HEAD", AMBIGUITY_WITNESS)
                        and _ref_exists(git, root, "refs/remotes/origin/" + AMBIGUITY_WITNESS)):
                    return _unresolved("ambiguous", "both %s and %s exist on the remote; declare "
                                       "gate.integrationBranch" % (here, AMBIGUITY_WITNESS))
                return _unresolved("unresolved", "the remote names no default branch (origin/HEAD is unset) and the "
                                   "checked-out branch may be the change's own; declare gate.integrationBranch")
            # No remote: the only local branch is the project's. Several and none declared: nothing can say
            # which, and the checked-out one may be the change's own.
            heads = git(root, "for-each-ref", "--format=%(refname:short)", "refs/heads")[1].split()
            if not heads:  # not a git checkout, or no commit yet
                return _unresolved("unresolved", "no remote and no branch here; declare gate.integrationBranch")
            if len(heads) > 1:
                return _unresolved(UNDECLARED, "this repository has no remote and %d local branches; declare "
                                   "gate.integrationBranch" % len(heads))
            name, source = heads[0], "current"
        if name != AMBIGUITY_WITNESS and _ref_exists(git, root, "refs/remotes/origin/" + AMBIGUITY_WITNESS):
            return _unresolved("ambiguous", "both %s and %s exist on the remote; declare gate.integrationBranch"
                               % (name, AMBIGUITY_WITNESS))
    ref = ""
    if with_ref:
        ref = "origin/" + name if _ref_exists(git, root, "refs/remotes/origin/" + name) else name
    return {"name": name, "source": source, "reason": "", "ref": ref}


def candidates(root, git=None):
    """The branches that can be the integration branch without anyone's declaration: the remote's default and
    `develop` when the remote has it, else the only local branch of a repo with no remote."""
    git = git or (lambda root, *args: _gitcmd.run(root, *args, timeout=10))
    found = resolve_branch(root, {}, git, with_ref=False)["name"]
    names = {found} if found else set()
    head = git(root, "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD")[1].strip()
    if head:
        names.add(head[len("origin/"):] if head.startswith("origin/") else head)
    if _ref_exists(git, root, "refs/remotes/origin/" + AMBIGUITY_WITNESS):
        names.add(AMBIGUITY_WITNESS)
    return names


def remote_tip(root, branch):
    """The integration branch's tip on origin as git ls-remote says, or ""."""
    if not str(branch or "").strip():
        return ""
    ref = _branch_ref(branch)
    tip = _git(root, "ls-remote", "--refs", "origin", ref)[1].split()
    if len(tip) != 2 or tip[1] != ref or base_commit(root, tip[0]) != tip[0]:
        return ""
    return tip[0]


def is_ancestor(root, commit, tip):
    return _git(root, "merge-base", "--is-ancestor", commit, tip)[0] == 0


def integrated(root, base, branch):
    tip = remote_tip(root, branch)
    return bool(tip) and is_ancestor(root, base, tip)


def unchanged_file(root, base, name):
    relative = Path(name)
    if relative.is_absolute() or ".." in relative.parts:
        return None
    name = relative.as_posix()
    path = root / relative
    if path.resolve() != path or not path.is_file():
        return None
    code, entry = _gitcmd.run(root, "--no-replace-objects", "ls-tree", base, "--", name, timeout=10, text=False)
    if code != 0 or not entry.startswith((b"100644 blob ", b"100755 blob ")):
        return None
    code, upstream = _gitcmd.run(root, "--no-replace-objects", "show", f"{base}:{name}", timeout=10, text=False)
    return upstream if code == 0 and path.read_bytes() == upstream else None


def _tail(text):
    text = " ".join(str(text or "").split())
    return text[-TAIL:]


def _handoff(root, base):
    """`(command, branch, base sha, reason)`: the certifier's command as it is at `base`, without
    running anything of it; command () with the reason when it cannot be used."""
    if not root or not base:
        return (), "", "", "no worktree or base is known"
    sha = base_commit(root, base)
    if not sha:
        return (), "", "", "the base %s is not a commit here" % base
    root = Path(root).resolve()
    config = unchanged_file(root, sha, "flow.config.json")
    if config is None:
        return (), "", sha, ("flow.config.json is missing, or differs from the base %s" % sha[:12])
    try:
        parsed = json.loads(config)
    except ValueError as exc:
        return (), "", sha, "flow.config.json at the base does not parse: %s" % exc
    declared = certifier(parsed if isinstance(parsed, dict) else {})
    command = declared["command"]
    # The base's own declaration; the remote's default and the checked-out branch come from `root`.
    decided = resolve_branch(root, parsed if isinstance(parsed, dict) else {}, with_ref=False)
    branch = decided["name"]
    if declared["errors"]:
        return (), branch, sha, "; ".join(declared["errors"])
    if not command:
        return (), branch, sha, "gate.certifier is not configured"
    scripts = [word for word in command if "/" in word]
    if not scripts:
        return (), branch, sha, "gate.certifier.command names no repo script to verify against the base"
    changed = [word for word in scripts if unchanged_file(root, sha, word) is None]
    if changed:
        return (), branch, sha, "the handoff script %s differs from the base %s" % (", ".join(changed), sha[:12])
    if not branch:
        return (), "", sha, "no integration branch: %s" % decided["reason"]
    return tuple(command), branch, sha, ""


def resolve(root, base):
    """`(command, reason)`: the already integrated handoff command, whose policy chooses scope, and
    "" -- or `((), why it is unavailable)`. The `eligible` check's output tail is in the reason."""
    try:
        command, branch, sha, why = _handoff(root, base)
        if not command:
            return (), why
        root = Path(root).resolve()
        if not integrated(root, sha, branch):
            return (), "the base %s is not yet in origin/%s" % (sha[:12], branch)
        check = subprocess.run([*command, "eligible", sha], cwd=root, timeout=30,
                               capture_output=True, text=True)
        if check.returncode:
            detail = _tail(check.stderr or check.stdout)
            return (), "`eligible %s` exited %d%s" % (sha[:12], check.returncode, ": " + detail if detail else "")
        return tuple(command), ""
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError) as error:
        return (), "the handoff check failed: %s: %s" % (type(error).__name__, _tail(error))


def status(root, base, change, head=""):
    """`(payload, branch, reason)`: what `<prefix> status <change> [--head <sha>]` says of a handed-off change
    (one JSON object, `state` one of STATUS_STATES, or "published" when the project defines it), else
    `(None, branch, why not)`; exit 78 is "unsupported", for the caller's fallback. `branch` is the
    integration branch the base's config names, "" when it could not be read. With `head`, the certifier is
    asked about that commit, and `certifies` says whether its answer is about it."""
    try:
        command, branch, _sha, why = _handoff(root, base)
        if not command:
            return None, branch, why
        result = subprocess.run([*command, "status", change, *(("--head", head) if head else ())],
                                cwd=Path(root).resolve(), timeout=30,
                                capture_output=True, text=True)
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError) as error:
        return None, "", "the status check failed: %s: %s" % (type(error).__name__, _tail(error))
    if result.returncode == STATUS_UNSUPPORTED:
        return None, branch, "the queue does not support `status` (exit 78)"
    if result.returncode:
        detail = _tail(result.stderr or result.stdout)
        return None, branch, "`status` exited %d%s" % (result.returncode, ": " + detail if detail else "")
    try:
        payload = json.loads(result.stdout)
    except ValueError:
        return None, branch, "`status` printed no JSON object: %s" % _tail(result.stdout)
    if not isinstance(payload, dict) or payload.get("state") not in STATUS_STATES + ("published",):
        return None, branch, "`status` printed an unknown state: %s" % _tail(json.dumps(payload)[:300])
    return payload, branch, ""


def certifies(payload, head, change=""):
    """Whether a certifier's `status` answer certifies the commit `head`: it says `integrated` or `published`
    AND echoes that same commit in `head`. An answer about a change by name alone is about some other tree,
    and one that names another change than the one asked about is not an answer to the question."""
    return (isinstance(payload, dict) and payload.get("state") in ("integrated", "published")
            and bool(head) and payload.get("head") == head
            and (not change or payload.get("change") in (None, change)))


def fetch(root, branch):
    """Bring origin/<branch> up to date for an ancestry proof; never prompts. "" or why it failed."""
    code, _out = _gitcmd.run(root, "fetch", "--quiet", "origin", "--", branch, timeout=60)
    return "" if code == 0 else "git fetch failed (exit %d)" % code


def contains(root, head, branch):
    """`(True | False | None, why)`: whether the commit `head` is in origin/<branch> (None = unknown)."""
    if not root or not head:
        return None, "no checkout or commit to check"
    if not str(branch or "").strip():
        return None, "no integration branch is known here"
    try:
        failed = fetch(root, branch)
        tip = remote_tip(root, branch)
        if not tip:
            return None, "origin/%s is not known here%s" % (branch, " (%s)" % failed if failed else "")
        if is_ancestor(root, head, tip):
            return True, "%s is in origin/%s (%s)" % (head[:12], branch, tip[:12])
        return False, "%s is not in origin/%s (%s)" % (head[:12], branch, tip[:12])
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        return None, "the ancestry check failed: %s" % _tail(error)


def enqueue(root, base, change, review_root, say):
    """Report an accepted handoff separately from an integrated change."""
    if not base:
        return True
    command, why = resolve(root, base)
    if not command:
        say(f"integration handoff pending: the approved handoff is unavailable ({why})")
        return False
    try:
        result = subprocess.run([*command, "enqueue", change, review_root], cwd=root, timeout=120,
                                capture_output=True, text=True)
    except (OSError, subprocess.SubprocessError) as error:
        say(f"integration handoff pending: {error}")
        return False
    if result.returncode:
        detail = (result.stderr or result.stdout).strip()[-400:]
        say(f"integration handoff pending: {detail or result.returncode}")
        return False
    say("approved change queued for candidate integration (not integrated yet)")
    return True
