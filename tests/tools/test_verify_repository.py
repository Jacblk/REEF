"""Negative controls for source identity, source availability and import direction."""

import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[2] / "tools" / "verify_repository.py"
SPEC = importlib.util.spec_from_file_location("reef_verify_repository", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class RepositoryChecks(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="reef-verifier-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.raw = b"# Original contract\n\nAn immutable source.\n"
        self.git("init", "--quiet")
        self.blob = self.git("hash-object", "-w", "--stdin", data=self.raw).decode().strip()
        tree_line = "100644 blob " + self.blob + "\toriginal.md\n"
        self.tree = self.git("mktree", data=tree_line.encode()).decode().strip()
        self.commit = self.git("commit-tree", self.tree, data=b"Fixture source\n").decode().strip()
        self.git("update-ref", "refs/heads/design", self.commit)
        self.record = {"source_commit": self.commit, "source_path": "original.md", "git_blob": self.blob,
                       "sha256": hashlib.sha256(self.raw).hexdigest(), "bytes": len(self.raw),
                       "current_path": "reef/capabilities/current.py"}
        self.write("reef/capabilities/current.py", "VALUE = 1\n")
        self.write_registry()

        self.historical = self.git("commit-tree", self.tree, "-p", self.commit,
                                   data=b"Implementation fixture\n").decode().strip()
        self.implementation = {key: value for key, value in self.record.items() if key != "current_path"}
        self.implementation["source_commit"] = self.historical
        self.write_implementation()

    def write_implementation(self):
        self.write("docs/provenance/implementation-sources.json", json.dumps({
            "format": "reef-implementation-sources-v1", "repository": MODULE.SOURCE_REPOSITORY,
            "sources": [self.implementation]}))

    def test_implementation_links_require_exact_blobs_and_real_line_ranges(self):
        source = MODULE.SOURCE_REPOSITORY + "/blob/" + self.historical + "/original.md"
        for fragment in ("", "#L3", "#L1-L3", "#L0", "#L4", "#L3-L1", "#L1-L4", "#other"):
            with self.subTest(fragment=fragment):
                self.write("README.md", f"[source]({source}{fragment})\n")
                check = self.check("provenance")
                check.markdown_links()
                self.assertEqual(check.stats["verified_implementation_blobs"], 1)
                self.assertEqual(bool(check.failures), fragment not in ("", "#L3", "#L1-L3"), check.failures)

    def test_implementation_identity_cannot_substitute_a_missing_commit_or_tampered_content(self):
        for field, value in (("sha256", "0" * 64), ("bytes", 1), ("source_commit", "1" * 40),
                             ("source_path", "another.py"), ("git_blob", "f" * 40)):
            with self.subTest(field=field):
                old = self.implementation[field]
                self.implementation[field] = value
                self.write_implementation()
                check = self.check("provenance")
                self.assertEqual(check.stats["verified_implementation_blobs"], 0)
                self.assertTrue(check.failures)
                self.implementation[field] = old

    def git(self, *args, data=None):
        return subprocess.run(["git", "-C", str(self.root), "-c", "user.name=Verifier Fixture",
                               "-c", "user.email=fixture@example.invalid", *args], input=data,
                              check=True, capture_output=True, timeout=20).stdout

    def write(self, path, content):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    def write_registry(self):
        self.write(MODULE.REGISTRY, json.dumps({"format": "reef-design-sources-v1",
            "repository": MODULE.SOURCE_REPOSITORY, "baseline_commit": self.commit, "sources": [self.record]}))
        self.write(MODULE.MIGRATION, json.dumps({"format": "reef-structure-migration-v1",
            "baseline_commit": self.commit, "files": [{"source": "original.md",
            "target": "reef/capabilities/current.py", "kind": "move"}]}))

    def check(self, method):
        check = MODULE.Verification(self.root)
        getattr(check, method)()
        return check

    def test_actual_git_source_identity_passes_for_modified_working_copy(self):
        check = self.check("provenance")
        self.assertEqual(check.failures, [])
        self.assertEqual(check.stats["verified_source_blobs"], 1)

    def test_layout_requires_memories_public_interface_and_contracts(self):
        required = {"reef/memories/__init__.py", "reef/memories/contracts.py"}
        missing = {row["path"] for row in self.check("layout").failures}
        self.assertTrue(required <= missing)
        for path in required:
            self.write(path, "\"\"\"Member memory interface.\"\"\"\n")
        missing = {row["path"] for row in self.check("layout").failures}
        self.assertFalse(required & missing)

    def test_design_may_advance_while_preserving_baseline(self):
        descendant = self.git("commit-tree", self.tree, "-p", self.commit,
                              data=b"Later design discussion\n").decode().strip()
        self.git("update-ref", "refs/heads/design", descendant)
        self.assertEqual(self.check("provenance").failures, [])

    def test_missing_source_commit_fails_instead_of_skipping(self):
        self.record["source_commit"] = "0" * 40
        self.write_registry()
        check = self.check("provenance")
        self.assertTrue(check.failures)
        self.assertEqual(check.stats["verified_source_blobs"], 0)

    def test_missing_design_reference_fails(self):
        self.git("update-ref", "-d", "refs/heads/design")
        self.assertTrue(self.check("provenance").failures)

    def test_fetched_design_reference_passes_without_a_local_branch(self):
        self.git("update-ref", "refs/remotes/origin/design", self.commit)
        self.git("update-ref", "-d", "refs/heads/design")
        self.assertEqual(self.check("provenance").failures, [])

    def test_unrelated_design_history_fails(self):
        unrelated = self.git("commit-tree", self.tree, data=b"Unrelated history\n").decode().strip()
        self.git("update-ref", "refs/heads/design", unrelated)
        self.assertTrue(self.check("provenance").failures)

    def test_replacing_source_blob_with_another_valid_blob_fails(self):
        other = self.git("hash-object", "-w", "--stdin", data=b"another source").decode().strip()
        self.record["git_blob"] = other
        self.write_registry()
        self.assertTrue(self.check("provenance").failures)

    def test_tampered_sha256_fails_even_when_git_blob_exists(self):
        self.record["sha256"] = "0" * 64
        self.write_registry()
        self.assertTrue(self.check("provenance").failures)

    def test_migration_cannot_claim_an_unregistered_destination(self):
        self.write("reef/capabilities/other.py", "VALUE = 2\n")
        self.record["current_path"] = "reef/capabilities/other.py"
        self.write_registry()
        self.assertTrue(any(row["check"] == "migration" for row in self.check("provenance").failures))

    def test_working_link_cannot_replace_pinned_source_with_design_head(self):
        self.write("README.md", "[source](https://github.com/Jacblk/REEF/blob/design/original.md)\n")
        check = self.check("provenance")
        check.markdown_links()
        self.assertTrue(any(row["check"] == "source-link" for row in check.failures))

    def test_pinned_link_requires_source_path_in_registry(self):
        self.write("README.md", "[source](https://github.com/Jacblk/REEF/blob/" + self.commit + "/missing.md)\n")
        check = self.check("provenance")
        check.markdown_links()
        self.assertTrue(any(row["check"] == "source-link" for row in check.failures))

    def test_missing_local_target_and_heading_fail(self):
        self.write("README.md", "[missing](missing.md)\n[heading](docs/local.md#missing)\n")
        self.write("docs/local.md", "# Present\n")
        checks = {row["check"] for row in self.check("markdown_links").failures}
        self.assertEqual(checks, {"link", "link-anchor"})

    def test_private_peer_import_fails_but_own_implementation_is_allowed(self):
        self.write("reef/brains/_impl/local.py", "from reef.brains._impl.model import Backend\n")
        self.assertEqual(self.check("architecture").failures, [])
        self.write("reef/brains/_impl/local.py", "from reef.members._impl.registry import MemberRegistry\n")
        self.assertTrue(self.check("architecture").failures)

    def test_memories_internals_are_private_to_its_module_and_tests(self):
        self.write("reef/memories/__init__.py", "from ._impl.memory import Memory\n")
        self.write("reef/memories/_impl/memory.py", "from reef.memories.contracts import Record\n")
        self.write("tests/memories/test_memory.py", "from reef.memories._impl.memory import Memory\n")
        self.write("reef/core/_impl/memory.py", "from reef.memories import Memory\n"
                   "from reef.memories.contracts import Record\n")
        self.assertEqual(self.check("architecture").failures, [])
        for path in ("reef/core/_impl/memory.py", "reef/brains/_impl/memory.py",
                     "tests/core/test_memory.py"):
            with self.subTest(path=path):
                self.write(path, "from reef.memories._impl.memory import Memory\n")
                self.assertTrue(any(row["path"] == path and row["check"] == "dependency"
                                    for row in self.check("architecture").failures))
                self.write(path, "from reef.memories import Memory\n")

    def test_auditor_cannot_borrow_runtime_verdict_logic(self):
        self.write("verification/task_lifecycle/audit.py", "from experiments.task_lifecycle.rules import decide\n")
        self.assertTrue(self.check("architecture").failures)

    def test_auditor_standalone_entry_can_import_a_sibling_auditor(self):
        self.write("verification/task_lifecycle/helper.py", "VALUE = 1\n")
        self.write("verification/task_lifecycle/audit.py", "from helper import VALUE\n")
        self.assertEqual(self.check("architecture").failures, [])

    def test_auditor_third_party_dependency_is_rejected(self):
        self.write("verification/task_lifecycle/audit.py", "import requests\n")
        self.assertTrue(self.check("architecture").failures)

    def test_core_cannot_depend_on_experiment_code(self):
        self.write("reef/members/_impl/runtime.py", "from experiments.legacy.worker import run\n")
        self.assertTrue(self.check("architecture").failures)

    def test_capability_kernel_cannot_depend_on_a_domain_module(self):
        self.write("reef/capabilities/contracts.py", "from reef.members import MemberRegistry\n")
        self.assertTrue(self.check("architecture").failures)

    def test_member_lifecycle_cannot_depend_on_brain_execution(self):
        self.write("reef/members/_impl/registry.py", "from reef.brains import BrainManager\n")
        self.assertTrue(self.check("architecture").failures)

    def test_core_composes_public_modules_and_owns_its_implementation(self):
        self.write("reef/core/_impl/coordinator.py", "from reef.brains import BrainManager\n"
                   "from reef.members import MemberRegistry\nfrom reef.habitats import QemuManager\n"
                   "from reef.core._impl.model_access import CoreModelAccess\n")
        self.write("tests/core/test_coordinator.py", "from reef.core._impl.coordinator import Coordinator\n")
        self.write("tests/habitats/test_qemu.py", "from reef.habitats._impl.qemu import LinuxQemuDriver\n")
        self.assertEqual(self.check("architecture").failures, [])

    def test_lower_modules_and_foundation_cannot_import_core(self):
        for path in ("reef/capabilities/_impl/session.py", "reef/members/_impl/registry.py",
                     "reef/memories/_impl/memory.py", "reef/brains/_impl/manager.py",
                     "reef/habitats/_impl/manager.py", "reef/_foundation.py"):
            with self.subTest(path=path):
                self.write(path, "from reef.core import CoreModelAccess\n")
                self.assertTrue(any(row["path"] == path and row["check"] == "dependency"
                                    for row in self.check("architecture").failures))
                self.write(path, "VALUE = 1\n")

    def test_new_module_internals_cannot_be_imported_by_peers(self):
        for source, target in (("core", "habitats"), ("habitats", "core"),
                               ("brains", "habitats"), ("members", "habitats"),
                               ("memories", "brains"), ("members", "memories")):
            path = "reef/" + source + "/_impl/peer.py"
            with self.subTest(source=source, target=target):
                self.write(path, "from reef." + target + "._impl.manager import Manager\n")
                self.assertTrue(any(row["path"] == path and row["check"] == "dependency"
                                    for row in self.check("architecture").failures))
                self.write(path, "VALUE = 1\n")

    def test_relative_import_cannot_hide_reverse_core_dependency(self):
        self.write("reef/habitats/_impl/manager.py", "from ...core import CoreModelAccess\n")
        self.assertTrue(any("core orchestration" in row["message"]
                            for row in self.check("architecture").failures))

    def test_old_runtime_path_fails_but_negative_fixture_literal_is_allowed(self):
        self.write("tests/experiments/test_paths.py", "BAD_PATH = 'prototypes/removed.py'\n")
        self.assertEqual(self.check("architecture").failures, [])
        self.write("experiments/support/loader.py", "HELPER = 'prototypes/removed.py'\n")
        self.assertTrue(any(row["check"] == "runtime-path" for row in self.check("architecture").failures))

    def test_retired_import_in_test_is_not_a_negative_fixture_literal(self):
        self.write("tests/brains/test_old.py", "from prototypes.brains import Manager\n")
        self.assertTrue(self.check("architecture").failures)

    def test_reintroduced_archive_is_rejected(self):
        self.write("REEF_Design_Documents/reintroduced.md", "# Unexpected archive\n")
        self.assertTrue(any(row["path"] == "REEF_Design_Documents" for row in self.check("layout").failures))

    def test_default_run_skips_design_provenance_and_source_seal(self):
        self.git("update-ref", "-d", "refs/heads/design")
        check = MODULE.Verification(self.root)
        check.run()
        checks = {row["check"] for row in check.failures}
        self.assertNotIn("provenance", checks)
        self.assertNotIn("source-layout", checks)
        self.assertNotIn("verified_source_blobs", check.stats)
        self.assertNotIn("sealed_source_files", check.stats)

    def test_provenance_run_still_requires_design_and_the_source_seal(self):
        self.git("update-ref", "-d", "refs/heads/design")
        check = MODULE.Verification(self.root)
        check.run(provenance=True)
        checks = {row["check"] for row in check.failures}
        self.assertIn("provenance", checks)
        self.assertIn("source-layout", checks)

    def test_moving_blob_reference_fails_before_provenance_loads(self):
        self.write("README.md", "[source](https://github.com/Jacblk/REEF/blob/design/original.md)\n")
        check = self.check("markdown_links")
        self.assertTrue(any(row["check"] == "source-link" for row in check.failures))

    def test_pinned_blob_link_is_not_hashed_until_provenance_runs(self):
        self.write("README.md", "[source](https://github.com/Jacblk/REEF/blob/" + self.commit + "/missing.md)\n")
        check = self.check("markdown_links")
        self.assertFalse(any(row["check"] == "source-link" for row in check.failures))


if __name__ == "__main__":
    unittest.main()
