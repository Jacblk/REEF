"""Exercise the trusted local operator entry point in independent processes."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[2]


class MemberCliTests(unittest.TestCase):
    def test_local_operator_can_create_and_query_across_processes(self):
        with tempfile.TemporaryDirectory(prefix="reef-member-cli-") as folder:
            root = Path(folder) / "members"
            request = Path(folder) / "request.json"
            request.write_text(json.dumps({"name": "Fern", "initial_note": "Private CLI seed",
                "storage_bytes": 1048576, "retention_seconds": 3600}), encoding="utf-8")

            def call(*arguments):
                process = subprocess.run([sys.executable, "-B", "-m", "prototypes.members",
                    "--root", str(root), *arguments], cwd=ROOT, capture_output=True, text=True,
                    timeout=15, creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
                self.assertEqual(process.returncode, 0, process.stderr + process.stdout)
                return json.loads(process.stdout)

            call("init")
            operation_id = uuid4().hex
            created = call("create", "--operation-id", operation_id, "--request", str(request))
            recovered = call("lookup", "--operation-id", operation_id)
            self.assertEqual(created["result"], recovered["result"])
            member_id = created["result"]["member"]["member_id"]
            self.assertEqual(call("read", "--member-id", member_id)["result"]["member"]["name"], "Fern")
            self.assertNotIn("Private CLI seed", json.dumps(created))
            activation = uuid4().hex
            call("activate", "--operation-id", activation, "--member-id", member_id)
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                observed = call("lookup", "--operation-id", activation)
                if observed["result"]["member"]["activity_state"] == "completed":
                    break
                time.sleep(.03)
            self.assertEqual(observed["result"]["member"]["activity_state"], "completed")
            self.assertEqual(call("activate", "--operation-id", activation, "--member-id", member_id)
                             ["result"], observed["result"])


if __name__ == "__main__":
    unittest.main()
