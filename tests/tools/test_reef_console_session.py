"""Verify local-console admission without starting X or changing a login session."""

import os
from pathlib import Path
import stat
import subprocess
from types import SimpleNamespace
import unittest
from unittest import mock

from tools import reef_console_session as console
from tools import reef_desktop as desktop


def eligible_context():
    return {"platform": "linux", "uid": 1000, "effective_uid": 1000,
            "username": "reef-admin", "expected_user": "reef-admin", "environment": {},
            "terminal": "/dev/tty1", "foreground": True,
            "session": {"User": "1000", "Name": "reef-admin", "Remote": "no", "Active": "yes",
                        "State": "active", "Type": "tty", "Class": "user", "TTY": "tty1",
                        "VTNr": "1", "Seat": "seat0", "Service": "login"}}


class ConsoleAdmissionTests(unittest.TestCase):
    def test_only_the_designated_active_local_console_login_is_eligible(self):
        context = eligible_context()
        self.assertTrue(console.local_login_eligible(**context))
        for field, value in (("platform", "win32"), ("uid", 0), ("effective_uid", 0),
                             ("username", "someone-else"), ("terminal", "/dev/pts/0"),
                             ("terminal", "/dev/tty2"), ("foreground", False)):
            with self.subTest(field=field):
                self.assertFalse(console.local_login_eligible(**{**context, field: value}))
        for key in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY", "DISPLAY", "WAYLAND_DISPLAY"):
            with self.subTest(variable=key):
                self.assertFalse(console.local_login_eligible(**{**context, "environment": {key: "set"}}))
        for field, value in (("User", "1001"), ("Name", "someone-else"), ("Remote", "yes"),
                             ("Active", "no"), ("State", "closing"), ("Type", "x11"),
                             ("Class", "background"), ("TTY", "pts/0"), ("VTNr", "2"),
                             ("Seat", ""), ("Service", "sshd")):
            with self.subTest(property=field):
                changed = {**context["session"], field: value}
                self.assertFalse(console.local_login_eligible(**{**context, "session": changed}))
        self.assertFalse(console.local_login_eligible(**{**context, "session": {}}))

    def test_logind_query_uses_the_actual_callers_session_not_environment_id(self):
        properties = eligible_context()["session"]
        completed = SimpleNamespace(returncode=0, stdout="\n".join(key + "=" + value for key, value in properties.items()))
        run = mock.Mock(return_value=completed)
        with mock.patch.object(os, "environ", {**os.environ, "XDG_SESSION_ID": "another-session"}):
            self.assertEqual(console.read_login_session("/usr/bin/loginctl", run=run), properties)
        command = run.call_args.args[0]
        self.assertEqual(command[:4], ["/usr/bin/loginctl", "show-session", "self", "--no-pager"])
        self.assertNotIn("another-session", command)
        self.assertEqual(run.call_args.kwargs["timeout"], 3)
        self.assertFalse(run.call_args.kwargs.get("shell", False))

    def test_unavailable_or_ambiguous_logind_evidence_refuses_entry(self):
        for result in (SimpleNamespace(returncode=1, stdout="Active=yes"),
                       SimpleNamespace(returncode=0, stdout="Active=yes\nActive=no"),
                       SimpleNamespace(returncode=0, stdout="X" * 8193)):
            self.assertEqual(console.read_login_session("loginctl", run=lambda *args, **kwargs: result), {})
        for error in (OSError("missing"), subprocess.TimeoutExpired("loginctl", 3)):
            run = mock.Mock(side_effect=error)
            self.assertEqual(console.read_login_session("loginctl", run=run), {})

    def test_startx_uses_explicit_client_server_and_keeps_arguments_separate(self):
        root = Path("state with spaces").absolute()
        startx = Path("bin/startx").absolute()
        python = Path("runtime/python").absolute()
        desktop = Path("tools/reef desktop.py").absolute()
        xorg = Path("bin/Xorg").absolute()
        manager = Path("bin/openbox").absolute()
        command = console.startx_command(root, startx=startx, xorg=xorg, python=python, desktop=desktop,
                                         window_manager=manager)
        self.assertEqual(command, [str(startx), str(python), "-B", str(desktop), "--root", str(root),
                                   "--window-manager", str(manager), "--", str(xorg), "vt1", "-keeptty", "-nolisten", "tcp"])

    def test_terminal_probe_requires_real_foreground_tty1_device(self):
        with mock.patch.object(console.os, "isatty", return_value=True), \
                mock.patch.object(console.os, "fstat", return_value=SimpleNamespace(st_mode=stat.S_IFCHR, st_rdev=99)), \
                mock.patch.object(console.os, "major", return_value=4, create=True), \
                mock.patch.object(console.os, "minor", return_value=1, create=True), \
                mock.patch.object(console.os, "ttyname", return_value="/dev/tty1", create=True), \
                mock.patch.object(console.os, "tcgetpgrp", return_value=200, create=True), \
                mock.patch.object(console.os, "getpgrp", return_value=200, create=True):
            self.assertEqual(console.terminal_context(), ("/dev/tty1", True))
            with mock.patch.object(console.os, "minor", return_value=2):
                self.assertEqual(console.terminal_context(), (None, False))
            with mock.patch.object(console.os, "getpgrp", return_value=201):
                self.assertEqual(console.terminal_context(), ("/dev/tty1", False))

    def test_ssh_entry_exits_without_probing_or_starting_a_display(self):
        fake_pwd = SimpleNamespace(getpwuid=mock.Mock())
        with mock.patch.object(console.sys, "platform", "linux"), \
                mock.patch.object(console.os, "getuid", return_value=1000, create=True), \
                mock.patch.object(console.os, "geteuid", return_value=1000, create=True), \
                mock.patch.object(os, "environ", {"SSH_CONNECTION": "present"}), \
                mock.patch.dict("sys.modules", {"pwd": fake_pwd}), \
                mock.patch.object(console, "terminal_context") as terminal, \
                mock.patch.object(console.subprocess, "run") as run:
            self.assertEqual(console.main(["--start", "--root", "unused"]), 0)
        terminal.assert_not_called()
        fake_pwd.getpwuid.assert_not_called()
        run.assert_not_called()

    def test_eligible_console_starts_only_on_explicit_request_and_releases_session_lock(self):
        fake_pwd = SimpleNamespace(getpwuid=lambda uid: SimpleNamespace(pw_name="reef-admin"))
        lock = mock.Mock()
        with mock.patch.object(console.sys, "platform", "linux"), \
                mock.patch.object(console.os, "getuid", return_value=1000, create=True), \
                mock.patch.object(console.os, "geteuid", return_value=1000, create=True), \
                mock.patch.object(os, "environ", {}), \
                mock.patch.dict("sys.modules", {"pwd": fake_pwd, "tkinter": SimpleNamespace()}), \
                mock.patch.object(console, "terminal_context", return_value=("/dev/tty1", True)), \
                mock.patch.object(console, "read_login_session", return_value=eligible_context()["session"]), \
                mock.patch.object(console.shutil, "which", side_effect=lambda name: str(Path("bin", name).absolute())), \
                mock.patch.object(desktop, "acquire_session_lock", return_value=lock), \
                mock.patch.object(console.subprocess, "run", return_value=SimpleNamespace(returncode=0)) as run:
            legacy_args = ["--root", "state with spaces", "--user", "reef-admin"]
            self.assertEqual(console.main(legacy_args), 0)
            run.assert_not_called()
            self.assertEqual(console.main(["--start", *legacy_args]), 0)
        self.assertEqual(run.call_count, 1)
        self.assertIn("--window-manager", run.call_args.args[0])
        self.assertIn("-nolisten", run.call_args.args[0])
        self.assertEqual(run.call_args.kwargs, {"check": False})
        lock.close.assert_called_once_with()

    def test_ordinary_terminal_never_queries_logind_or_starts_x(self):
        fake_pwd = SimpleNamespace(getpwuid=lambda uid: SimpleNamespace(pw_name="reef-admin"))
        with mock.patch.object(console.sys, "platform", "linux"), \
                mock.patch.object(console.os, "getuid", return_value=1000, create=True), \
                mock.patch.object(console.os, "geteuid", return_value=1000, create=True), \
                mock.patch.object(os, "environ", {}), \
                mock.patch.dict("sys.modules", {"pwd": fake_pwd}), \
                mock.patch.object(console, "terminal_context", return_value=("/dev/pts/0", True)), \
                mock.patch.object(console, "read_login_session") as session, \
                mock.patch.object(console.subprocess, "run") as run:
            self.assertEqual(console.main(["--start", "--root", "unused"]), 0)
        session.assert_not_called()
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
