"""Only the trusted human can confirm deletion of exact ended activity IDs."""

import json
import os
import subprocess
import sys
import time
from types import SimpleNamespace
import unittest
from uuid import uuid4

from reef.core import Core, CoreService
from reef.core._impl.activity import dispatch
from tests.core import test_runtime as fixtures


class ResourceMaintenanceTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member
    final = staticmethod(fixtures.CoreRuntimeTests.final)

    def command(self, *arguments):
        result = subprocess.run([sys.executable, "-B", "-m", "reef.core", "--root", str(self.root),
                                 *arguments], capture_output=True, text=True, timeout=15)
        self.assertIn(result.returncode, (0, 2), result.stderr)
        return json.loads(result.stdout)

    @unittest.skipUnless(sys.platform.startswith("linux") and os.geteuid() != 0, "Linux operator required")
    def test_cli_uses_current_host_principal_and_separate_confirmation(self):
        self.root = self.folder / "operator"
        Core.provision(self.root, image=self.core.profile["image"], disk_mb=32)
        core = Core(self.root)
        core.configure_resources({"worker_slots": 1, "reserve_slots": 0,
            "source": "fixture", "observed_at_ns": 1}, uuid4().hex)
        original = self.command("resource-operation-id")["result"]["operation_id"]
        core._resources.admit_api_key(uuid4().hex, original, connection_id="local")
        core._resources.finish(original, "ended")
        self.assertEqual(self.command("compact-resources")["result"]["compacted"], 1)
        history = self.command("resource-history")["result"]["activities"]
        self.assertEqual([item["operation_id"] for item in history], [original])
        self.assertEqual(history[0]["state"], "ended")
        scope = ["--activity-id", original]
        preview = self.command("preview-resource-deletion", *scope)["result"]
        self.assertEqual(preview["activity_ids"], [original])
        self.assertTrue(preview["retire_unsubmitted_ids"])
        delete = ["delete-resource-history", *scope, "--confirm", preview["confirmation"]]
        with core.execution_owner():
            self.assertEqual(self.command(*delete)["status"], "rejected")
        self.assertEqual(self.command(*delete)["result"]["deleted"], 1)
        self.assertEqual(self.command("resource-history")["result"]["activities"], [])
        self.assertEqual(self.command(*delete)["status"], "rejected")
        self.assertEqual(core._resources.lookup(original)["reason"], "operation_retired")

    def test_resubmission_is_retired_even_while_a_service_receipt_remains_readable(self):
        member, original = self.member(), uuid4().hex
        self.steps.append(self.final("Complete."))
        args = {"member_id": member, "operation_id": original, "objective": "Run once"}
        with CoreService(self.core) as service:
            self.assertEqual(service.request("run", **args)["status"], "known")
            deadline = time.monotonic() + 5
            while service.request("lookup", operation_id=original)["result"]["state"] != "settled":
                self.assertLess(time.monotonic(), deadline)
                time.sleep(.01)
        human = {"kind": "human"}
        preview = self.core.delete_resource_history([original], actor=human)["result"]
        self.core.delete_resource_history([original], actor=human, confirmation=preview["confirmation"])
        with CoreService(self.core) as service:
            self.assertEqual(service.request("lookup", operation_id=original)["result"]["state"], "settled")
            self.assertEqual(service.request("run", **args)["reason"], "operation_retired")
        self.assertEqual(len(self.model_requests), 1)

    def test_purge_requires_human_scope_and_disallows_new_dispatch_with_old_ids(self):
        member, original = self.member(), uuid4().hex
        self.steps.append(self.final("Completed."))
        args = {"operation_id": original, "objective": "One activity"}
        self.core.brain(member, "run", **args)
        self.assertEqual(self.core.delete_resource_history([original],
            actor={"kind": "member", "member_id": member})["reason"], "resource_history_owner_required")
        self.assertEqual(self.core.delete_resource_history([original],
            actor={"kind": "core", "situation": "host_collapse_resource_use"})["status"], "rejected")
        self.assertEqual(self.core.compact_resource_history()["result"]["compacted"], 1)
        late = SimpleNamespace(context=self.core.context, member_id=member,
            original_operation_id=original, connection=self.core.connection("reef-core"))
        self.assertFalse(dispatch(self.core, late, "model", uuid4().hex))
        self.assertEqual(self.core.brain(member, "run", **args)["result"]["operation_state"], "completed")
        human = {"kind": "human"}
        preview = self.core.delete_resource_history([original], actor=human)["result"]
        deleted = self.core.delete_resource_history([original], actor=human, confirmation=preview["confirmation"])
        self.assertEqual(deleted["result"]["deleted"], 1)
        self.core = self.reopen()
        self.assertEqual(self.core.brain(member, "run", **args)["reason"], "operation_retired")
        with CoreService(self.core) as service:
            result = service.request("run", member_id=member, **args)
            self.assertEqual(result["reason"], "operation_retired")
        self.assertEqual(len(self.model_requests), 1)
        self.steps.append(self.final("Fresh activity."))
        fresh = self.core.resource_operation_id()
        self.assertEqual(len(fresh), 32)
        self.assertEqual(self.core.brain(member, "run", operation_id=fresh,
            objective="A fresh activity")["result"]["operation_state"], "completed")
        self.assertEqual(len(self.model_requests), 2)
