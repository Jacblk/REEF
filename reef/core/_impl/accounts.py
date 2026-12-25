"""Private OAuth account registrations and durable member binding intents.

The caller serializes mutations with Core's configuration lock. Reads are atomic
file snapshots and neither open OAuth profiles nor contact a provider.
An empty registry is valid: API-key and local loopback deployments do not need
any OAuth account registrations.
"""

from contextlib import contextmanager
import heapq
import json
import os
import re
import sqlite3
import stat as mode
import time
import zlib
from uuid import uuid4

from .routes import SUBSCRIPTION_PROVIDERS
from reef._foundation import canonical, check_sqlite_sidecars, digest, safe_directory, sqlite_busy_timeout
from .control_storage import RESERVE, headroom


def replace_metadata(source, destination):
    """Atomically publish Core metadata after short Windows read handles close.

    The caller still holds the configuration writer lock. Only a Windows access
    or sharing denial is retried, for at most half a second; no effect is replayed.
    """
    deadline = time.monotonic() + .5
    while True:
        try:
            os.replace(source, destination)
            return
        except PermissionError as error:
            if os.name != "nt" or getattr(error, "winerror", None) not in {5, 32} or time.monotonic() >= deadline:
                raise
            time.sleep(.01)


def identifier(value):
    if type(value) is not str or re.fullmatch(r"[0-9a-f]{32}", value) is None:
        raise ValueError("A stable account or operation identifier is required")
    return value


def reply(status, result=None, reason=None):
    return {"status": status, "result": result, "reason": reason, "operation": None}


def account_directory(root, account_id, *, owner_human_id=None):
    """Create each credential-directory component with private permissions."""
    identifier(account_id)
    if owner_human_id is not None:
        identifier(owner_human_id)
        parts = (root / "humans", root / "humans" / owner_human_id,
                 root / "humans" / owner_human_id / "accounts",
                 root / "humans" / owner_human_id / "accounts" / account_id)
    else:
        parts = (root / "accounts", root / "accounts" / account_id)
    for path in parts:
        path.mkdir(mode=0o700, exist_ok=True)
        safe_directory(path)
        if os.name == "posix":
            observed = path.stat()
            if observed.st_uid != os.geteuid() or observed.st_mode & 0o077:
                raise PermissionError("Account credential directories must be private")
    return path


class AccountStore:
    def __init__(self, root):
        self.root, self.path = root, root / "accounts.json"
        self.archive = root / "account-history.sqlite3"

    def can_admit(self, value):
        # Allow room for migrating previously published history and replacing
        # the live file for both intent and settlement. Recovery bypasses this gate.
        size = len(canonical(value))
        pending = sum(item["state"] == "pending" for item in value["bindings"].values())
        reserve = RESERVE + 2 * size + 65536 * (pending + 1)
        return not headroom(self.root, reserve=reserve)["admission_closed"]

    @contextmanager
    def _history(self, expected, *, create=False):
        if create and expected is None:
            try:
                fd = os.open(self.archive, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                pass
            else:
                os.close(fd)
        info = self.archive.lstat()
        if (not mode.S_ISREG(info.st_mode) or info.st_nlink != 1 or os.name == "posix"
                and (info.st_uid != os.geteuid() or info.st_mode & 0o077)):
            raise PermissionError("Invalid account history storage")
        check_sqlite_sidecars(self.archive)
        db = sqlite3.connect(self.archive.as_uri() + "?mode=rw", uri=True, timeout=sqlite_busy_timeout(5))
        try:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE" if create else "BEGIN")
            if create and expected is None:
                db.execute("CREATE TABLE IF NOT EXISTS archive (id TEXT PRIMARY KEY)")
                db.execute("CREATE TABLE IF NOT EXISTS settled (operation_id TEXT PRIMARY KEY, receipt BLOB NOT NULL)")
                db.execute("CREATE TABLE IF NOT EXISTS legacy (entry_hash TEXT PRIMARY KEY, entry BLOB NOT NULL)")
                if not db.execute("SELECT 1 FROM archive").fetchone():
                    db.execute("INSERT INTO archive VALUES (?)", (uuid4().hex,))
            identity, = db.execute("SELECT id FROM archive").fetchall()
            archive_id = identifier(identity[0])
            if expected is not None and expected != archive_id:
                raise ValueError("Account history identity mismatch")
            yield db, archive_id
            db.commit()
        finally:
            db.close()

    @staticmethod
    def _unpack(raw):
        return json.loads(zlib.decompress(raw))

    def operations(self, value):
        """Stream receipts, folding duplicates left by a crash before metadata replacement."""
        live = sorted(value["receipts"].items())
        if not value.get("archive_id"):
            yield from live
            return
        with self._history(value["archive_id"]) as (db, _):
            history = ((op, self._unpack(raw)) for op, raw in
                       db.execute("SELECT operation_id,receipt FROM settled ORDER BY operation_id"))
            prior = None
            for item in heapq.merge(live, history, key=lambda pair: pair[0]):
                if prior and prior[0] == item[0]:
                    if prior != item:
                        raise ValueError("Conflicting account receipts")
                    continue
                prior = item
                yield item

    def _archive(self, current, value):
        # Archive only already-published receipts. A crash cannot publish a
        # success for an intent that never made it into the live registry.
        complete = {op: item for op, item in current["receipts"].items()
                    if item["response"]["status"] in {"known", "rejected"}}
        if not complete and not current["history"]:
            return value
        with self._history(current.get("archive_id"), create=True) as (db, archive_id):
            for op, item in complete.items():
                raw = zlib.compress(canonical(item).encode("ascii"))
                if not db.execute("INSERT OR IGNORE INTO settled VALUES (?,?)", (op, raw)).rowcount:
                    old = db.execute("SELECT receipt FROM settled WHERE operation_id=?", (op,)).fetchone()
                    if self._unpack(old[0]) != item:
                        raise ValueError("Conflicting archived operation")
            for entry in current["history"]:
                db.execute("INSERT OR IGNORE INTO legacy VALUES (?,?)",
                           (digest(entry), zlib.compress(canonical(entry).encode("ascii"))))
        return {**value, "version": 2, "archive_id": archive_id, "history": [],
                "receipts": {op: item for op, item in value["receipts"].items() if op not in complete}}

    def read(self):
        if self.path.is_symlink():
            raise PermissionError("Redirected account registry")
        if not self.path.exists():
            if os.path.lexists(self.archive):
                raise ValueError("Live account registry unavailable")
            return {"version": 1, "accounts": {}, "bindings": {}, "receipts": {}, "history": []}
        stat = self.path.stat()
        if stat.st_nlink != 1 or not mode.S_ISREG(stat.st_mode):
            raise PermissionError("Invalid account registry")
        if os.name == "posix" and (stat.st_uid != os.geteuid() or stat.st_mode & 0o077):
            raise PermissionError("Account registry must be private")
        value = json.loads(self.path.read_text(encoding="ascii"))
        if (type(value) is not dict or type(value.get("version")) is not int or value["version"] not in (1, 2)
                or any(type(value.get(key)) is not dict for key in ("accounts", "bindings", "receipts"))
                or type(value.get("history")) is not list):
            raise ValueError("Invalid account registry")
        if value["version"] == 2:
            identifier(value.get("archive_id"))
            if not self.archive.exists():
                raise ValueError("Account history unavailable")
        for account_id, account in value["accounts"].items():
            identifier(account_id)
            if (type(account) is not dict or account.get("account_id") != account_id
                    or type(account.get("alias")) is not str or not 1 <= len(account["alias"]) <= 80
                    or not account["alias"].isprintable() or account["alias"] != account["alias"].strip()
                    or type(account.get("provider", "OpenAI")) is not str
                    or account.get("provider", "OpenAI") not in SUBSCRIPTION_PROVIDERS
                    or account.get("state") not in {"unverified", "verified"}
                    or account.get("canonical_account_id") not in value["accounts"]):
                raise ValueError("Invalid account registration")
            if "owner_human_id" in account:
                identifier(account["owner_human_id"])
            reference = account.get("account_ref")
            provider = account.get("provider", "OpenAI")
            # Historical OpenAI identities remain readable but never match a Codex route.
            prefix = "(?:openai|codex)" if provider == "OpenAI" else SUBSCRIPTION_PROVIDERS[provider]
            if (type(account.get("codex_linked", False)) is not bool
                    or account.get("codex_linked") and not str(reference).startswith("codex:")
                    or account["state"] == "unverified" and reference is not None
                    or account["state"] == "verified" and (type(reference) is not str
                    or re.fullmatch(prefix + r":[0-9a-f]{64}", reference) is None)):
                raise ValueError("Invalid verified account identity")
        for member_id, binding in value["bindings"].items():
            identifier(member_id)
            state = binding.get("state") if type(binding) is dict else None
            account_id = binding.get("account_id") if type(binding) is dict else None
            valid_target = ((state in {"bound", "pending"} and account_id in value["accounts"])
                            or (state in {"pending", "unbound"} and account_id is None))
            if (type(binding) is not dict or binding.get("member_id") != member_id
                    or not valid_target
                    or type(binding.get("version")) is not int or binding["version"] < 0
                    or state not in {"bound", "pending", "unbound"}):
                raise ValueError("Invalid member account binding")
            if state == "pending":
                identifier(binding.get("pending_operation_id"))
                if binding["pending_operation_id"] not in value["receipts"]:
                    raise ValueError("Missing account binding intent")
        for operation_id, receipt in value["receipts"].items():
            identifier(operation_id)
            if (type(receipt) is not dict or type(receipt.get("hash")) is not str
                    or re.fullmatch(r"[0-9a-f]{64}", receipt["hash"]) is None
                    or type(receipt.get("response")) is not dict
                    or receipt["response"].get("status") not in {"known", "unknown", "rejected"}):
                raise ValueError("Invalid account operation receipt")
        return value

    def write(self, value):
        value = self._archive(self.read(), value)
        data = (canonical(value) + "\n").encode("ascii")
        temporary = self.root / (".accounts-" + uuid4().hex)
        try:
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            replace_metadata(temporary, self.path)
            if os.name == "posix":
                fd = os.open(self.root, os.O_RDONLY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
        finally:
            temporary.unlink(missing_ok=True)

    def receipt(self, value, operation_id, arguments=None):
        identifier(operation_id)
        prior = value["receipts"].get(operation_id)
        if prior is None and value.get("archive_id"):
            with self._history(value["archive_id"]) as (db, _):
                row = db.execute("SELECT receipt FROM settled WHERE operation_id=?", (operation_id,)).fetchone()
                prior = self._unpack(row[0]) if row else None
        if prior is None:
            return None
        if arguments is not None and prior["hash"] != digest(arguments):
            return reply("rejected", reason="operation_conflict")
        return prior["response"]

    @staticmethod
    def record(value, operation_id, arguments, response):
        value["receipts"][identifier(operation_id)] = {"hash": digest(arguments), "response": response}

    @staticmethod
    def account(value, account_id):
        account = value["accounts"].get(identifier(account_id))
        if account is None:
            raise PermissionError("Registered account unavailable")
        return dict(account)

    @classmethod
    def binding(cls, value, member_id):
        binding = value["bindings"].get(member_id)
        if binding is None:
            return {"member_id": member_id, "account_id": None, "account_ref": None,
                    "version": 0, "state": "unbound"}
        if binding["account_id"] is None:
            return {**binding, "account_ref": None}
        account = cls.account(value, binding["account_id"])
        return {**binding, "account_ref": account["account_ref"]}
