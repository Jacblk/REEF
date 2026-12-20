"""Build a fresh, sealed fixture without using the auditor's implementation."""

import json
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path

ALICE, BOB = "a" * 32, "b" * 32
CLAIM = {"kind": "claim", "claim_id": "1" * 32, "owner": ALICE}


def write_archive(root, events, **metadata):
    raw = events if isinstance(events, bytes) else json.dumps(events).encode()
    manifest = {"format": "reef-ecosystem-proof-v1", "events_sha256": sha256(raw).hexdigest(),
                **metadata}
    for name, data in (("events.json", raw), ("manifest.json", json.dumps(manifest).encode())):
        path = root / name
        path.touch(mode=0o600)
        path.write_bytes(data)
    return root


class ArchiveFixture(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory(prefix="reef-ecosystem-"))
        self.root = Path(folder) / "archive"
        self.root.mkdir(mode=0o700)

    def archive(self, events, **metadata):
        return write_archive(self.root, events, **metadata)
