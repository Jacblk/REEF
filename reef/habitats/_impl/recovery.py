"""Frozen habitat journal projections; guest disks and live state are uncovered."""

from contextlib import contextmanager
import json

from reef._foundation import canonical, recovery_read
from reef.capabilities.contracts import json_copy


MAX_ROWS = 65536
MAX_BYTES = 8 * 1048576


def _allowed(manager, context):
    return (manager._allowed(context, "recovery_snapshot", {})
            and manager.members.inspect_capacity(context).status == "known")


def _rows(database, statement, budget, project=dict):
    result = []
    for row in database.execute(statement):
        value = project(row)
        budget[0] += 1
        budget[1] += len(canonical(value).encode("ascii"))
        if budget[0] > MAX_ROWS or budget[1] > MAX_BYTES:
            raise ValueError("Habitat recovery metadata exceeds its finite export budget")
        result.append(value)
    return result


def _allocation(row):
    value = {key: row[key] for key in (
        "member_id", "scope", "owner", "configuration", "state", "active_start")}
    profile = json.loads(row["profile"]) if row["profile"] else None
    value["profile"] = None if profile is None else {key: profile[key] for key in (
        "memory_mb", "vcpus", "disk_bytes", "kernel_sha256", "initrd_sha256")}
    return value


@contextmanager
def snapshot(manager, context):
    if not _allowed(manager, context):
        raise PermissionError("Habitat recovery requires current operator authority")
    with recovery_read(manager.path) as database:
        if not _allowed(manager, context):
            raise PermissionError("Habitat recovery requires current operator authority")
        if database.execute("PRAGMA user_version").fetchone()[0] != 1:
            raise ValueError("Unknown habitat recovery schema")
        budget = [0, 0]
        value = {"format": "reef-habitats-recovery-v1", "observation": "journal_only",
            "coverage": "metadata_only",
            "configuration": {"fingerprint": manager.configuration,
                "kernel_sha256": manager.kernel_sha256, "memory_mb": manager.memory_mb,
                "vcpus": manager.vcpus, "disk_bytes": manager.disk_bytes,
                "max_habitats": manager.max_habitats},
            "allocations": _rows(database, """SELECT member_id, scope, owner, configuration,
                profile, state, active_start FROM allocations ORDER BY member_id""", budget, _allocation),
            "instances": _rows(database, """SELECT start_id, member_id, pid, process_start, host_boot
                FROM instances ORDER BY start_id""", budget),
            "operations": _rows(database, """SELECT operation_key, caller, scope, operation_id,
                action, member_id, request_hash, start_id, phase FROM operations
                ORDER BY operation_key""", budget),
            "uncovered": ["guest_disks", "guest_runtime", "kernel_image", "initrd_images", "executions"]}
        yield json_copy(value, MAX_BYTES)
