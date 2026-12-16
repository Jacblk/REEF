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

from reef._foundation import digest, safe_directory
from .accounts import identifier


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
        self._refresh_lock = threading.Lock()
        self._refresh = set()
        self._external = {"state": "not_configured" if self.directory is None else "not_checked"}

    def status(self, subscriptions):
        # A manual link or disconnect can occur between worker scans. Project
        # the same local evidence the operator sees in this snapshot.
        external = self._external
        linked = [sample for sample in subscriptions if sample.get("linked")]
        if not linked or external["state"] == "unavailable":
            return dict(external)
        return self._counts(external.get("checked", 0) + len(linked),
                            external.get("unavailable", 0) + sum(not sample["eligible"] for sample in linked))

    @staticmethod
    def _counts(checked, unavailable):
        return {"state": "partial" if unavailable else "checked",
                "checked": checked, "unavailable": unavailable}

    def start(self):
        if self.directory is not None or self.core._codex.enabled:
            self._stop.clear()
            self._worker = threading.Thread(target=self._run, name="reef-subscriptions", daemon=False)
            self._worker.start()

    def close(self):
        self._stop.set()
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
            sample = _read(self.directory, route, reference)
            ledger = self.core._resources
            tag = digest(["subscription_evidence", route, reference, sample])
            if registration is not None and self._samples.get(route) == tag:
                # An unchanged file cannot refresh a deadline or reverse newer evidence.
                return {"status": "known", "reason": None, "result": None}
            operation = ledger.fresh_id(tag[:32])
            outcome = self.core.observe_resources(route, sample, operation)
            if outcome["status"] == "known":
                # Look at the current route, even on a replay of an old file.
                current = ledger.observation(reference, route)
                reason = ledger.provider_reason(current)
                if registration is not None:
                    self._samples[route] = tag
                return {"status": "known", "reason": reason, "result": {
                    "account_id": route, "observed_at_ns": current["observed_at_ns"],
                    "expires_at_ns": current["expires_at_ns"], "renewal_due": current["renewal_due"],
                    "eligible": reason is None}}
            return {"status": outcome["status"], "result": None, "reason": outcome["reason"]}
        except (KeyError, ValueError, TypeError, OverflowError, OSError, RecursionError, sqlite3.Error):
            return {"status": "rejected", "result": None, "reason": "subscription_evidence_unavailable"}

    def request_refresh(self, route):
        """Coalesce local outages without running the CLI under the service lock."""
        with self._refresh_lock:
            self._refresh.add(route)

    def _run(self):
        while not self._stop.is_set():
            try:
                accounts = self.core._accounts.read()["accounts"]
                with self._refresh_lock:
                    requested, self._refresh = self._refresh, set()
                checked = unavailable = 0
                for route, account in accounts.items():
                    if self._stop.is_set():
                        return
                    if self.core._codex.applies(account):
                        if account.get("codex_linked") and self.core._codex.available:
                            if route in requested or self.core._codex.summary(account).get("renewal_due", True):
                                self.check(route, account)
                        continue
                    if self.directory is not None and account["state"] == "verified":
                        result = self.check(route, account)
                        checked += 1
                        unavailable += result["status"] != "known"
                self._external = self._counts(checked, unavailable) if self.directory else {"state": "not_configured"}
            except (OSError, ValueError, sqlite3.Error):
                self._external = {"state": "unavailable"}
            self._stop.wait(5)
