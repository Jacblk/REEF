"""The operator can isolate an uncertain DeepSeek turn without repeating it."""

from contextlib import closing
import json
import sqlite3
import threading
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.brains import DeepSeekResponsesModel
from reef.core import CoreService
from reef.core._impl.api_keys import CoreApiKeyAccess
from tests.core import test_runtime as fixtures
from tests.core import test_private_chat as chat


class DeepSeekRecoveryTests(unittest.TestCase):
    member = fixtures.CoreRuntimeTests.member
    reopen = fixtures.CoreRuntimeTests.reopen
    completed = chat.PrivateChatTests.completed

    def setUp(self):
        fixtures.CoreRuntimeTests.setUp(self)
        self.sent = []

        def model(broker, **options):
            return DeepSeekResponsesModel(broker, transport=self.exchange, **options)

        def access(root, **options):
            return CoreApiKeyAccess(root, model_factory=model, **options)

        self.factories["api_model_access_factory"] = access
        self.core = self.reopen()
        self.core.register_deepseek()
        self.core.model_access("deepseek-flash").set_key("offline-test-key")
        self.target = self.member(bind_account=False)
        self.core.bind_model(self.target, "deepseek-flash")

    def exchange(self, endpoint, body, *args, **kwargs):
        self.sent.append(json.loads(body))
        if len(self.sent) == 1:
            return 200, b'event: response.created\ndata: {"type":"response.created"}\n\n'
        response = {"id": "resp_second", "status": "completed",
                    **fixtures.CoreRuntimeTests.final("Finished an independent request")}
        return 200, ("event: response.completed\ndata: " + json.dumps({
            "type": "response.completed", "response": response}) + "\n\n").encode()

    def interrupt_stream(self, service):
        self.chat = service.request("conversation_open", member_id=self.target,
            operation_id=uuid4().hex)["result"]["conversation_id"]
        saved = service.request("conversation_send", conversation_id=self.chat,
            body="First private question", operation_id=uuid4().hex)
        self.original = saved["result"]["wake"]["operation_id"]
        receipt = self.completed(service, self.original)["result"]
        self.assertEqual(receipt["state"], "unknown", receipt)
        self.assertEqual(receipt["outcome"]["reason"], "model_stream_unconfirmed", receipt)
        self.assertEqual(len(self.sent), 1)
        return {"member_id": self.target, "target_operation_id": self.original}

    def test_review_correlates_the_original_and_does_not_dispatch(self):
        with CoreService(self.core) as service:
            args = self.interrupt_stream(service)
            refused = service.request("conversation_send", conversation_id=self.chat,
                body="Next question", operation_id=uuid4().hex)
            self.assertEqual(refused["result"]["wake"]["reason"], "original_operation_unresolved")
            check = service.request("model_recovery_check", **args)
            self.assertEqual(check["status"], "known", check)
            review = check["result"]
            self.assertEqual(review["target_operation_id"], self.original)
            self.assertEqual(review["provider"], "DeepSeek")
            self.assertEqual(review["reason"], "model_stream_unconfirmed")
            self.assertEqual(review["model_requests"], 1)
            self.assertEqual(len(review["confirmation"]), 64)
            self.assertNotIn("First private question", str(review))
            self.assertNotIn("offline-test-key", str(review))
            self.assertEqual(len(self.sent), 1)
            self.assertEqual(service.request("model_recovery_check", member_id=self.target,
                target_operation_id=uuid4().hex)["status"], "rejected")

    def test_confirmation_is_bound_to_one_turn_and_allows_only_new_work(self):
        with CoreService(self.core) as service:
            args = self.interrupt_stream(service)
            checked = service.request("model_recovery_check", **args)["result"]
            command = {**args, "operation_id": uuid4().hex, "confirmation": checked["confirmation"]}
            stale = {**command, "operation_id": uuid4().hex, "confirmation": "0" * 64}
            self.assertEqual(service.request("model_recovery_fence", **stale)["reason"],
                             "model_recovery_changed")
            applied = service.request("model_recovery_fence", **command)
            self.assertEqual(applied["status"], "known", applied)
            self.assertEqual(applied["result"]["outcome"]["generation"], checked["generation"] + 1)
            self.assertEqual(len(self.sent), 1)
        with CoreService(self.reopen()) as service:
            self.assertEqual(applied, service.request("model_recovery_fence", **command))
            self.assertEqual(applied, service.request("lookup", operation_id=command["operation_id"]))
            prior = service.request("lookup", operation_id=self.original)["result"]["outcome"]
            self.assertEqual(prior["operation_state"], "unknown")
            self.assertEqual(prior["reason"], "model_stream_unconfirmed")
            self.assertEqual(prior["fenced_by"], command["operation_id"])
            self.assertEqual(service.request("model_recovery_fence",
                **{**command, "operation_id": uuid4().hex})["status"], "rejected")
            self.assertEqual(len(self.sent), 1)
            fresh = service.request("conversation_send", conversation_id=self.chat,
                body="An independent question", operation_id=uuid4().hex)
            next_wake = fresh["result"]["wake"]
            self.assertEqual(next_wake["state"], "admitted", fresh)
            result = self.completed(service, next_wake["operation_id"])
            self.assertEqual(result["result"]["outcome"]["operation_state"], "completed", result)
            self.assertEqual(len(self.sent), 2)
            self.assertIn("An independent question", str(self.sent[-1]))
            page = service.request("conversation_history", conversation_id=self.chat, before=0, limit=32)
            self.assertEqual(page["result"]["messages"][0]["wake"]["activity_state"], "isolated")
        old = self.reopen().brain(self.target, "lookup", operation_id=self.original)
        self.assertEqual(old["result"]["operation_state"], "unknown")
        self.assertEqual(old["result"]["brain"]["generation"], checked["generation"])

    def test_history_tracks_a_resumed_activity_and_isolation_by_its_original_id(self):
        entered, release = threading.Event(), threading.Event()
        exchange = self.exchange

        def controlled(*args, **kwargs):
            if not entered.is_set():
                entered.set()
                return 429, b"{}"
            if not release.wait(5):
                raise AssertionError("Test did not release the resumed step")
            return exchange(*args, **kwargs)

        self.exchange = controlled
        with CoreService(self.core) as service:
            chat_id = service.request("conversation_open", member_id=self.target,
                operation_id=uuid4().hex)["result"]["conversation_id"]
            saved = service.request("conversation_send", conversation_id=chat_id, body="Resume once",
                operation_id=uuid4().hex)
            original = saved["result"]["wake"]["operation_id"]
            def history():
                page = service.request("conversation_history", conversation_id=chat_id, before=0, limit=32)
                return page["result"]["messages"][0]["wake"]
            first = self.completed(service, original)["result"]
            self.assertEqual(first["outcome"]["operation_state"], "held", first)
            self.assertEqual(history()["activity_state"], "held")
            resume = uuid4().hex
            try:
                accepted = service.request("resume", member_id=self.target, operation_id=resume)
                self.assertEqual(accepted["status"], "known", accepted)
                self.assertIn(history()["activity_state"], {"accepted", "running"})
                self.assertIsNone(history()["reason"])
            finally:
                release.set()
            resumed = self.completed(service, resume)["result"]
            self.assertEqual(resumed["state"], "unknown", resumed)
            self.assertEqual(history()["activity_state"], "unknown")
            self.assertEqual(history()["reason"], "model_stream_unconfirmed")
            target = {"member_id": self.target, "target_operation_id": original}
            check = service.request("model_recovery_check", **target)
            self.assertEqual(check["status"], "known", check)
            fence = uuid4().hex
            isolated = service.request("model_recovery_fence", **target, operation_id=fence,
                confirmation=check["result"]["confirmation"])
            self.assertEqual(isolated["status"], "known", isolated)
            self.assertEqual(history()["activity_state"], "isolated")
            resumed = service.request("lookup", operation_id=resume)["result"]
            self.assertEqual(resumed["outcome"]["fenced_by"], fence)
            self.assertEqual(resumed["outcome"]["operation_state"], "unknown")
            self.assertEqual(len(self.sent), 1)
        with CoreService(self.reopen()) as service:
            self.assertEqual(history()["activity_state"], "isolated")

    def test_startup_invitation_can_be_isolated_without_replaying_the_wake(self):
        with CoreService(self.core) as service:
            service.poll_startup_wakes()
            original = self.core.startup_wake(self.target)["operation_id"]
            first = self.completed(service, original)
            self.assertEqual(first["result"]["state"], "unknown", first)
            target = {"member_id": self.target, "target_operation_id": original}
            checked = service.request("model_recovery_check", **target)
            self.assertEqual(checked["status"], "known", checked)
            self.assertEqual(checked["result"]["request_kind"], "autonomous")
            isolated = service.request("model_recovery_fence", **target, operation_id=uuid4().hex,
                confirmation=checked["result"]["confirmation"])
            self.assertEqual(isolated["status"], "known", isolated)
            service.poll_startup_wakes()
            self.assertEqual(len(self.sent), 1)
            task = uuid4().hex
            fresh = service.request("run", member_id=self.target, operation_id=task, objective="New request")
            self.assertEqual(fresh["status"], "known", fresh)
            self.assertEqual(self.completed(service, task)["result"]["outcome"]["operation_state"], "completed")
            self.assertEqual(len(self.sent), 2)

    def test_unsettled_tool_or_second_request_blocks_isolation_even_with_a_previous_review(self):
        with CoreService(self.core) as service:
            args = self.interrupt_stream(service)
            review = service.request("model_recovery_check", **args)["result"]
            with closing(sqlite3.connect(self.root / "resources" / "ledger.sqlite3")) as db:
                for kind, state in (("tool", "active"), ("model", "unknown")):
                    with self.subTest(kind=kind):
                        effect = uuid4().hex
                        db.execute("INSERT INTO dispatches VALUES (?,?,?,?)", (self.original, effect, kind, state))
                        db.commit()
                        self.assertEqual(service.request("model_recovery_check", **args)["reason"],
                                         "effects_unresolved")
                        result = service.request("model_recovery_fence", **args, operation_id=uuid4().hex,
                                                 confirmation=review["confirmation"])
                        self.assertEqual(result["reason"], "effects_unresolved")
                        db.execute("DELETE FROM dispatches WHERE dispatch_id=?", (effect,))
                        db.commit()
            self.assertEqual(len(self.sent), 1)
            self.assertEqual(service.request("read", member_id=self.target)["result"]["generation"],
                             review["generation"])

    def test_interruption_before_rotation_only_allows_lookup_of_the_pending_control(self):
        with CoreService(self.core) as service:
            args = self.interrupt_stream(service)
            review = service.request("model_recovery_check", **args)["result"]
            control = uuid4().hex
            with patch.object(self.core, "rotate_model", side_effect=OSError("interrupted handoff")):
                lost = service.request("model_recovery_fence", **args, operation_id=control,
                                       confirmation=review["confirmation"])
            self.assertEqual(lost["status"], "unknown", lost)
            pending = service.request("model_recovery_check", **args)
            self.assertEqual(pending["reason"], "model_recovery_pending", pending)
            self.assertEqual(pending["result"], {**args, "operation_id": control})
            retry = service.request("model_recovery_fence", **args, operation_id=uuid4().hex,
                                    confirmation=review["confirmation"])
            self.assertEqual(retry["status"], "rejected", retry)
            self.assertEqual(retry["reason"], "model_recovery_pending")
            receipt = service.request("lookup", operation_id=control)["result"]
            self.assertEqual(receipt["state"], "refused", receipt)
            self.assertEqual(receipt["outcome"]["reason"], "model_rotation_not_applied")
            self.assertEqual(service.request("read", member_id=self.target)["result"]["generation"],
                             review["generation"])
            self.assertEqual(service.request("model_recovery_check", **args)["status"], "known")
            self.assertEqual(len(self.sent), 1)

    def test_lost_resource_commit_reconciles_only_the_recorded_rotation_at_restart(self):
        with CoreService(self.core) as service:
            args = self.interrupt_stream(service)
            checked = service.request("model_recovery_check", **args)["result"]
            command = {**args, "operation_id": uuid4().hex, "confirmation": checked["confirmation"]}
            # Fail the resource commit after the brain has durably fenced the old generation.
            with closing(sqlite3.connect(self.root / "resources" / "ledger.sqlite3")) as db:
                db.execute("""CREATE TRIGGER lose_commit BEFORE INSERT ON grants WHEN new.state='ended'
                            BEGIN SELECT RAISE(ABORT, 'fixture unavailable'); END""")
                lost = service.request("model_recovery_fence", **command)
                self.assertEqual(lost["status"], "unknown", lost)
                db.execute("DROP TRIGGER lose_commit")
        with CoreService(self.reopen()) as service:
            receipt = service.request("lookup", operation_id=command["operation_id"])["result"]
            self.assertEqual(receipt["state"], "settled", receipt)
            self.assertEqual(receipt["outcome"]["generation"], checked["generation"] + 1)
            self.assertEqual(len(self.sent), 1)
            original = service.request("lookup", operation_id=self.original)["result"]
            self.assertEqual(original["outcome"]["operation_state"], "unknown")
            self.assertEqual(original["outcome"]["fenced_by"], command["operation_id"])
            self.assertEqual(service.request("read", member_id=self.target)["result"]["generation"],
                             checked["generation"] + 1)
