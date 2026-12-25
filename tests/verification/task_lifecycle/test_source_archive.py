"""Archive entry points must enforce the same independent source completeness gates."""

import io
import hashlib
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from experiments.task_lifecycle.task_evidence import ROOT, SOURCE_LAYOUT, source_inventory
from verification.task_lifecycle.verify_native_proof import SUITES, source_members


def archive_bytes(inventory):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w:gz") as archive:
        for name in inventory:
            raw = (ROOT / name).read_bytes()
            entry = tarfile.TarInfo(name)
            entry.size = len(raw)
            archive.addfile(entry, io.BytesIO(raw))
    return stream.getvalue()


class SourceArchiveTests(unittest.TestCase):
    def test_recovery_auditors_budget_the_source_tree_before_hashing_any_body(self):
        from verification.task_lifecycle import retained, verify_live_negative as negative
        from verification.task_lifecycle import verify_live_recovery as live, verify_recovery_proof as local

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "source").mkdir()
            members = {}
            for name, raw in (("source/one", b"x" * 20), ("source/two", b"y" * 20),
                              ("approved-binding.json", b"{}"), ("run.json", b"{}"),
                              ("source-manifest.json", b"{}")):
                (root / name).write_bytes(raw)
                members[name] = {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
            for auditor, header, args in (
                    (local, dict(format="reef-supervisor-recovery-proof-v1",
                                 mode="local-process", provider_mode="substituted"), ()),
                    (live, dict(format="reef-live-supervisor-recovery-proof-v1", mode="native-habitat",
                                provider_mode="live", scenario="INTEGRATED", expected_state="completed",
                                fault_points=list(live.FAULTS)), ()),
                    (negative, dict(format="reef-live-negative-recovery-proof-v1", mode="native-habitat",
                                    provider_mode="live", scenario="REVOKED_WAIT", expected_state="unknown",
                                    fault_points=[]), (members["run.json"]["sha256"],))):
                with (self.subTest(auditor=auditor.__name__), patch.object(retained, "LIMIT", 32),
                      self.assertRaisesRegex(local.InvalidProof, "retained-byte ceiling")):
                    auditor.sealed(root, dict(header, members=members), *args)

    def test_source_tar_checks_core_closure_even_when_members_and_hashes_match(self):
        inventory = source_inventory()
        layout = {"source_layout": SOURCE_LAYOUT}
        self.assertEqual(set(source_members(archive_bytes(inventory), inventory, layout_manifest=layout)), set(inventory))
        for missing in ("reef/_foundation.py", "reef/capabilities/__init__.py", "reef/brains/_impl/acp.py",
                        "experiments/legacy/rest_preference/g4_watch.py",
                        "experiments/legacy/g4_habitat_cycle/run_stage.py",
                        "experiments/legacy/g4_habitat_cycle/guest_init.sh"):
            with self.subTest(missing=missing):
                incomplete = {name: record for name, record in inventory.items() if name != missing}
                with self.assertRaisesRegex(ValueError, "Incomplete"):
                    source_members(archive_bytes(incomplete), incomplete, layout_manifest=layout)

    def test_archive_rejects_the_legacy_layout_with_fixed_reproduction_reference(self):
        inventory = source_inventory()
        with self.assertRaisesRegex(ValueError, "design at 3f675ba"):
            source_members(archive_bytes(inventory), inventory, layout_manifest={})

    def test_v2_native_suites_retain_kernel_and_independent_auditor_coverage(self):
        self.assertEqual(SUITES["capability-kernel"],
                         ["discover", "-s", "tests/capabilities", "-t", ".", "-v"])
        self.assertEqual(SUITES["task-auditors"],
                         ["discover", "-s", "tests/verification/task_lifecycle", "-t", ".", "-v"])
        self.assertEqual(len(SUITES), 8)
