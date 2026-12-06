"""The ChatGPT subscription route has one predicate, shared by every admission gate."""

from pathlib import Path
import unittest

from reef.core._impl.routes import subscription_route


_ROOT = Path(__file__).resolve().parents[2]
_ADMISSION = (
    "reef/core/_impl/activity.py",
    "reef/core/_impl/service.py",
    "reef/core/_impl/runtime.py",
)


class SubscriptionRouteTests(unittest.TestCase):
    def test_only_openai_oauth_is_the_subscription_route(self):
        self.assertTrue(subscription_route({"provider": "OpenAI", "auth_method": "oauth"}))
        for connection in (
                {"provider": "OpenAI", "auth_method": "api_credentials"},
                {"provider": "DeepSeek", "auth_method": "api_credentials"},
                {"provider": "DeepSeek", "auth_method": "oauth"},
                {"provider": "OpenAI"},
                {},
                None):
            self.assertFalse(subscription_route(connection), connection)

        class Connection:
            provider = "OpenAI"
            auth_method = "oauth"

        self.assertTrue(subscription_route(Connection()))
        Connection.auth_method = "api_credentials"
        self.assertFalse(subscription_route(Connection()))

    def test_admission_modules_do_not_copy_the_comparison(self):
        forbidden = (
            '!= "OpenAI" or',
            '== "OpenAI" and connection["auth_method"]',
            '== "OpenAI" and configured.get("auth_method")',
            '.provider != "OpenAI"',
            '.provider == "OpenAI" and call',
        )
        for relative in _ADMISSION:
            text = (_ROOT / relative).read_text(encoding="utf-8")
            for snippet in forbidden:
                self.assertNotIn(snippet, text, relative)
            self.assertIn("subscription_route", text, relative)


if __name__ == "__main__":
    unittest.main()
