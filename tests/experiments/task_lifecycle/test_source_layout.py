"""Migration checks cover complete seals and independent rejection of changed sources."""

import json
import os
from pathlib import Path
import tempfile
import subprocess
import sys
import unittest

from experiments.task_lifecycle.task_evidence import Evidence, ROOT, SOURCE_LAYOUT, source_inventory, source_locator
from verification.task_lifecycle.source_layout import validate_source_layout


class SourceLayoutTests(unittest.TestCase):
    def test_inventory_includes_runtime_verifiers_fixture_support_and_guest_assets(self):
        inventory = source_inventory()
        for name in ("reef/brains/_impl/manager.py", "reef/members/_impl/worker.py",
                     "verification/task_lifecycle/verify_task_proof.py",
                     "tests/experiments/legacy/g4_cognition/test_revision_store.py",
                     "experiments/support/g2b/guest-init", "experiments/support/g2c/cpu_guest_init.sh"):
            self.assertIn(name, inventory)
        self.assertFalse(any(name.startswith("prototypes/") for name in inventory))

    def test_freeze_rejects_an_inventory_omitting_the_actual_implementation(self):
        inventory = source_inventory()
        del inventory["reef/brains/_impl/manager.py"]
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError, "incomplete"):
                Evidence(Path(folder) / "proof").freeze(inventory)

    def test_legacy_layout_fails_closed_with_a_pinned_reproduction_reference(self):
        with self.assertRaisesRegex(ValueError, "design at 3f675ba"):
            validate_source_layout(ROOT, {}, {})

    def test_frozen_source_detects_missing_changed_and_extra_files(self):
        inventory = source_inventory()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "proof"
            Evidence(root).freeze(inventory)
            manifest = {"source_layout": SOURCE_LAYOUT}
            validate_source_layout(root, manifest, inventory)
            target = root / "source/reef/brains/_impl/manager.py"
            original = target.read_bytes()
            target.write_bytes(original + b"\n# modified\n")
            with self.assertRaisesRegex(ValueError, "bytes differ"):
                validate_source_layout(root, manifest, inventory)
            target.write_bytes(original)
            extra = root / "source/reef/unsealed.py"
            extra.write_bytes(b"pass\n")
            with self.assertRaisesRegex(ValueError, "membership differs"):
                validate_source_layout(root, manifest, inventory)
            extra.unlink()
            for missing in ("reef/brains/_impl/manager.py", "experiments/legacy/rest_preference/g4_watch.py",
                            "experiments/legacy/g4_habitat_cycle/run_stage.py"):
                target = root / "source" / missing
                original = target.read_bytes()
                target.unlink()
                with self.assertRaisesRegex(ValueError, "Missing"):
                    validate_source_layout(root, manifest, inventory)
                with self.assertRaisesRegex(ValueError, "missing required"):
                    source_inventory(root / "source")
                target.write_bytes(original)

    def test_source_locators_reject_escape_and_noncanonical_spellings(self):
        for name in ("../reef/a.py", "/reef/a.py", "reef//a.py", "reef/../a.py", "reef/./a.py", "C:/reef/a.py", "docs/a.py"):
            with self.subTest(name=name):
                self.assertFalse(source_locator(name))

    def test_unchanged_inventory_reuses_parsing_for_the_whole_tree(self):
        from unittest.mock import patch

        first = source_inventory()
        with patch("ast.parse", side_effect=AssertionError("Reparsed an unchanged source")):
            self.assertEqual(source_inventory(), first)

    def test_repeated_inventory_checks_current_bytes_and_import_membership(self):
        inventory = source_inventory()
        with tempfile.TemporaryDirectory() as folder:
            proof = Path(folder) / "proof"
            Evidence(proof).freeze(inventory)
            source = proof / "source"
            probe = source / "reef/inventory_probe.py"
            probe.write_bytes(b"import reef.members\n")
            expected = source_inventory(source)
            original_stat = probe.stat()
            probe.write_bytes(b"import reef.memberz\n")
            os.utime(probe, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))
            with self.assertRaisesRegex(ValueError, "Unsealed local import"):
                source_inventory(source)
            probe.write_bytes(b"import reef.members\n")
            self.assertEqual(source_inventory(source), expected)

            dependency = source / "reef/inventory_dependency.py"
            dependency.write_bytes(b"VALUE = 1\n")
            probe.write_bytes(b"import reef.inventory_dependency\n")
            source_inventory(source)
            dependency.unlink()
            with self.assertRaisesRegex(ValueError, "Unsealed local import"):
                source_inventory(source)

    def test_cold_import_scan_checks_nested_suites_and_still_parses_expressions(self):
        inventory = source_inventory()
        with tempfile.TemporaryDirectory() as folder:
            proof = Path(folder) / "proof"
            Evidence(proof).freeze(inventory)
            source = proof / "source"
            probe = source / "reef/nested_probe.py"
            for suite in (
                "class C:\n    async def method(self):\n        import reef.absent",
                "if False:\n    from .absent import missing",
                "for item in ():\n    pass\nelse:\n    import reef.absent",
                "try:\n    pass\nexcept Exception:\n    import reef.absent",
                "try:\n    pass\nexcept* Exception:\n    import reef.absent",
                "try:\n    pass\nfinally:\n    import reef.absent",
                "match 1:\n    case 1:\n        import reef.absent",
            ):
                with self.subTest(suite=suite):
                    probe.write_text(suite + "\n", encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, "Unsealed local import.*reef/absent"):
                        source_inventory(source)
            probe.write_bytes(b"items = [1 for in values]\n")
            with self.assertRaises(SyntaxError):
                source_inventory(source)

    def test_missing_public_initializer_or_foundation_is_not_a_complete_seal(self):
        inventory = source_inventory()
        for name in ("reef/_foundation.py", "reef/capabilities/__init__.py", "reef/brains/_impl/acp.py"):
            with self.subTest(name=name):
                omitted = {key: value for key, value in inventory.items() if key != name}
                with self.assertRaisesRegex(ValueError, "Incomplete"):
                    validate_source_layout(ROOT, {"source_layout": SOURCE_LAYOUT}, omitted)

    def test_frozen_bundle_imports_public_modules_and_runs_its_local_worker(self):
        inventory = source_inventory()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "proof"
            Evidence(root).freeze(inventory)
            state = Path(folder) / "state"
            # 0o700 survives a 0o022 umask. The default mode would be group-readable.
            state.mkdir(mode=0o700)
            script = "\n".join((
                "import sys,time,json; from pathlib import Path; from uuid import uuid4",
                "sys.path.insert(0,sys.argv[1])",
                "from reef.capabilities import Context,Session,response",
                "from reef.members import MemberRegistry,MembersAdapter,LocalRuntime",
                "from reef.brains import BrainManager,BrainsAdapter",
                "runtime=LocalRuntime(Path(sys.argv[2])); member=uuid4().hex; activation=uuid4().hex",
                "runtime.prepare(member, {'note':'source bundle smoke'}, {'member_id':member})",
                "runtime.start(member, activation, expires_ns=time.time_ns()+10_000_000_000)",
                "deadline=time.monotonic()+8",
                "while time.monotonic()<deadline:",
                " result=runtime.observe(member,activation)",
                " if result['state']=='completed': break",
                " time.sleep(.02)",
                "assert result['state']=='completed',result",
                "print(json.dumps({'status':'completed','source':str(Path(sys.modules['reef'].__file__).parent)}))",
            ))
            completed = subprocess.run([sys.executable, "-I", "-B", "-c", script,
                                        str(root / "source"), str(state)], cwd=folder,
                                       capture_output=True, text=True, timeout=15)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            result = json.loads(completed.stdout)
            self.assertEqual(result["status"], "completed")
            self.assertEqual(Path(result["source"]), root / "source/reef")
