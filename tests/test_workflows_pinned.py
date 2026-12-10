"""The release pipeline's supply chain: every action pinned to a commit, least privilege per job,
and provenance a downstream installer (the Homebrew tap) can verify.

A tag such as `@v4` can be moved to other code by whoever controls that repository; a 40-character
commit SHA cannot. Text-level checks: the suite stays stdlib only (no YAML parser).
"""

from __future__ import annotations

import glob
import os
import re
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORKFLOWS = sorted(glob.glob(os.path.join(REPO, ".github", "workflows", "*.yml")))


def _read(path: str) -> str:
    with open(path, encoding="utf-8") as fh:
        return fh.read()


class TestWorkflowsArePinned(unittest.TestCase):
    def test_every_uses_is_a_full_commit_sha_with_its_release_named(self):
        self.assertGreaterEqual(len(WORKFLOWS), 2)
        seen = 0
        for path in WORKFLOWS:
            for line in _read(path).splitlines():
                m = re.match(r"^\s*-?\s*uses:\s*(\S+)(.*)$", line)
                if not m:
                    continue
                seen += 1
                self.assertRegex(m.group(1), r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$", "%s: %s" % (os.path.basename(path), line))
                self.assertRegex(m.group(2), r"#\s*v\d", "%s: name the release in a comment: %s" % (path, line))
        self.assertGreater(seen, 5, "guard on the guard: no uses: line was parsed")

    def test_least_privilege(self):
        ci = _read(os.path.join(REPO, ".github", "workflows", "ci.yml"))
        self.assertIn("permissions:\n  contents: read", ci)
        publish = _read(os.path.join(REPO, ".github", "workflows", "publish.yml"))
        self.assertIn("permissions: {}", publish)  # nothing by default: each job asks for its own
        jobs = re.split(r"\n  (?=[\w-]+:\n)", publish.split("\njobs:\n", 1)[1])
        by_name = {j.split(":", 1)[0].strip(): j for j in jobs}
        self.assertEqual(set(by_name), {"test", "build", "publish", "release"})
        for name, body in by_name.items():
            self.assertIn("permissions:", body, "job %s must declare its permissions" % name)
            self.assertEqual("contents: write" in body, name == "release", name)

    def test_provenance(self):
        publish = _read(os.path.join(REPO, ".github", "workflows", "publish.yml"))
        self.assertIn("attestations: true", publish)  # PEP 740 on PyPI
        self.assertIn("actions/attest-build-provenance@", publish)
        self.assertIn("SHA256SUMS", publish)
        self.assertIn("gh release create", publish)
        self.assertNotIn("--clobber", publish)  # release assets are immutable


if __name__ == "__main__":
    unittest.main()
