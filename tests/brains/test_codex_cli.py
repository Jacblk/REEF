"""Run the Reef Codex operator interface in independent local processes."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[2]
FIXTURE = Path(__file__).with_name("_codex_cli_fixture.py")


class CodexCliTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="reef-codex-cli-")
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.profile = self.folder / "codex"
        self.members = self.folder / "members"
        self.audit = self.folder / "wire.jsonl"
        self.call("init", "--codex-executable", sys.executable)
        self.configure()

    def process(self, module, root, *arguments):
        return subprocess.run([sys.executable, "-B", "-m", module, "--root", str(root), *arguments],
            cwd=ROOT, text=True, capture_output=True, timeout=20,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)

    def call(self, *arguments, code=0):
        process = self.process("reef.brains", self.profile, *arguments)
        self.assertEqual(process.returncode, code, process.stdout + process.stderr)
        self.last_stdout = process.stdout
        return json.loads(process.stdout.splitlines()[-1])

    def configure(self, mode="normal", **changes):
        path = self.profile / "operator.json"
        profile = json.loads(path.read_text())
        profile["command"] = [sys.executable, "-B", str(FIXTURE), "--audit", str(self.audit), "--mode", mode]
        profile["timeout_seconds"] = 2
        profile["turn_timeout_seconds"] = 3
        profile.update(changes)
        path.write_text(json.dumps(profile), encoding="utf-8")

    def wire(self):
        return [] if not self.audit.exists() else [json.loads(line) for line in self.audit.read_text().splitlines()]

    def create_member(self):
        initialized = self.process("reef.members", self.members, "init")
        self.assertEqual(initialized.returncode, 0, initialized.stdout + initialized.stderr)
        request = self.folder / "member.json"
        request.write_text(json.dumps({"name": "Fixture", "initial_note": "Private seed",
            "storage_bytes": 1048576, "retention_seconds": 3600}), encoding="utf-8")
        created = self.process("reef.members", self.members, "create", "--operation-id", uuid4().hex,
                               "--request", str(request))
        self.assertEqual(created.returncode, 0, created.stdout + created.stderr)
        member_id = json.loads(created.stdout)["result"]["member"]["member_id"]
        self.call("allow-member", "--members-root", str(self.members), "--member-id", member_id)
        return member_id

    def execute(self, commands, code=0):
        request = self.folder / "commands.json"
        request.write_text(json.dumps(commands), encoding="utf-8")
        return self.call("execute", "--members-root", str(self.members), "--request", str(request),
                         "--wait-seconds", "5", code=code)

    def commands(self, member_id):
        return [
            {"version": 1, "action": "bind", "arguments": {"member_id": member_id,
                "connection_id": "codex", "revision": 1, "expected_generation": 0}, "operation_id": uuid4().hex},
            {"version": 1, "action": "open", "arguments": {"member_id": member_id, "generation": 1},
                "operation_id": uuid4().hex},
            {"version": 1, "action": "submit", "arguments": {"member_id": member_id, "generation": 1,
                "prompt": "Say hello."}, "operation_id": uuid4().hex},
        ]

    def test_init_never_overwrites_and_binds_the_current_operator(self):
        initial = (self.profile / "operator.json").read_bytes()
        self.call("init", "--codex-executable", sys.executable, code=2)
        self.assertEqual((self.profile / "operator.json").read_bytes(), initial)
        self.configure(principal="another-operator")
        self.call("status", code=2)
        self.assertEqual(self.wire(), [])

    def test_status_uses_isolated_runtime_account_without_inference_or_identity_disclosure(self):
        self.configure("signed-out")
        self.assertEqual(self.call("status")["result"], {"authenticated": False, "auth_type": None})
        self.configure()
        self.assertEqual(self.call("status")["result"], {"authenticated": True, "auth_type": "chatgpt"})
        self.assertNotIn("private-account", self.last_stdout)
        self.assertEqual({item["method"] for item in self.wire()}, {"initialize", "initialized", "account/read"})

    def test_login_prints_authorization_url_then_verifies_managed_account(self):
        self.configure("signed-out")
        result = self.call("login", "--wait-seconds", "2")
        self.assertTrue(result["result"]["authenticated"])
        self.assertIn("https://auth.openai.com/authorize?state=fixture", self.last_stdout)
        self.assertNotIn("private-account", self.last_stdout)
        self.assertNotIn("turn/start", [item["method"] for item in self.wire()])

    def test_login_timeout_explicitly_cancels_original_attempt(self):
        self.configure("login-timeout")
        result = self.call("login", "--wait-seconds", ".1", code=2)
        self.assertEqual(result["reason"], "login_not_completed")
        cancel = next(item for item in self.wire() if item["method"] == "account/login/cancel")
        self.assertEqual(cancel["params"], {"loginId": "fixture-login"})

    def test_invalid_login_timeout_is_rejected_before_starting_runtime(self):
        process = self.process("reef.brains", self.profile, "login", "--wait-seconds", "901")
        self.assertEqual(process.returncode, 2)
        self.assertEqual(self.wire(), [])

    def test_real_member_batch_runs_and_fresh_lookup_does_not_start_codex(self):
        member_id = self.create_member()
        commands = self.commands(member_id)
        commands.append({"version": 1, "action": "events", "arguments": {"member_id": member_id,
            "generation": 1, "cursor": 0, "limit": 32}})
        result = self.execute(commands)
        operations = result["result"]["operations"]
        self.assertEqual(len(operations), 4, result)
        self.assertEqual(operations[2]["result"]["operation_state"], "completed")
        self.assertEqual("".join(event.get("text", "") for event in operations[3]["result"]["events"]),
                         "Reef fixture connected.")
        before = self.wire()
        looked_up = self.call("lookup", "--members-root", str(self.members),
                             "--operation-id", commands[2]["operation_id"])
        self.assertEqual(looked_up["result"]["operation_state"], "completed")
        self.assertEqual(self.wire(), before)
        self.assertEqual([item["method"] for item in before].count("turn/start"), 1)

    def test_disabled_operator_and_revoked_member_read_authority_block_dispatch(self):
        member_id = self.create_member()
        self.configure(enabled=False)
        self.execute(self.commands(member_id), code=2)
        self.assertEqual(self.wire(), [])
        self.configure(enabled=True)
        path = self.members / "authority.json"
        authority = json.loads(path.read_text())
        authority["enabled"] = False
        path.write_text(json.dumps(authority), encoding="utf-8")
        self.execute(self.commands(member_id), code=2)
        self.assertEqual(self.wire(), [])

    def test_unknown_turn_stops_batch_without_submitting_a_replacement(self):
        member_id = self.create_member()
        self.configure("lost-turn")
        commands = self.commands(member_id)
        commands.append({**commands[-1], "operation_id": uuid4().hex})
        result = self.execute(commands)
        operations = result["result"]["operations"]
        self.assertEqual(len(operations), 3)
        self.assertEqual(operations[-1]["result"]["operation_state"], "unknown")
        self.assertEqual([item["method"] for item in self.wire()].count("turn/start"), 1)

    def test_cli_wait_deadline_reports_post_shutdown_unknown_not_running(self):
        member_id = self.create_member()
        self.configure("hanging-turn")
        commands = self.commands(member_id)
        request = self.folder / "deadline.json"
        request.write_text(json.dumps(commands), encoding="utf-8")
        result = self.call("execute", "--members-root", str(self.members), "--request", str(request),
                           "--wait-seconds", ".3")
        operations = result["result"]["operations"]
        self.assertEqual(len(operations), 3, result)
        self.assertEqual(operations[-1]["result"]["operation_state"], "unknown")
        before = self.wire()
        lookup = self.call("lookup", "--members-root", str(self.members),
                           "--operation-id", commands[-1]["operation_id"])
        self.assertEqual(lookup["result"]["operation_state"], "unknown")
        self.assertEqual(self.wire(), before)


if __name__ == "__main__":
    unittest.main()
