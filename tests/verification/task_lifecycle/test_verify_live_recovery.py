"""Native audit gate controls with explicitly substituted host observations."""

from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from verification.task_lifecycle.verify_live_recovery import native_identity
from verification.task_lifecycle.verify_recovery_proof import InvalidProof


class NativePreservationProofTests(unittest.TestCase):
    """Exercise retained proof files; BIOS and proc reads are not native evidence."""

    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory(prefix="reef-native-preservation-proof-")
        self.addCleanup(self.scratch.cleanup)
        self.root = Path(self.scratch.name)
        self.run = {
            "run_id": "ab" * 16, "reef_boot": "fixture-outer-boot", "hostname": "reef-core-01",
            "bios_uuid": "fixture-bios", "identities": {"B": {"uid": 981}, "kvm_gid": 992},
            "images": {"qemu_sha256": "11" * 32}, "entry_files": {"entry.py": "22" * 32},
            "enrolled_inventory_sha256": "33" * 32, "head_file_sha256": "44" * 32,
        }
        self.before = {
            **{key: self.run[key] for key in ("reef_boot", "hostname", "bios_uuid", "identities",
                                             "images", "entry_files", "head_file_sha256")},
            "source_files": {"controller.sh": {"bytes": 12, "sha256": "55" * 32}},
            "source_sha256": "66" * 32, "head": {"generation": 7},
            "rule_ref": {"rule_sha256": "77" * 32},
            "enrolled_inventory": {"tree_sha256": self.run["enrolled_inventory_sha256"]},
            "entry_inventory": {"tree_sha256": "88" * 32},
        }
        self.write("run.json", self.run)
        self.write("admission.json", self.before)
        self.record_after(self.before)
        self.write("authority.json", {
            "format": "reef-supervisor-authority-v1", "run_id": self.run["run_id"],
            "authorized": True, "revoked": [],
            "manifest_sha256": hashlib.sha256((self.root / "run.json").read_bytes()).hexdigest(),
        })
        self.report = {
            "verdict": "pass", "boot_id": self.run["reef_boot"], "b_uid": 981,
            "qemu_sha256": self.run["images"]["qemu_sha256"], "kvm_device": {"gid": 992},
            "closed": True, "armed": True,
            "checkpoints": [{"qemu_matches": [], "b_kvm_descriptors": [], "b_leaves": {},
                             "systemd_units": []}],
            "controls": [{"phase": phase, "uid": 1000, "gid": 1000,
                          "supplementary_groups": [], "exit_code": 0,
                          "version": "QEMU emulator version fixture"} for phase in ("before", "after")],
            "connector_pid": 12345, "connector_process_start": "42",
        }
        self.write("native-execution.json", self.report)
        self.write("connector-ready.json", {
            "pid": 12345, "process_start": "42", "run_id": self.run["run_id"],
        })
        original_read_text = Path.read_text

        def substituted_host_read(path, *args, **kwargs):
            if path == Path("/sys/class/dmi/id/product_uuid"):
                return "fixture-bios"
            if path == Path("/proc/12345/stat"):
                return "12345 (connector) " + " ".join(["0"] * 19 + ["42"])
            return original_read_text(path, *args, **kwargs)

        self.enterContext(patch.object(Path, "read_text", substituted_host_read))

    def write(self, name, value):
        (self.root / name).write_text(json.dumps(value, sort_keys=True), encoding="utf-8")

    def record_after(self, after):
        self.write("native-after.json", after)
        self.write("native-preservation.json", {
            key: {"before": value, "after": after[key], "preserved": True}
            for key, value in self.before.items()
        })

    def test_unchanged_native_inventory_passes_with_substituted_host_observations(self):
        self.assertEqual(native_identity(self.root, self.run), self.report)

    def test_native_identity_rejects_changed_state_despite_preserved_report(self):
        self.assertEqual(native_identity(self.root, self.run), self.report)
        for key, changed in (("head", {"generation": 99}),
                             ("head", {"generation": 7.0}),
                             ("head_file_sha256", "99" * 32),
                             ("enrolled_inventory", {"tree_sha256": "aa" * 32}),
                             ("entry_inventory", {"tree_sha256": "bb" * 32})):
            with self.subTest(key=key):
                after = deepcopy(self.before)
                after[key] = changed
                self.record_after(after)
                with self.assertRaisesRegex(InvalidProof, "Native preservation"):
                    native_identity(self.root, self.run)


if __name__ == "__main__":
    unittest.main()
