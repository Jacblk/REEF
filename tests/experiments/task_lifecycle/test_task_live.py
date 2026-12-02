"""Portable admission and grant-consumption controls; no Habitat is launched."""

import copy
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from experiments.task_lifecycle.task_cognition import PROJECTION, draft_grant
from experiments.task_lifecycle.task_live import LIMITS, BootstrapGrant, run, validate_manifest
from experiments.task_lifecycle.task_workflow import digest
from experiments.task_lifecycle.task_evidence import ROOT, RUNTIME_SUPPORT, source_inventory


def manifest(provider_name="DeepSeek"):
    scope = "12" * 16 + ":11111111-1111-4111-8111-111111111111"
    sources = {"experiments/task_lifecycle/task_live.py": {"bytes": 1, "sha256": "ab" * 32},
               "experiments/task_lifecycle/task_guest.sh": {"bytes": 1, "sha256": "ab" * 32}}
    provider = draft_grant(scope, task_id="34" * 16, fixture_sha256=digest(PROJECTION),
        source_sha256=digest(sources), rule_sha256="cd" * 32, projection=PROJECTION,
        grant_id="56" * 16, not_before=100, expires_at=400, retain_until=86500, provider=provider_name)
    return {"format": "reef-integrated-task-run-v1", "run_id": "12" * 16, "task_id": "34" * 16,
        "reef_boot": "11111111-1111-4111-8111-111111111111",
        "hostname": "reef-core-01", "bios_uuid": "22222222-2222-4222-8222-222222222222",
        "authorization": {"authorized": False, "reference": "pending", "scope": "bounded-three-visit-task"},
        "identities": {**{role: {"name": role.lower(), "uid": uid, "gid": uid}
                          for role, uid in (("A", 982), ("B", 981), ("core", 980))}, "kvm_gid": 992},
        "source_files": sources, "source_sha256": digest(sources),
        "entry_files": {"persistent_store.py": "bc" * 32}, "enrolled_inventory_sha256": "de" * 32,
        "head_file_sha256": "ef" * 32,
        "rule_ref": {"generation": 7, "head_sha256": "ab" * 32,
                     "rule_version": "bounded-rest-deferral-v2", "rule_sha256": "cd" * 32},
        "fixture": copy.deepcopy(PROJECTION), "fixture_sha256": digest(PROJECTION),
        "images": {key: ("ab" if key == "controller_sha256" else "a1") * 32 for key in (
            "kernel_sha256", "stock_initramfs_sha256", "qemu_sha256", "image_sha256", "controller_sha256")},
        "bootstrap": {"grant_id": "78" * 16, "not_before_ns": 100_000_000_000,
                      "expires_ns": 400_000_000_000, "approval_ref": "pending"},
        "provider_grant": provider, "limits": dict(LIMITS),
        "not_before_ns": 100_000_000_000, "expires_ns": 400_000_000_000,
        "retain_until_ns": 86500_000_000_000}


class LiveAdmissionTests(unittest.TestCase):
    def test_frozen_source_contains_the_actual_runtime_image_builder_dependencies(self):
        with tempfile.TemporaryDirectory(prefix="reef-task-frozen-runtime-") as scratch:
            root = Path(scratch)
            for name in source_inventory():
                destination = root / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / name, destination)
            program = (
                "import importlib.util,json,sys,types\n"
                "from pathlib import Path\n"
                "root=Path(sys.argv[1])\n"
                "loaded={}\n"
                "for name,relative in (('bounded_habitat_image','experiments/legacy/g4_habitat_cycle/guest_images.py'),"
                "('bounded_cognition_image','experiments/legacy/g4_cognition/guest_image.py')):\n"
                " spec=importlib.util.spec_from_file_location(name,root/relative)\n"
                " module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)\n"
                " loaded[name]=str(Path(module.__file__).relative_to(root))\n"
                "for name in ('build_initramfs','cpu_guest_image'):\n"
                " loaded[name]=str(Path(sys.modules[name].__file__).relative_to(root))\n"
                "for name in ('grp','pwd','fcntl'):\n"
                " try: __import__(name)\n"
                " except ModuleNotFoundError: sys.modules[name]=types.ModuleType(name)\n"
                "sys.path.insert(0,str(root))\n"
                "from experiments.task_lifecycle.task_live import _runtime\n"
                "runtime,guard=_runtime()\n"
                "loaded['runtime']=str(Path(runtime.__file__).relative_to(root))\n"
                "loaded['guard']=str(Path(guard.__file__).relative_to(root))\n"
                "assert callable(runtime.cycle.Habitat) and callable(guard.guarded_habitat)\n"
                "print(json.dumps(loaded))\n")
            completed = subprocess.run([sys.executable, "-I", "-B", "-c", program, str(root)],
                                       cwd=root, capture_output=True, text=True, timeout=15)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            loaded = json.loads(completed.stdout)
            self.assertTrue(loaded["build_initramfs"].replace("\\", "/").endswith("support/g2b/build_initramfs.py"))
            self.assertTrue(loaded["cpu_guest_image"].replace("\\", "/").endswith("support/g2c/cpu_guest_image.py"))
            self.assertEqual(loaded["runtime"].replace("\\", "/"), "experiments/legacy/g4_cognition/return_stage.py")
            self.assertEqual(loaded["guard"].replace("\\", "/"), "experiments/legacy/g4_cognition/return_live_stage.py")

    def test_draft_is_reviewable_but_cannot_admit_any_start_or_send(self):
        draft = manifest()
        self.assertEqual(validate_manifest(draft, require_live=False), draft)
        with self.assertRaisesRegex(ValueError, "authorization"):
            validate_manifest(draft, now_ns=150_000_000_000)
        draft["authorization"].update(authorized=True, reference="new-specific-approval")
        with self.assertRaisesRegex(ValueError, "provider"):
            validate_manifest(draft, now_ns=150_000_000_000)

    def test_manifest_allows_only_the_explicit_runtime_helpers_outside_prototypes(self):
        draft = manifest()
        for name in RUNTIME_SUPPORT:
            draft["source_files"][name] = {"bytes": 1, "sha256": "ab" * 32}
        draft["source_sha256"] = digest(draft["source_files"])
        draft["provider_grant"]["source_sha256"] = draft["source_sha256"]
        self.assertEqual(validate_manifest(draft, require_live=False), draft)
        draft["source_files"]["REEF_Design_Documents/unapproved.py"] = {"bytes": 1, "sha256": "ab" * 32}
        draft["source_sha256"] = digest(draft["source_files"])
        draft["provider_grant"]["source_sha256"] = draft["source_sha256"]
        with self.assertRaisesRegex(ValueError, "source locator"):
            validate_manifest(draft, require_live=False)

    def test_controller_image_binding_is_required(self):
        row = manifest()
        del row["images"]["controller_sha256"]
        with self.assertRaisesRegex(ValueError, "controller"):
            validate_manifest(row, require_live=False)

    def test_excessive_resources_extra_fields_and_changed_payload_are_rejected(self):
        for mutation in (lambda row: row["limits"].update(starts=4),
                         lambda row: row.update(unknown=True),
                         lambda row: row["fixture"]["measurements"].append(41),
                         lambda row: row["rule_ref"].update(generation=6),
                         lambda row: row["rule_ref"].update(generation=1),
                         lambda row: row["provider_grant"].update(source_sha256="00" * 32)):
            row = manifest()
            mutation(row)
            with self.assertRaises(ValueError):
                validate_manifest(row, require_live=False)

    def test_missing_grant_cannot_create_an_evidence_or_state_directory(self):
        for provider in ("DeepSeek", "OpenAI"):
            with self.subTest(provider=provider), tempfile.TemporaryDirectory(prefix="reef-task-live-admission-") as scratch:
                root = Path(scratch)
                path = root / "draft.json"
                path.write_text(json.dumps(manifest(provider)), encoding="utf-8")
                with self.assertRaises(ValueError):
                    run(path, root / "proof", root / "state", root / "grants", root / "runtime",
                        key_loader=lambda: self.fail("Credential must not be read during denied admission"))
                self.assertEqual({item.name for item in root.iterdir()}, {"draft.json"})

    def test_exhausted_provider_allowance_fails_before_live_admission(self):
        row = manifest()
        row["authorization"].update(authorized=True, reference="specific-run-approval")
        row["provider_grant"].update(authorized=True, approval_ref="specific-provider-approval")
        row["bootstrap"]["approval_ref"] = "specific-bootstrap-approval"
        validate_manifest(row, now_ns=150_000_000_000)
        for field in ("max_calls", "input_token_limit", "output_token_limit", "spending_limit_nusd"):
            changed = copy.deepcopy(row)
            changed["provider_grant"][field] = 0
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate_manifest(changed, now_ns=150_000_000_000)

    def test_openai_live_admission_uses_the_explicit_profile_budget(self):
        row = manifest("OpenAI")
        row["authorization"].update(authorized=True, reference="new-openai-run-approval")
        row["provider_grant"].update(authorized=True, approval_ref="new-openai-provider-approval",
                                     spending_limit_nusd=1_088_000)
        row["bootstrap"]["approval_ref"] = "new-bootstrap-approval"
        self.assertEqual(validate_manifest(row, now_ns=150_000_000_000), row)
        insufficient = copy.deepcopy(row)
        insufficient["provider_grant"]["spending_limit_nusd"] = 1_087_999
        with self.assertRaisesRegex(ValueError, "provider authorization"):
            validate_manifest(insufficient, now_ns=150_000_000_000)

    def test_openai_manifest_cannot_switch_endpoint_model_or_expand_limits(self):
        original = manifest("OpenAI")
        self.assertEqual(validate_manifest(original, require_live=False), original)
        grant = original["provider_grant"]
        self.assertEqual((grant["provider"], grant["host"], grant["route"], grant["model"],
                          grant["spending_limit_nusd"]),
                         ("OpenAI", "api.openai.com", "/v1/chat/completions", "gpt-6-luna", 10_000_000))
        for key, value in (("provider", "DeepSeek"), ("host", "api.deepseek.com"),
                           ("route", "/chat/completions"), ("model", "deepseek-flash"),
                           ("input_rate_nusd", 300), ("spending_limit_nusd", 10_000_001),
                           ("timeout_seconds", 36), ("max_calls", 2), ("input_token_limit", 4097),
                           ("output_token_limit", 129), ("fallback_provider", "DeepSeek")):
            changed = copy.deepcopy(original)
            changed["provider_grant"][key] = value
            with self.subTest(field=key), self.assertRaises(ValueError):
                validate_manifest(changed, require_live=False)

    def test_bootstrap_consumption_is_global_to_grant_and_never_reset_by_run_id(self):
        row = manifest()
        row["bootstrap"]["approval_ref"] = "approved-bootstrap"
        guest = type("Guest", (), {"unit": "reef-task-example-b.service", "instance": "guest-instance",
                                   "b": type("Account", (), {"pw_uid": 981})()})()
        with tempfile.TemporaryDirectory(prefix="reef-task-bootstrap-") as scratch:
            first = BootstrapGrant(Path(scratch), row, guest, now_ns=lambda: 150_000_000_000)
            first.consume(1)
            changed = copy.deepcopy(row)
            changed["run_id"] = "99" * 16
            duplicate = BootstrapGrant(Path(scratch), changed, guest, now_ns=lambda: 150_000_000_000)
            with self.assertRaises(FileExistsError):
                duplicate.consume(1)
            with self.assertRaises(ValueError):
                first.consume(2)


if __name__ == "__main__":
    unittest.main()
