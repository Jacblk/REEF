"""Offline negative controls for archive integrity and receipt attribution."""

import io
import json
import tarfile
import unittest
import zipfile

import experiments.legacy.g4_cognition.verify_return_archive as verifier


def encode(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


def manifest(members):
    return {name: {"bytes": len(raw), "sha256": verifier.digest(raw)} for name, raw in members.items()}


def zip_bytes(members):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        for name, raw in members.items():
            archive.writestr(name, raw)
    return stream.getvalue()


def source_archive(nested=None, recorded=None):
    nested = nested if nested is not None else {"prototype.py": b"# Frozen evidence only.\n"}
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w:gz") as archive:
        for name, raw in nested.items():
            member = tarfile.TarInfo(name)
            member.size = len(raw)
            archive.addfile(member, io.BytesIO(raw))
    members = {"operator/source.tar.gz": stream.getvalue()}
    doc = {"format": "reef-g4-return-continuation-v2", "members": manifest(members),
           "nested_members": {"operator/source.tar.gz": recorded if recorded is not None else manifest(nested)}}
    return zip_bytes({**members, "archive-manifest.json": encode(doc)})


class ArchiveIntegrityTests(unittest.TestCase):
    def test_source_integrity_does_not_imply_trial_acceptance(self):
        raw = source_archive()
        result = verifier.verify_archive(raw, verifier.digest(raw))
        self.assertEqual(result["integrity"], "pass")
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["nested_records_verified"], 1)
        self.assertEqual(result["runs"], [])

    def test_expected_digest_is_an_external_anchor(self):
        raw = source_archive()
        with self.assertRaisesRegex(verifier.InvalidEvidence, "Outer archive SHA"):
            verifier.verify_archive(raw, "0" * 64)

    def test_nested_tampering_is_rejected_even_with_rehashed_container(self):
        original = {"prototype.py": b"original"}
        raw = source_archive({"prototype.py": b"modified"}, manifest(original))
        with self.assertRaisesRegex(verifier.InvalidEvidence, "digest or size differs"):
            verifier.verify_archive(raw, verifier.digest(raw))

    def test_missing_nested_member_is_rejected(self):
        raw = source_archive({}, manifest({"prototype.py": b"original"}))
        with self.assertRaisesRegex(verifier.InvalidEvidence, "inventory differs"):
            verifier.verify_archive(raw, verifier.digest(raw))

    def test_unlisted_outer_member_is_rejected(self):
        raw = source_archive()
        members = verifier.unpack(raw, "zip")
        members["operator/unlisted.json"] = b"{}"
        changed = zip_bytes(members)
        with self.assertRaisesRegex(verifier.InvalidEvidence, "inventory differs"):
            verifier.verify_archive(changed, verifier.digest(changed))

    def test_duplicate_zip_names_are_rejected(self):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as archive:
            archive.writestr("same", b"one")
            with self.assertWarns(UserWarning):
                archive.writestr("same", b"two")
        with self.assertRaisesRegex(verifier.InvalidEvidence, "Duplicate"):
            verifier.unpack(stream.getvalue(), "zip")

    def test_archive_paths_cannot_escape(self):
        for name in ("../secret", "/secret", "C:/secret", "dir\\secret", "a//b"):
            with self.subTest(name=name), self.assertRaises(verifier.InvalidEvidence):
                verifier.safe_name(name)
        with self.assertRaises(verifier.InvalidEvidence):
            verifier.unpack(zip_bytes({"../secret": b"x"}), "zip")


class ReceiptEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.receipt = {"generation": 6, "operation": "a" * 32, "reason": "synthetic reason"}
        self.edition = {"format": "reef-private-return-v1", "previous_generation": 5,
                        "previous_head_sha256": "b" * 64, "receipt": self.receipt}
        self.raw = encode(self.edition)
        self.edition_sha = verifier.digest(self.raw)
        self.head = {"generation": 6, "principal": "B", "uid": 981, "sha256": self.edition_sha}
        self.head_sha = verifier.digest(encode(self.head))
        self.request = {"op": "submit-defer", "operation": "a" * 32, "expected_generation": 5,
                        "expected_head_sha256": "b" * 64}
        self.row = {"scope": "boot-2", "request": self.request, "receipt": self.receipt,
                    "before_head_sha256": "c" * 64, "after_head_sha256": self.head_sha}
        self.members = {"after/head.json": encode(self.head),
                        "after/return-" + self.edition_sha + ".json": self.raw,
                        "publications.jsonl": encode(self.row),
                        "boot-3/exchange.jsonl": encode({"event": "state", "generation": 6,
                                                         "head_sha256": self.edition_sha})}

    def test_head_file_and_edition_digests_remain_distinct(self):
        captured = verifier.captured_heads(self.members)[0]
        publication = verifier.publications(self.members)[0]
        self.assertNotEqual(captured["head_file_sha256"], captured["edition_sha256"])
        self.assertEqual(captured["head_file_sha256"], self.head_sha)
        self.assertEqual(publication["head_file_sha256_from_publication"], self.head_sha)
        self.assertEqual(publication["edition_sha256_derived_from_receipt"], self.edition_sha)
        self.assertTrue(publication["edition_captured"])

    def test_head_digest_misattributed_as_edition_fails(self):
        self.members["after/head.json"] = encode({**self.head, "sha256": self.head_sha})
        with self.assertRaisesRegex(verifier.InvalidEvidence, "captured edition"):
            verifier.captured_heads(self.members)

    def test_missing_edition_is_not_replaced_by_a_summary(self):
        del self.members["after/return-" + self.edition_sha + ".json"]
        self.members["verification.json"] = encode({"verdict": "pass", "sha256": self.edition_sha})
        with self.assertRaisesRegex(verifier.InvalidEvidence, "captured edition"):
            verifier.captured_heads(self.members)
        self.assertFalse(verifier.publications(self.members)[0]["edition_captured"])

    def test_original_receipt_and_identical_retry_are_verified(self):
        replay = {**self.row, "before_head_sha256": self.head_sha}
        self.members["publications.jsonl"] += encode(replay)
        self.members["private-workers.jsonl"] = encode({"request": {"op": "query", "operation": "a" * 32},
                                                       "reply": {"status": "ready", "receipt": self.receipt},
                                                       "returncode": 0})
        result = verifier.publications(self.members)[0]
        self.assertTrue(result["identical_retry_verified"])
        self.assertEqual(result["original_operation_queries_verified"], 1)

    def test_same_operation_different_reason_fails(self):
        changed = {**self.row, "receipt": {**self.receipt, "reason": "changed"},
                   "before_head_sha256": self.head_sha}
        self.members["publications.jsonl"] += encode(changed)
        with self.assertRaisesRegex(verifier.InvalidEvidence, "conflicting"):
            verifier.publications(self.members)

    def test_querying_original_operation_cannot_return_another_receipt(self):
        self.members["private-workers.jsonl"] = encode({"request": {"op": "query", "operation": "a" * 32},
                                                       "reply": {"status": "ready", "receipt": {}}, "returncode": 0})
        with self.assertRaisesRegex(verifier.InvalidEvidence, "different receipt"):
            verifier.publications(self.members)

    def test_publication_chain_reconstructs_head_file_bytes(self):
        previous = encode({**self.head, "generation": 5, "sha256": "b" * 64})
        self.members["before/head.json"] = previous
        row = {**self.row, "before_head_sha256": verifier.digest(previous)}
        self.members["publications.jsonl"] = encode(row)
        verifier.publication_chain(self.members)
        self.members["publications.jsonl"] = encode({**row, "after_head_sha256": self.edition_sha})
        with self.assertRaisesRegex(verifier.InvalidEvidence, "misattributed"):
            verifier.publication_chain(self.members)


if __name__ == "__main__":
    unittest.main()
