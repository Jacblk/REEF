"""Private connection records. The bootstrap publishes a verified store exactly once."""

from contextlib import contextmanager
from copy import deepcopy
import json
import os
import re
from pathlib import Path
import sqlite3
import stat
from uuid import uuid4

from reef._foundation import canonical, check_sqlite_sidecars, digest, safe_directory, sqlite_busy_timeout
from reef.brains import ModelRequestPolicy
from .accounts import identifier, replace_metadata
from .recovery_io import _json as _strict_json


LEGACY = "reef-core-v1"
FORMAT = "reef-core-v2"
POLICIES = frozenset({"context_policies", "context_windows", "unresolved_context", "request_policies", "context_disabled"})
_RECORDS = POLICIES | {"connections", "member_connections", "creation_intents", "binding_reservations",
                       "human_defaults"}
_INDEX = "connection_store"


def validate_settings(profile):
    identifier(profile.get("profile_id"))
    for key in ("image", "kernel", "oauth_profile", "memory_root"):
        if key in profile:
            value = profile[key]
            if (type(value) is not str or "\0" in value or not Path(value).is_absolute()
                    or ".." in Path(value).parts or str(Path(value)) != value):
                raise ValueError("Invalid Core path")
    if "image" in profile or "image_sha256" in profile:
        if ("image" not in profile or type(profile.get("image_sha256")) is not str
                or re.fullmatch(r"[a-f0-9]{64}", profile["image_sha256"]) is None):
            raise ValueError("Missing Debian template binding")
    if "max_members" not in profile:
        raise ValueError("Missing enrollment setting")
    for key in ("max_members", "memory_slots"):
        if profile.get(key) is not None and (type(profile[key]) is not int or profile[key] < 1):
            raise ValueError("Invalid Core capacity")
    budgets = profile.get("budgets")
    if (type(budgets) is not dict or set(budgets) - {"max_total_tokens"} != {
            "timeout_seconds", "max_elapsed_seconds", "max_model_steps", "max_tool_calls"}):
        raise ValueError("Invalid core budgets")
    for value, low, high in ((profile.get("memory_mb"), 128, 16384),
            (profile.get("vcpus"), 1, 16), (profile.get("disk_mb"), 32, 1048576)):
        if type(value) is not int or not low <= value <= high:
            raise ValueError("Invalid core resource budget")
    if "max_total_tokens" in budgets and (type(budgets["max_total_tokens"]) is not int
            or not 1 <= budgets["max_total_tokens"] <= 10000000):
        raise ValueError("Invalid core resource budget")
    calls = budgets["max_tool_calls"]
    if calls is not None and (type(calls) is not int or calls < 1):
        raise ValueError("Invalid legacy tool count")
    steps = budgets["max_model_steps"]
    if steps is not None and (type(steps) is not int or not 1 <= steps <= 1000):
        raise ValueError("Invalid model-step budget")
    for key, maximum in (("timeout_seconds", 120), ("max_elapsed_seconds", 3600)):
        value = budgets[key]
        if key == "max_elapsed_seconds" and value is None:
            continue
        if type(value) not in (float, int) or not .1 <= value <= maximum:
            raise ValueError("Invalid core time budget")
    from .member_birth import validate_member_birth_settings
    validate_member_birth_settings(profile)


def validate_routes(profile):
    """Verify reference integrity without opening credentials or contacting providers."""
    if any(type(profile[key]) is not dict for key in _RECORDS if key in profile):
        raise ValueError("Invalid Core connection section")
    connections = profile.get("connections", {})
    fields = {"provider", "model", "auth_method", "endpoint", "reasoning_effort", "effort_mode", "protocol", "allow_env",
              "owner_human_id", "legacy_builtin", "credential_ref"}
    required = {"provider", "model", "auth_method", "endpoint"}
    for name, route in connections.items():
        if (type(name) is not str or re.fullmatch(r"[a-z][a-z0-9-]{0,63}", name) is None
                or type(route) is not dict or set(route) - fields or not required <= route.keys()
                or any(type(route[field]) is not str for field in route.keys() - {"allow_env", "legacy_builtin"})
                or any(not route[field] for field in required - {"endpoint"})
                or type(route.get("allow_env", False)) is not bool):
            raise ValueError("Invalid stored connection")
        if "effort_mode" in route and (route["effort_mode"] != "explicit" or route["auth_method"] == "oauth"
                                       or "reasoning_effort" not in route):
            raise ValueError("Invalid reasoning configuration")
        if "legacy_builtin" in route and not (name == "reef-core" and route.get("legacy_builtin") is True
                and route["provider"] == "OpenAI" and route["auth_method"] == "oauth" and route["endpoint"] == ""
                and set(route) == required | {"legacy_builtin"}):
            raise ValueError("Invalid legacy connection")
        if "owner_human_id" in route:
            identifier(route["owner_human_id"])
    for name, route in connections.items():
        if "credential_ref" not in route:
            continue
        ref = route["credential_ref"]
        if (ref == name or ref not in connections or "credential_ref" in connections[ref]
                or "legacy_builtin" in route):
            raise ValueError("Invalid connection credential reference")
        parent = connections[ref]
        if (parent.get("owner_human_id") != route.get("owner_human_id")
                or parent["provider"] != route["provider"]
                or parent["auth_method"] != route["auth_method"]
                or parent["endpoint"] != route["endpoint"]
                or parent.get("protocol") != route.get("protocol")
                or bool(parent.get("allow_env", False)) != bool(route.get("allow_env", False))):
            raise ValueError("Derived connection does not match its credential reference")
    if "default_connection" in profile and (
            type(profile["default_connection"]) is not str or profile["default_connection"] not in connections):
        raise ValueError("Invalid default model connection")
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


def validate_connections(profile):
    from . import context_policies
    validate_settings(profile)
    validate_routes(profile)
    context_policies.validate(profile)
    for key, entry in profile.get("request_policies", {}).items():
        if key not in profile.get("connections", {}) or type(entry) is not dict:
            raise ValueError("Invalid connection request policy")
        try:
            ModelRequestPolicy(**entry)
        except TypeError:
            raise ValueError("Invalid model request settings") from None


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
    db = sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=sqlite_busy_timeout(5))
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
        records.setdefault(section, {})[key] = _strict_json(value)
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


def _private_root(root):
    root = safe_directory(root)
    info = root.stat()
    if os.name == "posix" and (info.st_uid != os.geteuid() or info.st_mode & 0o077):
        raise PermissionError("Core state must be private to its operator")
    return root


def _private_file(info):
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or os.name == "posix" and (info.st_uid != os.geteuid() or info.st_mode & 0o077)):
        raise PermissionError("Invalid private Core metadata")


def _profile_bytes(root, name="core.json"):
    path = _private_root(root) / name
    _private_file(path.lstat())
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags | getattr(os, "O_BINARY", 0)), "rb") as stream:
        info = os.fstat(stream.fileno())
        _private_file(info)
        if info.st_size > 65536:
            raise ValueError("Core configuration exceeds its budget")
        raw = stream.read(65537)
        if len(raw) != info.st_size:
            raise PermissionError("Core configuration changed")
        return raw


def _decode_profile(raw):
    if len(raw) > 65536:
        raise ValueError("Core configuration exceeds its budget")
    try:
        profile = _strict_json(raw.decode("ascii"))
        json.dumps(profile, allow_nan=False)  # Catch exponent overflow as well.
    except RecursionError:
        raise ValueError("Invalid Core configuration") from None
    if type(profile) is not dict:
        raise ValueError("Invalid Core configuration")
    return profile


def _publish_profile(root, raw, *, expected=None, name="core.json"):
    """Under the writer lock, publish only over the exact bytes we validated."""
    path = root / name
    temporary = root / (".configuration-" + uuid4().hex)
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        if _profile_bytes(root, temporary.name) != raw:
            raise ValueError("Staged Core configuration differs")
        # A new private root or the exclusive writer lock owns this name.
        # Publish in one rename so even a crash cannot leave a second link.
        if expected is None:
            if os.path.lexists(path):
                raise FileExistsError("Profile destination already exists")
        elif _profile_bytes(root) != expected:
            raise PermissionError("Core configuration changed")
        replace_metadata(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    _sync(root)


def _publish(root, bootstrap, expected):
    raw = (canonical(bootstrap) + "\n").encode("ascii")
    if _decode_profile(raw) != bootstrap:
        raise ValueError("Core bootstrap did not round trip")
    _publish_profile(root, raw, expected=expected)


def inspect_records(root, bootstrap):
    """Offline reads neither create a database nor recover a hot journal."""
    path = _location(root, bootstrap)
    before = _fingerprint(path)
    if before is None:
        raise PermissionError("Connection store needs exclusive recovery")
    db = sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True, timeout=sqlite_busy_timeout(5))
    try:
        db.execute("PRAGMA trusted_schema=OFF")
        records = _read(db, bootstrap)
        if _fingerprint(path) != before:
            raise PermissionError("Connection store changed")
        return records
    finally:
        db.close()


class ProfileStore:
    """Serialize writers with configuration.lock. Recheck the bootstrap on every delegation."""

    def __init__(self, root):
        self.root = root
        self._cache = None

    def read(self):
        root = self.root
        bootstrap = _decode_profile(_profile_bytes(root))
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

    def refused_creation(self, profile, operation_id, *, record=None):
        """Look up or insert a capacity refusal without changing live configuration.

        The configuration lock serializes registration. This immutable index shares
        the private v2 file, but its rows never enter a profile or a binding slot.
        """
        if profile["format"] == LEGACY:
            if record is not None:
                raise ValueError("Migrate connections before recording a creation refusal")
            return None
        path = _location(self.root, profile)
        with _database(path, write=record is not None) as db:
            identity = db.execute("SELECT profile, store FROM identity WHERE singleton=1").fetchone()
            if identity != (profile["profile_id"], profile[_INDEX]):
                raise PermissionError("Unexpected Core connection store")
            if record is not None:
                db.execute("""CREATE TABLE IF NOT EXISTS creation_refusals (
                    operation_id TEXT PRIMARY KEY, arguments_hash TEXT NOT NULL,
                    connection_id TEXT NOT NULL, owner TEXT NOT NULL, checksum TEXT NOT NULL
                ) WITHOUT ROWID""")
                route = record["connection_id"]
                owner = profile["connections"][route].get("owner_human_id", "")
                values = (operation_id, record["arguments_hash"], route, owner)
                db.execute("INSERT INTO creation_refusals VALUES (?,?,?,?,?)",
                           (*values, digest([identity, values])))
            elif not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='creation_refusals'").fetchone():
                return None
            row = db.execute("""SELECT operation_id, arguments_hash, connection_id, owner, checksum
                                FROM creation_refusals WHERE operation_id=?""", (operation_id,)).fetchone()
            if row is None:
                return None
            route = profile.get("connections", {}).get(row[2])
            if (digest([identity, row[:4]]) != row[4] or route is None
                    or route.get("owner_human_id", "") != row[3]):
                raise PermissionError("Original member creation route unavailable")
            return {"arguments_hash": row[1], "connection_id": row[2]}

    def save(self, original, updated, validate, *, migrate=False):
        expected = _profile_bytes(self.root)
        if self.read() != original:
            raise PermissionError("Core configuration changed")
        bootstrap, records = _bootstrap(updated), _records(updated)
        initial = bootstrap["format"] == LEGACY and (migrate or records)
        if initial:
            bootstrap.update(format=FORMAT, connection_store=uuid4().hex)
        candidate = {**bootstrap, **records}
        validate(candidate)
        previous = _records(original)
        for key, row in previous.get("connections", {}).items():
            if records.get("connections", {}).get(key, row) != row:
                raise PermissionError("An existing provider configuration cannot be replaced")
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
                _publish(self.root, bootstrap, expected)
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
            _publish(self.root, bootstrap, expected)
        self._cache = None
        return self.open()
