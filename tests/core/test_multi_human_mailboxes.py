import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from reef.core._impl.mailbox_settings import HumanMailboxManager


class _FakeSMTP:
    sent = []

    def __init__(self, host, port, timeout=10, context=None):
        self.host, self.port = host, port

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def starttls(self, context=None):
        pass

    def login(self, username, password):
        pass

    def send_message(self, message):
        self.__class__.sent.append((self.host, message["From"], message["To"], message["Subject"], message["Message-ID"]))
        return {}


class _FakeIMAP:
    messages = {}

    def __init__(self, host, port, timeout=10, ssl_context=None):
        self.host = host

    def login(self, username, password):
        return ("OK", [b"logged in"])

    def select(self, folder, readonly=True):
        return ("OK", [b"1"])

    def response(self, code):
        return ("UIDVALIDITY", [b"42"])

    def uid(self, command, *args):
        if command == "SEARCH":
            uids = " ".join(str(u) for u in sorted(self.messages.get(self.host, {}))).encode("ascii")
            return ("OK", [uids])
        if command == "FETCH":
            uid = int(args[0])
            raw = self.messages[self.host][uid]
            return ("OK", [(b"1 (BODY[HEADER] {10})", raw)])
        return ("NO", [])

    def logout(self):
        return ("BYE", [])


class _FakeCore:
    def __init__(self, request_id):
        self.request_id = request_id
        self.stopped = []

    def birth_request_status(self, request_id):
        return {"status": "known", "result": {"request": {
            "request_id": request_id, "state": "queued", "reminder": {"clock_active": True}}}}

    def stop_birth_clock(self, request_id, *, operation_id, actor, channel):
        self.stopped.append((request_id, actor, channel))
        return {"status": "known", "result": {"committed": False}}


class PerHumanMailboxTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "core"
        self.root.mkdir(mode=0o700)
        self.admin_id = uuid4().hex
        self.alice_id = uuid4().hex
        _FakeSMTP.sent = []
        _FakeIMAP.messages = {}
        self.manager = HumanMailboxManager(
            self.root, admin_id=self.admin_id, smtp_factory=_FakeSMTP, imap_factory=_FakeIMAP
        )

    def tearDown(self):
        self._tmp.cleanup()

    @staticmethod
    def _config(host="mail.example.com", *, include_imap=True, addr="alice@example.com"):
        cfg = {
            "sender_address": "bot-" + addr,
            "recipient_address": addr,
            "smtp": {"host": host, "port": 465, "security": "ssl", "username": "bot", "password": "secret"},
        }
        if include_imap:
            cfg["imap"] = {"host": host, "port": 993, "security": "ssl", "username": "bot", "password": "secret"}
        return cfg

    def test_regular_human_requires_imap_and_rejects_private_hosts(self):
        alice_settings = self.manager.settings_for(self.alice_id)
        self.assertFalse(self.manager.has_configured_mailbox(self.alice_id))
        # Missing IMAP rejected for regular human
        err = alice_settings.replace(None, configuration=self._config(include_imap=False))
        self.assertEqual(err, "invalid_mailbox_configuration")
        # Private/loopback/link-local hosts rejected for regular human
        for bad_host in ("127.0.0.1", "localhost", "10.0.0.5", "169.254.169.254", "::1"):
            err = alice_settings.replace(None, configuration=self._config(host=bad_host))
            self.assertEqual(err, "invalid_mailbox_configuration", f"Expected refusal for {bad_host}")
        # Valid public host + SMTP + IMAP succeeds
        err = alice_settings.replace(None, configuration=self._config(host="mail.example.com"))
        self.assertIsNone(err)
        self.assertTrue(self.manager.has_configured_mailbox(self.alice_id))
        self.assertTrue((self.root / "humans" / self.alice_id / "reminder-mailbox" / "active.json").exists())

    def test_per_human_send_and_reply_polling_propagates_owner_human_id(self):
        alice_settings = self.manager.settings_for(self.alice_id)
        self.assertIsNone(alice_settings.replace(None, configuration=self._config(host="alice.example.com")))
        sender = self.manager.sender_for(self.alice_id)
        req_id = uuid4().hex
        sender({
            "template_id": "reef-birth-reminder-v1",
            "request_id": req_id,
            "state": "queued",
            "ready_since_ns": 100,
            "sent_at_ns": 200,
        })
        self.assertTrue((self.root / "humans" / self.alice_id / "reminder_mailbox_state.json").exists())
        self.assertFalse((self.root / "decisions" / "reminder_mailbox_state.json").exists())
        self.assertEqual(len(_FakeSMTP.sent), 1)
        _, _, _, subject, msg_id = _FakeSMTP.sent[0]

        _FakeIMAP.messages["alice.example.com"] = {
            1: (f"From: alice@example.com\r\nIn-Reply-To: {msg_id}\r\nSubject: Re: {subject}\r\n\r\n").encode("utf-8")
        }
        core = _FakeCore(req_id)
        polled = sender.poll_replies(core)
        self.assertEqual(polled["state"], "polled")
        self.assertEqual(polled["birth_clock_stopped_count"], 1)
        self.assertEqual(core.stopped, [(req_id, {"kind": "human", "human_id": self.alice_id}, "email_reply")])

        # Purge removes regular human's mailbox files and forbids purging admin
        self.manager.purge(self.alice_id)
        self.assertFalse((self.root / "humans" / self.alice_id / "reminder-mailbox").exists())
        self.assertFalse((self.root / "humans" / self.alice_id / "reminder_mailbox_state.json").exists())
        with self.assertRaises(ValueError):
            self.manager.purge(self.admin_id)


if __name__ == "__main__":
    unittest.main()
