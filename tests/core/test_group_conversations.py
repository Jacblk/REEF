"""Group membership, visibility and original wakes share the conversation seam."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import threading
import unittest
from unittest.mock import patch

from tests.core import test_conversations as fixtures
from reef.core._impl import collaboration
from reef.core._impl.autonomy import AutonomyStore
from reef.core._impl.conversations import HISTORY_NS, RECEIPT_NS


ident = fixtures.ident


class GroupConversationTests(unittest.TestCase):
    setUp = fixtures.ConversationTests.setUp
    open_store = fixtures.ConversationTests.open_store
    small_store = fixtures.ConversationTests.small_store

    def create(self, actor=None, operation=100):
        result = self.store.create_group(actor or self.human, "Research group", ident(operation))
        self.assertEqual(result["status"], "known", result)
        return result["result"]["conversation_id"]

    def invite(self, group, member, *, actor=None, operation=200):
        result = self.store.manage_group(actor or self.human, group, "invite", ident(operation), member_id=member)
        self.assertEqual(result["status"], "known", result)
        return result["result"]["invitation_id"]

    def join(self, group, member, *, actor=None, operation=200):
        invitation = self.invite(group, member, actor=actor, operation=operation)
        result = self.store.respond_invitation(member, invitation, "accept", ident(operation + 1))
        self.assertEqual(result["status"], "known", result)
        return result["result"]

    def send(self, group, body="Group message", *, actor=None, operation=500, mentions=()):
        actor = actor or self.human
        membership = self.store.group(actor, group)["result"]["membership_id"]
        return self.store.send(actor, group, body, ident(operation), mentions=mentions, membership_id=membership)

    def test_purged_group_cannot_be_recreated_by_replaying_the_original_creator_receipt(self):
        gid = self.create()
        self.join(gid, self.alice)
        message = self.send(gid, body="Private group contents")["result"]
        self.store.manage_group(self.human, gid, "transfer", ident(220), member_id=self.alice)
        self.assertEqual(self.store.purge_groups_owned_by(self.alice)["result"]["purged_groups"], [gid])
        self.store.purge_actor_data(self.alice)
        self.available.remove(self.alice)
        store = self.open_store()
        for operation in (100, 200, 220, 500):
            reply = store.lookup(self.human, ident(operation))
            self.assertEqual(reply["status"], "known", reply)
            self.assertTrue(reply["result"]["purged"])
            self.assertNotIn("Research group", str(reply))
            self.assertNotIn("Private group contents", str(reply))
            self.assertNotIn(self.alice, str(reply))
            self.assertEqual(store.lookup(self.bob, ident(operation))["status"], "unknown")
        self.assertEqual(store.lookup(self.human, ident(500))["result"]["message_id"], message["message_id"])
        replay = store.create_group(self.human, "Research group", ident(100))
        self.assertFalse(replay["result"]["created"])
        self.assertEqual(replay["result"]["conversation_id"], gid)
        self.assertEqual(store.create_group(self.human, "Other", ident(100))["reason"], "operation_conflict")
        self.assertFalse(store.list(self.human)["result"]["conversations"])

    def test_purge_keeps_claimed_identity_until_observed_and_disallows_the_deleted_trigger(self):
        group = self.create(self.alice)
        self.join(group, self.bob, actor=self.alice)
        message = self.send(group, actor=self.alice, mentions=[self.bob])["result"]
        wake = message["wakes"][0]["operation_id"]
        self.assertTrue(self.store.claim_wake(message["message_id"], wake)["result"]["claimed"])
        self.assertTrue(self.store.wake_source_valid(self.bob, wake))
        self.store.purge_groups_owned_by(self.alice)
        self.store.purge_actor_data(self.alice)
        store = self.open_store()
        store.recover_wakes()
        self.assertIs(store.wake_source_valid(self.bob, wake), False)
        self.assertEqual([item["operation_id"] for item in store.unresolved_wakes()], [wake])
        self.assertTrue(store.observe_activity(self.bob, wake, "failed")["result"]["observed"])
        self.assertFalse(store.unresolved_wakes())
        self.assertIs(self.open_store().wake_source_valid(self.bob, wake), False)
        self.assertIsNone(store.wake_source_valid(self.bob, ident(901)))

    def test_purge_cleans_delivery_and_settled_wakes_even_after_the_body_expires(self):
        group = self.create(self.alice)
        self.join(group, self.bob, actor=self.alice)
        message = self.send(group, actor=self.alice, mentions=[self.bob])["result"]
        wake = message["wakes"][0]["operation_id"]
        self.store.claim_wake(message["message_id"], wake)
        self.store.mark_wake(message["message_id"], "refused", operation_id=wake, reason="account_busy")
        self.now += HISTORY_NS + 1
        self.store.maintenance()
        self.store.purge_groups_owned_by(self.alice)
        self.now += RECEIPT_NS + 1
        store = self.open_store()
        store.maintenance()
        self.assertIs(store.wake_source_valid(self.bob, wake), False)
        with closing(sqlite3.connect(store.path)) as db:
            for table in ("wakes", "group_delivery"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0, table)

    def test_group_and_offer_sequence_survives_owner_purge_and_restart(self):
        autonomy = AutonomyStore(self.root, clock=lambda: self.now)
        autonomy.configure(self.bob, {"wake_on": ["invitation"], "not_before_ns": 0,
                                    "wake_at_ns": None}, 0, ident(971))
        group = self.create(actor=self.alice)
        self.invite(group, self.bob, actor=self.alice)
        original = self.store.autonomous_sources(self.bob)["invitations"]
        autonomy.observe(self.bob, original)
        self.store.purge_groups_owned_by(self.alice)
        self.store.purge_actor_data(self.alice)
        self.store = self.open_store()
        new = self.create(operation=231)
        self.invite(new, self.bob, operation=232)
        current = self.store.autonomous_sources(self.bob)["invitations"]
        self.assertGreater(current[0]["sequence"], original[0]["sequence"])
        autonomy.observe(self.bob, current)
        self.assertEqual(autonomy.candidates()["result"]["candidates"][0]["source"], current[0])
        self.offer(self.human)
        both = self.store.autonomous_sources(self.bob)["invitations"]
        self.assertGreater(both[-1]["sequence"], current[0]["sequence"])
        self.assertTrue(self.store.autonomous_source_valid(self.bob, both[-1]))

    def offer(self, inviter):
        collaboration.execute(self.store, self.bob, "publish", {"decision": "publish"}, ident(723))
        args = {"member_id": self.bob, "terms": "Trial.", "expires_at_ns": self.now + 100,
                "evidence_until_ns": self.now + 500, "withdrawal_seconds": 5}
        reply = collaboration.execute(self.store, inviter, "invite", args, ident(724))
        self.assertEqual(reply["status"], "known")
        return {"invitation_id": reply["result"]["invitation_id"]}

    def test_purge_after_expiry_preserves_the_decision_time_in_both_invitation_streams(self):
        offer = self.offer(self.alice)
        group = self.create()
        self.invite(group, self.alice)
        expires = self.now + 100
        self.now += HISTORY_NS + 1
        self.store.purge_actor_data(self.alice)
        status = collaboration.execute(self.store, self.bob, "status", offer)["result"]
        self.assertEqual((status["state"], status["decision_ns"]), ("expired", expires))
        self.assertEqual(self.store.lookup(self.human, ident(200))["result"]["state"], "expired")

    def test_agent_group_is_private_until_invitee_explicitly_accepts(self):
        group = self.create(self.alice)
        owner = self.store.group(self.alice, group)["result"]
        self.assertEqual(owner["owner_id"], self.alice)
        self.assertEqual(owner["role"], "owner")
        self.assertEqual([], self.store.list(self.human)["result"]["conversations"])
        self.assertEqual("rejected", self.store.group(self.human, group)["status"])
        invitation = self.invite(group, self.human, actor=self.alice)
        pending = self.store.invitations(self.human)["result"]["invitations"]
        self.assertEqual([invitation], [item["invitation_id"] for item in pending])
        self.assertEqual("rejected", self.store.group(self.human, group)["status"])
        accepted = self.store.respond_invitation(self.human, invitation, "accept", ident(201))
        self.assertEqual("known", accepted["status"], accepted)
        self.assertEqual("member", self.store.group(self.human, group)["result"]["role"])
        duplicate = self.store.respond_invitation(self.human, invitation, "accept", ident(201))
        self.assertEqual(accepted["result"]["membership_id"], duplicate["result"]["membership_id"])
        self.assertFalse(duplicate["result"]["created"])
        self.assertEqual("operation_conflict",
                         self.store.respond_invitation(self.human, invitation, "decline", ident(201))["reason"])

    def test_group_send_has_independent_target_wakes_and_post_join_history(self):
        group = self.create()
        old = self.send(group, "Before either member joined")
        self.join(group, self.alice)
        self.join(group, self.bob, operation=202)
        self.assertEqual([], self.store.history(self.alice, group)["result"]["messages"])
        sent = self.send(group, operation=501, mentions=[self.alice, self.bob, self.alice])
        self.assertEqual("known", sent["status"], sent)
        message = sent["result"]
        self.assertEqual("group", message["kind"])
        self.assertEqual({self.alice, self.bob}, {item["member_id"] for item in message["wakes"]})
        first, second = message["wakes"]
        self.assertTrue(self.store.claim_wake(message["message_id"], operation_id=first["operation_id"])["result"]["claimed"])
        self.store.mark_wake(message["message_id"], "refused", reason="account_busy", operation_id=first["operation_id"])
        self.assertTrue(self.store.claim_wake(message["message_id"], operation_id=second["operation_id"])["result"]["claimed"])
        self.store.mark_wake(message["message_id"], "admitted", operation_id=second["operation_id"])
        replay = self.send(group, operation=501, mentions=[self.alice, self.bob, self.alice])
        self.assertEqual(["refused", "admitted"], [item["state"] for item in replay["result"]["wakes"]])
        self.assertFalse(replay["result"]["created"])
        self.assertEqual("rejected", self.store.source(self.alice, old["result"]["message_id"])["status"])
        self.assertEqual([message["message_id"]], [row["message_id"]
            for row in self.store.history(self.alice, group)["result"]["messages"]])

    def test_each_new_group_wake_is_issued_once_across_id_rotation(self):
        group = self.create()
        self.join(group, self.alice)
        self.join(group, self.bob, operation=202)
        members = [self.alice, self.bob]
        self.store = self.open_store(fresh_id=lambda seed: "abcd" + seed[4:])
        wakes = self.send(group, mentions=members)["result"]["wakes"]
        self.assertEqual(len({item["operation_id"] for item in wakes}), 2)
        self.assertTrue(all(item["operation_id"].startswith("abcd") for item in wakes))
        self.store = self.open_store(fresh_id=lambda seed: "6789" + seed[4:])
        self.assertEqual(self.send(group, mentions=members)["result"]["wakes"], wakes)

    def test_remove_and_rejoin_revoke_old_sources_triggers_and_stale_drafts(self):
        group = self.create()
        first = self.join(group, self.alice)
        sent = self.send(group, mentions=[self.alice])["result"]
        wake = sent["wakes"][0]["operation_id"]
        self.assertTrue(self.store.wake_source_valid(self.alice, wake))
        self.assertEqual("known", self.store.context(self.alice, wake)["status"])
        removed = self.store.manage_group(self.human, group, "remove", ident(600), member_id=self.alice)
        self.assertEqual("known", removed["status"], removed)
        self.assertEqual("rejected", self.store.history(self.alice, group)["status"])
        self.assertEqual("rejected", self.store.source(self.alice, sent["message_id"])["status"])
        self.assertFalse(self.store.wake_source_valid(self.alice, wake))
        self.assertFalse(self.store.claim_wake(sent["message_id"], wake)["result"]["claimed"])
        second = self.join(group, self.alice, operation=202)
        self.assertNotEqual(first["membership_id"], second["membership_id"])
        self.assertEqual(first["membership_generation"] + 1, second["membership_generation"])
        self.assertEqual([], self.store.history(self.alice, group)["result"]["messages"])
        self.assertEqual("rejected", self.store.source(self.alice, sent["message_id"])["status"])
        self.assertEqual("rejected", self.store.context(self.alice, wake)["status"])
        self.assertEqual("known", self.store.source(self.human, sent["message_id"])["status"])
        stale = self.store.send(self.alice, group, "Old draft", ident(601), membership_id=first["membership_id"])
        self.assertEqual("membership_conflict", stale["reason"])
        self.assertEqual("refused", self.send(group, mentions=[self.alice])["result"]["wakes"][0]["state"])

    def test_closed_group_preserves_readable_history_but_never_admits_new_group_work(self):
        group = self.create()
        self.join(group, self.alice)
        sent = self.send(group, mentions=[self.alice])["result"]
        pending = self.invite(group, self.bob, operation=202)
        closed = self.store.manage_group(self.human, group, "close", ident(600))
        self.assertEqual("known", closed["status"], closed)
        self.assertEqual("closed", self.store.group(self.alice, group)["result"]["state"])
        self.assertEqual("known", self.store.source(self.alice, sent["message_id"])["status"])
        self.assertEqual(1, len(self.store.history(self.alice, group)["result"]["messages"]))
        self.assertFalse(self.store.wake_source_valid(self.alice, sent["wakes"][0]["operation_id"]))
        self.assertEqual("rejected", self.store.context(self.alice, sent["wakes"][0]["operation_id"])["status"])
        self.assertEqual("group_closed", self.send(group, operation=501)["reason"])
        self.assertEqual("invitation_revoked", self.store.respond_invitation(self.bob, pending, "accept", ident(203))["reason"])
        self.assertEqual("known", self.store.manage_group(self.alice, group, "leave", ident(601))["status"])
        self.assertEqual("rejected", self.store.source(self.alice, sent["message_id"])["status"])

    def test_administrator_cannot_remove_another_administrator_or_take_ownership(self):
        group = self.create()
        self.join(group, self.alice)
        self.join(group, self.bob, operation=202)
        for member, operation in ((self.alice, 600), (self.bob, 601)):
            self.assertEqual("known", self.store.manage_group(self.human, group, "promote", ident(operation), member_id=member)["status"])
        denied = self.store.manage_group(self.alice, group, "remove", ident(602), member_id=self.bob)
        self.assertEqual("group_action_not_permitted", denied["reason"])
        receipt = self.store.lookup(self.alice, ident(602))
        self.assertEqual("known", receipt["status"], receipt)
        self.assertEqual("refused", receipt["result"]["state"])
        for action in ("promote", "demote", "transfer", "close", "rename"):
            args = {"member_id": self.bob} if action in {"promote", "demote", "transfer"} else {"title": "Hijacked"} if action == "rename" else {}
            result = self.store.manage_group(self.alice, group, action, ident(610 + len(action)), **args)
            self.assertEqual("rejected", result["status"], result)
        self.assertEqual("known", self.store.manage_group(self.human, group, "demote", ident(620), member_id=self.bob)["status"])
        self.assertEqual("known", self.store.manage_group(self.alice, group, "remove", ident(621), member_id=self.bob)["status"])

    def test_transfer_requires_current_member_and_revokes_former_owner_invitations(self):
        group = self.create()
        self.join(group, self.alice)
        invitation = self.invite(group, self.bob, operation=202)
        self.assertEqual("rejected", self.store.manage_group(self.human, group, "leave", ident(600))["status"])
        self.assertEqual("known", self.store.manage_group(self.human, group, "transfer", ident(601), member_id=self.alice)["status"])
        self.assertEqual(self.alice, self.store.group(self.human, group)["result"]["owner_id"])
        self.assertEqual("invitation_revoked", self.store.respond_invitation(self.bob, invitation, "accept", ident(203))["reason"])
        self.assertEqual("known", self.store.manage_group(self.human, group, "leave", ident(602))["status"])
        self.assertEqual("rejected", self.store.group(self.human, group)["status"])

    def test_invitation_expiry_revocation_and_receipt_tombstones_never_join(self):
        group = self.create()
        invitation = self.invite(group, self.alice)
        pending = self.store.invitations(self.alice)["result"]["invitations"][0]
        self.now = pending["expires_ns"]
        self.assertEqual([], self.store.invitations(self.alice)["result"]["invitations"])
        refused = self.store.respond_invitation(self.alice, invitation, "accept", ident(201))
        self.assertEqual("invitation_expired", refused["reason"])
        self.now += 40 * 86400 * 1_000_000_000
        original = self.store.lookup(self.human, ident(200))
        self.assertTrue(original["result"]["expired"])
        self.assertNotIn("Research group", str(original))
        self.assertEqual(invitation, original["result"]["invitation_id"])
        self.assertEqual("expired", original["result"]["state"])
        self.assertEqual("known", self.store.lookup(self.alice, ident(201))["status"])
        self.assertEqual([], self.store.list(self.alice)["result"]["conversations"])
        duplicate = self.store.manage_group(self.human, group, "invite", ident(200), member_id=self.alice)
        self.assertTrue(duplicate["result"]["expired"])
        self.assertEqual([], self.store.invitations(self.alice)["result"]["invitations"])

    def test_invalid_mention_stays_refused_after_target_joins_and_plain_text_and_self_mentions_never_wake(self):
        group = self.create()
        sent = self.send(group, "@Alice is only text", mentions=[self.alice])["result"]
        self.assertEqual("mention_not_member", sent["wakes"][0]["reason"])
        self.join(group, self.alice)
        original = self.send(group, "@Alice is only text", mentions=[self.alice])["result"]
        self.assertEqual("refused", original["wakes"][0]["state"])
        self.assertEqual([], self.send(group, "@Alice", operation=501)["result"]["wakes"])
        self.assertEqual([], self.send(group, "Human says @Alice", actor=self.alice, operation=502,
                                      mentions=[self.alice])["result"]["wakes"])

    def test_concurrent_acceptance_and_send_keep_one_membership_and_one_wake_per_target(self):
        group = self.create()
        invitation = self.invite(group, self.alice)
        with ThreadPoolExecutor(max_workers=4) as executor:
            accepted = list(executor.map(lambda _: self.store.respond_invitation(self.alice, invitation, "accept", ident(201)), range(4)))
        self.assertEqual(1, sum(item["result"]["created"] for item in accepted))
        with ThreadPoolExecutor(max_workers=4) as executor:
            sent = list(executor.map(lambda _: self.send(group, mentions=[self.alice]), range(4)))
        self.assertEqual(1, sum(item["result"]["created"] for item in sent))
        message = sent[0]["result"]
        with ThreadPoolExecutor(max_workers=4) as executor:
            claimed = list(executor.map(lambda _: self.store.claim_wake(message["message_id"], message["wakes"][0]["operation_id"]), range(4)))
        self.assertEqual(1, sum(item["result"]["claimed"] for item in claimed))
        self.assertEqual(2, len(self.store.group(self.human, group)["result"]["members"]))

    def test_group_read_tolerates_another_sqlite_writer_removing_its_journal(self):
        group = self.create()
        journal = Path(str(self.store.path) + "-journal")
        inspecting, committed = threading.Event(), threading.Event()
        original_lstat = Path.lstat

        def inspect_after_commit(path, *args, **kwargs):
            if path == journal and not inspecting.is_set():
                inspecting.set()
                if not committed.wait(3):
                    raise AssertionError("The concurrent writer did not commit")
            return original_lstat(path, *args, **kwargs)

        with closing(sqlite3.connect(self.store.path, isolation_level=None)) as writer:
            self.assertEqual("delete", writer.execute("PRAGMA journal_mode").fetchone()[0])
            writer.execute("BEGIN IMMEDIATE")
            writer.execute("UPDATE groups SET title=? WHERE conversation_id=?", ("Committed group", group))
            self.assertTrue(journal.exists())
            with patch.object(Path, "lstat", inspect_after_commit), ThreadPoolExecutor(max_workers=1) as executor:
                pending = executor.submit(self.store.group, self.human, group)
                try:
                    self.assertTrue(inspecting.wait(3), "The reader did not inspect the active journal")
                    writer.commit()
                    self.assertFalse(journal.exists())
                finally:
                    writer.rollback()
                    committed.set()
                observed = pending.result(timeout=3)
        self.assertEqual("known", observed["status"], observed)
        self.assertEqual("Committed group", observed["result"]["title"])

    def test_optional_sidecars_still_reject_unsafe_existing_paths(self):
        group = self.create()
        marker = self.root / "private-marker"
        descriptor = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(descriptor)
        for suffix in ("-journal", "-wal", "-shm"):
            sidecar = Path(str(self.store.path) + suffix)
            with self.subTest(suffix=suffix, kind="directory"):
                sidecar.mkdir(mode=0o700)
                try:
                    with self.assertRaises(PermissionError):
                        self.store.group(self.human, group)
                finally:
                    sidecar.rmdir()
            with self.subTest(suffix=suffix, kind="hardlink"):
                os.link(marker, sidecar)
                try:
                    with self.assertRaises(PermissionError):
                        self.store.group(self.human, group)
                finally:
                    sidecar.unlink()
            if os.name == "posix":
                with self.subTest(suffix=suffix, kind="dangling_symlink"):
                    sidecar.symlink_to(self.root / "absent")
                    try:
                        with self.assertRaises(PermissionError):
                            self.store.group(self.human, group)
                    finally:
                        sidecar.unlink()
                with self.subTest(suffix=suffix, kind="public_mode"):
                    descriptor = os.open(sidecar, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                    os.close(descriptor)
                    sidecar.chmod(0o644)
                    try:
                        with self.assertRaises(PermissionError):
                            self.store.group(self.human, group)
                    finally:
                        sidecar.unlink()

    def test_missing_required_database_is_not_treated_as_an_optional_sidecar(self):
        group = self.create()
        original = self.store.path.with_name("held.sqlite3")
        self.store.path.rename(original)
        try:
            with self.assertRaises(FileNotFoundError):
                self.store.group(self.human, group)
        finally:
            original.rename(self.store.path)

    def test_legacy_private_database_migrates_without_changing_original_message_or_wake(self):
        conversation = self.store.open_private(self.human, self.alice, ident(100))["result"]["conversation_id"]
        original = self.store.send(self.human, conversation, "Existing private message", ident(500))["result"]
        with closing(sqlite3.connect(self.store.path)) as db:
            db.executescript("""ALTER TABLE wakes RENAME TO new_wakes;
                CREATE TABLE wakes (message_id TEXT PRIMARY KEY, send_operation_id TEXT NOT NULL,
                    target_id TEXT, operation_id TEXT, state TEXT NOT NULL, reason TEXT, updated_ns INTEGER NOT NULL);
                INSERT INTO wakes SELECT * FROM new_wakes;
                DROP TABLE new_wakes;
                CREATE INDEX wake_operation ON wakes(operation_id);
                ALTER TABLE messages DROP COLUMN mentions;""")
        reopened = self.open_store()
        restored = reopened.send(self.human, conversation, "Existing private message", ident(500))["result"]
        self.assertEqual(original["message_id"], restored["message_id"])
        self.assertEqual(original["wake"], restored["wake"])
        self.assertEqual("Existing private message", reopened.history(self.alice, conversation)["result"]["messages"][0]["body"])
        self.assertTrue(reopened.claim_wake(original["message_id"])["result"]["claimed"])

    def test_group_history_competes_only_with_its_members_private_history(self):
        self.small_store(history_bytes=10000)
        group = self.create()
        self.join(group, self.alice)
        original = self.send(group)["result"]
        private = self.store.open_private(self.human, self.bob, ident(700))["result"]["conversation_id"]
        self.now += 1
        self.store.send(self.bob, private, "A later private reply", ident(701))
        self.now += 1
        self.store.send(self.bob, private, "Another private reply", ident(702))
        self.assertEqual([], self.store.history(self.human, group)["result"]["messages"])
        self.assertEqual("known", self.store.source(self.alice, original["message_id"])["status"])
        self.assertEqual("rejected", self.store.source(self.human, original["message_id"])["status"])
        for actor in (self.human, self.alice, self.bob):
            self.assertLessEqual(self.store.snapshot_usage(actor)["result"]["used_bytes"], 10000)

    def test_participation_and_invites_use_storage_and_authorized_pages(self):
        group = self.create()
        targets = [ident(i) for i in range(1000, 1258)]
        self.available.update(targets)
        invitations = [self.invite(group, target, operation=2000 + i) for i, target in enumerate(targets)]
        first = self.store.group(self.human, group)["result"]
        self.assertEqual(len(first["invitations"]), 32)
        self.assertEqual(first["invitation_count"], 258)
        cursor = first["next_cursor"]
        self.assertTrue(cursor)
        self.assertEqual(self.store.group(targets[0], group, cursor=cursor)["status"], "rejected")
        for index, target in enumerate(targets[:40]):
            self.assertEqual("known", self.store.respond_invitation(target, invitations[index], "accept",
                                                                   ident(3000 + index))["status"])
        self.assertEqual("group_changed", self.store.group(self.human, group, cursor=cursor)["reason"])
        members, pending, cursor = [], [], ""
        while True:
            page = self.store.group(self.human, group, cursor=cursor)["result"]
            members.extend(item["member_id"] for item in page["members"])
            pending.extend(item["invitation_id"] for item in page["invitations"])
            cursor = page["next_cursor"]
            if not cursor:
                break
        self.assertEqual(members, sorted([self.human, *targets[:40]]))
        self.assertEqual(pending, sorted(invitations[40:]))
        self.assertEqual(self.store.group(targets[0], group)["result"]["invitations"], [])
        message = self.send(group, "\U0001f642" * 30000, mentions=targets[:40])
        self.assertEqual(message["status"], "known")
        recipients, wakes, cursor = [], [], ""
        while True:
            page = self.store.lookup(self.human, ident(500), cursor=cursor)["result"]
            self.assertLess(len(json.dumps(page)), 26000)
            wakes.extend(wake["member_id"] for wake in page["wakes"])
            recipients.extend(item["member_id"] for item in page["recipients"])
            cursor = page["next_cursor"]
            if not cursor:
                break
        self.assertEqual(recipients, members)
        self.assertEqual(wakes, targets[:40])
        self.assertEqual(self.store.lookup(targets[0], ident(500))["status"], "unknown")
        self.assertEqual(len(list(self.store.pending_wakes(message["result"]["message_id"]))), 40)
        self.assertEqual(self.store.lookup(self.human, ident(500))["result"]["wake_count"], 40)
        from reef.core._impl.chat import dispatch_wakes

        attempts = []

        class BusyService:
            def _submit(self, action, arguments):
                attempts.append((action, arguments["member_id"], arguments["operation_id"]))
                return {"status": "rejected", "reason": "busy"}

        for _ in range(2):
            dispatch_wakes(BusyService(), self.store, self.human, message)
        self.assertEqual([(action, target) for action, target, _ in attempts],
                         [("run", target) for target in targets[:40]])
        self.assertEqual(len({op for _, _, op in attempts}), 40)
        self.assertFalse(list(self.store.pending_wakes(message["result"]["message_id"])))
        self.store.disk_free = lambda: 0
        self.assertEqual("known", self.store.respond_invitation(targets[-1], invitations[-1],
                                                               "decline", ident(4000))["status"])
        self.assertEqual("known", self.store.manage_group(targets[0], group, "leave", ident(4001))["status"])
        self.assertEqual("known", self.store.manage_group(self.human, group, "revoke", ident(4002),
                                                          invitation_id=invitations[-2])["status"])

    def test_parts_are_private_and_a_different_membership_cannot_finish_or_read_them(self):
        group = self.create()
        joined = self.join(group, self.alice)
        draft = self.store.stage(self.alice, group, "confidential", ident(601),
                                 membership_id=joined["membership_id"])
        self.assertEqual(draft["status"], "known")
        self.assertNotIn("confidential", str(self.store.lookup(self.alice, ident(601))))
        self.assertEqual("rejected", self.store.publish(self.human, ident(601), ident(602))["status"])
        self.assertEqual([], self.store.history(self.human, group)["result"]["messages"])
        self.store.manage_group(self.human, group, "remove", ident(603), member_id=self.alice)
        self.join(group, self.alice, operation=604)
        self.assertEqual("membership_conflict", self.store.publish(self.alice, ident(601), ident(606))["reason"])
        self.assertEqual([], self.store.history(self.human, group)["result"]["messages"])
        self.now += 168 * 3600 * 10**9
        self.store.maintenance()
        with self.store._database() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM message_parts").fetchone()[0], 0)

    def test_frame_limits_preserve_bodies_and_scope_other_targets_wake_details(self):
        group = self.create()
        self.join(group, self.alice)
        self.join(group, self.bob, operation=202)
        body = "\u6d4b" * 2000
        sent = self.send(group, body, mentions=[self.alice, self.bob])["result"]
        for wake in sent["wakes"]:
            self.store.claim_wake(sent["message_id"], wake["operation_id"])
            self.store.mark_wake(sent["message_id"], "refused", reason="account_busy", operation_id=wake["operation_id"])
        human = self.store.history(self.human, group)
        member = self.store.history(self.alice, group)
        self.assertEqual(body, human["result"]["messages"][0]["body"])
        self.assertEqual(2, len(human["result"]["messages"][0]["wakes"]))
        self.assertEqual([self.alice], [wake["member_id"] for wake in member["result"]["messages"][0]["wakes"]])
        self.assertNotIn("operation_id", member["result"]["messages"][0]["wakes"][0])
        self.assertLessEqual(len(json.dumps(human, ensure_ascii=True, separators=(",", ":")).encode("ascii")), 24000)
        crowded = self.send(group, "\x01" * 2700, operation=501, mentions=[ident(number) for number in range(1000, 1032)])
        self.assertEqual("known", crowded["status"], crowded)
        self.assertEqual(len(crowded["result"]["wakes"]), 32)
        self.assertEqual(self.store.history(self.human, group)["result"]["messages"][-1]["message_id"],
                         crowded["result"]["message_id"])

    def test_expired_original_does_not_expose_title_behind_a_cleanup_backlog(self):
        for i in range(64):
            group = self.create(operation=700 + i)
        self.now += 168 * 3600 * 10**9
        for answer in (self.store.lookup(self.human, ident(763)),
                       self.store.create_group(self.human, "Research group", ident(763))):
            self.assertNotIn("title", answer["result"])
            self.assertTrue(answer["result"]["expired"])
            self.assertEqual(answer["result"]["conversation_id"], group)

    def test_invalid_exit_requests_cannot_consume_closeout_space(self):
        group = self.create()
        self.join(group, self.alice)
        self.store.disk_free = lambda: 0
        def count():
            return self.store.snapshot_usage(self.human)["result"]["physical"]["receipt_count"]
        initial = count()
        for i in range(4):
            self.assertEqual(self.store.respond_invitation(
                self.bob, ident(404), "decline", ident(300 + i))["status"], "rejected")
            self.assertEqual(self.store.manage_group(
                self.bob, group, "leave", ident(400 + i))["status"], "rejected")
            self.assertEqual(self.store.manage_group(
                self.human, group, "demote", ident(500 + i), member_id=self.alice)["status"], "rejected")
        self.assertEqual(count(), initial)
        self.assertEqual(self.store.manage_group(self.alice, group, "leave", ident(678))["status"], "known")
        self.assertEqual(count(), initial + 1)

    def test_storage_pressure_protects_departure_decline_removal_and_closure(self):
        group = self.create()
        self.join(group, self.bob, operation=301)
        second = self.create(operation=410)
        self.join(second, self.bob, operation=411)
        invitation = self.invite(group, self.alice)
        self.store.disk_free = lambda: 260 << 20
        response = self.store.respond_invitation(self.alice, invitation, "accept", ident(201))
        self.assertEqual("rejected", response["status"])
        self.assertEqual("history_physical_capacity_unavailable", response["reason"])
        self.assertEqual("rejected", self.store.group(self.alice, group)["status"])
        self.assertEqual(1, len(self.store.invitations(self.alice)["result"]["invitations"]))
        self.assertEqual("declined", self.store.respond_invitation(
            self.alice, invitation, "decline", ident(202))["result"]["state"])
        self.assertEqual("known", self.store.manage_group(self.bob, group, "leave", ident(203))["status"])
        self.assertEqual("known", self.store.manage_group(
            self.human, second, "remove", ident(204), member_id=self.bob)["status"])
        self.assertEqual("known", self.store.manage_group(self.human, group, "close", ident(205))["status"])
        self.assertEqual("rejected", self.store.group(self.bob, second)["status"])
        self.assertEqual("closed", self.store.group(self.human, group)["result"]["state"])


if __name__ == "__main__":
    unittest.main()
