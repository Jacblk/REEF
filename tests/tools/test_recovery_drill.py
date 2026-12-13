"""Isolated restore rehearsals use real exports and disposable authority records."""

import hashlib
import json
import os
import subprocess
import sys
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.core import RecoveryControls, RecoveryView
from tests.core import test_runtime as fixtures


class RecoveryDrillTests(unittest.TestCase):
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member

    def setUp(self):
        fixtures.CoreRuntimeTests.setUp(self)
        self.selected = self.member("PrivateName", start=False)
        self.profile = self.core.profile["profile_id"]
        self.controls = RecoveryControls(self.folder / "controls", self.folder / "witness")
        self.controls.establish(self.profile, uuid4().hex)
        self.controls.advance(self.profile, uuid4().hex)
        grant = self.controls.grant(self.profile, self.selected, "identity", uuid4().hex)
        self.scratch = self.folder / "scratch"
        self.scratch.mkdir(mode=0o700)
        self.options = dict(controls=self.controls, acknowledged=grant["result"]["sequence"],
                            member_id=self.selected, scratch=self.scratch)

    def export(self):
        source = self.folder / uuid4().hex
        receipt = self.core.export_recovery(source, uuid4().hex, members=[], authorize=lambda _: False)
        self.assertEqual(receipt["result"]["state"], "complete", receipt)
        return source, receipt["result"]["bundle_digest"]

    def evidence(self, digest, **overrides):
        observed = time.time_ns()
        document = {"format": "reef-owner-isolation-v1", "profile_id": self.profile,
                    "generation": 2, "sequence": self.options["acknowledged"],
                    "bundle_digest": digest, "old_instance_isolated": True,
                    "observed_at_ns": observed, "valid_until_ns": observed + 60 * 10 ** 9}
        value = json.dumps({**document, **overrides}).encode("ascii")
        path = self.folder / uuid4().hex
        with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as stream:
            stream.write(value)
        return path, hashlib.sha256(value).hexdigest()

    def test_latest_point_reopens_under_current_authority_without_claiming_external_isolation(self):
        first = self.export()
        latest = self.export()
        report = RecoveryView.drill([latest, first], **self.options)
        self.assertEqual(report["bundle_digest"], latest[1])
        self.assertGreaterEqual(report["checkpoint_age_ns"], 0)
        self.assertGreaterEqual(report["restore_elapsed_ns"], 0)
        self.assertEqual(report["checkpoint_age_target"], "not_claimed")
        self.assertEqual(report["restore_target"], "not_claimed")
        self.assertEqual(report["old_instance_isolation"], "unverified")
        self.assertEqual(report["state"], "incomplete")
        self.assertFalse(report["dispatch_enabled"])
        self.assertFalse(report["backup_operational"])
        self.assertEqual(report["disk_coverage"]["guest_disks"], "uncovered")
        self.assertEqual(report["disk_coverage"]["guest_snapshots"], "uncovered")
        self.assertNotIn("PrivateName", json.dumps(report))
        self.assertNotIn(self.selected, json.dumps(report))
        self.assertEqual(list(self.scratch.iterdir()), [])
        self.assertEqual(self.model_requests, [])
        self.assertEqual(self.driver.launches, [])

    def test_cli_binds_external_attestation_to_current_generation_and_checkpoint(self):
        source, digest = self.export()
        path, checksum = self.evidence(digest)
        command = [sys.executable, "-B", "-m", "tools.recovery_drill",
                   "--bundle", str(source), digest, "--scratch", str(self.scratch),
                   "--controls", str(self.controls.root), "--witness", str(self.controls.witness),
                   "--acknowledged", str(self.options["acknowledged"]), "--member", self.selected]
        incomplete = subprocess.run(command, capture_output=True, text=True, timeout=15)
        self.assertEqual(incomplete.returncode, 1, incomplete.stderr)
        self.assertEqual(json.loads(incomplete.stdout)["state"], "incomplete")
        completed = subprocess.run(command + ["--isolation", str(path), checksum],
                                   capture_output=True, text=True, timeout=15)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        report = json.loads(completed.stdout)
        self.assertEqual(report["state"], "complete")
        self.assertEqual(report["old_instance_isolation"], "external_attestation_checked")
        self.assertEqual(report["recovery_readiness"], "not_established")
        self.assertFalse(report["backup_operational"])
        self.assertFalse(report["dispatch_enabled"])
        self.assertEqual(report["checkpoint_age_target"], "not_claimed")
        self.assertEqual(report["restore_target"], "not_claimed")
        self.assertEqual(list(self.scratch.iterdir()), [])

    def test_old_point_is_reported_without_turning_the_hourly_goal_into_a_refusal(self):
        point = self.export()
        now = time.time_ns()
        hour = 3600 * 10 ** 9
        with patch("time.time_ns", return_value=now + 2 * hour):
            report = RecoveryView.drill([point], **self.options)
        self.assertTrue(report["checkpoint_older_than_one_hour"])
        self.assertFalse(report["drill_over_four_hours"])
        for invalid_time in (now - hour, now + 30 * 24 * hour):
            with patch("time.time_ns", return_value=invalid_time), self.assertRaises(ValueError):
                RecoveryView.drill([point], **self.options)

    def test_missing_digest_corruption_and_live_staging_fail_closed(self):
        source, digest = self.export()
        with self.assertRaises(ValueError):
            RecoveryView.drill([(source, None)], **self.options)
        nested = self.root / "scratch"
        nested.mkdir(mode=0o700)
        with self.assertRaises(ValueError):
            RecoveryView.drill([(source, digest)], **{**self.options, "scratch": nested})
        with (source / "critical.json").open("ab") as stream:
            stream.write(b" ")
        with self.assertRaises(ValueError):
            RecoveryView.drill([self.export(), (source, digest)], **self.options)
        self.assertEqual(list(self.scratch.iterdir()), [])

    def test_stale_sequence_and_withdrawn_grant_cannot_verify_read_access(self):
        point = self.export()
        revoked = self.controls.withdraw(self.profile, self.selected, "identity", uuid4().hex)
        with self.assertRaises(PermissionError):
            RecoveryView.drill([point], **self.options)
        self.options["acknowledged"] = revoked["result"]["sequence"]
        with self.assertRaises(PermissionError):
            RecoveryView.drill([point], **self.options)
        self.assertEqual(list(self.scratch.iterdir()), [])

    def test_stale_mismatched_and_untrusted_isolation_cannot_complete_a_drill(self):
        point = self.export()
        for overrides in ({"profile_id": uuid4().hex}, {"generation": 1}, {"sequence": 2},
                          {"old_instance_isolated": 1}, {"bundle_digest": "0" * 64},
                          {"valid_until_ns": time.time_ns() - 1}, {"observed_at_ns": 1}):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                evidence = self.evidence(point[1], **overrides)
                RecoveryView.drill([point], isolation=evidence, **self.options)
        path, _ = self.evidence(point[1])
        with self.assertRaises(ValueError):
            RecoveryView.drill([point], isolation=(path, "0" * 64), **self.options)
        self.assertEqual(list(self.scratch.iterdir()), [])
