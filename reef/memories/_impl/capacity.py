"""Transactional accounting for ordinary memory and body-free forecasts."""

from dataclasses import dataclass, replace

from reef.memories.contracts import WRITE_OVERHEAD_BYTES, physical_reserve

TERM_BYTES = 512
LEASE_BYTES = 384
DAY_NS = 86_400_000_000_000
# Canonical JSON is ASCII. The fixed charges cover keys and index entries.
CHARGES = {
    "records": "length(envelope)+384",
    "operations": "length(receipt)+384",
    "sources": "length(observation)+length(source_id)+256",
    "collections": "length(current_ref)+length(initial_refs)+256",
}


def install(db):
    """Rebuild counters once when an ordinary v3 database first changes."""
    db.execute("ALTER TABLE records ADD COLUMN key_bytes INTEGER NOT NULL DEFAULT 0")
    db.execute("""CREATE TABLE memory_usage(
        member_id TEXT PRIMARY KEY, used INTEGER NOT NULL CHECK(used>=0),
        records INTEGER NOT NULL CHECK(records>=0), operations INTEGER NOT NULL CHECK(operations>=0),
        emergency INTEGER NOT NULL DEFAULT 0, extra INTEGER NOT NULL DEFAULT 0)""")
    db.execute("""CREATE TABLE growth(
        owner TEXT PRIMARY KEY, baseline_ns INTEGER NOT NULL, baseline_bytes INTEGER NOT NULL,
        latest_ns INTEGER NOT NULL, latest_bytes INTEGER NOT NULL)""")
    for table, expression in CHARGES.items():
        db.execute(f"""INSERT INTO memory_usage(member_id,used,records,operations)
            SELECT member_id,sum({expression}),{count_column(table, 'records')},{count_column(table, 'operations')}
            FROM {table} GROUP BY member_id
            ON CONFLICT(member_id) DO UPDATE SET used=used+excluded.used,
            records=records+excluded.records, operations=operations+excluded.operations""")
    db.execute("""CREATE TABLE memory_terms(member_id TEXT NOT NULL, term TEXT NOT NULL,
        record_id TEXT NOT NULL, revision TEXT NOT NULL)""")
    db.execute("CREATE INDEX by_term ON memory_terms(member_id,term)")
    db.execute("CREATE INDEX by_revision ON memory_terms(member_id,record_id,revision)")
    db.execute("PRAGMA user_version=4")


def count_column(table, target):
    return "count(*)" if table == target else "0"


def measure(db, member=None):
    """Independent recount for legacy stores and recovery verification."""
    used = 0
    counts = {}
    for table, expression in CHARGES.items():
        count = "count(*)"
        if table == "records" and db.execute("PRAGMA user_version").fetchone()[0] >= 4:
            expression += "+key_bytes"
            count = "coalesce(sum(withdrawn!=2),0)"
        query = f"SELECT {count},coalesce(sum({expression}),0) FROM {table}"
        if member is not None:
            query += " WHERE member_id=?"
        counts[table], charge = db.execute(query, () if member is None else (member,)).fetchone()
        used += charge
    if db.execute("PRAGMA user_version").fetchone()[0] >= 4:
        if member is None:
            n = db.execute("SELECT count(*) FROM memory_terms").fetchone()[0]
        else:
            n = db.execute("SELECT count(*) FROM memory_terms WHERE member_id=?", (member,)).fetchone()[0]
        used += n * TERM_BYTES
    if db.execute("PRAGMA user_version").fetchone()[0] >= 5:
        if member is None:
            n = db.execute("SELECT count(*) FROM storage_leases").fetchone()[0]
        else:
            n = db.execute("SELECT count(*) FROM storage_leases WHERE member_id=?", (member,)).fetchone()[0]
        used += n * LEASE_BYTES
    return Usage(used, counts["records"], counts["operations"])


@dataclass(frozen=True)
class Usage:
    used: int = 0
    records: int = 0
    operations: int = 0
    emergency: int = 0
    extra: int = 0


def usage(db, member=None):
    if db.execute("PRAGMA user_version").fetchone()[0] < 4:
        return measure(db, member)
    if member is None:
        row = db.execute("SELECT sum(used),sum(records),sum(operations),sum(emergency),sum(extra) "
                         "FROM memory_usage").fetchone()
    else:
        row = db.execute("SELECT used,records,operations,emergency,extra FROM memory_usage "
                         "WHERE member_id=?", (member,)).fetchone()
    return Usage(*row) if row and row[0] is not None else Usage()


def verified(db, member=None):
    current, actual = usage(db, member), measure(db, member)
    if (current.used, current.records, current.operations) != (actual.used, actual.records, actual.operations):
        raise ValueError("Memory accounting mismatch")
    return current


def charge(db, member, added, now, *, records=0, operations=0):
    if db.execute("PRAGMA user_version").fetchone()[0] < 4:
        install(db)
    db.execute("INSERT OR IGNORE INTO memory_usage(member_id,used,records,operations) VALUES(?,0,0,0)", (member,))
    db.execute("UPDATE memory_usage SET used=used+?, records=records+?, operations=operations+? WHERE member_id=?",
               (added, records, operations, member))
    for owner in (member, ""):
        used = usage(db, owner or None).used
        db.execute("""INSERT INTO growth VALUES(?,?,?,?,?)
            ON CONFLICT(owner) DO UPDATE SET latest_ns=excluded.latest_ns, latest_bytes=excluded.latest_bytes
            WHERE excluded.latest_ns >= growth.latest_ns""", (owner, now, used, now, used))


def report(db, owner, prefix, stats, ceiling, reserve, now):
    available = max(0, ceiling - reserve - stats.used - stats.emergency)
    sample = None
    if db.execute("PRAGMA user_version").fetchone()[0] >= 4:
        sample = db.execute("SELECT * FROM growth WHERE owner=?", (owner,)).fetchone()
    rate = estimate = None
    if sample and now >= sample["latest_ns"] and sample["latest_ns"] - sample["baseline_ns"] >= DAY_NS:
        delta = stats.used - sample["baseline_bytes"]
        elapsed = now - sample["baseline_ns"]
        rate = round(delta * DAY_NS / elapsed, 3)
        if delta > 0:
            estimate = available * elapsed // (delta * 10 ** 9)
    values = {"used_bytes": stats.used, "records": stats.records, "operations": stats.operations,
              "ceiling_bytes": ceiling, "control_reserve_bytes": reserve,
              "remaining_bytes": max(0, ceiling - stats.used), "growth_available_bytes": available,
              "emergency_bytes": stats.emergency, "growth_bytes_per_day": rate,
              "estimated_seconds_remaining": estimate if available else 0}
    return {prefix + "_" + key: value for key, value in values.items()}


def limits(profile, member, total):
    ceiling = profile.max_member_bytes + member.extra
    return ceiling, min(16384, ceiling // 8), min(65536, profile.max_bytes // 8)


def check(profile, member, total, size, free, added, control=False):
    ceiling, local_reserve, pool_reserve = limits(profile, member, total)
    if (member.used + member.emergency + added > ceiling - (0 if control else local_reserve)
            or total.used + total.emergency + added > profile.max_bytes - (0 if control else pool_reserve)):
        return "memory_capacity_exhausted"
    # Leave room for B-tree splits and a rollback journal as large as the database.
    growth = max(0, added) * 4 + WRITE_OVERHEAD_BYTES
    physical = profile.max_physical_bytes
    if size + growth > physical - (0 if control else physical_reserve(physical)):
        return "memory_physical_capacity_exhausted"
    if free < profile.reserve_bytes + size + growth:
        return "memory_storage_headroom_unavailable"
    return None


def migration_required(profile, size):
    """Budget the verified destination and recovery while retaining the source."""
    return profile.reserve_bytes + 2 * max(size, profile.max_physical_bytes)


def snapshot(db, member, profile, free, now, *, withheld=0):
    local, total = usage(db, member), usage(db)
    local = replace(local, extra=local.extra - withheld)
    ceiling, local_reserve, pool_reserve = limits(profile, local, total)
    size = db.execute("PRAGMA page_count").fetchone()[0] * db.execute("PRAGMA page_size").fetchone()[0]
    physical = profile.max_physical_bytes
    view = {"member_id": member, "observed_ns": now, "physical_bytes": size,
            "physical_ceiling_bytes": physical, "physical_remaining_bytes": max(0, physical - size),
            "reserve_bytes": profile.reserve_bytes, "filesystem_free_bytes": free,
            **report(db, member, "member", local, ceiling, local_reserve, now),
            **report(db, "", "global", total, profile.max_bytes, pool_reserve, now)}
    control = physical_reserve(physical)
    view.update(physical_control_reserve_bytes=control, rollback_journal_bytes=size,
                write_overhead_bytes=WRITE_OVERHEAD_BYTES,
                physical_growth_available_bytes=max(0, (physical - control - size - WRITE_OVERHEAD_BYTES) // 4),
                filesystem_growth_available_bytes=(None if free is None else max(
                    0, (free - profile.reserve_bytes - size - WRITE_OVERHEAD_BYTES) // 4)),
                migration_required_free_bytes=migration_required(profile, size))
    available = min(view["member_growth_available_bytes"], view["global_growth_available_bytes"],
                    view["physical_growth_available_bytes"], view["filesystem_growth_available_bytes"] or 0)
    view["growth_available_bytes"] = available
    view["pressure"] = ("unknown" if free is None else "full" if available <= 0 else "low" if available <= ceiling // 10 else "normal")
    return view
