"""A weaker verify mode than the project is never takes effect.

`flow.config.json` may always ask for MORE than detection inferred — that needs
no permission. Asking for less is the opt-out that turned off the render gate
on a real Astro app: `verify.mode: "unit"` sat in proxima-storefront-v2 two
lines below the `subtypes: ["frontend", "astro"]` it contradicted. Nothing
failed, nothing warned, and it stayed.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "plugins", "rein", "lib",
))

import detect  # noqa: E402

PKG_FRONTEND = json.dumps({"name": "x", "devDependencies": {"astro": "^4"},
                           "scripts": {"dev": "astro dev"}})


class WhatCountsAsADowngradeTestCase(unittest.TestCase):

    def test_asking_for_less_than_detected_is_a_downgrade(self):
        self.assertTrue(detect._is_downgrade("rendered", "unit"))
        self.assertTrue(detect._is_downgrade("plan-only", "unit"))

    def test_asking_for_more_never_is(self):
        """A project demanding a browser render of a library needs no
        permission to be stricter than it has to be."""
        self.assertFalse(detect._is_downgrade("unit", "rendered"))
        self.assertFalse(detect._is_downgrade("unit", "plan-only"))

    def test_agreeing_with_detection_is_not_a_downgrade(self):
        for mode in ("unit", "rendered", "plan-only"):
            with self.subTest(mode=mode):
                self.assertFalse(detect._is_downgrade(mode, mode))


class EndToEndTestCase(unittest.TestCase):
    """Through `resolve`, which is what every caller actually reads."""

    def _resolve(self, cfg):
        with tempfile.TemporaryDirectory() as root:
            with open(os.path.join(root, "package.json"), "w", encoding="utf-8") as fh:
                fh.write(PKG_FRONTEND)
            with open(os.path.join(root, "flow.config.json"), "w", encoding="utf-8") as fh:
                json.dump(cfg, fh)
            return detect.resolve(root)

    def test_an_undated_opt_out_does_not_take_effect(self):
        r = self._resolve({"verify": {"mode": "unit"}})
        self.assertEqual(r["verifyPolicy"]["mode"], "rendered")

    def test_the_warning_names_the_fix_not_just_the_problem(self):
        r = self._resolve({"verify": {"mode": "unit"}})
        warning = next(w for w in r["verifyWarnings"] if "weaker" in w)
        self.assertIn("subtypes", warning)

    def test_asking_for_more_still_needs_no_date(self):
        with tempfile.TemporaryDirectory() as root:
            with open(os.path.join(root, "pyproject.toml"), "w", encoding="utf-8") as fh:
                fh.write("")
            with open(os.path.join(root, "flow.config.json"), "w", encoding="utf-8") as fh:
                json.dump({"verify": {"mode": "rendered"}}, fh)
            r = detect.resolve(root)
        self.assertEqual(r["verifyPolicy"]["mode"], "rendered")

    def test_the_policy_dict_gains_no_new_key(self):
        """The policy keeps exactly these four keys."""
        r = self._resolve({"verify": {"mode": "unit"}})
        self.assertEqual(set(r["verifyPolicy"]), {"mode", "requires", "forbids", "tools"})


if __name__ == "__main__":
    unittest.main()
