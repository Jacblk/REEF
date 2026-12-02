"""Reject omitted or altered historical captures independently of the publisher."""

from pathlib import Path
import tempfile
import unittest

from tests.experiments.legacy.g4_cognition.test_revision_store import create_entry, UID
import experiments.legacy.g4_cognition.revision_history_evidence as history


def capture_entry(role):
    result = {"head.json": (role / "head.json").read_bytes(),
              "return-base-head.json": (role / "return" / "base-head.json").read_bytes(),
              "rule-offer.json": (role / "return" / "rule-offer.json").read_bytes(),
              "inbox.json": history.canonical({"format": "reef-private-inbox-binding-v1",
                  "socket": "/synthetic/inbox.sock", "database": "/synthetic/inbox.sqlite",
                  "sender_uid": 65533, "recipient_uid": UID}),
              "index-edition.json": next((role / "editions").iterdir()).read_bytes(),
              "private-checkpoint.sqlite": (role / "private" / "checkpoint.sqlite").read_bytes()}
    for kind in ("return", "followup"):
        for path in (role / kind / "editions").iterdir():
            result[kind + "-" + path.name] = path.read_bytes()
    return result


class HistoricalEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="revision-history-")
        self.addCleanup(self.temp.cleanup)
        role = Path(self.temp.name) / "B"
        create_entry(role)
        self.capture = capture_entry(role)

    def test_original_hash_chain_reaches_completed_fern_and_reading(self):
        result = history.decode_history(self.capture)
        self.assertEqual(result["fern"]["operation"], "66" * 16)
        self.assertEqual(result["fern"]["result"]["leaf_b"], 13)
        self.assertEqual(result["index"]["entries"][1], {"page": 2, "title": "Two"})
        self.assertEqual(result["note"]["quote"], "Second.")

    def test_each_missing_original_capture_fails_closed(self):
        for name in self.capture:
            with self.subTest(name=name), self.assertRaises(history.InvalidEvidence):
                history.decode_history({key: raw for key, raw in self.capture.items() if key != name})

    def test_changed_checkpoint_or_parent_chain_is_rejected(self):
        for name in ("private-checkpoint.sqlite", "index-edition.json", "return-base-head.json"):
            with self.subTest(name=name), self.assertRaises(history.InvalidEvidence):
                history.decode_history({**self.capture, name: self.capture[name] + b" "})

    def test_extra_edition_cannot_hide_in_a_complete_capture(self):
        with self.assertRaises(history.InvalidEvidence):
            history.decode_history({**self.capture, "followup-" + "fe" * 32 + ".json": b"{}\n"})


if __name__ == "__main__":
    unittest.main()
