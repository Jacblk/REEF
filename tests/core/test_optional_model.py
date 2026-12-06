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
from reef.core._impl.model_access import CoreModelAccess
from reef.core._impl.runtime import ModelNotConfigured
from reef.habitats import QemuManager

ROOT = Path(__file__).resolve().parents[2]


def refuse_oauth(*args, **kwargs):
    raise AssertionError("oauth opened")


def refuse_model(*args, **kwargs):
    raise AssertionError("model opened")


def guarded_access(path, **config):
    return CoreModelAccess(path, **config, oauth_factory=refuse_oauth, model_factory=refuse_model)


class OptionalModelTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.folder = Path(self.temporary.name)
        self.kernel = self.folder / "kernel"
        self.kernel.write_bytes(b"kernel")
        os.chmod(self.kernel, 0o600)
        self.principal = "optional-model-operator"
        self.host_boot = "00000000-0000-4000-8000-000000000007"

    def root(self, name):
        return self.folder / name

    def provision(self, name, model=None, **extra):
        return Core.provision(self.root(name), kernel=self.kernel, model=model,
                              principal=self.principal, max_members=2, **extra)

    def open(self, name, **extra):
        return Core(self.root(name), principal=self.principal, host_boot=self.host_boot,
                    habitat_factory=QemuManager, **extra)

    def profile(self, name):
        return json.loads((self.root(name) / "core.json").read_text(encoding="ascii"))

    def test_init_without_model_stores_no_model_and_no_default(self):
        self.provision("bare")
        saved = self.profile("bare")
        self.assertEqual(saved["format"], "reef-core-v1")
        self.assertNotIn("model", saved)
        self.assertNotIn("default_connection", saved)
        core = self.open("bare", model_access_factory=guarded_access)
        self.assertIsNone(core.builtin_model())
        self.assertIsNone(core.default_connection())
        self.assertEqual(core.default_model_status(),
                         {"state": "not_configured", "reason": "model_not_configured"})
        self.assertEqual(core.registered_connection_ids(), [])
        with self.assertRaises(ModelNotConfigured) as missing:
            core.connection("reef-core")
        self.assertEqual(missing.exception.reason, "model_not_configured")

    def test_empty_model_is_rejected_before_the_root_exists(self):
        with self.assertRaises(ValueError) as invalid:
            self.provision("empty", model="")
        self.assertEqual(str(invalid.exception), "Invalid core model or member limit")
        self.assertFalse(self.root("empty").exists())

    def test_unusable_saved_model_stays_corrupt(self):
        self.provision("corrupt", model="gpt-6.1-sol")
        path = self.root("corrupt") / "core.json"
        saved = json.loads(path.read_text(encoding="ascii"))
        saved["model"] = None
        path.write_text(json.dumps(saved), encoding="ascii")
        os.chmod(path, 0o600)
        with self.assertRaises(ValueError) as invalid:
            self.open("corrupt")
        self.assertEqual(str(invalid.exception), "Invalid core model")

    def test_existing_modeled_root_keeps_its_bytes_until_an_explicit_choice(self):
        self.provision("kept", model="gpt-6.1-sol")
        path = self.root("kept") / "core.json"
        original = path.read_bytes()
        core = self.open("kept")
        self.assertEqual(core.builtin_model(), "gpt-6.1-sol")
        self.assertEqual(core.default_connection(), "reef-core")
        self.assertEqual(core.connection()["model"], "gpt-6.1-sol")
        self.assertEqual(core.resource_snapshot()["revision"], core.resource_snapshot()["revision"])
        self.assertFalse(core.compaction_status()["enabled"])
        self.assertIn("state", core.recovery_status())
        self.assertEqual(path.read_bytes(), original)
        created = core.create_member("First", "Private note", uuid4().hex)
        self.assertEqual(created["status"], "known", created)
        self.assertEqual(created["result"]["model_connection"]["connection_id"], "reef-core")
        self.assertEqual(created["result"]["model_connection"]["model"], "gpt-6.1-sol")
        member = created["result"]["member"]["member_id"]
        self.assertEqual(core.profile["model"], "gpt-6.1-sol")
        self.assertNotIn("default_connection", core.profile)
        self.assertEqual(core.profile["member_connections"][member], "reef-core")
        registered = core.register_deepseek()
        self.assertEqual(registered["model"], "deepseek-flash")
        chosen = core.set_default_connection("deepseek-flash")
        self.assertEqual(chosen["state"], "configured")
        self.assertEqual(chosen["connection_id"], "deepseek-flash")
        self.assertEqual(chosen["model"], "deepseek-flash")
        self.assertEqual(core.profile["model"], "gpt-6.1-sol")
        self.assertEqual(core.profile["member_connections"][member], "reef-core")
        later = core.create_member("Second", "Private note", uuid4().hex)
        self.assertEqual(later["result"]["model_connection"]["connection_id"], "deepseek-flash")
        self.assertEqual(later["result"]["model_connection"]["model"], "deepseek-flash")
        cleared = core.set_default_connection(clear=True)
        self.assertEqual(cleared["connection_id"], "reef-core")
        self.assertEqual(cleared["model"], "gpt-6.1-sol")
        self.assertNotIn("default_connection", core.profile)
        self.assertEqual(core.profile["model"], "gpt-6.1-sol")
        self.assertEqual(core.profile["member_connections"][member], "reef-core")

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
        access = CoreModelAccess(self.root("quiet") / "oauth", members=core.members, context=core.context,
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
            self.assertEqual(snapshot["result"]["default_model"],
                             {"state": "not_configured", "reason": "model_not_configured"})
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
        self.assertIsNone(reopened.builtin_model())
        self.assertEqual(reopened.default_connection(), "deepseek-flash")
        unchanged = path.read_bytes()
        with self.assertRaises(ModelNotConfigured):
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
        self.kernel = self.folder / "kernel"
        self.kernel.write_bytes(b"kernel")
        os.chmod(self.kernel, 0o600)

    def invoke(self, root, *arguments, code=0):
        process = subprocess.run([sys.executable, "-B", "-m", "reef.core", "--root", str(root), *arguments],
            cwd=ROOT, text=True, capture_output=True, timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.assertEqual(process.returncode, code, process.stdout + process.stderr)
        return json.loads(process.stdout)

    def test_commands_omit_model_then_select_deepseek(self):
        bare = self.folder / "bare"
        self.assertEqual(self.invoke(bare, "init", "--kernel", str(self.kernel))["status"], "known")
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
        status = self.invoke(bare, "status", code=2)
        self.assertEqual(status["status"], "known", status)
        self.assertEqual(status["result"]["state"], "auth_required")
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

    def test_init_with_model_still_writes_that_slug(self):
        root = self.folder / "modeled"
        initialized = self.invoke(root, "init", "--kernel", str(self.kernel), "--model", "gpt-6.1-sol")
        self.assertEqual(initialized["status"], "known")
        path = root / "core.json"
        saved = json.loads(path.read_text(encoding="ascii"))
        self.assertEqual(saved["model"], "gpt-6.1-sol")
        before = path.read_bytes()
        listed = self.invoke(root, "connections")
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(listed["result"]["default_connection"], "reef-core")
        self.assertEqual(listed["result"]["connections"][0]["model"], "gpt-6.1-sol")
        mode = stat.S_IMODE(path.stat().st_mode)
        self.assertEqual(mode & 0o077, 0)
