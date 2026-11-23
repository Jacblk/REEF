"""Rules through Session and fresh file-backed legacy state.

Portable checks replace POSIX ownership/locking/fsync only. They do not establish
Linux account isolation, concurrent writer safety, or power-loss durability.
"""

import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from prototypes.capabilities import Context, Session
from prototypes.capabilities.rules import RulesAdapter
from prototypes.capabilities.wakeup import WakeupAdapter
from prototypes.g4_cognition.trial_windows import WindowStore, live_boot


LEGACY = Path(__file__).resolve().parents[1] / "g4_cognition"
sys.path.insert(0, str(LEGACY))
try:
    spec = importlib.util.spec_from_file_location("rules_file_fixture", LEGACY / "test_revision_store.py")
    fixture = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fixture)
finally:
    sys.path.pop(0)
store = fixture.store


class FileEntry:
    """The existing entry/publisher seam backed by new disposable files."""

    def __init__(self, role, *, authorization_reply=None, lose_publish_reply=False,
                 alter_publish_receipt=False):
        self.role = role
        self.authorization_reply = authorization_reply
        self.lose_publish_reply = lose_publish_reply
        self.alter_publish_receipt = alter_publish_receipt

    def open(self):
        return store.handle(self.role, {"op": "open"})

    def lookup(self, operation):
        return store.handle(self.role, {"op": "query", "operation": operation})

    def authorize(self, request):
        if self.authorization_reply is not None:
            return self.authorization_reply
        return store.handle(self.role, request)

    def publish(self, request):
        receipt = store.publish(self.role, fixture.UID, fixture.GID, request)
        if self.lose_publish_reply:
            raise ConnectionError("The private-entry transport lost the committed reply")
        if self.alter_publish_receipt:
            receipt = {**receipt, "reason": "Altered transport receipt."}
        return {"receipt": receipt, "head": store.sha((self.role / "head.json").read_bytes())}


class RulesTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="reef-capability-rules-")
        self.addCleanup(scratch.cleanup)
        self.role = Path(scratch.name) / "B"
        fixture.create_entry(self.role)
        self.native_geteuid = getattr(store.os, "geteuid", None)
        boundaries = fixture.portable_boundaries(self.role)
        boundaries.__enter__()
        self.addCleanup(boundaries.__exit__, None, None, None)
        self.context = Context("B", "rules-test", "233cba9d-0c64-47b9-82ad-c75b42d8e2b6")
        self.api = FileEntry(self.role)
        self.session = self.new_session()

    def new_session(self, api=None, context=None):
        context = context or self.context
        return Session(context, [RulesAdapter(context, api or self.api)], authorize=lambda *args: True)

    def read(self, version=None, session=None):
        arguments = {} if version is None else {"version": version}
        return (session or self.session).execute("rules", {"version": 1, "action": "read", "arguments": arguments})

    def revision(self, operation="ab" * 16):
        current = self.read()["result"]
        request = fixture.request_fixture(current)
        return {"version": 1, "action": "revise", "operation_id": operation,
                "arguments": {key: value for key, value in request.items()
                              if key not in ("op", "operation", "guest_boot")}}

    def test_current_rule_is_discovered_without_exposing_unrelated_history(self):
        observed = self.read()
        self.assertEqual(observed["status"], "known")
        self.assertEqual(set(observed["result"]), {"rule", "generation", "head_sha256"})
        self.assertEqual(observed["result"]["generation"], 6)
        self.assertEqual(observed["result"]["rule"]["rule_version"], "bounded-rest-deferral-v1")

    def test_revision_publishes_once_under_the_authenticated_guest(self):
        command = self.revision()
        observed = self.session.execute("rules", command)
        self.assertEqual(observed["status"], "known")
        self.assertEqual(observed["result"]["receipt"]["generation"], 7)
        self.assertEqual(observed["result"]["receipt"]["guest_boot"], self.context.guest_boot)
        current = self.read()["result"]
        self.assertEqual(current["generation"], 7)
        self.assertEqual(current["rule"], observed["result"]["receipt"])
        replay = self.session.execute("rules", command)
        self.assertEqual(replay, observed)

    def test_new_session_recovers_the_original_revision_without_republishing(self):
        published = self.session.execute("rules", self.revision())
        later = Context("B", "rules-test", "3015fe9a-cedb-4191-aecb-776a5a9c6a69")
        reopened = self.new_session(context=later)
        found = reopened.lookup(published["operation"])
        self.assertEqual(found["status"], "known")
        self.assertEqual(found["result"], published["result"])
        self.assertEqual(self.read(session=reopened)["result"]["generation"], 7)

    def test_historical_read_never_activates_an_old_rule(self):
        original = self.read()["result"]["rule"]
        self.session.execute("rules", self.revision())
        historical = self.read("bounded-rest-deferral-v1")
        self.assertEqual(historical["status"], "known")
        self.assertEqual(historical["result"], {"rule": original})
        self.assertEqual(self.read()["result"]["rule"]["rule_version"], "bounded-rest-deferral-v2")

    def test_changed_payload_under_the_original_operation_is_rejected(self):
        command = self.revision()
        published = self.session.execute("rules", command)
        command["arguments"]["reason"] = "A different reason."
        rejected = self.new_session().execute("rules", command)
        self.assertEqual(rejected["status"], "rejected")
        self.assertEqual(rejected["reason"], "operation_conflict")
        self.assertEqual(self.session.lookup(published["operation"])["result"], published["result"])

    def test_unknown_authorization_does_not_claim_noncommit_or_publish(self):
        command = self.revision()
        command["arguments"]["rule_sha256"] = "00" * 32
        result = self.session.execute("rules", command)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(self.read()["result"]["generation"], 6)

    def test_denied_or_mismatched_authorization_cannot_publish(self):
        command = self.revision()
        for reply in ({"status": "denied"}, {"status": "authorized", "request": {"op": "submit-rule"}}):
            with self.subTest(reply=reply):
                denied = self.new_session(FileEntry(self.role, authorization_reply=reply))
                self.assertEqual(denied.execute("rules", command)["status"], "rejected")
                self.assertEqual(self.read()["result"]["generation"], 6)

    def test_lost_publication_reply_is_unknown_until_original_lookup(self):
        dropping = self.new_session(FileEntry(self.role, lose_publish_reply=True))
        lost = dropping.execute("rules", self.revision())
        self.assertEqual(lost["status"], "unknown")
        recovered = self.new_session().lookup(lost["operation"])
        self.assertEqual(recovered["status"], "known")
        self.assertEqual(recovered["result"]["receipt"]["operation"], "ab" * 16)
        self.assertEqual(self.read()["result"]["generation"], 7)

    def test_missing_history_retains_the_durable_pause_after_restoration(self):
        command = self.revision()
        head = self.read()["result"]["head_sha256"]
        missing = self.role / "return" / "editions" / (head + ".json")
        original = missing.read_bytes()
        missing.unlink()
        observed = self.read()
        self.assertEqual(observed["status"], "unknown")
        self.assertEqual(observed["result"], {"writes_paused": True})
        missing.write_bytes(original)
        reopened = self.new_session()
        self.assertEqual(self.read(session=reopened)["result"], {"writes_paused": True})
        stopped = reopened.execute("rules", command)
        self.assertEqual(stopped["status"], "unknown")
        self.assertEqual(reopened.lookup(stopped["operation"])["result"], {"writes_paused": True})
        description = reopened.describe()[0]["commands"]["read"]
        self.assertIn("safety_pause", description["effects"])

    def test_mismatched_publication_receipt_is_unknown_and_lookup_recovers_the_original(self):
        altered = self.new_session(FileEntry(self.role, alter_publish_receipt=True))
        result = altered.execute("rules", self.revision())
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "publication_receipt_mismatch")
        original = self.new_session().lookup(result["operation"])
        self.assertEqual(original["status"], "known")
        self.assertEqual(original["result"]["receipt"]["reason"],
                         "Allow an optional later review while preserving rest and completed work.")

    def test_non_rule_receipts_are_not_reported_as_revisions(self):
        result = self.session.execute("rules", self.revision())
        for operation in ("11" * 16, "33" * 16, "66" * 16):
            with self.subTest(operation=operation):
                unrelated = self.session.lookup({**result["operation"], "operation_id": operation})
                self.assertEqual(unrelated["status"], "unknown")
                self.assertIsNone(unrelated["result"])

    def test_unknown_historical_version_never_changes_the_effective_rule(self):
        before = self.read()
        self.assertEqual(self.read("nonexistent-rule")["status"], "unknown")
        self.assertEqual(self.read(), before)

    def test_caller_cannot_supply_trusted_request_fields(self):
        for key, value in (("op", "submit-rule"), ("operation", "cd" * 16),
                           ("guest_boot", "3015fe9a-cedb-4191-aecb-776a5a9c6a69")):
            with self.subTest(field=key):
                command = self.revision()
                command["arguments"][key] = value
                self.assertEqual(self.session.execute("rules", command)["status"], "rejected")
                self.assertEqual(self.read()["result"]["generation"], 6)

    def test_discovery_describes_rule_and_receipt_results(self):
        capability = self.session.describe()[0]
        read_schema = capability["commands"]["read"]["output_schema"]
        self.assertEqual(read_schema["properties"]["rule"]["type"], "object")
        self.assertEqual(read_schema["required"], ["rule"])
        revise_schema = capability["commands"]["revise"]["output_schema"]
        self.assertEqual(revise_schema["required"], ["receipt"])
        self.assertEqual(capability["lookup_output_schema"], revise_schema)
        self.assertIn("safety_pause", capability["lookup_effects"])

    def test_one_session_keeps_rule_and_wakeup_operations_in_separate_namespaces(self):
        folder = self.role.parent / "ledger"
        folder.mkdir(mode=0o700)
        run = "ef" * 16
        boot = live_boot() or "11111111-1111-4111-8111-111111111111"
        # The rule fixture substitutes the shared OS identity functions. Restore
        # the real identity just for admission of this separate scratch ledger.
        with patch.object(store.os, "geteuid", self.native_geteuid, create=True):
            ledger = WindowStore.create(folder, run, boot)
        context = Context("B", f"{run}:{boot}", self.context.guest_boot)
        session = Session(context, [RulesAdapter(context, self.api), WakeupAdapter(context, ledger)],
                          authorize=lambda *args: True)
        self.assertEqual({item["name"] for item in session.describe()}, {"rules", "wakeup"})
        revision = session.execute("rules", self.revision())
        window = session.execute("wakeup", {"version": 1, "action": "register",
            "operation_id": "ab" * 16,
            "arguments": {"delay_seconds": 90, "width_seconds": 45, "purpose": "visit-3"}})
        self.assertEqual(revision["status"], "known")
        self.assertEqual(window["status"], "known")
        self.assertEqual(session.lookup(revision["operation"])["result"]["receipt"]["generation"], 7)
        self.assertEqual(session.lookup(window["operation"])["result"]["state"], "pending")
        self.assertEqual(self.read(session=session)["result"]["generation"], 7)


if __name__ == "__main__":
    unittest.main()
