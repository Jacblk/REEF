import unittest

from reef.brains._impl.shellenv import CORE_ENV, filter_env


class TestShellEnv(unittest.TestCase):
    def setUp(self) -> None:
        self.sample_env = {
            "PATH": "/usr/bin:/bin",
            "HOME": "/home/member",
            "LANG": "C.UTF-8",
            "OPENAI_API_KEY": "sk-secret",
            "GH_TOKEN": "ghp-secret",
            "AWS_SECRET_ACCESS_KEY": "aws-secret",
            "DB_PASSWORD": "pw",
            "SERVICE_CREDENTIAL": "cred",
            "APP_MODE": "sandbox",
            "CUSTOM_VAR": "123",
        }

    def test_default_policy_is_least_privilege_core_and_strips_secrets(self) -> None:
        result = filter_env(self.sample_env)
        self.assertEqual(result, {"PATH": "/usr/bin:/bin", "HOME": "/home/member", "LANG": "C.UTF-8"})
        self.assertTrue(set(result).issubset(CORE_ENV))

    def test_inherit_all_still_drops_default_secret_patterns(self) -> None:
        result = filter_env(self.sample_env, {"inherit": "all"})
        self.assertIn("APP_MODE", result)
        self.assertIn("CUSTOM_VAR", result)
        for secret in ("OPENAI_API_KEY", "GH_TOKEN", "AWS_SECRET_ACCESS_KEY", "DB_PASSWORD", "SERVICE_CREDENTIAL"):
            self.assertNotIn(secret, result)

    def test_inherit_all_with_ignore_default_excludes_and_custom_exclude(self) -> None:
        result = filter_env(
            self.sample_env,
            {"inherit": "all", "ignore_default_excludes": True, "exclude": ["aws_*", "db_*"]},
        )
        self.assertIn("OPENAI_API_KEY", result)
        self.assertNotIn("AWS_SECRET_ACCESS_KEY", result)
        self.assertNotIn("DB_PASSWORD", result)

    def test_inherit_none_and_set_overrides(self) -> None:
        result = filter_env(
            self.sample_env,
            {"inherit": "none", "set": {"PATH": "/bin", "REEF_MODE": "guest", "IGNORED": None}},
        )
        self.assertEqual(result, {"PATH": "/bin", "REEF_MODE": "guest"})

    def test_include_only_applied_case_insensitively(self) -> None:
        result = filter_env(
            self.sample_env,
            {"inherit": "all", "include_only": ["path", "app_*"]},
        )
        self.assertEqual(result, {"PATH": "/usr/bin:/bin", "APP_MODE": "sandbox"})

    def test_invalid_policy_rejected(self) -> None:
        with self.assertRaises(ValueError):
            filter_env(self.sample_env, {"inherit": "invalid"})
        with self.assertRaises(ValueError):
            filter_env(self.sample_env, {"exclude": "NOT_A_LIST"})
        with self.assertRaises(ValueError):
            filter_env(self.sample_env, {"include_only": "NOT_A_LIST"})
        with self.assertRaises(ValueError):
            filter_env(self.sample_env, {"set": {"": "bad"}})


if __name__ == "__main__":
    unittest.main()
