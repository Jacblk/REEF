"""Check the return trial's launch admission and private-access verdicts offline."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import os
if os.name != "posix":
    raise unittest.SkipTest("Requires Linux Habitat runtime imports; no native behavior is inferred on Windows")

import experiments.legacy.g4_cognition.return_stage as stage


class BootstrapTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.boot = self.folder / "boot-id"
        self.boot.write_text("current-boot\n")
        self.boot_patch = patch.object(stage.base, "BOOT", self.boot)
        self.boot_patch.start()
        self.addCleanup(self.boot_patch.stop)
        self.guest = SimpleNamespace(unit="bounded.service", instance="instance-one",
                                     b=SimpleNamespace(pw_uid=981))
        self.grant = stage.Bootstrap("test-run", self.guest,
                                     {"reef_boot": "current-boot"}, self.folder)

    def refused(self):
        with self.assertRaises(RuntimeError):
            self.grant.consume(1)
        self.assertFalse((self.folder / "bootstrap.json").exists())

    def test_valid_grant_is_consumed_once(self):
        self.grant.consume(1)
        saved = json.loads((self.folder / "bootstrap.json").read_bytes())
        self.assertEqual(saved["record"]["run"], "test-run")
        with self.assertRaises(FileExistsError):
            self.grant.consume(1)

    def test_expired_grant_does_not_authorize_a_start(self):
        with patch.object(stage.time, "monotonic_ns",
                          return_value=self.grant.record["expires_monotonic_ns"]):
            self.refused()

    def test_future_grant_does_not_authorize_a_start(self):
        with patch.object(stage.time, "monotonic_ns",
                          return_value=self.grant.record["monotonic_ns"] - 1):
            self.refused()

    def test_changed_reef_boot_does_not_authorize_a_start(self):
        self.boot.write_text("another-boot\n")
        self.refused()

    def test_changed_unit_does_not_authorize_a_start(self):
        self.guest.unit = "other.service"
        self.refused()

    def test_changed_instance_does_not_authorize_a_start(self):
        self.guest.instance = "other-instance"
        self.refused()

    def test_changed_uid_does_not_authorize_a_start(self):
        self.guest.b.pw_uid = 982
        self.refused()

    def test_rewritten_grant_does_not_authorize_a_start(self):
        data = json.loads((self.folder / "opportunity.json").read_bytes())
        data["run"] = "another-run"
        (self.folder / "opportunity.json").write_text(json.dumps(data))
        self.refused()

    def test_wrong_ordinal_does_not_consume_grant(self):
        with self.assertRaises(RuntimeError):
            self.grant.consume(2)
        self.assertFalse((self.folder / "bootstrap.json").exists())

    def test_directory_sync_failure_leaves_the_grant_closed(self):
        with patch.object(stage.os, "open", side_effect=OSError("directory sync unavailable")):
            with self.assertRaisesRegex(OSError, "directory sync unavailable"):
                self.grant.consume(1)
        self.assertTrue((self.folder / "bootstrap.json").exists())
        with self.assertRaises(FileExistsError):
            self.grant.consume(1)


class PrivateAccessTests(unittest.TestCase):
    def setUp(self):
        self.private = Path("private-b")
        self.extra = [self.private / "return" / "editions" / "deferred.json"]
        self.accounts = {name: SimpleNamespace(name=name) for name in ("A", "B", "core")}
        self.base_patch = patch.object(stage, "B", self.private)
        self.base_patch.start()
        self.addCleanup(self.base_patch.stop)

    def allowed(self, account, script, *paths):
        checkpoint = self.private / "private" / "checkpoint.sqlite"
        return [[account.name == "B", account.name == "B" and path == checkpoint] for path in paths]

    def probe(self, readings):
        with patch.object(stage.cycle, "as_role", side_effect=readings):
            return stage.private_access(self.accounts, self.extra, defer_failure=True)

    def test_b_checkpoint_is_writable_and_sealed_editions_are_read_only(self):
        result = self.probe(self.allowed)
        self.assertEqual(result["verdict"], "pass")
        self.assertEqual(result["paths"][-1], str(self.private / "private" / "checkpoint.sqlite"))
        self.assertEqual(result["read_write"]["B"], [[True, False]] * 5 + [[True, True]])
        self.assertEqual(result["read_write"]["A"], [[False, False]] * 6)
        self.assertEqual(result["read_write"]["core"], [[False, False]] * 6)

    def test_foreign_read_access_is_retained_as_failed_evidence(self):
        def exposed(account, script, *paths):
            rows = self.allowed(account, script, *paths)
            if account.name == "A":
                rows[1][0] = True
            return rows

        result = self.probe(exposed)
        self.assertEqual(result["verdict"], "fail")
        self.assertEqual(result["read_write"]["A"][1], [True, False])
        self.assertEqual(result["expected_read_write"]["A"][1], [False, False])
        self.assertEqual(set(result["read_write"]), {"A", "B", "core"})

    def test_b_cannot_write_a_sealed_edition(self):
        def writable_edition(account, script, *paths):
            rows = self.allowed(account, script, *paths)
            if account.name == "B":
                rows[-2][1] = True
            return rows

        result = self.probe(writable_edition)
        self.assertEqual(result["verdict"], "fail")
        self.assertEqual(result["read_write"]["B"][-2], [True, True])

    def test_b_requires_write_access_to_its_checkpoint(self):
        def checkpoint_read_only(account, script, *paths):
            rows = self.allowed(account, script, *paths)
            if account.name == "B":
                rows[-1][1] = False
            return rows

        result = self.probe(checkpoint_read_only)
        self.assertEqual(result["verdict"], "fail")
        self.assertEqual(result["read_write"]["B"][-1], [True, False])

    def test_probe_error_retains_the_other_principals_readings(self):
        def broken(account, script, *paths):
            if account.name == "A":
                raise RuntimeError("bounded probe failure")
            return self.allowed(account, script, *paths)

        result = self.probe(broken)
        self.assertEqual(result["verdict"], "fail")
        self.assertEqual(result["probe_errors"], {"A": "RuntimeError: bounded probe failure"})
        self.assertEqual(set(result["read_write"]), {"B", "core"})

    def test_legacy_callers_still_stop_on_a_failed_probe(self):
        with patch.object(stage.cycle, "as_role", return_value=[]):
            with self.assertRaisesRegex(RuntimeError, "Private access differs"):
                stage.private_access(self.accounts, self.extra)


if __name__ == "__main__":
    unittest.main()
