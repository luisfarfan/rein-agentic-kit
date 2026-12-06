"""What `rein ship` and `rein quick` share when they stop a worker and read an auditor's verdict."""

from __future__ import annotations

import _state  # noqa: F401  (isolates the drivers' state home)
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "plugins", "rein", "lib"))

import ship  # noqa: E402
from orca_client import OrcaError  # noqa: E402

SETTLED = {"worker": {"stage": "settled", "state": "succeeded"}}
RUNNING = {"worker": {"stage": "running", "state": "running"}}


class StopAndConfirm(unittest.TestCase):
    def client(self, show, stop=None):
        client = mock.Mock()
        client.worker_show.side_effect = show if isinstance(show, Exception) else None
        if not isinstance(show, Exception):
            client.worker_show.return_value = show
        if stop is not None:
            client.worker_stop.side_effect = stop
        return client

    def test_a_worker_that_settled_is_confirmed(self):
        client = self.client(SETTLED)
        self.assertEqual(ship.stop_and_confirm(client, "d1")[0], True)
        client.worker_stop.assert_called_once_with("d1")

    def test_a_worker_still_running_is_not_confirmed_and_says_so(self):
        confirmed, detail = ship.stop_and_confirm(self.client(RUNNING), "d1")
        self.assertIs(confirmed, False)
        self.assertIn("still reports the worker as running", detail)

    def test_a_failed_stop_is_reported_but_the_look_decides(self):
        confirmed, detail = ship.stop_and_confirm(self.client(SETTLED, stop=OrcaError("x", "gone")), "d1")
        self.assertIs(confirmed, True)
        self.assertIn("worker-stop failed", detail)

    def test_a_failed_look_is_neither_confirmed_nor_unconfirmed(self):
        confirmed, detail = ship.stop_and_confirm(self.client(OrcaError("x", "down")), "d1")
        self.assertIsNone(confirmed)
        self.assertIn("worker-show failed", detail)


class AuditEpisode(unittest.TestCase):
    def test_a_new_episode_after_a_succeeded_worker_is_the_verdict(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "episode.json")
            open(path, "w").close()
            episode = {"path": path}
            with mock.patch.object(ship._gate, "latest_episode", return_value=episode):
                self.assertEqual(ship.audit_episode(tmp, "demo", "succeeded", "other"), (episode, ""))
                got, why = ship.audit_episode(tmp, "demo", "succeeded", ship._episode_stamp(episode))
        self.assertIsNone(got)
        self.assertIn("without recording a review episode", why)

    def test_a_failed_worker_or_a_missing_episode_gives_a_reason_naming_the_worktree(self):
        with mock.patch.object(ship._gate, "latest_episode", return_value={"path": "/x"}):
            got, why = ship.audit_episode("/wt", "demo", "failed", "")
        self.assertIsNone(got)
        self.assertIn("(failed)", why)
        self.assertIn("/wt", why)
        got, why = ship.audit_episode("", "demo", "", "")
        self.assertIsNone(got)
        self.assertIn("(no audit worktree)", why)


if __name__ == "__main__":
    unittest.main()
