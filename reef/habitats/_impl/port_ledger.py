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

from reef._foundation import canonical, digest, safe_directory, sqlite_busy_timeout
from reef.habitats.contracts import PORTS_PER_MEMBER
from . import deployments, installation, network, snapshots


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
            with closing(sqlite3.connect(path, timeout=sqlite_busy_timeout(5))) as db, db:
                db.execute("PRAGMA trusted_schema=OFF")
                db.execute("PRAGMA synchronous=EXTRA")
                db.execute("CREATE TABLE catalog (identity TEXT PRIMARY KEY, checksum TEXT NOT NULL)")
                db.execute("CREATE TABLE reservations (first INTEGER NOT NULL, owner TEXT PRIMARY KEY, width INTEGER)")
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


def _original_width(db, row, first):
    """Only a matching final allocation or move can identify an old block."""
    if first % network.LEGACY_WIDTH:
        # Only 128-port versions could assign an unaligned legacy start.
        return PORTS_PER_MEMBER
    op = db.execute("SELECT * FROM operations WHERE member_id=? AND action IN ('allocate','migrate_ports') "
                    "AND phase='settled' ORDER BY rowid DESC LIMIT 1", (row["member_id"],)).fetchone()
    if (not op or op["caller"] != row["owner"] or op["scope"] != row["scope"]
            or op["operation_key"] != digest([op["caller"], op["scope"], op["operation_id"]])):
        return None
    try:
        saved = json.loads(op["result"])
        habitat = saved["habitat"]
        if (saved["operation_state"] != "completed" or habitat["member_id"] != row["member_id"]
                or habitat.get("scope", row["scope"]) != row["scope"] or habitat["host_port_start"] != first
                or type(habitat["host_port_end"]) is not int):
            return None
        if op["action"] == "allocate":
            installation.arguments(op, habitat)
        elif (saved["action"] != "migrate_ports" or op["request_hash"] != digest({
                "member_id": row["member_id"], "expected_first": saved["previous_first"], "target_first": first})):
            return None
        width = habitat["host_port_end"] - first + 1
        network.blocks(first, width)
        return width
    except (KeyError, TypeError, ValueError):
        return None


def local(db, root, *, pin=False):
    result = {}
    for row in db.execute("SELECT * FROM allocations WHERE state!='retired'").fetchall():
        profile = json.loads(row["profile"]) if row["profile"] else {}
        first = profile.get("host_port_start")
        if first is None and "image_sha256" not in profile:
            continue
        if type(first) is not int or first not in network._BLOCKS:
            raise PortError("habitat_ports_unavailable")
        width = profile.get("host_port_width")
        if pin and width is None and "deployment" in profile and row["configuration"] == deployments.signature(profile):
            width = _original_width(db, row, first)
            if width is not None:
                profile["host_port_width"] = width
                db.execute("UPDATE allocations SET profile=?,configuration=? WHERE member_id=?",
                           (canonical(profile), deployments.signature(profile), row["member_id"]))
        result[owner(root, row["scope"], row["member_id"])] = (first, width)
    return result


def _sized(db):
    return any(item[1] == "width" for item in db.execute("PRAGMA host.table_info(reservations)"))


def _entries(db):
    fields = "first,owner,width" if _sized(db) else "first,owner"
    return [tuple(row) for row in db.execute(f"SELECT {fields} FROM host.reservations ORDER BY first,owner")]


def _covered(first, width):
    # An unopened legacy profile cannot speak for its original width. Hold
    # the largest possible range in the catalog without authorizing launch.
    if width is None:
        width = network.LEGACY_WIDTH if first % network.LEGACY_WIDTH == 0 else PORTS_PER_MEMBER
    return network.blocks(first, width)


def _seal(db):
    """Detect lost rows even when the affected profile has not been reopened."""
    db.execute("UPDATE host.catalog SET checksum=?", (digest(_entries(db)),))


def claims(db):
    # Duplicate legacy claims quarantine the whole block for both profiles.
    result = {}
    entries = _entries(db)
    if db.execute("SELECT checksum FROM host.catalog").fetchone()[0] != digest(entries):
        raise PortError("habitat_port_catalog_unavailable")
    for item in entries:
        first, identity = item[:2]
        if (type(first) is not int or first not in network._BLOCKS or type(identity) is not str
                or not re.fullmatch("[0-9a-f]{64}", identity)):
            raise PortError("habitat_port_catalog_unavailable")
        for block in _covered(first, item[2] if len(item) == 3 else None):
            result.setdefault(block, set()).add(identity)
    return result


def _check_catalog(db, root):
    original = binding(db)
    ledger = claims(db)
    if original is not None:
        if db.execute("SELECT identity FROM host.catalog").fetchone()[0] != original["identity"]:
            raise PortError("habitat_port_catalog_unavailable")
        recorded = {entry[1]: (entry[0], entry[2] if len(entry) == 3 else None) for entry in _entries(db)}
        for identity, assignment in local(db, root).items():
            if recorded.get(identity) != assignment:
                raise PortError("habitat_port_binding_conflict")
    return ledger


def enlist(db, root):
    """Upgrade both journals atomically, checking the previous seal before changing it."""
    claims(db)
    if not _sized(db):
        db.execute("ALTER TABLE host.reservations ADD COLUMN width INTEGER")
    unbound = binding(db) is None
    for identity, (first, width) in local(db, root, pin=True).items():
        if unbound:
            db.execute("INSERT OR IGNORE INTO host.reservations VALUES (?,?,?)", (first, identity, width))
        if width is not None:
            db.execute("UPDATE host.reservations SET width=? WHERE first=? AND owner=? AND width IS NULL",
                       (width, first, identity))
    _seal(db)
    if unbound:
        db.execute("CREATE TABLE main.port_catalog (directory TEXT NOT NULL, identity TEXT PRIMARY KEY)")
        db.execute("INSERT INTO main.port_catalog SELECT ?,identity FROM host.catalog",
                   (digest(str(network.host_directory())),))
    _check_catalog(db, root)


def verify(db, root, row):
    profile = json.loads(row["profile"])
    first, width = profile["host_port_start"], profile.get("host_port_width")
    ledger = claims(db)
    identity = owner(root, row["scope"], row["member_id"])
    if width is None or any(ledger.get(block) != {identity} for block in network.blocks(first, width)):
        raise PortError("habitat_port_binding_conflict")


def reserve(db, root, scope, member_id):
    network.check_descriptors()
    used = claims(db)
    ports = network.bound_ports()
    try:
        first = network.allocate_ports(used, busy=ports, probe=True)
    except network.Exhausted:
        raise PortError("habitat_ports_exhausted") from None
    db.execute("INSERT INTO host.reservations VALUES (?,?,?)", (first, owner(root, scope, member_id), PORTS_PER_MEMBER))
    _seal(db)
    return first


def _assignment(db, root, selected, ledger):
    row = db.execute("SELECT state,profile FROM allocations WHERE scope=? AND member_id=?", selected).fetchone()
    if row is None:
        return {"state": "unassigned"}
    if row["state"] == "retired":
        return {"state": "released"}
    profile = json.loads(row["profile"])
    first, width = profile.get("host_port_start"), profile.get("host_port_width")
    if first is None:
        return {"state": "unassigned"}
    owners = [ledger.get(block, set()) for block in _covered(first, width)]
    identity = owner(root, *selected)
    state = "held"
    if width is None or any(identity not in claims for claims in owners):
        state = "unverified"
    elif any(len(claims) > 1 for claims in owners):
        state = "conflict"
    return {"state": state, "host_port_start": first, "host_port_end": first + width - 1 if width else None}


def capacity(db, root, selected=None, *, exhaustive=False):
    attached = attach(db, create=False)
    db.execute("BEGIN")
    ledger = _check_catalog(db, root) if attached else {}
    used = set(ledger)
    for first, width in local(db, root).values():
        used.update(_covered(first, width))
    result = {"conflicting_blocks": sum(len(ids) > 1 for ids in ledger.values())}
    if selected is not None:
        result["assignment"] = _assignment(db, root, selected, ledger)
    db.rollback()
    return {**network.capacity(used, exhaustive=exhaustive), **result}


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
        width = profile.get("host_port_width", PORTS_PER_MEMBER)
        network.preflight(target, len(profile.get("data_disks", [])), width)
    except (OSError, ValueError) as exc:
        raise PortError(error(exc)) from exc
    if any(block in ledger for block in network.blocks(target, width)):
        raise PortError("habitat_port_binding_conflict")
    db.execute("UPDATE host.reservations SET first=?, width=? WHERE owner=? AND first=?", (target, width, identity, first))
    _seal(db)
    return width
