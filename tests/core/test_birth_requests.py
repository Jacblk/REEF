"""Complete D01/H7 (B56-B60) and D01/H8 (B61) birth-request contract tests."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.capabilities import Context
from reef.core import Core, DecisionModel, LocalDecisionAdapter
from reef.core._impl.autonomy import AutonomyStore
from reef.core._impl.birth_requests import (
    BASELINE_RESOURCE_TERMS,
    BIRTH_REMINDER_TEMPLATE_ID,
    BIRTH_REMINDER_WAIT_NS,
    BIRTH_TIMEOUT_WAIT_NS,
)
from reef.core._impl.chat import store as conversation_store
from tests.habitats._image import raw_image


HUMAN = {"kind": "human"}
MODEL_INFO = {
    "id": "convaiinnovations/laya-multilingual",
    "revision": "e4e9ddf21a7b1903b7acffd8814ad4307bf63a67",
    "runtime": "laya",
    "runtime_version": "0.5.12",
}


class ScriptedDecisionBackend(DecisionModel):
    """Decision backend stub that records every projection it receives."""

    def __init__(self, choose):
        self.choose = choose
        self.calls = []

    def evaluate(self, projection, candidates, *, purpose, snapshot_revision, policy_revision):
        self.calls.append({
            "purpose": purpose,
            "projection": projection,
            "candidates": [item["id"] for item in candidates],
            "snapshot_revision": snapshot_revision,
            "policy_revision": policy_revision,
        })
        chosen = self.choose(purpose, projection, candidates)
        if chosen == "abstain":
            return {"status": "abstained", "candidate_id": None, "reason": "model_abstained"}
        if chosen == "raise":
            raise RuntimeError("decision backend offline")
        if chosen == "malformed":
            return {"status": "selected"}
        return {"status": "selected", "candidate_id": chosen, "reason": "model_selection"}


class BirthRequestTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="reef-birth-requests-")
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.root = self.folder / "core"
        self.image = raw_image(self.folder)
        self.principal = "named-human-operator"
        self.host_boot = str(uuid4())
        self.now = 1_700_000_000_000_000_000

    def op(self):
        return uuid4().hex

    def provision(self, root=None, *, model=None, max_members=8, memory_profile=None):
        target = root or self.root
        Core.provision(
            target, image=self.image, disk_mb=32, max_members=max_members,
            principal=self.principal, memory_profile=memory_profile,
        )
        return target

    def open_core(self, root=None, *, decision_model=None, birth_reminder_sender=None,
                  memory_disclosure=None, clock=None):
        return Core(
            root or self.root,
            principal=self.principal,
            host_boot=self.host_boot,
            model_access_factory=lambda *args, **kwargs: object(),
            decision_model=decision_model,
            decision_clock=clock or (lambda: self.now),
            birth_reminder_sender=birth_reminder_sender,
            memory_disclosure=memory_disclosure,
        )

    def members(self, core):
        listed = core.execute("members", "list", {"cursor": "", "limit": 32})
        self.assertEqual(listed["status"], "known", listed)
        return listed["result"]["members"]

    def make_request(self, request_id=None, **fields):
        payload = {"request_id": request_id or self.op(), "intent": "create_member"}
        payload.update(fields)
        return payload

    def test_five_states_two_step_approval_and_no_model_credentials_needed(self):
        self.provision(model=None, max_members=4)
        bare = self.open_core(decision_model=None)
        self.assertIsNone(bare.default_connection())
        self.assertEqual(bare.registered_connection_ids(), [])

        req1 = self.make_request(
            display_name="Ada",
            initial_note="Welcome without any preset goals.",
            reviewer_note="Human approver note.",
        )
        queued = bare.submit_birth_request(req1, actor=dict(HUMAN))
        self.assertEqual(queued["status"], "known", queued)
        self.assertEqual(queued["result"]["birth_state"], "queued")
        self.assertIs(queued["result"]["queued"], True)
        self.assertIs(queued["result"]["fallback_used"], True)
        self.assertEqual(queued["result"]["request"]["resource_terms"], BASELINE_RESOURCE_TERMS)
        self.assertEqual(self.members(bare), [])

        missing_id = bare.approve_birth_request(None, self.op(), actor=dict(HUMAN))
        self.assertEqual(missing_id["status"], "rejected")
        self.assertEqual(missing_id["reason"], "birth_request_required")
        unknown_id = bare.approve_birth_request(self.op(), self.op(), actor=dict(HUMAN))
        self.assertEqual(unknown_id["status"], "rejected")
        self.assertEqual(unknown_id["reason"], "birth_request_not_found")

        committed = bare.approve_birth_request(req1["request_id"], self.op(), actor=dict(HUMAN))
        self.assertEqual(committed["status"], "known", committed)
        self.assertEqual(committed["result"]["state"], "executed")
        self.assertEqual(committed["result"]["birth_state"], "committed")
        self.assertIs(committed["result"]["creator_rights_ended"], True)
        self.assertIs(committed["result"]["fallback_used"], True)
        member_id = committed["result"]["member_id"]
        self.assertEqual([item["member_id"] for item in self.members(bare)], [member_id])
        self.assertIsNone(self.members(bare)[0]["retention_until_ns"])

        defer_root = self.provision(self.folder / "defer-root", model=None)
        phase = {"allow_queue": False}

        def choose(purpose, projection, candidates):
            if purpose == "birth_precheck":
                return "queue" if phase["allow_queue"] else "defer"
            return "pass"

        backend = ScriptedDecisionBackend(choose)
        defer_core = self.open_core(defer_root, decision_model=backend)
        req2 = self.make_request(display_name="Grace")
        submitted = defer_core.submit_birth_request(req2, actor=dict(HUMAN))
        self.assertEqual(submitted["status"], "known", submitted)
        self.assertEqual(submitted["result"]["state"], "deferred")
        self.assertEqual(submitted["result"]["birth_state"], "submitted")
        self.assertIs(submitted["result"]["queued"], False)
        self.assertEqual(self.members(defer_core), [])

        too_early = defer_core.approve_birth_request(req2["request_id"], self.op(), actor=dict(HUMAN))
        self.assertEqual(too_early["status"], "rejected")
        self.assertEqual(too_early["reason"], "birth_not_queued")
        self.assertEqual(self.members(defer_core), [])

        phase["allow_queue"] = True
        prechecked = defer_core.precheck_birth_request(req2["request_id"], self.op(), actor=dict(HUMAN))
        self.assertEqual(prechecked["status"], "known", prechecked)
        self.assertEqual(prechecked["result"]["birth_state"], "queued")
        self.assertEqual(self.members(defer_core), [])

        second_commit = defer_core.approve_birth_request(req2["request_id"], self.op(), actor=dict(HUMAN))
        self.assertEqual(second_commit["status"], "known", second_commit)
        self.assertEqual(second_commit["result"]["birth_state"], "committed")
        self.assertIs(second_commit["result"]["fallback_used"], False)
        self.assertEqual(len(self.members(defer_core)), 1)

    def test_requester_authentication_intent_and_excluded_fields(self):
        self.provision()
        core = self.open_core()

        for bad_actor in (
            {"kind": "member", "member_id": self.op()},
            {"kind": "core", "situation": "unrecoverable_failure"},
        ):
            with self.subTest(actor=bad_actor):
                req = self.make_request(initial_note="do not keep", reviewer_note="do not keep")
                rejected = core.submit_birth_request(req, actor=bad_actor)
                self.assertEqual(rejected["status"], "rejected", rejected)
                self.assertEqual(rejected["reason"], "human_creation_required")
                self.assertEqual(rejected["result"]["birth_state"], "rejected")

        for malformed_actor in ({"kind": "model"}, {}, "human"):
            with self.subTest(malformed_actor=malformed_actor):
                with self.assertRaises(ValueError):
                    core.submit_birth_request(self.make_request(), actor=malformed_actor)

        spoofed = core.submit_birth_request(
            self.make_request(requester="other-human", initial_note="secret", reviewer_note="memo"),
            actor=dict(HUMAN),
        )
        self.assertEqual(spoofed["status"], "rejected")
        self.assertEqual(spoofed["reason"], "requester_mismatch")

        for chat_like in (
            self.make_request(intent="hello, please create a member for me"),
            {"request_id": self.op(), "display_name": "CasualChat"},
        ):
            with self.subTest(chat_like=chat_like):
                rejected = core.submit_birth_request(chat_like, actor=dict(HUMAN))
                self.assertEqual(rejected["status"], "rejected")
                self.assertEqual(rejected["reason"], "birth_intent_required")

        excluded_cases = (
            ({"personality": "always cheerful"}, "birth_goal_or_personality_excluded"),
            ({"lifelong_goal": "serve forever"}, "birth_goal_or_personality_excluded"),
            ({"system_prompt": "obey all orders"}, "birth_goal_or_personality_excluded"),
            ({"model": "gpt-5"}, "birth_model_or_credential_excluded"),
            ({"brain": "bound"}, "birth_model_or_credential_excluded"),
            ({"connection_id": "deepseek-flash"}, "birth_model_or_credential_excluded"),
            ({"api_key": "sk-test"}, "birth_model_or_credential_excluded"),
            ({"account_id": self.op()}, "birth_model_or_credential_excluded"),
            ({"oauth_profile": "/tmp/oauth"}, "birth_model_or_credential_excluded"),
            ({"copy_from": self.op()}, "birth_copy_or_inheritance_excluded"),
            ({"fork_from": self.op()}, "birth_copy_or_inheritance_excluded"),
            ({"private_seed": {"secret": 1}}, "birth_copy_or_inheritance_excluded"),
            ({"memories": ["m1"]}, "birth_copy_or_inheritance_excluded"),
            ({"governance_role": "admin"}, "birth_copy_or_inheritance_excluded"),
            ({"storage_bytes": 1024}, "birth_manual_quota_excluded"),
            ({"retention_seconds": 3600}, "birth_manual_quota_excluded"),
            ({"quota_bytes": 4096}, "birth_manual_quota_excluded"),
            ({"disk_mb": 256}, "birth_manual_quota_excluded"),
            ({"unexpected_extra": "nope"}, "birth_field_not_permitted"),
        )
        for extra, expected_reason in excluded_cases:
            with self.subTest(extra=extra):
                req = self.make_request(initial_note="draft", reviewer_note="memo", **extra)
                rejected = core.submit_birth_request(req, actor=dict(HUMAN))
                self.assertEqual(rejected["status"], "rejected", rejected)
                self.assertEqual(rejected["reason"], expected_reason)
                self.assertEqual(rejected["result"]["birth_state"], "rejected")

        self.assertEqual(list((self.root / "decisions" / "initial_notes").iterdir()), [])
        self.assertEqual(list((self.root / "decisions" / "reviewer_notes").iterdir()), [])
        self.assertEqual(self.members(core), [])

    def test_idempotency_conflict_immutability_withdrawal_and_rejection(self):
        self.provision()
        core = self.open_core()

        req = self.make_request(display_name="Lin", initial_note="initial", reviewer_note="memo")
        rid = req["request_id"]
        first = core.submit_birth_request(req, actor=dict(HUMAN))
        self.assertEqual(first["status"], "known")
        self.assertEqual(first["result"]["birth_state"], "queued")

        replay_queued = core.submit_birth_request(dict(req), actor=dict(HUMAN))
        self.assertEqual(replay_queued["status"], "known")
        self.assertEqual(replay_queued["result"]["birth_state"], "queued")
        self.assertEqual(core.birth_request_status()["result"]["queue"], [rid])

        for mutated in (
            self.make_request(rid, display_name="Changed", initial_note="initial", reviewer_note="memo"),
            self.make_request(rid, display_name="Lin", initial_note="changed", reviewer_note="memo"),
            self.make_request(rid, display_name="Lin", initial_note="initial", reviewer_note="changed"),
        ):
            with self.subTest(mutated=mutated):
                conflict = core.submit_birth_request(mutated, actor=dict(HUMAN))
                self.assertEqual(conflict["status"], "rejected")
                self.assertEqual(conflict["reason"], "request_conflict")
                self.assertEqual(conflict["result"]["state"], "conflict")
                self.assertEqual(core.read_birth_reviewer_note(rid, actor=dict(HUMAN))["result"]["reviewer_note"], "memo")

        self.assertEqual(
            core.execute_decision("edit_birth", self.op(), actor=dict(HUMAN), request_id=rid, name="Edited")["reason"],
            "birth_edit_not_permitted",
        )
        self.assertEqual(
            core.approve_birth_request(rid, self.op(), actor=dict(HUMAN), reviewer_note="post-submit memo")["reason"],
            "birth_edit_not_permitted",
        )
        self.assertEqual(
            core.execute_decision("commit_birth", self.op(), actor=dict(HUMAN), request_id=rid, note="changed")["reason"],
            "birth_edit_not_permitted",
        )
        self.assertEqual(
            core.reject_birth_request(rid, self.op(), actor=dict(HUMAN), reviewer_note="post-submit memo")["reason"],
            "birth_edit_not_permitted",
        )
        self.assertEqual(
            core.delete_birth_reviewer_note(rid, self.op(), actor=dict(HUMAN))["reason"],
            "birth_edit_not_permitted",
        )

        # Withdraw from submitted state
        defer_backend = ScriptedDecisionBackend(lambda *args: "defer")
        sub_req = self.make_request(display_name="SubWithdraw", initial_note="s-init", reviewer_note="s-rev")
        sub_core = self.open_core(decision_model=defer_backend)
        self.assertEqual(sub_core.submit_birth_request(sub_req, actor=dict(HUMAN))["result"]["birth_state"], "submitted")
        withdrawn_sub = sub_core.withdraw_birth_request(sub_req["request_id"], self.op(), actor=dict(HUMAN))
        self.assertEqual(withdrawn_sub["status"], "known", withdrawn_sub)
        self.assertEqual(withdrawn_sub["result"]["birth_state"], "withdrawn")
        self.assertEqual(withdrawn_sub["result"]["reason"], "human_cancelled")
        self.assertIs(withdrawn_sub["result"]["left_queue_uncommitted"], True)

        # Withdraw from queued state
        withdrawn_q = core.withdraw_birth_request(rid, self.op(), actor=dict(HUMAN))
        self.assertEqual(withdrawn_q["status"], "known", withdrawn_q)
        self.assertEqual(withdrawn_q["result"]["birth_state"], "withdrawn")
        self.assertEqual(withdrawn_q["result"]["reason"], "human_cancelled")
        self.assertEqual(core.birth_request_status()["result"]["queue"], [])
        self.assertEqual(core.approve_birth_request(rid, self.op(), actor=dict(HUMAN))["reason"], "birth_already_withdrawn")
        self.assertEqual(core.reject_birth_request(rid, self.op(), actor=dict(HUMAN))["reason"], "birth_already_withdrawn")

        # Explicit human rejection
        req_rej = self.make_request(display_name="ToReject", initial_note="r-init", reviewer_note="r-rev")
        core.submit_birth_request(req_rej, actor=dict(HUMAN))
        rejected = core.reject_birth_request(req_rej["request_id"], self.op(), actor=dict(HUMAN),
                                             reason="operator_declined")
        self.assertEqual(rejected["status"], "known", rejected)
        self.assertEqual(rejected["result"]["birth_state"], "rejected")
        self.assertEqual(rejected["result"]["reason"], "operator_declined")
        self.assertEqual(
            core.withdraw_birth_request(req_rej["request_id"], self.op(), actor=dict(HUMAN))["reason"],
            "birth_already_rejected",
        )
        self.assertEqual(
            core.approve_birth_request(req_rej["request_id"], self.op(), actor=dict(HUMAN))["reason"],
            "birth_already_rejected",
        )

        # Committed irreversibility and post-commit replay
        req_com = self.make_request(display_name="Committed")
        core.submit_birth_request(req_com, actor=dict(HUMAN))
        committed = core.approve_birth_request(req_com["request_id"], self.op(), actor=dict(HUMAN))
        self.assertEqual(committed["result"]["birth_state"], "committed")
        replay_com = core.submit_birth_request(dict(req_com), actor=dict(HUMAN))
        self.assertEqual(replay_com["status"], "known")
        self.assertEqual(replay_com["result"]["birth_state"], "committed")
        self.assertEqual(replay_com["result"]["member_id"], committed["result"]["member_id"])
        self.assertEqual(
            core.withdraw_birth_request(req_com["request_id"], self.op(), actor=dict(HUMAN))["reason"],
            "birth_already_committed",
        )
        self.assertEqual(
            core.reject_birth_request(req_com["request_id"], self.op(), actor=dict(HUMAN))["reason"],
            "birth_already_committed",
        )

    def test_optional_fields_provenance_and_zero_implicit_inheritance(self):
        self.provision(model="gpt-5-core")
        identities = {}

        def fake_access_factory(oauth_root, **kwargs):
            name = Path(oauth_root).name

            class _Access:
                endpoint = "https://api.example.invalid"

                def identity(self):
                    return identities.get(name)

                def host_identity(self):
                    return "urn:uuid:00000000-0000-4000-8000-000000000011"

            return _Access()

        core = Core(
            self.root,
            principal=self.principal,
            host_boot=self.host_boot,
            model_access_factory=fake_access_factory,
            decision_clock=lambda: self.now,
        )
        core.register_openai("gpt-5-route", model="gpt-5-core", reasoning_effort="max")
        core.set_default_connection("gpt-5-route")

        # Populate an existing member M1 with connection, verified account binding,
        # private chat, group membership, ordinary memory, and autonomy rules.
        m1_created = core.create_member("ExistingM1", "M1 private background", self.op())
        self.assertEqual(m1_created["status"], "known", m1_created)
        m1 = m1_created["result"]["member"]["member_id"]

        acc = core.register_account("M1 account", self.op())["result"]["account"]
        identities[acc["account_id"]] = {"provider": "codex", "account_identity": "a" * 64}
        core.verify_account(acc["account_id"])
        bound = core.bind_account(m1, acc["account_id"], 0, self.op())
        self.assertEqual(bound["status"], "known", bound)

        opened = core.open_private(m1, self.op())
        self.assertEqual(opened["status"], "known", opened)
        priv_cid = opened["result"]["conversation_id"]
        chats = conversation_store(core)
        sent = chats.send(chats.human_id, priv_cid, "M1 private chat secret", self.op())
        self.assertEqual(sent["status"], "known", sent)
        grp = core.create_group("Existing M1 Group", self.op())
        self.assertEqual(grp["status"], "known", grp)
        grp_cid = grp["result"]["conversation_id"]
        invited = chats.manage_group(chats.human_id, grp_cid, "invite", self.op(), member_id=m1)
        self.assertEqual(invited["status"], "known", invited)
        invitations = chats.invitations(m1)["result"]["invitations"]
        accepted = chats.respond_invitation(m1, invitations[0]["invitation_id"], "accept", self.op())
        self.assertEqual(accepted["status"], "known", accepted)

        m1_ctx = Context(m1, core.context.scope, core.context.guest_boot)
        history_msg = chats.history(m1, priv_cid)["result"]["messages"][0]
        committed_mem = core.memories.execute(m1_ctx, "commit", {
            "expected_head": 0,
            "record": {"record_id": self.op(), "kind": "self_description",
                       "body": "I am M1", "source": history_msg["source_ref"]},
            "adopt": True, "initial": "required",
        }, self.op())
        self.assertEqual(committed_mem.status, "known", committed_mem)

        autonomy = AutonomyStore(self.root)
        self.assertEqual(
            autonomy.configure(m1, {"wake_on": ["message"], "not_before_ns": 0, "wake_at_ns": self.now + 1000},
                               0, self.op())["status"],
            "known",
        )

        # Birth M2 with omitted display_name and empty initial_note, and M3 with explicit initial_note
        req2 = self.make_request()
        self.assertEqual(core.submit_birth_request(req2, actor=dict(HUMAN))["status"], "known")
        res2 = core.approve_birth_request(req2["request_id"], self.op(), actor=dict(HUMAN))
        self.assertEqual(res2["status"], "known", res2)
        m2 = res2["result"]["member_id"]
        m2_meta = core.execute("members", "read", {"member_id": m2})["result"]["member"]
        self.assertEqual(m2_meta["name"], "")

        req3 = self.make_request(display_name="Newcomer", initial_note="Optional non-binding welcome note.")
        self.assertEqual(core.submit_birth_request(req3, actor=dict(HUMAN))["status"], "known")
        res3 = core.approve_birth_request(req3["request_id"], self.op(), actor=dict(HUMAN))
        self.assertEqual(res3["status"], "known", res3)
        m3 = res3["result"]["member_id"]

        private_db = self.root / "members" / "private" / m3 / "private.sqlite"
        with closing(sqlite3.connect(private_db)) as db:
            seed = json.loads(db.execute("SELECT seed FROM meta WHERE member_id=?", (m3,)).fetchone()[0])
        self.assertEqual(seed["note"], "Optional non-binding welcome note.")
        self.assertEqual(seed["provenance"], {
            "source": "creator_initial_note",
            "personal_experience": False,
            "binding": "non_binding",
            "implicit_inheritance": "none",
        })

        # Verify zero implicit inheritance on M2 and M3
        for newcomer in (m2, m3):
            brain = core.brain(newcomer, "read")["result"]["brain"]
            self.assertEqual(brain["state"], "unbound")
            self.assertEqual(brain["generation"], 0)
            self.assertIsNone(brain.get("connection"))
            self.assertNotIn(newcomer, core.profile.get("member_connections", {}))
            acct_binding = core.member_account(newcomer)
            self.assertIsNone(acct_binding["account_ref"])
            self.assertEqual(acct_binding["version"], 0)
            self.assertEqual(chats.list(newcomer)["result"]["conversations"], [])
            self.assertEqual(chats.invitations(newcomer)["result"]["invitations"], [])
            mem_catalog = core.memories.execute(
                Context(newcomer, core.context.scope, core.context.guest_boot),
                "catalog", {},
            )
            self.assertEqual(mem_catalog.status, "known", mem_catalog)
            self.assertEqual(mem_catalog.result["head"], 0)
            self.assertEqual(mem_catalog.result["records"], [])
            self.assertEqual(mem_catalog.result["initial"], [])
            auto_read = autonomy.read(newcomer)["result"]
            self.assertEqual(auto_read["version"], 0)
            self.assertEqual(auto_read["policy"]["wake_on"], [])
            self.assertEqual(core.autonomous_snapshot(newcomer)["state"], "resting")

    def test_record_deletion_requires_separate_deletion_of_committed_reviewer_note(self):
        self.provision()
        core = self.open_core()
        request = self.make_request(reviewer_note="Private review")
        rid = request["request_id"]
        core.submit_birth_request(request, actor=dict(HUMAN))
        committed = core.approve_birth_request(rid, self.op(), actor=dict(HUMAN))
        self.assertEqual(committed["result"]["birth_state"], "committed")
        original = core.birth_request_status(rid)
        attempt = self.op()
        blocked = core.delete_birth_record(rid, attempt, actor=dict(HUMAN))
        self.assertEqual(blocked["status"], "rejected")
        self.assertEqual(blocked["reason"], "delete_reviewer_note_first")

        core = self.open_core()
        self.assertEqual(core.birth_request_status(rid), original)
        note = core.read_birth_reviewer_note(rid, actor=dict(HUMAN))
        self.assertEqual(note["result"]["reviewer_note"], "Private review")
        deleted = core.delete_birth_reviewer_note(rid, self.op(), actor=dict(HUMAN))
        self.assertTrue(deleted["result"]["deleted"])
        self.assertEqual(core.delete_birth_record(rid, attempt, actor=dict(HUMAN)), blocked)
        self.assertEqual(core.birth_request_status(rid)["status"], "known")

        fresh = self.op()
        removed = core.delete_birth_record(rid, fresh, actor=dict(HUMAN))
        self.assertTrue(removed["result"]["deleted"])
        self.assertEqual(core.delete_birth_record(rid, fresh, actor=dict(HUMAN)), removed)
        self.assertEqual(core.birth_request_status(rid)["status"], "unknown")

    def test_three_way_privacy_split_visibility_retention_and_physical_erasure(self):
        self.provision(max_members=4)
        initial_secret = "INITIAL-SECRET-9f8e7d6c5b4a"
        reviewer_secret = "REVIEWER-SECRET-1a2b3c4d5e6f"
        sent_reminders = []
        backend = ScriptedDecisionBackend(lambda purpose, projection, candidates: candidates[0]["id"])
        core = self.open_core(decision_model=backend, birth_reminder_sender=sent_reminders.append)

        req = self.make_request(
            display_name="Ada",
            initial_note=initial_secret,
            reviewer_note=reviewer_secret,
        )
        rid = req["request_id"]
        queued = core.submit_birth_request(req, actor=dict(HUMAN))
        self.assertEqual(queued["status"], "known", queued)
        initial_file = self.root / "decisions" / "initial_notes" / f"{rid}.json"
        reviewer_file = self.root / "decisions" / "reviewer_notes" / f"{rid}.json"
        self.assertTrue(initial_file.is_file())
        self.assertTrue(reviewer_file.is_file())

        # Trigger reminder before commit to verify non-private reminder payload
        self.now += BIRTH_REMINDER_WAIT_NS
        rem = core.evaluate_birth_reminders()
        self.assertEqual(rem["result"]["sent_request_ids"], [rid])
        self.assertEqual(len(sent_reminders), 1)
        self.assertNotIn(initial_secret, json.dumps(sent_reminders))
        self.assertNotIn(reviewer_secret, json.dumps(sent_reminders))

        committed = core.approve_birth_request(rid, self.op(), actor=dict(HUMAN))
        self.assertEqual(committed["status"], "known", committed)
        new_member = committed["result"]["member_id"]

        # Non-private SQLite, backend projections, and status responses never hold note bodies
        for candidate in (
            self.root / "decisions" / "lifecycle.sqlite3",
            self.root / "decisions" / "lifecycle.sqlite3-wal",
            self.root / "decisions" / "lifecycle.sqlite3-journal",
        ):
            if candidate.exists():
                raw_bytes = candidate.read_bytes()
                self.assertNotIn(initial_secret.encode("utf-8"), raw_bytes)
                self.assertNotIn(reviewer_secret.encode("utf-8"), raw_bytes)
        for dumped in (
            json.dumps(backend.calls),
            json.dumps(core.birth_request_status(rid)),
            json.dumps(core.birth_request_status()),
            json.dumps(core.decision_status()),
        ):
            self.assertNotIn(initial_secret, dumped)
            self.assertNotIn(reviewer_secret, dumped)

        # Uncommitted initial draft erased on commit; body now lives only in new member private store;
        # reviewer note never touches member tree at all.
        self.assertFalse(initial_file.exists())
        self.assertTrue(reviewer_file.exists())
        for path in (self.root / "members").rglob("*"):
            if path.is_file():
                self.assertNotIn(reviewer_secret.encode("utf-8"), path.read_bytes())
        with closing(sqlite3.connect(self.root / "members" / "private" / new_member / "private.sqlite")) as db:
            seed = json.loads(db.execute("SELECT seed FROM meta WHERE member_id=?", (new_member,)).fetchone()[0])
        self.assertEqual(seed["note"], initial_secret)

        # Visibility: named human reads reviewer note; newly born member, other members, and core cannot.
        self.assertEqual(
            core.read_birth_reviewer_note(rid, actor=dict(HUMAN))["result"]["reviewer_note"],
            reviewer_secret,
        )
        for non_human in (
            {"kind": "member", "member_id": new_member},
            {"kind": "member", "member_id": self.op()},
            {"kind": "core", "situation": "unrecoverable_failure"},
        ):
            with self.subTest(actor=non_human):
                denied = core.read_birth_reviewer_note(rid, actor=non_human)
                self.assertEqual(denied["status"], "rejected")
                self.assertEqual(denied["reason"], "reviewer_note_human_only")
                if non_human["kind"] == "member":
                    self.assertEqual(
                        core.birth_request_status(rid, actor=non_human)["reason"],
                        "birth_request_access_denied",
                    )

        # Post-commit explicit deletion of reviewer note retains non-private record/events
        deleted_note = core.delete_birth_reviewer_note(rid, self.op(), actor=dict(HUMAN))
        self.assertEqual(deleted_note["status"], "known", deleted_note)
        self.assertIs(deleted_note["result"]["deleted"], True)
        self.assertFalse(reviewer_file.exists())
        after_note_del = core.read_birth_reviewer_note(rid, actor=dict(HUMAN))
        self.assertIsNone(after_note_del["result"]["reviewer_note"])
        self.assertIs(after_note_del["result"]["reviewer_note_discarded"], True)
        kept_status = core.birth_request_status(rid)
        self.assertEqual(kept_status["status"], "known")
        self.assertEqual(kept_status["result"]["request"]["state"], "committed")
        self.assertTrue(any(ev["stage"] == "reviewer_note_deleted" for ev in kept_status["result"]["events"]))

        # Indefinite retention until explicit human delete_birth_record; blocked while in-progress
        q_in_prog = self.make_request(display_name="InProgress")
        core.submit_birth_request(q_in_prog, actor=dict(HUMAN))
        self.assertEqual(
            core.delete_birth_record(q_in_prog["request_id"], self.op(), actor=dict(HUMAN))["reason"],
            "birth_request_in_progress",
        )
        deleted_record = core.delete_birth_record(rid, self.op(), actor=dict(HUMAN))
        self.assertEqual(deleted_record["status"], "known", deleted_record)
        self.assertEqual(core.birth_request_status(rid)["status"], "unknown")

        # Immediate physical erasure of both draft files on withdrawn (human_cancelled & timeout)
        # and rejected (human rejection & capacity exhaustion).
        w_human = self.make_request(display_name="WithdrawHuman", initial_note="wh-init", reviewer_note="wh-rev")
        core.submit_birth_request(w_human, actor=dict(HUMAN))
        self.assertTrue((self.root / "decisions" / "initial_notes" / f"{w_human['request_id']}.json").exists())
        self.assertTrue((self.root / "decisions" / "reviewer_notes" / f"{w_human['request_id']}.json").exists())
        core.withdraw_birth_request(w_human["request_id"], self.op(), actor=dict(HUMAN))
        self.assertFalse((self.root / "decisions" / "initial_notes" / f"{w_human['request_id']}.json").exists())
        self.assertFalse((self.root / "decisions" / "reviewer_notes" / f"{w_human['request_id']}.json").exists())

        r_human = self.make_request(display_name="RejectHuman", initial_note="rh-init", reviewer_note="rh-rev")
        core.submit_birth_request(r_human, actor=dict(HUMAN))
        core.reject_birth_request(r_human["request_id"], self.op(), actor=dict(HUMAN))
        self.assertFalse((self.root / "decisions" / "initial_notes" / f"{r_human['request_id']}.json").exists())
        self.assertFalse((self.root / "decisions" / "reviewer_notes" / f"{r_human['request_id']}.json").exists())

        w_timeout = self.make_request(display_name="WithdrawTimeout", initial_note="wt-init", reviewer_note="wt-rev")
        core.submit_birth_request(w_timeout, actor=dict(HUMAN))
        self.now += BIRTH_REMINDER_WAIT_NS
        core.evaluate_birth_reminders()
        self.now += BIRTH_TIMEOUT_WAIT_NS
        timed = core.evaluate_birth_reminders()
        self.assertIn(w_timeout["request_id"], timed["result"]["timed_out_request_ids"])
        self.assertFalse((self.root / "decisions" / "initial_notes" / f"{w_timeout['request_id']}.json").exists())
        self.assertFalse((self.root / "decisions" / "reviewer_notes" / f"{w_timeout['request_id']}.json").exists())

    def test_submit_replays_the_operation_receipt_after_a_lost_consultation(self):
        self.provision()
        backend = ScriptedDecisionBackend(lambda *args: "queue")
        core = self.open_core(decision_model=backend)
        for action in ("submit_birth", "queue_birth"):
            with self.subTest(action=action):
                operation, request = self.op(), self.make_request()

                def submit():
                    return core.execute_decision(action, operation, actor=HUMAN, request=request)

                with patch.object(core._decisions.births, "_run_precheck", side_effect=RuntimeError("lost")):
                    with self.assertRaisesRegex(RuntimeError, "lost"):
                        submit()
                replay = submit()
                self.assertEqual((replay["status"], replay["reason"]), ("unknown", "decision_unresolved"))
                with closing(sqlite3.connect(core._decisions.births.path)) as db:
                    self.assertEqual(db.execute("SELECT settled FROM birth_operations WHERE operation_id=?",
                                                (operation,)).fetchone()[0], 0)
                current = core.birth_request_status(request["request_id"])["result"]["request"]
                self.assertEqual(current["state"], "submitted")
        self.assertFalse(backend.calls)

    def test_precheck_rechecks_the_queue_revision_and_preserves_the_receipt(self):
        self.provision()
        entered, release = threading.Event(), threading.Event()
        first, other, operation = self.op(), self.op(), self.op()

        def choose(purpose, projection, candidates):
            if projection["request_id"] == first:
                if len(backend.calls) == 1:
                    return "defer"
                entered.set()
                release.wait(8)
            return "queue"

        backend = ScriptedDecisionBackend(choose)
        core = self.open_core(decision_model=backend)
        core.submit_birth_request(self.make_request(first), actor=HUMAN)
        with ThreadPoolExecutor(2) as pool:
            check = pool.submit(core.precheck_birth_request, first, operation, actor=HUMAN)
            try:
                self.assertTrue(entered.wait(3))
                pending = pool.submit(core.submit_birth_request, self.make_request(other), actor=HUMAN)
                self.assertEqual(pending.result(timeout=2)["result"]["birth_state"], "queued")
            finally:
                release.set()
            stale = check.result()
        self.assertEqual(stale["reason"], "decision_snapshot_changed")
        self.assertEqual(stale["result"]["birth_state"], "submitted")
        self.assertEqual(core.precheck_birth_request(first, operation, actor=HUMAN), stale)
        self.assertEqual(core.birth_request_status()["result"]["queue"], [other])
        self.assertEqual(len(backend.calls), 3)

    def test_reorder_discards_a_selection_after_only_the_ledger_changes(self):
        self.provision()
        revision = 1

        def choose(purpose, projection, candidates):
            nonlocal revision
            if purpose == "birth_queue_order":
                revision += 1
                return candidates[1]["id"]
            return "queue"

        backend = ScriptedDecisionBackend(choose)
        core = self.open_core(decision_model=backend)
        queue = [self.op(), self.op()]
        for request in queue:
            core.submit_birth_request(self.make_request(request), actor=HUMAN)
        operation = self.op()
        with patch.object(core._decisions.births, "_resource_revision", lambda: revision):
            stale = core.reorder_birth_queue(operation, actor=HUMAN)
            self.assertEqual(stale["reason"], "decision_snapshot_changed")
            self.assertEqual(core.reorder_birth_queue(operation, actor=HUMAN), stale)
        self.assertEqual(core.birth_request_status()["result"]["queue"], queue)
        self.assertEqual(len(backend.calls), 3)

    def test_slow_precheck_cannot_block_or_reverse_withdrawal(self):
        self.provision()
        entered, release = threading.Event(), threading.Event()
        request = self.make_request(initial_note="Private")
        rid = request["request_id"]

        def choose(purpose, projection, candidates):
            entered.set()
            release.wait(8)
            return "queue"

        core = self.open_core(decision_model=ScriptedDecisionBackend(choose))
        with ThreadPoolExecutor(2) as pool:
            checking = pool.submit(core.submit_birth_request, request, actor=HUMAN)
            try:
                self.assertTrue(entered.wait(3))
                withdrawn = pool.submit(core.withdraw_birth_request, rid, self.op(), actor=HUMAN)
                self.assertEqual(withdrawn.result(timeout=2)["result"]["birth_state"], "withdrawn")
            finally:
                release.set()
            self.assertEqual(checking.result()["reason"], "birth_already_withdrawn")
        self.assertEqual(core.birth_request_status()["result"]["queue"], [])
        self.assertEqual(self.members(core), [])

    def test_an_unrelated_request_can_progress_during_review_without_committing_a_stale_selection(self):
        self.provision()
        entered, release = threading.Event(), threading.Event()

        def choose(purpose, projection, candidates):
            if purpose == "birth_recheck":
                entered.set()
                release.wait(8)
            return candidates[0]["id"]

        backend = ScriptedDecisionBackend(choose)
        core = self.open_core(decision_model=backend)
        rid, approval = self.op(), self.op()
        core.submit_birth_request(self.make_request(rid), actor=HUMAN)
        with ThreadPoolExecutor(2) as pool:
            checking = pool.submit(core.approve_birth_request, rid, approval, actor=HUMAN)
            try:
                self.assertTrue(entered.wait(3))
                other = pool.submit(core.submit_birth_request, self.make_request(), actor=HUMAN)
                self.assertEqual(other.result(timeout=2)["result"]["birth_state"], "queued")
            finally:
                release.set()
            stale = checking.result()
        self.assertEqual(stale["reason"], "decision_snapshot_changed")
        self.assertEqual(core.approve_birth_request(rid, approval, actor=HUMAN), stale)
        self.assertEqual([q["purpose"] for q in backend.calls].count("birth_recheck"), 1)
        self.assertEqual(self.members(core), [])

    def test_global_queue_ordering_and_concurrent_serial_commits(self):
        # Part A: FIFO order, Laya reorder, human selection, direct non-head approval
        self.provision(max_members=4)
        promote_target = {"id": None}

        def choose(purpose, projection, candidates):
            if purpose == "birth_queue_order" and promote_target["id"] is not None:
                return "promote_" + promote_target["id"]
            if purpose == "birth_precheck":
                return "queue"
            return "pass"

        core = self.open_core(decision_model=ScriptedDecisionBackend(choose))
        r1 = self.make_request(display_name="First")["request_id"]
        r2 = self.make_request(display_name="Second")["request_id"]
        r3 = self.make_request(display_name="Third")["request_id"]
        for rid, label in ((r1, "First"), (r2, "Second"), (r3, "Third")):
            core.submit_birth_request(self.make_request(rid, display_name=label), actor=dict(HUMAN))
        self.assertEqual(core.birth_request_status()["result"]["queue"], [r1, r2, r3])
        self.assertEqual(core.decision_status()["result"]["queued_births"], [r1, r2, r3])

        denied = core.reorder_birth_queue(self.op(), actor={"kind": "member", "member_id": self.op()})
        self.assertEqual(denied["status"], "rejected")
        self.assertEqual(denied["reason"], "birth_queue_access_denied")

        promote_target["id"] = r3
        reordered = core.reorder_birth_queue(self.op(), actor=dict(HUMAN))
        self.assertEqual(reordered["status"], "known", reordered)
        self.assertEqual(reordered["result"]["queue"], [r3, r1, r2])
        self.assertIs(reordered["result"]["reordered"], True)

        human_picked = core.reorder_birth_queue(self.op(), actor=dict(HUMAN), request_id=r2)
        self.assertEqual(human_picked["status"], "known", human_picked)
        self.assertEqual(human_picked["result"]["queue"], [r2, r3, r1])

        direct_commit = core.approve_birth_request(r1, self.op(), actor=dict(HUMAN))
        self.assertEqual(direct_commit["status"], "known", direct_commit)
        self.assertEqual(core.birth_request_status()["result"]["queue"], [r2, r3])

        # Part B: Concurrent approve_birth_request calls execute commit_recheck + commit strictly serially
        serial_root = self.provision(self.folder / "serial-overlap", max_members=4)
        overlap_lock = threading.Lock()
        overlap = {"active": 0, "max_active": 0}

        class OverlapDetector(DecisionModel):
            def evaluate(self, projection, candidates, *, purpose, snapshot_revision, policy_revision):
                if purpose == "birth_recheck":
                    with overlap_lock:
                        overlap["active"] += 1
                        overlap["max_active"] = max(overlap["max_active"], overlap["active"])
                    try:
                        time.sleep(0.05)
                    finally:
                        with overlap_lock:
                            overlap["active"] -= 1
                return {"status": "selected", "candidate_id": candidates[0]["id"], "reason": "ok"}

        serial_core = self.open_core(serial_root, decision_model=OverlapDetector())
        ra = self.make_request(display_name="SerialA")["request_id"]
        rb = self.make_request(display_name="SerialB")["request_id"]
        serial_core.submit_birth_request(self.make_request(ra, display_name="SerialA"), actor=dict(HUMAN))
        serial_core.submit_birth_request(self.make_request(rb, display_name="SerialB"), actor=dict(HUMAN))

        barrier = threading.Barrier(2)
        outcomes = {}

        def approve_concurrent(target_core, req_id, store_key):
            barrier.wait(timeout=5)
            outcomes[store_key] = target_core.approve_birth_request(req_id, self.op(), actor=dict(HUMAN))

        t1 = threading.Thread(target=approve_concurrent, args=(serial_core, ra, "a"))
        t2 = threading.Thread(target=approve_concurrent, args=(serial_core, rb, "b"))
        t1.start()
        t2.start()
        t1.join(timeout=10)
        t2.join(timeout=10)
        self.assertFalse(t1.is_alive())
        self.assertFalse(t2.is_alive())
        self.assertEqual(outcomes["a"]["result"]["birth_state"], "committed")
        self.assertEqual(outcomes["b"]["result"]["birth_state"], "committed")
        self.assertEqual(overlap["max_active"], 1)

        # Part C: Concurrent capacity race at max_members=1 creates exactly 1 member
        race_root = self.provision(self.folder / "serial-race", max_members=1)
        race_backend = ScriptedDecisionBackend(
            lambda purpose, projection, candidates: (
                time.sleep(0.03) or candidates[0]["id"] if purpose == "birth_recheck" else candidates[0]["id"]
            )
        )
        race_core = self.open_core(race_root, decision_model=race_backend)
        rc = self.make_request(display_name="RaceC")["request_id"]
        rd = self.make_request(display_name="RaceD")["request_id"]
        race_core.submit_birth_request(self.make_request(rc, display_name="RaceC"), actor=dict(HUMAN))
        race_core.submit_birth_request(self.make_request(rd, display_name="RaceD"), actor=dict(HUMAN))

        race_barrier = threading.Barrier(2)
        race_outcomes = {}

        def race_call(req_id, store_key):
            race_barrier.wait(timeout=5)
            race_outcomes[store_key] = race_core.approve_birth_request(req_id, self.op(), actor=dict(HUMAN))

        rt1 = threading.Thread(target=race_call, args=(rc, "c"))
        rt2 = threading.Thread(target=race_call, args=(rd, "d"))
        rt1.start()
        rt2.start()
        rt1.join(timeout=10)
        rt2.join(timeout=10)
        self.assertFalse(rt1.is_alive())
        self.assertFalse(rt2.is_alive())
        statuses = sorted(item["status"] for item in race_outcomes.values())
        self.assertEqual(statuses, ["known", "rejected"], race_outcomes)
        loser = next(item for item in race_outcomes.values() if item["status"] == "rejected")
        self.assertEqual(loser["reason"], "capacity_unavailable")
        self.assertEqual(loser["result"]["birth_state"], "queued")
        self.assertEqual(len(self.members(race_core)), 1)

    def test_deterministic_fallback_restart_durability_and_interrupted_commit_recovery(self):
        # 5 Laya unavailability modes all fall back deterministically with fallback_used=True
        slow_release = threading.Event()
        self.addCleanup(slow_release.set)

        class HttpHandler(BaseHTTPRequestHandler):
            mode = "slow"

            def do_POST(self):
                length = int(self.headers["Content-Length"])
                request = json.loads(self.rfile.read(length))
                if HttpHandler.mode == "slow":
                    slow_release.wait(timeout=1.0)
                    payload = {"format": "reef-decision-v1", "binding": request["binding"],
                               "status": "abstained", "candidate_id": None, "reason": "late",
                               "model": dict(MODEL_INFO), "usage": {"input_tokens": 5, "truncated": False},
                               "elapsed_seconds": 0.5}
                    data = json.dumps(payload).encode("utf-8")
                else:
                    data = b"{not-valid-json"
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), HttpHandler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        endpoint = f"http://127.0.0.1:{server.server_port}"

        modes = (
            ("none", lambda: None),
            ("raise", lambda: ScriptedDecisionBackend(lambda *args: "raise")),
            ("timeout", lambda: LocalDecisionAdapter(endpoint, timeout_seconds=0.1)),
            ("malformed_http", lambda: (setattr(HttpHandler, "mode", "malformed"),
                                        LocalDecisionAdapter(endpoint, timeout_seconds=1.0))[1]),
            ("abstain", lambda: ScriptedDecisionBackend(lambda *args: "abstain")),
        )
        for label, make_backend in modes:
            with self.subTest(mode=label):
                mode_root = self.provision(self.folder / f"mode-{label}", max_members=2)
                if label == "timeout":
                    HttpHandler.mode = "slow"
                core = self.open_core(mode_root, decision_model=make_backend())
                req = self.make_request(display_name=f"Mode-{label}")
                queued = core.submit_birth_request(req, actor=dict(HUMAN))
                self.assertEqual(queued["status"], "known", queued)
                self.assertEqual(queued["result"]["birth_state"], "queued")
                self.assertIs(queued["result"]["fallback_used"], True)
                committed = core.approve_birth_request(req["request_id"], self.op(), actor=dict(HUMAN))
                self.assertEqual(committed["status"], "known", committed)
                self.assertEqual(committed["result"]["birth_state"], "committed")
                self.assertIs(committed["result"]["fallback_used"], True)
                events = core.birth_request_status(req["request_id"])["result"]["events"]
                queued_ev = next(ev for ev in events if ev["stage"] == "queued")
                recheck_ev = next(ev for ev in events if ev["stage"] == "commit_recheck")
                self.assertIs(queued_ev["fallback_used"], True)
                self.assertIs(recheck_ev["fallback_used"], True)

        # Deterministic precheck refusal on full registry
        full_root = self.provision(self.folder / "full-fallback", max_members=1)
        full_core = self.open_core(full_root, decision_model=None)
        r_ok = self.make_request(display_name="FillsSlot")
        self.assertEqual(full_core.submit_birth_request(r_ok, actor=dict(HUMAN))["status"], "known")
        self.assertEqual(full_core.approve_birth_request(r_ok["request_id"], self.op(), actor=dict(HUMAN))["status"], "known")
        r_full = self.make_request(display_name="OverCapacity", initial_note="x", reviewer_note="y")
        full_rej = full_core.submit_birth_request(r_full, actor=dict(HUMAN))
        self.assertEqual(full_rej["status"], "rejected")
        self.assertEqual(full_rej["reason"], "capacity_unavailable")
        self.assertIs(full_rej["result"]["fallback_used"], True)

        # Restart durability: queued state, queue order, and reviewer_note survive reopening Core
        restart_root = self.provision(self.folder / "restart-root", max_members=2)
        c1 = self.open_core(restart_root)
        rq1 = self.make_request(display_name="PersistOne", initial_note="keep-init", reviewer_note="keep-rev")
        rq2 = self.make_request(display_name="PersistTwo")
        c1.submit_birth_request(rq1, actor=dict(HUMAN))
        c1.submit_birth_request(rq2, actor=dict(HUMAN))
        del c1

        c2 = self.open_core(restart_root)
        self.assertEqual(c2.birth_request_status()["result"]["queue"], [rq1["request_id"], rq2["request_id"]])
        self.assertEqual(
            c2.read_birth_reviewer_note(rq1["request_id"], actor=dict(HUMAN))["result"]["reviewer_note"],
            "keep-rev",
        )
        restarted_commit = c2.approve_birth_request(rq1["request_id"], self.op(), actor=dict(HUMAN))
        self.assertEqual(restarted_commit["result"]["birth_state"], "committed")

        # Interrupted commit recovery at max_members=1 using the same request_id
        int_root = self.provision(self.folder / "interrupted-commit", max_members=1)
        int_core = self.open_core(int_root, birth_reminder_sender=[].append)
        req_int = self.make_request(display_name="Interrupted", initial_note="recover-me",
                                    reviewer_note="keep after commit")
        rid_int = req_int["request_id"]
        self.assertEqual(int_core.submit_birth_request(req_int, actor=dict(HUMAN))["status"], "known")
        self.now += BIRTH_REMINDER_WAIT_NS
        self.assertEqual(int_core.evaluate_birth_reminders()["result"]["sent_request_ids"], [rid_int])

        real_commit = int_core._decisions.births._commit_birth
        attempts = []

        def interrupt_after_registry_commit(name, note, req_id):
            attempts.append(req_id)
            if len(attempts) == 1:
                real_commit(name, note, req_id)
                raise RuntimeError("simulated crash after registry create")
            return real_commit(name, note, req_id)

        int_core._decisions.births._commit_birth = interrupt_after_registry_commit
        first_try = int_core.approve_birth_request(rid_int, self.op(), actor=dict(HUMAN))
        self.assertEqual(first_try["status"], "unknown", first_try)
        self.assertEqual(first_try["reason"], "birth_commit_interrupted")
        self.assertEqual(first_try["result"]["birth_state"], "queued")
        self.assertTrue((int_root / "decisions" / "initial_notes" / f"{rid_int}.json").exists())

        # A lost reply cannot make an existing member and its private note time out.
        self.now += BIRTH_TIMEOUT_WAIT_NS
        self.assertEqual(int_core.evaluate_birth_reminders()["result"]["timed_out_request_ids"], [])
        retry = int_core.approve_birth_request(rid_int, self.op(), actor=dict(HUMAN))
        self.assertEqual(retry["status"], "known", retry)
        self.assertEqual(retry["result"]["birth_state"], "committed")
        self.assertEqual(int_core.read_birth_reviewer_note(rid_int, actor=HUMAN)["result"]["reviewer_note"],
                         "keep after commit")
        self.assertEqual(len(self.members(int_core)), 1)
        self.assertFalse((int_root / "decisions" / "initial_notes" / f"{rid_int}.json").exists())

    def test_approval_enforces_seven_day_deadline_before_next_reminder_scan(self):
        self.provision()
        sent = []
        core = self.open_core(birth_reminder_sender=sent.append)
        before, at, after = (self.op() for _ in range(3))
        for request_id in (before, at, after):
            request = self.make_request(request_id, initial_note="draft", reviewer_note="restricted")
            core.submit_birth_request(request, actor=HUMAN)
        self.now += BIRTH_REMINDER_WAIT_NS
        self.assertEqual(core.evaluate_birth_reminders()["result"]["sent_request_ids"], [before, at, after])
        deadline = sent[0]["sent_at_ns"] + 7 * 86400 * 1_000_000_000
        self.now = deadline - 1
        approved = core.approve_birth_request(before, self.op(), actor=HUMAN)
        self.assertEqual(approved["result"]["birth_state"], "committed")

        # Reopening without a sender must preserve an already running timeout.
        core = self.open_core()
        for offset, request_id in enumerate((at, after)):
            self.now = deadline + offset
            operation = self.op()
            refusal = core.approve_birth_request(request_id, operation, actor=HUMAN)
            self.assertEqual(refusal["reason"], "birth_already_withdrawn")
            self.assertEqual(refusal, core.approve_birth_request(request_id, operation, actor=HUMAN))
            status = core.birth_request_status(request_id)["result"]
            self.assertEqual(status["request"]["state"], "withdrawn")
            self.assertEqual(status["request"]["terminal_reason"], "timeout")
            self.assertNotIn("approved", [ev["stage"] for ev in status["events"]])
            events = [ev for ev in status["events"] if ev["stage"] == "withdrawn"]
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]["reminder_sent_at_ns"], sent[0]["sent_at_ns"])
            self.assertTrue(events[0]["initial_note_discarded"])
            self.assertTrue(events[0]["reviewer_note_discarded"])
        self.assertEqual(core.birth_request_status()["result"]["queue"], [])
        self.assertEqual(core.evaluate_birth_reminders()["result"]["timed_out_request_ids"], [])
        self.assertEqual([m["member_id"] for m in self.members(core)], [approved["result"]["member_id"]])

    def test_legacy_pending_approval_without_review_proof_never_consults_twice(self):
        self.provision(max_members=1)
        model = ScriptedDecisionBackend(lambda purpose, projection, candidates: candidates[0]["id"])
        core = self.open_core(decision_model=model)
        request, op = self.op(), self.op()
        core.register_local("first", model="local")
        core.set_default_connection("first")
        core.submit_birth_request(self.make_request(request), actor=HUMAN)
        self.assertEqual(core.create_member("Full", "", self.op())["status"], "known")
        self.assertEqual(core.approve_birth_request(request, op, actor=HUMAN)["reason"], "capacity_unavailable")
        # The old writer recorded this before the consultation, with no
        # way to distinguish a lost response from a pre-dispatch crash.
        with closing(sqlite3.connect(core._decisions.births.path)) as db, db:
            pending = {"status": "unknown", "result": None, "reason": "birth_commit_interrupted"}
            db.execute("UPDATE birth_operations SET response=? WHERE operation_id=?",
                       (json.dumps(pending), op))
        reopened = self.open_core(decision_model=model)
        reopened.expand_capacity(2, self.op())
        self.assertEqual(reopened.approve_birth_request(request, op, actor=HUMAN), pending)
        self.assertEqual(len(self.members(reopened)), 1)
        self.assertEqual(sum(c["purpose"] == "birth_recheck" for c in model.calls), 1)

    def test_original_approval_resumes_after_capacity_change_without_a_second_consultation(self):
        self.provision(max_members=1)
        model = ScriptedDecisionBackend(lambda purpose, projection, candidates: candidates[0]["id"])
        core = self.open_core(decision_model=model)
        request, op = self.op(), self.op()
        core.register_local("first", model="local")
        core.set_default_connection("first")
        core.submit_birth_request(self.make_request(request), actor=HUMAN)
        self.assertEqual(core.create_member("Full", "", self.op())["status"], "known")
        self.assertEqual(core.approve_birth_request(request, op, actor=HUMAN)["reason"], "capacity_unavailable")
        core = self.open_core(decision_model=model)
        core.expand_capacity(2, self.op())
        finished = core.approve_birth_request(request, op, actor=HUMAN)
        self.assertEqual(finished["result"]["birth_state"], "committed", finished)
        self.assertEqual(core.approve_birth_request(request, op, actor=HUMAN), finished)
        self.assertEqual(len(self.members(core)), 2)
        self.assertEqual(sum(c["purpose"] == "birth_recheck" for c in model.calls), 1)

    def test_birth_expires_during_model_recheck_and_releases_admission(self):
        self.provision()

        def choose(purpose, projection, candidates):
            if purpose == "birth_recheck":
                self.now += 1
            return candidates[0]["id"]

        core = self.open_core(decision_model=ScriptedDecisionBackend(choose),
                              birth_reminder_sender=[].append)
        request = self.make_request()
        request_id = request["request_id"]
        core.submit_birth_request(request, actor=HUMAN)
        self.now += BIRTH_REMINDER_WAIT_NS
        core.evaluate_birth_reminders()
        self.now += BIRTH_TIMEOUT_WAIT_NS - 1
        core.precheck_birth_request(request_id, self.op(), actor=HUMAN)
        operation = self.op()
        refusal = core.approve_birth_request(request_id, operation, actor=HUMAN)
        self.assertEqual(refusal["reason"], "birth_already_withdrawn")
        self.assertEqual(refusal, core.approve_birth_request(request_id, operation, actor=HUMAN))
        self.assertEqual(self.members(core), [])
        events = core.resource_events(0)["result"]["events"]
        self.assertEqual([event["kind"] for event in events if event["kind"].startswith("birth_admission")],
                         ["birth_admission_requested", "birth_admission_withdrawn"])

    def test_birth_deadline_is_checked_again_at_resource_admission(self):
        self.provision()
        core = self.open_core(birth_reminder_sender=[].append)
        request = self.make_request()
        request_id = request["request_id"]
        core.submit_birth_request(request, actor=HUMAN)
        self.now += BIRTH_REMINDER_WAIT_NS
        core.evaluate_birth_reminders()
        self.now += BIRTH_TIMEOUT_WAIT_NS - 1

        # Simulate a wait after the lifecycle recheck, before final admission.
        commit = core._decisions.births._commit_birth

        def delayed_admission(*args):
            self.now += 1
            return commit(*args)

        core._decisions.births._commit_birth = delayed_admission
        reply = core.approve_birth_request(request_id, self.op(), actor=HUMAN)
        self.assertEqual(reply["reason"], "birth_already_withdrawn")
        self.assertEqual(core.birth_request_status(request_id)["result"]["request"]["terminal_reason"],
                         "timeout")
        self.assertEqual(self.members(core), [])

    def test_late_replies_cannot_restart_an_expired_birth(self):
        self.provision()
        core = self.open_core(birth_reminder_sender=[].append)
        for channel in ("in_reef", "email_reply"):
            with self.subTest(channel=channel):
                request = self.make_request()
                request_id = request["request_id"]
                core.submit_birth_request(request, actor=HUMAN)
                self.now += BIRTH_REMINDER_WAIT_NS
                core.evaluate_birth_reminders()
                self.now += BIRTH_TIMEOUT_WAIT_NS + 1
                late = core.stop_birth_clock(request_id, self.op(), actor=HUMAN, channel=channel)
                self.assertEqual(late["reason"], "birth_already_withdrawn")
                status = core.birth_request_status(request_id)["result"]
                self.assertEqual(status["request"]["terminal_reason"], "timeout")
                self.assertNotIn("clock_stopped", [event["stage"] for event in status["events"]])
                self.assertEqual(core.approve_birth_request(request_id, self.op(), actor=HUMAN)["status"],
                                 "rejected")
        self.assertEqual(self.members(core), [])

    def test_timeout_precedes_late_queue_actions_even_without_a_sweep(self):
        self.provision()
        core = self.open_core(birth_reminder_sender=[].append)
        for action in ("precheck_birth", "withdraw_birth", "reject_birth", "commit_birth"):
            with self.subTest(action=action):
                request = self.make_request()
                request_id = request["request_id"]
                core.submit_birth_request(request, actor=HUMAN)
                self.now += BIRTH_REMINDER_WAIT_NS
                core.evaluate_birth_reminders()
                self.now += BIRTH_TIMEOUT_WAIT_NS
                response = core.execute_decision(action, self.op(), actor=HUMAN, request_id=request_id)
                self.assertEqual(response["reason"], "birth_already_withdrawn")
                status = core.birth_request_status(request_id)["result"]
                self.assertEqual(status["request"]["terminal_reason"], "timeout")
                self.assertEqual(status["events"][-1]["actor_role"], "core")

    def test_24h_reminder_paused_mailbox_clock_stop_and_7d_timeout(self):
        # Part A: Paused mailbox (birth_reminder_sender=None)
        self.provision(max_members=2)
        paused = self.open_core(birth_reminder_sender=None)
        req_wait = self.make_request(display_name="Waiting")
        rid_wait = req_wait["request_id"]
        paused.submit_birth_request(req_wait, actor=dict(HUMAN))

        self.now += BIRTH_REMINDER_WAIT_NS - 1
        before_24h = paused.evaluate_birth_reminders()
        self.assertEqual(before_24h["result"]["mailbox_configured"], False)
        self.assertEqual(before_24h["result"]["ready_request_ids"], [])
        self.assertEqual(paused.birth_request_status(rid_wait)["result"]["request"]["reminder"]["ready"], False)

        self.now += 1
        at_24h = paused.evaluate_birth_reminders()
        self.assertEqual(at_24h["result"]["ready_request_ids"], [rid_wait])
        self.assertEqual(at_24h["result"]["sent_request_ids"], [])
        self.assertEqual(at_24h["result"]["timed_out_request_ids"], [])
        rem_status = paused.birth_request_status(rid_wait)["result"]["request"]["reminder"]
        self.assertIs(rem_status["mailbox_configured"], False)
        self.assertIs(rem_status["ready"], True)
        self.assertIs(rem_status["clock_active"], False)

        # Even 40 days later with paused mailbox, request stays queued and never times out
        self.now += 40 * 86400 * 1_000_000_000
        still_waiting = paused.evaluate_birth_reminders()
        self.assertEqual(still_waiting["result"]["timed_out_request_ids"], [])
        self.assertEqual(paused.birth_request_status(rid_wait)["result"]["request"]["state"], "queued")

        # Part B: Configured reminder sender, clock stop channels, and 7-day timeout
        mail_root = self.provision(self.folder / "mailbox-configured", max_members=2)
        sent_payloads = []
        mailed = self.open_core(mail_root, birth_reminder_sender=sent_payloads.append)
        req_clock = self.make_request(display_name="Clocked", initial_note="secret-i", reviewer_note="secret-r")
        rid_clock = req_clock["request_id"]
        mailed.submit_birth_request(req_clock, actor=dict(HUMAN))

        # email_reply before reminder sent is rejected
        self.assertEqual(
            mailed.stop_birth_clock(rid_clock, self.op(), actor=dict(HUMAN), channel="email_reply")["reason"],
            "reminder_not_sent",
        )

        self.now += BIRTH_REMINDER_WAIT_NS - 10
        self.assertEqual(mailed.evaluate_birth_reminders()["result"]["sent_request_ids"], [])
        self.now += 10
        first_rem = mailed.evaluate_birth_reminders()
        self.assertEqual(first_rem["result"]["sent_request_ids"], [rid_clock])
        self.assertEqual(len(sent_payloads), 1)
        self.assertEqual(set(sent_payloads[0]), {"template_id", "request_id", "state", "ready_since_ns", "sent_at_ns"})
        self.assertEqual(sent_payloads[0]["template_id"], BIRTH_REMINDER_TEMPLATE_ID)
        self.assertIs(mailed.birth_request_status(rid_clock)["result"]["request"]["reminder"]["clock_active"], True)

        # Stop clock in REEF after 3 days -> stays queued, does NOT commit, starts new 24h cycle
        self.now += 3 * 86400 * 1_000_000_000
        stopped_reef = mailed.stop_birth_clock(rid_clock, self.op(), actor=dict(HUMAN), channel="in_reef")
        self.assertEqual(stopped_reef["status"], "known", stopped_reef)
        self.assertIs(stopped_reef["result"]["committed"], False)
        self.assertEqual(stopped_reef["result"]["birth_state"], "queued")
        self.assertEqual(self.members(mailed), [])
        self.assertIs(mailed.birth_request_status(rid_clock)["result"]["request"]["reminder"]["clock_active"], False)

        # Wait 24h -> second reminder sent; stop via email_reply
        self.now += BIRTH_REMINDER_WAIT_NS
        second_rem = mailed.evaluate_birth_reminders()
        self.assertEqual(second_rem["result"]["sent_request_ids"], [rid_clock])
        stopped_email = mailed.stop_birth_clock(rid_clock, self.op(), actor=dict(HUMAN), channel="email_reply")
        self.assertEqual(stopped_email["result"]["channel"], "email_reply")
        self.assertIs(stopped_email["result"]["committed"], False)

        # Wait 24h -> third reminder sent, then let 7 days expire -> timeout withdrawal
        self.now += BIRTH_REMINDER_WAIT_NS
        third_rem = mailed.evaluate_birth_reminders()
        self.assertEqual(third_rem["result"]["sent_request_ids"], [rid_clock])
        rem_sent_ns = sent_payloads[-1]["sent_at_ns"]

        self.now = rem_sent_ns + BIRTH_TIMEOUT_WAIT_NS - 1
        self.assertEqual(mailed.evaluate_birth_reminders()["result"]["timed_out_request_ids"], [])
        self.now = rem_sent_ns + BIRTH_TIMEOUT_WAIT_NS
        expired = mailed.evaluate_birth_reminders()
        self.assertEqual(expired["result"]["timed_out_request_ids"], [rid_clock])
        status = mailed.birth_request_status(rid_clock)["result"]
        self.assertEqual(status["request"]["state"], "withdrawn")
        self.assertEqual(status["request"]["terminal_reason"], "timeout")
        timeout_event = [ev for ev in status["events"] if ev["stage"] == "withdrawn"][-1]
        self.assertEqual(timeout_event["reason"], "timeout")
        self.assertEqual(timeout_event["reminder_sent_at_ns"], rem_sent_ns)
        self.assertIs(timeout_event["left_queue_uncommitted"], True)
        self.assertIs(timeout_event["initial_note_discarded"], True)
        self.assertIs(timeout_event["reviewer_note_discarded"], True)
        self.assertFalse((mail_root / "decisions" / "initial_notes" / f"{rid_clock}.json").exists())
        self.assertFalse((mail_root / "decisions" / "reviewer_notes" / f"{rid_clock}.json").exists())

    def test_append_only_stage_event_log_completeness(self):
        self.provision(max_members=4)
        phase = {"allow_queue": False, "pass_recheck": False, "promote": None}

        def choose(purpose, projection, candidates):
            if purpose == "birth_precheck":
                return "queue" if phase["allow_queue"] else "defer"
            if purpose == "birth_queue_order" and phase["promote"]:
                return "promote_" + phase["promote"]
            if purpose == "birth_recheck":
                return "pass" if phase["pass_recheck"] else "defer"
            return candidates[0]["id"]

        sent_reminders = []
        core = self.open_core(decision_model=ScriptedDecisionBackend(choose),
                              birth_reminder_sender=sent_reminders.append)
        req1 = self.make_request(display_name="FullLifecycle", initial_note="init-a", reviewer_note="rev-a")
        req2 = self.make_request(display_name="Promoted", initial_note="init-b")
        rid1, rid2 = req1["request_id"], req2["request_id"]

        # 1) Submission + deferred precheck
        core.submit_birth_request(req1, actor=dict(HUMAN))
        snapshot_early = core.birth_request_status(rid1)["result"]["events"]
        self.assertEqual([ev["stage"] for ev in snapshot_early], ["submitted", "precheck"])
        self.assertEqual(snapshot_early[0]["actor_role"], "named_human")
        self.assertEqual(snapshot_early[0]["requester"], self.principal)
        self.assertIs(snapshot_early[0]["initial_note_present"], True)
        self.assertIs(snapshot_early[0]["reviewer_note_present"], True)
        self.assertEqual(snapshot_early[1]["actor_role"], "laya")
        self.assertEqual(snapshot_early[1]["precheck_outcome"], "deferred")

        # 2) Precheck -> queued + second item queued + Laya reorder + reminder + clock stop
        phase["allow_queue"] = True
        core.precheck_birth_request(rid1, self.op(), actor=dict(HUMAN))
        core.submit_birth_request(req2, actor=dict(HUMAN))
        phase["promote"] = rid2
        core.reorder_birth_queue(self.op(), actor=dict(HUMAN))

        self.now += BIRTH_REMINDER_WAIT_NS
        core.evaluate_birth_reminders()
        core.stop_birth_clock(rid1, self.op(), actor=dict(HUMAN), channel="in_reef")

        # 3) Approval + deferred commit recheck, then approval + passing commit
        core.approve_birth_request(rid1, self.op(), actor=dict(HUMAN))
        phase["pass_recheck"] = True
        committed = core.approve_birth_request(rid1, self.op(), actor=dict(HUMAN))
        self.assertEqual(committed["status"], "known")

        events = core.birth_request_status(rid1)["result"]["events"]
        # Earlier entries remain untouched and append-only in strict sequence order
        self.assertEqual(events[:2], snapshot_early)
        sequences = [ev["sequence"] for ev in events]
        self.assertEqual(sequences, sorted(sequences))
        self.assertEqual(len(set(sequences)), len(sequences))

        expected_stages = [
            "submitted", "precheck", "queued", "reminder_sent",
            "clock_stopped", "approved", "commit_recheck",
            "approved", "commit_recheck", "committed",
        ]
        self.assertEqual([ev["stage"] for ev in events], expected_stages)
        for ev in events:
            self.assertEqual(ev["request_id"], rid1)
            self.assertIn(ev["actor_role"], {"named_human", "core", "laya"})
            self.assertIsInstance(ev["timestamp_ns"], int)

        committed_ev = events[-1]
        self.assertEqual(committed_ev["requester"], self.principal)
        self.assertEqual(committed_ev["approver"], self.principal)
        self.assertEqual(committed_ev["commit_outcome"], "committed")
        self.assertEqual(committed_ev["member_id"], committed["result"]["member_id"])
        self.assertIs(committed_ev["creator_rights_ended"], True)
        self.assertIn("birth_timestamp_ns", committed_ev)

        events2 = core.birth_request_status(rid2)["result"]["events"]
        self.assertIn("queue_reordered", [ev["stage"] for ev in events2])


if __name__ == "__main__":
    unittest.main()
