"""Credential references and explicitly invoked authentication strategies.

Load/save/login/refresh are trusted, injected callbacks. OAuth callbacks must
validate the provider identity and granted scopes before returning a token set.
The save callback must atomically replace its protected credential record.
Neither status nor acquire performs login, refresh, or a provider request.
"""

from dataclasses import dataclass, field
from contextlib import nullcontext
import re
import threading
import time

from reef.capabilities.contracts import json_copy


class AuthRequired(Exception):
    """A matching, currently usable credential is unavailable."""


class RefreshUnknown(Exception):
    """Credential evidence is uncertain; repeating a token exchange is unsafe."""


@dataclass(frozen=True)
class CredentialLease:
    access_token: str = field(repr=False)
    auth_method: str
    subject: str | None = field(default=None, repr=False)
    expires_ns: int | None = field(default=None, repr=False)


@dataclass
class _Registration:
    method: str
    load: object = field(repr=False)
    save: object = field(default=None, repr=False)
    refresh: object = field(default=None, repr=False)
    login: object = field(default=None, repr=False)
    subject: str | None = field(default=None, repr=False)
    lock: object = field(default_factory=threading.RLock, repr=False)
    uncertain: bool = False
    refresh_lock: object = field(default=None, repr=False)


def _token(value):
    if type(value) is not str or re.fullmatch(r"[\x21-\x7e]{1,16384}", value) is None:
        raise AuthRequired("credential_invalid")
    return value


class CredentialBroker:
    """Registered API and OAuth strategies have equal standing, without vendor routing."""

    def __init__(self, *, clock=time.time_ns, refresh_window_seconds=30):
        if not callable(clock) or type(refresh_window_seconds) is not int or not 0 <= refresh_window_seconds <= 300:
            raise ValueError("Invalid credential broker configuration")
        self.clock = clock
        self.refresh_window_ns = refresh_window_seconds * 1_000_000_000
        self._registrations = {}

    def _register(self, reference, registration):
        if (type(reference) is not str or not reference or len(reference) > 200
                or not reference.isprintable() or reference in self._registrations):
            raise ValueError("Invalid or duplicate credential reference")
        self._registrations[reference] = registration

    def register_api(self, reference, load_token):
        if not callable(load_token):
            raise ValueError("API credentials need a trusted loader")
        self._register(reference, _Registration("api_credentials", load_token))

    def register_oauth(self, reference, *, load, save, refresh, login=None, expected_subject, refresh_lock=None):
        if (not all(callable(value) for value in (load, save, refresh))
                or login is not None and not callable(login)
                or refresh_lock is not None and not callable(refresh_lock)
                or type(expected_subject) is not str or not expected_subject or len(expected_subject) > 512):
            raise ValueError("OAuth requires protected storage, refresh, and a pinned subject")
        self._register(reference, _Registration("oauth", load, save, refresh, login, expected_subject,
                                               refresh_lock=refresh_lock))

    def _entry(self, reference):
        entry = self._registrations.get(reference)
        if entry is None:
            raise AuthRequired("credential_not_registered")
        return entry

    def _load(self, entry):
        if entry.uncertain:
            raise RefreshUnknown("credential_exchange_unconfirmed")
        try:
            value = entry.load()
        except Exception:
            if entry.method == "api_credentials":
                # Key lookup precedes dispatch and never rotates credentials.
                raise AuthRequired("credential_storage_unavailable") from None
            raise RefreshUnknown("credential_storage_unavailable") from None
        if value is None:
            raise AuthRequired("credential_missing")
        if entry.method == "api_credentials":
            return _token(value)
        try:
            value = json_copy(value, 65536)
            if type(value) is not dict:
                raise AuthRequired("credential_invalid")
            if value.get("reef_refresh_state") == "pending":
                raise RefreshUnknown("credential_exchange_unconfirmed")
            self._oauth_value(entry, value)
        except (ValueError, TypeError, RecursionError):
            raise AuthRequired("credential_invalid") from None
        return value

    def _oauth_value(self, entry, value):
        if type(value) is not dict or value.get("subject") != entry.subject:
            raise AuthRequired("credential_subject_mismatch")
        _token(value.get("access_token"))
        _token(value.get("refresh_token"))
        if type(value.get("expires_ns")) is not int or not 0 < value["expires_ns"] < 2 ** 63:
            raise AuthRequired("credential_expiry_invalid")

    def acquire(self, reference, auth_method):
        """Return a repr-redacted lease only to trusted protocol adapters."""
        entry = self._entry(reference)
        if entry.method != auth_method:
            raise AuthRequired("credential_method_mismatch")
        with entry.lock:
            value = self._load(entry)
            if entry.method == "api_credentials":
                return CredentialLease(value, entry.method)
            if self.clock() >= value["expires_ns"]:
                raise AuthRequired("credential_expired")
            return CredentialLease(value["access_token"], entry.method, entry.subject, value["expires_ns"])

    def status(self, reference):
        """Inspect the selected registration without making a renewable session advance."""
        try:
            entry = self._entry(reference)
            self.acquire(reference, entry.method)
            return {"state": "ready", "auth_method": entry.method}
        except AuthRequired as error:
            return {"state": "auth_required", "auth_method": self._registrations.get(reference).method
                    if reference in self._registrations else None, "reason": str(error)}
        except RefreshUnknown as error:
            return {"state": "unknown", "auth_method": self._registrations[reference].method, "reason": str(error)}

    def refresh(self, reference):
        """Explicitly renew near expiry once, with a durable uncertain-exchange marker.

        One broker owns a registration. A shared store supplies a refresh_lock
        context factory to serialize the entire exchange across processes.
        """
        entry = self._entry(reference)
        if entry.method != "oauth":
            raise ValueError("The selected strategy has no refresh operation")
        with entry.lock, entry.refresh_lock() if entry.refresh_lock else nullcontext():
            try:
                old = self._load(entry)
                if old["expires_ns"] > self.clock() + self.refresh_window_ns:
                    return self.status(reference)
                pending = {**old, "reef_refresh_state": "pending"}
                # Persist uncertainty before any potentially rotating network call.
                entry.save(json_copy(pending, 65536))
                replacement = json_copy(entry.refresh(json_copy(old, 65536)), 65536)
                self._oauth_value(entry, replacement)
                if replacement["expires_ns"] <= self.clock():
                    raise AuthRequired("replacement_credential_expired")
                replacement.pop("reef_refresh_state", None)
                entry.save(replacement)
                return self.status(reference)
            except (AuthRequired, RefreshUnknown):
                return self.status(reference)
            except Exception:
                entry.uncertain = True
                return {"state": "unknown", "auth_method": "oauth", "reason": "credential_exchange_unconfirmed"}

    def login(self, reference):
        """Run one explicit host-owned sign-in ceremony; never select another subject."""
        entry = self._entry(reference)
        if entry.method != "oauth" or entry.login is None:
            raise ValueError("The selected strategy has no login operation")
        with entry.lock:
            try:
                candidate = json_copy(entry.login(), 65536)
                self._oauth_value(entry, candidate)
                if candidate["expires_ns"] <= self.clock():
                    raise AuthRequired("replacement_credential_expired")
                candidate.pop("reef_refresh_state", None)
            except AuthRequired:
                return {"state": "auth_required", "auth_method": "oauth", "reason": "login_credential_rejected"}
            except Exception:
                return {"state": "unknown", "auth_method": "oauth", "reason": "login_unconfirmed"}
            try:
                entry.save(candidate)
            except Exception:
                entry.uncertain = True
                return {"state": "unknown", "auth_method": "oauth", "reason": "credential_storage_unavailable"}
            entry.uncertain = False
            return self.status(reference)
