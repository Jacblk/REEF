"""Owner-only reminder settings with an atomic, versioned configuration pointer."""

from ipaddress import ip_address
import json
import os
import re
import sys
from uuid import uuid4

from reef._foundation import canonical, safe_directory, trusted_ancestors
from .api_keys import _sync_directory
from .reminder_mailbox import (ReminderMailbox, ReminderMailboxError, _CONFIG_BYTES, _SECRET_BYTES,
                               _private_file, _read_private, _secret, _unique, _validate_config)


_REVISION = re.compile(r"[0-9a-f]{32}\Z")
_MANAGED = re.compile(r"[0-9a-f]{32}\.(smtp|imap|tmp)\Z")
_ERRORS = (OSError, ValueError, TypeError, RecursionError, ReminderMailboxError)


def _private_write(path, data, staged):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
        staged.append(path)
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def _hostname(value):
    if type(value) is not str or "%" in value:
        return False
    try:
        ip_address(value)
        return True
    except ValueError:
        return all(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", part)
                   for part in value.split("."))


def _prepare(configuration, revision):
    """The caller never selects a file. Rotate both secrets on every replacement."""
    fields = {"smtp", "sender_address", "recipient_address"}
    if type(configuration) is not dict or set(configuration) not in (fields, fields | {"imap"}):
        raise ValueError("Invalid mailbox settings")
    config = {"version": 1, **configuration}
    secrets = {}
    for name in ("smtp", "imap"):
        if name not in config:
            continue
        server = config[name]
        required = {"host", "port", "username", "security", "password"}
        if (type(server) is not dict or set(server) != required or not _hostname(server["host"])):
            raise ValueError("Invalid mail server")
        server = config[name] = dict(server)
        password = server.pop("password")
        if (type(password) is not str or not password or password.strip() != password
                or not password.isprintable() or len(password.encode("utf-8")) > _SECRET_BYTES):
            raise ValueError("Invalid mailbox secret")
        secrets[name] = password.encode("utf-8")
        server["password_file"] = revision + "." + name
    return _validate_config(config), secrets


class MailboxSettings:
    """Manage the service's private settings while its reminder gate is held."""

    def __init__(self, root):
        self.root = root
        self.folder = root / "reminder-mailbox"
        self.path = self.folder / "active.json"
        self.revision = None
        self.mailbox = None
        self.unavailable = False
        self.cleanup_pending = False

    def _check_folder(self):
        safe_directory(self.folder)
        if os.name == "posix":
            info = self.folder.stat()
            if info.st_uid != os.geteuid() or info.st_mode & 0o077:
                raise PermissionError("Mailbox storage must be private")
        if sys.platform == "linux":
            trusted_ancestors(self.folder)

    def _read(self):
        if not os.path.lexists(self.folder):
            return None, None
        self._check_folder()
        if not os.path.lexists(self.path):
            return None, None
        state = json.loads(_read_private(self.path, _CONFIG_BYTES).decode("ascii"), object_pairs_hook=_unique)
        if (type(state) is not dict or set(state) != {"version", "revision", "configuration"}
                or type(state["version"]) is not int or state["version"] != 1
                or not _REVISION.fullmatch(state["revision"])):
            raise ValueError("Invalid mailbox settings")
        return state["revision"], state["configuration"]

    def _adapter(self, revision, config):
        if config is None:
            return None
        config = _validate_config(config)
        for name in ("smtp", "imap"):
            if name in config:
                expected = revision + "." + name
                if config[name]["password_file"] != expected or not _hostname(config[name]["host"]):
                    raise ValueError("Invalid managed mail server")
                path = self.folder / expected
                _secret(path)
                config[name]["password_file"] = str(path)
        return ReminderMailbox(config, state_root=self.root)

    def load(self):
        try:
            self.revision, config = self._read()
            self.mailbox = self._adapter(self.revision, config)
            if self.revision is not None:
                self._cleanup()
        except _ERRORS:
            # Leave damaged or redirected storage untouched. Keep other Core
            # controls available and refuse all changes until storage is repaired.
            self.unavailable = True
            self.mailbox = None

    def _cleanup(self):
        self.cleanup_pending = False
        try:
            # Do not drop an old secret until the new pointer is durable.
            _sync_directory(self.folder)
            _sync_directory(self.root)
            for item in self.folder.iterdir():
                if _MANAGED.fullmatch(item.name) and item.stem != self.revision:
                    _private_file(item, _CONFIG_BYTES).unlink()
            _sync_directory(self.folder)
        except _ERRORS:
            self.cleanup_pending = True

    def status(self):
        return {"source": "desktop" if self.mailbox else "none", "revision": self.revision,
                "configured": self.mailbox is not None, "imap": bool(self.mailbox and self.mailbox.has_imap),
                "cleanup_pending": self.cleanup_pending}

    def replace(self, expected_revision, *, configuration=None):
        if self.unavailable:
            return "mailbox_storage_unavailable"
        if expected_revision != self.revision:
            return "stale_mailbox_configuration"
        revision = uuid4().hex
        try:
            config, secrets = _prepare(configuration, revision) if configuration is not None else (None, {})
            data = canonical({"version": 1, "revision": revision, "configuration": config}).encode("ascii")
            if len(data) > _CONFIG_BYTES:
                return "invalid_mailbox_configuration"
        except _ERRORS:
            return "invalid_mailbox_configuration"

        staged = []
        try:
            if self._read()[0] != expected_revision:
                return "stale_mailbox_configuration"
            self.folder.mkdir(mode=0o700, exist_ok=True)
            self._check_folder()
            for name, secret in secrets.items():
                path = self.folder / config[name]["password_file"]
                _private_write(path, secret, staged)
            mailbox = self._adapter(revision, config)
            temporary = self.folder / (revision + ".tmp")
            _private_write(temporary, data, staged)
            _sync_directory(self.folder)
            os.replace(temporary, self.path)
        except _ERRORS:
            for path in staged:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    self.cleanup_pending = True
            return "mailbox_storage_unavailable"

        self.revision, self.mailbox = revision, mailbox
        self._cleanup()
        return None
