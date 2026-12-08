"""`rein quick close`: the record goes before `orca worktree rm`, and never from inside the worktree.

Orca refuses to remove a worktree holding an untracked file, and `.rein/quick.json` is one
wherever `.rein/` is not ignored. Only that file is deleted: `.rein/` itself may hold tracked
files (`.rein/reviews` is versioned in some repos)."""

from __future__ import annotations

import _state  # noqa: F401  (isolates the drivers' state home)
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "plugins", "rein", "lib"))

from test_ship_done import FakeOrca, QuickCloseBase  # noqa: E402


class WatchesTheRecord(FakeOrca):
    """Notes whether the task's record still existed when Orca was asked to remove the worktree."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.record_seen = []

    def __call__(self, argv):
        if argv[1:3] == ["worktree", "rm"]:
            self.record_seen.append(os.path.isfile(_state.record(argv[4][len("path:"):])))
        return super().__call__(argv)


class RecordBeforeRemove(QuickCloseBase):
    def test_the_record_is_outside_the_worktree_and_goes_only_once_orca_removed_it(self):
        path, _ = self.linked("fix")
        self.record(path)
        self.assertFalse(os.path.exists(os.path.join(path, ".rein")), "nothing of the task is an untracked file there")
        orca = WatchesTheRecord()
        code, _ = self.close(arg=path, orca=orca)
        self.assertEqual(code, 0, self.text())
        self.assertEqual(orca.record_seen, [True])
        self.assertFalse(os.path.isfile(_state.record(path)))
        self.assertIn("removed worktree %s" % path, self.text())

    def test_only_the_record_goes_never_the_rest_of_rein(self):
        path, _ = self.linked("fix")
        self.record(path)
        reviews = os.path.join(path, ".rein", "reviews")
        os.makedirs(reviews)
        with open(os.path.join(reviews, "episode.json"), "w") as fh:
            fh.write("{}")
        code, _ = self.close(arg=path, orca=FakeOrca(fail_rm=(path,)))
        self.assertEqual(code, 126)
        self.assertTrue(os.path.isfile(os.path.join(reviews, "episode.json")))

    def test_a_failed_remove_keeps_the_record(self):
        path, _ = self.linked("fix")
        self.record(path)
        with open(_state.record(path)) as fh:
            before = fh.read()
        code, _ = self.close(arg=path, orca=FakeOrca(fail_rm=(path,)))
        self.assertEqual(code, 126)
        with open(_state.record(path)) as fh:
            self.assertEqual(fh.read(), before)
        self.assertIn("orca could not remove", self.text())


class FromInsideTheWorktree(QuickCloseBase):
    def test_run_inside_its_own_worktree_explains_and_removes_nothing(self):
        path, main = self.linked("fix")
        self.record(path)
        inside = os.path.join(path, "sub")
        os.makedirs(inside)
        code, orca = self.close(arg=path, cwd=inside)
        self.assertEqual(code, 1)
        self.assertEqual(orca.rm_paths(), [])
        self.assertTrue(os.path.isfile(_state.record(path)))
        self.assertIn("inside the worktree", self.text())
        self.assertIn("rein quick close", self.text())

    def test_without_argument_from_inside_also_explains(self):
        path, _ = self.linked("fix")
        self.record(path)
        code, orca = self.close(arg="", cwd=path, orca=FakeOrca(worktrees=[{"path": path}]))
        self.assertEqual(code, 1)
        self.assertEqual(orca.rm_paths(), [])
        self.assertIn("inside the worktree", self.text())


if __name__ == "__main__":
    unittest.main()
