"""Core owns login attempts across desktop reconnects without sharing secrets."""

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from uuid import uuid4

from reef.brains import AuthRequired, RefreshUnknown
from reef.core._impl.sign_in import CoreSignIn


class _Attempt:
    public_url = "http://127.0.0.1:42345/auth/start?state=public-entry-nonce"
    authorization_url = "https://auth.example.invalid?secret-id-token-hint"

    def __init__(self):
        self.ready = threading.Event()
        self.cancelled = False
        self.committed = False
        self.failure = None

    def finish(self, timeout_seconds):
        if not self.ready.wait(timeout_seconds):
            raise AuthRequired("login_callback_timeout")
        if self.cancelled:
            raise AuthRequired("login_cancelled")
        if self.failure:
            raise self.failure
        self.committed = True
        return {"state": "ready", "account": "private@example.invalid"}

    def cancel(self):
        if self.committed:
            return False
        self.cancelled = True
        self.ready.set()
        return True

    def close(self):
        self.cancel()


class _Access:
    def __init__(self):
        self.attempts = []

    def begin_login(self):
        attempt = _Attempt()
        self.attempts.append(attempt)
        return attempt


class SignInTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="reef-login-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.access = _Access()
        self.verified = []
        self.manager = self.open()
        self.account = uuid4().hex

    def open(self, **options):
        manager = CoreSignIn(self.root, access_for_account=lambda account: self.access,
                             on_success=self.verified.append, **options)
        self.addCleanup(manager.close)
        return manager

    def wait(self, operation, state):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            reply = self.manager.lookup(operation, include_url=True)
            if reply["result"]["state"] == state:
                return reply["result"]
            time.sleep(.01)
        self.fail("Login state did not become " + state + ": " + str(reply))

    def test_repeated_begin_reconnects_to_same_attempt_and_success_survives_restart(self):
        operation = uuid4().hex
        self.assertEqual(self.manager.begin(operation, self.account)["status"], "known")
        pending = self.wait(operation, "waiting")
        self.assertEqual(pending["public_url"], _Attempt.public_url)
        duplicate = self.manager.begin(operation, self.account)
        self.assertEqual(duplicate["result"]["operation_id"], operation)
        self.assertEqual(len(self.access.attempts), 1)
        self.assertNotIn("public_url", json.dumps(self.manager.snapshot()))
        self.assertNotIn("secret-id-token", json.dumps(pending))
        self.access.attempts[0].ready.set()
        self.wait(operation, "succeeded")
        self.assertEqual(self.verified, [self.account])
        self.manager.close()
        self.manager = self.open()
        self.assertEqual(self.manager.lookup(operation)["result"]["state"], "succeeded")
        self.assertEqual(len(self.access.attempts), 1)

    def test_conflicting_ids_and_second_attempt_are_rejected_without_dispatch(self):
        operation = uuid4().hex
        self.manager.begin(operation, self.account)
        self.wait(operation, "waiting")
        self.assertEqual(self.manager.begin(operation, uuid4().hex)["reason"], "operation_id_conflict")
        self.assertEqual(self.manager.begin(uuid4().hex, self.account)["reason"], "login_already_pending")
        self.assertEqual(len(self.access.attempts), 1)

    def test_denial_mismatch_and_unknown_are_distinct_without_private_error_text(self):
        for failure, expected in [(AuthRequired("oauth_access_denied"), "failed"),
                                  (AuthRequired("credential_subject_mismatch"), "failed"),
                                  (RefreshUnknown("secret-token-in-transport"), "unknown")]:
            with self.subTest(state=expected):
                operation = uuid4().hex
                self.manager.begin(operation, self.account)
                self.wait(operation, "waiting")
                attempt = self.access.attempts[-1]
                attempt.failure = failure
                attempt.ready.set()
                result = self.wait(operation, expected)
                self.assertNotIn("secret-token", json.dumps(result))
        self.assertEqual(self.verified, [])

    def test_timeout_is_terminal_and_does_not_register_account(self):
        self.manager.close()
        self.manager = self.open(timeout_seconds=.05)
        operation = uuid4().hex
        self.manager.begin(operation, self.account)
        self.wait(operation, "timed_out")
        self.assertEqual(self.verified, [])
        self.assertNotIn("public_url", self.manager.lookup(operation, include_url=True)["result"])

    def test_cancel_is_idempotent_and_old_cancel_cannot_cancel_new_attempt(self):
        operation, cancellation = uuid4().hex, uuid4().hex
        self.manager.begin(operation, self.account)
        self.wait(operation, "waiting")
        result = self.manager.cancel(cancellation, operation)
        self.assertEqual(result["result"]["state"], "cancelled")
        self.assertEqual(result["result"]["cancel_operation_id"], cancellation)
        self.wait(operation, "cancelled")
        self.assertEqual(self.manager.cancel(cancellation, operation), result)
        self.manager.close()
        self.manager = self.open()
        new_operation = uuid4().hex
        self.manager.begin(new_operation, self.account)
        self.wait(new_operation, "waiting")
        self.assertEqual(self.manager.cancel(cancellation, operation), result)
        self.assertEqual(self.manager.lookup(new_operation)["result"]["state"], "waiting")
        self.assertEqual(self.manager.cancel(cancellation, new_operation)["reason"], "operation_id_conflict")
        self.assertEqual(self.manager.begin(cancellation, self.account)["reason"], "operation_id_conflict")

    def test_process_death_recovers_unknown_without_reopening_authorization(self):
        self.manager.close()
        operation = uuid4().hex
        source = """
import sys, threading, time
from tests.core.test_sign_in import _Access
from reef.core._impl.sign_in import CoreSignIn
access = _Access()
manager = CoreSignIn(sys.argv[1], access_for_account=lambda account: access,
                     on_success=lambda account: None)
manager.begin(sys.argv[2], sys.argv[3])
while manager.lookup(sys.argv[2])["result"]["state"] != "waiting":
    time.sleep(.01)
print("waiting", flush=True)
threading.Event().wait(30)
"""
        process = subprocess.Popen([sys.executable, "-B", "-c", source,
                                    str(self.root), operation, self.account],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                self.assertEqual(pool.submit(process.stdout.readline).result(timeout=5).strip(), "waiting")
        finally:
            process.terminate()
            process.communicate(timeout=5)
        self.manager = self.open()
        result = self.manager.lookup(operation, include_url=True)["result"]
        self.assertEqual(result["state"], "unknown")
        self.assertEqual(result["reason"], "core_restarted")
        self.assertNotIn("public_url", result)
        self.assertEqual(self.manager.begin(operation, self.account)["result"]["state"], "unknown")
        self.assertEqual(self.access.attempts, [])

    def test_account_registration_failure_after_auth_is_unknown_not_false_success(self):
        self.manager.close()

        def reject(account):
            raise ValueError("private account registration failed")

        self.manager = CoreSignIn(self.root, access_for_account=lambda account: self.access,
                                  on_success=reject)
        self.addCleanup(self.manager.close)
        operation = uuid4().hex
        self.manager.begin(operation, self.account)
        self.wait(operation, "waiting")
        self.access.attempts[-1].ready.set()
        result = self.wait(operation, "unknown")
        self.assertEqual(result["reason"], "account_registration_unconfirmed")
