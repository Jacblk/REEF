"""Offline reminder mailbox configuration, delivery, reply, and service tests."""

from contextlib import closing
import json
import os
from pathlib import Path
import runpy
import smtplib
import socket
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from reef.core import Core, CoreService, CoreServiceClient, ReminderMailbox, ReminderMailboxError
from reef.core._impl.birth_requests import BIRTH_REMINDER_WAIT_NS, BIRTH_TIMEOUT_WAIT_NS
from reef.core._impl.decision_execution import TERMINATION_REMINDER_WAIT_NS
from tests.habitats._image import raw_image


class _SMTP:
    instances = []
    failure = None

    def __init__(self, host, port, **kwargs):
        self.host = host
        self.port = port
        self.kwargs = kwargs
        self.messages = []
        self.logins = []
        self.started_tls = False
        self.closed = False
        type(self).instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *error):
        self.closed = True

    def starttls(self, *, context):
        self.started_tls = True
        self.tls_context = context

    def login(self, username, password):
        self.logins.append((username, password))

    def send_message(self, message):
        if type(self).failure is not None:
            raise type(self).failure
        self.messages.append(message)
        return {}


class ReminderMailboxDeliveryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="reef-mailbox-")
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.root = self.folder / "core"
        self.root.mkdir()
        self.password = self.folder / "smtp-password"
        self.password.write_text("test-only-not-a-real-password\n", encoding="ascii")
        self.password.chmod(0o600)
        _SMTP.instances = []
        _SMTP.failure = None

    def config(self, **changes):
        value = {
            "version": 1,
            "sender_address": "reef-sender@example.invalid",
            "recipient_address": "named-human@example.invalid",
            "smtp": {
                "host": "smtp.example.invalid",
                "port": 465,
                "security": "ssl",
                "username": "fixture-user",
                "password_file": str(self.password),
                "timeout_seconds": 10,
            },
        }
        value.update(changes)
        path = self.folder / "mailbox.json"
        path.write_text(json.dumps(value), encoding="ascii")
        path.chmod(0o600)
        return path

    def mailbox(self, **changes):
        return ReminderMailbox.from_config_file(
            self.config(**changes), state_root=self.root, smtp_factory=_SMTP,
        )

    def test_rejects_duplicate_unknown_and_insecure_schema_without_secret_leaks(self):
        duplicate = self.folder / "duplicate.json"
        duplicate.write_text(
            '{"version":1,"version":1,"sender_address":"a@example.invalid",'
            '"recipient_address":"b@example.invalid","smtp":{}}',
            encoding="ascii",
        )
        duplicate.chmod(0o600)
        for path in (duplicate, self.config(extra="not-allowed")):
            with self.subTest(path=path.name), self.assertRaises(ReminderMailboxError) as raised:
                ReminderMailbox.from_config_file(path, state_root=self.root)
            self.assertNotIn("test-only-not-a-real-password", str(raised.exception))

        plaintext = self.config()
        value = json.loads(plaintext.read_text(encoding="ascii"))
        value["smtp"]["security"] = "none"
        plaintext.write_text(json.dumps(value), encoding="ascii")
        with self.assertRaises(ReminderMailboxError):
            ReminderMailbox.from_config_file(plaintext, state_root=self.root)

    def test_birth_payload_sends_fixed_nonprivate_message_and_records_correlation(self):
        mailbox = self.mailbox()
        request_id = "a" * 32
        result = mailbox({
            "template_id": "reef-birth-reminder-v1",
            "request_id": request_id,
            "state": "queued",
            "ready_since_ns": 100,
            "sent_at_ns": 200,
        })
        self.assertEqual(result["state"], "sent")
        self.assertEqual(len(_SMTP.instances), 1)
        message = _SMTP.instances[0].messages[0]
        self.assertEqual(message["From"], "reef-sender@example.invalid")
        self.assertEqual(message["To"], "named-human@example.invalid")
        self.assertIsNone(message["Cc"])
        self.assertIsNone(message["Bcc"])
        self.assertIn("[REEF-REMINDER:birth:" + request_id + ":", message["Subject"])
        self.assertRegex(message["Message-ID"], r"^<reef-reminder-[0-9a-f]{24}@reef\.local>$")
        body = message.get_content()
        self.assertIn("only stops the 7-day timeout clock", body)
        self.assertIn("does not commit birth or Stage B termination", body)
        state_path = self.root / "decisions" / "reminder_mailbox_state.json"
        self.assertTrue(state_path.is_file())
        state = json.loads(state_path.read_text(encoding="ascii"))
        self.assertEqual(state["correlations"][0]["kind"], "birth")
        self.assertNotIn("password", json.dumps(state).lower())
        self.assertNotIn("example.invalid", repr(mailbox))

        for private_key in ("initial_note", "reviewer_note", "private_text"):
            with self.subTest(private_key=private_key), self.assertRaises(ReminderMailboxError):
                mailbox({
                    "template_id": "reef-birth-reminder-v1",
                    "request_id": request_id,
                    "state": "queued",
                    "ready_since_ns": 100,
                    "sent_at_ns": 200,
                    private_key: "must never be delivered",
                })
        self.assertEqual(len(_SMTP.instances[0].messages), 1)

    def test_configuration_rejects_invalid_addresses_timeouts_files_and_passwords(self):
        for address in (
            "Display <person@example.invalid>",
            "one@example.invalid, two@example.invalid",
            "person@example.invalid\r\nBcc: other@example.invalid",
            "not-an-address",
        ):
            with self.subTest(address=address), self.assertRaises(ReminderMailboxError):
                self.mailbox(recipient_address=address)
        for timeout in (0, 31, True, 1.5):
            with self.subTest(timeout=timeout), self.assertRaises(ReminderMailboxError):
                self.mailbox(smtp={
                    "host": "smtp.example.invalid", "port": 465, "security": "ssl",
                    "username": "fixture-user", "password_file": str(self.password),
                    "timeout_seconds": timeout,
                })
        with self.assertRaises(ReminderMailboxError):
            ReminderMailbox.from_config_file(self.folder, state_root=self.root)
        oversized = self.folder / "oversized.json"
        oversized.write_bytes(b" " * 16385)
        oversized.chmod(0o600)
        with self.assertRaises(ReminderMailboxError):
            ReminderMailbox.from_config_file(oversized, state_root=self.root)

        self.password.write_text("first\nsecond\n", encoding="ascii")
        with self.assertRaises(ReminderMailboxError):
            self.mailbox()
        self.password.write_text("  not-trimmed  \n", encoding="ascii")
        with self.assertRaises(ReminderMailboxError):
            self.mailbox()

        if os.name == "posix":
            insecure = self.config()
            insecure.chmod(0o644)
            with self.assertRaises(ReminderMailboxError):
                ReminderMailbox.from_config_file(insecure, state_root=self.root)
            self.password.write_text("fixture\n", encoding="ascii")
            self.password.chmod(0o640)
            with self.assertRaises(ReminderMailboxError):
                self.mailbox()
            self.password.chmod(0o600)
            link = self.folder / "mailbox-link"
            link.symlink_to(self.config())
            with self.assertRaises(ReminderMailboxError):
                ReminderMailbox.from_config_file(link, state_root=self.root)
            hardlink = self.folder / "mailbox-hardlink"
            os.link(self.config(), hardlink)
            with self.assertRaises(ReminderMailboxError):
                ReminderMailbox.from_config_file(hardlink, state_root=self.root)

    def test_termination_template_and_message_ids_are_unique(self):
        mailbox = self.mailbox()
        member_id = "e" * 32
        payload = {
            "template_id": "reef-termination-reminder-v1", "member_id": member_id,
            "stage_a_id": "d" * 32,
            "state": "stage_a", "ready_since_ns": 100, "sent_at_ns": 200,
        }
        mailbox(payload)
        mailbox(payload)
        messages = [message for instance in _SMTP.instances for message in instance.messages]
        self.assertEqual(len(messages), 2)
        self.assertNotEqual(messages[0]["Message-ID"], messages[1]["Message-ID"])
        for message in messages:
            self.assertEqual(message["To"], "named-human@example.invalid")
            self.assertIn("[REEF-REMINDER:termination:" + member_id + ":", message["Subject"])
            self.assertNotIn(payload["stage_a_id"], message.as_string())
            self.assertIn("does not commit birth or Stage B termination", message.get_content())
        state = json.loads((self.root / "decisions" / "reminder_mailbox_state.json").read_text(encoding="ascii"))
        self.assertEqual(len(state["correlations"]), 1)
        self.assertEqual(state["correlations"][0]["message_id"], messages[1]["Message-ID"])

    def test_smtp_error_is_sanitized(self):
        mailbox = self.mailbox()
        _SMTP.failure = RuntimeError("test-only-not-a-real-password")
        with self.assertRaises(ReminderMailboxError) as raised:
            mailbox({
                "template_id": "reef-birth-reminder-v1", "request_id": "f" * 32,
                "state": "queued", "ready_since_ns": 100, "sent_at_ns": 200,
            })
        self.assertNotIn("test-only-not-a-real-password", str(raised.exception))
        self.assertNotIn("example.invalid", str(raised.exception))


class _IMAP:
    instances = []
    messages = {}
    uidvalidity = 7
    failure = None

    def __init__(self, host, port, **kwargs):
        if type(self).failure is not None:
            raise type(self).failure
        self.host = host
        self.port = port
        self.kwargs = kwargs
        self.readonly = None
        self.fetches = []
        self.logins = []
        self.started_tls = False
        self.closed = False
        type(self).instances.append(self)

    def login(self, username, password):
        self.logins.append((username, password))
        return "OK", [b"authenticated"]

    def select(self, folder, *, readonly):
        self.readonly = readonly
        return "OK", [str(len(type(self).messages)).encode("ascii")]

    def response(self, name):
        return name, [str(type(self).uidvalidity).encode("ascii")]

    def starttls(self, *, ssl_context):
        self.started_tls = True
        self.tls_context = ssl_context

    def uid(self, command, *args):
        if command == "SEARCH":
            return "OK", [" ".join(str(uid) for uid in sorted(type(self).messages)).encode("ascii")]
        if command == "FETCH":
            self.fetches.append(args)
            uid = int(args[0])
            return "OK", [(str(uid).encode("ascii") + b" (BODY[]", type(self).messages[uid]), b")"]
        raise AssertionError(command)

    def close(self):
        return "OK", []

    def logout(self):
        self.closed = True
        return "OK", []


class _ClockCore:
    def __init__(self, kind, target_id):
        self.kind = kind
        self.target_id = target_id
        self.stage_a_id = "a" * 32
        self.clock_active = True
        self.calls = []
        self.forbidden_calls = []

    def birth_request_status(self, request_id, **kwargs):
        if self.kind != "birth" or request_id != self.target_id:
            return {"status": "unknown", "result": None, "reason": "birth_request_not_found"}
        return {"status": "known", "result": {"request": {
            "state": "queued", "reminder": {"clock_active": self.clock_active},
        }}}

    def decision_status(self, member_id):
        if self.kind != "termination" or member_id != self.target_id:
            return {"status": "known", "result": {"termination": None}}
        return {"status": "known", "result": {"termination": {
            "stage": "stage_a", "stage_a_id": self.stage_a_id,
            "reminder": {"clock_active": self.clock_active},
        }}}

    def stop_birth_clock(self, request_id, *, operation_id, actor, channel):
        self.calls.append(("birth", request_id, operation_id, actor, channel))
        self.clock_active = False
        return {"status": "known", "result": {"committed": False, "channel": channel}}

    def stop_termination_clock(self, member_id, operation_id=None, *, actor, channel, stage_a_id):
        self.calls.append(("termination", member_id, operation_id, actor, channel, stage_a_id))
        self.clock_active = False
        return {"status": "known", "result": {"committed": False, "channel": channel}}

    def approve_birth_request(self, *args, **kwargs):
        self.forbidden_calls.append(("approve_birth_request", args, kwargs))
        raise AssertionError("Email must never approve birth")

    def execute_decision(self, *args, **kwargs):
        self.forbidden_calls.append(("execute_decision", args, kwargs))
        raise AssertionError("Email must never execute Stage B")


class ReminderMailboxReplyTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="reef-mailbox-reply-")
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.root = self.folder / "core"
        self.root.mkdir()
        self.smtp_password = self.folder / "smtp-password"
        self.imap_password = self.folder / "imap-password"
        for path in (self.smtp_password, self.imap_password):
            path.write_text("offline-fixture-secret\n", encoding="ascii")
            path.chmod(0o600)
        _SMTP.instances = []
        _SMTP.failure = None
        _IMAP.instances = []
        _IMAP.messages = {}
        _IMAP.uidvalidity = 7
        _IMAP.failure = None

    def mailbox(self, *, security="ssl", require_auth=False, imap_host="imap.example.invalid"):
        config = self.folder / "mailbox.json"
        config.write_text(json.dumps({
            "version": 1,
            "sender_address": "reef-sender@example.invalid",
            "recipient_address": "named-human@example.invalid",
            "smtp": {
                "host": "smtp.example.invalid", "port": 465, "security": "ssl",
                "username": "fixture-user", "password_file": str(self.smtp_password),
            },
            "imap": {
                "host": imap_host, "port": 993, "security": security,
                "username": "fixture-user", "password_file": str(self.imap_password),
                "require_auth_pass": require_auth,
            },
        }), encoding="ascii")
        config.chmod(0o600)
        return ReminderMailbox.from_config_file(
            config, state_root=self.root, smtp_factory=_SMTP, imap_factory=_IMAP,
        )

    def send_birth(self, mailbox, request_id="b" * 32):
        mailbox({
            "template_id": "reef-birth-reminder-v1", "request_id": request_id,
            "state": "queued", "ready_since_ns": 100, "sent_at_ns": 200,
        })
        return _SMTP.instances[-1].messages[-1]

    def test_valid_header_only_reply_stops_only_birth_clock_and_is_idempotent(self):
        mailbox = self.mailbox()
        target = "b" * 32
        outbound = self.send_birth(mailbox, target)
        core = _ClockCore("birth", target)
        _IMAP.messages = {11: (
            b"From: named-human@example.invalid\r\n"
            b"In-Reply-To: " + outbound["Message-ID"].encode("ascii") + b"\r\n"
            b"Subject: approve commit stage_b now\r\n\r\nPRIVATE BODY MUST NOT BE FETCHED"
        )}
        first = mailbox.poll_replies(core)
        self.assertEqual(first["state"], "polled")
        self.assertEqual(first["birth_clock_stopped_count"], 1)
        self.assertEqual(len(core.calls), 1)
        self.assertEqual(core.calls[0][0:2], ("birth", target))
        self.assertRegex(core.calls[0][2], r"^[0-9a-f]{32}$")
        self.assertEqual(core.calls[0][3:], ({"kind": "human"}, "email_reply"))
        self.assertFalse(core.clock_active)
        self.assertEqual(core.forbidden_calls, [])
        self.assertTrue(_IMAP.instances[0].readonly)
        fetch = _IMAP.instances[0].fetches[0][1]
        self.assertIn("BODY.PEEK[HEADER.FIELDS", fetch)
        self.assertNotIn("BODY.PEEK[]", fetch)

        second = mailbox.poll_replies(core)
        self.assertEqual(second["state"], "no_active_clocks")
        self.assertEqual(len(core.calls), 1)
        self.assertEqual(len(_IMAP.instances), 1)
        reloaded = self.mailbox()
        self.assertEqual(reloaded.poll_replies(core)["state"], "no_active_clocks")
        self.assertEqual(len(core.calls), 1)

    def test_unauthorized_automated_and_unissued_replies_do_not_stop_clock(self):
        mailbox = self.mailbox()
        target = "c" * 32
        outbound = self.send_birth(mailbox, target)
        core = _ClockCore("birth", target)
        reference = outbound["Message-ID"].encode("ascii")
        _IMAP.messages = {
            1: b"From: attacker@example.invalid\r\nIn-Reply-To: " + reference + b"\r\n\r\n",
            2: b"From: named-human@example.invalid, other@example.invalid\r\nIn-Reply-To: " + reference + b"\r\n\r\n",
            3: b"From: named-human@example.invalid\r\nAuto-Submitted: auto-replied\r\nIn-Reply-To: " + reference + b"\r\n\r\n",
            4: b"From: named-human@example.invalid\r\nReturn-Path: <>\r\nIn-Reply-To: " + reference + b"\r\n\r\n",
            5: b"From: named-human@example.invalid\r\nPrecedence: auto_reply\r\nIn-Reply-To: " + reference + b"\r\n\r\n",
            6: b"From: named-human@example.invalid\r\nSubject: [REEF-REMINDER:birth:" + target.encode("ascii") + b":000000000000000000000000]\r\n\r\n",
            7: b"From: named-human@example.invalid\r\nIn-Reply-To: invalid-prefix " + reference + b"\r\n\r\n",
        }
        result = mailbox.poll_replies(core)
        self.assertEqual(result["candidate_count"], 7)
        self.assertEqual(result["birth_clock_stopped_count"], 0)
        self.assertEqual(core.calls, [])
        self.assertTrue(core.clock_active)

    def test_termination_subject_reply_stops_only_stage_a_clock(self):
        mailbox = self.mailbox()
        target = "1" * 32
        mailbox({
            "template_id": "reef-termination-reminder-v1", "member_id": target,
            "stage_a_id": "a" * 32,
            "state": "stage_a", "ready_since_ns": 100, "sent_at_ns": 200,
        })
        subject = _SMTP.instances[-1].messages[-1]["Subject"]
        core = _ClockCore("termination", target)
        _IMAP.messages = {9: (
            b"From: named-human@example.invalid\r\nSubject: approve commit stage_b "
            + subject.encode("ascii") + b"\r\n\r\n"
        )}
        result = mailbox.poll_replies(core)
        self.assertEqual(result["termination_clock_stopped_count"], 1)
        self.assertEqual(core.calls[0][0:2], ("termination", target))
        self.assertEqual(core.calls[0][3:], ({"kind": "human"}, "email_reply", core.stage_a_id))
        self.assertEqual(core.forbidden_calls, [])

    def test_reply_cannot_stop_a_later_termination_for_the_same_member(self):
        core = _ClockCore("termination", "1" * 32)
        mailbox = self.mailbox()
        mailbox({
            "template_id": "reef-termination-reminder-v1", "member_id": core.target_id,
            "stage_a_id": core.stage_a_id,
            "state": "stage_a", "ready_since_ns": 100, "sent_at_ns": 200,
        })
        reference = _SMTP.instances[-1].messages[-1]["Message-ID"].encode("ascii")
        _IMAP.messages = {1: b"From: named-human@example.invalid\r\nIn-Reply-To: " + reference + b"\r\n\r\n"}
        core.stage_a_id = "b" * 32
        self.assertEqual(self.mailbox().poll_replies(core)["state"], "no_active_clocks")
        self.assertEqual(core.calls, [])
        self.assertTrue(core.clock_active)

    def test_legacy_termination_correlation_loads_but_cannot_stop_a_clock(self):
        core = _ClockCore("termination", "1" * 32)
        state_dir = self.root / "decisions"
        state_dir.mkdir(mode=0o700)
        state_path = state_dir / "reminder_mailbox_state.json"
        state_path.write_text(json.dumps({
            "version": 1, "imap": None,
            "correlations": [{
                "kind": "termination", "target_id": core.target_id, "token": "a" * 24,
                "message_id": "<old@reef.local>", "issued_at_ns": 200,
                "active": True, "consumed": False,
            }],
        }), encoding="ascii")
        state_path.chmod(0o600)
        _IMAP.messages = {1: b"From: named-human@example.invalid\r\nIn-Reply-To: <old@reef.local>\r\n\r\n"}
        self.assertEqual(self.mailbox().poll_replies(core)["state"], "no_active_clocks")
        self.assertEqual(core.calls, [])
        self.assertTrue(core.clock_active)

    def test_switching_imap_host_resets_the_cursor_even_with_the_same_uidvalidity(self):
        mailbox = self.mailbox()
        outbound = self.send_birth(mailbox)
        core = _ClockCore("birth", "b" * 32)
        _IMAP.messages = {99: b"From: stranger@example.invalid\r\n\r\n"}
        self.assertEqual(mailbox.poll_replies(core)["candidate_count"], 1)
        self.assertEqual(self.mailbox().poll_replies(core)["candidate_count"], 0)
        _IMAP.messages = {2: b"From: named-human@example.invalid\r\nIn-Reply-To: " +
                          outbound["Message-ID"].encode("ascii") + b"\r\n\r\n"}
        updated = self.mailbox(imap_host="another.example.invalid")
        self.assertEqual(updated.poll_replies(core)["birth_clock_stopped_count"], 1)
        self.assertEqual(len(core.calls), 1)
        state = (self.root / "decisions" / "reminder_mailbox_state.json").read_text(encoding="ascii")
        self.assertNotIn("another.example.invalid", state)
        self.assertNotIn("fixture-user", state)

    def test_stale_cycle_is_ignored_and_uidvalidity_reset_is_safe(self):
        mailbox = self.mailbox()
        target = "2" * 32
        old = self.send_birth(mailbox, target)
        new = self.send_birth(mailbox, target)
        core = _ClockCore("birth", target)
        _IMAP.messages = {4: b"From: named-human@example.invalid\r\nIn-Reply-To: "
            + old["Message-ID"].encode("ascii") + b"\r\n\r\n"}
        self.assertEqual(mailbox.poll_replies(core)["birth_clock_stopped_count"], 0)
        self.assertEqual(core.calls, [])

        _IMAP.uidvalidity += 1
        _IMAP.messages = {4: b"From: named-human@example.invalid\r\nReferences: "
            + new["Message-ID"].encode("ascii") + b"\r\n\r\n"}
        self.assertEqual(mailbox.poll_replies(core)["birth_clock_stopped_count"], 1)
        self.assertEqual(len(core.calls), 1)

    def test_starttls_and_required_authentication_pass_signal(self):
        mailbox = self.mailbox(security="starttls", require_auth=True)
        target = "9" * 32
        outbound = self.send_birth(mailbox, target)
        core = _ClockCore("birth", target)
        prefix = b"From: named-human@example.invalid\r\nIn-Reply-To: " + outbound["Message-ID"].encode("ascii")
        _IMAP.messages = {1: prefix + b"\r\n\r\n"}
        self.assertEqual(mailbox.poll_replies(core)["birth_clock_stopped_count"], 0)
        _IMAP.messages = {2: prefix + b"\r\nAuthentication-Results: mx; dkim=pass\r\n\r\n"}
        self.assertEqual(mailbox.poll_replies(core)["birth_clock_stopped_count"], 1)
        client = _IMAP.instances[0]
        self.assertTrue(client.started_tls)
        self.assertTrue(client.tls_context.check_hostname)
        self.assertEqual(client.tls_context.verify_mode, 2)

    def test_no_active_clock_and_missing_imap_skip_network(self):
        mailbox = self.mailbox()
        target = "3" * 32
        self.send_birth(mailbox, target)
        core = _ClockCore("birth", target)
        core.clock_active = False
        self.assertEqual(mailbox.poll_replies(core)["state"], "no_active_clocks")
        self.assertEqual(_IMAP.instances, [])

        config = self.folder / "outbound-only.json"
        source = json.loads((self.folder / "mailbox.json").read_text(encoding="ascii"))
        del source["imap"]
        config.write_text(json.dumps(source), encoding="ascii")
        config.chmod(0o600)
        outbound_only = ReminderMailbox.from_config_file(
            config, state_root=self.root, smtp_factory=_SMTP, imap_factory=_IMAP,
        )
        self.assertEqual(outbound_only.poll_replies(core)["state"], "imap_not_configured")
        self.assertEqual(_IMAP.instances, [])


class ReminderMailboxCoreServiceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="reef-mailbox-core-")
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.root = self.folder / "core"
        self.image = raw_image(self.folder)
        Core.provision(self.root, image=self.image, disk_mb=32, principal="fixture-operator")
        self.now = 1_700_000_000_000_000_000
        self.smtp_password = self.folder / "smtp-password"
        self.imap_password = self.folder / "imap-password"
        for path in (self.smtp_password, self.imap_password):
            path.write_text("offline-core-secret\n", encoding="ascii")
            path.chmod(0o600)
        _SMTP.instances = []
        _SMTP.failure = None
        _IMAP.instances = []
        _IMAP.messages = {}
        _IMAP.failure = None

    def mailbox(self):
        config = self.folder / "core-mailbox.json"
        config.write_text(json.dumps({
            "version": 1,
            "sender_address": "reef-sender@example.invalid",
            "recipient_address": "named-human@example.invalid",
            "smtp": {
                "host": "smtp.example.invalid", "port": 465, "security": "ssl",
                "username": "fixture-user", "password_file": str(self.smtp_password),
            },
            "imap": {
                "host": "imap.example.invalid", "port": 993, "security": "ssl",
                "username": "fixture-user", "password_file": str(self.imap_password),
            },
        }), encoding="ascii")
        config.chmod(0o600)
        return ReminderMailbox.from_config_file(
            config, state_root=self.root, smtp_factory=_SMTP, imap_factory=_IMAP,
        )

    def core(self, mailbox=None):
        return Core(
            self.root, principal="fixture-operator", host_boot="00000000-0000-4000-8000-000000000001",
            model_access_factory=lambda *args, **kwargs: object(),
            decision_clock=lambda: self.now, birth_reminder_sender=mailbox,
        )

    @staticmethod
    def managed_config():
        return {
            "sender_address": "reef-sender@example.invalid",
            "recipient_address": "named-human@example.invalid",
            "smtp": {"host": "smtp.example.invalid", "port": 587, "security": "starttls",
                     "username": "fixture-user", "password": "offline-smtp-secret"},
            "imap": {"host": "imap.example.invalid", "port": 993, "security": "ssl",
                     "username": "fixture-user", "password": "offline-imap-secret"},
        }

    def test_owner_configures_reopens_and_disables_a_private_mailbox_without_sending_a_test_message(self):
        core = self.core()
        config = self.managed_config()
        with patch.object(CoreService, "_reminder_loop", lambda self: None), \
                patch("smtplib.SMTP", _SMTP), patch("imaplib.IMAP4_SSL", _IMAP), \
                patch("socket.create_connection", side_effect=AssertionError("Unexpected network")):
            with CoreService(core) as service:
                initial = service.request("mailbox_status")
                self.assertEqual(initial["status"], "known", initial)
                self.assertEqual(initial["result"]["source"], "none")
                self.assertFalse(initial["result"]["configured"])
                saved = service.request("mailbox_configure", expected_revision=initial["result"]["revision"],
                                        configuration=config)
                self.assertEqual(saved["status"], "known", saved)
                self.assertTrue(saved["result"]["configured"])
                self.assertTrue(saved["result"]["imap"])
                self.assertEqual(saved["result"]["source"], "desktop")
                revision = saved["result"]["revision"]
                self.assertRegex(revision, "^[0-9a-f]{32}$")
                self.assertEqual(_SMTP.instances + _IMAP.instances, [])
                snapshot = service.request("snapshot")["result"]
                self.assertTrue(snapshot["births"]["mailbox_configured"])
                self.assertEqual(service.request("mailbox_disable", expected_revision=None)["reason"],
                                 "stale_mailbox_configuration")
            folder = self.root / "reminder-mailbox"
            self.assertEqual(folder.stat().st_mode & 0o777, 0o700)
            for entry in folder.iterdir():
                self.assertEqual(entry.stat().st_mode & 0o777, 0o600)
            private = (folder / "active.json").read_text(encoding="ascii")
            self.assertNotIn("offline-smtp-secret", private)
            self.assertNotIn("offline-imap-secret", private)
            for value in ("example.invalid", "offline-smtp-secret", "offline-imap-secret", "fixture-user"):
                self.assertNotIn(value, json.dumps([saved, snapshot]))
                for path in (self.root / "core.json", self.root / "service" / "receipts.sqlite3"):
                    self.assertNotIn(value.encode(), path.read_bytes())
            reopened = self.core()
            with CoreService(reopened) as service:
                self.assertEqual(service.request("mailbox_status"), saved)
                request_id = "9" * 32
                reopened.submit_birth_request({"request_id": request_id, "intent": "create_member"},
                                               actor={"kind": "human"})
                self.now += BIRTH_REMINDER_WAIT_NS
                self.assertEqual(service.poll_reminders()["result"]["birth"]["sent_request_ids"], [request_id])
                self.assertEqual(_SMTP.instances[0].logins, [("fixture-user", "offline-smtp-secret")])
                self.assertTrue(_SMTP.instances[0].started_tls)
                self.assertEqual(_SMTP.instances[0].messages[0]["To"], config["recipient_address"])
                self.assertEqual(_IMAP.instances, [])
                self.assertEqual(service.poll_reminders()["result"]["status"]["reply_poll_state"], "polled")
                self.assertEqual(_IMAP.instances[0].logins, [("fixture-user", "offline-imap-secret")])
                self.assertTrue(_IMAP.instances[0].readonly)
                disabled = service.request("mailbox_disable", expected_revision=revision)
                self.assertFalse(disabled["result"]["configured"])
                self.assertNotEqual(disabled["result"]["revision"], revision)
                self.assertTrue(reopened.birth_request_status(request_id)["result"]["request"]["reminder"]["clock_active"])
                self.assertFalse(service.request("snapshot")["result"]["births"]["mailbox_configured"])
            with CoreService(self.core()) as service:
                self.assertEqual(service.request("mailbox_status"), disabled)
            self.assertEqual([path.name for path in folder.iterdir()], ["active.json"])
            self.assertNotIn("example.invalid", (folder / "active.json").read_text(encoding="ascii"))

    def test_managed_configuration_rejects_unsafe_inputs_and_leaves_the_previous_sender_on_write_failure(self):
        config = self.managed_config()
        config.pop("imap")
        with patch.object(CoreService, "_reminder_loop", lambda self: None), CoreService(self.core()) as service:
            for invalid in (
                dict(config, recipient_address="private@example.invalid\nBcc: guest@example.invalid"),
                dict(config, imap=None), dict(config, login="extra"),
                *(dict(config, smtp=dict(config["smtp"], **change)) for change in (
                    {"password_file": str(self.smtp_password)}, {"password": ""}, {"password": "multi\nline"},
                    {"password": "a" * 4097}, {"host": "http://smtp.example.invalid"}, {"host": "a@server"},
                    {"security": "plain"}, {"port": True}, {"port": 0}, {"port": 65536})),
            ):
                rejected = service.request("mailbox_configure", expected_revision=None, configuration=invalid)
                self.assertEqual(rejected["reason"], "invalid_mailbox_configuration")
            self.assertFalse((self.root / "reminder-mailbox").exists())
            with service._reminder_gate:
                self.assertEqual(service.request("mailbox_configure", expected_revision=None,
                                                 configuration=config)["reason"], "mailbox_busy")
            saved = service.request("mailbox_configure", expected_revision=None, configuration=config)
            self.assertEqual(saved["status"], "known", saved)
            self.assertFalse(saved["result"]["imap"])
            directory = self.root / "reminder-mailbox"
            before = {p.name: p.read_bytes() for p in directory.iterdir()}
            revision = saved["result"]["revision"]
            replacement = self.managed_config()
            replacement["smtp"]["password"] = "new-secret"
            with patch("os.replace", side_effect=OSError("offline-failure")):
                failed = service.request("mailbox_configure", expected_revision=revision, configuration=replacement)
            self.assertEqual(failed["reason"], "mailbox_storage_unavailable")
            self.assertEqual({p.name: p.read_bytes() for p in directory.iterdir()}, before)
            self.assertEqual(service.request("mailbox_status"), saved)
            with patch("os.fsync", side_effect=OSError("offline-disk-full")):
                failed = service.request("mailbox_configure", expected_revision=revision, configuration=replacement)
            self.assertEqual(failed["reason"], "mailbox_storage_unavailable")
            self.assertEqual({p.name: p.read_bytes() for p in directory.iterdir()}, before)
            rotated = service.request("mailbox_configure", expected_revision=revision, configuration=replacement)
            self.assertTrue(rotated["result"]["imap"])
            self.assertNotIn(b"offline-smtp-secret", b"".join(p.read_bytes() for p in directory.iterdir()))
            self.assertFalse(_SMTP.instances or _IMAP.instances)

    def test_external_mailbox_takes_precedence_and_cannot_be_overwritten_or_disabled(self):
        external = self.mailbox()
        core = self.core(external)
        with CoreService(core, reminder_reply_poller=external) as service:
            current = service.request("mailbox_status")
            self.assertEqual(current["result"]["source"], "external")
            self.assertTrue(current["result"]["imap"])
            self.assertEqual(service.request("mailbox_configure", expected_revision=None,
                                             configuration=self.managed_config())["reason"], "mailbox_managed_externally")
            self.assertEqual(service.request("mailbox_disable", expected_revision=None)["reason"],
                             "mailbox_managed_externally")
            self.assertEqual(service.request("mailbox_status"), current)
        self.assertIs(core._decisions.reminder_sender, external)
        self.assertFalse((self.root / "reminder-mailbox").exists())

    @unittest.skipUnless(os.name == "posix", "POSIX storage checks")
    def test_redirected_private_directory_does_not_disable_other_controls_or_accept_writes(self):
        target = self.folder / "other"
        target.mkdir(mode=0o700)
        (self.root / "reminder-mailbox").symlink_to(target, target_is_directory=True)
        with CoreService(self.core()) as service:
            self.assertEqual(service.request("mailbox_status")["reason"], "mailbox_storage_unavailable")
            self.assertEqual(service.request("mailbox_configure", expected_revision=None,
                                             configuration=self.managed_config())["reason"], "mailbox_storage_unavailable")
            self.assertFalse(service.request("snapshot")["result"]["births"]["mailbox_configured"])
        self.assertEqual(list(target.iterdir()), [])

    def test_termination_reply_after_restart_stops_the_original_stage_a_clock(self):
        mailbox = self.mailbox()
        core = self.core(mailbox)
        human = {"kind": "human"}
        request = "1" * 32
        core.submit_birth_request({"request_id": request, "intent": "create_member"}, actor=human)
        member = core.approve_birth_request(request, "2" * 32, actor=human)["result"]["member_id"]
        stage_a = "3" * 32
        core.execute_decision("termination_stage_a", stage_a, actor=human,
                              member_id=member, intent="terminate")
        self.now += TERMINATION_REMINDER_WAIT_NS
        self.assertEqual(core.evaluate_termination_reminders()["result"]["sent_member_ids"], [member])
        reference = _SMTP.instances[-1].messages[-1]["Message-ID"].encode("ascii")
        _IMAP.messages = {1: b"From: named-human@example.invalid\r\nIn-Reply-To: " + reference + b"\r\n\r\n"}
        mailbox = self.mailbox()
        core = self.core(mailbox)
        self.assertEqual(mailbox.poll_replies(core)["termination_clock_stopped_count"], 1)
        termination = core.decision_status(member)["result"]["termination"]
        self.assertEqual(termination["stage_a_id"], stage_a)
        self.assertEqual(termination["stage"], "stage_a")
        self.assertFalse(termination["reminder"]["clock_active"])
        self.assertEqual(termination["reminder"]["clock_stop_channel"], "email_reply")

    def test_reply_is_polled_before_timeout_evaluation(self):
        mailbox = self.mailbox()
        core = self.core(mailbox)
        request_id = "d" * 32
        submitted = core.submit_birth_request(
            {"request_id": request_id, "intent": "create_member"}, actor={"kind": "human"},
        )
        self.assertEqual(submitted["status"], "known")
        self.now += BIRTH_REMINDER_WAIT_NS
        with patch.object(CoreService, "_reminder_loop", lambda self: None), \
                CoreService(core, reminder_reply_poller=mailbox) as service:
            first = service.poll_reminders()
            self.assertEqual(first["result"]["birth"]["sent_request_ids"], [request_id])
            outbound = _SMTP.instances[-1].messages[-1]
            _IMAP.messages = {3: (
                b"From: named-human@example.invalid\r\nReferences: "
                + outbound["Message-ID"].encode("ascii") + b"\r\n\r\n"
            )}
            self.now += BIRTH_TIMEOUT_WAIT_NS
            second = service.poll_reminders()
            self.assertEqual(second["result"]["status"]["reply_poll_state"], "polled")
            self.assertEqual(second["result"]["status"]["birth_clock_stopped_count"], 1)
            self.assertEqual(second["result"]["birth"]["timed_out_request_ids"], [])
            status = core.birth_request_status(request_id)["result"]["request"]
            self.assertEqual(status["state"], "queued")
            self.assertFalse(status["reminder"]["clock_active"])
            self.assertEqual(status["reminder"]["clock_stop_channel"], "email_reply")

    def test_default_service_has_no_network_and_imap_failure_degrades_without_leaks(self):
        with patch("smtplib.SMTP_SSL") as smtp, patch("imaplib.IMAP4_SSL") as imap:
            with CoreService(self.core()) as service:
                result = service.poll_reminders()
                self.assertEqual(result["result"]["status"]["reply_poll_state"], "not_configured")
                snapshot = service.request("snapshot")["result"]
                self.assertFalse(snapshot["lifecycle"]["reminders"]["mailbox_configured"])
                self.assertEqual(snapshot["lifecycle"]["reminders"]["state"], "paused_unconfigured")
                smtp.assert_not_called()
                imap.assert_not_called()

        other_root = self.folder / "other-core"
        Core.provision(other_root, image=self.image, disk_mb=32, principal="fixture-operator")
        self.root = other_root
        mailbox = self.mailbox()
        core = self.core(mailbox)
        request_id = "4" * 32
        core.submit_birth_request(
            {"request_id": request_id, "intent": "create_member"}, actor={"kind": "human"},
        )
        self.now += BIRTH_REMINDER_WAIT_NS
        _IMAP.failure = RuntimeError("offline-core-secret")
        with patch.object(CoreService, "_reminder_loop", lambda self: None), \
                CoreService(core, reminder_reply_poller=mailbox) as service:
            result = service.poll_reminders()
            self.assertEqual(result["result"]["birth"]["sent_request_ids"], [request_id])
            result = service.poll_reminders()
            self.assertEqual(result["result"]["status"]["reply_poll_state"], "unavailable")
            self.assertEqual(result["result"]["birth"]["sent_request_ids"], [])
            serialized = json.dumps(service.request("snapshot"))
            self.assertNotIn("offline-core-secret", serialized)
            self.assertNotIn("example.invalid", serialized)

    def test_smtp_failures_leave_both_timeout_clocks_unstarted(self):
        mailbox = self.mailbox()
        core = self.core(mailbox)
        birth_id = "5" * 32
        core.submit_birth_request(
            {"request_id": birth_id, "intent": "create_member", "display_name": "Fixture"},
            actor={"kind": "human"},
        )
        member_request = "6" * 32
        core.submit_birth_request(
            {"request_id": member_request, "intent": "create_member"}, actor={"kind": "human"},
        )
        member = core.approve_birth_request(
            member_request, "7" * 32, actor={"kind": "human"},
        )["result"]["member_id"]
        core.execute_decision(
            "termination_stage_a", "8" * 32, actor={"kind": "human"},
            member_id=member, intent="terminate",
        )
        _SMTP.failure = smtplib.SMTPDataError(550, b"offline-core-secret")
        self.now += max(BIRTH_REMINDER_WAIT_NS, TERMINATION_REMINDER_WAIT_NS)
        birth = core.evaluate_birth_reminders()
        termination = core.evaluate_termination_reminders()
        self.assertEqual(birth["result"]["sent_request_ids"], [])
        self.assertEqual(termination["result"]["sent_member_ids"], [])
        birth_status = core.birth_request_status(birth_id)["result"]
        self.assertFalse(birth_status["request"]["reminder"]["clock_active"])
        self.assertEqual(birth_status["events"][-1]["stage"], "reminder_failed")
        termination_status = core.decision_status(member)["result"]["termination"]
        self.assertFalse(termination_status["reminder"]["clock_active"])
        with closing(sqlite3.connect(self.root / "decisions" / "lifecycle.sqlite3")) as db:
            kinds = [row[0] for row in db.execute("SELECT kind FROM lifecycle_events")]
        self.assertIn("termination_reminder_failed", kinds)
        self.assertNotIn("offline-core-secret", json.dumps(birth_status) + json.dumps(termination_status))

    @unittest.skipUnless(
        sys.platform.startswith("linux") and hasattr(socket, "SO_PEERCRED") and os.geteuid() != 0,
        "Requires the protected non-root Linux Unix socket",
    )
    def test_slow_background_poll_does_not_block_rpc_and_thread_shutdown(self):
        entered = threading.Event()
        release = threading.Event()
        poll_finished = threading.Event()
        listening = threading.Event()

        class SlowPoller:
            def poll_replies(self, core):
                entered.set()
                release.wait(5)
                poll_finished.set()
                return {"state": "polled", "birth_clock_stopped_count": 0,
                        "termination_clock_stopped_count": 0}

        core = self.core()
        with CoreService(core, reminder_reply_poller=SlowPoller()) as service:
            reminder_worker = service._reminder_worker
            self.assertTrue(entered.wait(3))
            stop = threading.Event()
            errors = []

            original_listen = socket.socket.listen

            def mark_listening(sock, *args, **kwargs):
                result = original_listen(sock, *args, **kwargs)
                if sock.getsockname() == str(core.root / "control.sock"):
                    listening.set()
                return result

            def serve():
                try:
                    with patch.object(socket.socket, "listen", mark_listening):
                        service.serve_forever(stop_event=stop)
                except BaseException as error:
                    errors.append(error)

            listener = threading.Thread(target=serve, name="test-mailbox-socket")
            listener.start()
            try:
                # bind() creates the path before the socket accepts connections.
                self.assertTrue(listening.wait(3), errors)
                client = CoreServiceClient(core.root, timeout_seconds=1)
                started = time.monotonic()
                reply = client.request("snapshot")
                self.assertEqual(reply["status"], "known", reply)
                self.assertLess(time.monotonic() - started, 2)
                self.assertFalse(poll_finished.is_set())
            finally:
                stop.set()
                release.set()
                listener.join(5)
            self.assertFalse(listener.is_alive())
            self.assertEqual(errors, [])
        self.assertFalse(reminder_worker.is_alive())


class ReminderMailboxCliTests(unittest.TestCase):
    def test_environment_default_and_omission(self):
        cli = runpy.run_module("reef.core.__main__")
        with patch.dict(os.environ, {"REEF_REMINDER_MAILBOX_CONFIG": "/tmp/environment-mailbox.json"}):
            options = cli["parser"]().parse_args(["--root", "/tmp/core", "serve"])
            self.assertEqual(options.reminder_mailbox_config, Path("/tmp/environment-mailbox.json"))
        with patch.dict(os.environ, {}, clear=True):
            options = cli["parser"]().parse_args(["--root", "/tmp/core", "serve"])
            self.assertIsNone(options.reminder_mailbox_config)

    def test_serve_option_wires_one_mailbox_and_bad_config_fails_fast(self):
        cli = runpy.run_module("reef.core.__main__")
        parser = cli["parser"]()
        options = parser.parse_args([
            "--root", "/tmp/core", "serve", "--reminder-mailbox-config", "/tmp/mailbox.json",
            "--pressure-memory-mb", "512", "--pressure-storage-mb", "1024",
            "--pressure-stop-member", "a" * 32, "--pressure-stop-member", "b" * 32,
        ])
        mailbox = object()
        with patch("reef.core.ReminderMailbox.from_config_file", return_value=mailbox) as load, \
                patch("reef.core._impl.runtime.Core") as core_type, \
                patch("reef.core._impl.service.CoreService") as service_type, \
                patch.dict(cli, {"Core": core_type, "CoreService": service_type}):
            service = service_type.return_value.__enter__.return_value
            self.assertEqual(cli["run"](options)["status"], "known")
            load.assert_called_once()
            self.assertEqual(load.call_args.kwargs["state_root"], options.root)
            self.assertEqual(core_type.call_args.kwargs["birth_reminder_sender"], mailbox)
            service_type.assert_called_once_with(core_type.return_value, reminder_reply_poller=mailbox,
                pressure_memory_mb=512, pressure_storage_mb=1024, pressure_stop_members=["a" * 32, "b" * 32])
            service.serve_forever.assert_called_once()

        bad = parser.parse_args([
            "--root", "/tmp/core", "serve", "--reminder-mailbox-config", "/tmp/insecure.json",
        ])
        with patch("reef.core.ReminderMailbox.from_config_file",
                   side_effect=ReminderMailboxError("invalid configuration")):
            with self.assertRaises(ReminderMailboxError):
                cli["run"](bad)


if __name__ == "__main__":
    unittest.main()
