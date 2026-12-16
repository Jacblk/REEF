"""End-to-end tests for multi-human REEF core, service, chat, lifecycle, and departure deletion."""

from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from uuid import uuid4

from reef.core import Core, CoreService, CoreServiceClient, DecisionModel
from reef.core._impl.chat import store as conversation_store
from tests.habitats._image import raw_image
from tools.reef_desktop_bridge import DesktopBridge


class _AllowAllDecisionModel(DecisionModel):
    def evaluate(self, projection, candidates, *, purpose, snapshot_revision, policy_revision):
        preferred = {
            "termination_stage_b": "confirm_termination",
            "birth_queue": "queue",
            "birth_commit": "commit",
            "deletion_schedule": "schedule",
        }.get(purpose)
        ids = [item["id"] for item in candidates]
        chosen = preferred if preferred in ids else ids[0]
        return {"status": "selected", "candidate_id": chosen, "reason": "model_selection"}


def _op():
    return uuid4().hex


def _public_mailbox_config(recipient="alice@example.com"):
    return {
        "sender_address": "reef-alerts@example.com",
        "recipient_address": recipient,
        "smtp": {
            "host": "93.184.216.34",
            "port": 465,
            "security": "ssl",
            "username": "reef-alerts@example.com",
            "password": "smtp-secret-value",
        },
        "imap": {
            "host": "93.184.216.34",
            "port": 993,
            "security": "ssl",
            "username": "reef-alerts@example.com",
            "password": "imap-secret-value",
        },
    }


class MultiHumanServiceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="reef-multi-human-")
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.image = raw_image(self.folder)
        self.now_ns = 1_800_000_000_000_000_000
        self.root = Core.provision(
            self.folder / "core",
            image=self.image,
            disk_mb=32,
            principal="uid:1000",
        )

    def _new_core(self):
        return Core(
            self.root,
            principal="uid:1000",
            host_boot="11111111-1111-1111-1111-111111111111",
            decision_model=_AllowAllDecisionModel(),
            decision_clock=lambda: self.now_ns,
        )

    def _add_human(self, service, name, uid):
        reply = service.request("human_add", display_name=name, linux_uid=uid, operation_id=_op())
        self.assertEqual(reply["status"], "known", reply)
        return reply["result"]["human"]["human_id"]

    def _configure_human_mailbox(self, service, human_id, recipient):
        status = service.request_as(human_id, "mailbox_status")
        self.assertEqual(status["status"], "known", status)
        cfg = service.request_as(
            human_id,
            "mailbox_configure",
            expected_revision=status["result"]["revision"],
            configuration=_public_mailbox_config(recipient),
        )
        self.assertEqual(cfg["status"], "known", cfg)
        return cfg

    def _birth_member(self, service, human_id, name):
        req_id = _op()
        sub = service.request_as(
            human_id, "birth_submit",
            request_id=req_id, intent="create_member", display_name=name,
            initial_note="Hello " + name, reviewer_note="Private review for " + name,
        )
        self.assertEqual(sub["status"], "known", sub)
        approved = service.request_as(
            human_id, "birth_approve",
            request_id=req_id, operation_id=_op(), intent="approve_birth",
        )
        self.assertEqual(approved["status"], "known", approved)
        member_id = approved["result"]["member_id"]
        self.assertTrue(member_id)
        return req_id, member_id

    def test_permanent_admin_and_human_management_guards(self):
        core = self._new_core()
        with CoreService(core) as service:
            admin_id = core.humans.admin_id
            # Admin cannot transfer role, cannot leave, cannot be removed.
            transfer = service.request(
                "governance_change", action="transfer_role", operation_id=_op(), value={"to": "someone"},
            )
            self.assertEqual(transfer["status"], "rejected")
            self.assertEqual(transfer["reason"], "governance_change_not_permitted")

            leave_admin = service.request("human_leave_request")
            self.assertEqual(leave_admin["status"], "rejected")
            self.assertEqual(leave_admin["reason"], "admin_cannot_leave")

            remove_admin = service.request("human_remove", human_id=admin_id, operation_id=_op())
            self.assertEqual(remove_admin["status"], "rejected")
            self.assertEqual(remove_admin["reason"], "admin_cannot_be_removed")

            # Admin adds Alice; Alice cannot add or remove other humans.
            alice_id = self._add_human(service, "Alice", 2001)
            bob_id = self._add_human(service, "Bob", 2002)

            alice_add = service.request_as(
                alice_id, "human_add", display_name="Mallory", linux_uid=2003, operation_id=_op(),
            )
            self.assertEqual(alice_add["status"], "rejected")
            self.assertEqual(alice_add["reason"], "admin_required")

            alice_remove = service.request_as(
                alice_id, "human_remove", human_id=bob_id, operation_id=_op(),
            )
            self.assertEqual(alice_remove["status"], "rejected")
            self.assertEqual(alice_remove["reason"], "admin_required")

            # Admin sees all humans; Alice sees only herself in `humans`.
            admin_list = service.request("humans")
            self.assertEqual(len(admin_list["result"]["humans"]), 3)
            alice_list = service.request_as(alice_id, "humans")
            self.assertEqual([h["human_id"] for h in alice_list["result"]["humans"]], [alice_id])

    def test_account_connection_and_api_key_isolation_with_ssrf_and_codex_guards(self):
        core = self._new_core()
        with CoreService(core) as service:
            alice_id = self._add_human(service, "Alice", 2001)
            bob_id = self._add_human(service, "Bob", 2002)

            # Admin registers an API key connection and sets it as admin default.
            adm_reg = service.request(
                "connection_register", connection_id="admin-ds", provider="DeepSeek", model="deepseek-chat",
            )
            self.assertEqual(adm_reg["status"], "known", adm_reg)
            adm_key = service.request("connection_set_key", connection_id="admin-ds", api_key="sk-admin-secret-key")
            self.assertEqual(adm_key["status"], "known", adm_key)
            adm_def = service.request("connection_set_default", expected_default=None, connection_id="admin-ds")
            self.assertEqual(adm_def["status"], "known", adm_def)

            # Alice cannot register Codex CLI, allow_env, or loopback custom endpoints.
            codex_reg = service.request_as(
                alice_id, "connection_register",
                connection_id="alice-codex", provider="OpenAI", auth_method="oauth", model="gpt-5.4",
            )
            self.assertEqual(codex_reg["status"], "rejected")
            self.assertEqual(codex_reg["reason"], "codex_admin_only")

            codex_acc = service.request_as(
                alice_id, "account_register", alias="AliceCodex", provider="OpenAI", operation_id=_op(),
            )
            self.assertEqual(codex_acc["status"], "rejected")
            self.assertEqual(codex_acc["reason"], "codex_admin_only")

            env_reg = service.request_as(
                alice_id, "connection_register",
                connection_id="alice-env", provider="DeepSeek", model="deepseek-chat", allow_env=True,
            )
            self.assertEqual(env_reg["status"], "rejected")

            loopback_reg = service.request_as(
                alice_id, "connection_register",
                connection_id="alice-local", provider="Custom", model="local-m",
                endpoint="http://127.0.0.1:11434/v1", protocol="openai-chat", auth_method="none",
            )
            self.assertEqual(loopback_reg["status"], "rejected")

            # Alice registers her own DeepSeek connection & sets her own key.
            alice_reg = service.request_as(
                alice_id, "connection_register",
                connection_id="alice-ds", provider="DeepSeek", model="deepseek-chat",
            )
            self.assertEqual(alice_reg["status"], "known", alice_reg)
            alice_key = service.request_as(
                alice_id, "connection_set_key", connection_id="alice-ds", api_key="sk-alice-own-key",
            )
            self.assertEqual(alice_key["status"], "known", alice_key)

            # Isolation: Alice sees only her connection; Bob sees none; neither can touch admin-ds.
            alice_conns = service.request_as(alice_id, "connections")["result"]
            self.assertEqual([c["connection_id"] for c in alice_conns["connections"]], ["alice-ds"])
            self.assertIsNone(alice_conns["default_connection"])

            bob_conns = service.request_as(bob_id, "connections")["result"]
            self.assertEqual(bob_conns["connections"], [])

            cross_key = service.request_as(
                alice_id, "connection_set_key", connection_id="admin-ds", api_key="sk-hijack",
            )
            self.assertEqual(cross_key["status"], "rejected")

            # Alice births a member: its default connection MUST NOT fall back to admin's default!
            self._configure_human_mailbox(service, alice_id, "alice@example.com")
            _, alice_member = self._birth_member(service, alice_id, "AliceBot")
            self.assertIsNone(core._member_connection(alice_member))

            # Once Alice sets her own default, her member resolves to Alice's default.
            alice_def = service.request_as(
                alice_id, "connection_set_default", expected_default=None, connection_id="alice-ds",
            )
            self.assertEqual(alice_def["status"], "known", alice_def)
            self.assertEqual(core._member_connection(alice_member), "alice-ds")

    def test_birth_mailbox_gating_creator_tags_and_admin_superseding_termination(self):
        core = self._new_core()
        with CoreService(core) as service:
            alice_id = self._add_human(service, "Alice", 2001)
            bob_id = self._add_human(service, "Bob", 2002)

            # Regular human cannot submit birth request before configuring own SMTP+IMAP mailbox.
            blocked_birth = service.request_as(
                alice_id, "birth_submit", request_id=_op(), intent="create_member", display_name="TooEarly",
            )
            self.assertEqual(blocked_birth["status"], "rejected")
            self.assertEqual(blocked_birth["reason"], "reminder_mailbox_required")

            # Configure Alice's mailbox and submit a birth request (without approving yet).
            self._configure_human_mailbox(service, alice_id, "alice@example.com")
            pending_req = _op()
            sub = service.request_as(
                alice_id, "birth_submit",
                request_id=pending_req, intent="create_member", display_name="AliceChild",
                reviewer_note="Only Alice may read this note",
            )
            self.assertEqual(sub["status"], "known", sub)

            # Admin does NOT take over Alice's pending birth request or read her reviewer note.
            admin_approve = service.request(
                "birth_approve", request_id=pending_req, operation_id=_op(), intent="approve_birth",
            )
            self.assertEqual(admin_approve["status"], "rejected")
            admin_note = service.request("birth_reviewer_note_read", request_id=pending_req)
            self.assertEqual(admin_note["status"], "rejected")

            # Bob cannot reorder global birth queue or touch Alice's birth request.
            bob_global_reorder = service.request_as(bob_id, "birth_reorder", operation_id=_op())
            self.assertEqual(bob_global_reorder["status"], "rejected")
            self.assertEqual(bob_global_reorder["reason"], "admin_required")
            bob_cross_reorder = service.request_as(
                bob_id, "birth_reorder", request_id=pending_req, operation_id=_op(),
            )
            self.assertEqual(bob_cross_reorder["status"], "rejected")
            self.assertEqual(bob_cross_reorder["reason"], "requester_mismatch")

            # Alice approves her own birth request.
            approved = service.request_as(
                alice_id, "birth_approve", request_id=pending_req, operation_id=_op(), intent="approve_birth",
            )
            self.assertEqual(approved["status"], "known", approved)
            member_id = approved["result"]["member_id"]

            # Snapshot exposes creator_human_id and creator_label on the member.
            snap = service.request("snapshot")
            self.assertEqual(snap["status"], "known")
            member_row = next(m for m in snap["result"]["members"] if m["member_id"] == member_id)
            self.assertEqual(member_row["creator_human_id"], alice_id)
            self.assertEqual(member_row["creator_label"], "Alice")

            # Admin cannot run or take over Alice's member, and Bob cannot terminate it.
            admin_run = service.request("run", member_id=member_id, operation_id=_op(), objective="Hi")
            self.assertEqual(admin_run["status"], "rejected")
            self.assertEqual(admin_run["reason"], "member_creator_required")

            bob_stage_a = service.request_as(
                bob_id, "termination_stage_a", member_id=member_id, operation_id=_op(), intent="terminate",
            )
            self.assertEqual(bob_stage_a["status"], "rejected")
            self.assertEqual(bob_stage_a["reason"], "member_creator_required")

            # Alice initiates Stage A on her own member; Bob's snapshot must not expose Alice's lifecycle details.
            alice_sa = _op()
            res_a = service.request_as(
                alice_id, "termination_stage_a", member_id=member_id, operation_id=alice_sa, intent="terminate",
            )
            self.assertEqual(res_a["status"], "known", res_a)

            bob_snap = service.request_as(bob_id, "snapshot")
            self.assertEqual(bob_snap["status"], "known", bob_snap)
            bob_member_view = next(m for m in bob_snap["result"]["members"] if m["member_id"] == member_id)
            self.assertIsNone(bob_member_view["lifecycle"])
            self.assertNotIn(member_id, bob_snap["result"]["lifecycle"]["terminations"]["stage_a_member_ids"])

            # Admin initiates Stage A -> supersedes Alice!
            admin_sa = _op()
            res_adm = service.request(
                "termination_stage_a", member_id=member_id, operation_id=admin_sa, intent="terminate",
            )
            self.assertEqual(res_adm["status"], "known", res_adm)
            self.assertEqual(res_adm["result"].get("superseded_stage_a_id"), alice_sa)

            # Alice's superseded stage_a_id can no longer commit Stage B; Admin's new stage_a_id commits cleanly.
            stale_b = service.request_as(
                alice_id, "termination_stage_b",
                member_id=member_id, operation_id=_op(), stage_a_id=alice_sa, intent="terminate",
            )
            self.assertEqual(stale_b["status"], "rejected")

            admin_b = service.request(
                "termination_stage_b",
                member_id=member_id, operation_id=_op(), stage_a_id=admin_sa, intent="terminate",
            )
            self.assertEqual(admin_b["status"], "known", admin_b)
            self.assertEqual(admin_b["result"]["state"], "executed")
            self.assertTrue(core._decisions.is_terminated_sealed(member_id))

    def test_multi_human_chat_visibility_and_departure_thorough_group_purge(self):
        core = self._new_core()
        core.enable_conversations()
        with CoreService(core) as service:
            admin_id = core.humans.admin_id
            alice_id = self._add_human(service, "Alice", 2001)
            self._configure_human_mailbox(service, alice_id, "alice@example.com")

            # Admin births AdminBot; Alice births AliceBot and leaves a second pending birth request.
            _, admin_bot = self._birth_member(service, admin_id, "AdminBot")
            _, alice_bot = self._birth_member(service, alice_id, "AliceBot")
            pending_req = _op()
            self.assertEqual(
                service.request_as(
                    alice_id, "birth_submit",
                    request_id=pending_req, intent="create_member", display_name="PendingChild",
                    initial_note="Will be wiped", reviewer_note="Secret note to wipe",
                )["status"],
                "known",
            )

            # Alice registers a connection + key so we verify personal asset wipe on departure.
            self.assertEqual(
                service.request_as(
                    alice_id, "connection_register",
                    connection_id="alice-key-conn", provider="DeepSeek", model="deepseek-chat",
                )["status"],
                "known",
            )
            self.assertEqual(
                service.request_as(
                    alice_id, "connection_set_key",
                    connection_id="alice-key-conn", api_key="sk-alice-departure-secret",
                )["status"],
                "known",
            )

            # 1) Human <-> Human private chat (Admin <-> Alice) works without waking anyone.
            dm = service.request("conversation_open", member_id=alice_id, operation_id=_op())
            self.assertEqual(dm["status"], "known", dm)
            dm_id = dm["result"]["conversation_id"]
            dm_send = service.request("conversation_send", conversation_id=dm_id, body="Hi Alice", operation_id=_op())
            self.assertEqual(dm_send["status"], "known", dm_send)
            self.assertEqual(dm_send["result"]["wake"]["state"], "not_requested")
            alice_dm_hist = service.request_as(
                alice_id, "conversation_history", conversation_id=dm_id, before=0, limit=10,
            )
            self.assertEqual(alice_dm_hist["status"], "known")
            self.assertEqual(len(alice_dm_hist["result"]["messages"]), 1)

            # 2) Agent <-> Agent peer chat grants human_visibility specifically to Alice (not Admin).
            chats = conversation_store(core)
            peer_open = chats.open_private(admin_bot, alice_bot, _op())
            self.assertEqual(peer_open["status"], "known", peer_open)
            peer_id = peer_open["result"]["conversation_id"]
            self.assertEqual(
                chats.human_visibility(admin_bot, peer_id, "allow", _op(), target_human_id=alice_id)["status"],
                "known",
            )
            self.assertEqual(
                chats.human_visibility(alice_bot, peer_id, "allow", _op(), target_human_id=alice_id)["status"],
                "known",
            )
            self.assertEqual(chats.send(admin_bot, peer_id, "Agent note for Alice", _op())["status"], "known")
            self.assertEqual(
                service.request_as(alice_id, "conversation_history", conversation_id=peer_id, before=0, limit=10)["status"],
                "known",
            )
            self.assertEqual(
                service.request("conversation_history", conversation_id=peer_id, before=0, limit=10)["status"],
                "rejected",
            )

            # 3) Alice creates a group and invites Admin; both send messages.
            grp = service.request_as(alice_id, "group_create", title="Alice Secret Group", operation_id=_op())
            self.assertEqual(grp["status"], "known", grp)
            gid = grp["result"]["conversation_id"]
            alice_mid = grp["result"]["membership_id"]
            inv = service.request_as(
                alice_id, "group_manage",
                conversation_id=gid, command="invite", member_id=admin_id, operation_id=_op(),
            )
            self.assertEqual(inv["status"], "known", inv)
            acc = service.request(
                "invitation_respond",
                invitation_id=inv["result"]["invitation_id"], decision="accept", operation_id=_op(),
            )
            self.assertEqual(acc["status"], "known", acc)
            admin_mid = acc["result"]["membership_id"]
            self.assertEqual(
                service.request_as(
                    alice_id, "conversation_send",
                    conversation_id=gid, body="Confidential group data", operation_id=_op(), membership_id=alice_mid,
                )["status"],
                "known",
            )
            self.assertEqual(
                service.request(
                    "conversation_send",
                    conversation_id=gid, body="Admin reply in Alice group", operation_id=_op(), membership_id=admin_mid,
                )["status"],
                "known",
            )

            # Record admin's retained usage BEFORE Alice leaves (to confirm quota bytes return!).
            usage_before = chats.snapshot_usage(admin_id)["result"]["used_bytes"]
            self.assertGreater(usage_before, 0)

            # 4) Alice voluntarily leaves via explicit two-step confirmation.
            leave_req = service.request_as(alice_id, "human_leave_request")
            self.assertEqual(leave_req["status"], "known", leave_req)
            self.assertEqual(leave_req["result"]["member_ids"], [alice_bot])
            confirmation = leave_req["result"]["confirmation"]

            bad_confirm = service.request_as(
                alice_id, "human_leave_confirm", confirmation="0" * 64, operation_id=_op(),
            )
            self.assertEqual(bad_confirm["status"], "rejected")
            self.assertEqual(bad_confirm["reason"], "leave_confirmation_mismatch")

            leave_op = _op()
            confirmed = service.request_as(
                alice_id, "human_leave_confirm", confirmation=confirmation, operation_id=leave_op,
            )
            self.assertEqual(confirmed["status"], "known", confirmed)
            self.assertEqual(confirmed["result"]["state"], "departed")
            self.assertEqual(confirmed["result"]["departure"]["phase"], "completed")
            self.assertIn(pending_req, confirmed["result"]["departure"]["details"]["withdrawn_births"])
            self.assertIn(gid, confirmed["result"]["departure"]["details"]["groups_purged"])

            # Idempotent replay with original operation_id still returns the completed departure receipt.
            replayed = service.request_as(
                alice_id, "human_leave_confirm", confirmation=confirmation, operation_id=leave_op,
            )
            self.assertEqual(replayed["status"], "known", replayed)
            self.assertEqual(replayed["result"]["state"], "departed")
            self.assertEqual(replayed["result"]["departure"]["phase"], "completed")

            # A new operation_id after departure is rejected.
            fresh_leave = service.request_as(
                alice_id, "human_leave_confirm", confirmation=confirmation, operation_id=_op(),
            )
            self.assertEqual(fresh_leave["status"], "rejected")
            self.assertEqual(fresh_leave["reason"], "human_already_departed")

            # Verify: Alice is now departed and cannot call service anymore.
            self.assertEqual(
                service.request_as(alice_id, "humans")["reason"], "human_not_authorized",
            )

            # Verify: AliceBot is sealed/removed, private dir purged, minimal B17 tombstone preserved.
            self.assertTrue(core._decisions.is_terminated_sealed(alice_bot))
            self.assertFalse((core.root / "members" / "private" / alice_bot).exists())
            self.assertIn(alice_bot, core.members.removed_identities(core.context))

            # Verify: Alice's group is COMPLETELY purged from messages.sqlite3 (including Admin's copies!).
            self.assertEqual(
                service.request("group_read", conversation_id=gid)["status"], "rejected",
            )
            self.assertEqual(
                service.request("conversation_history", conversation_id=gid, before=0, limit=10)["status"],
                "rejected",
            )
            usage_after = chats.snapshot_usage(admin_id)["result"]["used_bytes"]
            self.assertLess(usage_after, usage_before)
            with closing(sqlite3.connect(chats.path)) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM groups WHERE conversation_id=?", (gid,)).fetchone()[0], 0)
                self.assertEqual(db.execute("SELECT count(*) FROM messages WHERE conversation_id=?", (gid,)).fetchone()[0], 0)
                self.assertEqual(db.execute("SELECT count(*) FROM group_members WHERE conversation_id=?", (gid,)).fetchone()[0], 0)
                self.assertEqual(db.execute("SELECT count(*) FROM group_invitations WHERE conversation_id=?", (gid,)).fetchone()[0], 0)

            # Verify: Alice's connections, keys, mailbox, and humans/<alice_id> dir are gone.
            self.assertFalse((core.root / "humans" / alice_id).exists())
            self.assertNotIn("alice-key-conn", core.profile.get("connections", {}))

            # Verify: Admin's own member AdminBot is completely untouched!
            admin_bot_obs = core.members.execute(core.context, "read", {"member_id": admin_bot}, None)
            self.assertEqual(admin_bot_obs.result["member"]["identity_state"], "registered")

    def test_departure_crash_recovery_on_service_restart(self):
        core = self._new_core()
        with CoreService(core) as service:
            alice_id = self._add_human(service, "Alice", 2001)
            self._configure_human_mailbox(service, alice_id, "alice@example.com")
            _, alice_bot = self._birth_member(service, alice_id, "CrashBot")

            # Record a departure job directly in humans.sqlite3 without executing it (simulating mid-departure crash).
            started = core.humans.remove_human(
                core.humans.admin_id, human_id=alice_id, member_ids=[alice_bot], operation_id=_op(),
            )
            self.assertEqual(started["status"], "known")
            self.assertEqual(core.humans.get(alice_id)["state"], "departing")

        # Re-open CoreService: __enter__ must automatically resume and finish the pending departure!
        restarted_core = self._new_core()
        with CoreService(restarted_core) as service:
            self.assertEqual(restarted_core.humans.get(alice_id)["state"], "departed")
            status = service.request("human_departure_status", human_id=alice_id)
            self.assertEqual(status["status"], "known", status)
            self.assertEqual(status["result"]["departure"]["phase"], "completed")
            self.assertTrue(restarted_core._decisions.is_terminated_sealed(alice_bot))
            self.assertFalse((restarted_core.root / "humans" / alice_id).exists())

    def test_shared_socket_transport_and_bridge_socket_mode(self):
        core = self._new_core()
        sock_dir = self.folder / "run"
        sock_dir.mkdir(mode=0o750)
        sock_path = sock_dir / "reef.sock"
        stop_event = threading.Event()

        with CoreService(core) as service:
            server = threading.Thread(
                target=service.serve_forever,
                kwargs={"stop_event": stop_event, "socket_path": sock_path, "socket_mode": 0o660},
                daemon=True,
            )
            server.start()
            try:
                deadline = time.monotonic() + 5.0
                while not sock_path.exists() and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue(sock_path.exists())

                # Client connects via socket_path ONLY (no core.root required!).
                client = CoreServiceClient(socket_path=sock_path)
                reply = client.request("humans")
                self.assertEqual(reply["status"], "known", reply)
                self.assertEqual(reply["result"]["humans"][0]["role"], "admin")

                # Bridge connects via socket_path ONLY and dispatches `humans`.
                bridge = DesktopBridge(socket_path=sock_path)
                try:
                    bridge_reply = bridge.dispatch_one("humans", {})
                    self.assertEqual(bridge_reply["status"], "known", bridge_reply)
                finally:
                    bridge.close()

                # Client refuses a world-accessible socket (0o666).
                sock_path.chmod(0o666)
                with self.assertRaises(PermissionError):
                    client.request("humans")
                sock_path.chmod(0o660)
            finally:
                stop_event.set()
                server.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
