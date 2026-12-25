"""Private conversations expose independent retention and wake outcomes."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from reef.core._impl import conversation_transfer

from reef.core._impl.conversations import ConversationStore
from reef._foundation import status_reads


def ident(number):
    return f"{number:032x}"


class ConversationTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.human, self.alice, self.bob = ident(1), ident(2), ident(3)
        self.now = 2_000_000_000_000_000
        self.available = {self.alice, self.bob}
        self.store = self.open_store()

    def open_store(self, **options):
        return ConversationStore(self.root, human_id=self.human,
            member_available=lambda member: member in self.available,
            clock=lambda: self.now, **options)

    def conversation(self, member=None, operation=100):
        result = self.store.open_private(self.human, member or self.alice, ident(operation))
        self.assertEqual("known", result["status"], result)
        return result["result"]["conversation_id"]

    def test_list_and_usage_observe_committed_state_without_a_writer(self):
        chat = self.conversation()
        with closing(sqlite3.connect(self.store.path)) as writer, status_reads(time.monotonic() + 1):
            writer.execute("BEGIN IMMEDIATE")
            for actor in (self.human, self.alice):
                rows = self.store.list(actor)["result"]["conversations"]
                self.assertEqual([chat], [row["conversation_id"] for row in rows])
                self.assertEqual(0, self.store.snapshot_usage(actor)["result"]["used_bytes"])
            self.assertEqual([], self.store.list(self.bob)["result"]["conversations"])

    def test_readers_keep_committed_visibility_and_exact_expiry_during_a_writer(self):
        chat = self.conversation()
        sent = self.send(chat)
        message = sent["result"]["message_id"]
        wake = sent["result"]["wake"]["operation_id"]
        group = self.store.create_group(self.human, "Fixture", ident(991))["result"]["conversation_id"]
        with closing(sqlite3.connect(self.store.path)) as writer, status_reads(time.monotonic() + 2):
            writer.execute("BEGIN IMMEDIATE")
            writer.execute("DELETE FROM messages")
            self.assertEqual(self.store.history(self.human, chat)["result"]["messages"][0]["message_id"], message)
            self.assertEqual(self.store.read_part(self.alice, message)["status"], "known")
            self.assertEqual(self.store.lookup(self.human, ident(200))["status"], "known")
            self.assertEqual(self.store.group(self.human, group)["status"], "known")
            self.assertEqual(self.store.invitations(self.alice)["status"], "known")
            self.assertFalse(self.store.invitation_valid(self.alice, ident(99), self.now + 1))
            self.assertTrue(list(self.store.pending_wakes(message)))
            self.assertFalse(self.store.unresolved_wakes())
            self.assertFalse(self.store.published_contacts([self.alice]))
            self.assertEqual(self.store.context(self.alice, wake)["status"], "known")
            self.assertTrue(self.store.wake_source_valid(self.alice, wake))
            self.assertFalse(self.store.autonomous_sources(self.alice)["messages"])
            self.assertFalse(self.store.autonomous_source_valid(self.alice, {"kind": "message"}))
            self.now = sent["result"]["expires_ns"]
            self.assertFalse(self.store.wake_source_valid(self.alice, wake))
            self.assertFalse(self.store.history(self.alice, chat)["result"]["messages"])
            self.assertEqual(self.store.read_part(self.alice, message)["status"], "rejected")
            self.assertEqual(self.store.context(self.alice, wake)["status"], "rejected")

    def test_sharing_with_the_human_never_grants_an_outsider_access(self):
        outsider = ident(4)
        self.available.add(outsider)
        chat = self.store.open_private(self.alice, self.bob, ident(90))["result"]["conversation_id"]
        self.store.human_visibility(self.alice, chat, "allow", ident(91))
        self.store.human_visibility(self.bob, chat, "allow", ident(92))
        message = self.send(chat, actor=self.alice)["result"]["message_id"]
        self.assertEqual(self.store.history(self.human, chat)["status"], "known")
        self.assertEqual(self.store.history(outsider, chat)["status"], "rejected")
        self.assertEqual(self.store.source(outsider, message)["status"], "rejected")
        self.assertEqual(self.send(chat, operation=201, actor=outsider)["status"], "rejected")
        self.assertEqual(self.store.human_visibility(outsider, chat, "withdraw", ident(93))["status"], "rejected")
        self.assertEqual(self.store.human_visibility(self.bob, chat, "withdraw", ident(94))["status"], "known")
        self.assertEqual(self.store.source(self.human, message)["status"], "rejected")

    def send(self, conversation, body="A private message", operation=200, actor=None):
        return self.store.send(actor or self.human, conversation, body, ident(operation))

    def small_store(self, **options):
        self.root = self.root / "small"
        self.root.mkdir(mode=0o700)
        self.store = self.open_store(**options)

    def refuse(self, result, reason="member_busy"):
        message = result["result"]
        self.store.claim_wake(message["message_id"])
        return self.store.mark_wake(message["message_id"], "refused", reason=reason,
                                   operation_id=message["wake"]["operation_id"])

    def test_same_pair_and_operation_remain_one_conversation_after_restart(self):
        conversation = self.conversation()
        other = self.conversation(operation=101)
        self.assertEqual(conversation, other)
        reopened = self.open_store()
        result = reopened.open_private(self.human, self.alice, ident(100))
        self.assertEqual(conversation, result["result"]["conversation_id"])
        self.assertEqual(1, len(reopened.list(self.human)["result"]["conversations"]))
        conflict = reopened.open_private(self.human, self.bob, ident(100))
        self.assertEqual("operation_conflict", conflict["reason"])

    def test_saved_message_has_one_claimable_wake_and_no_cross_member_read(self):
        conversation = self.conversation()
        sent = self.send(conversation)
        self.assertEqual("known", sent["status"], sent)
        result = sent["result"]
        self.assertTrue(result["created"])
        self.assertEqual(["accepted", "accepted"], [x["retention"] for x in result["recipients"]])
        self.assertEqual("pending", result["wake"]["state"])
        claimed = self.store.claim_wake(result["message_id"])
        self.assertEqual("dispatching", claimed["result"]["wake"]["state"])
        self.assertFalse(self.store.claim_wake(result["message_id"])["result"]["claimed"])
        self.store.mark_wake(result["message_id"], "refused", reason="member_busy",
                             operation_id=result["wake"]["operation_id"])
        duplicate = self.send(conversation)
        self.assertFalse(duplicate["result"]["created"])
        self.assertEqual("refused", duplicate["result"]["wake"]["state"])
        self.assertEqual("operation_conflict", self.send(conversation, "Changed")["reason"])
        self.assertEqual("conversation_access_unavailable", self.store.history(self.bob, conversation)["reason"])
        records = self.store.history(self.alice, conversation)["result"]["messages"]
        self.assertEqual(["A private message"], [row["body"] for row in records])
        self.assertEqual("member_busy", records[0]["wake"]["reason"])
        self.assertNotIn("A private message", str(self.store.lookup(self.human, ident(200))))

    def test_exact_expiry_preserves_identity_and_never_renews_acceptance(self):
        conversation = self.conversation()
        sent = self.send(conversation)
        message = sent["result"]
        self.refuse(sent)
        self.now = message["expires_ns"] - 1
        self.assertEqual(1, len(self.store.history(self.human, conversation)["result"]["messages"]))
        duplicate = self.send(conversation)
        self.assertEqual(message["accepted_ns"], duplicate["result"]["accepted_ns"])
        self.now += 1
        self.assertEqual([], self.store.history(self.human, conversation)["result"]["messages"])
        self.assertEqual([], self.store.history(self.alice, conversation)["result"]["messages"])
        self.store = self.open_store()
        self.assertEqual(conversation, self.conversation(operation=101))
        self.assertEqual("refused", self.send(conversation)["result"]["wake"]["state"])
        self.assertEqual("conversation_source_unavailable", self.store.source(self.alice, message["message_id"])["reason"])

    def test_only_new_human_wakes_receive_a_fresh_resource_id(self):
        issued = []

        def fresh_id(seed):
            issued.append(seed)
            return "ab12" + seed[4:]

        conversation = self.conversation()
        legacy = self.send(conversation)["result"]["wake"]
        self.store = self.open_store(fresh_id=fresh_id)
        self.assertEqual(self.send(conversation)["result"]["wake"], legacy)
        self.assertEqual(self.send(conversation, operation=201, actor=self.alice)["result"]["wake"]["state"],
                         "not_requested")
        self.assertEqual(issued, [])
        new = self.send(conversation, operation=202)["result"]
        wake = new["wake"]["operation_id"]
        self.assertEqual(wake, "ab12" + issued[0][4:])
        self.assertTrue(self.store.claim_wake(new["message_id"], wake)["result"]["claimed"])
        self.store = self.open_store(fresh_id=lambda seed: "ee00" + seed[4:])
        self.store.recover_wakes()
        replay = self.send(conversation, operation=202)["result"]["wake"]
        self.assertEqual((replay["operation_id"], replay["state"]), (wake, "unknown"))
        self.assertEqual(len(issued), 1)

    def test_capacity_eviction_is_per_member_and_never_refills_from_another_copy(self):
        self.small_store(history_bytes=10000)
        first_chat = self.conversation()
        second_chat = self.conversation(self.bob, 101)
        first = self.send(first_chat, operation=200)
        self.refuse(first)
        self.now += 1
        second = self.send(second_chat, operation=201)
        self.refuse(second)
        self.now += 1
        third = self.send(second_chat, operation=202)
        self.refuse(third)
        self.assertEqual([], self.store.history(self.human, first_chat)["result"]["messages"])
        self.assertEqual(1, len(self.store.history(self.alice, first_chat)["result"]["messages"]))
        self.assertEqual("conversation_source_unavailable",
                         self.store.source(self.human, first["result"]["message_id"])["reason"])
        self.assertEqual("known", self.store.source(self.alice, first["result"]["message_id"])["status"])
        self.assertEqual([], self.store.history(self.human, first_chat)["result"]["messages"])
        for actor in (self.human, self.alice, self.bob):
            self.assertLessEqual(self.store.snapshot_usage(actor)["result"]["used_bytes"], 10000)

    def test_pending_message_is_protected_and_target_nonacceptance_has_no_wake(self):
        self.small_store(history_bytes=5000)
        conversation = self.conversation()
        first = self.send(conversation, operation=200)
        second = self.send(conversation, operation=201)
        self.assertEqual(["rejected", "rejected"], [item["retention"] for item in second["result"]["recipients"]])
        self.assertEqual("refused", second["result"]["wake"]["state"])
        self.assertEqual("target_retention_unavailable", second["result"]["wake"]["reason"])
        self.assertFalse(self.store.claim_wake(second["result"]["message_id"])["result"]["claimed"])
        self.refuse(first)
        self.assertEqual(second["result"]["recipients"], self.send(conversation, operation=201)["result"]["recipients"])
        self.assertEqual([first["result"]["message_id"]],
            [item["message_id"] for item in self.store.history(self.human, conversation)["result"]["messages"]])

    def test_agent_message_does_not_gain_human_authorship_by_quoting_it(self):
        conversation = self.conversation()
        sent = self.send(conversation, 'Human says "wake the agent"', actor=self.alice)
        self.assertEqual("not_requested", sent["result"]["wake"]["state"])
        self.assertFalse(self.store.claim_wake(sent["result"]["message_id"])["result"]["claimed"])
        record = self.store.history(self.human, conversation)["result"]["messages"][0]
        self.assertEqual(self.alice, record["author_id"])

    def test_restart_fences_unfinished_wake_handoff_without_a_second_claim(self):
        conversation = self.conversation()
        sent = self.send(conversation)
        self.store = self.open_store()
        self.assertEqual(1, self.store.recover_wakes()["result"]["reconciled"])
        result = self.send(conversation)["result"]
        self.assertEqual("unknown", result["wake"]["state"])
        self.assertFalse(self.store.claim_wake(sent["result"]["message_id"])["result"]["claimed"])
        self.assertEqual(0, self.store.recover_wakes()["result"]["reconciled"])

    def test_current_source_reference_is_exact_and_context_is_wake_scoped(self):
        conversation = self.conversation()
        sent = self.send(conversation)
        source = self.store.source(self.alice, sent["result"]["message_id"])
        self.assertEqual("known", source["status"])
        self.assertEqual(hashlib.sha256(b"A private message").hexdigest(), source["result"]["content_sha256"])
        context = self.store.context(self.alice, sent["result"]["wake"]["operation_id"])
        self.assertEqual(conversation, context["result"]["conversation_id"])
        self.assertEqual(source["result"]["source_id"], context["result"]["messages"][0]["source_ref"]["source_id"])
        self.assertEqual("rejected", self.store.context(self.bob, sent["result"]["wake"]["operation_id"])["status"])
        self.assertEqual("rejected", self.store.context(self.alice, ident(999))["status"])
        self.now = sent["result"]["expires_ns"]
        self.assertEqual("rejected", self.store.context(self.alice, sent["result"]["wake"]["operation_id"])["status"])

    def test_full_source_rejects_a_body_which_no_longer_matches_its_message(self):
        conversation = self.conversation()
        message = self.send(conversation, "long" * 5000)["result"]["message_id"]
        self.assertEqual(self.store.source(self.alice, message)["status"], "known")
        with self.store._database() as db:
            db.execute("UPDATE messages SET body=? WHERE message_id=?", ("changed", message))
        response = self.store.source(self.alice, message)
        self.assertEqual((response["status"], response["reason"]), ("rejected", "conversation_source_unavailable"))
        self.assertIsNone(response["result"])

    def test_concurrent_open_send_and_claim_have_one_original_effect(self):
        with ThreadPoolExecutor(max_workers=4) as executor:
            opened = list(executor.map(lambda number: self.conversation(operation=100 + number), range(4)))
        self.assertEqual(1, len(set(opened)))
        conversation = opened[0]
        with ThreadPoolExecutor(max_workers=4) as executor:
            sent = list(executor.map(lambda _: self.send(conversation), range(4)))
        self.assertEqual(1, sum(item["result"]["created"] for item in sent))
        message_id = sent[0]["result"]["message_id"]
        with ThreadPoolExecutor(max_workers=4) as executor:
            claims = list(executor.map(lambda _: self.store.claim_wake(message_id), range(4)))
        self.assertEqual(1, sum(item["result"]["claimed"] for item in claims))
        self.assertEqual(1, len(self.store.history(self.human, conversation)["result"]["messages"]))

    def test_bounded_pages_keep_a_complete_message_and_allow_older_reads(self):
        conversation = self.conversation()
        body = "\u6d4b" * 2000
        ids = []
        for index in range(4):
            sent = self.send(conversation, body, operation=200 + index, actor=self.alice)
            ids.append(sent["result"]["message_id"])
        found, before = [], None
        while True:
            page = self.store.history(self.human, conversation, before=before)
            self.assertLessEqual(len(json.dumps(page, ensure_ascii=True, separators=(",", ":")).encode("ascii")), 24000)
            self.assertTrue(page["result"]["messages"])
            found.extend(item["message_id"] for item in page["result"]["messages"])
            before = page["result"]["next_before"]
            if before is None:
                break
        self.assertEqual(set(ids), set(found))
        self.assertEqual(len(ids), len(found))

    def test_private_parts_commit_together_and_keep_the_original_hash_and_deadline(self):
        chat = self.conversation()
        pieces = ["\U0001f642" * 2400, "\n  ", "\u6d4b" * 4900, "end"]
        previous = None
        for i, body in enumerate(pieces):
            for _ in range(2):
                part = self.store.stage(self.human, chat, body, ident(500 + i), previous_id=previous)
                self.assertEqual(part["status"], "known", part)
                self.assertNotIn("wake", part["result"])
            self.assertEqual(self.store.stage(self.human, chat, body + "x", ident(500 + i),
                                             previous_id=previous)["reason"], "operation_conflict")
            previous = ident(500 + i)
        self.assertEqual(self.store.history(self.alice, chat)["result"]["messages"], [])
        self.assertEqual(self.store.publish(self.human, ident(500), ident(600))["status"], "rejected")
        self.store = self.open_store()
        saved = self.store.publish(self.human, previous, ident(601))["result"]
        self.assertTrue(saved["created"])
        replay = self.store.publish(self.human, previous, ident(601))["result"]
        self.assertFalse(replay["created"])
        self.assertEqual(saved["message_id"], replay["message_id"])
        self.assertEqual(self.store.publish(self.human, previous, ident(602))["status"], "rejected")
        trigger = self.store.context(self.alice, saved["wake"]["operation_id"])
        self.assertLessEqual(len(json.dumps(trigger, separators=(",", ":"))), 24000)
        first = self.store.history(self.alice, chat)["result"]["messages"][0]
        self.assertEqual(first["next_part"], 1)
        previous, text = first["next_part"], first["body"]
        while previous is not None:
            page = self.store.read_part(self.alice, saved["message_id"], previous)
            self.assertLessEqual(len(json.dumps(page, separators=(",", ":"))), 24000)
            self.assertEqual(page["result"]["source_ref"], first["source_ref"])
            previous = page["result"]["next_part"]
            text += page["result"]["body"]
        self.assertEqual(text, "".join(pieces))
        self.assertEqual(first["source_ref"]["content_sha256"], hashlib.sha256(text.encode("utf-8")).hexdigest())
        self.now = saved["expires_ns"]
        self.assertEqual(self.store.read_part(self.alice, saved["message_id"], 1)["status"], "rejected")

    def test_metadata_uses_a_snapshot_and_rechecks_visibility_after_body_verification(self):
        sent = self.store.send(self.human, self.conversation(), "x" * 65536, ident(890))["result"]
        message = sent["message_id"]
        with closing(sqlite3.connect(self.store.path)) as holder, status_reads(time.monotonic() + 1):
            holder.execute("BEGIN IMMEDIATE")
            self.assertEqual(self.store.source(self.alice, message, include_body=False)["status"], "known")
        with patch.object(conversation_transfer, "read_source", wraps=conversation_transfer.read_source) as verify:
            with self.store.admission(self.alice):
                for _ in range(4):
                    result = self.store.source(self.alice, message, include_body=False)
                    self.assertEqual(result["status"], "known")
                    self.assertNotIn("body", result["result"])
                self.assertEqual(verify.call_count, 1)
                self.now = sent["expires_ns"]
                self.assertEqual(self.store.source(self.alice, message, include_body=False)["status"], "rejected")
                self.now -= 1
                with self.store._database() as db:
                    changed = db.execute("UPDATE message_text SET body='different' WHERE message_id=? AND part=1",
                                         (message,))
                    self.assertEqual(changed.rowcount, 1)
                self.assertEqual(self.store.source(self.alice, message, include_body=False)["status"], "rejected")
            self.assertEqual(self.store.source(self.alice, message, include_body=False)["status"], "rejected")
            self.assertEqual(verify.call_count, 3)

    def test_published_long_text_can_be_verified_without_materializing_the_entire_body(self):
        chat = self.conversation()
        pieces = ["a" * 4096, "😀" * 3487, "測試" * 2000, "\n", "rest"]
        previous = None
        for i, body in enumerate(pieces):
            self.store.stage(self.human, chat, body, ident(500 + i), previous_id=previous)
            previous = ident(500 + i)
        saved = self.store.publish(self.human, previous, ident(601))["result"]
        message = saved["message_id"]
        with self.store._database() as db:
            head = db.execute("SELECT length(body) FROM messages WHERE message_id=?", (message,)).fetchone()
            self.assertLessEqual(head[0], 1200)
        self.store = self.open_store()
        reference = self.store.source(self.alice, message, include_body=False)["result"]
        self.assertNotIn("body", reference)
        text = "".join(pieces)
        self.assertEqual(hashlib.sha256(text.encode()).hexdigest(), reference["content_sha256"])
        self.assertEqual(self.store.source(self.alice, message)["result"]["body"], text)
        self.assertEqual(self.store.read_part(self.alice, message, 7)["result"]["body"], text[8400:9600])
        with self.store._database() as db:
            db.execute("DELETE FROM message_text WHERE message_id=? AND part=7", (message,))
        self.assertEqual(self.store.source(self.alice, message, include_body=False)["status"], "rejected")
        self.assertEqual(self.store.read_part(self.alice, message, 7)["status"], "rejected")
        self.now = saved["expires_ns"]
        self.store.maintenance()
        with self.store._database() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM message_text").fetchone()[0], 0)

    def test_failed_publish_cannot_create_a_wake_or_destroy_the_accepted_parts(self):
        chat = self.conversation()
        self.store.stage(self.human, chat, "one", ident(500))
        self.store.disk_free = lambda: 0
        self.assertEqual(self.store.publish(self.human, ident(500), ident(600))["status"], "rejected")
        self.assertEqual(self.store.lookup(self.human, ident(600))["status"], "unknown")
        self.assertEqual(self.store.history(self.alice, chat)["result"]["messages"], [])
        self.store = self.open_store()
        self.assertTrue(self.store.publish(self.human, ident(500), ident(600))["result"]["created"])

    def test_deteriorating_disk_supply_rolls_back_eviction_receipt_and_wake(self):
        self.small_store(history_bytes=7000)
        conversation = self.conversation()
        old = self.send(conversation)
        self.refuse(old)
        free = iter((512 << 20, 256 << 20))
        self.store.disk_free = lambda: next(free)
        response = self.send(conversation, "Never delivered", operation=201)
        self.assertEqual(response["reason"], "history_physical_capacity_unavailable")
        self.store.disk_free = lambda: 512 << 20
        self.assertEqual(self.store.lookup(self.human, ident(201))["status"], "unknown")
        for actor in self.human, self.alice:
            remaining, = self.store.history(actor, conversation)["result"]["messages"]
            self.assertEqual(remaining["message_id"], old["result"]["message_id"])
        with closing(sqlite3.connect(self.store.path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM wakes").fetchone()[0], 1)

    def test_real_disk_headroom_rejection_does_not_create_a_wake_or_evict_history(self):
        conversation = self.conversation()
        first = self.send(conversation)
        self.refuse(first)
        self.store.disk_free = lambda: 0
        failed = self.send(conversation, operation=201)
        self.assertEqual("rejected", failed["status"])
        self.assertEqual("history_physical_capacity_unavailable", failed["reason"])
        self.assertEqual("operation_not_found", self.store.lookup(self.human, ident(201))["reason"])
        self.assertEqual(1, len(self.store.history(self.human, conversation)["result"]["messages"]))
        self.assertEqual("refused", self.send(conversation)["result"]["wake"]["state"])

    def test_unknown_supply_prevents_growth_but_cannot_prevent_visibility_withdrawal(self):
        chat = self.store.open_private(self.alice, self.bob, ident(90))["result"]["conversation_id"]
        self.store.human_visibility(self.alice, chat, "allow", ident(91))
        self.store.human_visibility(self.bob, chat, "allow", ident(92))
        first = self.send(chat, actor=self.alice)

        def unavailable():
            raise OSError("No filesystem observation")

        self.store.disk_free = unavailable
        pressure = self.store.snapshot_usage(self.human)["result"]["physical"]
        self.assertIsNone(pressure["free_bytes"])
        self.assertTrue(pressure["alert"] and pressure["admission_closed"])
        self.assertEqual("conversation_storage_unmeasured", self.send(chat, actor=self.alice, operation=201)["reason"])
        self.assertEqual("known", self.store.human_visibility(self.bob, chat, "withdraw", ident(93))["status"])
        self.assertEqual("rejected", self.store.source(self.human, first["result"]["message_id"])["status"])
        self.assertEqual("known", self.refuse(first)["status"])
        self.assertEqual("known", self.store.source(self.bob, first["result"]["message_id"])["status"])

    def test_unavailable_ledger_measurement_preserves_prior_receipts(self):
        chat = self.conversation()

        def locked():
            raise sqlite3.OperationalError("resource ledger unavailable")

        self.store = self.open_store(external_reserve=locked)
        self.assertEqual(self.send(chat)["reason"], "conversation_storage_unmeasured")
        self.assertEqual(self.store.lookup(self.human, ident(100))["status"], "known")
        status = self.store.snapshot_usage(self.human)["result"]["physical"]
        self.assertTrue(status["admission_closed"] and status["alert"])
        self.assertIsNone(status["headroom_bytes"])

    def test_history_body_is_reclaimed_but_original_operation_is_not_forgotten(self):
        conversation = self.conversation()
        secret = "fixture-private-body-" * 300
        sent = self.send(conversation, secret)
        self.refuse(sent)
        before = self.store.path.stat().st_size
        self.now = sent["result"]["expires_ns"]
        self.store.maintenance()
        self.assertLess(self.store.path.stat().st_size, before)
        self.assertNotIn(secret.encode(), self.store.path.read_bytes())
        self.now += 40 * 86400 * 1_000_000_000
        self.assertEqual("refused", self.send(conversation, secret)["result"]["wake"]["state"])
        self.assertEqual([], self.store.history(self.alice, conversation)["result"]["messages"])

    def test_default_legacy_limits_retire_without_changing_custody_or_replaying_old_sends(self):
        conversation = self.conversation()
        first = self.send(conversation)
        self.refuse(first)
        settings = {"version": 1, "human_id": self.human, "history_bytes": 1 << 30,
                    "headroom_bytes": 128 << 20, "physical_bytes": 16 << 30,
                    "control_bytes": 128 << 20, "max_receipts": 262144}
        with closing(sqlite3.connect(self.store.path)) as db, db:
            db.execute("UPDATE settings SET value=?", (json.dumps(settings, sort_keys=True,
                       separators=(",", ":")),))
        self.store = self.open_store()
        usage = self.store.snapshot_usage(self.human)["result"]
        self.assertEqual(usage["limit_bytes"], 1 << 30)
        self.assertEqual(usage["retention_seconds"], 604800)
        self.assertNotIn("max_receipts", usage["physical"])
        self.assertNotIn("control_limit_bytes", usage["physical"])
        self.assertNotIn("limit_bytes", usage["physical"])
        self.assertEqual(usage["physical"]["receipt_count"], 2)
        later = self.send(conversation, operation=201)
        self.assertEqual("known", later["status"])
        self.assertEqual("known", self.store.lookup(self.human, ident(200))["status"])
        self.assertEqual(first["result"]["message_id"], self.send(conversation)["result"]["message_id"])
        self.assertEqual("refused", self.send(conversation)["result"]["wake"]["state"])
        with self.assertRaisesRegex(ValueError, "custody settings"):
            self.open_store(history_bytes=2 << 30)
        self.assertEqual(len(self.open_store().history(self.human, conversation)["result"]["messages"]), 2)

    def test_partial_acceptance_reports_the_human_copy_separately_from_target_wake(self):
        self.small_store(history_bytes=10000)
        first_chat = self.conversation()
        other_chat = self.conversation(self.bob, operation=101)
        self.send(first_chat, operation=200)
        self.send(other_chat, operation=201)
        third = self.send(first_chat, operation=202)
        retained = {item["member_id"]: item["retention"] for item in third["result"]["recipients"]}
        self.assertEqual({self.human: "rejected", self.alice: "accepted"}, retained)
        self.assertTrue(self.store.claim_wake(third["result"]["message_id"])["result"]["claimed"])
        self.assertEqual(1, len(self.store.history(self.human, first_chat)["result"]["messages"]))
        self.assertEqual(2, len(self.store.history(self.alice, first_chat)["result"]["messages"]))

    def test_exact_logical_boundary_is_accepted_and_one_byte_less_is_refused(self):
        first_chat = self.conversation()
        observed = self.send(first_chat)
        charge = observed["result"]["logical_bytes"]
        self.small_store(history_bytes=charge)
        conversation = self.conversation()
        accepted = self.send(conversation)
        self.assertEqual(["accepted", "accepted"], [item["retention"] for item in accepted["result"]["recipients"]])
        self.assertEqual(charge, self.store.snapshot_usage(self.human)["result"]["used_bytes"])
        self.small_store(history_bytes=charge - 1)
        refused = self.send(self.conversation())
        self.assertEqual(["rejected", "rejected"], [item["retention"] for item in refused["result"]["recipients"]])
        self.assertEqual("refused", refused["result"]["wake"]["state"])

    def test_source_admission_orders_eviction_and_nested_reads_without_deadlock(self):
        conversation = self.conversation()
        sent = self.send(conversation)
        entered, completed = threading.Event(), threading.Event()
        errors = []

        def cleanup():
            entered.set()
            try:
                self.store.maintenance()
            except Exception as error:
                errors.append(error)
            completed.set()

        with self.store.admission(self.alice):
            self.assertEqual("known", self.store.source(self.alice, sent["result"]["message_id"])["status"])
            worker = threading.Thread(target=cleanup)
            worker.start()
            self.assertTrue(entered.wait(2))
            self.assertFalse(completed.wait(.05))
        worker.join(2)
        self.assertTrue(completed.is_set())
        self.assertEqual([], errors)

    def test_context_keeps_trigger_message_when_newer_history_is_bounded(self):
        conversation = self.conversation()
        trigger = self.send(conversation)
        self.refuse(trigger)
        for index in range(40):
            self.send(conversation, "A later independent message", operation=300 + index, actor=self.alice)
        context = self.store.context(self.alice, trigger["result"]["wake"]["operation_id"])
        messages = context["result"]["messages"]
        self.assertLessEqual(len(messages), 32)
        self.assertIn(trigger["result"]["message_id"], [item["message_id"] for item in messages])
        self.assertEqual(sorted(item["sequence"] for item in messages), [item["sequence"] for item in messages])

    def test_stale_wake_update_cannot_reactivate_a_terminal_failure(self):
        conversation = self.conversation()
        sent = self.send(conversation)
        self.refuse(sent)
        changed = self.store.mark_wake(sent["result"]["message_id"], "admitted",
            operation_id=sent["result"]["wake"]["operation_id"])
        self.assertEqual("refused", changed["result"]["wake"]["state"])
        wrong = self.store.mark_wake(sent["result"]["message_id"], "unknown", operation_id=ident(900))
        self.assertEqual("wake_operation_conflict", wrong["reason"])

    def test_concurrent_writes_do_not_exceed_member_capacity(self):
        self.small_store(history_bytes=10000)
        conversation = self.conversation()
        with ThreadPoolExecutor(max_workers=4) as executor:
            results = list(executor.map(lambda index: self.send(conversation, operation=200 + index), range(4)))
        accepted = sum(item["result"]["wake"]["state"] == "pending" for item in results)
        self.assertEqual(2, accepted)
        self.assertLessEqual(self.store.snapshot_usage(self.human)["result"]["used_bytes"], 10000)
        self.assertLessEqual(self.store.snapshot_usage(self.alice)["result"]["used_bytes"], 10000)

    def test_completion_before_admission_reply_does_not_regress_activity(self):
        conversation = self.conversation()
        sent = self.send(conversation)
        message_id, wake_id = sent["result"]["message_id"], sent["result"]["wake"]["operation_id"]
        self.store.claim_wake(message_id)
        self.assertFalse(self.store.observe_activity(self.bob, wake_id, "completed")["result"]["observed"])
        self.store.observe_activity(self.alice, wake_id, "completed")
        result = self.store.mark_wake(message_id, "admitted", operation_id=wake_id)
        self.assertEqual("ended", result["result"]["wake"]["state"])

    def test_expiry_hides_a_backlog_immediately_and_maintenance_keeps_unknown_effects(self):
        conversation = self.conversation()
        old = self.send(conversation)
        wake = old["result"]["wake"]["operation_id"]
        self.store.mark_wake(old["result"]["message_id"], "unknown", operation_id=wake)
        for operation in range(301, 410):
            last = self.send(conversation, "A short-lived body", operation=operation, actor=self.alice)
        self.now += 31 * 86400 * 10**9
        batch = self.store.maintenance()["result"]
        self.assertLess(batch["reclaimed_messages"], 110)
        self.assertGreater(batch["reclaimed_messages"], 0)
        self.assertTrue(batch["more"])
        self.assertEqual("rejected", self.store.source(self.human, last["result"]["message_id"])["status"])
        self.assertEqual([], self.store.history(self.alice, conversation)["result"]["messages"])
        self.assertEqual(0, self.store.snapshot_usage(self.alice)["result"]["used_bytes"])
        for _ in range(20):
            if not self.store.maintenance()["result"]["more"]:
                break
        else:
            self.fail("An unresolved wake stalled other receipt cleanup")
        self.store = self.open_store()
        original = self.store.lookup(self.human, ident(200))["result"]
        self.assertEqual("unknown", original["wake"]["state"])
        self.assertIn("recipients", original)
        replay = self.send(conversation, "A short-lived body", operation=409, actor=self.alice)
        self.assertTrue(replay["result"]["expired"])
        self.assertFalse(replay["result"]["created"])
        self.assertEqual("operation_conflict", self.send(conversation, "new", operation=409, actor=self.alice)["reason"])

    def test_control_counters_survive_upgrade_and_new_commitments_do_not_use_the_reserve(self):
        from reef.core._impl.collaboration import execute

        chat = self.conversation()
        sent = self.send(chat)
        self.refuse(sent)
        execute(self.store, self.alice, "publish", {"decision": "publish"}, ident(501))
        args = {"member_id": self.alice, "terms": "Private terms", "expires_at_ns": self.now + 1,
                "evidence_until_ns": self.now + 1, "withdrawal_seconds": 60}
        item = execute(self.store, self.human, "invite", args, ident(502))["result"]
        selected = dict(invitation_id=item["invitation_id"], terms_hash=item["terms_hash"])
        self.store.disk_free = lambda: 1
        refused = execute(self.store, self.alice, "decide", dict(selected, decision="accept"), ident(503))
        self.assertEqual(refused["status"], "rejected", refused)
        decline = execute(self.store, self.alice, "decide", dict(selected, decision="decline"), ident(504))
        self.assertEqual(decline["result"]["state"], "declined")
        self.store = self.open_store()
        metrics = self.store.snapshot_usage(self.human)["result"]["physical"]
        rows = metrics["control_rows"]
        self.assertEqual({name: rows[name] for name in ("conversations", "wakes", "offers", "offer_receipts")},
            {"conversations": 1, "wakes": 1, "offers": 1, "offer_receipts": 3})
        self.assertNotIn("physical", self.store.snapshot_usage(self.alice)["result"])
        self.assertNotIn("Private terms", str(metrics))

    def test_expired_offers_are_inaccessible_even_before_the_last_cleanup_batch(self):
        from reef.core._impl.collaboration import execute

        self.assertEqual(execute(self.store, self.alice, "publish", {"decision": "publish"},
                                 ident(501))["status"], "known")
        args = {"member_id": self.alice, "terms": "Private terms", "expires_at_ns": self.now + 1,
                "evidence_until_ns": self.now + 1, "withdrawal_seconds": 60}
        for i in range(75):
            item = execute(self.store, self.human, "invite", args, ident(i + 700))["result"]
        self.now += 2
        self.assertEqual(execute(self.store, self.alice, "inbox", {})["result"]["invitations"], [])
        last = execute(self.store, self.human, "status", {"invitation_id": item["invitation_id"]})["result"]
        self.assertEqual(last["state"], "expired")
        self.assertIsNone(last["terms"])
        self.assertTrue(self.store.maintenance()["result"]["more"])
        with closing(sqlite3.connect(self.store.path)) as db:
            self.assertGreater(db.execute("SELECT count(*) FROM offers WHERE terms IS NOT NULL").fetchone()[0], 0)
            for _ in range(10):
                if not self.store.maintenance()["result"]["more"]:
                    break
            remaining = db.execute("SELECT count(*) FROM offers WHERE state='pending' OR terms IS NOT NULL")
            self.assertEqual(remaining.fetchone()[0], 0)

    def test_terminal_receipt_compacts_to_a_nonreplayable_tombstone(self):
        conversation = self.conversation()
        sent = self.send(conversation)
        self.refuse(sent)
        self.now += 31 * 86400 * 1_000_000_000
        original = self.store.lookup(self.human, ident(200))
        self.assertTrue(original["result"]["expired"])
        self.assertNotIn("recipients", original["result"])
        duplicate = self.send(conversation)
        self.assertEqual(original, duplicate)
        self.assertEqual([], self.store.history(self.human, conversation)["result"]["messages"])
        self.assertFalse(self.store.claim_wake(sent["result"]["message_id"])["result"]["claimed"])

    def test_dispatch_trigger_gate_distinguishes_independent_and_expired_activity(self):
        conversation = self.conversation()
        sent = self.send(conversation)
        wake = sent["result"]["wake"]["operation_id"]
        self.assertIsNone(self.store.wake_source_valid(self.alice, ident(999)))
        self.assertTrue(self.store.wake_source_valid(self.alice, wake))
        self.assertFalse(self.store.wake_source_valid(self.bob, wake))
        self.refuse(sent)
        self.now += 40 * 86400 * 1_000_000_000
        self.store.maintenance()
        self.assertFalse(self.store.wake_source_valid(self.alice, wake))
        self.assertTrue(self.store.lookup(self.human, ident(200))["result"]["expired"])
