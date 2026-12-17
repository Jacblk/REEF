"""Offline ordinary-store migration. Keep the source until release is verified."""

from contextlib import closing, contextmanager
from dataclasses import asdict
import json
import os
from pathlib import Path
import shutil
import sqlite3

from reef._foundation import canonical, recovery_read, safe_directory
from reef.memories.contracts import OrdinaryMemoryProfile
from . import capacity, influence
from .store import _initialize_database


@contextmanager
def migrate(store, destination, profile):
    if not store.ordinary or type(profile) is not OrdinaryMemoryProfile or store.keys is None:
        raise ValueError("Migration needs ordinary custody and live revision keys")
    if any(value < getattr(store.profile, key) for key, value in asdict(profile).items()):
        raise ValueError("Migration cannot reduce existing commitments")
    folder = Path(destination).absolute()
    parent = safe_directory(folder.parent)
    if (os.path.lexists(folder) or store.root in folder.parents or store.keys.directory in folder.parents
            or not folder.name):
        raise ValueError("Use an unused directory outside the source and key store")
    with recovery_read(store.path) as source:
        size = store.path.stat().st_size
        if shutil.disk_usage(parent).free < profile.reserve_bytes + 2 * max(size, profile.max_physical_bytes):
            raise ValueError("Insufficient room for the copy and recovery")
        if json.loads(source.execute("SELECT value FROM configuration").fetchone()[0]) != store.config:
            raise ValueError("The source profile changed")
        version = source.execute("PRAGMA user_version").fetchone()[0]
        if version not in (3, 4, 5) or source.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("Invalid migration source")
        total = capacity.verified(source)
        if (total.extra and store.member_slots and
                profile.max_member_bytes * store.member_slots() + total.extra > profile.max_bytes):
            raise ValueError("The destination cannot preserve granted space")
        folder.mkdir(mode=0o700)
        path = folder / "memories.sqlite"
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        _initialize_database(path, profile=profile, scope=store.config["scope"])
        with closing(sqlite3.connect(path, isolation_level=None)) as target:
            target.row_factory = sqlite3.Row
            target.execute("PRAGMA trusted_schema=OFF")
            target.execute("PRAGMA synchronous=EXTRA")
            target.execute("BEGIN IMMEDIATE")
            capacity.install(target)
            for table, columns in (("collections", 4), ("operations", 4), ("source_epochs", 2), ("sources", 3)):
                fields = ",".join("?" for _ in range(columns))
                target.executemany(f"INSERT INTO {table} VALUES({fields})", source.execute(f"SELECT * FROM {table}"))
            if version >= 4:
                target.executemany("INSERT INTO growth VALUES(?,?,?,?,?)", source.execute("SELECT * FROM growth"))
            if version >= 5:
                from . import storage_leases
                storage_leases.install(target)
                for member, in source.execute("SELECT member_id FROM storage_leases"):
                    lease = storage_leases.current(source, member)
                    storage_leases.publish(target, member, {**lease, "state": "active"})
            # Never copy a legacy plaintext page or its rollback journal into
            # the new domain. Rebuild the topic index from verified records.
            for row in source.execute("SELECT * FROM records ORDER BY rowid"):
                _copy_record(store, target, row, profile)
            if version >= 4:
                target.executemany("INSERT INTO memory_terms VALUES(?,?,?,?)",
                    source.execute("SELECT * FROM memory_terms WHERE term LIKE 'ended:%'"))
            members = source.execute("SELECT member_id FROM collections UNION SELECT member_id FROM records "
                                     "UNION SELECT member_id FROM sources UNION SELECT member_id FROM operations")
            for member, in members:
                actual = capacity.measure(target, member)
                current = capacity.verified(source, member)
                if actual.used + current.emergency > profile.max_member_bytes + current.extra:
                    raise ValueError("The destination cannot cover member custody")
                if (actual.operations, actual.records) != (current.operations, current.records):
                    raise ValueError("Migration accounting mismatch")
                target.execute("INSERT INTO memory_usage VALUES(?,?,?,?,?,?)",
                    (member, actual.used, actual.records, actual.operations, current.emergency, current.extra))
                target.execute("DELETE FROM growth WHERE owner IN (?, '') AND ? != ?",
                               (member, actual.used, current.used))
            total = capacity.verified(target)
            if total.used + total.emergency > profile.max_bytes:
                raise ValueError("The destination cannot cover pool custody")
            if target.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("Destination integrity check failed")
            target.commit()
        if path.stat().st_size > profile.max_physical_bytes:
            raise ValueError("Destination exceeds physical storage")
        for directory in (folder, parent):
            if os.name == "posix":
                fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
        # Publish the verified path while the old store is still frozen.
        yield folder

def _copy_record(store, target, row, profile):
    member, record_id, revision = row["member_id"], row["record_id"], row["revision"]
    if row["withdrawn"] == 2:
        if row["envelope"] != "{}" or row["key_bytes"]:
            raise ValueError("Unsettled memory removal")
        target.execute("INSERT INTO records VALUES(?,?,?,'{}',2,0)", (member, record_id, revision))
        return
    if row["withdrawn"] not in (0, 1, 3):
        raise ValueError("Unknown memory status")
    item = json.loads(row["envelope"])
    plain = store.keys.read(item) if "key_id" in item else item
    fields = {k: v for k, v in plain.items() if k not in {"member_id", "revision"}}
    if (store._record(fields, member, retained=True) != plain or (plain["record_id"], plain["revision"]) != (record_id, revision)):
        raise ValueError("Cannot verify retained revision")
    if "key_id" not in item:
        item, key = store.keys.prepare(plain, scope=store.config["scope"])
        key_bytes = len(key)
        folder = store.keys.directory
        if shutil.disk_usage(folder if folder.exists() else folder.parent).free < profile.reserve_bytes + key_bytes + 65536:
            raise ValueError("Insufficient key storage")
        store.keys.persist({item["key_id"]: key})
        if store.keys.read(item) != plain:
            raise ValueError("Migration changed a retained revision")
    else:
        key_bytes = row["key_bytes"]
    target.execute("INSERT INTO records VALUES(?,?,?,?,?,?)",
                   (member, record_id, revision, canonical(item), row["withdrawn"], key_bytes))
    target.executemany("INSERT INTO memory_terms VALUES(?,?,?,?)",
                       [(member, term, record_id, revision) for term in influence.indexes(member, plain)])
