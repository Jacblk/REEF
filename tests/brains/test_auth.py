"""Credential strategy controls at the trusted broker interface."""

from concurrent.futures import ThreadPoolExecutor
import copy
import json
import time
import unittest

from reef.brains import AuthRequired, CredentialBroker, RefreshUnknown


class CredentialBrokerTests(unittest.TestCase):
    def oauth(self, refresh, *, record=None, login=None, clock=None):
        saved = [copy.deepcopy(record)]
        broker = CredentialBroker(clock=clock or time.time_ns)

        def save(value):
            saved[0] = copy.deepcopy(value)

        broker.register_oauth("test-oauth", load=lambda: copy.deepcopy(saved[0]), save=save,
                              refresh=refresh, login=login, expected_subject="account-one")
        return broker, saved

    def test_api_status_and_lease_do_not_publish_the_secret(self):
        broker = CredentialBroker()
        broker.register_api("test-key", lambda: "synthetic-api-secret")
        self.assertEqual(broker.status("test-key"), {"state": "ready", "auth_method": "api_credentials"})
        lease = broker.acquire("test-key", "api_credentials")
        self.assertEqual(lease.access_token, "synthetic-api-secret")
        self.assertNotIn("synthetic-api-secret", repr(lease))
        self.assertNotIn("synthetic-api-secret", json.dumps(broker.status("test-key")))
        with self.assertRaises(AuthRequired):
            broker.acquire("test-key", "oauth")

    def test_oauth_status_never_refreshes_and_concurrent_explicit_refresh_runs_once(self):
        old = {"access_token": "expired-token", "refresh_token": "old-refresh", "subject": "account-one",
               "expires_ns": time.time_ns() - 1}
        calls = []

        def refresh(value):
            calls.append(value["refresh_token"])
            time.sleep(.02)
            return {**value, "access_token": "new-token", "refresh_token": "new-refresh",
                    "expires_ns": time.time_ns() + 3_600_000_000_000}

        broker, saved = self.oauth(refresh, record=old)
        self.assertEqual(broker.status("test-oauth")["state"], "auth_required")
        self.assertEqual(calls, [])
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _: broker.refresh("test-oauth"), range(8)))
        self.assertTrue(all(result == {"state": "ready", "auth_method": "oauth"} for result in results))
        self.assertEqual(calls, ["old-refresh"])
        self.assertEqual(saved[0]["refresh_token"], "new-refresh")
        self.assertEqual(broker.acquire("test-oauth", "oauth").access_token, "new-token")

    def test_api_key_read_failure_requires_repair_without_an_uncertain_exchange(self):
        key = None

        def load():
            if key is None:
                raise OSError("private store failure")
            return key

        broker = CredentialBroker()
        broker.register_api("api", load)
        self.assertEqual(broker.status("api")["state"], "auth_required")
        with self.assertRaisesRegex(AuthRequired, "^credential_storage_unavailable$"):
            broker.acquire("api", "api_credentials")
        key = "replacement-fixture-key"
        self.assertEqual(broker.acquire("api", "api_credentials").access_token, key)

    def test_explicit_login_pins_subject_and_does_not_replace_another_account(self):
        candidate = {"access_token": "login-token", "refresh_token": "login-refresh", "subject": "account-one",
                     "expires_ns": time.time_ns() + 3_600_000_000_000}
        calls = []

        def login():
            calls.append("login")
            return copy.deepcopy(candidate)

        broker, saved = self.oauth(lambda value: value, login=login)
        self.assertEqual(broker.status("test-oauth")["state"], "auth_required")
        self.assertEqual(calls, [])
        self.assertEqual(broker.login("test-oauth"), {"state": "ready", "auth_method": "oauth"})
        original = copy.deepcopy(saved[0])
        candidate["subject"] = "different-account"
        self.assertEqual(broker.login("test-oauth")["state"], "auth_required")
        self.assertEqual(saved[0], original)

    def test_uncertain_refresh_is_not_retried_even_after_broker_reconstruction(self):
        old = {"access_token": "expired-token", "refresh_token": "sensitive-refresh", "subject": "account-one",
               "expires_ns": time.time_ns() - 1}
        calls = []

        def lost_reply(value):
            calls.append("exchange")
            raise OSError("The lost reply contains sensitive-refresh")

        broker, saved = self.oauth(lost_reply, record=old)
        result = broker.refresh("test-oauth")
        self.assertEqual(result["state"], "unknown")
        self.assertNotIn("sensitive-refresh", json.dumps(result))
        self.assertEqual(broker.refresh("test-oauth")["state"], "unknown")
        recovered, _ = self.oauth(lost_reply, record=saved[0])
        self.assertEqual(recovered.status("test-oauth")["state"], "unknown")
        self.assertEqual(recovered.refresh("test-oauth")["state"], "unknown")
        self.assertEqual(calls, ["exchange"])
        with self.assertRaises(RefreshUnknown):
            recovered.acquire("test-oauth", "oauth")

    def test_login_callback_exception_cannot_publish_a_token(self):
        def login():
            raise AuthRequired("Private login-token appeared in the callback failure")

        broker, _ = self.oauth(lambda value: value, login=login)
        result = broker.login("test-oauth")
        self.assertEqual(result["state"], "auth_required")
        self.assertNotIn("login-token", json.dumps(result))


if __name__ == "__main__":
    unittest.main()
