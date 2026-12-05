"""Only graphical child processes follow the desktop session lifetime."""

from pathlib import Path
import threading
import unittest
from unittest.mock import Mock

from tools.reef_graphical_session import run_session


class GraphicalSessionTests(unittest.TestCase):
    def test_closing_desktop_stops_its_window_manager_without_core_commands(self):
        manager = Mock()
        manager.poll.return_value = None
        desktop = Mock()
        desktop.poll.return_value = 0
        popen = Mock(side_effect=[manager, desktop])
        self.assertEqual(run_session(Path("core state"), Path("openbox"), popen=popen), 0)
        manager.terminate.assert_called_once()
        desktop.terminate.assert_not_called()
        self.assertEqual(popen.call_count, 2)
        command = popen.call_args_list[1].args[0]
        self.assertIn("--maximized", command)
        self.assertNotIn("--fullscreen", command)
        self.assertNotIn("serve", command)

    def test_window_manager_failure_stops_only_the_created_desktop(self):
        manager = Mock()
        manager.poll.side_effect = [None, 1, 1]
        desktop = Mock()
        desktop.poll.return_value = None
        popen = Mock(side_effect=[manager, desktop])
        self.assertEqual(run_session(Path("state"), Path("openbox"), popen=popen), 1)
        desktop.terminate.assert_called_once()

    def test_session_stop_cleans_both_graphical_children(self):
        manager, desktop = Mock(), Mock()
        manager.poll.return_value = desktop.poll.return_value = None
        stopped = threading.Event()
        stopped.set()
        self.assertEqual(run_session(Path("state"), Path("openbox"),
                                     popen=Mock(side_effect=[manager, desktop]), stopped=stopped), 0)
        desktop.terminate.assert_called_once()
        manager.terminate.assert_called_once()
