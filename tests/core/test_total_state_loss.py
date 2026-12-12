"""B46 total private-state loss continuation, disclosure, B17 finality, and B19 privacy tests."""

from contextlib import closing
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from uuid import uuid4

from reef.core import Core, CoreService
from reef.core._impl.chat import store as conversation_store
from reef.members import LocalRuntime
from tests.core import test_runtime as fixtures


HUMAN = {"kind": "human"}


class TotalPrivateStateLossTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="reef-b46-state-loss-")
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.root = self.folder / "core"
        self.kernel = self.folder / "kernel"
        self.kernel.write_bytes(b"trusted-test-kernel")
        self.kernel.chmod(0o600)
        self.principal = "named-human-operator"
        self.host_boot = str(uuid4())
        self.now = 1_700_000_000_000_000_000
        Core.provision(self.root, kernel=self.kernel, max_members=6, principal=self.principal)

    def op(self):
        return uuid4().hex

    def open_core(self, *, clock=None):
        return Core(
            self.root,
            principal=self.principal,
            host_boot=self.host_boot,
            model_access_factory=lambda *args, **kwargs: object(),
            decision_model=None,
            decision_clock=clock or (lambda: self.now),
        )

    def birth(self, core, *, display_name="Ada", initial_note=None, reviewer_note=None):
        request_id = self.op()
        payload = {"request_id": request_id, "intent": "create_member", "display_name": display_name}
        if initial_note is not None:
            payload["initial_note"] = initial_note
        if reviewer_note is not None:
            payload["reviewer_note"] = reviewer_note
        queued = core.submit_birth_request(payload, actor=dict(HUMAN))
        self.assertEqual(queued["status"], "known", queued)
        committed = core.approve_birth_request(request_id, self.op(), actor=dict(HUMAN))
        self.assertEqual(committed["status"], "known", committed)
        return committed["result"]["member_id"]

    def private_path(self, member_id):
        return self.root / "members" / "private" / member_id / "private.sqlite"

    def listed_member_ids(self, core):
        listed = core.execute("members", "list", {"cursor": "", "limit": 32})
        self.assertEqual(listed["status"], "known", listed)
        return [item["member_id"] for item in listed["result"]["members"]]

    def test_missing_private_runtime_continues_same_member_with_explicit_disclosure(self):
        secret_note = "PRIVATE-INITIAL-NOTE-NEVER-LEAK-OR-FORGE"
        secret_reviewer = "PRIVATE-REVIEWER-NOTE-NEVER-LEAK"
        core = self.open_core()
        m_lost = self.birth(core, display_name="Ada", initial_note=secret_note, reviewer_note=secret_reviewer)
        m_fresh = self.birth(core, display_name="Grace", initial_note="Fresh member note.")

        # Verify initial fresh-birth state before any loss.
        before = core.inspect_private_state(m_lost)["result"]
        self.assertFalse(before["loss_detected"])
        self.assertEqual(before["continuation_state"], "birth_initial")
        self.assertTrue(before["is_fresh_birth"])
        self.assertEqual(before["stores"]["member_private_runtime"]["baseline"], "birth_initial")
        self.assertEqual(before["state_loss_disclosures"], [])

        # Simulate total loss of m_lost's private runtime directory.
        shutil.rmtree(self.private_path(m_lost).parent)
        self.assertFalse(self.private_path(m_lost).parent.exists())

        # Read-only inspection detects the loss without mutating or creating files.
        detected = core.inspect_private_state(m_lost)["result"]
        self.assertTrue(detected["loss_detected"])
        self.assertTrue(detected["continuation_permitted"])
        self.assertFalse(detected["b17_sealed"])
        self.assertEqual(detected["what_lost"], [{
            "store": "member_private_runtime",
            "condition": "missing",
            "reason": "private_store_missing",
            "private_content_reconstructed": False,
        }])
        self.assertFalse(self.private_path(m_lost).parent.exists())

        # Continue under the exact same member_id with explicit persisted disclosure.
        self.now += 5_000_000_000
        detected_ts = self.now
        op1 = self.op()
        continued = core.continue_after_private_state_loss(m_lost, operation_id=op1)
        self.assertEqual(continued["status"], "known", continued)
        res = continued["result"]
        self.assertEqual(res["state"], "continued")
        self.assertEqual(res["member_id"], m_lost)
        self.assertTrue(res["identity_preserved"])
        self.assertFalse(res["termination_triggered"])
        self.assertFalse(res["new_birth_created"])
        self.assertFalse(res["is_fresh_birth"])
        self.assertFalse(res["reconstructed_private_state"])
        self.assertTrue(res["newly_detected"])
        self.assertEqual(res["continuation_state"], "post_total_state_loss")

        disclosure = res["disclosure"]
        self.assertEqual(disclosure["event_id"], op1)
        self.assertEqual(disclosure["member_id"], m_lost)
        self.assertEqual(disclosure["detected_at_ns"], detected_ts)
        self.assertEqual(disclosure["what_lost"], [{
            "store": "member_private_runtime",
            "condition": "missing",
            "reason": "private_store_missing",
            "private_content_reconstructed": False,
        }])
        self.assertEqual(disclosure["continued_from"], {
            "state": "post_total_state_loss_baseline",
            "baseline_kind": "verified_empty_continuation_baseline",
            "member_id": m_lost,
            "preserved_identity": True,
            "is_fresh_birth": False,
            "is_historical_recovery": False,
            "reconstructed_private_state": False,
            "reinitialized_stores": ["member_private_runtime"],
        })
        self.assertFalse(disclosure["private_content"])

        # Same identity only: no new member created, no termination triggered.
        self.assertEqual(set(self.listed_member_ids(core)), {m_lost, m_fresh})
        read_lost = core.execute("members", "read", {"member_id": m_lost})
        self.assertEqual(read_lost["result"]["member"]["identity_state"], "registered")
        decision_lost = core.decision_status(m_lost)["result"]
        self.assertIsNone(decision_lost["termination"])
        self.assertFalse(decision_lost["admissions_closed"])
        self.assertTrue(decision_lost["continued_after_total_state_loss"])
        self.assertEqual(decision_lost["continuation_state"], "post_total_state_loss")
        self.assertEqual(decision_lost["state_loss_disclosures"], [disclosure])

        # Freshly born sibling stays clearly distinguished from post-loss continuation.
        fresh_status = core.inspect_private_state(m_fresh)["result"]
        self.assertEqual(fresh_status["continuation_state"], "birth_initial")
        self.assertTrue(fresh_status["is_fresh_birth"])
        self.assertEqual(fresh_status["stores"]["member_private_runtime"]["baseline"], "birth_initial")
        self.assertEqual(fresh_status["state_loss_disclosures"], [])

        # Reinitialized private.sqlite explicitly records post-loss baseline and never forges birth seed.
        with closing(sqlite3.connect(self.private_path(m_lost))) as db:
            seed = json.loads(db.execute("SELECT seed FROM meta WHERE member_id=?", (m_lost,)).fetchone()[0])
        self.assertEqual(seed["state"], "post_total_state_loss")
        self.assertIs(seed["is_fresh_birth"], False)
        self.assertIs(seed["reconstructed_private_state"], False)
        self.assertEqual(seed["loss_disclosure"]["event_id"], op1)
        self.assertNotIn("note", seed)
        self.assertNotIn("provenance", seed)
        self.assertNotIn(secret_note, json.dumps(seed))
        self.assertNotIn(secret_reviewer, json.dumps(seed))

        # LocalRuntime can verify and run the member's rebuilt private store cleanly.
        runtime = LocalRuntime(self.root / "members" / "private")
        with closing(sqlite3.connect(self.root / "members" / "registry.sqlite")) as db:
            definition = json.loads(db.execute(
                "SELECT definition FROM members WHERE member_id=?", (m_lost,),
            ).fetchone()[0])
        self.assertTrue(runtime.inspect_prepared(m_lost, definition))

        # Idempotent replay and repeat check do not create duplicate disclosures or new identities.
        replay = core.continue_after_private_state_loss(m_lost, operation_id=op1)
        self.assertEqual(replay, continued)
        conflict = core.continue_after_private_state_loss(m_fresh, operation_id=op1)
        self.assertEqual(conflict["status"], "rejected")
        self.assertEqual(conflict["reason"], "operation_conflict")
        repeat = core.continue_after_private_state_loss(m_lost, operation_id=self.op())
        self.assertEqual(repeat["status"], "known", repeat)
        self.assertFalse(repeat["result"]["newly_detected"])
        self.assertEqual(len(repeat["result"]["disclosures"]), 1)

        # Disclosure and post-loss baseline persist across Core restart.
        reopened = self.open_core()
        reopened_status = reopened.decision_status(m_lost)["result"]
        self.assertTrue(reopened_status["continued_after_total_state_loss"])
        self.assertEqual(reopened_status["continuation_state"], "post_total_state_loss")
        self.assertEqual(reopened_status["state_loss_disclosures"], [disclosure])
        reopened_inspect = reopened.inspect_private_state(m_lost)["result"]
        self.assertFalse(reopened_inspect["loss_detected"])
        self.assertFalse(reopened_inspect["is_fresh_birth"])
        self.assertEqual(reopened_inspect["stores"]["member_private_runtime"]["baseline"], "post_total_state_loss")
        reopened_repeat = reopened.continue_after_private_state_loss(m_lost)
        self.assertFalse(reopened_repeat["result"]["newly_detected"])
        self.assertEqual(len(reopened_repeat["result"]["disclosures"]), 1)

        # Privacy check: neither disclosure nor status leaks original private note or reviewer note.
        serialized = json.dumps([continued, reopened_status, reopened_inspect])
        self.assertNotIn(secret_note, serialized)
        self.assertNotIn(secret_reviewer, serialized)

    def test_empty_and_corrupt_private_runtime_quarantines_bytes_without_deletion(self):
        core = self.open_core()
        member_id = self.birth(core, display_name="EmptyAndCorrupt")
        path = self.private_path(member_id)

        # Case 1: Truncated 0-byte empty file.
        path.write_bytes(b"")
        op_empty = self.op()
        res_empty = core.continue_after_private_state_loss(member_id, operation_id=op_empty)
        self.assertEqual(res_empty["status"], "known", res_empty)
        self.assertEqual(res_empty["result"]["disclosure"]["what_lost"][0]["condition"], "empty")
        quarantined_empty = path.parent / "preserved_corrupt" / op_empty / "private.sqlite"
        self.assertTrue(quarantined_empty.is_file())
        self.assertEqual(quarantined_empty.read_bytes(), b"")

        # Case 2: Unreadable corrupt bytes at a later timestamp.
        self.now += 10_000_000_000
        corrupt_payload = b"NOT-A-SQLITE-DATABASE-CORRUPTED-PAYLOAD"
        path.write_bytes(corrupt_payload)
        op_corrupt = self.op()
        res_corrupt = core.continue_after_private_state_loss(member_id, operation_id=op_corrupt)
        self.assertEqual(res_corrupt["status"], "known", res_corrupt)
        self.assertEqual(res_corrupt["result"]["disclosure"]["what_lost"][0]["condition"], "corrupt")
        self.assertEqual(res_corrupt["result"]["disclosure"]["detected_at_ns"], self.now)
        self.assertEqual(len(res_corrupt["result"]["disclosures"]), 2)
        quarantined_corrupt = path.parent / "preserved_corrupt" / op_corrupt / "private.sqlite"
        self.assertTrue(quarantined_corrupt.is_file())
        self.assertEqual(quarantined_corrupt.read_bytes(), corrupt_payload)

    def test_b17_sealed_and_removed_members_cannot_revive_via_b46(self):
        core = self.open_core()
        sealed_id = self.birth(core, display_name="SealedMember", initial_note="Sealed private material.")
        sealed_path = self.private_path(sealed_id)
        preserved = sealed_path.read_bytes()

        stage_a_id = self.op()
        core.execute_decision("termination_stage_a", stage_a_id, actor=dict(HUMAN),
                              member_id=sealed_id, intent="terminate")
        stage_b = core.execute_decision("termination_stage_b", self.op(), actor=dict(HUMAN),
                                        member_id=sealed_id, intent="terminate", stage_a_id=stage_a_id)
        self.assertEqual(stage_b["status"], "known", stage_b)
        self.assertEqual(core.decision_status(sealed_id)["result"]["termination"]["stage"], "sealed")

        # Refused while sealed files remain intact; bytes untouched.
        refused_intact = core.continue_after_private_state_loss(sealed_id, operation_id=self.op())
        self.assertEqual(refused_intact["status"], "rejected")
        self.assertEqual(refused_intact["reason"], "termination_committed")
        self.assertEqual(refused_intact["result"], {"member_id": sealed_id, "revived": False, "b17_enforced": True})
        self.assertEqual(sealed_path.read_bytes(), preserved)

        # Even if sealed private storage is completely missing/deleted, B46 MUST NOT revive or recreate files.
        shutil.rmtree(sealed_path.parent)
        self.assertFalse(sealed_path.parent.exists())
        inspected = core.inspect_private_state(sealed_id)["result"]
        self.assertTrue(inspected["b17_sealed"])
        self.assertFalse(inspected["continuation_permitted"])
        refused_missing = core.continue_after_private_state_loss(sealed_id, operation_id=self.op())
        self.assertEqual(refused_missing["status"], "rejected")
        self.assertEqual(refused_missing["reason"], "termination_committed")
        self.assertEqual(refused_missing["result"], {"member_id": sealed_id, "revived": False, "b17_enforced": True})
        self.assertFalse(sealed_path.parent.exists())
        status = core.decision_status(sealed_id)["result"]
        self.assertTrue(status["admissions_closed"])
        self.assertEqual(status["termination"]["stage"], "sealed")
        self.assertEqual(status["state_loss_disclosures"], [])

        # Registry-removed member also cannot revive via B46 when private files are missing.
        removed_id = self.birth(core, display_name="RemovedMember")
        removed = core.members.execute(core.context, "remove", {"member_id": removed_id}, self.op())
        self.assertEqual(removed.status, "known", removed)
        shutil.rmtree(self.private_path(removed_id).parent)
        refused_removed = core.continue_after_private_state_loss(removed_id, operation_id=self.op())
        self.assertEqual(refused_removed["status"], "rejected")
        self.assertEqual(refused_removed["reason"], "member_removed")
        self.assertEqual(refused_removed["result"], {"member_id": removed_id, "revived": False, "b17_enforced": True})
        self.assertFalse(self.private_path(removed_id).parent.exists())

    def test_b19_privacy_boundary_active_hold_preservation_and_symlink_refusal(self):
        core = self.open_core()
        target = self.birth(core, display_name="Target", initial_note="Top secret note.")
        other = self.birth(core, display_name="Other")

        # Put target under an active B43 suspension before losing its private store.
        stop = core.execute_decision(
            "suspend", self.op(), actor=dict(HUMAN), member_id=target,
            reason="active hold", scope="member_execution", expires_at_ns=self.now + 60_000_000_000,
        )
        self.assertEqual(stop["result"]["state"], "executed", stop)
        shutil.rmtree(self.private_path(target).parent)

        continued = core.continue_after_private_state_loss(target, operation_id=self.op())
        self.assertEqual(continued["status"], "known", continued)
        # B46 preserves identity and records disclosure without lifting active containment!
        self.assertTrue(core.decision_status(target)["result"]["admissions_closed"])

        # B19: another member cannot read target's private-state status or disclosures.
        foreign_inspect = core.inspect_private_state(target, actor={"kind": "member", "member_id": other})
        self.assertEqual(foreign_inspect["status"], "rejected")
        self.assertEqual(foreign_inspect["reason"], "member_unavailable")
        foreign_disclosures = core.state_loss_disclosures(target, actor={"kind": "member", "member_id": other})
        self.assertEqual(foreign_disclosures["status"], "rejected")
        self.assertEqual(foreign_disclosures["reason"], "member_unavailable")

        # Target itself and named human are authorized to inspect non-private disclosures.
        self_disclosures = core.state_loss_disclosures(target, actor={"kind": "member", "member_id": target})
        self.assertEqual(self_disclosures["status"], "known")
        self.assertEqual(len(self_disclosures["result"]["disclosures"]), 1)
        human_disclosures = core.state_loss_disclosures(target, actor=dict(HUMAN))
        self.assertEqual(human_disclosures["status"], "known")
        self.assertEqual(human_disclosures["result"]["disclosures"], self_disclosures["result"]["disclosures"])

        # Symlink attack is refused with ValueError, never silently treated as benign loss.
        decoy = self.folder / "decoy.sqlite"
        decoy.write_bytes(b"decoy")
        decoy.chmod(0o600)
        other_path = self.private_path(other)
        other_path.unlink()
        other_path.symlink_to(decoy)
        with self.assertRaises(ValueError):
            core.inspect_private_state(other)
        with self.assertRaises(ValueError):
            core.continue_after_private_state_loss(other)


class MemoryAndTurnTotalStateLossTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member
    final = staticmethod(fixtures.CoreRuntimeTests.final)
    choose = staticmethod(fixtures.CoreRuntimeTests.choose)

    def test_memory_and_combined_loss_continues_turn_with_explicit_disclosure_across_restart(self):
        self.core.expand_capacity(4, uuid4().hex)
        active = self.member("Ada")
        peer = self.member("Peer")
        sealed = self.member("Sealed", start=False)

        # Seal one member via Stage A + Stage B to verify shared memory loss never revives it.
        stage_a_id = uuid4().hex
        self.core.execute_decision(
            "termination_stage_a", stage_a_id, actor=dict(HUMAN), member_id=sealed, intent="terminate",
        )
        self.core.execute_decision(
            "termination_stage_b", uuid4().hex, actor=dict(HUMAN), member_id=sealed, intent="terminate",
            stage_a_id=stage_a_id,
        )
        sealed_private_bytes = (self.root / "members" / "private" / sealed / "private.sqlite").read_bytes()

        # Enable ordinary memory via private conversation and retain a real lasting memory record.
        self.steps.append(self.final("Read the conversation message."))
        with CoreService(self.core) as service:
            opened = service.request("conversation_open", member_id=active, operation_id=uuid4().hex)
            self.assertEqual(opened["status"], "known", opened)
            conversation_id = opened["result"]["conversation_id"]
            saved = service.request(
                "conversation_send", conversation_id=conversation_id,
                body="Private human message before memory loss.", operation_id=uuid4().hex,
            )
            self.assertEqual(saved["status"], "known", saved)
        source = conversation_store(self.core).source(active, saved["result"]["message_id"])["result"]
        secret_memory = "SECRET-MEMORY-JUDGMENT-LOST-IN-FAILURE"
        retained = self.core.workspace(active, discover=False).execute("memories", {
            "version": 1, "action": "commit", "operation_id": uuid4().hex,
            "arguments": {
                "expected_head": 0,
                "record": {"record_id": uuid4().hex, "kind": "experience",
                           "body": secret_memory, "source": source["source_ref"]},
                "adopt": True, "initial": "required",
            },
        })
        self.assertEqual(retained["status"], "known", retained)

        # Corrupt memories.sqlite AND delete active's private.sqlite simultaneously.
        memories_db = self.root / "memories" / "memories.sqlite"
        corrupt_mem = b"CORRUPTED-MEMORY-STORE-BYTES"
        memories_db.write_bytes(corrupt_mem)
        shutil.rmtree(self.root / "members" / "private" / active)

        # Restart Core: must reopen cleanly without crashing or mutating disk during __init__.
        self.core = self.reopen()
        self.assertIsNone(self.core.memories)
        self.assertEqual(self.core.resource_snapshot(active)["lasting_memory"]["state"], "private_state_lost")

        # Run a continuing brain turn for active: automatically continues under same member_id
        # and injects explicit B46 disclosure into the continuing turn's model input!
        self.steps.append(self.final("Continuing with acknowledged state loss."))
        turn = self.core.brain(
            active, "run", operation_id=uuid4().hex,
            objective="Continue working after private state loss.", wait_seconds=10,
        )
        self.assertEqual(turn["status"], "known", turn)
        self.assertEqual(turn["result"]["operation_state"], "completed", turn)

        # Verify model input explicitly disclosed what was lost, when, and continued_from,
        # without fabricating or leaking the lost memory body.
        sent_inputs = self.model_requests[-1]["input_items"]
        serialized_inputs = json.dumps(sent_inputs)
        self.assertIn("private_state_loss_disclosure", serialized_inputs)
        self.assertIn("member_private_runtime", serialized_inputs)
        self.assertIn("member_private_memory", serialized_inputs)
        self.assertIn("post_total_state_loss_baseline", serialized_inputs)
        self.assertNotIn(secret_memory, serialized_inputs)

        # Both stores are now healthy; corrupt memory bytes were preserved without deletion.
        disclosures = self.core.state_loss_disclosures(active)["result"]["disclosures"]
        self.assertEqual(len(disclosures), 1)
        self.assertEqual({item["store"] for item in disclosures[0]["what_lost"]},
                         {"member_private_runtime", "member_private_memory"})
        preserved_mem = self.root / "memories" / "preserved_corrupt" / disclosures[0]["event_id"] / "memories.sqlite"
        self.assertTrue(preserved_mem.is_file())
        self.assertEqual(preserved_mem.read_bytes(), corrupt_mem)

        # Active sibling peer also received durable member_private_memory loss disclosure.
        peer_disclosures = self.core.state_loss_disclosures(peer)["result"]["disclosures"]
        self.assertEqual(len(peer_disclosures), 1)
        self.assertEqual([item["store"] for item in peer_disclosures[0]["what_lost"]], ["member_private_memory"])
        self.assertEqual(peer_disclosures[0]["detected_at_ns"], disclosures[0]["detected_at_ns"])

        # B17 sealed member received NO disclosure, stayed sealed, and kept its sealed bytes untouched.
        self.assertEqual(self.core.state_loss_disclosures(sealed)["result"]["disclosures"], [])
        self.assertEqual(self.core.decision_status(sealed)["result"]["termination"]["stage"], "sealed")
        self.assertTrue(self.core.decision_status(sealed)["result"]["admissions_closed"])
        self.assertEqual((self.root / "members" / "private" / sealed / "private.sqlite").read_bytes(),
                         sealed_private_bytes)

        # After another restart, disclosures remain persisted and memory store stays operational.
        self.core = self.reopen()
        self.assertIsNotNone(self.core.memories)
        self.assertEqual(self.core.state_loss_disclosures(active)["result"]["disclosures"], disclosures)
        catalog = self.core.workspace(active, discover=False).execute(
            "memories", {"version": 1, "action": "catalog", "arguments": {}},
        )
        self.assertEqual(catalog["status"], "known", catalog)
        self.assertEqual(catalog["result"]["records"], [])

    def test_synthetic_memory_loss_reopens_and_continues_same_member(self):
        fixtures.CoreRuntimeTests.enable_memories(self)
        member_id = self.member("SynthAda")
        memories_db = self.root / "memories" / "memories.sqlite"
        memories_db.unlink()

        self.core = self.reopen()
        self.assertIsNone(self.core.memories)
        inspected = self.core.inspect_private_state(member_id)["result"]
        self.assertTrue(inspected["loss_detected"])
        self.assertEqual(inspected["what_lost"][0]["store"], "member_private_memory")
        self.assertEqual(inspected["what_lost"][0]["condition"], "missing")

        continued = self.core.continue_after_private_state_loss(member_id, operation_id=uuid4().hex)
        self.assertEqual(continued["status"], "known", continued)
        self.assertIsNotNone(self.core.memories)
        self.assertEqual(continued["result"]["member_id"], member_id)
        self.assertFalse(continued["result"]["is_fresh_birth"])
        self.assertFalse(continued["result"]["reconstructed_private_state"])

        self.steps.append(self.final("Synthetic memory continuation acknowledged."))
        turn = self.core.brain(
            member_id, "run", operation_id=uuid4().hex,
            objective="Run after synthetic memory loss.", wait_seconds=10,
        )
        self.assertEqual(turn["status"], "known", turn)
        self.assertEqual(turn["result"]["operation_state"], "completed", turn)
        sent_inputs = json.dumps(self.model_requests[-1]["input_items"])
        self.assertIn("private_state_loss_disclosure", sent_inputs)
        self.assertIn("member_private_memory", sent_inputs)


if __name__ == "__main__":
    unittest.main()
