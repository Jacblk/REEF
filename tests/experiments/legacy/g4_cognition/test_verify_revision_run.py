"""Independent raw-evidence checks for the bounded revision, without a VM."""

import copy
import io
import json
import unittest
import zipfile

import experiments.legacy.g4_cognition.verify_revision_run as verify


def raw(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


def evidence(revise=True):
    adoption = {"operation": "11" * 16, "generation": 5, "choice": "adopt",
                "rule_version": "bounded-rest-deferral-v1", "rule_sha256": "ab" * 32,
                "contact": "22" * 16, "provenance": "offline authored fixture",
                "guest_boot": "00000000-0000-4000-8000-000000000001"}
    deferred = {"operation": "33" * 16, "generation": 6, "decision": "defer",
                "invitation": "44" * 16, "terms_sha256": "cd" * 32,
                "rule_version": adoption["rule_version"], "rule_sha256": adoption["rule_sha256"],
                "reason": "Historical deferral remains unchanged.", "guest_boot": adoption["guest_boot"]}
    def edition(parent, head, receipt):
        return raw({"format": "reef-private-return-v1", "previous_generation": parent,
                    "previous_head_sha256": head, "receipt": receipt})
    fifth = edition(4, "aa" * 32, adoption)
    sixth = edition(5, verify.digest(fifth), deferred)
    head = {"format": "reef-private-head-v1", "principal": "B", "uid": 981,
            "generation": 6, "sha256": verify.digest(sixth)}
    before = {"head.json": raw(head), "return-" + verify.digest(fifth) + ".json": fifth,
              "return-" + verify.digest(sixth) + ".json": sixth,
              "private-checkpoint.sqlite": b"opaque retained history",
              "index-edition.json": b"opaque completed activity"}
    members = {prefix + "/" + name: data for prefix in ("before", "after-admission", "after")
               for name, data in before.items()}
    members["publications.jsonl"] = b""
    members["private-workers.jsonl"] = b""
    if revise:
        text = ("REEF G4 local fixture rule R2: optional review and continued rest.\n"
                "1. A reading that already has a completed note remains complete; do not reopen it.\n"
                "2. Reading an invitation alone creates no commitment.\n"
                "3. An ordinary invitation may remain deferred while B chooses rest.\n"
                "4. A later review is optional and requires an authorized opportunity.")
        request = {"op": "submit-revision", "operation": "55" * 16, "expected_generation": 6,
                   "expected_head_sha256": head["sha256"], "parent_rule_version": adoption["rule_version"],
                   "parent_rule_sha256": adoption["rule_sha256"], "rule_version": "bounded-rest-deferral-v2",
                   "rule_sha256": verify.digest(text.encode("ascii")), "rule_text": text,
                   "reason": "Choose an optional later review.", "guest_boot": adoption["guest_boot"]}
        receipt = {k: v for k, v in request.items() if k != "op"}
        receipt.update(generation=7, choice="revise", contact=adoption["contact"],
                       adoption_operation=adoption["operation"], provenance=adoption["provenance"])
        seventh = edition(6, head["sha256"], receipt)
        new_head = raw({**head, "generation": 7, "sha256": verify.digest(seventh)})
        members["after/head.json"] = new_head
        members["after/return-" + verify.digest(seventh) + ".json"] = seventh
        pub = {"scope": "boot-2", "request": request, "receipt": receipt,
               "before_head_sha256": verify.digest(raw(head)), "after_head_sha256": verify.digest(new_head)}
        members["publications.jsonl"] = raw(pub) + raw({**pub, "before_head_sha256": pub["after_head_sha256"]})
        members["private-workers.jsonl"] = raw({"scope": "boot-2", "request": {"op": "query", "operation": request["operation"]},
                                               "reply": {"status": "ready", "receipt": receipt}, "returncode": 0})
    return members


class RevisionEvidenceTests(unittest.TestCase):
    def test_storage_only_archive_is_partial_and_never_a_live_pass(self):
        members = evidence()
        members["evidence-manifest.json"] = raw({"format": "reef-private-rule-revision-evidence-v1", "files": {
            name: {"bytes": len(data), "sha256": verify.digest(data)} for name, data in members.items()}})
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as package:
            for name, data in members.items():
                package.writestr(name, data)
        data = stream.getvalue()
        result = verify.verify_archive(data, verify.digest(data))
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["live_acceptance"], "unknown")
        self.assertEqual(result["storage_logic"]["private_publications"], 1)
        with self.assertRaisesRegex(verify.InvalidEvidence, "SHA-256"):
            verify.verify_archive(data, "0" * 64)

    def test_raw_edition_and_original_operation_prove_one_revision(self):
        result = verify.verify_state(evidence())
        self.assertEqual(result["generation_sequence"], [6, 6, 7])
        self.assertEqual(result["private_publications"], 1)
        self.assertEqual(result["save_requests"], 2)

    def test_keep_has_no_publication(self):
        result = verify.verify_state(evidence(False))
        self.assertEqual(result["generation_sequence"], [6, 6, 6])
        self.assertEqual(result["private_publications"], 0)

    def test_changed_history_is_rejected(self):
        data = evidence()
        data["after/private-checkpoint.sqlite"] += b"changed"
        with self.assertRaisesRegex(verify.InvalidEvidence, "Historical"):
            verify.verify_state(data)

    def test_admission_write_is_rejected(self):
        data = evidence()
        data["after-admission/head.json"] = data["after/head.json"]
        with self.assertRaisesRegex(verify.InvalidEvidence, "Admission"):
            verify.verify_state(data)

    def test_conflicting_replay_or_missing_query_is_rejected(self):
        for mutate in ("retry", "query"):
            with self.subTest(mutate=mutate):
                data = evidence()
                if mutate == "retry":
                    rows = [json.loads(line) for line in data["publications.jsonl"].splitlines()]
                    rows[1]["request"]["reason"] = "Rewritten reason."
                    data["publications.jsonl"] = b"".join(map(raw, rows))
                else:
                    data["private-workers.jsonl"] = b""
                with self.assertRaises(verify.InvalidEvidence):
                    verify.verify_state(data)

    def test_head_file_hash_is_not_an_edition_digest(self):
        data = evidence()
        head = json.loads(data["after/head.json"])
        head["sha256"] = verify.digest(data["after/head.json"])
        data["after/head.json"] = raw(head)
        with self.assertRaises(verify.InvalidEvidence):
            verify.verify_state(data)


if __name__ == "__main__":
    unittest.main()
