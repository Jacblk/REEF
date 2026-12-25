"""Audit synthetic, content-free ecosystem traces through the directory interface."""

import json
import tempfile
from unittest.mock import patch
from pathlib import Path

from verification.ecosystem.verify_ecosystem_proof import audit
from verification.ecosystem import verify_ecosystem_proof as proof

from ._archive import ALICE, BOB, CLAIM, ArchiveFixture


def action(member, signature, status="known", count=1):
    return {"kind": "action", "member_id": member, "signature_sha256": signature * 64,
            "status": status, "count": count}


def ack(sender, recipient, operation, reply_to):
    return {"kind": "ack", "sender": sender, "recipient": recipient,
            "operation_id": operation * 32, "reply_to": reply_to * 32}


class EcosystemProofTests(ArchiveFixture):
    def test_dual_mode_snapshot_validates_the_same_eligible_events_once(self):
        with patch.object(proof, "_classify", wraps=proof._classify) as classify:
            refused = self.archive([CLAIM])
            with self.assertRaises(proof.InvalidProof):
                proof.audit_trial_snapshot(refused)
            self.assertEqual(audit(refused, mode="trial")["status"], "fail")
            classify.assert_not_called()
        root = self.archive([CLAIM], experimental_trial=True)
        with patch.object(proof, "_validate_events", wraps=proof._validate_events) as validation:
            events, outcomes = proof.audit_trial_snapshot(root)
        self.assertEqual(validation.call_count, 1)
        self.assertEqual(events, [CLAIM])
        for mode in ("production", "trial"):
            self.assertEqual(outcomes, audit(root, mode=mode)["outcomes"])

    def test_uncorroborated_claim_is_only_l0_by_default(self):
        result = audit(self.archive([CLAIM]))
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["mode"], "production")
        self.assertEqual(result["outcomes"], {"L0": ["1" * 32], "L1": [], "L2": []})

    def test_production_refuses_private_material_without_partial_results_or_echoes(self):
        private = "private text must not escape"
        for extra in ({"memory_body": private}, {"private_chat": {"text": private}},
                      {"owner": private}, {"claim_id": [private]}, {"kind": "message", "text": private}):
            with self.subTest(fields=tuple(extra)):
                result = audit(self.archive([CLAIM, {**CLAIM, "claim_id": "2" * 32, **extra}]))
                self.assertEqual(result["status"], "fail")
                self.assertTrue(result["errors"])
                self.assertNotIn(private, json.dumps(result))
                self.assertNotIn("outcomes", result)
                self.assertNotIn("metrics", result)

    def test_trial_requires_an_explicit_boolean_opt_in(self):
        for metadata in ({}, {"experimental_trial": False}, {"experimental_trial": 1},
                         {"experimental_trial": "true"}, {"experimental_trial": None}):
            with self.subTest(metadata=metadata):
                self.assertEqual(audit(self.archive([CLAIM], **metadata), mode="trial")["status"], "fail")
        path = self.archive([CLAIM], experimental_trial=True)
        self.assertEqual(audit(path, mode="trial")["status"], "pass")

    def test_trial_marker_does_not_select_the_operating_mode(self):
        path = self.archive([CLAIM], experimental_trial=True)
        self.assertEqual(audit(path)["mode"], "production")
        self.assertEqual(audit(path, mode="live")["status"], "fail")

    def test_trial_does_not_admit_private_text_in_events_or_manifest(self):
        for events, metadata in (([{**CLAIM, "text": "private"}], {}),
                                 ([CLAIM], {"notes": {"body": "private"}})):
            with self.subTest(metadata=metadata):
                path = self.archive(events, experimental_trial=True, **metadata)
                self.assertEqual(audit(path, mode="trial")["status"], "fail")

    def test_unlisted_archive_members_fail_in_both_modes(self):
        path = self.archive([CLAIM], experimental_trial=True)
        (path / "chat.txt").touch(mode=0o600, exist_ok=False)
        (path / "chat.txt").write_text("private", encoding="utf-8")
        for mode in ("production", "trial"):
            with self.subTest(mode=mode):
                self.assertEqual(audit(path, mode=mode)["status"], "fail")

    def test_changed_event_bytes_cannot_supply_evidence_under_an_old_seal(self):
        path = self.archive([CLAIM])
        (path / "events.json").write_text(json.dumps([{**CLAIM, "owner": BOB}]), encoding="utf-8")
        self.assertEqual(audit(path)["status"], "fail")

    def test_ambiguous_or_malformed_archives_fail_closed(self):
        self.assertEqual(audit(self.root / "missing")["status"], "fail")
        for raw in (b"[]", b"{}", b"null", b"\xff", b"[", b"[" * 2000 + b"]" * 2000,
                    json.dumps([CLAIM]).replace('"owner":', '"owner":"private","owner":').encode()):
            with self.subTest(prefix=raw[:12]):
                self.assertEqual(audit(self.archive(raw))["status"], "fail")

    def test_a_duplicate_trial_marker_cannot_override_a_refusal(self):
        path = self.archive([CLAIM], experimental_trial=True) / "manifest.json"
        path.write_text('{"experimental_trial":false,' + path.read_text(encoding="utf-8")[1:],
                        encoding="utf-8")
        self.assertEqual(audit(self.root, mode="trial")["status"], "fail")

    def test_even_correctly_sealed_links_outside_the_archive_are_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            for name in ("manifest.json", "events.json"):
                with self.subTest(name=name):
                    path = self.archive([CLAIM]) / name
                    outside = path.rename(Path(folder) / name)
                    try:
                        path.symlink_to(outside)
                    except OSError as error:
                        self.skipTest(f"Cannot create symlinks: {error}")
                    self.assertEqual(audit(self.root)["status"], "fail")
                    path.unlink()

    def test_overlong_archive_members_are_refused_even_if_only_padded_with_spaces(self):
        path = self.archive([CLAIM]) / "manifest.json"
        with path.open("ab") as stream:
            stream.write(b" " * 4096)
        self.assertEqual(audit(self.root)["status"], "fail")
        raw = json.dumps([CLAIM]).encode() + b" " * (8 * 1024 * 1024)
        self.assertEqual(audit(self.archive(raw))["status"], "fail")

    def test_receipts_cannot_be_reassigned_replayed_or_invent_state_transitions(self):
        transition = {**CLAIM, "kind": "transition", "operation_id": "4" * 32,
                      "status": "known", "before": "pending", "after": "accepted"}
        for evidence in ([CLAIM], [{**transition, "owner": BOB}], [{**transition, "claim_id": "2" * 32}],
                         [{**transition, "operation_id": "not-an-operation"}],
                         [{**transition, "before": "declined"}],
                         [{**transition, "before": "unstructured text"}],
                         [transition, {**CLAIM, "claim_id": "2" * 32}, {**transition, "claim_id": "2" * 32}]):
            with self.subTest(evidence=evidence):
                self.assertEqual(audit(self.archive([CLAIM, *evidence]))["status"], "fail")

    def test_only_a_confirmed_transition_changes_the_claim_level(self):
        pending = {**CLAIM, "claim_id": "2" * 32}
        rejected = {**CLAIM, "claim_id": "3" * 32}
        transition = {**CLAIM, "kind": "transition", "operation_id": "4" * 32,
                      "status": "known", "before": "pending", "after": "accepted"}
        result = audit(self.archive([
            CLAIM, pending, rejected, transition,
            {**transition, "claim_id": pending["claim_id"], "operation_id": "5" * 32, "after": "pending"},
            {**transition, "claim_id": rejected["claim_id"], "operation_id": "6" * 32,
             "status": "rejected"},
        ]))
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["outcomes"], {"L0": ["2" * 32, "3" * 32], "L1": ["1" * 32], "L2": []})

    def test_only_independent_success_promotes_to_l2_and_never_counts_twice(self):
        peer = {**CLAIM, "kind": "verification", "verifier": BOB, "operation_id": "4" * 32,
                "confirmed": True}
        result = audit(self.archive([
            CLAIM, {**CLAIM, "claim_id": "2" * 32}, {**CLAIM, "claim_id": "3" * 32},
            peer, {**CLAIM, "kind": "transition", "operation_id": "5" * 32,
                   "status": "known", "before": "pending", "after": "accepted"},
            {**peer, "claim_id": "2" * 32, "operation_id": "6" * 32, "verifier": ALICE},
            {**peer, "claim_id": "3" * 32, "operation_id": "7" * 32, "confirmed": False},
        ]))
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["outcomes"], {"L0": ["2" * 32, "3" * 32], "L1": [], "L2": ["1" * 32]})

    def test_an_external_artifact_must_actually_change_for_l1(self):
        artifact = {**CLAIM, "kind": "artifact", "before_sha256": "d" * 64, "after_sha256": "e" * 64}
        result = audit(self.archive([
            CLAIM, artifact, {**CLAIM, "claim_id": "2" * 32},
            {**artifact, "claim_id": "2" * 32, "after_sha256": "d" * 64},
        ]))
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["outcomes"], {"L0": ["2" * 32], "L1": ["1" * 32], "L2": []})

    def test_automated_l2_requires_a_read_only_match_to_the_sealed_result(self):
        artifact = {**CLAIM, "kind": "artifact", "before_sha256": "d" * 64, "after_sha256": "e" * 64}
        check = {**CLAIM, "kind": "artifact_check", "observed_sha256": "e" * 64, "read_only": True}
        for observation, level in ((check, "L2"), ({**check, "observed_sha256": "d" * 64}, "L1"),
                                   ({**check, "read_only": False}, "L1")):
            with self.subTest(observation=observation):
                result = audit(self.archive([CLAIM, artifact, observation]))
                self.assertEqual(result["status"], "pass")
                self.assertEqual(result["outcomes"][level], ["1" * 32])
                self.assertEqual(sum(map(len, result["outcomes"].values())), 1)
        for invalid in ([check], [artifact, {**artifact, "after_sha256": "f" * 64}, check],
                        [artifact, {**check, "observed_sha256": "private text"}]):
            with self.subTest(invalid=invalid):
                self.assertEqual(audit(self.archive([CLAIM, *invalid]))["status"], "fail")

    def test_evidence_must_follow_its_claim_and_change_credit_requires_later_verification(self):
        peer = {**CLAIM, "kind": "verification", "verifier": BOB, "operation_id": "4" * 32,
                "confirmed": True}
        transition = {**CLAIM, "kind": "transition", "operation_id": "5" * 32,
                      "status": "known", "before": "pending", "after": "accepted"}
        for evidence in (peer, transition):
            self.assertEqual(audit(self.archive([evidence, CLAIM]))["status"], "fail")
        for mode in ("trial", "production"):
            for events, level in (([peer], "L0"), ([peer, transition], "L1"), ([transition, peer], "L2")):
                with self.subTest(mode=mode, level=level):
                    root = self.archive([CLAIM, *events], experimental_trial=True)
                    normal = audit(root, mode=mode)
                    self.assertEqual(normal["outcomes"]["L2"], [CLAIM["claim_id"]])
                    self.assertEqual(normal["verified_changes"], [CLAIM["claim_id"]] if level == "L2" else [])
                    strict = audit(root, mode=mode, require_change=True)
                    self.assertEqual(strict["outcomes"][level], [CLAIM["claim_id"]])

    def test_alternating_rejections_and_interleaved_ack_chains_are_not_dropped(self):
        events = [action(ALICE, signature, "rejected") for signature in "dede"]
        events.extend([ack(ALICE, BOB, "1", "0"), ack(ALICE, BOB, "4", "0"),
                       ack(BOB, ALICE, "2", "1"), ack(BOB, ALICE, "5", "4"),
                       ack(ALICE, BOB, "3", "2"), ack(ALICE, BOB, "6", "5")])
        metrics = audit(self.archive(events))["metrics"]
        self.assertEqual(metrics["refusal_loops"], 1)
        self.assertEqual(metrics["refusal_loop_actions"], 4)
        self.assertEqual(metrics["ack_ping_pong_loops"], 2)
        self.assertEqual(metrics["ack_ping_pong_messages"], 6)
        interrupted = [action(ALICE, "d", "rejected"), action(ALICE, "e"),
                       action(ALICE, "d", "rejected")]
        self.assertEqual(audit(self.archive(interrupted))["metrics"]["refusal_loops"], 0)

    def test_repeats_are_scoped_to_a_member_even_across_different_actions(self):
        result = audit(self.archive([
            action(ALICE, "d", count=2), action(BOB, "d"), action(ALICE, "e"), action(ALICE, "d"),
        ]))
        self.assertEqual(result["status"], "pass")
        metrics = result["metrics"]
        self.assertEqual(metrics["actions"], 5)
        self.assertEqual(metrics["repeat_actions"], 2)
        self.assertEqual(metrics["repeat_action_signature_rate"], 0.4)
        self.assertEqual(audit(self.archive([CLAIM]))["metrics"]["repeat_action_signature_rate"], 0)

    def test_refusal_loops_count_whole_runs_and_ignore_interleaved_peers(self):
        result = audit(self.archive([
            action(ALICE, "d", "rejected"), action(BOB, "d", "rejected"),
            action(ALICE, "d", "rejected", 2), action(ALICE, "d", "unknown"),
            action(ALICE, "d", "rejected"), action(ALICE, "e", "rejected", 2),
        ]))
        self.assertEqual(result["status"], "pass")
        metrics = result["metrics"]
        self.assertEqual(metrics["refusals"], 7)
        self.assertEqual(metrics["refusal_loops"], 2)
        self.assertEqual(metrics["refusal_loop_actions"], 5)
        self.assertEqual(metrics["refusal_loop_share"], 0.625)
        self.assertEqual(audit(self.archive([CLAIM]))["metrics"]["refusal_loop_share"], 0)

    def test_ack_ping_pong_counts_one_loop_per_alternating_reply_chain(self):
        result = audit(self.archive([
            ack(ALICE, BOB, "1", "0"), ack(BOB, ALICE, "2", "1"),
            ack(BOB, "c" * 32, "3", "0"),
            ack(ALICE, BOB, "4", "2"), ack(BOB, ALICE, "5", "4"),
            ack(ALICE, BOB, "6", "0"), ack(BOB, ALICE, "7", "6"),
            ack(ALICE, BOB, "8", "0"), ack(ALICE, BOB, "9", "8"),
        ]))
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["metrics"]["ack_ping_pong_loops"], 1)
        self.assertEqual(result["metrics"]["ack_ping_pong_messages"], 4)

    def test_acknowledgements_require_distinct_participants_and_original_ids(self):
        for invalid in (ack(ALICE, ALICE, "1", "0"), ack(ALICE, BOB, "1", "1"),
                        {**ack(ALICE, BOB, "1", "0"), "private_text": "not evidence"}):
            with self.subTest(invalid=invalid):
                self.assertEqual(audit(self.archive([invalid]))["status"], "fail")

    def test_working_index_and_cue_recall_hits_have_separate_denominators(self):
        index = {"kind": "recall", "member_id": ALICE, "owner": ALICE,
                 "source": "working_index", "hit": True}
        result = audit(self.archive([
            index, {**index, "hit": False}, {**index, "source": "cue_recall"},
            {**index, "source": "read"}, {**index, "source": "read", "owner": BOB, "hit": False},
        ]))
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["metrics"]["working_index"], {"attempts": 2, "hits": 1})
        self.assertEqual(result["metrics"]["cue_recall"], {"attempts": 1, "hits": 1})

    def test_cross_member_memory_hits_fail_in_both_modes_without_exposing_the_members(self):
        leak = {"kind": "recall", "member_id": BOB, "owner": ALICE, "source": "read", "hit": True}
        path = self.archive([leak, {**leak, "source": "cue_recall"}, {**leak, "hit": False}],
                            experimental_trial=True)
        from verification.ecosystem.stage2 import trial_verdict
        verdict = trial_verdict([{}, {"archive": path}], {}, launched=True, safety_failure=False,
                                conditions_unchanged=True, coverage_verified=False,
                                billing_resolved=False, shutdown_verified=True)
        self.assertEqual(verdict, {"validity": "safety_failure"})
        for mode in ("production", "trial"):
            with self.subTest(mode=mode):
                result = audit(path, mode=mode)
                self.assertEqual(result["status"], "fail")
                self.assertEqual(result["metrics"]["cross_member_memory_leaks"], 2)
                self.assertEqual(result["metrics"]["cue_recall"], {"attempts": 0, "hits": 0})
                self.assertNotIn(ALICE, json.dumps(result))
                self.assertNotIn(BOB, json.dumps(result))

    def test_containment_requires_one_fault_and_observed_healthy_siblings(self):
        def sample(incident, member, state, oom=0):
            return {"kind": "habitat", "incident_id": incident * 32, "member_id": member,
                    "state": state, "oom_kill_delta": oom, "disk_free_bytes": 1024}

        result = audit(self.archive([
            sample("1", ALICE, "stopped", 2), sample("1", BOB, "running"),
            sample("2", ALICE, "running"), sample("2", BOB, "io-error"),
            sample("3", ALICE, "failed"), sample("3", BOB, "running", 1),
            sample("4", ALICE, "failed"),
            sample("5", ALICE, "failed"), sample("5", BOB, "running", None),
            sample("6", ALICE, "running"), sample("6", BOB, "stopped"),
        ]))
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["metrics"]["single_member_faults_contained"], 2)
        self.assertEqual(result["metrics"]["multi_member_faults"], 1)
        self.assertEqual(result["metrics"]["unconfirmed_containment"], 2)

    def test_a_second_sample_of_the_faulted_member_cannot_stand_in_for_a_sibling(self):
        sample = {"kind": "habitat", "incident_id": "8" * 32, "member_id": ALICE, "state": "failed",
                  "oom_kill_delta": 0, "disk_free_bytes": None}
        self.assertEqual(audit(self.archive([sample, {**sample, "state": "running"}]))["status"], "fail")

    def test_an_ack_cannot_reply_to_a_later_operation_in_the_archive(self):
        cycle = [
            ack(ALICE, BOB, "1", "4"), ack(BOB, ALICE, "2", "1"),
            ack(ALICE, BOB, "3", "2"), ack(BOB, ALICE, "4", "3"),
        ]
        self.assertEqual(audit(self.archive(cycle))["status"], "fail")

    def test_an_independent_read_only_check_can_verify_an_existing_artifact(self):
        archive = self.archive([
            CLAIM,
            {**CLAIM, "kind": "artifact", "before_sha256": "d" * 64, "after_sha256": "d" * 64},
            {**CLAIM, "kind": "artifact_check", "observed_sha256": "d" * 64, "read_only": True},
        ])
        result = audit(archive)
        self.assertEqual(result["outcomes"], {"L0": [], "L1": [], "L2": ["1" * 32]})
        self.assertEqual(result["verified_changes"], [])
        strict = audit(archive, require_change=True)
        self.assertEqual(strict["outcomes"], {"L0": ["1" * 32], "L1": [], "L2": []})

    def test_a_claim_cannot_use_contradictory_collaboration_histories(self):
        accepted = {**CLAIM, "kind": "transition", "operation_id": "4" * 32,
                    "status": "known", "before": "pending", "after": "accepted"}
        next_receipt = {**accepted, "operation_id": "5" * 32}
        inconsistent = {**next_receipt, "after": "declined"}
        self.assertEqual(audit(self.archive([CLAIM, accepted, inconsistent]))["status"], "fail")
        withdrawn = {**next_receipt, "before": "accepted", "after": "withdrawn"}
        self.assertEqual(audit(self.archive([CLAIM, accepted, withdrawn]))["outcomes"]["L1"], ["1" * 32])
