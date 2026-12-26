"""End-to-end tests for multi-human REEF core, service, chat, lifecycle, and departure deletion."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from functools import partial
import os
from pathlib import Path
import socket
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef._foundation import unix_socket_address
from reef.core import Core, CoreService, CoreServiceClient, DecisionModel
from reef.core._impl.chat import store as conversation_store
from tests.habitats._image import raw_image
from tools.reef_desktop_bridge import DesktopBridge
from tests.tools.test_reef_accounts import AccountBroker, FakeLinux


_requires_control_transport = unittest.skipUnless(
    sys.platform.startswith("linux") and hasattr(socket, "SO_PEERCRED")
    and hasattr(os, "geteuid") and os.geteuid() != 0,
    "Requires the production non-root Linux same-UID socket transport",
)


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

    def _new_core(self, root=None):
        return Core(
            self.root if root is None else root,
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

    def test_departure_and_direct_control_release_the_admission_deadline_after_commit(self):
        from reef._foundation import sqlite_busy_timeout
        from reef.core._impl import domain_receipts

        core = self._new_core()
        observed = []

        def settlement(*args):
            observed.append((domain_receipts.settling(), sqlite_busy_timeout(5)))
            return {"phase": "purging_members"}

        with CoreService(core) as service:
            alice = self._add_human(service, "Alice", 2001)
            bob = self._add_human(service, "Bob", 2002)
            self._configure_human_mailbox(service, alice, "alice@example.com")
            _, member = self._birth_member(service, alice, "Personal")
            with patch.object(core._decisions, "_interrupt", side_effect=settlement):
                held = service.request_as(alice, "lifecycle_control", member_id=member, operation_id=_op(),
                    action="suspend", scope="member_execution", reason="Pause", expires_at_ns=self.now_ns + 60_000_000_000)
                self.assertEqual(held["status"], "known", held)
            with patch.object(core, "execute_departure", side_effect=settlement):
                preview = service.request("human_remove_preview", human_id=bob)["result"]
                removed = service.request("human_remove", human_id=bob, operation_id=_op(),
                                          confirmation=preview["confirmation"])
                self.assertEqual(removed["status"], "known", removed)
                leave = service.request_as(alice, "human_leave_request")["result"]
                confirm = dict(confirmation=leave["confirmation"], operation_id=_op())
                for _ in range(2):
                    left = service.request_as(alice, "human_leave_confirm", **confirm)
                    self.assertEqual(left["status"], "known", left)
                    self.assertEqual(service.request_as(alice, "humans")["reason"], "human_not_authorized")
            self.assertEqual(observed, [(True, 5)] * 4)

    def test_managed_account_wait_does_not_block_an_unrelated_member_creation(self):
        core = self._new_core()
        entered, release = threading.Event(), threading.Event()

        def broker(*args, **kwargs):
            entered.set()
            self.assertTrue(release.wait(8))
            return {"status": "unknown", "result": None, "reason": "broker_wait"}

        with CoreService(core) as service, ThreadPoolExecutor(max_workers=2) as workers:
            service.request("connection_register", connection_id="shared", provider="DeepSeek", model="deepseek-chat")
            with patch.object(core.access, "host", side_effect=broker):
                pending = workers.submit(service.request, "human_provision", display_name="Alice",
                                         login_name="alice", operation_id=_op())
                try:
                    self.assertTrue(entered.wait(3))
                    created = service._dispatch(core.humans.admin_id, "member_create",
                        dict(display_name="Operator", initial_note="Hello", connection_id="shared", operation_id=_op()),
                        time.monotonic() + 1.5)
                    self.assertEqual(created["status"], "known", created)
                finally:
                    release.set()
                self.assertEqual(pending.result()["status"], "unknown")

    def test_slow_habitat_and_chat_reads_do_not_hold_the_service_lock(self):
        core = self._new_core()
        with CoreService(core) as service, ThreadPoolExecutor(max_workers=1) as workers:
            for action, args, target in (("habitat", {"member_id": _op()}, "execute"),
                                         ("conversations", {"cursor": ""}, "chat")):
                entered, release = threading.Event(), threading.Event()

                def blocked(*args, **kwargs):
                    entered.set()
                    self.assertTrue(release.wait(8))
                    return {"status": "unknown", "result": None, "reason": "unavailable"}

                intercept = (patch.object(core, target, side_effect=blocked) if target == "execute" else
                             patch("reef.core._impl.chat.handle", side_effect=blocked))
                with self.subTest(action=action), intercept:
                    pending = workers.submit(service.request, action, **args)
                    try:
                        self.assertTrue(entered.wait(3))
                        result = service._dispatch(core.humans.admin_id, "humans", {}, time.monotonic() + 1)
                        self.assertEqual(result["status"], "known", result)
                    finally:
                        release.set()
                    self.assertEqual(pending.result()["status"], "unknown")

    def test_id_only_recovery_of_decisions_and_people_is_owner_scoped_and_redacted(self):
        core = self._new_core()
        registration, request_id, approval, control = _op(), _op(), _op(), _op()
        with CoreService(core) as service:
            alice = service.request("human_add", display_name="Private Alice", linux_uid=2001,
                                    operation_id=registration)["result"]["human"]["human_id"]
            bob = self._add_human(service, "Bob", 2002)
            self._configure_human_mailbox(service, alice, "alice@example.com")
            call = partial(service.request_as, alice)
            call("birth_submit", request_id=request_id, intent="create_member", initial_note="Private seed")
            member = call("birth_approve", request_id=request_id, operation_id=approval)["result"]["member_id"]
            held = call("lifecycle_control", member_id=member, operation_id=control, action="suspend",
                        scope="member_execution", reason="Private action", expires_at_ns=self.now_ns + 60_000_000_000)
            self.assertEqual(held["status"], "known", held)
        with CoreService(self._new_core()) as service:
            for actor, action, op in ((core.humans.admin_id, "human_add", registration),
                                      (alice, "birth_approve", approval), (alice, "lifecycle_control", control)):
                original = service.request_as(actor, "lookup", operation_id=op)
                self.assertEqual(original["status"], "known", original)
                self.assertEqual(original["result"]["state"], "settled")
                self.assertEqual(original["result"]["action"], action)
                self.assertEqual(original["result"]["actor_id"], actor)
                if op == control:
                    self.assertEqual(original["result"]["outcome"]["control_action"], "suspend")
                elif op == approval:
                    self.assertEqual(original["result"]["outcome"]["request_id"], request_id)
                self.assertNotIn("Private", str(original))
                self.assertNotIn("initial_password", str(original))
                self.assertEqual(service.request_as(bob, "lookup", operation_id=op)["reason"], "operation_not_found")

    def test_own_model_catalog_and_policies_preserve_other_routes_and_reject_stale_edits(self):
        core = self._new_core()
        with CoreService(core) as service:
            alice = self._add_human(service, "Alice", 2001)
            call = partial(service.request_as, alice)
            for login, key in ((call, "personal"), (service.request, "shared")):
                result = login("connection_register", connection_id=key, provider="DeepSeek", model="deepseek-chat")
                self.assertEqual(result["status"], "known", result)
            with patch.object(core, "model_access") as access:
                for login, key in ((call, "shared"), (service.request, "personal")):
                    for action in ("connection_models", "connection_policy"):
                        self.assertEqual(login(action, connection_id=key)["status"], "rejected")
                access.assert_not_called()
                access.return_value.catalog.return_value = [{"slug": "alpha", "display_name": "Alpha", "omit": "secret"}]
                listed = call("connection_models", connection_id="personal")
                self.assertEqual(listed["result"], {"models": [{"slug": "alpha", "display_name": "Alpha"}]})
            before = call("connection_policy", connection_id="personal")["result"]
            patch_args = dict(connection_id="personal", expected_revision=before["revision"],
                              kind="request", changes={"max_retries": 0, "total_seconds": None})
            first = call("connection_configure", **patch_args)
            self.assertEqual(first["result"]["request"]["max_retries"], 0)
            self.assertEqual(call("connection_configure", **patch_args)["reason"], "stale_connection_policy")
            adjusted = call("connection_configure", connection_id="personal", kind="manual",
                            expected_revision=first["result"]["revision"], changes={"window": 32000})
            self.assertEqual(adjusted["result"]["context"]["context_window_tokens"], 32000)
            self.assertNotIn("shared", str(adjusted))
            self.assertEqual(service.request("connection_policy", connection_id="shared")["result"]["context"], None)
            self.assertEqual(call("connection_configure", connection_id="personal", kind="request",
                expected_revision=adjusted["result"]["revision"], changes={"actor_human_id": "spoof"})["status"],
                "rejected")
            self.assertEqual(service.request("connection_configure", connection_id="personal",
                kind="disable", changes={}, expected_revision=adjusted["result"]["revision"])["status"], "rejected")

    def test_direct_admin_creation_and_creator_identity_controls_have_scoped_receipts(self):
        core = self._new_core()
        with CoreService(core) as service:
            alice = self._add_human(service, "Alice", 2001)
            call = partial(service.request_as, alice)
            service.request("connection_register", connection_id="admin-ds", provider="DeepSeek", model="deepseek-chat")
            direct = dict(display_name="Operator", initial_note="Private test note", connection_id="admin-ds",
                          operation_id=_op())
            self.assertEqual(call("member_create", **direct)["reason"], "admin_required")
            created = service.request("member_create", **direct)
            self.assertEqual(created["status"], "known", created)
            self.assertEqual(created, service.request("member_create", **direct))
            self.assertNotIn(direct["initial_note"], str(created))
            self.assertEqual(service.request("member_create", **{**direct, "display_name": "other"})["reason"],
                             "operation_conflict")
            self._configure_human_mailbox(service, alice, "alice@example.com")
            _, member = self._birth_member(service, alice, "Personal")
            rename = dict(member_id=member, display_name="New name", operation_id=_op())
            self.assertEqual(service.request("member_rename", **rename)["reason"], "member_creator_required")
            renamed = call("member_rename", **rename)
            self.assertEqual(renamed["status"], "known", renamed)
            self.assertEqual(call("lookup", operation_id=rename["operation_id"])["result"]["state"], "settled")
            self.assertEqual(call("member_remove", member_id=member, confirm_member_id=_op(),
                                  operation_id=_op())["status"], "rejected")
            removed = call("member_remove", member_id=member, confirm_member_id=member, operation_id=_op())
            self.assertEqual(removed["status"], "known", removed)
            self.assertEqual(removed["result"]["identity_state"], "removed")

    def test_leave_preview_includes_owned_groups_and_becomes_stale_on_transfer(self):
        with CoreService(self._new_core()) as service:
            alice = self._add_human(service, "Alice", 2001)
            call = partial(service.request_as, alice)
            first = call("human_leave_request")["result"]
            self.assertEqual(first["group_ids"], [])
            group = call("group_create", title="New group", operation_id=_op())["result"]["conversation_id"]
            stale = call("human_leave_confirm", confirmation=first["confirmation"], operation_id=_op())
            self.assertEqual(stale["reason"], "leave_confirmation_mismatch", stale)
            refreshed = call("human_leave_request")["result"]
            self.assertEqual(refreshed["group_ids"], [group])
            self.assertNotEqual(first["confirmation"], refreshed["confirmation"])

    def test_member_directory_is_personal_and_direct_contact_works_with_an_exact_peer(self):
        core = self._new_core()
        with CoreService(core) as service:
            alice = self._add_human(service, "Alice", 2001)
            bob = self._add_human(service, "Bob", 2002)
            self._configure_human_mailbox(service, alice, "alice@example.com")
            self._configure_human_mailbox(service, bob, "bob@example.com")
            _, a = self._birth_member(service, alice, "Alice bot")
            _, b = self._birth_member(service, bob, "Bob bot")
            session = core.workspace(a, discover=False)
            result = session.execute("conversations", {"version": 1, "action": "directory", "arguments": {}})
            self.assertEqual(result["status"], "known", result)
            self.assertEqual(result["result"]["human_id"], alice)
            self.assertEqual({entry["member_id"] for entry in result["result"]["members"]}, {alice, a})
            for peer in (b, bob):
                reply = session.execute("conversations", {"version": 1, "action": "open_private",
                    "arguments": {"member_id": peer}, "operation_id": _op()})
                self.assertEqual(reply["status"], "known", reply)

    def test_provision_reserves_identity_before_creating_a_linux_user(self):
        linux = FakeLinux()
        broker = AccountBroker(self.folder / "accounts.db", 1000, linux)
        with CoreService(self._new_core(), account_host=partial(broker.call, 1000)) as service:
            op = _op()
            service.request("human_add", display_name="External", linux_uid=2001, operation_id=op)
            result = service.request("human_provision", display_name="Alice", login_name="alice", operation_id=op)
            self.assertEqual(result["reason"], "operation_conflict")
            self.assertNotIn("alice", linux.identities)
            op = _op()
            args = dict(display_name="Alice", login_name="alice", operation_id=op)
            issued = service.request("human_provision", **args)["result"]
            human_id = issued["human"]["human_id"]
            other = {**args, "display_name": "Bob"}
            self.assertEqual(service.request("human_provision", **other)["reason"], "operation_conflict")
            reset = service.request("human_reset_password", human_id=human_id, operation_id=op)
            self.assertEqual(reset["reason"], "operation_conflict")
            self.assertEqual(issued["initial_password"], linux.passwords["alice"])

    def test_account_host_confirmation_survives_a_missing_service_index_without_reissuing(self):
        linux = FakeLinux()
        broker = AccountBroker(self.folder / "accounts.db", 1000, linux)
        host = partial(broker.call, 1000)
        issued, reset, paused, resumed = (_op() for _ in range(4))
        args = dict(display_name="Alice", login_name="alice", operation_id=issued)
        with CoreService(self._new_core(), account_host=host) as service:
            observer = self._add_human(service, "External", 2356)
            with patch.object(service, "_receipts_closed", return_value=True):
                registered = service.request("human_provision", **args)
                self.assertEqual(registered["status"], "known", registered)
                human = registered["result"]["human"]["human_id"]
                for op, action in ((reset, "human_reset_password"), (paused, "human_suspend"),
                                   (resumed, "human_resume")):
                    result = service.request(action, human_id=human, operation_id=op)
                    self.assertEqual(result["status"], "known", result)
            password = linux.passwords["alice"]
        with CoreService(self._new_core(), account_host=host) as service:
            with patch.object(service.core.access, "host", side_effect=AssertionError("Dispatched a host call")):
                for op in (issued, reset, paused, resumed):
                    with self.subTest(operation=op):
                        lookup = service.request("lookup", operation_id=op)
                        self.assertEqual(lookup["status"], "known", lookup)
                        self.assertEqual(lookup["result"]["state"], "settled")
                        self.assertNotIn("alice", str(lookup))
                        self.assertNotIn(password, str(lookup))
                        self.assertNotIn("initial_password", str(lookup))
                        self.assertEqual(service.request_as(observer, "lookup", operation_id=op)["status"], "unknown")
            self.assertEqual(linux.passwords["alice"], password)

    def test_unconfirmed_host_change_conflicts_with_an_unrelated_acknowledgement(self):
        linux = FakeLinux()
        broker = AccountBroker(self.folder / "accounts.db", 1000, linux)
        real = partial(broker.call, 1000)

        def lost(action, **kwargs):
            reply = real(action, **kwargs)
            if action == "prepare":
                return {"status": "unknown", "reason": "account_operation_pending", "result": None}
            return reply

        op = _op()
        with CoreService(self._new_core(), account_host=lost) as service:
            issued = service.request("human_provision", display_name="Alice", login_name="alice", operation_id=op)
            self.assertEqual(issued["status"], "unknown")
            changed = service.request("retained_storage_configure", capacity_bytes=1000000,
                                      alert_remaining_bytes=1000, operation_id=op)
            self.assertEqual(changed["status"], "known", changed)
            self.assertEqual(service.request("lookup", operation_id=op)["status"], "unknown")
            self.assertNotIn("alice", linux.passwords)

    def test_completed_reset_returns_the_only_host_reply_even_if_registry_confirmation_fails(self):
        linux = FakeLinux()
        broker = AccountBroker(self.folder / "accounts.db", 1000, linux)
        host = partial(broker.call, 1000)
        reset = _op()
        with CoreService(self._new_core(), account_host=host) as service:
            issued = service.request("human_provision", display_name="Alice", login_name="alice", operation_id=_op())
            human = issued["result"]["human"]["human_id"]
            with patch.object(service.core.humans, "finish_account_change", side_effect=sqlite3.OperationalError("Full")):
                response = service.request("human_reset_password", human_id=human, operation_id=reset)
            self.assertEqual(response["status"], "known", response.get("reason"))
            self.assertEqual(response["result"]["initial_password"], linux.passwords["alice"])
            self.assertNotEqual(response["result"]["initial_password"], issued["result"]["initial_password"])
            self.assertNotIn(linux.passwords["alice"].encode(), service.core.humans.path.read_bytes())
        with CoreService(self._new_core(), account_host=host) as service:
            with patch.object(service.core.access, "host", side_effect=AssertionError("Repeated host change")):
                receipt = service.request("lookup", operation_id=reset)
                self.assertEqual(receipt["result"]["state"], "settled", receipt)
                self.assertNotIn(linux.passwords["alice"], str(receipt))
                self.assertNotIn("initial_password", str(receipt))

    def test_recover_created_login_after_lost_reservation_without_issuing_a_secret(self):
        linux = FakeLinux()
        broker = AccountBroker(self.folder / "accounts.db", 1000, linux)
        real = partial(broker.call, 1000)
        args = dict(display_name="Alice", login_name="alice", operation_id=_op())

        def lost(action, **kwargs):
            reply = real(action, **kwargs)
            if action == "prepare":
                return {"status": "unknown", "reason": "account_operation_pending", "result": None}
            return reply

        with CoreService(self._new_core(), account_host=lost) as service:
            self.assertEqual(service.request("human_provision", **args)["status"], "unknown")
            self.assertIn("alice", linux.identities)
        with CoreService(self._new_core(), account_host=real) as service:
            self.assertEqual(service.request("humans")["result"]["humans"][-1]["display_name"], "Alice")
            self.assertNotIn("alice", linux.passwords)
            self.assertIsNone(service._resolve_peer_human(3001))
            self.assertEqual(service.request("lookup", operation_id=args["operation_id"])["status"], "unknown")
            issued = service.request("human_provision", **args)["result"]
            self.assertEqual(issued["initial_password"], linux.passwords["alice"])
            self.assertNotIn("initial_password", service.request("human_provision", **args)["result"])
            status = service.request("lookup", operation_id=args["operation_id"])
            self.assertEqual(status["result"]["action"], "human_provision")
            self.assertNotIn(issued["initial_password"], str(status))
            self.assertNotIn("alice", str(status))

    def test_checkpoint_distinguishes_sealing_loss_and_departure_from_registration(self):
        import json
        from reef.core import RecoveryView

        core = self._new_core()
        with CoreService(core) as service:
            owner = self._add_human(service, "Alice", 2001)
            other = self._add_human(service, "Bob", 2002)
            for human in (owner, other):
                self._configure_human_mailbox(service, human, human + "@example.com")
            _, sealed = self._birth_member(service, owner, "Fern")
            _, removed = self._birth_member(service, other, "Pine")
            call = partial(service.request_as, owner)
            call("connection_register", connection_id="personal", provider="DeepSeek", model="deepseek-chat")
            call("connection_set_default", expected_default=None, connection_id="personal")
            original = self.root / "members/private" / sealed / "private.sqlite"
            original.rename(self.folder / "detached")
            loss, stage_a, stage_b = _op(), _op(), _op()
            for command, operation, options in [
                ("state_loss_continue", loss, {}),
                ("termination_stage_a", stage_a, {"intent": "terminate"}),
                ("termination_stage_b", stage_b, {"intent": "terminate", "stage_a_id": stage_a}),
            ]:
                answer = call(command, member_id=sealed, operation_id=operation, **options)
                self.assertEqual(answer["status"], "known", answer)
            leave = service.request_as(other, "human_leave_request")["result"]["confirmation"]
            result = service.request_as(other, "human_leave_confirm", confirmation=leave, operation_id=_op())
            self.assertEqual(result["status"], "known", result)
            bundle = self.folder / "cut"
            exported = service.request("recovery_export_metadata", destination=str(bundle), operation_id=_op())
            self.assertEqual(exported["result"]["state"], "complete", exported)
        manifest = json.loads((bundle / "manifest.json").read_bytes())
        self.assertEqual(manifest["format"], "reef-critical-recovery-v4")
        self.assertEqual(manifest["coverage"]["execution"], "forbidden")
        records = [pair for path in bundle.glob("part-*.json") for pair in json.loads(path.read_bytes())["records"]]
        self.assertIn(["configuration.human_defaults", {"owner_human_id": owner, "connection_id": "personal"}], records)
        self.assertTrue(any(key == "core.resources.retained_obligations" and row["reference"] == sealed
                            for key, row in records))
        for forbidden in ("Private review for", "@example.com", "Hello Fern", "linux_uid", "login_name"):
            self.assertNotIn(forbidden, json.dumps(records))
        target = self.folder / "staged"
        RecoveryView.stage(bundle, target, _op(), expected_digest=exported["result"]["bundle_digest"])
        view = RecoveryView(target, authorize=lambda *args: True)
        self.assertFalse(view.status()["dispatch_enabled"])
        checkpoint = view.member(sealed)["result"]["checkpoint"]
        self.assertEqual(checkpoint["stage"], "sealed")
        self.assertEqual(checkpoint["creator_human_id"], owner)
        self.assertEqual(checkpoint["continuation_state"], "post_total_state_loss")
        self.assertFalse(checkpoint["execution_allowed"])
        departed = view.member(removed)["result"]["checkpoint"]
        self.assertEqual(departed["creator_human_id"], other)
        self.assertEqual(departed["departure"], "purged")
        self.assertFalse(departed["execution_allowed"])
        for operation in (loss, stage_a, stage_b):
            evidence = view.lookup(sealed, operation)["result"]["checkpoint_evidence"]
            self.assertTrue(any(row["evidence"].get("operation_id") == operation and
                                "kind" in row["evidence"] for row in evidence))
            self.assertEqual(view.lookup(removed, operation)["status"], "unknown")

    def test_departure_preview_recovers_creator_after_registration_reply_loss(self):
        core = self._new_core()
        with CoreService(core) as service:
            alice = self._add_human(service, "Alice", 2001)
            self._configure_human_mailbox(service, alice, "alice@example.com")
            call = partial(service.request_as, alice)
            earlier = call("human_leave_request")["result"]["confirmation"]
            request = _op()
            call("birth_submit", request_id=request, intent="create_member", display_name="Fern")
            with patch.object(core.humans, "record_member_creator", side_effect=OSError("Interrupted")):
                lost = call("birth_approve", request_id=request, operation_id=_op())
                self.assertEqual(lost["status"], "unknown", lost)
            member = core.members.lookup(core.context, request).result["member"]["member_id"]
        with CoreService(self._new_core()) as service:
            call = partial(service.request_as, alice)
            preview = call("human_leave_request")["result"]
            self.assertEqual(preview["member_ids"], [member])
            self.assertEqual(service.core.humans.member_creator(member), alice)
            stale = call("human_leave_confirm", confirmation=earlier, operation_id=_op())
            self.assertEqual(stale["reason"], "leave_confirmation_mismatch", stale)
            result = call("human_leave_confirm", confirmation=preview["confirmation"], operation_id=_op())
            self.assertEqual(result["result"]["state"], "departed", result)

    def test_reopen_settles_a_lost_rename_without_repeating_the_change(self):
        core = self._new_core()
        with CoreService(core) as service:
            alice = self._add_human(service, "Alice", 2001)
            self._configure_human_mailbox(service, alice, "alice@example.com")
            _, member = self._birth_member(service, alice, "Fern")
            fields = dict(member_id=member, display_name="Moss", operation_id=_op())

            def lose_reply(point):
                if point == "rename_committed":
                    raise OSError("Reply lost")

            core.members.checkpoint = lose_reply
            service.request_as(alice, "member_rename", **fields)
        with CoreService(self._new_core()) as service:
            call = partial(service.request_as, alice)
            lookup = call("lookup", operation_id=fields["operation_id"])
            self.assertEqual(lookup["result"]["state"], "settled", lookup)
            replay = call("member_rename", **fields)
            self.assertEqual(replay["status"], "known", replay)
            changed = call("member_rename", **{**fields, "display_name": "Oak"})
            self.assertEqual(changed["reason"], "operation_conflict")
            next_name = call("member_rename", member_id=member, display_name="Oak", operation_id=_op())
            self.assertEqual(next_name["status"], "known", next_name)
            self.assertEqual(call("member_rename", **fields), replay)
            self.assertEqual(service.core.execute("members", "read", {"member_id": member})[
                "result"]["member"]["name"], "Oak")

    def test_retirement_keeps_pending_confirmation_and_sealed_authorization_reachable(self):
        with CoreService(self._new_core()) as service:
            alice = self._add_human(service, "Alice", 2001)
            self._configure_human_mailbox(service, alice, "alice@example.com")
            _, member = self._birth_member(service, alice, "Fern")
            call = partial(service.request_as, alice, member_id=member)
            start = _op()
            call("termination_stage_a", operation_id=start, intent="terminate")
            self.assertEqual(call("member_remove", confirm_member_id=member, operation_id=_op())["reason"],
                             "termination_pending")
            sealed = call("termination_stage_b", operation_id=_op(), stage_a_id=start, intent="terminate")
            self.assertEqual(sealed["status"], "known", sealed)
            self.assertEqual(call("member_remove", confirm_member_id=member, operation_id=_op())["reason"],
                             "termination_committed")
        with CoreService(self._new_core()) as service:
            result = service.request_as(alice, "deletion_authorize", member_id=member,
                                        scope="sealed_member", operation_id=_op())
            self.assertEqual(result["status"], "known", result)

    def test_retirement_then_departure_has_one_measured_release(self):
        core = self._new_core()
        with CoreService(core) as service:
            alice = self._add_human(service, "Alice", 2001)
            self._configure_human_mailbox(service, alice, "alice@example.com")
            _, member = self._birth_member(service, alice, "Fern")
            call = partial(service.request_as, alice)
            removed = call("member_remove", member_id=member, confirm_member_id=member, operation_id=_op())
            self.assertEqual(removed["status"], "known", removed)
            before, = [item for item in core.resource_snapshot()["retained_storage"]["obligations"]
                       if item["reference"] == member]
            confirmation = call("human_leave_request")["result"]["confirmation"]
            left = call("human_leave_confirm", confirmation=confirmation, operation_id=_op())
            self.assertEqual(left["result"]["state"], "departed")
        core = self._new_core()
        after, = [item for item in core.resource_snapshot()["retained_storage"]["obligations"]
                  if item["reference"] == member]
        self.assertEqual(after["state"], "releasing")
        self.assertEqual(after["occupied_bytes"], before["occupied_bytes"])
        observed = core.observe_retained_release(after["kind"], member, after["occupied_bytes"], _op())
        self.assertEqual(observed["status"], "known", observed)
        self.assertFalse(any(item["reference"] == member for item in
                             core.resource_snapshot()["retained_storage"]["obligations"]))

    def test_upgrade_rechecks_incomplete_legacy_purges_only_for_the_original_owner(self):
        core = self._new_core()
        with CoreService(core) as service:
            alice = self._add_human(service, "Alice", 2001)
            self._configure_human_mailbox(service, alice, "alice@example.com")
            _, member = self._birth_member(service, alice, "Fern")
            policy = {"wake_on": ["invitation"], "not_before_ns": 0, "wake_at_ns": None}
            self.assertEqual(core._autonomy.configure(member, policy, 0, _op())["status"], "known")
            # Model a previous version that issued a final receipt without checking wake policies.
            core.humans.remove_human(core.humans.admin_id, human_id=alice,
                                     member_ids=[member], operation_id=_op())
            core.humans.update_member_task(alice, member, "purged")
            core.humans.complete_departure(alice)
            with closing(sqlite3.connect(core.humans.path)) as db, db:
                db.execute("UPDATE departure_member_tasks SET verified=0")
        with CoreService(self._new_core()) as service:
            self.assertNotIn(member, service.core._autonomy.configured_members())

    def test_legacy_purge_remains_pending_until_every_original_task_is_verified(self):
        jobs = {}
        with CoreService(self._new_core()) as service:
            humans = service.core.humans
            for index, finished in enumerate((False, True)):
                owner = self._add_human(service, f"Owner{index}", 2001 + index)
                self._configure_human_mailbox(service, owner, f"owner{index}@example.com")
                _, member = self._birth_member(service, owner, f"Example{index}")
                humans.remove_human(humans.admin_id, human_id=owner, member_ids=[member], operation_id=_op())
                humans.update_member_task(owner, member, "purged")
                if finished:
                    humans.complete_departure(owner)
                jobs[owner] = member
            with closing(sqlite3.connect(humans.path)) as db, db:
                db.execute("UPDATE departure_member_tasks SET verified=0")
        for _ in range(2):
            with patch.object(Core, "_purge_personal_state", return_value="memory_store_unavailable"):
                with CoreService(self._new_core()) as service:
                    self.assertEqual(len(service.core.humans.pending_departures()), 2)
                    for owner in jobs:
                        job = service.core.humans.departure_status(owner)
                        self.assertEqual(job["phase"], "purging_members")
                        self.assertFalse(job["member_tasks"][0]["verified"])
                        self.assertFalse(service.core.humans.is_active(owner))
        with CoreService(self._new_core()) as service:
            for owner in jobs:
                job = service.core.humans.departure_status(owner)
                self.assertEqual(job["phase"], "completed", job)
                self.assertTrue(job["member_tasks"][0]["verified"])

    def test_member_private_state_refusal_blocks_departure_until_a_verified_retry(self):
        from reef.capabilities.contracts import Outcome

        with CoreService(self._new_core()) as service:
            owner = self._add_human(service, "Alice", 2001)
            self._configure_human_mailbox(service, owner, "alice@example.com")
            _, member = self._birth_member(service, owner, "Fern")
            preview = service.request("human_remove_preview", human_id=owner)["result"]
            denied = Outcome("rejected", reason="not_authorized")
            with patch.object(service.core.members, "purge_member_private_state", return_value=denied):
                result = service.request("human_remove", human_id=owner, operation_id=_op(),
                                         confirmation=preview["confirmation"])
            self.assertEqual(result["result"]["state"], "departing")
            job = service.core.humans.departure_status(owner)
            self.assertEqual(job["member_tasks"][0]["error"], "not_authorized")
            self.assertTrue((self.root / "members/private" / member).exists())
        with CoreService(self._new_core()) as service:
            self.assertFalse((self.root / "members/private" / member).exists())
            self.assertEqual(service.core.humans.departure_status(owner)["phase"], "completed")

    def test_departure_waits_for_memory_and_retries_key_removal(self):
        from reef.memories import MemoryStore

        core = self._new_core()
        with CoreService(core) as service:
            alice = self._add_human(service, "Alice", 2001)
            self._configure_human_mailbox(service, alice, "alice@example.com")
            _, member = self._birth_member(service, alice, "Fern")
            saved = core.workspace(member, discover=False).execute("memories", {
                "version": 1, "action": "commit", "operation_id": _op(),
                "arguments": {"expected_head": 0, "record": {
                    "record_id": _op(), "kind": "experience", "body": "Only my memory."}}})
            self.assertEqual(saved["status"], "known", saved)
            policy = {"wake_on": ["invitation"], "not_before_ns": 0, "wake_at_ns": None}
            self.assertEqual(core._autonomy.configure(member, policy, 0, _op())["status"], "known")
            key, = core.memory_keys.directory.iterdir()
        with patch.object(MemoryStore, "inspect_store", side_effect=OSError("Volume offline")):
            with CoreService(self._new_core()) as service:
                preview = service.request("human_remove_preview", human_id=alice)["result"]
                reply = service.request("human_remove", human_id=alice, operation_id=_op(),
                                        confirmation=preview["confirmation"])
                self.assertEqual(reply["result"]["state"], "departing", reply)
                self.assertTrue(key.exists())
        with patch.object(Path, "unlink", side_effect=OSError("Key directory offline")):
            with CoreService(self._new_core()) as service:
                self.assertNotEqual(service.core.humans.departure_status(alice)["phase"], "completed")
        with CoreService(self._new_core()) as service:
            self.assertEqual(service.core.humans.departure_status(alice)["phase"], "completed")
            self.assertNotIn(member, service.core._autonomy.configured_members())
            self.assertFalse(key.exists())
            with closing(sqlite3.connect(service.core.memories.path)) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM records WHERE member_id=?", (member,)).fetchone()[0], 0)

    def test_departure_with_a_bound_connection_completes_across_reopen(self):
        with CoreService(self._new_core()) as service:
            alice = self._add_human(service, "Alice", 2001)
            self._configure_human_mailbox(service, alice, "alice@example.com")
            _, member = self._birth_member(service, alice, "Fern")
            call = partial(service.request_as, alice)
            call("connection_register", connection_id="personal", provider="DeepSeek", model="deepseek-chat")
            assigned = call("connection_assign", connection_id="personal", member_id=member,
                            expected_generation=0, expected_version=0, operation_id=_op())
            self.assertEqual(assigned["status"], "known", assigned)
            confirmation = call("human_leave_request")["result"]["confirmation"]
            result = call("human_leave_confirm", confirmation=confirmation, operation_id=_op())
            self.assertEqual(result["status"], "known", result)
        with CoreService(self._new_core()) as service:
            job = service.request("human_departure_status", human_id=alice)["result"]["departure"]
            self.assertEqual(job["phase"], "completed")
            self.assertEqual(job["member_tasks"][0]["state"], "purged")

    def test_departure_removes_only_the_participants_model_policies_and_allows_restart(self):
        with CoreService(self._new_core()) as service:
            alice = self._add_human(service, "Alice", 2001)
            for login, key in ((partial(service.request_as, alice), "personal"), (service.request, "shared")):
                result = login("connection_register", connection_id=key, provider="DeepSeek", model="deepseek-chat")
                self.assertEqual(result["status"], "known", result)
                for kind, changes in (("request", {"max_retries": 0}), ("manual", {"window": 32000})):
                    policy = login("connection_policy", connection_id=key)["result"]
                    result = login("connection_configure", connection_id=key, kind=kind, changes=changes,
                                   expected_revision=policy["revision"])
                    self.assertEqual(result["status"], "known", result)
            preview = service.request_as(alice, "human_leave_request")["result"]
            result = service.request_as(alice, "human_leave_confirm", confirmation=preview["confirmation"],
                                        operation_id=_op())
            self.assertEqual(result["status"], "known", result)
            self.assertEqual(result["result"]["state"], "departed")
        with CoreService(self._new_core()) as service:
            for section in ("connections", "request_policies", "context_policies", "context_windows"):
                self.assertNotIn("personal", service.core.profile[section])
                self.assertIn("shared", service.core.profile[section])

    def test_conflicting_existing_uid_does_not_leave_an_unclaimed_managed_account(self):
        linux = FakeLinux()
        broker = AccountBroker(self.folder / "accounts.db", 1000, linux)
        with CoreService(self._new_core(), account_host=partial(broker.call, 1000)) as service:
            self._add_human(service, "Historical", 3001)
            refused = service.request("human_provision", display_name="New", login_name="newuser", operation_id=_op())
            self.assertEqual(refused["reason"], "linux_uid_in_use")
            self.assertNotIn("newuser", linux.identities)
            self.assertIn("external", linux.identities)

    def test_pending_reservation_cancellation_is_recovered_without_touching_the_linked_uid(self):
        linux = FakeLinux()
        broker = AccountBroker(self.folder / "accounts.db", 1000, linux)
        host = partial(broker.call, 1000)
        linux.busy = True
        with CoreService(self._new_core(), account_host=host) as service:
            other = self._add_human(service, "Historical", 3001)
            result = service.request("human_provision", display_name="Member", login_name="newuser", operation_id=_op())
            self.assertEqual(result["status"], "unknown")
            self.assertIn("newuser", linux.locked)
        linux.busy = False
        with CoreService(self._new_core(), account_host=host) as service:
            self.assertNotIn("newuser", linux.identities)
            self.assertEqual(service.core.humans.resolve_uid(3001)["human_id"], other)
            self.assertIn("external", linux.identities)

    def test_managed_ssh_accounts_and_restartable_permanent_removal(self):
        linux = FakeLinux()
        broker = AccountBroker(self.folder / "accounts.db", 1000, linux)
        host = partial(broker.call, 1000)
        core = self._new_core()
        args = dict(login_name="alice", display_name="Alice", operation_id=_op())
        with CoreService(core) as service:
            self.assertEqual(service.request("human_provision", **args)["reason"], "account_service_unavailable")
        with CoreService(self._new_core(), account_host=host) as service:
            other = self._add_human(service, "Legacy", 2001)
            self.assertEqual(service.request_as(other, "human_provision", **args)["reason"], "admin_required")
            created = service.request("human_provision", **args)
            self.assertEqual(created["status"], "known", created)
            alice = created["result"]["human"]["human_id"]
            self.assertEqual(created["result"]["initial_password"], linux.passwords["alice"])
            self.assertIsNone(service._resolve_peer_human(3001))
            epoch = broker.call(3001, "session")["result"]["epoch"]
            broker.call(3001, "change_password", password="Alice's password", epoch=epoch)
            self.assertEqual(service._resolve_peer_human(3001), alice)
            self.assertNotIn("initial_password", service.request("human_provision", **args)["result"])
            self.assertNotIn(linux.passwords["alice"], str(service.request("humans")))
            self.assertNotIn(linux.passwords["alice"].encode(), service.core.humans.path.read_bytes())
            self.assertEqual(service.request_as(other, "human_reset_password", human_id=alice,
                                                operation_id=_op())["reason"], "admin_required")
            reset = service.request("human_reset_password", human_id=alice, operation_id=_op())
            self.assertNotEqual(reset["result"]["initial_password"], created["result"]["initial_password"])
            self.assertIsNone(service._resolve_peer_human(3001))
            suspend = dict(human_id=alice, operation_id=_op())
            self.assertEqual(service.request("human_suspend", **suspend)["status"], "known")
            self.assertIn("alice", linux.locked)
            self.assertEqual(broker.call(3001, "session")["reason"], "session_revoked")
            self.assertEqual(service.request("human_resume", human_id=alice, operation_id=_op())["status"], "known")
            service.request("human_suspend", **suspend)
            self.assertNotIn("alice", linux.locked)
            group = service.request_as(alice, "group_create", title="Alice's group", operation_id=_op())
            preview = service.request("human_remove_preview", human_id=alice)["result"]
            self.assertEqual(preview["group_ids"], [group["result"]["conversation_id"]])
            self.assertEqual(preview["login_name"], "alice")
            self.assertEqual(service.request("human_remove", human_id=alice, operation_id=_op(),
                                             confirmation="0" * 64)["status"], "rejected")
            self.assertEqual(service.request("human_remove", human_id=other, operation_id=_op())["status"], "rejected")
            external = service.request("human_remove_preview", human_id=other)["result"]
            self.assertEqual(service.request("human_remove", human_id=other, operation_id=_op(),
                                             confirmation=external["confirmation"])["status"], "known")
            self.assertIn("external", linux.identities)
            linux.busy = True
            result = service.request("human_remove", human_id=alice, operation_id=_op(),
                                     confirmation=preview["confirmation"])
            self.assertEqual(result["result"]["state"], "departing")
            self.assertIn("alice", linux.locked)
            self.assertIsNone(service.core.humans.resolve_uid(3001))
        linux.busy = False
        with CoreService(self._new_core(), account_host=host) as service:
            deleted = service.core.humans.get(alice)
            self.assertEqual(deleted["state"], "departed")
            self.assertIsNone(deleted["login_name"])
            self.assertIsNone(deleted["linux_uid"])
            self.assertNotIn("Alice", deleted["display_name"])
            with closing(sqlite3.connect(service.core.humans.path)) as db:
                records = db.execute("SELECT response FROM human_operations").fetchall()
                self.assertNotIn("Alice", str(records))
            self.assertNotIn("alice", linux.identities)
            # Recreating the Linux name must create an unrelated REEF identity.
            replacement = service.request("human_provision", **dict(args, operation_id=_op()))
            self.assertEqual(replacement["status"], "known")
            self.assertNotEqual(replacement["result"]["human"]["human_id"], alice)
            self.assertEqual(service.request("human_provision", **args)["status"], "rejected")
            self.assertIn("external", linux.identities)

    def test_personal_views_include_own_obligations_and_history_only(self):
        core = self._new_core()
        with CoreService(core) as service:
            alice = self._add_human(service, "Alice", 2001)
            bob = self._add_human(service, "Bob", 2002)
            self._configure_human_mailbox(service, alice, "alice@example.com")
            _, member = self._birth_member(service, alice, "Alice's member")
            pending = _op()
            service.request_as(alice, "birth_submit", request_id=pending, intent="create_member")
            chat = service.request_as(alice, "conversation_open", member_id=bob, operation_id=_op())
            self.assertEqual(chat["status"], "known")
            withdrawn = _op()
            service.request_as(alice, "birth_submit", request_id=withdrawn, intent="create_member",
                               reviewer_note="Keep this private.")
            service.request_as(alice, "birth_withdraw", request_id=withdrawn, operation_id=_op())
            owner = service.request_as(alice, "resources")["result"]
            self.assertEqual(owner["history"]["member_id"], alice)
            self.assertNotIn("physical", owner["history"])
            pressure = {"state": "stopping", "member_id": member, "reason": "memory_pressure",
                        "control_id": _op(), "start_id": _op(), "stop_id": _op()}
            with patch.object(service._pressure, "status", pressure):
                self.assertEqual(service.request("snapshot")["result"]["host_pressure"], pressure)
                personal = service.request_as(bob, "snapshot")["result"]["host_pressure"]
                self.assertEqual(personal, {"state": "stopping", "reason": "memory_pressure"})
            for read in ("resources", "snapshot", "lifecycle_status"):
                result = service.request_as(bob, read)
                self.assertEqual(result["status"], "known", read)
                self.assertNotIn(member, str(result["result"]), read)
                self.assertNotIn(pending, str(result["result"]), read)
            for human, visible in ((alice, True), (bob, False)):
                reply = service.request_as(human, "snapshot_page", section="obligations", item_id=withdrawn)
                self.assertEqual(reply["status"] == "known", visible)
            self.assertNotIn(pending, str(service.request_as(bob, "lifecycle_status")["result"]))

    def test_suspension_blocks_login_and_new_activity_without_purging_members(self):
        core = self._new_core()
        with CoreService(core) as service:
            alice = self._add_human(service, "Alice", 2001)
            bob = self._add_human(service, "Bob", 2002)
            self._configure_human_mailbox(service, alice, "alice@example.com")
            _, member = self._birth_member(service, alice, "Personal")
            self.assertEqual(service.request_as(
                bob, "human_suspend", human_id=alice, operation_id=_op())["reason"], "admin_required")
            self.assertEqual(service.request(
                "human_suspend", human_id=core.humans.admin_id, operation_id=_op())["status"], "rejected")
            original = _op()
            disabled = service.request("human_suspend", human_id=alice, operation_id=original)
            self.assertEqual(disabled["result"]["human"]["state"], "suspended")
            self.assertIsNone(core.humans.resolve_uid(2001))
            self.assertEqual(service.request_as(alice, "snapshot")["status"], "rejected")
            self.assertEqual(core.brain(member, "run", operation_id=_op(), objective="Check")["reason"],
                             "human_suspended")
        with CoreService(self._new_core()) as service:
            self.assertEqual(service.request_as(alice, "snapshot")["status"], "rejected")
            resumed = service.request("human_resume", human_id=alice, operation_id=_op())
            self.assertEqual(resumed["result"]["human"]["state"], "active")
            self.assertEqual(service.request("human_suspend", human_id=alice, operation_id=original), disabled)
            snapshot = service.request_as(alice, "snapshot")["result"]
            self.assertEqual([row["member_id"] for row in snapshot["members"]], [member])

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

    def test_human_directory_pages_are_bound_to_the_caller_and_current_membership(self):
        core = self._new_core()
        with CoreService(core) as service:
            users = [self._add_human(service, f"Person {i}", 2100 + i) for i in range(35)]
            first = service.request("humans")["result"]
            self.assertEqual(len(first["humans"]), 32)
            cursor = first["next_cursor"]
            remaining = service.request("humans", cursor=cursor)["result"]
            self.assertEqual(remaining["next_cursor"], "")
            self.assertCountEqual([row["human_id"] for row in first["humans"] + remaining["humans"]][1:], users)
            self.assertEqual(service.request_as(users[-1], "humans", cursor=cursor)["reason"], "snapshot_changed")
            self._add_human(service, "Final person", 2600)
            self.assertEqual(service.request("humans", cursor=cursor)["reason"], "snapshot_changed")
            self.assertEqual(service.request("humans", cursor=123)["status"], "rejected")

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
            self.assertEqual(bob_snap["result"]["members"], [])
            self.assertEqual(bob_snap["result"]["totals"]["members"], 0)
            page = service.request_as(bob_id, "snapshot_page", section="members", item_id=member_id)
            self.assertEqual(page["reason"], "status_item_unavailable")
            # A private directory never blocks contacting a known ID.
            self.assertEqual(service.request_as(
                bob_id, "conversation_open", member_id=member_id, operation_id=_op())["status"], "known")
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

    def _wait_for_service(self, *, root=None, socket_path=None):
        # bind() creates the path before the service sets permissions and calls listen().
        deadline = time.monotonic() + 5
        last_error = None
        # Use the remaining startup budget, down to the client's minimum timeout.
        while (remaining := deadline - time.monotonic()) >= .1:
            client = CoreServiceClient(root, socket_path=socket_path, timeout_seconds=remaining)
            try:
                reply = client.request("humans")
            except (FileNotFoundError, PermissionError) as error:
                last_error = error
            else:
                if reply["status"] == "known":
                    return
                self.assertEqual((reply["status"], reply["reason"]), ("rejected", "service_unavailable"), reply)
                last_error = reply["reason"]
            time.sleep(.01)
        self.fail(f"Service did not become ready within five seconds: {last_error}")

    @_requires_control_transport
    def test_blocked_peer_check_does_not_block_the_next_control_connection(self):
        core = self._new_core()
        stop, blocked, release = threading.Event(), threading.Event(), threading.Event()
        with CoreService(core) as service:
            resolve = service._resolve_peer_human

            def stalled(uid):
                if not blocked.is_set():
                    blocked.set()
                    release.wait(5)
                return resolve(uid)

            server = threading.Thread(target=service.serve_forever, kwargs={"stop_event": stop}, daemon=True)
            server.start()
            try:
                self._wait_for_service(root=core.root)
                client = CoreServiceClient(core.root)
                with (
                    patch.object(service, "_resolve_peer_human", side_effect=stalled),
                    ThreadPoolExecutor(max_workers=1) as pool,
                ):
                    first = pool.submit(client.request, "snapshot")
                    try:
                        self.assertTrue(blocked.wait(2))
                        second = CoreServiceClient(core.root, timeout_seconds=1)
                        result = second.request("lookup", operation_id=_op())
                        self.assertEqual(result["reason"], "operation_not_found", result)
                    finally:
                        release.set()
                    self.assertEqual(first.result(timeout=5)["status"], "known")
            finally:
                stop.set()
                server.join(5)

    @_requires_control_transport
    def test_successor_keeps_the_shared_socket_while_the_old_service_drains(self):
        successor = Core.provision(self.folder / "next", image=self.image, disk_mb=32, principal="uid:1000")
        private = self.root / "control.sock"
        shared = self.folder / "shared.sock"
        stop, stop_next = threading.Event(), threading.Event()
        with (CoreService(self._new_core()) as first, CoreService(self._new_core(successor)) as second,
              ThreadPoolExecutor(max_workers=2) as pool):
            old = pool.submit(first.serve_forever, stop_event=stop, socket_path=shared)
            new = None
            try:
                self._wait_for_service(socket_path=shared)
                with socket.socket(socket.AF_UNIX) as peer:
                    with unix_socket_address(shared) as address:
                        peer.connect(address)
                    # A second reply on this listener proves the incomplete
                    # peer was accepted. Keep it open throughout the handoff.
                    peer.sendall(b"{")
                    self._wait_for_service(socket_path=shared)
                    stop.set()
                    deadline = time.monotonic() + 5
                    while (private.exists() or shared.exists()) and not old.done() and time.monotonic() < deadline:
                        time.sleep(.01)
                    self.assertFalse(private.exists())
                    self.assertFalse(shared.exists())
                    new = pool.submit(second.serve_forever, stop_event=stop_next, socket_path=shared)
                    self._wait_for_service(socket_path=shared)
                    bound = shared.lstat()
                    self.assertFalse(old.done(), "The old peer must still be draining")
                old.result(5)
                self.assertTrue(os.path.samestat(bound, shared.lstat()))
                self.assertEqual(CoreServiceClient(socket_path=shared).request("humans")["status"], "known")
            finally:
                stop.set()
                stop_next.set()
                old.result(5)
                if new is not None:
                    new.result(5)

    @_requires_control_transport
    def test_shutdown_leaves_a_busy_directory_for_the_next_startup_probe(self):
        import fcntl

        shared = self.folder / "shared.sock"
        stop = threading.Event()
        with CoreService(self._new_core()) as service, ThreadPoolExecutor(max_workers=1) as pool:
            server = pool.submit(service.serve_forever, stop_event=stop, socket_path=shared)
            try:
                self._wait_for_service(socket_path=shared)
                directory = os.open(shared.parent, os.O_DIRECTORY | os.O_RDONLY)
                try:
                    fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    stop.set()
                    server.result(5)
                    self.assertTrue(shared.is_socket())
                    self.assertFalse((self.root / "control.sock").exists())
                finally:
                    os.close(directory)
            finally:
                stop.set()
            service.serve_forever(stop_event=stop, socket_path=shared)
            self.assertFalse(shared.exists())

    @_requires_control_transport
    def test_control_startup_preserves_a_live_owner_on_either_socket(self):
        core = self._new_core()
        stop = threading.Event()
        stop.set()
        extra = self.folder / ("long-" + "a" * 100) / "shared.sock"
        extra.parent.mkdir(mode=0o700)
        private = core.root / "control.sock"
        with CoreService(core) as service:
            for path in (private, extra):
                with (self.subTest(path=path.name), socket.socket(socket.AF_UNIX) as owner,
                      unix_socket_address(path) as address):
                    owner.bind(address)
                    path.chmod(0o600)
                    owner.listen()
                    prior = path.lstat()
                    with self.assertRaises(FileExistsError):
                        service.serve_forever(stop_event=stop, socket_path=extra, socket_mode=0o660)
                    self.assertEqual(path.lstat().st_ino, prior.st_ino)
                    with socket.socket(socket.AF_UNIX) as client:
                        client.connect(address)
                # Only a closed listener can now be reclaimed on startup.
                service.serve_forever(stop_event=stop, socket_path=extra, socket_mode=0o660)
                self.assertFalse(private.exists())
                self.assertFalse(extra.exists())

    @_requires_control_transport
    def test_control_startup_preserves_a_socket_when_liveness_is_inconclusive(self):
        core = self._new_core()
        stop = threading.Event()
        stop.set()
        path = core.root / "control.sock"
        with CoreService(core) as service:
            with socket.socket(socket.AF_UNIX) as owner, unix_socket_address(path) as address:
                owner.bind(address)
                owner.listen()
                prior = path.lstat()
                with patch("socket.socket.connect", side_effect=TimeoutError("probe timed out")):
                    with self.assertRaises(TimeoutError):
                        service.serve_forever(stop_event=stop)
                self.assertEqual(path.lstat().st_ino, prior.st_ino)

    @_requires_control_transport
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
                self._wait_for_service(socket_path=sock_path)
                self.assertTrue(sock_path.exists())

                # The service owner's local operator tools still use the private socket.
                local = CoreServiceClient(core.root)
                self.assertEqual(local.request("humans")["status"], "known")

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
