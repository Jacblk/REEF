"""Refresh linked Codex accounts via the CLI and other providers via a private feed.

Only the service owner chooses the evidence directory. A client may request
a check but cannot supply a path, identity, observation or extended deadline.
"""

import json
import os
from pathlib import Path
import sqlite3
import stat
import threading
import time

from reef._foundation import digest, safe_directory
from .accounts import identifier
from .routes import CODING_PROVIDERS, COPILOT, SUBSCRIPTION_PROVIDERS


# Version the contract independently of the installed binary. Reference
# releases document the supported protocol shape, never an installation check.
_REFERENCE = {"OpenAI": "0.179.0-alpha.3", COPILOT: "2.0.6", "Grok": "1.0.112", "Kimi-Code": "2.10.0"}


def _private(info, *, directory=False):
    if (not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
            or os.name == "posix" and (info.st_uid != os.geteuid() or info.st_mode & 0o077)):
        raise PermissionError("Private subscription evidence required")


def _unique(fields):
    result = dict(fields)
    if len(result) != len(fields):
        raise ValueError("Ambiguous subscription evidence")
    return result


def _read(directory, route, reference):
    folder = safe_directory(directory)
    _private(folder.lstat(), directory=True)
    path = folder / (identifier(route) + ".json")
    original = path.lstat()
    _private(original)
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    with os.fdopen(fd, "rb") as stream:
        actual = os.fstat(fd)
        _private(actual)
        if not os.path.samestat(original, actual):
            raise PermissionError("Subscription evidence changed during open")
        data = stream.read(16385)
        if len(data) > 16384:
            raise ValueError("Expected a metadata record")
        record = json.loads(data.decode("utf-8"), object_pairs_hook=_unique)
    if (not reference or type(record) is not dict or set(record) != {"account_id", "account_ref", "observation"}
            or record["account_id"] != route or record["account_ref"] != reference):
        raise ValueError("Mismatched subscription evidence")
    return record["observation"]


class SubscriptionEvidence:
    def __init__(self, core, directory):
        self.core = core
        self.directory = Path(directory).absolute() if directory is not None else None
        self._stop = threading.Event()
        self._worker = None
        self._samples = {}
        self._refresh_lock = threading.Condition()
        self._refresh = {}
        self._failed = set()

    def routes(self):
        result = []
        for provider in SUBSCRIPTION_PROVIDERS:
            codex = self.core._codex.applies({"provider": provider})
            client = CODING_PROVIDERS.get(provider)
            result.append({"version": 1, "provider": provider,
                "protocol": client.protocol if client else "copilot-sdk" if provider == COPILOT else "codex-cli",
                "reference_version": _REFERENCE[provider],
                "renewal_owner": "core_service" if codex else "host_operator",
                "method": "codex_cli" if codex else "private_feed" if self.directory else "offline_import"})
        return result

    def status(self, accounts, observations):
        """Count only the reader's registrations, under the admission clock."""
        checked = unavailable = 0
        with self._refresh_lock:
            failed = self._failed.copy()
        for account in accounts:
            local = account.get("subscription")
            if local is not None:
                if not local["linked"]:
                    continue
                unavailable += not local["eligible"]
            else:
                if account.get("state") != "verified":
                    continue
                key = (account.get("account_ref"), account["account_id"])
                current = observations.get(key)
                unavailable += key in failed or self.core._resources.provider_reason(current) is not None
            checked += 1
        if not checked and self.directory is None:
            return {"state": "not_configured"}
        return {"state": "partial" if unavailable else "checked",
                "checked": checked, "unavailable": unavailable}

    def start(self):
        if self.directory is not None or self.core._codex.enabled:
            self._stop.clear()
            self._worker = threading.Thread(target=self._run, name="reef-subscriptions", daemon=False)
            self._worker.start()

    def close(self):
        with self._refresh_lock:
            self._stop.set()
            self._refresh_lock.notify_all()
        if self._worker is not None and self._worker.ident is not None:
            self._worker.join()

    def check(self, route, registration=None):
        try:
            store = self.core._accounts
            account = registration or store.account(store.read(), route)
            if self.core._codex.applies(account):
                return self.core._codex.check(route, interrupted=self._stop.is_set)
            if self.directory is None:
                return {"status": "rejected", "result": None, "reason": "subscription_source_not_configured"}
            reference = account["account_ref"]
            key = (reference, route)
            success = False
            try:
                sample = _read(self.directory, route, reference)
                ledger = self.core._resources
                tag = digest(["subscription_evidence", route, reference, sample])
                if registration is None or self._samples.get(route) != tag:
                    operation = ledger.fresh_id(tag[:32])
                    outcome = self.core.observe_resources(route, sample, operation, expected_account_ref=reference)
                    if outcome["status"] != "known":
                        return {"status": outcome["status"], "result": None, "reason": outcome["reason"]}
                    if registration is not None:
                        self._samples[route] = tag
                # An unchanged file cannot renew an old deadline or clear a
                # newer refusal. Report the current route, even on replay.
                current = ledger.observation(reference, route)
                reason = ledger.provider_reason(current)
                if not current:
                    return {"status": "rejected", "result": None, "reason": reason}
                success = True
                return {"status": "known", "reason": reason, "result": {
                    "account_id": route, "observed_at_ns": current["observed_at_ns"],
                    "expires_at_ns": current["expires_at_ns"], "renewal_due": current["renewal_due"],
                    "eligible": reason is None}}
            finally:
                with self._refresh_lock:
                    if success:
                        self._failed.discard(key)
                    else:
                        self._failed.add(key)
        except (KeyError, ValueError, TypeError, OverflowError, OSError, RecursionError, sqlite3.Error):
            return {"status": "rejected", "result": None, "reason": "subscription_evidence_unavailable"}

    def request_refresh(self, route):
        """Wake the reader and share one notification for this pending route."""
        with self._refresh_lock:
            if route not in self._refresh:
                self._refresh[route] = threading.Event()
                self._refresh_lock.notify()
            return self._refresh[route]

    def _run(self):
        next_scan = 0
        while True:
            with self._refresh_lock:
                self._refresh_lock.wait_for(lambda: self._stop.is_set() or self._refresh,
                                            max(0, next_scan - time.monotonic()))
                if self._stop.is_set():
                    return
                requested, self._refresh = self._refresh, {}
            periodic = time.monotonic() >= next_scan
            try:
                accounts = self.core._accounts.read()["accounts"]
                with self._refresh_lock:
                    self._failed.intersection_update((row.get("account_ref"), route)
                                                     for route, row in accounts.items())
                for route, account in accounts.items():
                    if self._stop.is_set():
                        return
                    if not periodic and route not in requested:
                        continue
                    if self.core._codex.applies(account):
                        if account.get("codex_linked") and self.core._codex.available:
                            if route in requested or self.core._codex.summary(account).get("renewal_due", True):
                                reply = self.check(route, account)
                                if (route in requested and reply["status"] == "known"
                                        and (reply.get("result") or {}).get("eligible") is True):
                                    requested[route].set()
                        continue
                    if periodic and self.directory is not None and account["state"] == "verified":
                        self.check(route, account)
            except (OSError, ValueError, sqlite3.Error):
                # Registration failures are reported by the account section.
                # Never project another reader's totals as a substitute.
                pass
            if periodic:
                next_scan = time.monotonic() + 5
