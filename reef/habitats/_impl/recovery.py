"""Frozen habitat journal projections; guest disks and live state are uncovered."""

from contextlib import contextmanager
import json
import re

from reef._foundation import recovery_query, recovery_read
from reef.capabilities.contracts import json_copy
from .snapshots import data_volumes


def _allowed(manager, context):
    return (manager._allowed(context, "recovery_snapshot", {})
            and manager.members.inspect_capacity(context).status == "known")


def _allocation(row):
    value = {key: row[key] for key in (
        "member_id", "scope", "owner", "configuration", "state", "active_start")}
    profile = json.loads(row["profile"]) if row["profile"] else None
    value["profile"] = None
    if profile is not None:
        numbers = ("memory_mb", "vcpus", "disk_bytes")
        if "image_sha256" in profile:
            numbers += ("host_port_start",)
            hashes = ("image_sha256",)
        else:
            hashes = ("kernel_sha256", "initrd_sha256")
        if (any(type(profile.get(key)) is not int for key in numbers)
                or any(type(profile.get(key)) is not str or not re.fullmatch(r"[0-9a-f]{64}", profile[key])
                       for key in hashes)):
            raise ValueError("Invalid habitat recovery profile")
        value["profile"] = {key: profile[key] for key in numbers + hashes}
        if "data_disks" in profile:
            value["profile"]["data_disk_bytes"] = [size for _, size in data_volumes(profile)]
    return value


@contextmanager
def snapshot(manager, context, *, emit=None, defer=False):
    if not _allowed(manager, context):
        raise PermissionError("Habitat recovery requires current operator authority")
    with recovery_read(manager.path) as database:
        if not _allowed(manager, context):
            raise PermissionError("Habitat recovery requires current operator authority")
        if database.execute("PRAGMA user_version").fetchone()[0] != 1:
            raise ValueError("Unknown habitat recovery schema")

        def project():
            rows = recovery_query(database, emit, json_copy)
            value = {"format": "reef-habitats-recovery-v2", "observation": "journal_only",
                "coverage": "metadata_only",
                "configuration": {"fingerprint": manager.configuration,
                    "image_sha256": manager.image_sha256, "memory_mb": manager.memory_mb,
                    "vcpus": manager.vcpus, "disk_bytes": manager.disk_bytes,
                    "max_habitats": manager.max_habitats},
                "allocations": rows("allocations", """SELECT member_id, scope, owner, configuration,
                    profile, state, active_start FROM allocations ORDER BY member_id""", _allocation),
                "instances": rows("instances", """SELECT start_id, member_id, pid, process_start, host_boot
                    FROM instances ORDER BY start_id"""),
                "operations": rows("operations", """SELECT operation_key, caller, scope, operation_id,
                    action, member_id, request_hash, start_id, phase FROM operations
                    ORDER BY operation_key"""),
                "uncovered": ["guest_disks", "guest_snapshots", "guest_dispatches", "guest_runtime", "debian_template",
                              "kernel_image", "initrd_images", "executions"]}
            return value

        yield project if defer else project()
