"""Isolated host access to Grok Build and Kimi Code. No ambient credentials."""

from contextlib import closing, contextmanager
import os
from pathlib import Path
import re
import sys
import threading
import time

from reef._foundation import digest
from reef.brains import AuthRequired, CodingCliModel, ModelStepError, RefreshUnknown
from reef.brains.contracts import ClientPreflightInterrupted, ModelRequestBlocked
from .client_profiles import ClientProfile
from reef._client_process import trusted_client
from .grok_cli import GrokClient
from .kimi_cli import KimiClient, accepts_kimi_model
from .model_access import _MemberModelPolicy
from .routes import CODING_PROVIDERS, GROK, KIMI_CODE


def accepts_model(provider, model):
    if type(model) is not str or len(model) > 100:
        return False
    if provider == GROK:
        return bool(re.fullmatch(r"grok-(?:[0-9]+|build|code)(?:[.-][a-z0-9]+)*", model))
    return provider == KIMI_CODE and accepts_kimi_model(model)


def configured_clients(root):
    """Only trust explicit operator installations. Discovery never runs a CLI."""
    clients = {}
    if sys.platform != "linux":
        return clients
    for provider, row in CODING_PROVIDERS.items():
        override = os.environ.get(f"REEF_{row.command.upper()}_CLI")
        path = Path(override or root / "adapters" / row.slug / "bin" / row.command)
        if trusted_client(path):
            clients[provider] = path
    return clients


_ERRORS = (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError)


class _Login:
    def __init__(self, owner):
        self._owner = owner
        self._cancelled = threading.Event()
        self._commit_lock = threading.Lock()
        self._committing = False
        self._profile = owner._profile(login=True)
        self._client = None
        try:
            self._client = owner._client(self._profile, time.monotonic() + 30, self._cancelled.is_set)
            self.verification_uri, self.device_code = self._client.start_login()
        except BaseException:
            self.close()
            raise

    def finish(self, *, timeout_seconds):
        self._client.deadline = time.monotonic() + timeout_seconds
        try:
            self._client.finish_login()
            self._owner._verify(self._client.subject())
            self._client.close()
            with self._commit_lock:
                if self._cancelled.is_set():
                    raise AuthRequired("login_cancelled")
                self._client.remaining()
                self._committing = True
            self._profile.publish()
            return {"state": "ready"}
        except _ERRORS as error:
            if self._committing:
                raise RefreshUnknown("login_unconfirmed") from None
            # Staging is disposable until publish. A failed CLI process
            # cannot have replaced the active registration.
            if self._cancelled.is_set():
                raise AuthRequired("login_cancelled") from None
            if isinstance(error, TimeoutError):
                raise AuthRequired("login_callback_timeout") from None
            raise AuthRequired("login_authorization_failed") from None
        finally:
            self.close()

    def cancel(self):
        with self._commit_lock:
            if self._committing:
                return False
            self._cancelled.set()
            return True

    def close(self):
        try:
            if self._client is not None:
                self._client.close()
        finally:
            self._profile.close()


class CodingAccess(_MemberModelPolicy):
    """An account grants access only through its own isolated official client."""

    _credential_ref = "reef-coding-cli"

    def __init__(self, root, *, provider, executable, expected_ref, **options):
        super().__init__(model_factory=self._model, **options)
        self._provider, self._executable, self._expected_ref = provider, executable, expected_ref
        self._slug = CODING_PROVIDERS[provider].slug
        self._adapter = {GROK: GrokClient, KIMI_CODE: KimiClient}[provider]
        self._folder = root / self._slug if root is not None else None
        self.endpoint = CODING_PROVIDERS[provider].protocol

    def _profile(self, *, login=False):
        if not self._folder or not self._executable:
            raise AuthRequired("coding_cli_unavailable")
        return ClientProfile(self._folder, login=login, storage=self._adapter.folder)

    def _client(self, profile, deadline, interrupted):
        return self._adapter(self._executable, profile.home, deadline, interrupted)

    @contextmanager
    def _session(self, deadline, interrupted=lambda: False):
        with closing(self._profile()) as profile:
            with closing(self._client(profile, deadline, interrupted)) as client:
                yield client, profile

    def begin_login(self, *, allow_plaintext=False):
        if not allow_plaintext:
            raise AuthRequired("coding_cli_storage_consent_required")
        try:
            return _Login(self)
        except _ERRORS:
            raise AuthRequired("coding_cli_unavailable") from None

    def _verify(self, subject):
        if (not subject or any(type(part) is not str or not 1 <= len(part) <= 512
                               or not part.isprintable() or part != part.strip() for part in subject)):
            raise AuthRequired("coding_cli_login_required")
        identity = digest([self._slug, *subject])
        if self._expected_ref not in (None, self._slug + ":" + identity):
            raise AuthRequired("credential_subject_mismatch")
        return {"provider": self._slug, "account_identity": identity}

    def identity(self):
        try:
            with self._session(time.monotonic() + 25) as (client, _):
                return self._verify(client.subject())
        except _ERRORS:
            raise RefreshUnknown("coding_cli_status_unconfirmed") from None

    def status(self):
        # Even a CLI identity probe may rotate credentials. Read-only checks
        # observe just the last published home, never start a provider client.
        present = self._folder and self._executable and ClientProfile.saved(self._folder)
        return {"state": "ready" if present else "auth_required"}

    def refresh(self):
        try:
            with self._session(time.monotonic() + 25) as (client, _):
                self._verify(client.subject())
                if self._provider == KIMI_CODE:
                    return {"state": "ready", "eligible_models": client.models()[:32]}
        except AuthRequired:
            return {"state": "auth_required"}
        except _ERRORS:
            raise RefreshUnknown("coding_cli_status_unconfirmed") from None
        return {"state": "ready"}

    def logout(self):
        try:
            with self._session(time.monotonic() + 25) as (client, profile):
                client.logout()
                client.close()
                profile.discard()
        except AuthRequired as error:
            if str(error) != "coding_cli_login_required":
                raise
        except _ERRORS:
            raise RefreshUnknown("coding_cli_logout_unconfirmed") from None
        return {"state": "auth_required", "revoked": False}

    def _model(self):
        if not self._expected_ref:
            raise AuthRequired("coding_cli_login_required")
        return CodingCliModel(self._exchange, endpoint=self.endpoint, serialize=self._adapter.serialize)

    def _exchange(self, model, data, deadline, limit, interrupted, check):
        if not accepts_model(self._provider, model):
            raise ModelStepError("core_model_request_rejected")
        sent = False

        def dispatch():
            nonlocal sent
            check()
            client.response_clock = getattr(check, "response_clock", None)
            client.remaining()
            sent = True

        try:
            with self._session(deadline, interrupted) as (client, _):
                self._verify(client.subject())
                return client.step(model, data, limit, dispatch)
        except _ERRORS as error:
            ClientPreflightInterrupted.check(error, "coding_cli_unavailable", sent=sent, interrupted=interrupted)
            if interrupted():
                raise ModelStepError("model_interrupted", uncertain=sent) from None
            if not sent:
                raise ModelRequestBlocked("coding_cli_unavailable") from None
            raise ModelStepError("model_stream_unconfirmed", uncertain=True) from None
