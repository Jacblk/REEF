"""Host-only one-time pads for individually erasable ordinary memory bodies.

A fresh random pad covers a body, its topics and member-supplied links.
An independent random HMAC key authenticates the complete envelope before any plaintext is used.
Keys are never derived from a profile, a record ID or another key.
"""

import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import stat

from reef._foundation import canonical, digest, safe_directory


def _sync(folder):
    if os.name == "posix":
        fd = os.open(folder, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _xor(content, pad):
    return bytes(a ^ b for a, b in zip(content, pad, strict=True))


def _tag(key, envelope):
    return hmac.digest(key[:32], canonical(envelope).encode("ascii"), "sha256").hex()


def _namespace(scope, member):
    # Keep the existing 64-hex locator format. The name is public metadata,
    # independent of the random pad and authentication key.
    return digest(["reef-revision-files-v1", scope, member])[:32]


class RevisionKeys:
    """A trusted live directory supplied by the host, never by a backup."""

    def __init__(self, directory, *, recovery_authority=None):
        self.directory = Path(directory).absolute()
        self.recovery_authority = recovery_authority

    def _directory(self):
        folder = safe_directory(self.directory)
        info = folder.stat()
        if os.name == "posix" and (info.st_uid != os.geteuid() or info.st_mode & 0o077):
            raise PermissionError("Memory keys require a private directory")
        return folder

    @staticmethod
    def prepare(record, *, scope=None):
        fields = dict(record)
        private = {name: fields.pop(name) for name in ("body", "topics", "influence") if name in fields}
        plaintext = json.dumps(private, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        key = secrets.token_bytes(32 + len(plaintext))
        fields["key_id"] = (_namespace(scope, record["member_id"]) + secrets.token_hex(16)
                            if scope is not None else secrets.token_hex(32))
        fields["ciphertext"] = base64.b64encode(_xor(plaintext, key[32:])).decode("ascii")
        return {**fields, "tag": _tag(key, fields)}, key

    def persist(self, pending):
        if not pending:
            return
        safe_directory(self.directory.parent)
        self.directory.mkdir(mode=0o700, exist_ok=True)
        folder = self._directory()
        created = []
        try:
            for identity, key in pending.items():
                if not re.fullmatch("[0-9a-f]{64}", identity):
                    raise ValueError("Invalid key identity")
                path = folder / identity
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                created.append(path)
                with os.fdopen(fd, "wb") as stream:
                    stream.write(key)
                    stream.flush()
                    os.fsync(stream.fileno())
            _sync(folder)
            _sync(folder.parent)
        except BaseException:
            for path in created:
                path.unlink(missing_ok=True)
            raise

    def _verified(self, envelope):
        fields = dict(envelope)
        identity = fields.get("key_id")
        tag = fields.pop("tag", None)
        if (type(identity) is not str or not re.fullmatch("[0-9a-f]{64}", identity)
                or type(tag) is not str or {"body", "topics", "influence"} & fields.keys()):
            raise ValueError("Invalid encrypted memory")
        path = self._directory() / identity
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or path.is_symlink()
                    or not 33 <= info.st_size <= 32768
                    or os.name == "posix" and (info.st_uid != os.geteuid() or info.st_mode & 0o077)):
                raise PermissionError("Invalid revision key custody")
            key = stream.read(32769)
        if not hmac.compare_digest(_tag(key, fields), tag):
            raise ValueError("Memory authentication failed")
        return path, fields, key

    def read(self, envelope):
        _, fields, key = self._verified(envelope)
        del fields["key_id"]
        ciphertext = base64.b64decode(fields.pop("ciphertext"), validate=True)
        private = json.loads(_xor(ciphertext, key[32:]).decode("utf-8"))
        revision = fields.pop("revision")
        if type(private) is not dict or set(private) - {"topics", "influence"} != {"body"}:
            raise ValueError("Invalid encrypted payload")
        fields.update(private)
        if not hmac.compare_digest(digest(fields), revision):
            raise ValueError("Memory revision changed")
        return {**fields, "revision": revision}

    def read_for_recovery(self, envelope):
        record = self.read(envelope)
        if not callable(self.recovery_authority) or self.recovery_authority(record) is not True:
            raise PermissionError("Current memory authority unavailable")
        return record

    def purge_uncommitted(self, scope, member):
        """Sweep only this owner's remaining files under the store write lock.

        A crash can leave a synced file without a committed row. Legacy
        locators have no namespace and still require their original evidence.
        """
        try:
            self.directory.lstat()
        except FileNotFoundError:
            return
        folder = self._directory()
        name = re.compile(_namespace(scope, member) + "[0-9a-f]{32}")
        for path in folder.iterdir():
            if name.fullmatch(path.name):
                info = path.lstat()
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise PermissionError("Unexpected revision file")
                path.unlink()
        _sync(folder)
        if any(name.fullmatch(path.name) for path in folder.iterdir()):
            raise OSError("Uncommitted key removal could not be verified")

    def remove_revision(self, envelope):
        """Verify the envelope before erasing its key. A prior unlink is resumable."""
        try:
            self._verified(envelope)
        except FileNotFoundError:
            # The preceding attempt may have stopped before the directory sync.
            _sync(self._directory())
            return
        self.finish_removal(envelope["key_id"])

    def finish_removal(self, identity):
        """Resume only after an authenticated, member-confirmed durable intent."""
        if not re.fullmatch("[0-9a-f]{64}", identity):
            raise ValueError("Invalid key identity")
        path = self._directory() / identity
        path.unlink(missing_ok=True)
        _sync(self.directory)
        if os.path.lexists(path):
            raise OSError("Memory key removal could not be verified")
