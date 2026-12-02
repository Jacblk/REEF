"""OAuth uses Reef's own registration and verified identities, never Codex files."""

import base64
import hashlib
import http.client
import json
import os
import socket
from pathlib import Path
import tempfile
import time
import unittest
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
        self.assertEqual(self.profile.refresh()["state"], "unknown")
        self.assertEqual(len(self.calls), before)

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
        self.assertEqual(self.profile.refresh()["state"], "auth_required")
        self.assertEqual(len(self.calls), before)
        pending = self.profile.begin_login()
        self.addCleanup(pending.close)
        parameters = parse_qs(urlsplit(pending.authorization_url).query)
        self.assertEqual(parameters["client_id"], ["oaiapp_test"])
        self.assertEqual(parameters["ext_agent_host_id"], first["ext_agent_host_id"])
        self.assertNotIn("id_token_hint", parameters)


if __name__ == "__main__":
    unittest.main()
