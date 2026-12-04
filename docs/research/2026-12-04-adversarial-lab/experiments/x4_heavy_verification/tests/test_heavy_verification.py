"""Fixture tests: a heavy Verification must be recognised as candidate-level (deferred), not run per task.

Synthetic repos only (invented names, invented mise.toml / package.json). They call REIN's real
`verification_scope.split(command, resolved)` through `detect.resolve(<fixture dir>)`, the exact path the
ship driver takes. A command is `heavy` when `split` returns it as deferred (candidate-level).

  python3 -B -m unittest discover -s docs/research/2026-12-04-adversarial-lab/experiments/x4_heavy_verification/tests -v        (run with REIN lib on the path, see below)

Classes:
  Rein252*  assert the behaviour a correct detector must have. They FAIL on REIN 2.5.2 (expected: that is the finding)
  Control*  negatives that pass on 2.5.2 and on the reference detector (guard against "flag everything")
  Reference* run the same cases through the X4 reference detector D1: they PASS, so the cases are satisfiable
"""
import json, os, sys, tempfile, textwrap, unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
LIB = os.environ.get('REIN_LIB', os.path.join(os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '..', '..', '..', '..')), 'plugins', 'rein', 'lib'))
sys.path.insert(0, LIB)
sys.path.insert(0, os.path.dirname(HERE))
import detect, verification_scope as vs   # REIN, read-only
import detectors as X4                     # reference detector D1


def make_repo(tmp, name, flow, mise_toml="", package=None):
    root = os.path.join(tmp, name)
    os.makedirs(root)
    with open(os.path.join(root, 'flow.config.json'), 'w') as f:
        json.dump(flow, f)
    if mise_toml:
        with open(os.path.join(root, 'mise.toml'), 'w') as f:
            f.write(textwrap.dedent(mise_toml))
    if package is not None:
        with open(os.path.join(root, 'package.json'), 'w') as f:
            json.dump({'name': name, 'scripts': package}, f)
    return root


def rein_heavy(command, root):
    """What REIN 2.5.2 decides: is the command (or part of it) the repo's candidate-level verification?"""
    _targeted, deferred = vs.split(command, detect.resolve(root))
    return bool(deferred)


class Fixtures(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        tmp = self._tmp.name
        # Family 1: `mise run verify|ci` where the configured test is something else (alias of a heavier chain)
        self.ci_repo = make_repo(tmp, 'acme-api', {'stack': 'python', 'commands': {'test': 'mise run test:unit', 'testOne': 'mise run test:one -- {target}'}},
                                 """
            [tasks."test:unit"]
            run = "uv run pytest tests/unit -q"
            [tasks."test:one"]
            run = "uv run pytest"
            [tasks.lint]
            run = "uv run ruff check ."
            [tasks.ci]
            alias = "verify"
            depends = ["lint"]
            run = "sh scripts/ci.sh all"
            """)
        os.makedirs(os.path.join(self.ci_repo, 'scripts'))
        with open(os.path.join(self.ci_repo, 'scripts', 'ci.sh'), 'w') as f:
            f.write("#!/bin/sh\nset -eu\nuv run ruff check src/\nuv run pytest tests/unit tests/integration -q\n")
        # Family 2: whole-suite wrappers that differ from commands.test by one alias
        self.wrap_repo = make_repo(tmp, 'acme-web', {'stack': 'node', 'commands': {'test': 'mise run test:unit', 'build': 'mise run build:prepared'}},
                                   """
            [tasks.test]
            description = "Whole suite"
            run = "pnpm run gen:client && node scripts/ci/run-all-tests.cjs"
            [tasks."test:unit"]
            run = "node scripts/ci/run-all-tests.cjs"
            [tasks."build:prepared"]
            run = "pnpm exec ng build --configuration production"
            """,
                                   {'validate': 'pnpm run gen:api && pnpm test && pnpm build', 'test': 'vitest run', 'build': 'astro build', 'test:e2e': 'playwright test'})
        os.makedirs(os.path.join(self.wrap_repo, 'scripts', 'ci'))
        with open(os.path.join(self.wrap_repo, 'scripts', 'ci', 'run-all-tests.cjs'), 'w') as f:
            f.write("const { spawnSync } = require('node:child_process');\nspawnSync('pnpm', ['exec', 'ng', 'test', '--watch=false']);\n")
        # Family 3: builds spelled differently from commands.build
        self.build_repo = make_repo(tmp, 'acme-site', {'stack': 'node', 'commands': {'test': 'pnpm test', 'build': 'mise run build'}},
                                    """
            [tasks.build]
            run = "pnpm build:production"
            """,
                                    {'build': 'astro build', 'build:production': 'astro build --mode production', 'test': 'vitest run'})
        self.tmp = tmp


class Rein252HeavyIsDeferred(Fixtures):
    """FAIL on REIN 2.5.2: heavy Verification lines are classified as targeted."""

    # family 1 -- `mise run verify|ci` (R2: 274 of 3,027 lines)
    def test_mise_run_verify_alias_is_heavy(self):
        self.assertTrue(rein_heavy('mise run verify', self.ci_repo), 'verify is an alias of ci -> sh scripts/ci.sh all (lint + whole suite)')

    def test_mise_run_ci_is_heavy(self):
        self.assertTrue(rein_heavy('mise run ci', self.ci_repo), '`mise run ci` runs the whole CI script')

    def test_verify_inside_a_chain_is_heavy(self):
        self.assertTrue(rein_heavy('grep -q "x" docs/a.md && mise run verify', self.ci_repo), 'a chain keeps the heavy part')

    # family 2 -- other whole-suite wrappers (R2: 163 lines): `mise run test` when commands.test is `mise run test:unit`, `pnpm validate`
    def test_mise_run_test_when_configured_test_is_a_sibling_task(self):
        self.assertTrue(rein_heavy('mise run test', self.wrap_repo), '`mise run test` runs gen:client + the whole suite')

    def test_pnpm_validate_is_heavy(self):
        self.assertTrue(rein_heavy('pnpm validate', self.wrap_repo), 'validate = gen:api + test + build')

    def test_env_prefixed_whole_suite_wrapper_is_heavy(self):
        self.assertTrue(rein_heavy('CI=1 mise run test', self.wrap_repo), 'an env assignment does not narrow the suite')

    # family 3 -- builds (R2: 27 lines): the line spells the build differently from commands.build
    def test_pnpm_build_is_heavy_when_configured_build_is_mise(self):
        self.assertTrue(rein_heavy('pnpm build', self.build_repo), 'pnpm build == the repo build (commands.build is a mise alias of it)')

    def test_file_scoped_test_then_build_is_heavy(self):
        self.assertTrue(rein_heavy('pnpm exec vitest run src/a.test.ts && pnpm build', self.build_repo), 'the second part is a full build')

    # bonus -- e2e whole run
    def test_playwright_without_spec_is_heavy(self):
        self.assertTrue(rein_heavy('pnpm test:e2e', self.wrap_repo), '`playwright test` with no spec runs the whole e2e suite')


class ControlTargetedStaysTargeted(Fixtures):
    """PASS on 2.5.2 and on the reference detector: narrowed commands must stay targeted."""
    CASES = [('acme-api', 'uv run pytest -q tests/unit/test_orders.py'),
             ('acme-api', 'mise run test:one -- tests/unit/test_orders.py'),
             ('acme-web', 'pnpm exec vitest run src/a.test.ts'),
             ('acme-web', 'pnpm exec playwright test e2e/login.spec.ts'),
             ('acme-site', 'grep -q "Roles" docs/theming.md'),
             ('acme-site', 'pnpm exec eslint src/')]

    def _root(self, name):
        return {'acme-api': self.ci_repo, 'acme-web': self.wrap_repo, 'acme-site': self.build_repo}[name]

    def test_rein_keeps_them_targeted(self):
        for name, cmd in self.CASES:
            with self.subTest(cmd=cmd):
                self.assertFalse(rein_heavy(cmd, self._root(name)))

    def test_reference_keeps_them_targeted(self):
        for name, cmd in self.CASES:
            with self.subTest(cmd=cmd):
                self.assertFalse(X4.d1_for_dir(cmd, self._root(name)))


class ReferenceDetectorSatisfiesTheSameCases(Fixtures):
    """PASS: the X4 reference detector D1 recognises every case above, so the failing tests are satisfiable."""
    def test_all_heavy_cases(self):
        cases = [(self.ci_repo, 'mise run verify'), (self.ci_repo, 'mise run ci'), (self.ci_repo, 'grep -q "x" docs/a.md && mise run verify'),
                 (self.wrap_repo, 'mise run test'), (self.wrap_repo, 'pnpm validate'), (self.wrap_repo, 'CI=1 mise run test'),
                 (self.build_repo, 'pnpm build'), (self.build_repo, 'pnpm exec vitest run src/a.test.ts && pnpm build'),
                 (self.wrap_repo, 'pnpm test:e2e')]
        for root, cmd in cases:
            with self.subTest(cmd=cmd):
                self.assertTrue(X4.d1_for_dir(cmd, root))


if __name__ == '__main__':
    unittest.main()
