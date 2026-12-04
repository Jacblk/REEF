"""The public core CLI accepts keys only through explicit protected input paths."""

from contextlib import redirect_stderr, redirect_stdout
import getpass
import io
import json
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.capabilities import Context
from reef.core import CoreApiKeyAccess
from reef.members import MemberRegistry


class Terminal(io.StringIO):
    def isatty(self):
        return True


class OperatorInputTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="reef-operator-input-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        MemberRegistry.provision(self.root / "members")
        members = MemberRegistry(self.root / "members", authorize=lambda *args: True)
        context = Context("core", "members:" + members.config["registry_id"], str(uuid4()))
        self.credentials = self.root / "credentials" / "deepseek-flash"
        self.access = CoreApiKeyAccess(self.credentials, members=members, context=context,
                                       models=("deepseek-flash",))
        self.secret = "synthetic-cli-private-api-key"
        owner = self

        class OperatorCore:
            def __init__(self, root):
                owner.assertEqual(root, owner.root)

            def connection(self, connection_id):
                owner.assertEqual(connection_id, "deepseek-flash")
                return {"connection_id": connection_id, "provider": "DeepSeek",
                    "auth_method": "api_credentials", "model": "deepseek-flash",
                    "reasoning_effort": "max"}

            def model_access(self, connection_id):
                owner.assertEqual(connection_id, "deepseek-flash")
                return owner.access

        self.core_factory = OperatorCore

    def invoke(self, input_stream, *, stdin=False, hidden_input=None):
        arguments = ["reef.core", "--root", str(self.root), "set-api-key"]
        if stdin:
            arguments.append("--stdin")
        output, errors = io.StringIO(), io.StringIO()
        with (patch("reef.core._impl.runtime.Core", self.core_factory),
              patch("sys.argv", arguments), patch("sys.stdin", input_stream),
              patch("getpass.getpass", side_effect=hidden_input) as prompt,
              patch.object(self.access, "set_key", wraps=self.access.set_key) as save,
              redirect_stdout(output), redirect_stderr(errors)):
            with self.assertRaises(SystemExit) as stopped:
                runpy.run_module("reef.core", run_name="__main__")
        rendered = output.getvalue() + errors.getvalue()
        self.assertNotIn(self.secret, rendered)
        return stopped.exception.code, json.loads(output.getvalue()), prompt, save

    def test_echo_warning_aborts_before_fallback_read_or_key_save(self):
        stream = Terminal(self.secret + "\n")
        code, result, prompt, save = self.invoke(stream, hidden_input=getpass.fallback_getpass)
        self.assertEqual(code, 2)
        self.assertEqual(result, {"status": "rejected", "reason": "core_configuration_or_access_unavailable"})
        prompt.assert_called_once()
        save.assert_not_called()
        self.assertEqual(stream.tell(), 0)
        self.assertEqual(self.access.status(), {"state": "auth_required"})
        self.assertFalse(self.credentials.exists())

    def test_normal_hidden_input_persists_key_without_echoing_it(self):
        code, result, prompt, save = self.invoke(Terminal(), hidden_input=lambda _: self.secret)
        self.assertEqual(code, 0)
        self.assertEqual(result["status"], "known")
        self.assertEqual(result["result"]["state"], "ready")
        prompt.assert_called_once()
        save.assert_called_once_with(self.secret)
        self.assertEqual(self.access.status(), {"state": "ready"})

    def test_explicit_stdin_accepts_a_piped_key_and_line_ending_without_prompt(self):
        code, result, prompt, save = self.invoke(io.StringIO(self.secret + "\r\n"), stdin=True)
        self.assertEqual(code, 0)
        self.assertEqual(result["result"]["state"], "ready")
        prompt.assert_not_called()
        save.assert_called_once_with(self.secret)
        self.assertEqual(self.access.status(), {"state": "ready"})

    def test_implicit_pipe_is_rejected_without_reading_or_saving_a_key(self):
        stream = io.StringIO(self.secret + "\n")
        code, result, prompt, save = self.invoke(stream)
        self.assertEqual(code, 2)
        self.assertEqual(result["status"], "rejected")
        self.assertEqual(stream.tell(), 0)
        prompt.assert_not_called()
        save.assert_not_called()
        self.assertFalse(self.credentials.exists())

    def test_oversized_explicit_input_is_bounded_and_does_not_replace_existing_key(self):
        self.access.set_key(self.secret)
        before = (self.credentials / "api-key.json").read_bytes()
        stream = io.StringIO(self.secret + "x" * 20000)
        code, result, prompt, save = self.invoke(stream, stdin=True)
        self.assertEqual(code, 2)
        self.assertEqual(result["status"], "rejected")
        self.assertEqual(stream.tell(), 16386)
        prompt.assert_not_called()
        save.assert_not_called()
        self.assertEqual((self.credentials / "api-key.json").read_bytes(), before)
        self.assertEqual(self.access.status(), {"state": "ready"})


if __name__ == "__main__":
    unittest.main()
