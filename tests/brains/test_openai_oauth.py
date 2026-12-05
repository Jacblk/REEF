"""OAuth uses Reef's own registration and verified identities, never Codex files."""

import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
import http.client
import json
import os
import socket
import subprocess
import sys
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import urlopen
from urllib.error import HTTPError

from reef.brains import AuthRequired, CredentialBroker, RefreshUnknown
from reef.brains._impl.openai_oauth import ISSUER, OpenAIPlanOAuth, SCOPES


# Synthetic RSA fixture: generated for these tests, never used for authentication.
N = "reEKrN2zt1o-FnAd54UcsY3cLGzDCrQ-IugGkzzGGskQQU7WYXNbi3rq5NifGIdwM9NhMsnELE02umRPTOb5zMMxU7vI8UlefGrCusgfvV4Oi2STfssKj5u0NXM7hPkLMwb4ywhFIFO4Y4fDRpI7P_Xv77dmXtxWPD5ShihEtWGi3SGVK-KFIfEqHJw63qSc-OoRy0OxlRaHZGnOSM5A7giFW1z6RIGX4REni29W7riOupP0UyDWs_JXiHQmhjnq4Z0w-SS1ubytgxef1c0Lv67YHvTpsgtCWileoOBlRmENRbNl2xV4F4V42CN_qm35irewj6vH-8HdRTdCGN4FEw"
D = "L0S2Ojgq2vVVW5QvDPlKy5nc-Na4Tvigy6x33R7wW-e824QrE2LgyBIqOPwKhAiNoAkeq0feZIy5DAKo7Cb-UYPerPynq7BeV0ROm6g7uKcRHSPCVP2taUzSuJUS4RsyyDRk_gzJffhEcApAM7cdFE4vY-NfmPodF1N5666WvxfQ5DRQU3tElgDRdP7XvVo-D9bzGyYe1iP7Zxh7bDtoVldJ24alYJeYpuZKsAClEPpLGPvL-mh4pBtmox05MCoQ4KTJoLc5ch6mH06nc2asHAaZnbhwbvYil1tiDjI9Tec_Y8bh_bU-qM5C7NeooDxivnAQt_TEUg1xfJ3oXBHIgQ"


def encoded(value):
    return base64.urlsafe_b64encode(value).decode().rstrip("=")


def number(value):
    return int.from_bytes(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)), "big")


def signed(claims):
    body = encoded(b'{"alg":"RS256","kid":"fixture"}') + "." + encoded(json.dumps(claims).encode())
    digest = bytes.fromhex("3031300d060960864801650304020105000420") + hashlib.sha256(body.encode()).digest()
    padded = b"\x00\x01" + b"\xff" * (256 - len(digest) - 3) + b"\x00" + digest
    signature = pow(int.from_bytes(padded, "big"), number(D), number(N)).to_bytes(256, "big")
    return body + "." + encoded(signature)


class OAuthTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.calls = []
        self.now = time.time_ns()
        self.claim_changes = {}
        self.scope = SCOPES
        self.refresh_failure = False
        self.refresh_revoked = False
        self.corrupt_signature = False
        self.nonce = None
        self.profile = OpenAIPlanOAuth(self.temporary.name, request=self.request, clock=lambda: self.now)

    def request(self, method, url, body=None, headers=None):
        self.calls.append((method, url, body, headers))
        if url.endswith("openid-configuration"):
            return {"issuer": ISSUER, "jwks_uri": ISSUER + "/.well-known/jwks.json"}
        if url.endswith("jwks.json"):
            return {"keys": [{"kty": "RSA", "kid": "fixture", "n": N, "e": "AQAB"}]}
        parameters = parse_qs(body.decode())
        if parameters["grant_type"] == ["refresh_token"]:
            if self.refresh_revoked:
                raise AuthRequired("oauth_invalid_grant")
            if self.refresh_failure:
                raise OSError("secret-refresh is private")
            return {"access_token": "refreshed-access", "refresh_token": "rotated-refresh", "token_type": "Bearer",
                    "expires_in": 3600, "scope": self.scope}
        claims = {"iss": ISSUER, "aud": "oaiapp_test", "sub": "account-one", "nonce": self.nonce,
                  "exp": self.now // 1_000_000_000 + 3600, "email": "fixture@example.invalid", **self.claim_changes}
        token = signed(claims)
        if self.corrupt_signature:
            header, payload, signature = token.split(".")
            token = header + "." + payload + "." + ("A" if signature[0] != "A" else "B") + signature[1:]
        return {"access_token": "secret-access", "refresh_token": "secret-refresh", "token_type": "Bearer",
                "expires_in": 3600, "scope": self.scope, "id_token": token}

    def login(self, **callback):
        attempt = self.profile.begin_login()
        self.addCleanup(attempt.close)
        parameters = parse_qs(urlsplit(attempt.authorization_url).query)
        self.nonce = parameters["nonce"][0]
        callback = {"state": parameters["state"][0], "code": "one-time-code", "client_id": "oaiapp_test", **callback}
        with urlopen(attempt.redirect_uri + "?" + urlencode(callback), timeout=2) as response:
            self.assertEqual(response.status, 200)
        return attempt, parameters

    @contextmanager
    def refreshing(self, *, failure=False, same_instance=False):
        entered, release = threading.Event(), threading.Event()

        def request(*args, **kwargs):
            entered.set()
            if not release.wait(5):
                raise AssertionError("Synthetic refresh was not released")
            if failure:
                raise OSError("Synthetic exchange reply lost")
            return self.request(*args, **kwargs)

        refresher = OpenAIPlanOAuth(self.temporary.name, request=request, clock=lambda: self.now)
        if same_instance:
            self.profile = refresher
        self.now += 3300 * 1_000_000_000
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(refresher.refresh, refresh_window_seconds=300)
            try:
                self.assertTrue(entered.wait(2), "Refresh did not reach its exchange")
                yield future, release
            finally:
                release.set()
                future.result(timeout=3)

    def test_binding_during_explicit_refresh_waits_for_current_credentials(self):
        attempt, _ = self.login()
        attempt.finish(timeout_seconds=1)
        broker = CredentialBroker(clock=lambda: self.now)

        def lease():
            reference = self.profile.bind(broker)
            return broker.acquire(reference, "oauth")

        with ThreadPoolExecutor(max_workers=1) as pool, self.refreshing() as (refresh, release):
            pending = pool.submit(lease)
            with self.assertRaises(TimeoutError):
                pending.result(timeout=.05)
            release.set()
            self.assertEqual(refresh.result(timeout=2)["state"], "ready")
            self.assertEqual(pending.result(timeout=2).access_token, "refreshed-access")

    def test_bound_lease_during_explicit_refresh_waits_for_current_credentials(self):
        attempt, _ = self.login()
        attempt.finish(timeout_seconds=1)
        broker = CredentialBroker(clock=lambda: self.now)
        reference = self.profile.bind(broker)
        with ThreadPoolExecutor(max_workers=1) as pool, self.refreshing() as (refresh, release):
            pending = pool.submit(broker.acquire, reference, "oauth")
            with self.assertRaises(TimeoutError):
                pending.result(timeout=.05)
            release.set()
            self.assertEqual(refresh.result(timeout=2)["state"], "ready")
            self.assertEqual(pending.result(timeout=2).access_token, "refreshed-access")

    def test_profile_construction_waits_for_explicit_refresh(self):
        attempt, _ = self.login()
        attempt.finish(timeout_seconds=1)
        with ThreadPoolExecutor(max_workers=1) as pool, self.refreshing() as (refresh, release):
            pending = pool.submit(OpenAIPlanOAuth, self.temporary.name, request=self.request, clock=lambda: self.now)
            with self.assertRaises(TimeoutError):
                pending.result(timeout=.05)
            release.set()
            self.assertEqual(refresh.result(timeout=2)["state"], "ready")
            self.assertEqual(pending.result(timeout=2).status()["state"], "ready")

    def test_waiting_lease_preserves_uncertain_refresh_without_another_exchange(self):
        attempt, _ = self.login()
        attempt.finish(timeout_seconds=1)
        broker = CredentialBroker(clock=lambda: self.now)
        reference = self.profile.bind(broker)
        with ThreadPoolExecutor(max_workers=1) as pool, self.refreshing(failure=True) as (refresh, release):
            pending = pool.submit(broker.acquire, reference, "oauth")
            with self.assertRaises(TimeoutError):
                pending.result(timeout=.05)
            release.set()
            self.assertEqual(refresh.result(timeout=2)["state"], "unknown")
            with self.assertRaisesRegex(RefreshUnknown, "credential_exchange_unconfirmed"):
                pending.result(timeout=2)
        before = len(self.calls)
        reopened = OpenAIPlanOAuth(self.temporary.name, request=self.request, clock=lambda: self.now)
        self.assertEqual(reopened.refresh(refresh_window_seconds=300)["state"], "unknown")
        self.assertEqual(len(self.calls), before)

    def test_maintenance_wait_is_bounded_and_releases_waiter_resources(self):
        attempt, _ = self.login()
        attempt.finish(timeout_seconds=1)
        for same_instance in (False, True):
            with self.subTest(same_instance=same_instance), self.refreshing(same_instance=same_instance) as (refresh, release):
                started = time.monotonic()
                with patch("reef.brains._impl.openai_oauth._MAINTENANCE_WAIT_SECONDS", .05):
                    with self.assertRaisesRegex(RefreshUnknown, "oauth_profile_busy"):
                        self.profile.status()
                self.assertLess(time.monotonic() - started, 1)
                release.set()
                self.assertEqual(refresh.result(timeout=2)["state"], "ready")
            self.assertEqual(self.profile.status()["state"], "ready")

    def test_interactive_login_keeps_normal_profile_operations_fail_fast(self):
        attempt, _ = self.login()
        attempt.finish(timeout_seconds=1)
        broker = CredentialBroker(clock=lambda: self.now)
        reference = self.profile.bind(broker)
        pending = self.profile.begin_login()
        self.addCleanup(pending.close)
        started = time.monotonic()
        for operation in (self.profile.status, self.profile.refresh,
                          lambda: self.profile.bind(CredentialBroker()),
                          lambda: OpenAIPlanOAuth(self.temporary.name, request=self.request)):
            with self.assertRaisesRegex(RefreshUnknown, "oauth_profile_busy"):
                operation()
        with self.assertRaises(RefreshUnknown):
            broker.acquire(reference, "oauth")
        self.assertLess(time.monotonic() - started, 1)
        pending.close()
        self.assertEqual(broker.acquire(reference, "oauth").access_token, "secret-access")

    def test_bound_lease_in_another_process_waits_for_refresh(self):
        attempt, _ = self.login()
        attempt.finish(timeout_seconds=1)
        program = """
import sys
from reef.brains import CredentialBroker
from reef.brains._impl.openai_oauth import OpenAIPlanOAuth
def no_network(*args, **kwargs):
    raise AssertionError('Credential lease must not exchange tokens')
clock = lambda: int(sys.argv[2])
profile = OpenAIPlanOAuth(sys.argv[1], request=no_network, clock=clock)
broker = CredentialBroker(clock=clock)
reference = profile.bind(broker)
print('bound', flush=True)
sys.stdin.readline()
lease = broker.acquire(reference, 'oauth')
assert lease.access_token == 'refreshed-access'
print('leased', flush=True)
"""
        with subprocess.Popen([sys.executable, "-B", "-c", program, self.temporary.name, str(self.now)],
                cwd=Path(__file__).resolve().parents[2], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True) as child:
            pool = ThreadPoolExecutor(max_workers=1)
            try:
                self.assertEqual(pool.submit(child.stdout.readline).result(timeout=3).strip(), "bound")
                with self.refreshing() as (refresh, release):
                    child.stdin.write("acquire\n")
                    child.stdin.flush()
                    completed = pool.submit(child.communicate, timeout=3)
                    with self.assertRaises(TimeoutError):
                        completed.result(timeout=.05)
                    release.set()
                    self.assertEqual(refresh.result(timeout=2)["state"], "ready")
                    output, error = completed.result(timeout=3)
                self.assertEqual(child.returncode, 0, error)
                self.assertEqual(output.strip(), "leased")
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=3)
                pool.shutdown(wait=True)

    def test_login_uses_reachable_callback_verified_identity_and_protected_storage(self):
        attempt, parameters = self.login()
        self.assertEqual(parameters["agent_name_hint"], ["Reef"])
        self.assertEqual(parameters["client_id"], ["dynamic_agent_client"])
        self.assertEqual(parameters["resource"], ["https://api.openai.com/v1"])
        result = attempt.finish(timeout_seconds=1)
        self.assertEqual(result["state"], "ready")
        self.assertNotIn("secret-", json.dumps(result) + repr(attempt))
        broker = CredentialBroker()
        reference = self.profile.bind(broker)
        self.assertEqual(broker.acquire(reference, "oauth").access_token, "secret-access")
        exchange = parse_qs(next(call[2] for call in self.calls if call[0] == "POST").decode())
        self.assertEqual(exchange["client_id"], ["oaiapp_test"])
        self.assertEqual(exchange["redirect_uri"], [attempt.redirect_uri])
        self.assertEqual(encoded(hashlib.sha256(exchange["code_verifier"][0].encode()).digest()), parameters["code_challenge"][0])
        raw = (Path(self.temporary.name) / "oauth.protected").read_bytes()
        if os.name == "nt":
            self.assertNotIn(b"secret-access", raw)
        else:
            self.assertEqual((Path(self.temporary.name) / "oauth.protected").stat().st_mode & 0o777, 0o600)

    def test_returning_login_reuses_host_and_client_and_rejects_identity_switch(self):
        attempt, first = self.login()
        attempt.finish(timeout_seconds=1)
        self.claim_changes["sub"] = "another-account"
        attempt, returning = self.login()
        self.assertEqual(returning["client_id"], ["oaiapp_test"])
        self.assertNotIn("agent_name_hint", returning)
        self.assertIn("id_token_hint", returning)
        self.assertEqual(returning["ext_agent_host_id"], first["ext_agent_host_id"])
        with self.assertRaisesRegex(AuthRequired, "credential_subject_mismatch"):
            attempt.finish(timeout_seconds=1)
        broker = CredentialBroker()
        self.assertEqual(broker.acquire(self.profile.bind(broker), "oauth").subject, "account-one")

    def test_cancel_during_exchange_keeps_prior_credentials_and_identity(self):
        initial, _ = self.login()
        initial.finish(timeout_seconds=1)
        identity = self.profile.identity()
        entered, release = threading.Event(), threading.Event()
        original = self.profile._request

        def request(method, url, body=None, headers=None):
            if method == "POST":
                entered.set()
                self.assertTrue(release.wait(3))
            result = original(method, url, body, headers)
            if method == "POST":
                result["access_token"] = "cancelled-new-access"
            return result

        self.profile._request = request
        attempt, _ = self.login()
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(attempt.finish, 2)
            try:
                self.assertTrue(entered.wait(2))
                self.assertTrue(attempt.cancel())
            finally:
                release.set()
            with self.assertRaisesRegex(AuthRequired, "login_cancelled"):
                pending.result(timeout=3)
        broker = CredentialBroker()
        self.assertEqual(broker.acquire(self.profile.bind(broker), "oauth").access_token, "secret-access")
        self.assertEqual(self.profile.identity(), identity)

    def test_cancel_wakes_pending_callback_and_cannot_undo_committed_login(self):
        attempt = self.profile.begin_login()
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(attempt.finish, 10)
            self.assertTrue(attempt.cancel())
            with self.assertRaisesRegex(AuthRequired, "login_cancelled"):
                pending.result(timeout=2)
        self.assertIsNone(self.profile.identity())
        attempt, _ = self.login()
        attempt.finish(timeout_seconds=1)
        self.assertFalse(attempt.cancel())
        identity = self.profile.identity()
        self.assertEqual(identity["provider"], "openai")
        self.assertRegex(identity["account_identity"], r"^[0-9a-f]{64}$")
        self.assertNotIn("account-one", json.dumps(identity))

    def test_account_registrations_share_host_identity_without_rewriting_existing_profile(self):
        host_id = self.profile.host_identity()
        self.assertRegex(host_id, r"^urn:uuid:[0-9a-f-]{36}$")
        second_root = Path(self.temporary.name) / "another-registration"
        second = OpenAIPlanOAuth(second_root, request=self.request, host_id=host_id)
        self.assertEqual(second.host_identity(), host_id)
        self.assertIsNone(second.identity())
        attempt, _ = self.login()
        attempt.finish(timeout_seconds=1)
        original_identity = self.profile.identity()
        with self.assertRaisesRegex(AuthRequired, "oauth_host_mismatch"):
            OpenAIPlanOAuth(self.temporary.name, host_id="urn:uuid:11111111-1111-1111-1111-111111111111")
        self.assertEqual(self.profile.identity(), original_identity)
        self.assertEqual(self.profile.host_identity(), host_id)
        with self.assertRaises(ValueError):
            OpenAIPlanOAuth(second_root, host_id="untrusted host")

    def test_identity_claims_and_plan_scope_are_required(self):
        for changes in ({"iss": "https://attacker.invalid"}, {"aud": "another-client"}, {"nonce": "wrong"}, {"exp": 1}):
            with self.subTest(changes=changes):
                self.claim_changes = changes
                attempt, _ = self.login()
                with self.assertRaisesRegex(AuthRequired, "id_token_rejected"):
                    attempt.finish(timeout_seconds=1)
        self.claim_changes = {}
        self.scope = "openid profile email offline_access"
        attempt, _ = self.login()
        with self.assertRaisesRegex(AuthRequired, "chatgpt_plan_permission_missing"):
            attempt.finish(timeout_seconds=1)

    def test_explicit_refresh_rotates_and_uncertain_exchange_survives_restart(self):
        attempt, _ = self.login()
        attempt.finish(timeout_seconds=1)
        before = len(self.calls)
        self.assertEqual(self.profile.status()["state"], "ready")
        self.assertEqual(len(self.calls), before)
        self.now += 3600 * 1_000_000_000
        self.assertEqual(self.profile.refresh()["state"], "ready")
        refresh = parse_qs(self.calls[-1][2].decode())
        self.assertEqual(refresh["client_id"], ["oaiapp_test"])
        self.assertEqual(refresh["resource"], ["https://api.openai.com/v1"])
        self.assertNotIn("scope", refresh)
        self.now += 3600 * 1_000_000_000
        self.refresh_failure = True
        result = self.profile.refresh()
        self.assertEqual(result["state"], "unknown")
        self.assertNotIn("secret-refresh", json.dumps(result))
        self.profile = OpenAIPlanOAuth(self.temporary.name, request=self.request, clock=lambda: self.now)
        before = len(self.calls)
        for window in (30, 300):
            self.assertEqual(self.profile.refresh(refresh_window_seconds=window)["state"], "unknown")
        self.assertEqual(len(self.calls), before)

    def test_explicit_refresh_window_renews_at_boundary_and_skips_earlier_calls(self):
        attempt, _ = self.login()
        attempt.finish(timeout_seconds=1)
        before = len(self.calls)
        self.now += 3299 * 1_000_000_000
        self.assertEqual(self.profile.refresh(refresh_window_seconds=300)["state"], "ready")
        self.assertEqual(len(self.calls), before)
        self.now += 1_000_000_000
        self.assertEqual(self.profile.refresh(refresh_window_seconds=300)["state"], "ready")
        self.assertEqual(len(self.calls), before + 1)

    def test_default_refresh_window_remains_thirty_seconds(self):
        attempt, _ = self.login()
        attempt.finish(timeout_seconds=1)
        before = len(self.calls)
        self.now += 3569 * 1_000_000_000
        self.assertEqual(self.profile.refresh()["state"], "ready")
        self.assertEqual(len(self.calls), before)
        self.now += 1_000_000_000
        self.assertEqual(self.profile.refresh()["state"], "ready")
        self.assertEqual(len(self.calls), before + 1)

    def test_invalid_refresh_window_is_rejected_before_profile_access(self):
        with patch("builtins.open", side_effect=AssertionError("Profile lock opened")) as opened, \
                patch.object(Path, "read_bytes", side_effect=AssertionError("Profile read")) as read, \
                patch("os.open", side_effect=AssertionError("Profile write")) as written:
            for window in (True, False, -1, 301, 30.0, "30", None):
                with self.subTest(window=window), self.assertRaisesRegex(ValueError, "Invalid credential broker configuration"):
                    self.profile.refresh(refresh_window_seconds=window)
            opened.assert_not_called()
            read.assert_not_called()
            written.assert_not_called()
        self.assertEqual(self.calls, [])

    def test_shared_profile_concurrent_refresh_rotates_only_once(self):
        attempt, _ = self.login()
        attempt.finish(timeout_seconds=1)
        self.now += 3300 * 1_000_000_000
        entered, release = threading.Event(), threading.Event()

        def blocked_request(*args, **kwargs):
            entered.set()
            if not release.wait(5):
                raise TimeoutError("Fixture refresh was not released")
            return self.request(*args, **kwargs)

        first = OpenAIPlanOAuth(self.temporary.name, request=blocked_request, clock=lambda: self.now)
        second = OpenAIPlanOAuth(self.temporary.name, request=self.request, clock=lambda: self.now)
        before = len(self.calls)
        with ThreadPoolExecutor(max_workers=2) as pool:
            pending = pool.submit(first.refresh, refresh_window_seconds=300)
            try:
                self.assertTrue(entered.wait(2), "First refresh did not reach the exchange")
                waiting = pool.submit(second.refresh, refresh_window_seconds=300)
                with self.assertRaises(TimeoutError):
                    waiting.result(timeout=.05)
            finally:
                release.set()
            self.assertEqual(pending.result(timeout=2)["state"], "ready")
            self.assertEqual(waiting.result(timeout=2)["state"], "ready")
        self.assertEqual(second.refresh(refresh_window_seconds=300)["state"], "ready")
        self.assertEqual(len(self.calls), before + 1)

    def test_state_mismatch_does_not_exchange_code_and_profile_is_exclusive(self):
        attempt = self.profile.begin_login()
        self.addCleanup(attempt.close)
        with self.assertRaises(RefreshUnknown):
            self.profile.begin_login()
        try:
            urlopen(attempt.redirect_uri + "?state=wrong&code=secret-code", timeout=2)
            self.fail("Mismatched OAuth state accepted")
        except HTTPError as error:
            self.assertEqual(error.code, 400)
            error.close()
        with self.assertRaisesRegex(AuthRequired, "login_callback_timeout"):
            attempt.finish(timeout_seconds=.01)
        self.assertEqual(self.calls, [])

    def test_browser_preconnection_cannot_block_login_launcher_or_shutdown(self):
        attempt = self.profile.begin_login()
        self.addCleanup(attempt.close)
        endpoint = urlsplit(attempt.public_url)
        idle = socket.create_connection((endpoint.hostname, endpoint.port), timeout=2)
        self.addCleanup(idle.close)
        connection = http.client.HTTPConnection(endpoint.hostname, endpoint.port, timeout=1)
        self.addCleanup(connection.close)
        connection.request("GET", endpoint.path + "?" + endpoint.query)
        response = connection.getresponse()
        self.assertEqual(response.status, 302)
        self.assertEqual(response.getheader("Location"), attempt.authorization_url)
        response.read()
        attempt.close()

    def test_bound_broker_refresh_uses_the_same_profile_lock_as_login(self):
        attempt, _ = self.login()
        attempt.finish(timeout_seconds=1)
        broker = CredentialBroker(clock=lambda: self.now)
        reference = self.profile.bind(broker)
        self.now += 3600 * 1_000_000_000
        pending = self.profile.begin_login()
        self.addCleanup(pending.close)
        before = len(self.calls)
        with self.assertRaisesRegex(RefreshUnknown, "oauth_profile_busy"):
            broker.refresh(reference)
        self.assertEqual(len(self.calls), before)
        pending.close()
        self.assertEqual(broker.refresh(reference)["state"], "ready")

    def test_invalid_signature_cannot_establish_identity(self):
        self.corrupt_signature = True
        attempt, _ = self.login()
        with self.assertRaisesRegex(AuthRequired, "id_token_rejected"):
            attempt.finish(timeout_seconds=1)
        self.assertEqual(self.profile.status()["state"], "auth_required")

    def test_confirmed_revocation_clears_tokens_and_retains_registration(self):
        attempt, first = self.login()
        attempt.finish(timeout_seconds=1)
        self.now += 3600 * 1_000_000_000
        self.refresh_revoked = True
        result = self.profile.refresh()
        self.assertEqual(result["state"], "auth_required")
        self.assertEqual(result["reason"], "oauth_invalid_grant")
        self.assertEqual(self.profile.status()["client_id"], "oaiapp_test")
        before = len(self.calls)
        for window in (30, 300):
            self.assertEqual(self.profile.refresh(refresh_window_seconds=window)["state"], "auth_required")
        self.assertEqual(len(self.calls), before)
        pending = self.profile.begin_login()
        self.addCleanup(pending.close)
        parameters = parse_qs(urlsplit(pending.authorization_url).query)
        self.assertEqual(parameters["client_id"], ["oaiapp_test"])
        self.assertEqual(parameters["ext_agent_host_id"], first["ext_agent_host_id"])
        self.assertNotIn("id_token_hint", parameters)


if __name__ == "__main__":
    unittest.main()
