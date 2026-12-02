"""Portable admission checks; these do not assert Linux execution succeeded."""

from pathlib import Path
import json
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from experiments.task_lifecycle.native_acceptance import Acceptance, ReadEntry, confirmed_private_denial, validate_binding


class NativeBindingTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="reef-native-binding-")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.out = self.root / "new-evidence"
        self.binding = {
            "principal": "B", "b_uid": 981, "b_gid": 981,
            "a_uid": 982, "a_gid": 982, "core_uid": 980, "core_gid": 980,
            "reef_boot": "233cba9d-0c64-47b9-82ad-c75b42d8e2b6", "run": "ab" * 16,
            "registry": str(self.root / "registry"), "output_directory": str(self.out),
            "expected_enrolled_head_sha256": "cd" * 32,
            "expected_enrolled_generation": 7, "expected_revision_operation": "ef" * 16,
            "entry_hashes": {name: "12" * 32 for name in (
                "persistent_store.py", "return_store.py", "followup_store.py",
                "index_store.py", "resume_store.py", "review_store.py")},
        }

    def test_valid_binding_does_not_create_output(self):
        self.assertEqual(validate_binding(self.binding, self.out), self.binding)
        self.assertFalse(self.out.exists())

    def test_invalid_identity_version_and_source_bindings_are_rejected(self):
        for change in ({"principal": "A"}, {"b_uid": 0}, {"b_uid": True},
                       {"a_uid": 981}, {"run": "not-a-run"}, {"reef_boot": "not-a-boot"},
                       {"expected_enrolled_generation": 6}, {"expected_revision_operation": "broken"},
                       {"expected_enrolled_head_sha256": "broken"}, {"entry_hashes": {}},
                       {"unexpected": True}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_binding({**self.binding, **change}, self.out)

    def test_output_must_be_fresh_absolute_bound_and_outside_registry(self):
        for path in (self.root / "another", Path("relative"), Path(self.binding["registry"]) / "proof"):
            config = {**self.binding, "output_directory": str(path)}
            argument = self.out if path.name == "another" else path
            with self.subTest(path=path), self.assertRaises(ValueError):
                validate_binding(config, argument)
        self.out.mkdir()
        with self.assertRaises(ValueError):
            validate_binding(self.binding, self.out)

    def test_binding_rejects_nontext_boot_and_path_values_without_creating_output(self):
        for change in ({"reef_boot": True}, {"registry": 12}, {"output_directory": None},
                       {"registry": "relative"}, {"entry_hashes": {**self.binding["entry_hashes"],
                                                                     "return_store.py": None}}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_binding({**self.binding, **change}, self.out)
        self.assertFalse(self.out.exists())

    def test_evidence_cannot_be_an_ancestor_of_enrolled_state(self):
        ancestor = self.root / "container"
        with self.assertRaises(ValueError):
            validate_binding({**self.binding, "registry": str(ancestor / "registry"),
                              "output_directory": str(ancestor)}, ancestor)
        self.assertFalse(ancestor.exists())

    def test_runner_policy_exposes_only_reads_for_the_enrolled_adapter(self):
        self.out.mkdir()
        (self.out / "events").mkdir()
        runner = Acceptance(self.binding, self.out)
        readonly = runner.session(None).describe()
        self.assertEqual(len(readonly), 1)
        self.assertEqual(set(readonly[0]["commands"]), {"read"})
        self.assertTrue(readonly[0]["lookup_allowed"])
        scratch = runner.session(None, writable=True).describe()
        self.assertEqual(set(scratch[0]["commands"]), {"read", "revise"})

    def test_process_failure_cannot_pass_a_foreign_identity_control(self):
        self.out.mkdir()
        (self.out / "events").mkdir()
        runner = Acceptance(self.binding, self.out)
        api = ReadEntry(runner, self.root / "entry.py", self.binding["a_uid"], self.binding["a_gid"])
        session = runner.session(api)
        identity = {"uid": api.uid, "gid": api.gid, "groups": [], "pid": 1234}
        stdout = ("REEF_ID " + json.dumps(identity) + "\n" +
                  json.dumps({"status": "unknown", "writes_paused": True}) + "\n").encode()
        command = {"version": 1, "action": "read", "arguments": {}}
        for failure in (subprocess.CompletedProcess([], 1, stdout, b"Worker failed"),
                        subprocess.TimeoutExpired([], 8, output=stdout)):
            with self.subTest(failure=type(failure).__name__):
                # The subprocess seam is injected; this is not a native-account pass.
                with patch("experiments.task_lifecycle.native_acceptance.subprocess.run",
                           return_value=subprocess.CompletedProcess([], 0, stdout, b"")):
                    self.assertEqual(session.execute("rules", command)["status"], "unknown")
                    self.assertTrue(confirmed_private_denial(api.last_observation, api.uid, api.gid))
                options = {"side_effect": failure} if isinstance(failure, Exception) else {"return_value": failure}
                with patch("experiments.task_lifecycle.native_acceptance.subprocess.run", **options):
                    outcome = session.execute("rules", command)
                self.assertEqual(outcome["status"], "unknown")
                self.assertFalse(confirmed_private_denial(api.last_observation, api.uid, api.gid))
                self.assertIn("exception_type", api.last_observation)

    def test_denial_evidence_requires_the_bound_identity_and_exact_boolean_reply(self):
        record = {"requested_uid": 982, "requested_gid": 982, "returncode": 0,
                  "observed_identity": {"uid": 982, "gid": 982, "groups": []},
                  "reply": {"status": "unknown", "writes_paused": True}}
        self.assertTrue(confirmed_private_denial(record, 982, 982))
        for change in ({"observed_identity": {"uid": 981, "gid": 982, "groups": []}},
                       {"observed_identity": {"uid": 982, "gid": 982, "groups": [981]}},
                       {"reply": {"status": "unknown", "writes_paused": 1}},
                       {"reply": {"status": "unknown"}}, {"returncode": False}):
            with self.subTest(change=change):
                self.assertFalse(confirmed_private_denial({**record, **change}, 982, 982))


if __name__ == "__main__":
    unittest.main()
