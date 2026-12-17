"""Optional encrypted repository round trip on a wholly synthetic local profile."""

import json
import os
import shutil
import subprocess
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.core import RecoveryView
from tests.core import test_runtime as fixtures
from tools import restic_recovery as adapter


class RepositoryChecks(unittest.TestCase):
    def test_check_requires_a_supported_cli_and_a_completed_zero_error_summary(self):
        self.assertEqual(adapter.version({"message_type": "version", "version": "0.18.0"}), "0.18.0")
        for value in ("0.17.3", "0.18.0-beta", "0.20", "not-a-release", None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                adapter.version({"message_type": "version", "version": value})
        ok = {"message_type": "summary", "num_errors": 0}
        adapter.integrity(ok)
        for problem in ({"num_errors": 1}, {"num_errors": False}, {"message_type": "status"},
                        {"broken_packs": ["pack"]}, {"suggest_repair_index": True}):
            with self.subTest(problem=problem), self.assertRaises(ValueError):
                adapter.integrity({**ok, **problem})

    def test_rejects_prefixes_wrong_and_ambiguous_operation_tags(self):
        tag = "reef-" + "1" * 32
        valid = {"id": "a" * 64, "tags": [tag]}
        self.assertEqual(adapter.snapshot([valid], tag), valid["id"])
        for rows in ([valid, valid], [{**valid, "id": "a" * 8}], [{**valid, "tags": ["other"]}]):
            with self.assertRaises(ValueError):
                adapter.snapshot(rows, tag)

    def test_a_failed_command_cannot_print_paths_or_key_material(self):
        with patch.object(adapter, "run", side_effect=OSError("private-path")):
            result = adapter.report(None)
        self.assertEqual(result["status"], "unknown")
        self.assertNotIn("private", json.dumps(result))
        self.assertFalse(result["dispatch_enabled"])


def has_supported_restic():
    if os.name != "posix" or not shutil.which("restic"):
        return False
    try:
        adapter.version(json.loads(subprocess.check_output(["restic", "version", "--json"],
                        stderr=subprocess.DEVNULL, timeout=10)))
        return True
    except (ValueError, OSError, subprocess.SubprocessError):
        return False


class ResticTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    member = fixtures.CoreRuntimeTests.member
    reopen = fixtures.CoreRuntimeTests.reopen

    def test_publish_check_restore_and_retry_without_the_original_host(self):
        if not has_supported_restic():
            self.skipTest("optional restic CLI with JSON integrity reports")
        member = self.member("SensitiveFixture", start=False)
        bundle, op = self.folder / "bundle", uuid4().hex
        export = self.core.export_recovery(bundle, op, members=[], authorize=lambda _: False)
        digest = export["result"]["bundle_digest"]
        repo, scratch = self.folder / "repo", self.folder / "scratch"
        for directory in (repo, scratch):
            directory.mkdir(mode=0o700)
        key = self.folder / "fixture-key"
        key.write_text(uuid4().hex + "\n")
        key.chmod(0o600)
        env = {"PATH": os.environ["PATH"], "RESTIC_PASSWORD_FILE": str(key), "GOMAXPROCS": "2"}
        init = subprocess.check_output(["restic", "--no-cache", "--json", "-r", "local:" + str(repo), "init"],
                                       env=env, timeout=45)
        repo_id = json.loads(init)["id"]
        base = ["--repository", str(repo), "--repository-id", repo_id, "--digest", digest, "--scratch", str(scratch)]

        def invoke(*args):
            with patch.dict(os.environ, env, clear=True):
                return adapter.report(adapter.parser().parse_args(base + list(args)))

        backup = invoke("publish", "--bundle", str(bundle))
        self.assertEqual(backup["status"], "known", backup)
        self.assertNotIn("SensitiveFixture", json.dumps(backup))
        self.assertEqual(backup["operation_id"], op)
        self.assertEqual(backup["repository_id"], repo_id)
        self.assertEqual(backup["bundle_digest"], digest)
        self.assertEqual(backup["verified_at_ns"], backup["captured_at_ns"] + backup["checkpoint_age_ns"])
        self.assertRegex(backup["restic_version"], r"^\d+\.\d+\.\d+$")
        self.assertFalse(backup["backup_operational"])
        self.assertFalse(backup["dispatch_enabled"])
        repeated = invoke("publish", "--bundle", str(bundle))
        self.assertEqual(repeated["snapshot_id"], backup["snapshot_id"])
        self.assertTrue(repeated["reused"])
        self.assertFalse(any(b"SensitiveFixture" in path.read_bytes() for path in (repo / "data").rglob("*") if path.is_file()))
        bundle.rename(self.folder / "detached-bundle")
        self.root.rename(self.folder / "detached-core")
        view = self.folder / "view"
        restore = ["restore", "--snapshot", backup["snapshot_id"], "--destination", str(view),
                   "--operation-id", uuid4().hex]
        wrong = self.folder / "other-key"
        wrong.write_text(uuid4().hex + "\n")
        wrong.chmod(0o600)
        env["RESTIC_PASSWORD_FILE"] = str(wrong)
        self.assertEqual(invoke(*restore)["status"], "unknown")
        self.assertFalse(view.exists())
        env["RESTIC_PASSWORD_FILE"] = str(key)
        restored = invoke(*restore)
        self.assertEqual(restored["status"], "known", restored)
        self.assertEqual(restored["integrity"], "verified")
        self.assertFalse(restored["dispatch_enabled"])
        self.assertEqual(RecoveryView(view).member(member)["status"], "rejected")
        self.assertEqual(RecoveryView(view, authorize=lambda *_: True).member(member)["status"], "known")
        pack = next(file for file in (repo / "data").rglob("*") if file.is_file())
        pack.rename(self.folder / "detached-pack")
        self.assertEqual(invoke(*restore)["status"], "unknown")
        self.assertEqual(list(scratch.iterdir()), [])
