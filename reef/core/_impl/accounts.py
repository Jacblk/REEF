"""Private OAuth account registrations and durable member binding intents.

The caller serializes mutations with Core's configuration lock. Reads are atomic
file snapshots and neither open OAuth profiles nor contact a provider.
An empty registry is valid: API-key and local loopback deployments do not need
any OAuth account registrations.
"""

import json
import os
import re
import time
from uuid import uuid4

from reef._foundation import canonical, digest, safe_directory


MAX_BYTES = 2097152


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


def account_directory(root, account_id):
    """Create each credential-directory component with private permissions."""
    identifier(account_id)
    for path in (root / "accounts", root / "accounts" / account_id):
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

    def read(self):
        if self.path.is_symlink():
            raise PermissionError("Redirected account registry")
        if not self.path.exists():
            return {"version": 1, "accounts": {}, "bindings": {}, "receipts": {}, "history": []}
        stat = self.path.stat()
        if stat.st_nlink != 1 or stat.st_size > MAX_BYTES:
            raise PermissionError("Invalid account registry")
        if os.name == "posix" and (stat.st_uid != os.geteuid() or stat.st_mode & 0o077):
            raise PermissionError("Account registry must be private")
        value = json.loads(self.path.read_text(encoding="ascii"))
        if (type(value) is not dict or type(value.get("version")) is not int or value["version"] != 1
                or any(type(value.get(key)) is not dict for key in ("accounts", "bindings", "receipts"))
                or type(value.get("history")) is not list
                or not 0 <= len(value["accounts"]) <= 128):
            raise ValueError("Invalid account registry")
        for account_id, account in value["accounts"].items():
            identifier(account_id)
            if (type(account) is not dict or account.get("account_id") != account_id
                    or type(account.get("alias")) is not str or not 1 <= len(account["alias"]) <= 80
                    or not account["alias"].isprintable() or account["alias"] != account["alias"].strip()
                    or account.get("state") not in {"unverified", "verified"}
                    or account.get("canonical_account_id") not in value["accounts"]):
                raise ValueError("Invalid account registration")
            reference = account.get("account_ref")
            if (account["state"] == "unverified" and reference is not None
                    or account["state"] == "verified" and (type(reference) is not str
                    or re.fullmatch(r"openai:[0-9a-f]{64}", reference) is None)):
                raise ValueError("Invalid verified account identity")
        for member_id, binding in value["bindings"].items():
            identifier(member_id)
            state = binding.get("state") if type(binding) is dict else None
            account_id = binding.get("account_id") if type(binding) is dict else None
            valid_target = (account_id in value["accounts"]
                            or (state == "pending" and account_id is None))
            if (type(binding) is not dict or binding.get("member_id") != member_id
                    or not valid_target
                    or type(binding.get("version")) is not int or binding["version"] < 0
                    or state not in {"bound", "pending"}):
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
        self.read()
        data = (canonical(value) + "\n").encode("ascii")
        if len(data) > MAX_BYTES:
            raise ValueError("Account registry capacity exceeded")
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

    @staticmethod
    def receipt(value, operation_id, arguments=None):
        identifier(operation_id)
        prior = value["receipts"].get(operation_id)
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
