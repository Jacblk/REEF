"""Offline Core profile compatibility and recovery with private local fixtures."""

from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from reef.brains import ContextCompactionPolicy
from reef.core import Core, CoreService
from tests.core._resource_fixture import offline_host
from tests.habitats._image import raw_image


@unittest.skipUnless(sys.platform.startswith("linux") and os.geteuid() != 0,
                     "Offline profile recovery requires a non-root Linux owner")
class ProfileRecoveryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.enterContext(offline_host())
        self.image = raw_image(self.folder)
        self.root = Core.provision(self.folder / "core", image=self.image, disk_mb=32)
        self.path = self.root / "core.json"

    def single_file(self):
        """Represent the fixture's routes in the pre-split v1 document."""
        profile = json.loads(self.path.read_bytes())
        if "connection_store" in profile:
            profile = Core(self.root).profile
            profile.pop("connection_store")
            profile["format"] = "reef-core-v1"
        return profile

    def test_first_bootstrap_is_private_and_syncs_before_publication(self):
        root = self.folder / "unpublished"
        sync = os.fsync
        modes = []

        def interrupt(descriptor):
            path = Path(os.readlink(f"/proc/self/fd/{descriptor}"))
            if path.parent == root and (path.name == "core.json" or path.name.startswith(".configuration-")):
                modes.append(os.fstat(descriptor).st_mode & 0o777)
                raise OSError("bootstrap interrupted")
            sync(descriptor)

        with patch("os.fsync", interrupt), self.assertRaisesRegex(OSError, "bootstrap interrupted"):
            Core.provision(root, image=self.image, disk_mb=32)
        self.assertEqual(modes, [0o600])
        self.assertFalse((root / "core.json").exists())
        self.assertFalse(list(root.glob(".configuration-*")))

    def test_qualified_models_round_trip_through_policy_and_override(self):
        core = Core(self.root)
        core.register_api_key("router", "openrouter")
        core.register_local("local", model="org/toy")
        core.register_api_key("custom", "Custom", model="ns/a:b", protocol="openai-chat",
                              endpoint="https://example.test/v1")
        windows = {"anthropic/claude-opus-5.5": 16384, "org/toy": 8192, "ns/a:b": 4096}
        for patch in (None, windows):
            result = core.configure_compaction(policy=ContextCompactionPolicy(32768),
                                               context_window_overrides=patch)
            core = Core(self.root)
            self.assertEqual(core.compaction_status(), result)
            self.assertEqual({k: v["context_window_tokens"] for k, v in result["models"].items()},
                             windows if patch else dict.fromkeys(windows, 32768))
            self.assertEqual({row["model"] for row in core.connections_snapshot()["connections"]}, set(windows))
        core.configure_compaction(policy=None)
        self.assertEqual(Core(self.root).compaction_status(),
                         {"enabled": False, "context_window_overrides": windows})

    def test_equal_names_discover_and_override_only_the_selected_connection(self):
        core = Core(self.root)
        core.register_local("local", model="toy")
        core.register_api_key("paid", "openrouter", model="toy")
        windows = {"paid": 8192, "local": 32768}

        class Catalog:
            def __init__(self, connection):
                self.connection = connection

            def context_limits(self, model):
                return {"source": "fixture", "context_window_tokens": windows[self.connection]}

        with patch.object(core, "model_access", Catalog):
            status = core.configure_compaction()
            self.assertEqual({k: v["context_window_tokens"] for k, v in status["connections"].items()}, windows)
            before = self.path.read_bytes()
            with self.assertRaisesRegex(ValueError, "ambiguous"):
                core.configure_compaction(context_window_overrides={"toy": 4096})
            self.assertEqual(self.path.read_bytes(), before)
            changed = core.configure_compaction(connection_window_overrides={"paid": 4096})
        self.assertEqual(Core(self.root).compaction_status(), changed)
        self.assertEqual(changed["connections"]["paid"]["context_window_tokens"], 4096)
        self.assertEqual(changed["connections"]["local"]["context_window_tokens"], 32768)
        self.assertEqual(changed["connection_window_overrides"], {"paid": 4096})

    def test_old_model_policy_is_pinned_before_a_name_collision(self):
        Core(self.root).register_local("first", model="org/toy")
        profile = self.single_file()
        profile["context_compaction"] = {"version": 2, "models": {"org/toy": {
            "policy": {"context_window_tokens": 8192}, "metadata": {"source": "trusted_operator"}}}}
        profile["context_compaction_overrides"] = {"org/toy": 8192}
        self.path.write_text(json.dumps(profile))
        core = Core(self.root)
        self.assertIn("org/toy", core.compaction_status()["models"])
        core.register_api_key("second", "openrouter", model="org/toy")
        status = Core(self.root).compaction_status()
        self.assertEqual(set(status["connections"]), {"first"})
        self.assertEqual(status["connection_window_overrides"], {"first": 8192})

    def test_migrated_model_and_distinct_windows_survive_repeated_service_restarts(self):
        original = self.legacy(chat_enabled=True, context_compaction={"version": 2, "models": {
            "toy": {"policy": {"context_window_tokens": 8192}, "metadata": {"source": "trusted_operator"}}}},
            context_compaction_overrides={"toy": 8192})
        plan = self.invoke("profile-migrate")
        self.assertNotIn("remove", plan)
        self.assertEqual(self.path.read_bytes(), original)
        self.invoke("profile-migrate", "--apply", "--confirm", plan["confirmation"])
        core = Core(self.root)
        core.register_local("local", model="toy")
        core.register_api_key("router", "openrouter", model="org/toy")
        for connection, limit in (("local", 32768), ("router", 16384)):
            core.configure_compaction(policy=ContextCompactionPolicy(context_window_tokens=limit),
                                      connection_id=connection)
        expected = {"reef-core": 8192, "local": 32768, "router": 16384}
        for _ in range(2):
            with CoreService(Core(self.root)) as service:
                self.assertEqual(service.request("snapshot")["status"], "known")
                self.assertEqual(service.core.default_connection(), "reef-core")
                self.assertEqual(service.core.accounts_snapshot()["accounts"], [])
                status = service.core.compaction_status()
                self.assertEqual({k: v["context_window_tokens"] for k, v in status["connections"].items()}, expected)
                self.assertEqual(status["connection_window_overrides"], {"reef-core": 8192})
        self.assertEqual((self.root / plan["backup"]).read_bytes(), original)

    def test_over_capacity_policy_rejected_before_publication(self):
        core = Core(self.root)
        core.register_local("c0", model="m0")
        profile = self.single_file()
        row = profile["connections"]["c0"]
        profile["connections"] = {f"c{i}": {**row, "model": f"m{i}"} for i in range(130)}
        self.path.write_text(json.dumps(profile))
        core = Core(self.root)
        core.configure_compaction(policy=None, context_window_overrides={f"m{i}": 1024 for i in range(129)})
        # The split connection store has no 129-route limit. The 64 KiB
        # bootstrap still cannot be exceeded, even by an internal writer.
        core.configure_compaction(policy=None, context_window_overrides={"m129": 1024})
        status = core.configure_compaction(policy=ContextCompactionPolicy(32768))
        self.assertEqual(len(status["connections"]), 130)
        self.assertEqual(Core(self.root).compaction_status(), status)
        before = self.snapshot()
        with self.assertRaises(ValueError):
            core.configure_compaction(policy=None, connection_window_overrides={"c129": 0})
        with self.assertRaises(ValueError):
            core._save_profile({**core.profile, "padding": "x" * 65536})
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(Core(self.root).compaction_status(), status)

    def test_concurrent_edit_during_fsync_is_preserved(self):
        core = Core(self.root)
        original = self.path.read_bytes()
        concurrent = original + b" "
        sync = os.fsync

        def change(fd):
            sync(fd)
            if self.path.read_bytes() == original:
                self.path.write_bytes(concurrent)

        with patch("os.fsync", change), self.assertRaises(PermissionError):
            core.register_local("local", model="toy")
        self.assertEqual(self.path.read_bytes(), concurrent)
        self.assertEqual(core.profile, json.loads(original))
        self.assertFalse(list(self.root.glob(".configuration-*")))

    def invoke(self, *args, code=0):
        out = io.StringIO()
        with patch("sys.argv", ["reef.core", "--root", str(self.root), *args]), redirect_stdout(out):
            with self.assertRaises(SystemExit) as stopped:
                runpy.run_module("reef.core", run_name="__main__")
        result = json.loads(out.getvalue())
        self.assertEqual(stopped.exception.code, code, result)
        self.assertNotIn("fixture-secret", out.getvalue())
        return result.get("result", result)

    def snapshot(self):
        return {p.relative_to(self.root): (p.stat().st_mode, p.read_bytes() if p.is_file() else None)
                for p in self.root.rglob("*")}

    def test_offline_metadata_needs_neither_core_nor_boot_assets(self):
        self.image.unlink()
        before = self.snapshot()
        with patch("reef.core._impl.runtime.Core", side_effect=AssertionError("full startup")):
            self.assertEqual(self.invoke("recovery-status")["state"], "not_configured")
            self.assertEqual(self.invoke("profile-doctor")["image"], "missing")
            self.assertEqual(self.invoke("profile-doctor")["state"], "valid")
        self.assertEqual(before, self.snapshot())
        # Already allocated disks remain inspectable without the installer.
        self.assertEqual(Core(self.root).habitats.image, self.image)

    def legacy(self, **extra):
        # 4c0148b init --model toy used the same format as a model-free init.
        profile = self.single_file()
        profile.update(model="toy", **extra)
        raw = (json.dumps(profile, indent=2) + "\n").encode("ascii")
        self.path.write_bytes(raw)
        return raw

    def test_legacy_builtin_requires_confirmed_conversion_and_exact_rollback(self):
        self.assertEqual(self.invoke("profile-doctor")["state"], "valid")
        self.assertEqual(self.invoke("profile-migrate")["state"], "not_required")
        original = self.legacy()
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, "Legacy top-level model"):
            Core(self.root)
        self.assertEqual(self.invoke("profile-doctor")["state"], "legacy_model")
        plan = self.invoke("profile-migrate")
        self.assertEqual(plan["connection"], {"connection_id": "reef-core", "provider": "OpenAI",
                                              "auth_method": "oauth", "model": "toy"})
        self.invoke("profile-migrate", "--apply", code=2)
        self.invoke("profile-migrate", "--apply", "--confirm", "0" * 64, code=2)
        self.assertEqual(before, self.snapshot())
        result = self.invoke("profile-migrate", "--apply", "--confirm", plan["confirmation"])
        saved = self.root / result["backup"]
        self.assertEqual(saved.read_bytes(), original)
        for path in (saved, self.path):
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        core = Core(self.root)
        self.assertEqual(core.default_connection(), "reef-core")
        self.assertEqual(core.connection("reef-core")["model"], "toy")
        self.assertNotIn("reasoning_effort", core._brain_connection("reef-core").options)
        self.assertEqual(core.model_access("reef-core").endpoint, core.models.endpoint)
        self.assertEqual(core.accounts_snapshot()["accounts"], [])
        self.assertEqual(self.invoke("profile-migrate")["state"], "not_required")
        rollback = ["profile-rollback", "--backup", saved.name]
        token = self.invoke(*rollback)["confirmation"]
        self.invoke(*rollback, "--apply", "--confirm", token)
        self.assertEqual(self.path.read_bytes(), original)
        with self.assertRaisesRegex(ValueError, "Legacy top-level model"):
            Core(self.root)

    def test_only_invalid_compaction_is_removed_without_image_or_secret_disclosure(self):
        core = Core(self.root)
        core.register_local("local", model="toy")
        core.enable_conversations()
        core.create_member("Person", "fixture-secret", "1" * 32, connection_id="local")
        self.image.unlink()
        clean = json.loads(self.path.read_bytes())
        self.path.write_text(json.dumps({**clean, "context_compaction": {"version": 2,
                             "models": {"toy": {"policy": {}, "metadata": {"source": "fixture-secret"}}}}}))
        original = self.path.read_bytes()
        before = self.snapshot()
        self.assertEqual(self.invoke("profile-doctor")["state"], "invalid_compaction")
        self.assertEqual(self.invoke("recovery-status")["state"], "not_configured")
        args = ["profile-repair", "--clear-compaction"]
        plan = self.invoke(*args)
        self.assertEqual(before, self.snapshot())
        result = self.invoke(*args, "--apply", "--confirm", plan["confirmation"])
        self.assertEqual(json.loads(self.path.read_bytes()), clean)
        self.assertEqual((self.root / result["backup"]).read_bytes(), original)
        raw_image(self.folder)
        self.assertFalse(Core(self.root).compaction_status()["enabled"])

    def test_preview_is_bound_to_original_and_rollback_cannot_erase_later_changes(self):
        original = self.legacy()
        plan = self.invoke("profile-migrate")
        self.path.write_bytes(original + b" ")
        self.invoke("profile-migrate", "--apply", "--confirm", plan["confirmation"], code=2)
        self.assertEqual(self.path.read_bytes(), original + b" ")
        self.path.write_bytes(original)
        self.invoke("profile-migrate", "--apply", "--confirm", plan["confirmation"])
        args = ["profile-rollback", "--backup", plan["backup"]]
        rollback = self.invoke(*args)
        Core(self.root).register_local("next", model="toy")
        after = self.snapshot()
        self.invoke(*args, "--apply", "--confirm", rollback["confirmation"], code=2)
        self.assertEqual(self.snapshot(), after)

    def test_interruption_on_either_side_of_replace_is_recoverable(self):
        original = self.legacy()
        plan = self.invoke("profile-migrate")
        args = ["profile-migrate", "--apply", "--confirm", plan["confirmation"]]
        replace = os.replace
        for published in (False, True):
            def interrupt(source, destination):
                if destination != self.path:
                    return replace(source, destination)
                if published:
                    replace(source, destination)
                if self.path.read_bytes() != original or not published:
                    raise KeyboardInterrupt()

            with self.subTest(published=published), patch("os.replace", interrupt):
                self.invoke(*args, code=2)
                self.assertEqual(self.path.read_bytes(), original)
                self.assertEqual((self.root / plan["backup"]).read_bytes(), original)
                self.assertFalse(list(self.root.glob(".configuration-*")))
        self.invoke(*args)
        self.assertEqual(Core(self.root).default_connection(), "reef-core")

    def test_intervening_publication_after_switch_must_not_be_rolled_back(self):
        original = self.legacy()
        plan = self.invoke("profile-migrate")
        replace = os.replace

        def intervene(source, destination):
            replace(source, destination)
            if destination != self.path:
                return
            self.path.write_bytes(original + b" ")
            raise OSError("fixture-secret")

        with patch("os.replace", intervene):
            result = self.invoke("profile-migrate", "--apply", "--confirm", plan["confirmation"], code=2)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "profile_rollback_unconfirmed")
        self.assertEqual(self.path.read_bytes(), original + b" ")

    def test_foreign_unsafe_and_conflicting_backups_are_never_applied(self):
        original = self.legacy()
        plan = self.invoke("profile-migrate")
        backup = self.root / plan["backup"]
        args = ["profile-migrate", "--apply", "--confirm", plan["confirmation"]]
        external = self.folder / "other"
        external.write_bytes(original)
        external.chmod(0o600)
        backup.symlink_to(external)
        self.invoke(*args, code=2)
        backup.unlink()
        os.link(external, backup)
        self.invoke(*args, code=2)
        backup.unlink()
        backup.write_bytes(original)
        backup.chmod(0o644)
        self.invoke(*args, code=2)
        backup.chmod(0o600)
        backup.write_bytes(b"fixture-secret")
        self.invoke(*args, code=2)
        self.assertEqual(backup.read_bytes(), b"fixture-secret")
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(external.read_bytes(), original)
        self.invoke("profile-rollback", "--backup", "../other", code=2)

    def test_recovery_rejects_wrong_operator_and_redirected_or_public_files(self):
        clean = json.loads(self.path.read_bytes())
        for patch_value in ({"principal": "other"}, {"enabled": False}, {"profile_id": "bad"}):
            self.path.write_text(json.dumps({**clean, **patch_value}))
            before = self.snapshot()
            for name in ("recovery-status", "profile-doctor", "profile-migrate"):
                self.invoke(name, code=2)
            self.assertEqual(self.snapshot(), before)
        original = self.legacy(principal=clean["principal"], enabled=True, profile_id=clean["profile_id"])
        self.path.chmod(0o640)
        self.invoke("profile-doctor", code=2)
        self.path.chmod(0o600)
        other = self.folder / "other"
        self.path.rename(other)
        self.path.symlink_to(other)
        self.invoke("recovery-status", code=2)
        self.invoke("profile-migrate", code=2)
        self.path.unlink()
        os.link(other, self.path)
        self.invoke("profile-doctor", code=2)
        self.assertEqual(other.read_bytes(), original)

    def test_future_corrupt_or_ambiguous_source_cannot_be_guessed(self):
        base = json.loads(self.path.read_bytes())
        for raw, state in (
            (b'{"fixture-secret":', "invalid_json"),
            (b'{"format":"fixture-secret","format":"reef-core-v1"}', "invalid_json"),
            (b"null", "invalid_json"),
            (b" " * 65537, "oversized_profile"),
            (json.dumps({**base, "format": "reef-core-v99", "model": "toy"}).encode(), "unsupported_format"),
            (json.dumps({**base, "context_compaction": {"version": 4}}).encode(), "unsupported_compaction_version"),
            (json.dumps({**base, "model": None}).encode(), "invalid_profile"),
            (json.dumps({**base, "model": "toy", "connections": {"reef-core": {}}}).encode(), "invalid_profile"),
            (json.dumps({**base, "model": "toy", "default_connection": "missing"}).encode(), "invalid_profile"),
            (json.dumps({**base, "max_members": True, "context_compaction": []}).encode(), "invalid_profile"),
        ):
            with self.subTest(state=state):
                self.path.write_bytes(raw)
                before = self.snapshot()
                self.assertEqual(self.invoke("profile-doctor")["state"], state)
                self.invoke("profile-migrate", code=2)
                self.invoke("profile-repair", "--clear-compaction", code=2)
                with self.assertRaises(ValueError):
                    Core(self.root)
                self.assertEqual(self.snapshot(), before)

    def test_ambiguous_v2_policy_never_selects_a_connection(self):
        core = Core(self.root)
        core.register_local("local", model="toy")
        core.register_api_key("paid", "openrouter", model="toy")
        profile = self.single_file()
        profile["context_compaction"] = {"version": 2, "models": {"toy": {
            "policy": {"context_window_tokens": 8192}, "metadata": {"source": "trusted_operator"}}}}
        self.path.write_text(json.dumps(profile))
        # Current readers isolate ambiguous v2 data for per-route repair.
        status = Core(self.root).compaction_status()
        self.assertFalse(status["enabled"])
        self.assertEqual(status["unresolved_legacy_models"], ["toy"])
        self.assertEqual(self.invoke("profile-doctor")["state"], "invalid_compaction")
        args = ["profile-repair", "--clear-compaction"]
        plan = self.invoke(*args)
        self.invoke(*args, "--apply", "--confirm", plan["confirmation"])
        self.assertFalse(Core(self.root).compaction_status()["enabled"])
        self.assertIsNone(Core(self.root).default_connection())

    def test_execution_owner_excludes_repair(self):
        core = Core(self.root)
        with core.execution_owner():
            before = self.legacy()
            plan = self.invoke("profile-migrate")
            self.invoke("profile-migrate", "--apply", "--confirm", plan["confirmation"], code=2)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse((self.root / plan["backup"]).exists())

    def test_disabled_overrides_cannot_follow_a_changed_model(self):
        core = Core(self.root)
        core.register_local("route", model="toy")
        changed = self.single_file()
        changed["context_compaction_overrides"] = {"version": 3, "connections": {
            "route": {"model": "toy", "context_window_tokens": 4096}}}
        self.path.write_text(json.dumps(changed))
        self.assertEqual(Core(self.root).compaction_status()["context_window_overrides"], {"toy": 4096})
        changed["connections"]["route"]["model"] = "other"
        self.path.write_text(json.dumps(changed))
        with self.assertRaises(ValueError):
            Core(self.root)
        self.assertEqual(self.invoke("profile-doctor")["state"], "invalid_compaction")

    def test_existing_receipt_is_read_without_booting_after_image_loss(self):
        operation = "7" * 32
        core = Core(self.root)
        export = core.export_recovery(self.folder / "export", operation, members=[], authorize=lambda _: False)
        self.assertEqual(export["status"], "known")
        expected = core.recovery_status()
        self.image.unlink()
        before = self.snapshot()
        self.assertEqual(self.invoke("recovery-status"), expected)
        self.assertEqual(self.invoke("recovery-lookup", "--operation-id", operation), export["result"])
        self.assertEqual(self.snapshot(), before)

    def test_legacy_explicit_host_account_binding_cannot_be_redirected(self):
        original = self.legacy()
        plan = self.invoke("profile-migrate")
        member = "1" * 32
        account = "0" * 32
        record = {"account_id": account, "alias": "Existing ChatGPT account", "state": "verified",
                  "account_ref": "openai:" + "a" * 64, "canonical_account_id": account}
        accounts = self.root / "accounts.json"
        accounts.touch(mode=0o600)
        for state in ("bound", "pending"):
            binding = {"member_id": member, "account_id": account, "state": state, "version": 1}
            receipts = {}
            if state == "pending":
                binding["pending_operation_id"] = "2" * 32
                receipts["2" * 32] = {"hash": "3" * 64, "response": {"status": "unknown"}}
            accounts.write_text(json.dumps({"version": 1, "accounts": {account: record}, "receipts": receipts,
                                            "history": [], "bindings": {member: binding}}))
            before = self.snapshot()
            result = self.invoke("profile-migrate", "--apply", "--confirm", plan["confirmation"], code=2)
            self.assertEqual(result["reason"], "legacy_account_binding_requires_review")
            self.assertEqual(self.path.read_bytes(), original)
            self.assertEqual(self.snapshot(), before)

    def test_combined_legacy_and_ambiguous_policy_requires_explicit_removal(self):
        core = Core(self.root)
        core.register_local("other", model="toy")
        core.set_default_connection("other")
        original = self.legacy(context_compaction_overrides={"toy": 8192})
        plan = self.invoke("profile-migrate")
        self.assertEqual(plan["remove"], ["context_compaction_overrides"])
        args = ["profile-migrate", "--apply", "--confirm", plan["confirmation"]]
        self.invoke(*args, code=2)
        self.assertEqual(self.path.read_bytes(), original)
        self.invoke(*args, "--clear-compaction")
        reopened = Core(self.root)
        self.assertEqual(reopened.default_connection(), "other")
        self.assertEqual(reopened.connection("reef-core")["auth_method"], "oauth")
        self.assertEqual(reopened.compaction_status(), {"enabled": False})

    def test_process_death_after_backup_and_after_publication(self):
        original = self.legacy()
        plan = self.invoke("profile-migrate")
        script = """
import os, runpy, sys
from pathlib import Path
stop_after = sys.argv.pop(1)
replace = os.replace
def terminate(source, destination):
    replace(source, destination)
    if Path(destination).name == stop_after:
        os._exit(77)
os.replace = terminate
runpy.run_module("reef.core", run_name="__main__")
"""
        for filename in (plan["backup"], "core.json"):
            child = subprocess.run([sys.executable, "-B", "-c", script, filename, "--root", str(self.root),
                                    "profile-migrate", "--apply", "--confirm", plan["confirmation"]],
                                   capture_output=True, timeout=15)
            self.assertEqual(child.returncode, 77, child.stderr)
            backup = self.root / plan["backup"]
            self.assertEqual(backup.stat().st_nlink, 1)
            self.assertEqual(backup.read_bytes(), original)
            if filename != "core.json":
                self.assertEqual(self.path.read_bytes(), original)
                self.assertEqual(self.invoke("profile-migrate"), plan)
        self.assertEqual(Core(self.root).default_connection(), "reef-core")
        args = ["profile-rollback", "--backup", plan["backup"]]
        rollback = self.invoke(*args)
        self.invoke(*args, "--apply", "--confirm", rollback["confirmation"])
        self.assertEqual(self.path.read_bytes(), original)

    def test_split_store_edit_blocks_rollback_even_if_bootstrap_is_unchanged(self):
        core = Core(self.root)
        core.register_local("local", model="toy")
        clean = json.loads(self.path.read_bytes())
        self.path.write_text(json.dumps({**clean, "context_compaction": []}))
        args = ["profile-repair", "--clear-compaction"]
        plan = self.invoke(*args)
        self.invoke(*args, "--apply", "--confirm", plan["confirmation"])
        rollback = ["profile-rollback", "--backup", plan["backup"]]
        token = self.invoke(*rollback)["confirmation"]
        Core(self.root).register_local("other", model="different")
        self.assertEqual(json.loads(self.path.read_bytes()), clean)
        after = self.snapshot()
        self.invoke(*rollback, code=2)
        self.invoke(*rollback, "--apply", "--confirm", token, code=2)
        self.assertEqual(self.snapshot(), after)

    def test_unavailable_connection_store_is_never_recreated_for_diagnostics(self):
        core = Core(self.root)
        core.register_local("local", model="toy")
        next(self.root.glob("connections-*.sqlite")).rename(self.folder / "saved")
        before = self.snapshot()
        self.assertEqual(self.invoke("profile-doctor")["state"], "connection_store_unavailable")
        self.assertEqual(self.invoke("recovery-status")["state"], "not_configured")
        self.invoke("profile-repair", "--clear-compaction", code=2)
        self.assertEqual(before, self.snapshot())
