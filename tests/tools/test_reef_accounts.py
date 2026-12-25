"""Exercise the Linux account broker with an in-memory user table. Never call useradd."""
from pathlib import Path
import tempfile
import threading
import unittest
from uuid import uuid4
from unittest.mock import patch

from tools.reef_account_service import AccountBroker


class FakeLinux:
    def __init__(self):
        self.identities = {"owner": 1000, "external": 2001}
        self.passwords = {}
        self.locked = set()
        self.busy = False
        self.markers = {}

    def ssh_restricted(self, name):
        return name in self.identities

    def uid(self, name, marker=None):
        if marker and name in self.identities and self.markers.get(name) != marker:
            return -1
        return self.identities.get(name)

    def create(self, name, marker=None):
        self.markers[name] = marker
        self.identities[name] = max(3000, *self.identities.values()) + 1
        self.locked.add(name)

    def lock(self, name, locked):
        if locked:
            self.locked.add(name)
        else:
            self.locked.discard(name)

    def password(self, name, password):
        self.passwords[name] = password
        self.locked.discard(name)

    def delete(self, name):
        if self.busy:
            raise OSError("simulated busy user")
        del self.identities[name]


class AccountBrokerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "accounts.db"
        self.linux = FakeLinux()
        self.broker = AccountBroker(self.path, 1000, self.linux)
        self.args = {"login_name": "alice", "operation_id": uuid4().hex}
        self.user = {**self.args, "linux_uid": 3001}

    def test_broker_fragments_share_one_receive_budget(self):
        from unittest.mock import MagicMock
        from tools import reef_account_service as service
        peer = MagicMock()
        broker = MagicMock()
        peer.recv.side_effect = [b'{"action":', b'"session",', b'"arguments":{}}\n']
        with patch.object(service.time, "monotonic", side_effect=[0, 0, 1, 3]):
            service._exchange(broker, peer, 1, 3001)
        self.assertEqual(peer.recv.call_count, 2)
        self.assertEqual([call.args[0] for call in peer.settimeout.call_args_list], [3, 2])
        broker.handle.assert_not_called()

    def test_password_rejection_preserves_first_change_for_a_fresh_session(self):
        import subprocess
        self.broker.call(1000, "prepare", **self.args)
        self.broker.call(1000, "issue", **self.user)
        old = self.broker.call(3001, "session")["result"]
        with patch.object(self.linux, "password", side_effect=subprocess.CalledProcessError(1, "fixture")), \
                patch("tools.reef_account_service._boundary", return_value=("boot", 140)):
            reply = self.broker.call(3001, "change_password", password="Fixture password", epoch=old["epoch"])
        self.assertEqual((reply["status"], reply["reason"]), ("rejected", "invalid_new_password"))
        self.assertEqual(self.broker.handle(3001, "session", {}, ("boot", 110, "old"))["status"], "rejected")
        fresh = self.broker.handle(3001, "session", {}, ("boot", 150, "fresh"))["result"]
        self.assertNotEqual(fresh["epoch"], old["epoch"])
        self.assertTrue(fresh["password_change_required"])
        with patch.object(self.linux, "password", side_effect=subprocess.TimeoutExpired("fixture", 1)):
            reply = self.broker.call(3001, "change_password", password="Another password", epoch=fresh["epoch"])
        self.assertEqual(reply["status"], "unknown")
        self.assertEqual(self.broker.call(3001, "session")["reason"], "session_revoked")

    def test_owner_only_new_account_one_time_credential_and_replay(self):
        for uid in (0, 1001, 2001):
            self.assertEqual(self.broker.call(uid, "prepare", **self.args)["status"], "rejected")
        for name in ("external", "owner", "../../../bad", "--bad", "UPPER", "a:b"):
            bad = dict(login_name=name, operation_id=uuid4().hex)
            self.assertEqual(self.broker.call(1000, "prepare", **bad)["status"], "rejected")
        reply = self.broker.call(1000, "prepare", **self.args)
        self.assertEqual(reply["result"]["linux_uid"], 3001)
        self.assertIn("alice", self.linux.locked)
        self.assertEqual(self.broker.call(1000, "prepare", **self.args), reply)
        issued = self.broker.call(1000, "issue", **self.user)["result"]["initial_password"]
        self.assertGreaterEqual(len(issued), 20)
        self.assertEqual(self.linux.passwords["alice"], issued)
        broker = AccountBroker(self.path, 1000, self.linux)
        self.assertNotIn("initial_password", broker.call(1000, "issue", **self.user)["result"])
        self.assertNotIn(issued.encode(), self.path.read_bytes())

    def test_deleted_login_leaves_only_replay_evidence_without_the_linux_name(self):
        self.broker.call(1000, "prepare", **self.args)
        self.broker.call(1000, "issue", **self.user)
        args = dict(self.user, operation_id=uuid4().hex)
        self.assertEqual(self.broker.call(1000, "delete", **args)["status"], "known")
        self.assertNotIn(b"alice", self.path.read_bytes())
        self.assertTrue(self.broker.call(1000, "delete", **args)["result"]["replayed"])
        different = dict(args, login_name="bob")
        self.assertEqual(self.broker.call(1000, "delete", **different)["reason"], "operation_conflict")
        self.assertEqual(self.broker.call(1000, "prepare", **self.args)["reason"], "account_no_longer_available")

    def test_incomplete_ssh_policy_blocks_credentials_and_resume(self):
        self.broker.call(1000, "prepare", **self.args)
        with patch.object(self.linux, "ssh_restricted", return_value=False):
            for action in ("issue", "reset", "resume"):
                reply = self.broker.call(1000, action, **self.user)
                self.assertEqual(reply["reason"], "ssh_policy_mismatch")
        self.assertFalse(self.linux.passwords)
        self.assertIn("alice", self.linux.locked)
        self.assertEqual(self.broker.call(1000, "issue", **self.user)["status"], "known")
        current = self.linux.passwords["alice"]
        session = self.broker.call(3001, "session")["result"]
        with patch.object(self.linux, "ssh_restricted", return_value=False):
            reply = self.broker.call(3001, "change_password", password="new test password", epoch=session["epoch"])
            self.assertEqual(reply["reason"], "ssh_policy_mismatch")
        self.assertEqual(current, self.linux.passwords["alice"])

    def test_self_password_change_and_revocation(self):
        self.broker.call(1000, "prepare", **self.args)
        initial = self.broker.call(1000, "issue", **self.user)["result"]["initial_password"]
        session = self.broker.call(3001, "session")["result"]
        self.assertTrue(session["password_change_required"])
        for uid, password in ((2001, "Not my password"), (3001, "short"), (3001, "newline\npassword"),
                              (3001, initial)):
            change = self.broker.call(uid, "change_password", password=password, epoch=session["epoch"])
            self.assertEqual(change["status"], "rejected")
        change = self.broker.call(3001, "change_password", password="My own password", epoch=session["epoch"])
        self.assertFalse(change["result"]["password_change_required"])
        self.assertNotEqual(change["result"]["epoch"], session["epoch"])
        self.assertEqual(self.broker.call(3001, "change_password", password="Another password",
                                          epoch=session["epoch"])["status"], "rejected")
        reset = dict(self.user, operation_id=uuid4().hex)
        self.assertEqual(self.broker.call(3001, "reset", **reset)["status"], "rejected")
        new = self.broker.call(1000, "reset", **reset)["result"]["initial_password"]
        self.assertNotEqual(new, initial)
        self.assertNotIn("initial_password", self.broker.call(1000, "reset", **reset)["result"])
        self.assertTrue(self.broker.call(3001, "session")["result"]["password_change_required"])

    def test_a_second_channel_on_a_pre_reset_transport_cannot_renew_its_session(self):
        self.broker.call(1000, "prepare", **self.args)
        with patch("tools.reef_account_service._boundary", return_value=("boot", 100)):
            self.broker.call(1000, "issue", **self.user)
        connection = ("boot", 110, "initial-bridge")
        first = self.broker.handle(3001, "session", {}, connection)
        with patch("tools.reef_account_service._boundary", return_value=("boot", 120)):
            changed = self.broker.handle(3001, "change_password",
                {"epoch": first["result"]["epoch"], "password": "First password"}, connection)
        self.assertEqual(changed["status"], "known")
        self.assertEqual(self.broker.handle(3001, "session", {}, connection)["status"], "known")
        other_channel = ("boot", 110, "later-bridge")
        self.assertEqual(self.broker.handle(3001, "session", {}, other_channel)["reason"], "session_revoked")
        with patch("tools.reef_account_service._boundary", return_value=("boot", 140)):
            self.broker.call(1000, "reset", **dict(self.user, operation_id=uuid4().hex))
        self.assertEqual(self.broker.handle(3001, "session", {}, connection)["status"], "rejected")
        self.assertEqual(self.broker.handle(3001, "session", {}, ("boot", 150, "new"))["status"], "known")
        self.assertEqual(self.broker.handle(3001, "session", {}, ("next-boot", 50, "new"))["status"], "known")

    def test_unrelated_sessions_remain_available_during_a_slow_password_reset(self):
        self.broker.call(1000, "prepare", **self.args)
        self.broker.call(1000, "issue", **self.user)
        bob = {"login_name": "bob", "operation_id": uuid4().hex}
        uid = self.broker.call(1000, "prepare", **bob)["result"]["linux_uid"]
        self.broker.call(1000, "issue", linux_uid=uid, **bob)
        started, release, observed = threading.Event(), threading.Event(), threading.Event()

        def hold(name, password):
            started.set()
            release.wait(5)

        self.linux.password = hold
        reset = dict(self.user, operation_id=uuid4().hex)
        worker = threading.Thread(target=lambda: self.broker.call(1000, "reset", **reset))
        replies = []

        def read_sessions():
            replies.extend(self.broker.call(peer, "session")["status"] for peer in (3001, uid))
            observed.set()

        reader = threading.Thread(target=read_sessions)
        worker.start()
        try:
            self.assertTrue(started.wait(2))
            reader.start()
            self.assertTrue(observed.wait(1))
            self.assertEqual(replies, ["rejected", "known"])
        finally:
            release.set()
            worker.join(5)
            if reader.ident is not None:
                reader.join(5)

    def test_creation_recovery_requires_the_same_reserved_identity(self):
        create = self.linux.create

        def interrupted(name, marker):
            create(name, marker)
            raise OSError("simulated lost system command reply")

        self.linux.create = interrupted
        self.assertEqual(self.broker.call(1000, "prepare", **self.args)["status"], "unknown")
        self.linux.create = create
        recovered = AccountBroker(self.path, 1000, self.linux)
        other = dict(self.args, login_name="someone")
        self.assertEqual(recovered.call(1000, "prepare", **other)["status"], "rejected")
        self.assertNotIn("someone", self.linux.identities)
        self.assertEqual(recovered.call(1000, "prepare", **self.args)["status"], "known")
        self.assertEqual(recovered.call(1000, "issue", **self.user)["status"], "known")
        self.linux.markers["alice"] = "manually-replaced"
        self.assertEqual(recovered.call(1000, "delete", **dict(self.user, operation_id=uuid4().hex))["status"],
                         "rejected")
        self.assertIn("alice", self.linux.identities)

    def test_only_the_installing_owner_can_verify_login_readiness(self):
        self.broker.call(1000, "prepare", **self.args)
        self.broker.call(1000, "issue", **self.user)
        args = dict(login_name="alice", linux_uid=3001)
        self.assertEqual(self.broker.call(1000, "login_ready", **args)["status"], "rejected")
        session = self.broker.call(3001, "session")["result"]
        self.broker.call(3001, "change_password", password="Changed password", epoch=session["epoch"])
        self.assertEqual(self.broker.call(1000, "login_ready", **args)["status"], "known")
        self.assertEqual(self.broker.call(3001, "login_ready", **args)["status"], "rejected")
        self.broker.call(1000, "suspend", **dict(self.user, operation_id=uuid4().hex))
        self.assertEqual(self.broker.call(1000, "login_ready", **args)["status"], "rejected")

    def test_no_external_user_or_reused_uid_management(self):
        self.broker.call(1000, "prepare", **self.args)
        self.broker.call(1000, "issue", **self.user)
        self.linux.identities["alice"] = 2002
        for login_name, linux_uid in (("external", 2001), ("owner", 1000), ("alice", 3001), ("alice", 2002)):
            for action in ("delete", "reset", "issue", "suspend", "resume"):
                result = self.broker.call(1000, action, login_name=login_name, linux_uid=linux_uid,
                                          operation_id=uuid4().hex)
                self.assertEqual(result["status"], "rejected", result)
        self.assertEqual(len(self.linux.identities), 3)


class AccessInstallerTests(unittest.TestCase):
    def test_installed_ssh_entry_is_fixed_and_scoped_to_managed_linux_users(self):
        from tools.setup_reef_access import SSH_POLICY, launcher, unit
        self.assertTrue(SSH_POLICY.strip().startswith("Match Group reef-users"))
        for line in ("ForceCommand /usr/local/bin/reef-ssh", "DisableForwarding yes", "PermitTTY no",
                     "PermitUserRC no", "PermitTunnel no", "AuthenticationMethods password"):
            self.assertIn(line, SSH_POLICY)
        script = launcher(1000)
        compile(script, "reef-ssh", "exec")
        self.assertNotIn("SSH_ORIGINAL_COMMAND", script)
        self.assertNotIn("sys.argv", script)
        self.assertIn("expected_core_uid=1000", script)
        self.assertIn(" --owner-uid 1000", unit(1000))
        self.assertNotIn(str(Path.cwd()), script + unit(1000))

    def test_effective_ssh_restrictions_are_checked_for_the_login(self):
        from tools.reef_account_service import LinuxUsers
        settings = ("forcecommand /usr/local/bin/reef-ssh\ndisableforwarding yes\npermittty no\n"
                    "permittunnel no\npermituserrc no\nx11forwarding no\nmaxsessions 1\n"
                    "authenticationmethods password\npasswordauthentication yes\npubkeyauthentication no\n")
        with patch("subprocess.run") as run:
            run.return_value.stdout = settings
            self.assertTrue(LinuxUsers().ssh_restricted("alice"))
            command = run.call_args.args[0]
            self.assertEqual(command[:3], ["/usr/sbin/sshd", "-T", "-C"])
            self.assertIn("user=alice", command[3])
            for key in settings.splitlines():
                run.return_value.stdout = settings.replace(key, "")
                self.assertFalse(LinuxUsers().ssh_restricted("alice"), key)

    def test_unmanaged_installation_targets_are_preserved(self):
        from tools.setup_reef_access import _check_targets
        with tempfile.TemporaryDirectory() as home:
            root = Path(home)
            owner, entry, backup = root / "owner", root / "reef-ssh", root / "backup"
            targets = {entry: b"fixed"}
            _check_targets(owner, 1000, targets, backup)
            entry.write_bytes(b"other")
            with self.assertRaises(PermissionError):
                _check_targets(owner, 1000, targets, backup)
            entry.unlink()
            backup.write_bytes(b"another config")
            with self.assertRaises(PermissionError):
                _check_targets(owner, 1000, targets, backup)
            self.assertEqual(backup.read_bytes(), b"another config")
            backup.unlink()
            entry.symlink_to(backup)
            with self.assertRaises(PermissionError):
                _check_targets(owner, 1000, targets, backup)

    def test_installer_never_makes_the_core_owner_root(self):
        from tools.setup_reef_access import launcher, unit
        for render in (launcher, unit):
            with self.assertRaises(ValueError):
                render(0)
