"""One aligned reservation per guest, shared across Core profiles on this host.

The local Habitat journal and the shared catalog commit together using SQLite's
multi-database rollback journal. Both stay private to the Core OS account.
"""

from contextlib import closing
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
from tempfile import TemporaryDirectory
from uuid import uuid4

from reef._foundation import digest, safe_directory
from reef.habitats.contracts import PORTS_PER_MEMBER
from . import network, snapshots


class PortError(ValueError):
    """No port effect was authorized by the failing preflight."""


def binding(db):
    if not db.execute("SELECT 1 FROM main.sqlite_master WHERE name='port_catalog'").fetchone():
        return None
    rows = db.execute("SELECT directory,identity FROM main.port_catalog").fetchall()
    if len(rows) != 1 or not all(type(v) is str and v for v in rows[0]):
        raise PortError("habitat_port_catalog_unavailable")
    return rows[0]


def _anchor(directory):
    return directory.with_name(f".{directory.name}.identity")


def _initialize(directory):
    """Publish the initial catalog and directory together, without a partial ledger."""
    import fcntl

    parent = safe_directory(directory.parent)
    descriptor = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        if os.path.lexists(directory):
            return
        # Distinguish a lost namespace directory from first use even when
        # a brand-new profile has no local binding to check.
        anchor = _anchor(directory)
        if os.path.lexists(anchor):
            raise PortError("habitat_port_catalog_unavailable")
        identity = uuid4().hex
        with TemporaryDirectory(dir=parent) as scratch:
            pending = Path(scratch) / "catalog"
            pending.mkdir(mode=0o700)
            path = pending / "ports.sqlite"
            path.touch(mode=0o600, exist_ok=False)
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("PRAGMA synchronous=EXTRA")
                db.execute("CREATE TABLE catalog (identity TEXT PRIMARY KEY, checksum TEXT NOT NULL)")
                db.execute("CREATE TABLE reservations (first INTEGER NOT NULL, owner TEXT PRIMARY KEY)")
                db.execute("INSERT INTO catalog VALUES (?,?)", (identity, digest([])))
            snapshots._sync_directory(pending)
            fd = os.open(anchor, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "wb") as stream:
                stream.write(identity.encode("ascii"))
                stream.flush()
                os.fsync(stream.fileno())
            os.fsync(descriptor)
            pending.rename(directory)
            os.fsync(descriptor)
    finally:
        os.close(descriptor)


def attach(db, *, create):
    directory = network.host_directory()
    path = directory / "ports.sqlite"
    original = binding(db)
    if original:
        if original["directory"] != digest(str(directory)) or not os.path.lexists(path):
            raise PortError("habitat_port_catalog_unavailable")
        create = False
    if not os.path.lexists(directory):
        if not create:
            if os.path.lexists(_anchor(directory)):
                raise PortError("habitat_port_catalog_unavailable")
            return False
        _initialize(directory)
    info = safe_directory(directory).stat()
    if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
        raise PortError("habitat_port_catalog_unavailable")
    if not os.path.lexists(path):
        raise PortError("habitat_port_catalog_unavailable")

    for item in (path, *(path.with_name(path.name + suffix) for suffix in ("-journal", "-wal", "-shm"))):
        try:
            meta = item.lstat()
        except FileNotFoundError:
            if item != path:
                continue
            raise
        if (not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1 or
                meta.st_uid != os.geteuid() or stat.S_IMODE(meta.st_mode) & 0o077):
            raise PortError("habitat_port_catalog_unavailable")
    db.execute("ATTACH DATABASE ? AS host", (path.as_uri() + "?mode=rw",))
    for schema in ("main", "host"):
        if db.execute(f"PRAGMA {schema}.journal_mode").fetchone()[0] != "delete":
            raise PortError("habitat_port_catalog_unavailable")
    db.execute("PRAGMA host.synchronous=EXTRA")
    anchor = _anchor(directory)
    snapshots.checked_file(anchor, 32)
    identities = db.execute("SELECT identity FROM host.catalog").fetchall()
    if (len(identities) != 1 or identities[0][0] != anchor.read_text(encoding="ascii")
            or not re.fullmatch("[a-f0-9]{32}", identities[0][0])):
        raise PortError("habitat_port_catalog_unavailable")
    return True


def owner(path, scope, member_id):
    return digest([str(path), scope, member_id])


def local(db, root):
    result = {}
    for row in db.execute("SELECT scope,member_id,profile FROM allocations WHERE state!='retired'"):
        profile = json.loads(row["profile"]) if row["profile"] else {}
        first = profile.get("host_port_start")
        if first is None and "image_sha256" not in profile:
            continue
        if type(first) is not int or first not in network._BLOCKS or first in result:
            raise PortError("habitat_ports_unavailable")
        result[first] = owner(root, row["scope"], row["member_id"])
    return result


def _entries(db):
    rows = db.execute("SELECT first,owner FROM host.reservations ORDER BY first,owner")
    return [tuple(row) for row in rows]


def _seal(db):
    """Detect lost rows even when the affected profile has not been reopened."""
    db.execute("UPDATE host.catalog SET checksum=?", (digest(_entries(db)),))


def claims(db):
    # Duplicate legacy claims quarantine the whole block for both profiles.
    result = {}
    entries = _entries(db)
    if db.execute("SELECT checksum FROM host.catalog").fetchone()[0] != digest(entries):
        raise PortError("habitat_port_catalog_unavailable")
    for first, identity in entries:
        if (type(first) is not int or first not in network._BLOCKS or type(identity) is not str
                or not re.fullmatch("[0-9a-f]{64}", identity)):
            raise PortError("habitat_port_catalog_unavailable")
        result.setdefault(first, set()).add(identity)
    return result


def _check_catalog(db, root):
    original = binding(db)
    ledger = claims(db)
    rows = db.execute("SELECT identity FROM host.catalog").fetchall()
    if original is not None:
        if rows[0][0] != original["identity"]:
            raise PortError("habitat_port_catalog_unavailable")
        for first, identity in local(db, root).items():
            if identity not in ledger.get(first, ()):
                raise PortError("habitat_port_binding_conflict")
    return ledger


def enlist(db, root):
    """Bind this journal once. Never reconstruct a missing catalog from a single profile."""
    if binding(db) is None:
        claims(db)
        for first, identity in local(db, root).items():
            db.execute("INSERT OR IGNORE INTO host.reservations VALUES (?,?)", (first, identity))
        _seal(db)
        db.execute("CREATE TABLE main.port_catalog (directory TEXT NOT NULL, identity TEXT PRIMARY KEY)")
        db.execute("INSERT INTO main.port_catalog SELECT ?,identity FROM host.catalog",
                   (digest(str(network.host_directory())),))
    _check_catalog(db, root)


def verify(db, root, row):
    first = json.loads(row["profile"])["host_port_start"]
    if claims(db).get(first) != {owner(root, row["scope"], row["member_id"])}:
        raise PortError("habitat_port_binding_conflict")


def reserve(db, root, scope, member_id):
    network.check_descriptors()
    used = claims(db)
    ports = network.bound_ports()
    try:
        first = network.allocate_ports(used, busy=ports, probe=True)
    except network.Exhausted:
        raise PortError("habitat_ports_exhausted") from None
    db.execute("INSERT INTO host.reservations VALUES (?,?)", (first, owner(root, scope, member_id)))
    _seal(db)
    return first


def _assignment(db, root, selected, ledger):
    row = db.execute("SELECT state,profile FROM allocations WHERE scope=? AND member_id=?", selected).fetchone()
    if row is None:
        return {"state": "unassigned"}
    if row["state"] == "retired":
        return {"state": "released"}
    first = json.loads(row["profile"]).get("host_port_start")
    if first is None:
        return {"state": "unassigned"}
    owners = ledger.get(first, set())
    state = "held" if owners == {owner(root, *selected)} else "conflict" if owners else "unverified"
    return {"state": state, "host_port_start": first, "host_port_end": first + PORTS_PER_MEMBER - 1}


def capacity(db, root, selected=None):
    attached = attach(db, create=False)
    db.execute("BEGIN")
    ledger = _check_catalog(db, root) if attached else {}
    used = ledger.keys() | local(db, root).keys()
    result = {"conflicting_blocks": sum(len(ids) > 1 for ids in ledger.values())}
    if selected is not None:
        result["assignment"] = _assignment(db, root, selected, ledger)
    db.rollback()
    return {**network.capacity(used), **result}



def error(exc):
    if isinstance(exc, PortError):
        return str(exc)
    if isinstance(exc, ValueError) and str(exc) in {"habitat_ports_unavailable", "qemu_file_limit_too_low",
                                                   "habitat_ports_in_use"}:
        return str(exc)
    return "habitat_port_catalog_unavailable"


def change(db, root, row, arguments):
    """Validate both sides before replacing the original in the same transaction."""
    first = arguments["expected_first"]
    identity = owner(root, row["scope"], row["member_id"])
    profile = json.loads(row["profile"])
    if profile.get("host_port_start") != first:
        raise PortError("habitat_port_binding_changed")
    ledger = claims(db)
    if identity not in ledger.get(first, ()):
        raise PortError("habitat_port_binding_conflict")
    target = arguments.get("target_first")
    if target is None:
        db.execute("DELETE FROM host.reservations WHERE owner=? AND first=?", (identity, first))
        _seal(db)
        return
    try:
        network.preflight(target, len(profile.get("data_disks", [])))
    except (OSError, ValueError) as exc:
        raise PortError(error(exc)) from exc
    if target in ledger:
        raise PortError("habitat_port_binding_conflict")
    db.execute("UPDATE host.reservations SET first=? WHERE owner=? AND first=?", (target, identity, first))
    _seal(db)
