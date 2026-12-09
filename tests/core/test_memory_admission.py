"""Ordered disclosure through synthetic source and offline DeepSeek serializers.

The synthetic source explicitly supports a hard output allowance. These tests
prove Core memory semantics, not real ChatGPT compatibility or provider spend.
"""

import json
import threading
import time
import unittest
from uuid import uuid4

from reef.brains import ContextCompactionPolicy, DeepSeekResponsesModel, ModelStepError
from reef.core import CoreApiKeyAccess
from tests.core._memory_model import SyntheticBudgetedMemoryModel, SyntheticMemoryAccess
from tests.core import test_runtime as fixtures


class MemoryAdmissionTests(unittest.TestCase):
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member
    choose = staticmethod(fixtures.CoreRuntimeTests.choose)
    final = staticmethod(fixtures.CoreRuntimeTests.final)

    def setUp(self):
        fixtures.CoreRuntimeTests.setUp(self)
        fixtures.CoreRuntimeTests.enable_memories(self)
        self.wire_requests, self.transport_attempts = [], []
        self.at_send_guard = False
        self.before_send_guard = lambda request: None
        self.after_send_guard = lambda request: None
        self.during_disclosure = lambda: None
        self.observe_policy = lambda manifest: None
        owner = self

        class OAuthIO:
            def __init__(self, root, *, host_id=None):
                pass

            def host_identity(self):
                return "urn:uuid:00000000-0000-4000-8000-000000000001"

            def bind(self, broker, reference):
                record = {"subject": "core-account", "access_token": "synthetic-access-token",
                    "refresh_token": "synthetic-refresh-token",
                    "expires_ns": time.time_ns() + 3_600_000_000_000}
                broker.register_oauth(reference, load=lambda: record, save=lambda value: None,
                    refresh=lambda value: owner.fail("Unexpected credential refresh"),
                    expected_subject="core-account")

        def exchange(endpoint, body, guard, arguments):
            wire = json.loads(body)
            self.transport_attempts.append(wire)
            self.before_send_guard(wire)
            self.at_send_guard = True
            try:
                admitted = guard("model_request", arguments)
            finally:
                self.at_send_guard = False
            if admitted is not True:
                raise ModelStepError("model_permission_revoked")
            approved = self.disclosures[-1]
            wire_tools = wire.get("tools", [])
            if wire_tools and wire_tools[0]["type"] == "namespace":
                wire_tools = wire_tools[0]["tools"]
            self.assertEqual(wire["input"], approved["payload"]["input_items"])
            self.assertEqual(wire.get("tools", []), approved["payload"]["tools"])
            self.assertEqual(endpoint.geturl(), approved["recipient"]["endpoint"])
            self.assertEqual(wire["model"], approved["recipient"]["model"])
            self.assertEqual(approved["recipient"], approved["manifest"]["recipient"])
            self.assertNotIn("memory_manifest", wire)
            self.assertNotIn("eligible_dependencies", wire)
            self.after_send_guard(wire)
            self.wire_requests.append(wire)
            request = {"input_items": wire["input"], "tools": wire_tools}
            self.model_requests.append(request)
            if not self.steps:
                raise AssertionError("Unexpected provider request")
            selected = self.steps.popleft()
            result = selected(request) if callable(selected) else selected
            self.after_model(request)
            return {"response_id": "response_" + str(len(self.wire_requests)), **result}

        def transport(endpoint, body, headers, settings, guard, arguments, **options):
            result = exchange(endpoint, body, guard, arguments)
            response = {"id": result.pop("response_id"), "status": "completed", **result}
            return 200, ("data: " + json.dumps({"type": "response.completed", "response": response})
                         + "\n\n").encode()

        def models(root, **configuration):
            return SyntheticMemoryAccess(root, **configuration, oauth_factory=OAuthIO,
                model_factory=lambda broker, **options: SyntheticBudgetedMemoryModel(broker, exchange))

        def api_models(root, **configuration):
            return CoreApiKeyAccess(root, **configuration,
                model_factory=lambda broker, **options: DeepSeekResponsesModel(
                    broker, **options, transport=transport))

        disclose = self.factories["memory_disclosure"]

        def policy(*arguments):
            allowed = disclose(*arguments)
            self.observe_policy(arguments[3])
            if self.at_send_guard:
                self.during_disclosure()
            return allowed

        self.factories.update(model_access_factory=models, api_model_access_factory=api_models,
                              memory_disclosure=policy)
        self.core = self.reopen()

    @staticmethod
    def record():
        return {"record_id": "4" * 32, "kind": "self_description",
            "body": "Synthetic retained judgment alpha.",
            "source": {"source_id": "synthetic:revision-fixture", "revision": "v1",
                       "content_sha256": "d" * 64}}

    @staticmethod
    def memory(session, action, arguments, operation_id=None):
        command = {"version": 1, "action": action, "arguments": arguments}
        if operation_id is not None:
            command["operation_id"] = operation_id
        return session.execute("memories", command)

    def retain(self, member, *, connection_id="reef-core"):
        self.set_source(self.core, member, 0, connection_id=connection_id)
        result = self.memory(self.core.workspace(member), "commit", {"expected_head": 0,
            "record": self.record(), "adopt": True, "initial": "optional"}, uuid4().hex)
        self.assertEqual(result["status"], "known", result)
        return result

    def set_source(self, core, member, epoch, *, connection_id="reef-core", **changes):
        source = self.record()["source"]
        observation = {"revision": source["revision"], "content_sha256": source["content_sha256"],
            "current": True, "readable": True, "use_allowed": True,
            "recipients": [core.memory_recipient(connection_id)], **changes}
        result = core.update_memory_source(member, source["source_id"], observation, expected_epoch=epoch)
        self.assertEqual(result.status, "known", result)
        return result

    def run_turn(self, member):
        return self.core.brain(member, "run", operation_id=uuid4().hex,
                               objective="Continue the authorized task.", wait_seconds=10)

    def test_deepseek_final_policy_matches_serialized_tools_and_recipient(self):
        member = self.member()
        self.core.register_deepseek()
        self.core.model_access("deepseek-flash").set_key("synthetic-deepseek-credential")
        self.core.bind_model(member, "deepseek-flash")
        self.retain(member, connection_id="deepseek-flash")
        self.steps.append(self.final("Continue from eligible member memory."))
        result = self.run_turn(member)
        self.assertEqual(self.disclosures[-1]["payload"]["tools"], self.transport_attempts[-1]["tools"])
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        self.assertEqual(len(self.wire_requests), 1)
        wire = self.wire_requests[0]
        self.assertIn(self.record()["body"], json.dumps(wire["input"]))
        self.assertEqual(wire["model"], "deepseek-flash")
        self.assertTrue(wire["tools"])
        self.assertTrue(all("strict" not in tool and tool["type"] == "function" for tool in wire["tools"]))
        self.assertEqual(self.disclosures[-1]["payload"]["tools"], wire["tools"])
        self.assertEqual(self.disclosures[-1]["recipient"]["endpoint"], "https://api.deepseek.com/responses")

    def test_memory_withdrawal_waits_for_final_disclosure_validation(self):
        member = self.member()
        retained = self.retain(member)
        other = self.reopen()
        attempted, finished = threading.Event(), threading.Event()
        outcomes, threads, overlapped = [], [], []

        def withdraw():
            attempted.set()
            try:
                outcomes.append(self.memory(other.workspace(member), "commit", {"expected_head": 1,
                    "withdraw": [retained["result"]["record"]]}, uuid4().hex))
            finally:
                finished.set()

        def validation():
            self.during_disclosure = lambda: None
            worker = threading.Thread(target=withdraw)
            threads.append(worker)
            worker.start()
            self.assertTrue(attempted.wait(2))
            overlapped.append(finished.wait(.2))

        self.during_disclosure = validation
        self.after_send_guard = lambda request: self.assertTrue(finished.wait(5))
        self.steps.append(self.final("Completed the already admitted request."))
        try:
            result = self.run_turn(member)
        finally:
            for worker in threads:
                worker.join(5)
                self.assertFalse(worker.is_alive(), "The ordered withdrawal did not finish")
        self.assertEqual(overlapped, [False], "Withdrawal must not commit inside final validation")
        self.assertEqual(outcomes[0]["status"], "known", outcomes)
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        self.assertIn(self.record()["body"], json.dumps(self.wire_requests[0]))
        self.steps.append(self.final("Continue after withdrawal."))
        self.assertEqual(self.run_turn(member)["result"]["operation_state"], "completed")
        self.assertNotIn(self.record()["body"], json.dumps(self.wire_requests[-1]))

    def check_change_order(self, *, before, **changes):
        member = self.member()
        original = self.retain(member)
        other = self.reopen()

        def update(request):
            self.before_send_guard = self.after_send_guard = lambda request: None
            self.set_source(other, member, 1, **changes)

        if before:
            self.before_send_guard = update
        else:
            self.after_send_guard = update
        self.steps.append(self.final("Completed an admitted request."))
        result = self.run_turn(member)
        self.assertEqual(result["result"]["operation_state"], "held" if before else "completed", result)
        self.assertEqual(len(self.transport_attempts), 1)
        self.assertEqual(len(self.wire_requests), 0 if before else 1)
        if not before:
            self.assertIn(self.record()["body"], json.dumps(self.wire_requests[0]))
        self.assertEqual(self.core.workspace(member).lookup(original["operation"]), original)
        self.steps.clear()
        self.steps.append(self.final("Continued with currently eligible context."))
        continued = (self.core.brain(member, "resume", operation_id=uuid4().hex, wait_seconds=10)
                     if before else self.run_turn(member))
        self.assertEqual(continued["result"]["operation_state"], "completed")
        self.assertNotIn(self.record()["body"], json.dumps(self.wire_requests[-1]))
        self.assertNotIn(self.record()["source"]["source_id"], json.dumps(self.wire_requests[-1]))

    def test_unreadability_before_final_guard_prevents_original_payload(self):
        self.check_change_order(before=True, readable=False)

    def test_unreadability_after_final_guard_preserves_admitted_payload(self):
        self.check_change_order(before=False, readable=False)

    def test_recipient_revocation_before_final_guard_prevents_original_payload(self):
        self.check_change_order(before=True, recipients=[])

    def test_recipient_revocation_after_final_guard_preserves_admitted_payload(self):
        self.check_change_order(before=False, recipients=[])

    def test_recipient_update_waits_for_final_disclosure_validation(self):
        member = self.member()
        self.retain(member)
        other = self.reopen()
        attempted, finished = threading.Event(), threading.Event()
        outcomes, threads, overlapped = [], [], []

        def revoke():
            attempted.set()
            try:
                outcomes.append(self.set_source(other, member, 1, recipients=[]))
            finally:
                finished.set()

        def validation():
            self.during_disclosure = lambda: None
            worker = threading.Thread(target=revoke)
            threads.append(worker)
            worker.start()
            self.assertTrue(attempted.wait(2))
            overlapped.append(finished.wait(.2))

        self.during_disclosure = validation
        self.after_send_guard = lambda request: self.assertTrue(finished.wait(5))
        self.steps.append(self.final("Finish the request admitted before revocation."))
        try:
            result = self.run_turn(member)
        finally:
            for worker in threads:
                worker.join(5)
                self.assertFalse(worker.is_alive(), "The ordered recipient update did not finish")
        self.assertEqual(overlapped, [False], "Recipient revocation must wait for final validation")
        self.assertEqual(len(outcomes), 1)
        self.assertEqual(outcomes[0].status, "known")
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        self.assertIn(self.record()["body"], json.dumps(self.wire_requests[0]))

    def compaction_steps(self):
        self.core.configure_compaction(policy=ContextCompactionPolicy(context_window_tokens=32000,
            auto_compact_token_limit=4000, retained_history_tokens=1000))

        def large(request):
            result = self.choose("memories.catalog", {}, "directory")(request)
            result["output"].extend(self.final("Source-derived beta: " + "x" * 18000)["output"])
            result["usage"] = {"input_tokens": 20, "output_tokens": 4000}
            return result

        self.steps.extend((self.choose("tools.connect", {"capability": "memories"}, "connect"),
                           large, self.final("Saved source-derived gamma."),
                           self.final("Continue from eligible context.")))

    def test_source_change_before_compaction_guard_blocks_summary_send(self):
        member = self.member()
        self.retain(member)
        other = self.reopen()
        self.compaction_steps()

        def revoke(request):
            if not request.get("tools"):
                self.set_source(other, member, 1, use_allowed=False)

        self.before_send_guard = revoke
        result = self.run_turn(member)
        self.assertEqual(result["result"]["operation_state"], "held", result)
        self.assertEqual(len(self.wire_requests), 2)
        self.assertEqual(len(self.transport_attempts), 3)
        self.assertEqual(self.disclosures[-1]["manifest"]["purpose"], "compaction")

    def test_source_change_after_summary_response_filters_saved_summary(self):
        member = self.member()
        self.retain(member)
        other = self.reopen()
        self.compaction_steps()

        def revoke(request):
            if not request["tools"]:
                self.set_source(other, member, 1, readable=False)

        self.after_model = revoke
        result = self.run_turn(member)
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        self.assertEqual(len(self.wire_requests), 4)
        last = json.dumps(self.wire_requests[-1])
        for text in (self.record()["body"], "Source-derived beta", "Saved source-derived gamma."):
            self.assertNotIn(text, last)
        self.assertEqual(sum(not request.get("tools") for request in self.wire_requests), 1)

    def test_source_update_racing_summary_install_cannot_escape_in_next_request(self):
        member = self.member()
        self.retain(member)
        other = self.reopen()
        self.compaction_steps()
        attempted, finished = threading.Event(), threading.Event()
        threads, overlapped, outcomes = [], [], []

        def revoke():
            attempted.set()
            try:
                outcomes.append(self.set_source(other, member, 1, readable=False))
            finally:
                finished.set()

        def observe(manifest):
            if manifest["purpose"] != "summary_install":
                return
            self.observe_policy = lambda manifest: None
            worker = threading.Thread(target=revoke)
            threads.append(worker)
            worker.start()
            self.assertTrue(attempted.wait(2))
            overlapped.append(finished.wait(.2))

        def before_send(request):
            if threads:
                self.assertTrue(finished.wait(5))

        self.observe_policy, self.before_send_guard = observe, before_send
        try:
            result = self.run_turn(member)
        finally:
            for worker in threads:
                worker.join(5)
                self.assertFalse(worker.is_alive(), "The source update after summary admission did not finish")
        self.assertEqual(overlapped, [False])
        self.assertEqual(len(outcomes), 1)
        # A change after installation admission can either refresh before the
        # next preparation or reject an already prepared request at its guard.
        self.assertIn(result["result"]["operation_state"], {"completed", "held"})
        for request in self.wire_requests[3:]:
            for text in (self.record()["body"], "Source-derived beta", "Saved source-derived gamma."):
                self.assertNotIn(text, json.dumps(request))
        self.steps.clear()
        self.steps.append(self.final("Continue after the ordered source update."))
        continued = (self.core.brain(member, "resume", operation_id=uuid4().hex, wait_seconds=10)
                     if result["result"]["operation_state"] == "held" else self.run_turn(member))
        self.assertEqual(continued["result"]["operation_state"], "completed")
        self.assertNotIn("Saved source-derived gamma.", json.dumps(self.wire_requests[-1]))

    def test_resume_reconciles_original_commit_without_restoring_source_held_context(self):
        member = self.member()
        retained = self.retain(member)
        committed = []

        def lose_reply(event):
            if event == "memory_committed":
                committed.append(event)
                raise TimeoutError("Injected reply loss after the original commit")

        self.core.memories.checkpoint = lose_reply
        self.steps.extend((self.choose("tools.connect", {"capability": "memories"}, "connect"),
            self.choose("memories.commit", {"expected_head": 1,
                "current": retained["result"]["record"]}, "adopt-original"),
            self.final("Continue after recovering the original effect.")))
        original = self.run_turn(member)
        self.assertEqual(original["result"]["operation_state"], "unknown", original)
        self.assertEqual(committed, ["memory_committed"])
        self.set_source(self.reopen(), member, 1, readable=False)
        self.core = self.reopen()
        resumed = self.core.brain(member, "resume", operation_id=uuid4().hex, wait_seconds=10)
        self.assertEqual(resumed["result"]["operation_state"], "completed", resumed)
        self.assertEqual(len(self.wire_requests), 3)
        self.assertNotIn(self.record()["body"], json.dumps(self.wire_requests[-1]))
        self.assertIn("original_operation_status", json.dumps(self.wire_requests[-1]))
        catalog = self.memory(self.core.workspace(member), "catalog", {})
        self.assertEqual(catalog["result"]["head"], 2)


if __name__ == "__main__":
    unittest.main()
