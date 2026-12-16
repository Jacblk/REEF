"""Private connection records. The bootstrap publishes a verified store exactly once."""

from contextlib import contextmanager
from copy import deepcopy
import json
import os
import re
import sqlite3
import stat
from uuid import uuid4

from reef._foundation import canonical, check_sqlite_sidecars, digest, safe_directory
from .accounts import identifier, replace_metadata


LEGACY = "reef-core-v1"
FORMAT = "reef-core-v2"
POLICIES = frozenset({"context_policies", "context_windows", "unresolved_context", "request_policies"})
_RECORDS = POLICIES | {"connections", "member_connections", "creation_intents", "binding_reservations",
                       "human_defaults"}
_INDEX = "connection_store"


def validate_routes(profile):
    """Verify reference integrity without opening credentials or contacting providers."""
    if any(type(profile[key]) is not dict for key in _RECORDS if key in profile):
        raise ValueError("Invalid Core connection section")
    connections = profile.get("connections", {})
    fields = {"provider", "model", "auth_method", "endpoint", "reasoning_effort", "protocol", "allow_env",
              "owner_human_id"}
    required = {"provider", "model", "auth_method", "endpoint"}
    for name, route in connections.items():
        if (type(name) is not str or re.fullmatch(r"[a-z][a-z0-9-]{0,63}", name) is None
                or type(route) is not dict or set(route) - fields or not required <= route.keys()
                or any(type(route[field]) is not str for field in route.keys() - {"allow_env"})
                or any(not route[field] for field in required - {"endpoint"})
                or type(route.get("allow_env", False)) is not bool):
            raise ValueError("Invalid stored connection")
        if "owner_human_id" in route:
            identifier(route["owner_human_id"])
    for human_id, route in profile.get("human_defaults", {}).items():
        identifier(human_id)
        if type(route) is not str or route not in connections:
            raise ValueError("Invalid human default model connection")
        if connections[route].get("owner_human_id") != human_id:
            raise ValueError("Human default connection owner mismatch")
    for member, route in profile.get("member_connections", {}).items():
        identifier(member)
        if type(route) is not str or route not in connections:
            raise ValueError("Member binding requires its original connection")
    intents = profile.get("creation_intents", {})
    for operation, intent in intents.items():
        identifier(operation)
        if (type(intent) is not dict or set(intent) != {"arguments_hash", "connection_id"}
                or type(intent["connection_id"]) is not str or intent["connection_id"] not in connections
                or type(intent["arguments_hash"]) is not str
                or re.fullmatch(r"[a-f0-9]{64}", intent["arguments_hash"]) is None):
            raise ValueError("Invalid member creation intent")
    for operation, route in profile.get("binding_reservations", {}).items():
        if operation not in intents or intents[operation]["connection_id"] != route:
            raise ValueError("Member binding reservation differs from its original intent")


def _private(path):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or path.resolve() != path
            or os.name == "posix" and (info.st_uid != os.geteuid() or info.st_mode & 0o077)):
        raise PermissionError("Core configuration must be an owner-private regular file")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _bootstrap(profile):
    return {k: v for k, v in profile.items() if k not in _RECORDS}


def _records(profile):
    return {k: profile[k] for k in _RECORDS if profile.get(k)}


def _location(root, bootstrap):
    return root / ("connections-" + identifier(bootstrap[_INDEX]) + ".sqlite")


def _fingerprint(path):
    version = _private(path)
    check_sqlite_sidecars(path)
    if any(os.path.lexists(str(path) + suffix) for suffix in ("-journal", "-wal", "-shm")):
        return None
    return version


@contextmanager
def _database(path, *, write=False):
    identity = _private(path)[:2]
    check_sqlite_sidecars(path)
    db = sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, isolation_level=None)
    try:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA synchronous=EXTRA")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield db
        if identity != _private(path)[:2]:
            raise PermissionError("Connection store was replaced")
        db.commit()
    finally:
        db.close()


def _checksum(records):
    # Connection listing promises registration order. Canonical JSON alone sorts keys.
    return digest([list(records.get("connections", {})), records])


def _read(db, bootstrap):
    row = db.execute("SELECT profile, store, checksum FROM identity WHERE singleton=1").fetchone()
    if row is None or row[:2] != (bootstrap["profile_id"], bootstrap[_INDEX]):
        raise PermissionError("Unexpected Core connection store")
    records = {}
    for section, key, value in db.execute("SELECT section, key, value FROM records ORDER BY position"):
        if section not in _RECORDS:
            raise ValueError("Unknown connection record")
        records.setdefault(section, {})[key] = json.loads(value)
    if _checksum(records) != row[2]:
        raise ValueError("Incomplete connection store")
    return records


def _commit(path, bootstrap, previous, records, validate):
    with _database(path, write=True) as db:
        if previous is None:
            db.execute("""CREATE TABLE identity (singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                        profile TEXT NOT NULL, store TEXT NOT NULL, checksum TEXT NOT NULL)""")
            db.execute("""CREATE TABLE records (position INTEGER PRIMARY KEY, section TEXT NOT NULL,
                        key TEXT NOT NULL, value TEXT NOT NULL, UNIQUE(section, key))""")
            db.execute("INSERT INTO identity VALUES(1,?,?,?)", (bootstrap["profile_id"], bootstrap[_INDEX], ""))
            previous = {}
        elif _read(db, bootstrap) != previous:
            raise PermissionError("Stale connection state")
        for section in _RECORDS:
            old, new = previous.get(section, {}), records.get(section, {})
            if old == new:
                continue
            db.executemany("DELETE FROM records WHERE section=? AND key=?",
                           ((section, key) for key in old.keys() - new.keys()))
            db.executemany("""INSERT INTO records(section,key,value) VALUES (?,?,?)
                           ON CONFLICT(section,key) DO UPDATE SET value=excluded.value""",
                           ((section, key, canonical(value)) for key, value in new.items()
                            if key not in old or value != old[key]))
        db.execute("UPDATE identity SET checksum=?", (_checksum(records),))
        # Read the staged rows through the startup reader before committing.
        staged = _read(db, bootstrap)
        if staged != records:
            raise ValueError("Connection state did not round trip")
        validate({**bootstrap, **staged})


def _sync(root):
    if os.name == "posix":
        fd = os.open(root, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _publish(root, bootstrap):
    temporary = root / (".configuration-" + uuid4().hex)
    encoded = (canonical(bootstrap) + "\n").encode("ascii")
    if len(encoded) > 65536:
        raise ValueError("Core bootstrap exceeds its budget")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        replace_metadata(temporary, root / "core.json")
        _sync(root)
    finally:
        temporary.unlink(missing_ok=True)


class ProfileStore:
    """Serialize writers with configuration.lock. Recheck the bootstrap on every delegation."""

    def __init__(self, root):
        self.root = root
        self._cache = None

    def read(self):
        root = safe_directory(self.root)
        if os.name == "posix" and (root.stat().st_uid != os.geteuid() or root.stat().st_mode & 0o077):
            raise PermissionError("Core state must be private to its operator")
        path = root / "core.json"
        if _private(path)[2] > 65536:
            raise ValueError("Invalid core profile")
        bootstrap = json.loads(path.read_text(encoding="ascii"))
        if bootstrap.get("format") == LEGACY and _INDEX not in bootstrap:
            from .context_policies import upgrade_legacy
            return upgrade_legacy(bootstrap)
        if (bootstrap.get("format") != FORMAT or _INDEX not in bootstrap
                or (_RECORDS | {"context_compaction", "context_compaction_overrides"}) & bootstrap.keys()):
            raise ValueError("Invalid Core configuration format")
        path = _location(root, bootstrap)
        before = _fingerprint(path)
        key = (bootstrap["profile_id"], bootstrap[_INDEX], before)
        cached = self._cache
        if before and cached and cached[0] == key:
            return {**bootstrap, **cached[1]}
        with _database(path) as db:
            records = _read(db, bootstrap)
        if before and before == _fingerprint(path):
            self._cache = key, records
        return {**bootstrap, **records}

    def open(self):
        # The public profile is a detached snapshot. Mutating it cannot change
        # the authority observation cached by read().
        return deepcopy(self.read())

    def save(self, original, updated, validate, *, migrate=False):
        bootstrap, records = _bootstrap(updated), _records(updated)
        initial = bootstrap["format"] == LEGACY and (migrate or records)
        if initial:
            bootstrap.update(format=FORMAT, connection_store=uuid4().hex)
        candidate = {**bootstrap, **records}
        validate(candidate)
        previous = _records(original)
        if initial:
            path = _location(self.root, bootstrap)
            anchor = self.root / "core.json"
            before = _private(anchor)
            os.close(os.open(path, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600))
            created = _private(path)[:2]
            try:
                _commit(path, bootstrap, None, records, validate)
                with _database(path) as db:
                    if _read(db, bootstrap) != records:
                        raise ValueError("Connection migration failed verification")
                _sync(self.root)
                _publish(self.root, bootstrap)
            except BaseException:
                # A failed fsync may follow a successful rename. Remove only
                # our own stage if the original bootstrap is provably unchanged.
                try:
                    if _private(anchor) == before and _private(path)[:2] == created:
                        path.unlink()
                except OSError:
                    pass
                raise
        elif previous != records:
            if _bootstrap(original) != bootstrap:
                raise ValueError("Separate connection and bootstrap changes are required")
            _commit(_location(self.root, bootstrap), bootstrap, previous, records, validate)
        elif bootstrap != _bootstrap(original):
            _publish(self.root, bootstrap)
        self._cache = None
        return self.open()
