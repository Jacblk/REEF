"""API-key registration uses one provider table. DeepSeek is the built-in row."""

from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch

from reef.core import Core
from reef.core._impl.api_providers import API_KEY_PROVIDERS, ApiKeyProvider, find_provider
from tests.habitats._image import raw_image


_FLASH = {"connection_id": "deepseek-flash", "provider": "DeepSeek", "auth_method": "api_credentials",
          "model": "deepseek-flash", "endpoint": "https://api.deepseek.com/responses",
          "reasoning_effort": "max"}
_EXAMPLE = ApiKeyProvider("Example", "https://api.example.test/responses", "example-small",
                          models=("example-small", "example-large"), protocol="openai-responses")


class DeepSeekModelChoiceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="reef-deepseek-model-")
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.root = self.folder / "core"
        image = raw_image(self.folder)
        Core.provision(self.root, image=image, disk_mb=32, max_members=2)
        seeded = Core(self.root)
        seeded.register_openai("reef-core", model="oauth-fixture-model", reasoning_effort="max")
        seeded.set_default_connection("reef-core")

    def open(self, providers=None):
        if providers is None:
            return Core(self.root)
        return Core(self.root, api_key_providers=providers)

    def write_saved_connection(self, connection_id, **changes):
        path = self.root / "core.json"
        # Construct the historical inline format, even after the fixture
        # registered its first connection through the current writer.
        profile = dict(self.open().profile)
        profile.pop("connection_store", None)
        profile["format"] = "reef-core-v1"
        connection = {"provider": "DeepSeek", "auth_method": "api_credentials", "model": "deepseek-flash",
                      "endpoint": "https://api.deepseek.com/responses", "reasoning_effort": "max"}
        connection.update(changes)
        profile.setdefault("connections", {})[connection_id] = connection
        path.write_text(json.dumps(profile), encoding="ascii")
        path.chmod(0o600)

    def invoke(self, *arguments):
        output = io.StringIO()
        with (patch("sys.argv", ["reef.core", "--root", str(self.root), *arguments]),
              redirect_stdout(output)):
            with self.assertRaises(SystemExit) as stopped:
                runpy.run_module("reef.core", run_name="__main__")
        return stopped.exception.code, json.loads(output.getvalue())

    def test_default_registration_remains_deepseek_flash(self):
        core = self.open()
        oauth = core.connection("reef-core")
        registered = core.register_deepseek()
        self.assertEqual(registered, _FLASH)
        self.assertEqual(core.register_deepseek(model="deepseek-flash"), registered)
        self.assertEqual(core.connection("reef-core"), oauth)
        self.assertEqual(core.default_connection(), "reef-core")
        reopened = self.open()
        self.assertEqual(reopened.connection("deepseek-flash"), registered)
        self.assertEqual(reopened.model_access("deepseek-flash").status(), {"state": "auth_required"})
        self.assertFalse((self.root / "credentials").exists())
        code, result = self.invoke("register-deepseek")
        self.assertEqual(code, 0)
        self.assertEqual(result["result"], registered)

    def test_custom_model_registers_and_loads(self):
        core = self.open()
        core.register_deepseek()
        registered = core.register_deepseek("deepseek-pro", model="deepseek-reasoner", reasoning_effort="high")
        self.assertEqual(registered, {"connection_id": "deepseek-pro", "provider": "DeepSeek",
            "auth_method": "api_credentials", "model": "deepseek-reasoner",
            "endpoint": "https://api.deepseek.com/responses", "reasoning_effort": "high"})
        self.assertEqual(core.default_connection(), "reef-core")
        reopened = self.open()
        self.assertEqual(reopened.connection("deepseek-flash")["model"], "deepseek-flash")
        self.assertEqual(reopened.connection("deepseek-pro"), registered)
        recipient = reopened.memory_recipient("deepseek-pro")
        self.assertEqual(recipient["model"], "deepseek-reasoner")
        self.assertEqual(recipient["provider"], "DeepSeek")
        self.assertEqual(recipient["endpoint"], "https://api.deepseek.com/responses")
        reopened.model_access("deepseek-pro").set_key("synthetic-pro-key")
        self.assertEqual(reopened.model_access("deepseek-pro").status(), {"state": "ready"})
        self.assertEqual(reopened.model_access("deepseek-flash").status(), {"state": "auth_required"})
        with self.assertRaises(PermissionError):
            reopened.register_deepseek("deepseek-pro", model="deepseek-chat")
        self.assertEqual(self.open().connection("deepseek-pro")["model"], "deepseek-reasoner")
        code, result = self.invoke("register-deepseek", "--connection", "deepseek-chat", "--model", "deepseek-chat")
        self.assertEqual(code, 0)
        self.assertEqual(result["result"]["model"], "deepseek-chat")
        self.assertEqual(result["result"]["connection_id"], "deepseek-chat")
        loaded = self.open()
        self.assertEqual(loaded.connection("deepseek-chat")["model"], "deepseek-chat")
        self.assertEqual(loaded.connection("deepseek-pro")["model"], "deepseek-reasoner")
        self.assertEqual(loaded.connection("deepseek-flash")["model"], "deepseek-flash")

    def test_invalid_model_is_rejected_clearly(self):
        core = self.open()
        before = (self.root / "core.json").read_bytes()
        for model in ("", "bad model", "deepseek/flash", "x" * 201, "deepseek-flash\n", "../flash"):
            with self.subTest(model=model):
                with self.assertRaisesRegex(ValueError, "Invalid API model name"):
                    core.register_deepseek("deepseek-pro", model=model)
                self.assertEqual((self.root / "core.json").read_bytes(), before)
        with self.assertRaisesRegex(ValueError, "Invalid API reasoning effort"):
            core.register_deepseek("deepseek-pro", model="deepseek-chat", reasoning_effort="ultra")
        self.assertEqual((self.root / "core.json").read_bytes(), before)
        code, result = self.invoke("register-deepseek", "--connection", "deepseek-pro", "--model", "bad model")
        self.assertEqual(code, 2)
        self.assertEqual(result, {"reason": "invalid_api_model", "status": "rejected"})
        self.assertEqual((self.root / "core.json").read_bytes(), before)
        self.assertFalse((self.root / "credentials").exists())

    def test_existing_root_without_a_key_loads_unchanged(self):
        self.write_saved_connection("deepseek-flash")
        raw = (self.root / "core.json").read_bytes()
        core = self.open()
        self.assertEqual(core.connection("deepseek-flash"), _FLASH)
        self.assertEqual(core.model_access("deepseek-flash").status(), {"state": "auth_required"})
        self.assertEqual(core.connection("reef-core")["model"], "oauth-fixture-model")
        self.assertEqual(core.connection("reef-core")["auth_method"], "oauth")
        self.assertEqual(core.default_connection(), "reef-core")
        self.assertFalse((self.root / "credentials").exists())
        self.assertEqual((self.root / "core.json").read_bytes(), raw)
        self.assertEqual(core.register_deepseek()["model"], "deepseek-flash")

    def test_saved_model_loads_exactly_or_stays_unavailable(self):
        self.write_saved_connection("deepseek-flash", model="deepseek-chat")
        core = self.open()
        self.assertEqual(core.connection("deepseek-flash")["model"], "deepseek-chat")
        raw = (self.root / "core.json").read_bytes()
        with self.assertRaises(PermissionError):
            core.register_deepseek()
        self.assertEqual((self.root / "core.json").read_bytes(), raw)
        self.assertEqual(core.connection("deepseek-flash")["model"], "deepseek-chat")
        for changes in ({"model": "not a model"}, {"endpoint": "https://example.invalid/responses"},
                        {"auth_method": "oauth"}, {"provider": "Other"}):
            with self.subTest(changes=changes):
                self.write_saved_connection("deepseek-flash", **changes)
                saved = (self.root / "core.json").read_bytes()
                opened = self.open()
                with self.assertRaises(PermissionError):
                    opened.connection("deepseek-flash")
                self.assertEqual((self.root / "core.json").read_bytes(), saved)

    def test_oauth_registration_is_unchanged(self):
        core = self.open()
        before = core.connection("reef-core")
        core.register_deepseek("deepseek-pro", model="deepseek-chat")
        registered = core.register_openai("astra-high", model="gpt-6-astra", reasoning_effort="high")
        self.assertEqual(core.connection("reef-core"), before)
        self.assertEqual(registered, {"connection_id": "astra-high", "provider": "OpenAI",
            "auth_method": "oauth", "model": "gpt-6-astra", "endpoint": "", "reasoning_effort": "high"})
        self.assertEqual(self.open().connection("astra-high"), registered)
        with self.assertRaisesRegex(ValueError, "Invalid OAuth model configuration"):
            core.register_openai("astra-ultra", model="gpt-6-astra", reasoning_effort="ultra")
        with self.assertRaisesRegex(ValueError, "Invalid OAuth model configuration"):
            core.register_openai("astra-bad", model="bad model", reasoning_effort="high")
        self.assertEqual(self.open().connection("reef-core"), before)
        self.assertEqual(self.open().connection("deepseek-pro")["model"], "deepseek-chat")

    def test_builtin_deepseek_row_keeps_the_official_default(self):
        row = find_provider("DeepSeek", API_KEY_PROVIDERS)
        self.assertEqual((row.provider, row.endpoint, row.default_model, row.models),
                         ("DeepSeek", "https://api.deepseek.com/responses", "deepseek-flash", None))
        self.assertIsNone(find_provider("Example", API_KEY_PROVIDERS))

    def test_second_provider_registers_from_the_shared_table(self):
        providers = API_KEY_PROVIDERS + (_EXAMPLE,)
        core = self.open(providers)
        registered = core.register_api_key("example-route", "Example")
        self.assertEqual(registered, {"connection_id": "example-route", "provider": "Example",
            "auth_method": "api_credentials", "model": "example-small",
            "endpoint": "https://api.example.test/responses", "reasoning_effort": "max"})
        flash = core.register_deepseek()
        self.assertEqual(flash, _FLASH)
        listed = core.register_api_key("example-large", "Example", model="example-large", reasoning_effort="low")
        self.assertEqual(listed["model"], "example-large")
        self.assertEqual(listed["endpoint"], "https://api.example.test/responses")
        before = (self.root / "core.json").read_bytes()
        with self.assertRaisesRegex(ValueError, "Invalid API model name"):
            core.register_api_key("example-tiny", "Example", model="example-tiny")
        with self.assertRaisesRegex(ValueError, "Unknown API provider"):
            core.register_api_key("other-route", "NotAVendor", model="example-small")
        self.assertEqual((self.root / "core.json").read_bytes(), before)
        self.assertEqual(core.connection("example-route")["model"], "example-small")
        self.assertEqual(core.connection("deepseek-flash")["model"], "deepseek-flash")
        self.assertEqual(core.model_access("deepseek-flash").status(), {"state": "auth_required"})
        calls = []

        def factory(*args, **kwargs):
            calls.append(args)
            raise AssertionError("Another provider used the DeepSeek access factory")

        missing = ApiKeyProvider("Example", _EXAMPLE.endpoint, "example-small")
        guarded = Core(self.root, api_key_providers=API_KEY_PROVIDERS + (missing,), api_model_access_factory=factory)
        with self.assertRaisesRegex(ValueError, "No matching API protocol"):
            guarded.register_api_key("no-adapter", "Example")
        self.assertNotIn("no-adapter", guarded.registered_connection_ids())
        with self.assertRaises(PermissionError):
            guarded.model_access("example-route")
        self.assertEqual(calls, [])
        plain = self.open()
        saved = (self.root / "core.json").read_bytes()
        with self.assertRaises(PermissionError):
            plain.connection("example-route")
        self.assertEqual(plain.connection("deepseek-flash"), _FLASH)
        self.assertEqual((self.root / "core.json").read_bytes(), saved)
        code, result = self.invoke("register-api-key", "--provider", "DeepSeek",
                                   "--connection", "deepseek-chat", "--model", "deepseek-chat")
        self.assertEqual(code, 0)
        self.assertEqual(result["result"]["provider"], "DeepSeek")
        self.assertEqual(result["result"]["model"], "deepseek-chat")
        self.assertEqual(result["result"]["endpoint"], "https://api.deepseek.com/responses")
        rejected, unknown = self.invoke("register-api-key", "--provider", "Example", "--connection", "example-route")
        self.assertEqual(rejected, 2)
        self.assertEqual(unknown, {"reason": "unknown_api_provider", "status": "rejected"})


if __name__ == "__main__":
    unittest.main()
