"""Acceptance checks for the disposable host-loss rehearsal."""

from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from reef.core import ExternalBackup, RecoveryView
from tools.restricted_recovery_drill import main, run_drill


class RestrictedRecoveryDrillTests(unittest.TestCase):
    def test_offline_cli_recovers_scoped_receipts_without_claiming_readiness(self):
        with tempfile.TemporaryDirectory() as scratch:
            process = subprocess.run(
                [sys.executable, "-B", "-m", "tools.restricted_recovery_drill"],
                env={**os.environ, "TMPDIR": scratch}, timeout=30, capture_output=True, text=True)
            self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
            self.assertEqual(list(Path(scratch).iterdir()), [])
        report = json.loads(process.stdout)
        self.assertEqual(report["offline_result"], "pass")
        self.assertEqual(report["checks"]["authorized_identity"], "known")
        self.assertEqual(report["checks"]["original_receipt"], "known")
        self.assertEqual(report["checks"]["protected_memory_after_loss"], "live_memory_key_required")
        self.assertEqual(report["old_instance_isolation"], "unverified")
        self.assertIs(report["backup_operational"], False)
        self.assertIs(report["dispatch_enabled"], False)
        self.assertEqual(report["recovery_readiness"], "not_established")
        self.assertEqual(report["checkpoint_age_target"], "not_claimed")
        self.assertEqual(report["restore_target"], "not_claimed")
        self.assertGreaterEqual(report["checkpoint_age_ns"], 0)
        self.assertEqual(report["read_at_ns"] - report["captured_at_ns"], report["checkpoint_age_ns"])
        self.assertEqual(report["checkpoint_older_than_one_hour"], report["checkpoint_age_ns"] > 3600 * 10**9)
        self.assertEqual(report["drill_over_four_hours"], report["restore_elapsed_ns"] > 14400 * 10**9)
        elapsed = report["phase_elapsed_ns"]
        self.assertGreaterEqual(report["total_elapsed_ns"], sum(elapsed.values()))
        recovery = ("verify_repository", "retrieve_bundle", "verify_controls", "stage", "read")
        self.assertGreaterEqual(report["restore_elapsed_ns"], sum(elapsed[name] for name in recovery))
        self.assertTrue(all(value >= 0 for value in elapsed.values()))
        self.assertNotRegex(process.stdout, r"[a-f0-9]{32}|Drill member|private note|synthetic memory")
        self.assertEqual(process.stderr, "")

    def test_loss_never_authorizes_replay_or_execution(self):
        report = run_drill()
        self.assertEqual(report["offline_result"], "pass", report)
        self.assertEqual(report["isolated_drill_state"], "incomplete")
        checks = report["checks"]
        self.assertEqual(checks["unknown_operation"], "not_in_checkpoint_not_proof_of_nonexecution")
        self.assertEqual(checks["replacement_occupation"], "effect_attribution_conflict")
        self.assertEqual(checks["original_occupation"], "occupied")
        self.assertEqual(checks["previous_generation"], "old_owner_not_fenced")
        self.assertEqual(checks["current_generation"], "old_owner_not_fenced")
        self.assertEqual(checks["open_as_core"], "refused")
        for case in ("no_authority", "outside_member", "outside_operation", "revoked", "terminated",
                     "withdrawn", "missing_record", "missing_witness", "stale_acknowledgement",
                     "rolled_back_pair", "rolled_back_witness", "earlier_deadline", "expired", "clock_rollback"):
            with self.subTest(case=case):
                self.assertEqual(checks[case], "current_recovery_authority_required")
        self.assertEqual(checks["past_one_hour"], "known")
        self.assertEqual(checks["embedded_authority"], "refused")
        self.assertEqual(checks["archive_unchanged"], "verified")

    def test_damage_and_unavailable_keys_block_recovery(self):
        report = run_drill()
        self.assertEqual(report["offline_result"], "pass", report)
        for case in ("missing_digest", "wrong_digest", "corrupt_sealed", "unseal_unavailable",
                     "corrupt_manifest", "corrupt_payload", "corrupt_part", "changed_after_open"):
            with self.subTest(case=case):
                self.assertEqual(report["checks"][case], "refused")
        self.assertEqual(report["checks"]["protected_memory_before_loss"], "known")
        self.assertEqual(report["checks"]["protected_memory_after_loss"], "live_memory_key_required")
        self.assertEqual(report["covered"]["selected_memory"], "ciphertext_only")
        self.assertEqual(report["covered"]["original_receipt"], "read_only")
        for excluded in ("ordinary_chat_bodies", "oauth_tokens", "provider_secrets", "member_files"):
            self.assertIn(excluded, report["excluded"])
        for gap in ("guest_disks", "guest_operation_journals", "encrypted_external_repository",
                    "old_execution_owner_fence", "current_independent_controls"):
            self.assertIn(gap, report["uncovered"])

    def test_source_is_gone_before_retrieval_and_failure_is_private(self):
        sources = []
        verify = ExternalBackup.verify

        def lose_access(backup, operation, *, expected_digest):
            if not sources:
                sources.append(backup.profile.parent)
            if backup.profile.parent != sources[0]:
                sources.append(sources[0].exists())
                raise PermissionError("sensitive detail")
            return verify(backup, operation, expected_digest=expected_digest)

        output = StringIO()
        with patch.object(ExternalBackup, "verify", lose_access), redirect_stdout(output):
            self.assertEqual(main([]), 1)
        self.assertEqual(sources[1:], [False])
        report = json.loads(output.getvalue())
        self.assertEqual(report["offline_result"], "fail")
        self.assertEqual(report["failed_phase"], "verify_repository")
        self.assertEqual(report["failure_reason"], "PermissionError")
        self.assertIn("verify_repository", report["phase_elapsed_ns"])
        self.assertNotIn("stage", report["phase_elapsed_ns"])
        self.assertNotIn("sensitive detail", output.getvalue())
        self.assertNotIn(str(sources[0]), output.getvalue())
        self.assertFalse(sources[0].parent.exists())

    def test_failure_to_deny_unknown_operation_fails_the_drill(self):
        lookup = RecoveryView.lookup

        def lose_uncertainty(view, member, operation):
            result = lookup(view, member, operation)
            if result["status"] == "unknown":
                return {**result, "status": "known"}
            return result

        with patch.object(RecoveryView, "lookup", lose_uncertainty):
            report = run_drill()
        self.assertEqual(report["offline_result"], "fail")
        self.assertEqual(report["failure_reason"], "unknown_operation")
        self.assertIs(report["backup_operational"], False)
