"""Offline tests for durable reminder delivery and deadline scans."""

from contextlib import contextmanager
import json
import os
import smtplib
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.core import CoreService, ReminderMailboxError
from tests.core import test_multi_human_mailboxes as mail
from tests.core import test_multi_human_service as people
from tests.core import test_reminder_mailbox as fixtures
from tests.core.test_reminder_mailbox import _IMAP, _SMTP


class PersonalMailboxRecoveryTests(unittest.TestCase):
    setUp = people.MultiHumanServiceTests.setUp
    _new_core = people.MultiHumanServiceTests._new_core
    _add_human = people.MultiHumanServiceTests._add_human
    _configure_human_mailbox = people.MultiHumanServiceTests._configure_human_mailbox

    def test_owner_sees_ambiguous_delivery_separately_from_reply_scanning(self):
        from reef.core._impl.reminder_mailbox import ReminderDeliveryUncertain

        self.enterContext(patch.object(CoreService, "_reminder_loop", lambda service: None))
        core = self._new_core()
        core._mailboxes._smtp_factory = mail._FakeSMTP
        core._mailboxes._imap_factory = mail._FakeIMAP
        with CoreService(core) as service:
            alice = self._add_human(service, "Alice", 2001)
            bob = self._add_human(service, "Bob", 2002)
            self._configure_human_mailbox(service, alice, "alice@example.com")
            request = uuid4().hex
            service.request_as(alice, "birth_submit", request_id=request, intent="create_member", display_name="Oak")
            current = core.birth_request_status(request)["result"]["request"]
            self.assertTrue(current["reminder"]["mailbox_configured"])
            self.now_ns += fixtures.BIRTH_REMINDER_WAIT_NS
            with patch.object(core._mailboxes.sender_for(alice), "deliver_once", side_effect=ReminderDeliveryUncertain):
                service.poll_reminders()
            for human, count in ((alice, 1), (bob, 0)):
                reminders = service.request_as(human, "snapshot")["result"]["service"]["reminders"]
                self.assertEqual(reminders["delivery_uncertain_count"], count)

    def test_unreadable_personal_mailbox_cannot_expire_birth_or_termination(self):
        from reef.core._impl.mailbox_settings import MailboxSettings

        self.enterContext(patch.object(CoreService, "_reminder_loop", lambda service: None))
        core = self._new_core()
        core._mailboxes._smtp_factory = mail._FakeSMTP
        request = uuid4().hex
        with CoreService(core) as service:
            owner = self._add_human(service, "Alice", 2001)
            self._configure_human_mailbox(service, owner, "alice@example.com")
            _, member = people.MultiHumanServiceTests._birth_member(self, service, owner, "Fern")
            service.request_as(owner, "termination_stage_a", member_id=member,
                               operation_id=uuid4().hex, intent="terminate")
            service.request_as(owner, "birth_submit", request_id=request, intent="create_member",
                               display_name="Oak", initial_note="Keep me", reviewer_note="Private")
            self.now_ns += fixtures.BIRTH_REMINDER_WAIT_NS
            self.assertEqual(core.evaluate_birth_reminders()["result"]["sent_request_ids"], [request])
            self.assertEqual(core.evaluate_termination_reminders()["result"]["sent_member_ids"], [member])
        self.now_ns += fixtures.BIRTH_TIMEOUT_WAIT_NS + 1
        core = self._new_core()
        with patch.object(MailboxSettings, "_read", side_effect=OSError("Disk busy")):
            self.assertTrue(core._mailboxes.settings_for(owner).unavailable)
            self.assertEqual(core.evaluate_birth_reminders()["result"]["timed_out_request_ids"], [])
            self.assertEqual(core.evaluate_termination_reminders()["result"]["timed_out_member_ids"], [])
            row = core.birth_request_status(request)["result"]["request"]
            self.assertFalse(row["initial_note_discarded"])
            self.assertFalse(row["reviewer_note_discarded"])
            self.assertEqual(core.birth_request_status(request)["result"]["admission"]["reason"],
                             "reminder_scan_pending")
            self.assertEqual(core.decision_status(member)["result"]["termination"]["stage"], "stage_a")

    @contextmanager
    def during_fetch(self):
        entered, release = threading.Event(), threading.Event()

        class Inbox(mail._FakeIMAP):
            messages = {}

            def uid(self, command, *args):
                if command == "FETCH":
                    entered.set()
                    release.wait(15)
                return super().uid(command, *args)

        class Sender(mail._FakeSMTP):
            sent = []

        core = self._new_core()
        core._mailboxes._smtp_factory = Sender
        core._mailboxes._imap_factory = Inbox
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("Unexpected network")))
        self.enterContext(patch.object(CoreService, "_reminder_loop", lambda service: None))
        service = self.enterContext(CoreService(core))
        owner = self._add_human(service, "Alice", 2001)
        self._configure_human_mailbox(service, owner, "alice@example.com")
        request_id = uuid4().hex
        submitted = service.request_as(owner, "birth_submit", request_id=request_id, intent="create_member",
                                       display_name="Fern", initial_note="Hello", reviewer_note="Private")
        self.assertEqual(submitted["status"], "known", submitted)
        self.now_ns += fixtures.BIRTH_REMINDER_WAIT_NS
        core.evaluate_birth_reminders()
        self.assertEqual(len(Sender.sent), 1)
        host, _, _, _, message_id = Sender.sent[0]
        Inbox.messages[host] = {
            1: f"From: alice@example.com\r\nIn-Reply-To: {message_id}\r\n\r\n".encode("ascii")}
        service.poll_reminders()
        self.assertTrue(entered.wait(5))
        worker = service._human_reminder_workers[owner]
        try:
            yield service, owner, request_id
        finally:
            release.set()
            worker.join(5)
            self.assertFalse(worker.is_alive())
        self.assertEqual(len(Sender.sent), 1)

    def test_personal_imap_worker_blocks_only_its_own_configuration_change(self):
        with self.during_fetch() as (service, owner, _):
            rev = service.request_as(owner, "mailbox_status")["result"]["revision"]
            changed = service.request_as(owner, "mailbox_disable", expected_revision=rev)
            self.assertEqual((changed["status"], changed.get("reason")), ("rejected", "mailbox_busy"))
            self.assertEqual(service.request_as(owner, "mailbox_status")["result"]["revision"], rev)
            peer = self._add_human(service, "Bob", 2002)
            self._configure_human_mailbox(service, peer, "bob@example.com")
        disabled = service.request_as(owner, "mailbox_disable", expected_revision=rev)
        self.assertEqual(disabled["status"], "known", disabled)
        self.assertFalse(disabled["result"]["configured"])

    def test_suspension_during_fetch_preserves_reply_and_clock_until_owner_returns(self):
        with self.during_fetch() as (service, owner, request_id):
            result = service.request("human_suspend", human_id=owner, operation_id=uuid4().hex)
            self.assertEqual(result["status"], "known", result)
        core = service.core
        self.assertTrue(core.birth_request_status(request_id)["result"]["request"]["reminder"]["clock_active"])
        result = service.request("human_resume", human_id=owner, operation_id=uuid4().hex)
        self.assertEqual(result["status"], "known", result)
        mailbox = core._mailboxes.sender_for(owner)
        self.assertEqual(mailbox.poll_replies(core)["birth_clock_stopped_count"], 1)
        self.assertFalse(core.birth_request_status(request_id)["result"]["request"]["reminder"]["clock_active"])
        self.assertEqual(mailbox.poll_replies(core)["birth_clock_stopped_count"], 0)


class DeliveryRecoveryTests(unittest.TestCase):
    setUp = fixtures.ReminderMailboxDeliveryTests.setUp
    config = fixtures.ReminderMailboxDeliveryTests.config
    mailbox = fixtures.ReminderMailboxDeliveryTests.mailbox

    def test_4096_consumed_records_are_reclaimed_and_new_delivery_reopens(self):
        mailbox = self.mailbox()
        path = self.root / "decisions" / "reminder_mailbox_state.json"
        history = [
            {"kind": "birth", "target_id": f"{i:032x}", "token": f"{i:024x}",
             "message_id": f"<reef-reminder-{i:024x}@reef.local>", "issued_at_ns": 100,
             "active": False, "consumed": True}
            for i in range(4096)
        ]
        path.write_text(json.dumps({"version": 1, "imap": None, "correlations": history},
                                   separators=(",", ":")), encoding="ascii")
        path.chmod(0o600)
        sent = mailbox({"template_id": "reef-birth-reminder-v1", "request_id": "e" * 32,
                        "state": "queued", "ready_since_ns": 100, "sent_at_ns": 200})
        self.assertEqual(sent["state"], "sent")
        self.mailbox()
        self.assertEqual(len(json.loads(path.read_bytes())["correlations"]), 1)
        self.assertEqual(len(_SMTP.instances), 1)

    def test_size_limit_is_checked_before_smtp_even_below_the_count_limit(self):
        mailbox = self.mailbox()
        path = self.root / "decisions" / "reminder_mailbox_state.json"
        records = [{"kind": "birth", "target_id": f"{i:032x}", "token": f"{i:024x}",
                    "message_id": f"<{i:024x}@reef.local>", "issued_at_ns": 100,
                    "active": True, "consumed": False} for i in range(3500)]
        state = {"version": 1, "imap": None, "correlations": records}
        space = 1048576 - len(json.dumps(state, separators=(",", ":"))) - 20
        for record in records:
            padding = min(200, space)
            record["message_id"] = "<" + "a" * padding + record["message_id"][1:]
            space -= padding
        path.write_text(json.dumps(state, separators=(",", ":")), encoding="ascii")
        path.chmod(0o600)
        self.mailbox()
        with self.assertRaises(ReminderMailboxError):
            mailbox({"template_id": "reef-birth-reminder-v1", "request_id": "f" * 32,
                     "state": "queued", "ready_since_ns": 100, "sent_at_ns": 200})
        self.assertEqual(_SMTP.instances, [])
        self.assertEqual(json.loads(path.read_bytes()), state)

    def test_full_active_state_refuses_new_delivery_before_smtp(self):
        mailbox = self.mailbox()
        path = self.root / "decisions" / "reminder_mailbox_state.json"
        path.parent.mkdir(mode=0o700, exist_ok=True)
        records = [
            {"kind": "birth", "target_id": f"{i:032x}", "token": f"{i:024x}",
             "message_id": f"<reef-reminder-{i:024x}@reef.local>", "issued_at_ns": 100,
             "active": True, "consumed": False}
            for i in range(4096)
        ]
        path.write_text(json.dumps({"version": 1, "imap": None, "correlations": records},
                                   separators=(",", ":")), encoding="ascii")
        path.chmod(0o600)
        with self.assertRaises(ReminderMailboxError):
            mailbox({"template_id": "reef-birth-reminder-v1", "request_id": "f" * 32,
                     "state": "queued", "ready_since_ns": 100, "sent_at_ns": 200})
        self.assertEqual(_SMTP.instances, [])
        self.assertEqual(json.loads(path.read_bytes())["correlations"], records)
        self.mailbox()

        # Only demonstrably dead records can make room for another target.
        records[7].update(consumed=True, active=False)
        path.write_text(json.dumps({"version": 1, "imap": None, "correlations": records},
                                   separators=(",", ":")), encoding="ascii")
        mailbox({"template_id": "reef-birth-reminder-v1", "request_id": "f" * 32,
                 "state": "queued", "ready_since_ns": 100, "sent_at_ns": 200})
        self.mailbox()
        saved = json.loads(path.read_bytes())["correlations"]
        self.assertEqual(len(saved), 4096)
        self.assertEqual(saved[:-1], records[:7] + records[8:])
        self.assertEqual(saved[-1]["target_id"], "f" * 32)

    def test_write_failure_before_and_after_smtp_acceptance(self):
        mailbox = self.mailbox()
        payload = {"template_id": "reef-birth-reminder-v1", "request_id": "a" * 32,
                   "state": "queued", "ready_since_ns": 100, "sent_at_ns": 200}
        with patch("os.replace", side_effect=OSError("disk full")), self.assertRaises(ReminderMailboxError):
            mailbox(payload)
        self.assertFalse(_SMTP.instances)
        replace = os.replace

        def fail_after_acceptance(src, dst):
            if any(s.messages for s in _SMTP.instances):
                raise OSError("disk full")
            replace(src, dst)

        with patch("os.replace", side_effect=fail_after_acceptance), self.assertRaises(ReminderMailboxError):
            mailbox(payload)
        self.assertEqual(len(_SMTP.instances[0].messages), 1)
        for sender in (mailbox, self.mailbox()):
            with self.assertRaises(ReminderMailboxError):
                sender(dict(payload, sent_at_ns=300))
        self.assertEqual(len(_SMTP.instances), 1)

    def test_ambiguous_submission_survives_disconnect_and_reopen(self):
        payload = {"template_id": "reef-birth-reminder-v1", "state": "queued",
                   "ready_since_ns": 100, "sent_at_ns": 200}
        for number, failure in enumerate((OSError("lost acknowledgement"),
                                          smtplib.SMTPDataError(-1, b"malformed acknowledgement"),
                                          smtplib.SMTPServerDisconnected("lost connection"))):
            with self.subTest(failure=type(failure).__name__):
                request = dict(payload, request_id=f"{number:032x}")
                _SMTP.failure = failure
                with (patch.object(_SMTP, "__exit__", side_effect=OSError("QUIT failed")),
                      self.assertRaises(ReminderMailboxError)):
                    self.mailbox().deliver_once(request)
                _SMTP.failure = None
                with self.assertRaises(ReminderMailboxError):
                    self.mailbox().deliver_once(dict(request, sent_at_ns=300))
                self.assertEqual(len(_SMTP.instances), number + 1)

    def test_definitive_data_refusal_releases_only_the_unaccepted_reservation(self):
        payload = {"template_id": "reef-birth-reminder-v1", "request_id": "d" * 32,
                   "state": "queued", "ready_since_ns": 100, "sent_at_ns": 200}
        _SMTP.failure = smtplib.SMTPDataError(550, b"rejected")
        with self.assertRaises(ReminderMailboxError):
            self.mailbox().deliver_once(payload)
        _SMTP.failure = None
        with patch.object(_SMTP, "__exit__", side_effect=OSError("QUIT failed")):
            self.assertEqual(self.mailbox().deliver_once(payload)["state"], "sent")
        with self.assertRaises(ReminderMailboxError):
            self.mailbox().deliver_once(payload)
        self.assertEqual([len(client.messages) for client in _SMTP.instances], [0, 1])


_HUMAN = {"kind": "human"}
_OTHER = b"From: ordinary@example.invalid\r\n\r\n"


class DeadlineScanTests(unittest.TestCase):
    mailbox = fixtures.ReminderMailboxCoreServiceTests.mailbox
    core = fixtures.ReminderMailboxCoreServiceTests.core

    def setUp(self):
        fixtures.ReminderMailboxCoreServiceTests.setUp(self)
        self.path = self.root / "decisions" / "reminder_mailbox_state.json"
        self.arrivals = {}
        self.fail_uid = None
        self.enterContext(patch.object(CoreService, "_reminder_loop", lambda self: None))
        self.enterContext(patch.object(_IMAP, "uid", lambda client, *args: self.uid(client, *args)))
        _IMAP.uidvalidity = 7

    def uid(self, client, command, *args):
        if command == "SEARCH":
            self.assertEqual(args[0], "UID")
            if args[1] == "*":
                uids = [max(_IMAP.messages)] if _IMAP.messages else []
            else:
                first, last = map(int, args[1].split(":"))
                uids = sorted(_IMAP.messages)
                if len(args) == 3:
                    left, right = map(int, args[2].split(":"))
                    self.assertTrue(0 <= right - left < 256)
                    uids = uids[left - 1:right]
                else:
                    self.assertTrue(0 <= last - first < 256)
                uids = [i for i in uids if first <= i <= last]
            return "OK", [" ".join(map(str, uids)).encode("ascii")]
        self.assertEqual(command, "FETCH")
        self.assertIn("BODY.PEEK[HEADER.FIELDS", args[1])
        client.fetches.append(args)
        uid = int(args[0])
        if uid == self.fail_uid:
            raise OSError("private transport error")
        arrival = self.arrivals.get(uid, self.now)
        date = time.strftime("%d-%b-%Y %H:%M:%S +0000", time.gmtime(arrival // 10**9))
        meta = f'{uid} (INTERNALDATE "{date}" BODY[HEADER]'.encode("ascii")
        return "OK", [(meta, _IMAP.messages[uid]), b")"]

    def start(self, kind="birth"):
        core = self.core(self.mailbox())
        target = "d" * 32
        core.submit_birth_request({"request_id": target, "intent": "create_member"}, actor=_HUMAN)
        if kind == "termination":
            target = core.approve_birth_request(target, "a" * 32, actor=_HUMAN)["result"]["member_id"]
            core.execute_decision("termination_stage_a", "b" * 32, actor=_HUMAN,
                                  member_id=target, intent="terminate")
        self.now += fixtures.BIRTH_REMINDER_WAIT_NS
        result = self.poll()
        self.assertEqual(result["status"][kind + "_sent_count"], 1)
        self.now += fixtures.BIRTH_TIMEOUT_WAIT_NS
        return target, self.reply()

    @staticmethod
    def reply():
        reference = _SMTP.instances[-1].messages[-1]["Message-ID"].encode("ascii")
        return (b"From: named-human@example.invalid\r\nSubject: approve commit stage_b\r\n"
                b"Date: Wed, 01 Jan 2020 00:00:00 +0000\r\nReferences: " + reference + b"\r\n\r\n")

    def poll(self):
        # Every page starts a new adapter and service against the same profile.
        mailbox = self.mailbox()
        self.current = self.core(mailbox)
        with CoreService(self.current, reminder_reply_poller=mailbox) as service:
            result = service.poll_reminders()
            self.assertEqual(result["status"], "known", result)
            self.assertNotIn("example.invalid", json.dumps(result))
            self.assertNotIn("private transport error", json.dumps(result))
            return result["result"]

    def check_position(self, kind, position):
        target, reply = self.start(kind)
        _IMAP.messages = dict.fromkeys(range(1, position), _OTHER)
        _IMAP.messages[position] = reply
        for first in range(1, position + 1, 256):
            status = self.poll()["status"]
            self.assertEqual(status[kind + "_timed_out_count"], 0)
            self.assertEqual(len(_IMAP.instances[-1].fetches), min(256, position - first + 1))
            finished = first + 255 >= position
            self.assertEqual(status["reply_poll_state"], "polled" if finished else "incomplete")
            self.assertEqual(status["reply_scan_complete"], finished)
            self.assertEqual(status[kind + "_clock_stopped_count"], int(finished))
            self.now += 60 * 10**9
        self.assertEqual(self.poll()["status"]["reply_poll_state"], "no_active_clocks")
        if kind == "birth":
            current = self.current.birth_request_status(target)["result"]["request"]
            self.assertEqual(current["state"], "queued")
            self.assertIsNone(current["member_id"])
        else:
            current = self.current.decision_status(target)["result"]["termination"]
            self.assertEqual(current["stage"], "stage_a")
            self.assertIsNone(current["record"])
        self.assertEqual(current["reminder"]["clock_stop_channel"], "email_reply")
        self.assertFalse(current["reminder"]["clock_active"])

    def test_birth_deadline_reply_256(self):
        self.check_position("birth", 256)

    def test_birth_deadline_reply_257(self):
        self.check_position("birth", 257)

    def test_birth_deadline_reply_513(self):
        self.check_position("birth", 513)

    def test_sparse_uids_and_expunged_cursor_do_not_require_empty_polls(self):
        _, reply = self.start()
        _IMAP.messages = dict.fromkeys(range(1, 257), _OTHER)
        _IMAP.messages[2**32 - 1] = reply
        self.assertEqual(self.poll()["status"]["reply_poll_state"], "incomplete")
        del _IMAP.messages[256]
        self.assertEqual(self.poll()["status"]["birth_clock_stopped_count"], 1)
        self.assertEqual(len(_IMAP.instances[-1].fetches), 1)

    def test_termination_deadline_reply_256(self):
        self.check_position("termination", 256)

    def test_termination_deadline_reply_257(self):
        self.check_position("termination", 257)

    def test_termination_deadline_reply_513(self):
        self.check_position("termination", 513)

    def test_continued_arrivals_cannot_extend_an_unanswered_deadline(self):
        target, reply = self.start()
        _IMAP.messages = dict.fromkeys(range(1, 514), _OTHER)
        _IMAP.messages[257] = reply.replace(b"named-human", b"somebody")
        _IMAP.messages[513] = reply.replace(b"reef-reminder-", b"unissued-")
        for page in range(3):
            result = self.poll()
            finished = page == 2
            self.assertEqual(result["status"]["no_reply_count"], int(finished))
            self.assertEqual(result["birth"]["timed_out_request_ids"], [target] if finished else [])
            self.now += 60 * 10**9
            _IMAP.messages.update(dict.fromkeys(range(514 + 500 * page, 1014 + 500 * page), reply))
        self.assertEqual([len(imap.fetches) for imap in _IMAP.instances], [256, 256, 1])
        self.assertEqual(self.poll()["birth"]["timed_out_request_ids"], [])
        request = self.current.birth_request_status(target)["result"]["request"]
        self.assertEqual(request["terminal_reason"], "timeout")

    def test_empty_mailbox_times_out_stage_a_once(self):
        target, _ = self.start("termination")
        result = self.poll()
        self.assertEqual(result["status"]["no_reply_count"], 1)
        self.assertEqual(result["termination"]["timed_out_member_ids"], [target])
        self.assertEqual(self.poll()["termination"]["timed_out_member_ids"], [])
        status = self.current.decision_status(target)["result"]
        self.assertEqual(status["termination"]["withdrawal_reason"], "timeout")
        self.assertEqual(status["suspension"]["kind"], "b55_indefinite")

    def test_unavailable_then_late_poll_uses_server_arrival_not_date_header(self):
        target, reply = self.start()
        _IMAP.messages = {1: reply}
        self.arrivals[1] = self.now
        _IMAP.failure = OSError("private transport error")
        result = self.poll()
        self.assertEqual(result["status"]["reply_poll_state"], "unavailable")
        self.assertFalse(result["status"]["reply_scan_complete"])
        self.assertEqual(result["birth"]["timed_out_request_ids"], [])
        _IMAP.failure = None
        self.now += 60 * 10**9
        self.assertEqual(self.poll()["status"]["birth_clock_stopped_count"], 1)
        self.assertEqual(self.current.birth_request_status(target)["result"]["request"]["state"], "queued")

    def test_late_reply_with_old_date_cannot_stop_clock(self):
        target, reply = self.start()
        self.now += 60 * 10**9
        _IMAP.messages = {1: reply}
        self.assertEqual(self.poll()["birth"]["timed_out_request_ids"], [target])

    def test_uidvalidity_change_rescans_with_delivery_time(self):
        _, reply = self.start("termination")
        _IMAP.messages = dict.fromkeys(range(1, 514), _OTHER)
        _IMAP.messages[513] = reply
        self.assertEqual(self.poll()["status"]["reply_poll_state"], "incomplete")
        _IMAP.uidvalidity += 1
        _IMAP.messages = {1: reply}
        self.arrivals[1] = self.now
        self.now += 60 * 10**9
        self.assertEqual(self.poll()["status"]["termination_clock_stopped_count"], 1)
        self.assertEqual(self.poll()["status"]["termination_clock_stopped_count"], 0)

    def test_interrupted_page_retries_without_moving_the_cutoff(self):
        _, reply = self.start()
        _IMAP.messages = dict.fromkeys(range(1, 258), _OTHER)
        _IMAP.messages[257] = reply
        self.fail_uid = 100
        self.assertEqual(self.poll()["status"]["reply_poll_state"], "unavailable")
        self.fail_uid = None
        self.now += 60 * 10**9
        _IMAP.messages.update(dict.fromkeys(range(258, 800), _OTHER))
        self.assertEqual(self.poll()["status"]["reply_poll_state"], "incomplete")
        self.assertEqual(self.poll()["status"]["birth_clock_stopped_count"], 1)
        self.assertEqual(len(_IMAP.instances[-1].fetches), 1)

    def test_missing_checkpoint_cannot_turn_an_unfinished_scan_into_silence(self):
        target, reply = self.start()
        _IMAP.messages = dict.fromkeys(range(1, 257), _OTHER)
        _IMAP.messages[257] = reply
        self.assertEqual(self.poll()["status"]["reply_poll_state"], "incomplete")
        checkpoint = self.path.rename(self.path.with_suffix(".saved"))
        self.now += 60 * 10**9
        self.assertEqual(self.poll()["birth"]["timed_out_request_ids"], [])
        request = self.current.birth_request_status(target)["result"]
        self.assertEqual(request["admission"]["reason"], "reminder_scan_pending")
        self.assertTrue(request["request"]["reminder"]["clock_active"])
        checkpoint.rename(self.path)
        self.assertEqual(self.poll()["status"]["birth_clock_stopped_count"], 1)
        self.assertEqual(len(_SMTP.instances), 1)

    def test_failed_page_checkpoint_cannot_authorize_timeout(self):
        target, _ = self.start()
        _IMAP.messages = {1: _OTHER}
        replace = os.replace

        def fail_checkpoint(src, dst):
            if dst == self.path and _IMAP.instances[-1].fetches:
                raise OSError("private transport error")
            replace(src, dst)

        with patch("os.replace", side_effect=fail_checkpoint):
            result = self.poll()
        self.assertEqual(result["status"]["reply_poll_state"], "unavailable")
        self.assertEqual(result["birth"]["timed_out_request_ids"], [])
        self.assertEqual(self.poll()["birth"]["timed_out_request_ids"], [target])
        self.assertEqual([len(i.fetches) for i in _IMAP.instances], [1, 1])

    def test_ambiguous_delivery_preserves_reply_evidence_without_starting_a_clock(self):
        core = self.core(self.mailbox())
        target = "e" * 32
        core.submit_birth_request({"request_id": target, "intent": "create_member"}, actor=_HUMAN)
        self.now += fixtures.BIRTH_REMINDER_WAIT_NS
        replace = os.replace

        def fail_confirmation(src, dst):
            if dst == self.path and any(s.messages for s in _SMTP.instances):
                raise OSError("disk full")
            replace(src, dst)

        with patch("os.replace", side_effect=fail_confirmation):
            result = self.poll()
        self.assertEqual(result["birth"]["sent_request_ids"], [])
        self.assertEqual(result["status"]["delivery_uncertain_count"], 1)
        self.assertEqual(len(_SMTP.instances), 1)
        _IMAP.messages = {1: self.reply().replace(b"named-human", b"somebody")}
        self.now += fixtures.BIRTH_TIMEOUT_WAIT_NS
        self.assertEqual(self.poll()["status"]["unconfirmed_reply_count"], 0)
        _IMAP.messages[2] = self.reply()
        for _ in range(2):
            result = self.poll()
            self.assertEqual(result["status"]["unconfirmed_reply_count"], 1)
            self.assertEqual(result["status"]["birth_clock_stopped_count"], 0)
            self.assertEqual(result["birth"]["sent_request_ids"], [])
            self.assertEqual(len(_SMTP.instances), 1)
            request = self.current.birth_request_status(target)["result"]["request"]
            self.assertEqual(request["state"], "queued")
            self.assertFalse(request["reminder"]["clock_active"])
        self.assertNotIn("example.invalid", self.path.read_text(encoding="ascii"))

    def test_unclassified_send_failure_cannot_restart_the_same_episode(self):
        core = self.core(self.mailbox())
        target = "6" * 32
        core.submit_birth_request({"request_id": target, "intent": "create_member"}, actor=_HUMAN)
        self.now += fixtures.BIRTH_REMINDER_WAIT_NS
        _SMTP.failure = RuntimeError("private transport error")
        for _ in range(3):
            result = self.poll()
            self.assertEqual(result["status"]["delivery_uncertain_count"], 1)
            self.assertFalse(result["birth"]["sent_request_ids"])
            self.assertEqual(len(_SMTP.instances), 1)
            _SMTP.failure = None
            self.now += fixtures.BIRTH_TIMEOUT_WAIT_NS
        request = self.current.birth_request_status(target)["result"]["request"]
        self.assertEqual(request["state"], "queued")
        self.assertFalse(request["reminder"]["clock_active"])

    def test_competing_approval_cannot_bypass_or_destroy_an_unfinished_scan(self):
        target, reply = self.start()
        _IMAP.messages = dict.fromkeys(range(1, 257), _OTHER)
        _IMAP.messages[257] = reply
        self.assertEqual(self.poll()["status"]["reply_poll_state"], "incomplete")
        self.now += 60 * 10**9
        admission = self.current.birth_request_status(target)["result"]["admission"]
        self.assertEqual(admission["reason"], "reminder_scan_pending")
        self.assertFalse(admission["priority"])
        blocked = self.current.approve_birth_request(target, "a" * 32, actor=_HUMAN)
        self.assertEqual(blocked["reason"], "reminder_scan_pending")
        self.assertEqual(self.poll()["status"]["birth_clock_stopped_count"], 1)

    def test_competing_stage_b_cannot_bypass_or_destroy_an_unfinished_scan(self):
        target, reply = self.start("termination")
        _IMAP.messages = dict.fromkeys(range(1, 257), _OTHER)
        _IMAP.messages[257] = reply
        self.assertEqual(self.poll()["status"]["reply_poll_state"], "incomplete")
        self.now += 60 * 10**9
        blocked = self.current.execute_decision("termination_stage_b", "c" * 32, actor=_HUMAN,
            member_id=target, stage_a_id="b" * 32, intent="terminate")
        self.assertEqual(blocked["reason"], "reminder_scan_pending")
        self.assertEqual(self.poll()["status"]["termination_clock_stopped_count"], 1)

    def test_search_straddling_deadline_cannot_freeze_an_early_cutoff(self):
        _, reply = self.start()
        deadline = self.now
        self.now -= 10**9
        _IMAP.messages = {1: _OTHER}
        original = self.uid

        def cross_deadline(client, command, *args):
            response = original(client, command, *args)
            if command == "SEARCH" and args[1] == "*" and self.now < deadline:
                _IMAP.messages[2] = reply
                self.arrivals[2] = deadline
                self.now = deadline + 10**9
            return response

        with patch.object(self, "uid", side_effect=cross_deadline):
            first = self.poll()["status"]
        self.assertEqual(first["birth_timed_out_count"], 0)
        if not first["birth_clock_stopped_count"]:
            self.assertEqual(self.poll()["status"]["birth_clock_stopped_count"], 1)

    @unittest.skipUnless(os.name == "posix", "Directory sync requires POSIX")
    def test_directory_sync_failure_does_not_authorize_withdrawal(self):
        import stat
        target, _ = self.start()
        _IMAP.messages = {1: _OTHER}
        fsync = os.fsync

        def fail_after_page(fd):
            if (_IMAP.instances and _IMAP.instances[-1].fetches
                    and stat.S_ISDIR(os.fstat(fd).st_mode)):
                raise OSError("disk full")
            fsync(fd)

        with patch("os.fsync", side_effect=fail_after_page):
            result = self.poll()
        self.assertEqual(result["status"]["reply_poll_state"], "unavailable")
        self.assertEqual(result["birth"]["timed_out_request_ids"], [])
        self.assertEqual(self.poll()["birth"]["timed_out_request_ids"], [target])

    def test_lost_lifecycle_write_keeps_accepted_delivery_and_reply_for_review(self):
        import sqlite3
        from contextlib import closing
        target = "5" * 32
        core = self.core(self.mailbox())
        core.submit_birth_request({"request_id": target, "intent": "create_member"}, actor=_HUMAN)
        self.now += fixtures.BIRTH_REMINDER_WAIT_NS
        with closing(sqlite3.connect(self.root / "decisions" / "lifecycle.sqlite3")) as db:
            db.execute("""CREATE TRIGGER fail_after_delivery BEFORE UPDATE OF reminder_sent_at_ns
                          ON birth_requests BEGIN SELECT RAISE(ABORT, 'fixture interruption'); END""")
            with self.assertRaises(sqlite3.IntegrityError):
                core.evaluate_birth_reminders()
            db.execute("DROP TRIGGER fail_after_delivery")
        self.now += 10**9
        _IMAP.messages = {1: self.reply()}
        result = self.poll()
        self.assertEqual(result["status"]["delivery_uncertain_count"], 1)
        self.assertEqual(result["status"]["unconfirmed_reply_count"], 1)
        self.assertEqual(result["birth"]["sent_request_ids"], [])
        self.assertEqual(len(_SMTP.instances), 1)
        request = self.current.birth_request_status(target)["result"]["request"]
        self.assertFalse(request["reminder"]["clock_active"])

    def test_external_sender_and_reply_scan_override_saved_administrator_settings(self):
        with CoreService(self.core()) as service:
            settings = fixtures.ReminderMailboxCoreServiceTests.managed_config()
            settings["imap"]["host"] = "other.example.invalid"
            self.assertEqual(service.request("mailbox_configure", expected_revision=None,
                                             configuration=settings)["status"], "known")
        with patch("smtplib.SMTP", _SMTP), patch("smtplib.SMTP_SSL", _SMTP), \
                patch("imaplib.IMAP4_SSL", _IMAP):
            target, _ = self.start()
            self.assertFalse(_SMTP.instances[-1].started_tls)
            self.assertEqual(self.poll()["birth"]["timed_out_request_ids"], [target])
