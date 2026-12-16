"""Owner-only reminder settings with an atomic, versioned configuration pointer."""

from ipaddress import ip_address
import json
import os
import re
import shutil
import sys
import threading
from uuid import uuid4

from reef._foundation import canonical, safe_directory, trusted_ancestors
from .api_keys import _sync_directory
from .reminder_mailbox import (ReminderMailbox, ReminderMailboxError, _CONFIG_BYTES, _SECRET_BYTES,
                               _private_file, _read_private, _secret, _unique, _validate_config,
                               _validate_public_host)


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


def _prepare(configuration, revision, *, require_imap=False, allow_private_hosts=True):
    """The caller never selects a file. Rotate both secrets on every replacement."""
    fields = {"smtp", "sender_address", "recipient_address"}
    allowed_sets = (fields | {"imap"},) if require_imap else (fields, fields | {"imap"})
    if type(configuration) is not dict or set(configuration) not in allowed_sets:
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
        if not allow_private_hosts:
            _validate_public_host(server["host"], resolve=False)
        server = config[name] = dict(server)
        password = server.pop("password")
        if (type(password) is not str or not password or password.strip() != password
                or not password.isprintable() or len(password.encode("utf-8")) > _SECRET_BYTES):
            raise ValueError("Invalid mailbox secret")
        secrets[name] = password.encode("utf-8")
        server["password_file"] = revision + "." + name
    return _validate_config(config), secrets


class MailboxSettings:
    """Manage one human's private reminder settings while the reminder gate is held."""

    def __init__(self, root, *, human_id=None, require_imap=False, allow_private_hosts=True,
                 smtp_factory=None, imap_factory=None):
        self.root = root
        self.human_id = human_id
        self.require_imap = require_imap is True
        self.allow_private_hosts = allow_private_hosts is True
        self._smtp_factory = smtp_factory
        self._imap_factory = imap_factory
        if human_id is not None:
            if type(human_id) is not str or not _REVISION.fullmatch(human_id):
                raise ValueError("Invalid human identifier for mailbox")
            self._state_dir = root / "humans" / human_id
            self.folder = self._state_dir / "reminder-mailbox"
        else:
            self._state_dir = None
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
        if self.require_imap and "imap" not in config:
            raise ValueError("IMAP configuration is required")
        for name in ("smtp", "imap"):
            if name in config:
                expected = revision + "." + name
                if config[name]["password_file"] != expected or not _hostname(config[name]["host"]):
                    raise ValueError("Invalid managed mail server")
                if not self.allow_private_hosts:
                    _validate_public_host(config[name]["host"], resolve=False)
                path = self.folder / expected
                _secret(path)
                config[name]["password_file"] = str(path)
        return ReminderMailbox(
            config,
            state_root=self.root,
            state_dir=self._state_dir,
            owner_human_id=self.human_id,
            allow_private_hosts=self.allow_private_hosts,
            smtp_factory=self._smtp_factory,
            imap_factory=self._imap_factory,
        )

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
            _sync_directory(self.folder.parent)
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
            config, secrets = (
                _prepare(configuration, revision, require_imap=self.require_imap,
                         allow_private_hosts=self.allow_private_hosts)
                if configuration is not None else (None, {})
            )
            data = canonical({"version": 1, "revision": revision, "configuration": config}).encode("ascii")
            if len(data) > _CONFIG_BYTES:
                return "invalid_mailbox_configuration"
        except _ERRORS:
            return "invalid_mailbox_configuration"

        staged = []
        try:
            if self._read()[0] != expected_revision:
                return "stale_mailbox_configuration"
            if self._state_dir is not None:
                for parent in (self.root / "humans", self._state_dir):
                    parent.mkdir(mode=0o700, exist_ok=True)
                    safe_directory(parent)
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


class HumanMailboxManager:
    """Isolated per-human SMTP/IMAP reminder mailbox settings and lookup."""

    def __init__(self, root, *, admin_id, smtp_factory=None, imap_factory=None):
        self.root = root
        self.admin_id = admin_id
        self._smtp_factory = smtp_factory
        self._imap_factory = imap_factory
        self._lock = threading.RLock()
        self._entries = {}

    def settings_for(self, human_id):
        with self._lock:
            entry = self._entries.get(human_id)
            if entry is None:
                is_admin = human_id == self.admin_id
                entry = MailboxSettings(
                    self.root,
                    human_id=None if is_admin else human_id,
                    require_imap=not is_admin,
                    allow_private_hosts=is_admin,
                    smtp_factory=self._smtp_factory,
                    imap_factory=self._imap_factory,
                )
                entry.load()
                self._entries[human_id] = entry
            return entry

    def sender_for(self, human_id):
        entry = self.settings_for(human_id)
        return entry.mailbox

    def has_configured_mailbox(self, human_id):
        entry = self.settings_for(human_id)
        if entry.mailbox is None:
            return False
        if human_id != self.admin_id:
            return bool(entry.mailbox.has_imap)
        return True

    def purge(self, human_id):
        if type(human_id) is not str or _REVISION.fullmatch(human_id) is None:
            raise ValueError("Invalid human identifier")
        if human_id == self.admin_id:
            raise ValueError("Cannot purge permanent administrator mailbox")
        with self._lock:
            self._entries.pop(human_id, None)
            humans_root = self.root / "humans"
            if not os.path.lexists(humans_root):
                return
            safe_directory(humans_root)
            base = humans_root / human_id
            if not os.path.lexists(base):
                return
            if base.is_symlink() or base.resolve().parent != humans_root.resolve():
                raise PermissionError("Human mailbox base cannot be a symlink")
            folder = base / "reminder-mailbox"
            if os.path.lexists(folder):
                if folder.is_symlink() or folder.resolve().parent != base.resolve():
                    raise PermissionError("Reminder mailbox directory cannot be a symlink")
                shutil.rmtree(folder)
            state_file = base / "reminder_mailbox_state.json"
            if os.path.lexists(state_file):
                if state_file.is_symlink():
                    raise PermissionError("Reminder mailbox state cannot be a symlink")
                state_file.unlink()
