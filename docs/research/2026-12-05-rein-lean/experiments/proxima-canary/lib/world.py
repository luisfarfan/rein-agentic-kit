"""Throwaway worlds for the PROXIMA canary: a local bare origin that answers as GitHub, a clone with a
worktree, a fake `gh`, and every command of both sides run with one isolated environment.

Nothing here reaches the network: `git@github.com:luisfarfan/<repo>.git` is served by lib/bin/canary-ssh from a
bare repository under the world's `remotes/`, and `gh` is lib/bin/gh. Nothing of the user's HOME, git
configuration or REIN state is read or written.
"""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import shutil
import subprocess
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
BIN = HERE / "bin"
SEED = HERE / "seed"
OWNER = "luisfarfan"
TEST_SCRIPT = ("#!/bin/sh\n"
               "# stands for the repo's test command: leaves a mark outside the repo, so a run here is visible\n"
               "echo ran >> \"${CANARY_TEST_MARK:-/dev/null}\"\n"
               "echo 'Ran 1 test in 0.001s'\necho OK\n")


class Run:
    """The environment of one canary run: tools, isolated HOME, output directory."""

    def __init__(self, rein_bin, eng, workdir, out):
        self.rein_bin = str(Path(rein_bin).resolve())
        self.rein_lib = str(Path(self.rein_bin).parent.parent / "lib")
        self.eng = Path(eng).resolve()
        self.scripts = self.eng / "scripts"
        self.vendored = Path(os.environ.get("CANARY_REIN252") or (self.eng / "skills/tools/rein")).resolve()
        self.workdir = Path(workdir).resolve()
        self.out = Path(out).resolve()
        self.home = self.workdir / "home"
        self.home.mkdir(parents=True, exist_ok=True)
        (self.home / ".gitconfig").write_text(
            "[user]\n\tname = Canary\n\temail = canary@example.test\n[commit]\n\tgpgSign = false\n"
            "[init]\n\tdefaultBranch = main\n[advice]\n\tdetachedHead = false\n[protocol \"file\"]\n\tallow = always\n")

    def base_env(self, world=None):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "REIN_", "PROXIMA_", "CANARY_"))}
        env.update({
            "HOME": str(self.home), "GIT_CONFIG_GLOBAL": str(self.home / ".gitconfig"), "GIT_CONFIG_NOSYSTEM": "1",
            "PATH": f"{BIN}:{env.get('PATH', '/usr/bin:/bin')}", "PYTHONDONTWRITEBYTECODE": "1",
            "GIT_SSH_COMMAND": str(BIN / "canary-ssh"), "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C",
            "REIN_GATE_LOG_DIR": str(self.workdir / "rein-gate-log"), "REIN_STATE_DIR": str(self.workdir / "rein-state"),
            "NO_COLOR": "1",
        })
        if world is not None:
            env.update({"CANARY_REMOTES": str(world.remotes), "CANARY_GH": str(world.gh),
                        "CANARY_CALLS": str(world.calls), "CANARY_TEST_MARK": str(world.mark)})
        return env


class Result:
    def __init__(self, argv, code, stdout, stderr):
        self.argv, self.code, self.stdout, self.stderr = argv, code, stdout, stderr

    @property
    def text(self):
        return self.stdout + self.stderr

    def json(self):
        return json.loads(self.stdout)


class World:
    """One scenario's repositories. `kind` is "queue" (proxima-api) or "handoff" (proxima-admin)."""

    def __init__(self, run: Run, name: str, kind: str, change: str = "c1", legacy: bool = False, config=None):
        self.run, self.name, self.kind, self.change, self.legacy = run, name, kind, change, legacy
        self.config = config  # a function: default flow.config -> the flow.config this scenario's base has
        self.dir = run.workdir / name
        if self.dir.exists():
            shutil.rmtree(self.dir)
        self.remotes = self.dir / "remotes"
        self.gh = self.dir / "gh"
        self.calls = self.dir / "certifier-calls.log"
        self.mark = self.dir / "test-ran.mark"
        self.clone = self.dir / "clone"
        self.wt = self.dir / "wt"
        self.repo = "proxima-api" if kind == "queue" else "proxima-admin"
        self.url = f"git@github.com:{OWNER}/{self.repo}.git"
        self.bare = self.remotes / f"{self.repo}.git"
        self.transcript = run.out / f"{name}.txt"
        self.transcript.parent.mkdir(parents=True, exist_ok=True)
        self.transcript.write_text(f"# scenario {name} ({kind}); world {self.dir}\n")
        for folder in (self.remotes, self.gh):
            folder.mkdir(parents=True)
        self.calls.touch()
        self.env = run.base_env(self)
        self.gh_runs = []
        self.build()

    # -- running commands -------------------------------------------------------------------------------

    def sh(self, argv, cwd=None, env=None, check=True, note=""):
        argv = [str(a) for a in argv]
        merged = {**self.env, **(env or {})}
        started = time.time()
        done = subprocess.run(argv, cwd=str(cwd or self.dir), env=merged, capture_output=True, text=True, timeout=180)
        result = Result(argv, done.returncode, done.stdout, done.stderr)
        with self.transcript.open("a") as fh:
            fh.write(f"\n$ {'(' + note + ') ' if note else ''}{shlex.join(argv)}   [cwd {cwd or self.dir}]\n")
            fh.write(result.stdout if result.stdout.endswith("\n") or not result.stdout else result.stdout + "\n")
            if result.stderr:
                fh.write("".join("stderr| " + line + "\n" for line in result.stderr.rstrip("\n").split("\n")))
            fh.write(f"[exit {result.code}, {time.time() - started:.1f}s]\n")
        if check and result.code:
            raise RuntimeError(f"command failed ({result.code}): {shlex.join(argv)}\n{result.text[-1500:]}")
        return result

    def git(self, *args, cwd=None, check=True, note=""):
        return self.sh(["git", *args], cwd=cwd or self.wt, check=check, note=note)

    def rev(self, ref="HEAD", cwd=None):
        return self.git("rev-parse", ref, cwd=cwd).stdout.strip()

    def bare_rev(self, ref):
        done = subprocess.run(["git", "-C", str(self.bare), "rev-parse", "--verify", "-q", ref], capture_output=True,
                              text=True, env=self.env)
        return done.stdout.strip()

    # -- the world ---------------------------------------------------------------------------------------

    def flow_config(self):
        cfg = self.default_config()
        return self.config(cfg) if self.config else cfg

    def default_config(self):
        hook = "scripts/integration-queue-hook.sh" if self.kind == "queue" else "scripts/integration-handoff.sh"
        if self.legacy:  # what REIN 2.5.2 reads
            return {"commands": {"lint": "sh scripts/run-lint.sh", "test": "sh scripts/run-tests.sh"},
                    "gate": {"integrationBranch": "develop", "integrationReady": ["sh", hook]}}
        return {"commands": {"lint": "sh scripts/run-lint.sh", "test": "sh scripts/run-tests.sh"},
                "gate": {"integrationBranch": "develop",
                         "certifier": {"command": ["sh", hook], "covers": ["test"]}},
                "review": {"required": "always"}}

    def build(self):
        hooks = self.run.eng / "docs/rein-3/hooks"
        hook_src = (hooks / "proxima-api/scripts/integration-queue-hook.sh" if self.kind == "queue"
                    else hooks / "proxima-admin/scripts/integration-handoff.sh")
        self.hook_name = hook_src.name
        self.sh(["git", "init", "-q", "--bare", "-b", "main", str(self.bare)])
        seed = self.dir / "seed"
        self.sh(["git", "init", "-q", "-b", "main", str(seed)])
        (seed / "README.md").write_text("# canary\n")
        self.sh(["git", "add", "-A"], cwd=seed)
        self.sh(["git", "commit", "-qm", "initial"], cwd=seed)
        self.sh(["git", "remote", "add", "origin", self.url], cwd=seed)
        self.sh(["git", "push", "-q", "origin", "main"], cwd=seed)
        self.sh(["git", "checkout", "-q", "-b", "develop"], cwd=seed)
        files = {
            ".gitignore": ".rein/\n", ".python-version": "3.12\n",
            ".github/workflows/ci.yml": (SEED / ("ci-api.yml" if self.kind == "queue" else "ci-handoff.yml")).read_text(),
            "flow.config.json": json.dumps(self.flow_config(), indent=2) + "\n",
            f"scripts/{self.hook_name}": hook_src.read_text(),
            "scripts/run-tests.sh": TEST_SCRIPT,
            "scripts/run-lint.sh": "#!/bin/sh\necho 'lint ok'\n",
            "src/modules/catalog/domain/__init__.py": "",
            "tests/unit/test_base.py": "def test_base():\n    assert True\n",
        }
        for path, text in files.items():
            file = seed / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(text)
        self.sh(["git", "add", "-A"], cwd=seed)
        self.sh(["git", "commit", "-qm", "base: config, certifier hook, CI workflow"], cwd=seed)
        self.sh(["git", "push", "-q", "origin", "develop"], cwd=seed)
        shutil.rmtree(seed)
        self.sh(["git", "clone", "-q", self.url, str(self.clone)])
        self.git("checkout", "-q", "-B", "develop", "origin/develop", cwd=self.clone)
        worker = self.run.scripts / ("integration-queue.py" if self.kind == "queue" else "candidate-handoff.py")
        self.worker = worker
        self.spy = BIN / "worker-spy.py"
        self.env["CANARY_REAL_WORKER"] = str(worker)
        if self.kind == "queue":
            self.git("config", "--local", "proxima.integrationQueue", str(self.spy), cwd=self.clone)
        else:
            self.env["PROXIMA_HANDOFF_PATH"] = str(self.spy)
        self.git("worktree", "add", "-q", "-b", f"feat/{self.change}", str(self.wt), "origin/develop", cwd=self.clone)
        self.base = self.rev("origin/develop")

    # -- the change under review -------------------------------------------------------------------------

    @property
    def path(self):
        return f"src/modules/catalog/domain/{self.change}.py"

    def commit(self, text, path=None, message=None):
        path = path or self.path
        file = self.wt / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)
        self.git("add", path)
        self.git("commit", "-qm", message or f"{self.change}: {text.strip()[:30]}")
        return self.rev()

    def rein(self, *args, cwd=None, check=False, env=None, note=""):
        return self.sh(["python3", self.run.rein_bin, *args], cwd=cwd or self.wt, check=check, env=env, note=note)

    def review(self, files=None, verdict="APPROVED", change=None):
        files = files or [self.path]
        return self.rein("review", "record", "--change", change or self.change, "--files", ",".join(files),
                         "--verdict", verdict, "--reviewer", "canary-reviewer", "--agent", "canary-agent", check=True)

    def status(self, change=None, extra=(), gate=True):
        """`rein gate` (the checks this machine owes) then `rein status` text (saved) and --json (judged)."""
        change = change or self.change
        self.last_gate = self.rein("gate", str(self.wt), note="rein gate") if gate else None
        self.calls.write_text("")
        self.rein("status", str(self.wt), "--change", change, *extra, note="rein status (text)")
        self.calls.write_text("")
        done = self.rein("status", str(self.wt), "--change", change, "--json", *extra, note="rein status --json")
        try:
            report = done.json()
        except ValueError:
            report = None
        return done, report

    def certifier_calls(self):
        return [line for line in self.calls.read_text().splitlines() if line.strip()]

    # -- Engineering's commands ----------------------------------------------------------------------------

    def queue(self, *args, check=True, note=""):
        return self.sh(["python3", self.worker, "--repo", self.wt, *args], cwd=self.wt, check=check, note=note)

    def hook(self, *args, check=False, env=None, note=""):
        return self.sh(["sh", self.wt / "scripts" / self.hook_name, *args], cwd=self.wt, check=check, env=env, note=note)

    def handoff(self, *args, check=True, note=""):
        return self.sh(["python3", self.worker, "--repo", self.wt, *args], cwd=self.wt, check=check, note=note)

    def queue_state(self):
        common = self.git("rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip()
        path = Path(common) / "proxima-integration" / "queue.json"
        return json.loads(path.read_text()) if path.exists() else None

    def queue_path(self):
        common = self.git("rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip()
        return Path(common) / "proxima-integration" / "queue.json"

    # -- the fake GitHub -------------------------------------------------------------------------------------

    def github_run(self, sha, branch, conclusion="success", status="completed", failed_step=None, run_id=None,
                   evidence=None):
        """Record one CI run of exactly `sha` on `branch`, with the jobs and the evidence artifact the queue demands."""
        run_id = run_id or 1000 + len(self.gh_runs) + 1
        repo = f"{OWNER}/{self.repo}"
        run = {"id": run_id, "run_attempt": 1, "head_sha": sha, "head_branch": branch, "event": "push",
               "path": ".github/workflows/ci.yml", "status": status, "conclusion": conclusion if status == "completed" else None,
               "html_url": f"https://github.example/{repo}/actions/runs/{run_id}", "repository": {"full_name": repo},
               "head_repository": {"full_name": repo}, "created_at": "2026-12-07T12:00:00Z",
               "run_started_at": "2026-12-07T12:00:00Z"}
        self.gh_runs.append(run)
        (self.gh / "runs.json").write_text(json.dumps(self.gh_runs))
        if self.kind != "queue" or status != "completed":
            return run
        policy = json.loads((self.run.eng / "policy/integration-queue.json").read_text())["repos"]["proxima-api"]
        labels = policy["runner_labels"]
        jobs = []
        for number, (name, steps) in enumerate(policy["required_jobs"].items(), 1):
            done = [{"name": step, "status": "completed",
                     "conclusion": "failure" if step == failed_step else "success"} for step in steps]
            jobs.append({"id": run_id * 10 + number, "name": name, "run_id": run_id, "run_attempt": 1, "head_sha": sha,
                         "status": "completed", "conclusion": "failure" if failed_step and failed_step in steps else "success",
                         "runner_name": "canary-runner", "started_at": "2026-12-07T12:00:01Z",
                         "completed_at": "2026-12-07T12:09:00Z", "labels": [labels[0]], "steps": done})
        (self.gh / "jobs").mkdir(exist_ok=True)
        (self.gh / "jobs" / f"{run_id}.json").write_text(json.dumps(jobs))
        name = policy["evidence"]["artifact"].format(attempt=1)
        (self.gh / "artifacts").mkdir(exist_ok=True)
        (self.gh / "artifacts" / f"{run_id}.json").write_text(json.dumps(
            [{"name": name, "expired": False, "size_in_bytes": 400}]))
        if conclusion == "success":
            active = (self.queue_state() or {}).get("active") or {}
            batch = active.get("candidate") or {}
            workflow = self.git("rev-parse", f"{sha}:.github/workflows/ci.yml", cwd=self.clone).stdout.strip()
            record = evidence or {"base": batch.get("base"), "inputs": {
                "schema": 2, "sha": sha, "tree": batch.get("tree"), "workflow": workflow, "coverage_core": "sysmon",
                "python": "3.12"}}
            folder = self.gh / "evidence" / str(run_id) / name
            folder.mkdir(parents=True, exist_ok=True)
            (folder / policy["evidence"]["file"]).write_text(json.dumps(record))
        return run
