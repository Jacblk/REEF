"""Init can omit a model, and no path invents one."""

import json
import os
import stat
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from reef.brains import ModelStepError
from reef.core import Core, CoreService, RecoveryView
from tests.core._subscription_access import SyntheticSubscriptionAccess
from reef.core._impl.runtime import ModelNotConfigured
from reef.habitats import QemuManager
from tests.habitats._image import raw_image

ROOT = Path(__file__).resolve().parents[2]


def refuse_oauth(*args, **kwargs):
    raise AssertionError("oauth opened")


def refuse_model(*args, **kwargs):
    raise AssertionError("model opened")


def guarded_access(path, **config):
    return SyntheticSubscriptionAccess(path, **config, oauth_factory=refuse_oauth, model_factory=refuse_model)


class OptionalModelTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.folder = Path(self.temporary.name)
        self.image = raw_image(self.folder)
        self.principal = "optional-model-operator"
        self.host_boot = "00000000-0000-4000-8000-000000000007"

    def root(self, name):
        return self.folder / name

    def provision(self, name, **extra):
        return Core.provision(self.root(name), image=self.image, disk_mb=32,
                              principal=self.principal, max_members=2, **extra)

    def open(self, name, **extra):
        return Core(self.root(name), principal=self.principal, host_boot=self.host_boot,
                    habitat_factory=QemuManager, **extra)

    def profile(self, name):
        return json.loads((self.root(name) / "core.json").read_text(encoding="ascii"))

    def test_init_stores_no_model_and_no_default(self):
        self.provision("bare")
        saved = self.profile("bare")
        self.assertEqual(saved["format"], "reef-core-v1")
        self.assertNotIn("model", saved)
        self.assertNotIn("default_connection", saved)
        core = self.open("bare", model_access_factory=guarded_access)
        self.assertIsNone(core.default_connection())
        self.assertEqual(core.registered_connection_ids(), [])
        self.assertEqual(core.accounts_snapshot()["accounts"], [])
        with self.assertRaises(PermissionError):
            core.connection("reef-core")

    def test_legacy_top_level_model_in_core_json_is_rejected(self):
        for bad_value in ("gpt-6.1-sol", None, ""):
            name = f"legacy-{bad_value!r}".replace("'", "")
            self.provision(name)
            path = self.root(name) / "core.json"
            saved = json.loads(path.read_text(encoding="ascii"))
            saved["model"] = bad_value
            path.write_text(json.dumps(saved), encoding="ascii")
            os.chmod(path, 0o600)
            with self.assertRaisesRegex(ValueError, "Legacy top-level model"):
                self.open(name)

    def test_explicit_connections_and_optional_fallback_lifecycle(self):
        self.provision("explicit")
        core = self.open("explicit")
        primary = core.register_openai("primary-oauth", model="gpt-6.1-sol", reasoning_effort="max")
        self.assertEqual(primary["connection_id"], "primary-oauth")
        self.assertEqual(primary["model"], "gpt-6.1-sol")
        self.assertIsNone(core.default_connection())
        chosen_first = core.set_default_connection("primary-oauth")
        self.assertEqual(chosen_first["connection_id"], "primary-oauth")
        self.assertEqual(chosen_first["state"], "configured")
        self.assertEqual(core.default_connection(), "primary-oauth")
        self.assertEqual(core.connection("primary-oauth")["model"], "gpt-6.1-sol")
        self.assertEqual(core.resource_snapshot()["revision"], core.resource_snapshot()["revision"])
        self.assertFalse(core.compaction_status()["enabled"])
        self.assertIn("state", core.recovery_status())
        created = core.create_member("First", "Private note", uuid4().hex)
        self.assertEqual(created["status"], "known", created)
        self.assertEqual(created["result"]["model_connection"]["connection_id"], "primary-oauth")
        self.assertEqual(created["result"]["model_connection"]["model"], "gpt-6.1-sol")
        member = created["result"]["member"]["member_id"]
        self.assertNotIn("model", core.profile)
        self.assertEqual(core.profile["member_connections"][member], "primary-oauth")
        registered = core.register_deepseek()
        self.assertEqual(registered["model"], "deepseek-flash")
        chosen = core.set_default_connection("deepseek-flash")
        self.assertEqual(chosen["state"], "configured")
        self.assertEqual(chosen["connection_id"], "deepseek-flash")
        self.assertEqual(chosen["model"], "deepseek-flash")
        self.assertEqual(core.profile["member_connections"][member], "primary-oauth")
        later = core.create_member("Second", "Private note", uuid4().hex)
        self.assertEqual(later["result"]["model_connection"]["connection_id"], "deepseek-flash")
        self.assertEqual(later["result"]["model_connection"]["model"], "deepseek-flash")
        cleared = core.set_default_connection(clear=True)
        self.assertEqual(cleared, {"state": "not_configured", "connection_id": None})
        self.assertNotIn("default_connection", core.profile)
        self.assertIsNone(core.default_connection())
        self.assertEqual(core.profile["member_connections"][member], "primary-oauth")

    def test_no_model_paths_refuse_without_opening_a_provider(self):
        self.provision("quiet")
        path = self.root("quiet") / "core.json"
        original = path.read_bytes()
        core = self.open("quiet", model_access_factory=guarded_access)
        resources = core.resource_snapshot()
        self.assertIn("revision", resources)
        self.assertNotIn("gpt-6.1-sol", json.dumps(resources))
        self.assertFalse(core.compaction_status()["enabled"])
        self.assertIn("state", core.recovery_status())
        self.assertEqual(path.read_bytes(), original)
        rejected = core.create_member("Nobody", "Private note", uuid4().hex)
        self.assertEqual(rejected, {"status": "rejected", "reason": "model_not_configured",
                                    "operation": None, "result": None})
        self.assertEqual(path.read_bytes(), original)
        with self.assertRaises(ModelNotConfigured):
            core.configure_compaction()
        self.assertEqual(path.read_bytes(), original)
        created = core.execute("members", "create", {"name": "Reader", "initial_note": "Private note",
            "storage_bytes": 1048576, "retention_seconds": 3600}, uuid4().hex)
        self.assertEqual(created["status"], "known", created)
        member = created["result"]["member"]["member_id"]
        observed = core.brain(member, "read")
        self.assertEqual(observed["status"], "known", observed)
        turned = core.brain(member, "run", operation_id=uuid4().hex,
                            objective="Complete the original activity")
        self.assertEqual(turned["status"], "rejected")
        self.assertEqual(turned["reason"], "model_not_configured")
        self.assertNotIn("model", self.profile("quiet"))
        access = SyntheticSubscriptionAccess(self.root("quiet") / "oauth", members=core.members, context=core.context,
                                  models=(), oauth_factory=refuse_oauth, model_factory=refuse_model)
        with self.assertRaises(ModelStepError) as missing:
            access.catalog()
        self.assertEqual(str(missing.exception), "model_not_configured")
        bundle = self.folder / "bundle"
        exported = core.export_recovery(bundle, uuid4().hex, members=[], authorize=lambda member: False)
        self.assertEqual(exported["status"], "known", exported)
        staged = self.folder / "staged"
        RecoveryView.stage(bundle, staged, uuid4().hex, expected_digest=exported["result"]["bundle_digest"])
        view = RecoveryView(staged)
        self.assertEqual(view.status()["state"], "restricted")
        self.assertFalse((staged / "core.json").exists())
        operation = uuid4().hex
        with CoreService(core) as service:
            snapshot = service.request("snapshot")
            self.assertEqual(snapshot["status"], "known", snapshot)
            self.assertNotIn("default_model", snapshot["result"])
            self.assertIsNone(snapshot["result"]["default_connection"])
            self.assertEqual(snapshot["result"]["connections"], [])
            self.assertNotIn("gpt-6.1-sol", json.dumps(snapshot))
            self.assertNotIn("deepseek-flash", json.dumps(snapshot))
            unknown = service.request("lookup", operation_id="ab" * 16)
            self.assertEqual(unknown["status"], "unknown")
            self.assertEqual(unknown["reason"], "operation_not_found")
            resources = service.request("resources")
            self.assertEqual(resources["status"], "known", resources)
            self.assertNotIn("gpt-6.1-sol", json.dumps(resources))
            refused = service.request("run", member_id=member, operation_id=operation,
                                      objective="Complete the original activity")
            self.assertEqual(refused["status"], "rejected", refused)
            self.assertEqual(refused["reason"], "model_not_configured")
            repeated = service.request("run", member_id=member, operation_id=operation,
                                       objective="Complete the original activity")
            self.assertEqual(repeated["status"], "rejected", repeated)
            self.assertEqual(repeated["reason"], "model_not_configured")
        self.assertNotIn("model", self.profile("quiet"))

    def test_deepseek_can_be_registered_and_then_chosen(self):
        self.provision("later")
        path = self.root("later") / "core.json"
        core = self.open("later")
        before = path.read_bytes()
        self.assertEqual(core.create_member("Early", "Private note", uuid4().hex)["reason"],
                         "model_not_configured")
        self.assertEqual(path.read_bytes(), before)
        registered = core.register_deepseek()
        self.assertEqual(registered["connection_id"], "deepseek-flash")
        self.assertEqual(registered["model"], "deepseek-flash")
        explicit = core.create_member("Named", "Private note", uuid4().hex, connection_id="deepseek-flash")
        self.assertEqual(explicit["status"], "known", explicit)
        self.assertEqual(explicit["result"]["model_connection"]["model"], "deepseek-flash")
        self.assertNotIn("model", core.profile)
        self.assertIsNone(core.default_connection())
        self.assertEqual(core.create_member("Still waiting", "Private note", uuid4().hex)["reason"],
                         "model_not_configured")
        chosen = core.set_default_connection("deepseek-flash")
        self.assertEqual(chosen["model"], "deepseek-flash")
        implied = core.create_member("Implied", "Private note", uuid4().hex)
        self.assertEqual(implied["result"]["model_connection"]["connection_id"], "deepseek-flash")
        self.assertNotIn("model", self.profile("later"))
        self.assertEqual(self.profile("later")["default_connection"], "deepseek-flash")
        reopened = self.open("later")
        self.assertEqual(reopened.default_connection(), "deepseek-flash")
        unchanged = path.read_bytes()
        with self.assertRaises(PermissionError):
            reopened.set_default_connection("reef-core")
        self.assertEqual(path.read_bytes(), unchanged)

    def test_null_default_connection_is_corrupt(self):
        self.provision("null-default")
        path = self.root("null-default") / "core.json"
        saved = json.loads(path.read_text(encoding="ascii"))
        saved["default_connection"] = None
        path.write_text(json.dumps(saved), encoding="ascii")
        os.chmod(path, 0o600)
        with self.assertRaises(ValueError) as invalid:
            self.open("null-default")
        self.assertEqual(str(invalid.exception), "Invalid default model connection")


class OptionalModelCommandTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.folder = Path(self.temporary.name)
        self.image = raw_image(self.folder)

    def invoke(self, root, *arguments, code=0):
        module = getattr(self, "module", "reef.core")
        process = subprocess.run([sys.executable, "-B", "-m", module, "--root", str(root), *arguments],
            cwd=ROOT, text=True, capture_output=True, timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.assertEqual(process.returncode, code, process.stdout + process.stderr)
        return json.loads(process.stdout)

    def test_cli_configures_each_local_window_and_inference_budget_without_catalog_access(self):
        root = self.folder / "offline"
        self.invoke(root, "init", "--image", str(self.image), "--disk-mb", "32")
        for key in ("a", "b"):
            self.invoke(root, "register-local", "--connection", key, "--model", "lab/v1")

        def execute(*args):
            return self.invoke(root, *args)["result"]

        self.assertEqual(execute("migrate-connections")["connections"], 2)
        configured = execute("configure-compaction", "--connection", "a", "--manual-window-tokens", "8192")
        self.assertEqual(configured["connections"]["a"]["context_window_tokens"], 8192)
        self.assertNotIn("b", configured["connections"])
        self.assertEqual(execute("compaction-status"), configured)
        self.assertFalse(execute("configure-compaction", "--connection", "a", "--disable")["enabled"])
        policy = execute("configure-request", "--connection", "b", "--first-response-seconds", "300",
                         "--idle-seconds", "45", "--total-seconds", "480", "--max-retries", "1",
                         "--max-request-bytes", "67108864", "--max-response-bytes", "2097152",
                         "--max-event-bytes", "65536", "--max-result-bytes", "4194304")
        self.assertEqual(execute("request-status", "--connection", "b"), policy)
        self.assertEqual(policy["first_response_seconds"], 300)
        self.assertEqual(policy["total_seconds"], 480)
        self.assertEqual(policy["max_event_bytes"], 65536)
        self.assertEqual(policy["max_result_bytes"], 4194304)
        cleared = execute("configure-request", "--connection", "b", "--no-total-timeout",
                          "--clear-max-event-bytes", "--clear-max-result-bytes")
        for field in ("total_seconds", "max_event_bytes", "max_result_bytes"):
            self.assertIsNone(cleared[field])
        report = self.invoke(root, "request-status", "--connection", "b")["policy"]
        self.assertEqual(report["effective"]["max_result_bytes"], 2097152 + 4096)
        self.assertEqual(report["effective"]["max_event_bytes"], 2097152)
        auto = execute("configure-request", "--connection", "b", "--clear-max-response-bytes",
                       "--max-event-bytes", "65536")
        self.assertIsNone(auto["max_response_bytes"])
        report = self.invoke(root, "request-status", "--connection", "b")["policy"]
        self.assertEqual(report["effective"]["max_response_bytes"], 4 * 1024**2)
        self.assertEqual(report["effective"]["max_event_bytes"], 65536)
        self.assertEqual(report["effective"]["max_result_bytes"], 2 * 1024**2 + 4096)
        self.assertEqual(execute("request-status", "--connection", "a")["max_retries"], 2)

    def test_commands_omit_model_then_select_deepseek(self):
        bare = self.folder / "bare"
        self.assertEqual(self.invoke(bare, "init", "--image", str(self.image), "--disk-mb", "32")["status"], "known")
        saved = json.loads((bare / "core.json").read_text(encoding="ascii"))
        self.assertEqual(saved["format"], "reef-core-v1")
        self.assertNotIn("model", saved)
        listed = self.invoke(bare, "connections")
        self.assertEqual(listed["result"]["connections"], [])
        self.assertIsNone(listed["result"]["default_connection"])
        models = self.invoke(bare, "models", code=2)
        self.assertEqual(models, {"status": "rejected", "reason": "model_not_configured"})
        compaction = self.invoke(bare, "configure-compaction", code=2)
        self.assertEqual(compaction, {"status": "rejected", "reason": "model_not_configured"})
        status = self.invoke(bare, "status")
        self.assertEqual(status["status"], "known", status)
        self.assertEqual(status["result"], {"accounts": [], "bindings": []})
        self.assertNotIn("model", json.loads((bare / "core.json").read_text(encoding="ascii")))
        self.assertEqual(self.invoke(bare, "register-deepseek")["result"]["model"], "deepseek-flash")
        self.assertIsNone(self.invoke(bare, "connections")["result"]["default_connection"])
        chosen = self.invoke(bare, "set-default-connection", "--connection", "deepseek-flash")
        self.assertEqual(chosen["result"]["state"], "configured")
        self.assertEqual(chosen["result"]["model"], "deepseek-flash")
        self.assertNotIn("model", json.loads((bare / "core.json").read_text(encoding="ascii")))
        created = self.invoke(bare, "create", "--name", "Later", "--operation-id", uuid4().hex)
        self.assertEqual(created["status"], "known", created)
        self.assertEqual(created["result"]["model_connection"]["connection_id"], "deepseek-flash")
        self.assertEqual(created["result"]["model_connection"]["model"], "deepseek-flash")

    def test_init_rejects_removed_model_flag(self):
        root = self.folder / "modeled"
        process = subprocess.run(
            [sys.executable, "-B", "-m", "reef.core", "--root", str(root),
             "init", "--image", str(self.image), "--disk-mb", "32", "--model", "gpt-6.1-sol"],
            cwd=ROOT, text=True, capture_output=True, timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.assertEqual(process.returncode, 2)
        self.assertIn("unrecognized arguments: --model", process.stderr)
        self.assertFalse(root.exists())
        self.assertEqual(self.invoke(root, "init", "--image", str(self.image), "--disk-mb", "32")["status"], "known")
        mode = stat.S_IMODE((root / "core.json").stat().st_mode)
        self.assertEqual(mode & 0o077, 0)
