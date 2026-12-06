"""`ship` config block exposure."""

from __future__ import annotations

import _state  # noqa: F401  (isolates the drivers' state home)
import json
import os
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO_ROOT, "plugins", "rein", "lib"))

import detect  # noqa: E402
import ship_decide as sd  # noqa: E402

class TestResolveExposesShip(unittest.TestCase):
    def _root(self, cfg):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        if cfg is not None:
            with open(os.path.join(d, "flow.config.json"), "w") as fh:
                json.dump(cfg, fh)
        return d

    def test_ship_block_is_exposed_raw(self):
        root = self._root({"ship": {"maxRetries": 7}})
        resolved = detect.resolve(root)
        self.assertEqual(resolved["ship"], {"maxRetries": 7})
        self.assertEqual(sd.ShipConfig.from_flow_config(resolved).max_retries, 7)

    def test_ship_is_empty_when_absent(self):
        self.assertEqual(detect.resolve(self._root({"stack": "python"}))["ship"], {})
        self.assertEqual(detect.resolve(self._root(None))["ship"], {})
