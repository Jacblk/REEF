"""Complete one authenticated, never-started Debian allocation.

The guest cannot start while its original journal row is preparing. A durable
step is a lower bound on published files. An interrupted publication can be
one file ahead of it. No existing file is ever replaced during installation.
"""

from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path

from reef._foundation import canonical, digest
from reef.capabilities.contracts import Outcome
from . import copy_space, deployments, snapshots
from .capability import HabitatsAdapter


_FILES = ("member.json", "state.raw", "snapshot.raw")
_STEPS = ("reserved", "binding", "disk", "snapshot")


def arguments(operation, profile):
    """Recover the exact request, including which optional fields were absent."""
    options = [("memory_mb", profile["memory_mb"]), ("vcpus", profile["vcpus"])]
    action = operation["action"]
    if action == "allocate":
        options.append(("disk_mb", profile["disk_bytes"] // 1048576))
    elif action == "configure":
        if profile["data_disk_bytes"]:
            options.append(("append_disk_mb", profile["data_disk_bytes"][-1] // 1048576))
        options.append(("nested_virtualization", bool(profile.get("nested_virtualization", False))))
    else:
        raise ValueError("Expected a hardware request")
    for mask in range(1 << len(options)):
        candidate = {"member_id": operation["member_id"]}
        candidate.update(pair for i, pair in enumerate(options) if mask & (1 << i))
        if digest(candidate) == operation["request_hash"]:
            HabitatsAdapter.commands[action].validate(candidate)
            return candidate
    raise ValueError("Original hardware request differs")


def confirm_pending(manager, context, row):
    """Prove a unique original reservation with no possible launch."""
    member = row["member_id"]
    if row["owner"] != context.principal or row["scope"] != context.scope or row["active_start"] is not None:
        return False
    with manager._db() as db:
        originals = db.execute("SELECT * FROM operations WHERE action='allocate' AND member_id=?",
                               (member,)).fetchall()
        if len(originals) != 1 or not manager._unchanged(db, row) or not manager._never_started(db, member):
            return False
    op = originals[0]
    try:
        profile = json.loads(row["profile"])
        arguments(op, profile)
        return (op["operation_key"] == manager._key(context, op["operation_id"])
                and op["phase"] == "intent" and op["result"] is None and op["start_id"] is None
                and op["caller"] == context.principal and op["scope"] == context.scope
                and row["configuration"] == deployments.signature(profile))
    except (KeyError, TypeError, ValueError):
        return False


def _initial_digest(path, size, template_bytes, template_digest):
    """Verify the original image and any zero-filled extension before adoption."""
    if size == template_bytes:
        content, pin = snapshots.pin_content(path, size)
        if content != template_digest:
            raise ValueError("Unexpected boot disk")
        return content, pin
    pin = snapshots.checked_file(path, size)
    hasher = hashlib.sha256()
    with path.open("rb") as stream:
        if not snapshots._unchanged(pin, os.fstat(stream.fileno())):
            raise ValueError("Changed boot disk")
        remaining = template_bytes
        while remaining:
            block = stream.read(min(1048576, remaining))
            if not block:
                raise ValueError("Truncated boot disk")
            hasher.update(block)
            remaining -= len(block)
        if hasher.hexdigest() != template_digest:
            raise ValueError("Different boot image")
        while block := stream.read(1048576):
            if block != bytes(len(block)):
                raise ValueError("Unexpected birth disk extension")
            hasher.update(block)
    if not snapshots._unchanged(pin, snapshots.checked_file(path, size)):
        raise ValueError("Changed boot disk")
    return hasher.hexdigest(), pin


def _prefix(folder, step):
    names = {entry.name for entry in folder.iterdir()}
    count = len(names)
    if names != set(_FILES[:count]) or count > len(_FILES):
        raise ValueError("Unexpected installation files")
    if step is not None:
        minimum = _STEPS.index(step)
        if not minimum <= count <= minimum + 1:
            raise ValueError("Installation step differs from disk evidence")
    return count


def _binding(path, member_id, scope, present):
    content = canonical({"principal": member_id, "scope": scope}).encode("ascii")
    if not present:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        snapshots._sync_directory(path.parent)
    pin = snapshots.checked_file(path, len(content))
    if path.read_bytes() != content:
        raise ValueError("Guest identity differs")
    return pin


def verify_cancellation(folder, row):
    """Verify every published file before retiring an unstarted installation."""
    profile = json.loads(row["profile"])
    stage = profile.get("installation_step")
    if stage not in _STEPS or profile.get("data_disks"):
        raise ValueError("Installation prefix unavailable")
    if not os.path.lexists(folder):
        if stage != "reserved":
            raise ValueError("Installation prefix disappeared")
        return
    count = _prefix(folder, stage)
    binding, disk, slot = (folder / name for name in _FILES)
    if count:
        _binding(binding, row["member_id"], row["scope"], True)
    if count >= 2:
        size = profile["disk_bytes"]
        template = profile["deployment"]
        if size < template["disk_bytes"] or template["image_sha256"] != profile["image_sha256"]:
            raise ValueError("Inconsistent installation template")
        content, _ = _initial_digest(disk, size, template["disk_bytes"], template["image_sha256"])
        if count == 3 and snapshots.pin_content(slot, size)[0] != content:
            raise ValueError("Unconfirmed installation snapshot")
    if count != _prefix(folder, stage):
        raise ValueError("Installation prefix changed")


def cancel(db, manager, context, row):
    """Settle the unique original intent in the port release transaction."""
    member = row["member_id"]
    intents = db.execute("SELECT * FROM operations WHERE member_id=? AND action='allocate'", (member,)).fetchall()
    if len(intents) != 1 or not manager._never_started(db, member):
        raise ValueError("Ambiguous installation")
    original, = intents
    profile = json.loads(row["profile"])
    arguments(original, profile)
    if (original["phase"] != "intent" or original["result"] is not None or original["start_id"] is not None
            or original["caller"] != context.principal or original["scope"] != context.scope
            or original["operation_key"] != manager._key(context, original["operation_id"])):
        raise ValueError("Unconfirmed installation")
    hardware = {k: profile[k] for k in ("memory_mb", "vcpus", "disk_bytes")}
    manager._record_result(db, original["operation_key"], {
        "action": "allocate", "operation_state": "failed", "reason": "installation_cancelled",
        "habitat": {"state": "retired", "member_id": member, "scope": context.scope, **hardware}})


def finish(manager, context, operation, row, request, *, pin, guard, recheck):
    """The original admission and authorized recovery use the same installer."""
    member_id, key = row["member_id"], operation["operation_key"]
    profile = json.loads(row["profile"])
    stage = profile.get("installation_step")
    folder = manager.root / member_id
    template = profile.get("deployment") or {"disk_bytes": manager.disk_bytes,
                                             "image_sha256": manager.image_sha256}
    template_bytes, size = template["disk_bytes"], profile["disk_bytes"]
    if (row["configuration"] != deployments.signature(profile)
            or profile["image_sha256"] != template["image_sha256"]
            or profile["snapshot_sha256"] != profile["image_sha256"]
            or size < template_bytes or size % 1048576 or profile.get("data_disks")):
        raise ValueError("Invalid original allocation")

    def authorized():
        return manager._admitted(context, "allocate", member_id, operation["operation_id"], request)

    def publish(step=None):
        # Serialize only publication with Core configuration changes. Long
        # copies and verification hold the individual guest's disk lock.
        with guard():
            return commit(step)

    def commit(step):
        nonlocal row
        with manager._publication(row) as db:
            if (db is None or not manager._never_started(db, member_id)
                    or db.execute("SELECT * FROM operations WHERE member_id=? AND action='allocate'",
                                  (member_id,)).fetchall() != [operation]):
                raise ValueError("Original installation no longer exclusive")
            if not authorized():
                raise PermissionError("Allocation authority changed")
            if step is None:
                # Creation and cancellation must agree on the same row even
                # before a member directory exists to serve as the disk lock.
                if not os.path.lexists(folder):
                    if stage not in (None, "reserved"):
                        raise ValueError("Installation directory disappeared")
                    folder.mkdir(mode=0o700)
                    snapshots._sync_directory(manager.root)
                return
            if step == "ready":
                profile.pop("installation_step", None)
                profile.pop("installation_template", None)
                profile["snapshot_sha256"] = snapshot_digest
            else:
                profile["installation_step"] = step
            row = manager._save_binding(db, row, profile, state="ready" if step == "ready" else "preparing")
            if step == "ready":
                result = {"habitat": manager._object(row).public(), "operation_state": "completed"}
                manager._record_result(db, key, result)
                return result

    publish()
    manager._private_directory(folder)
    with snapshots.disk_lock(folder) as locked, ExitStack() as staging:
        if not locked:
            return Outcome("unknown", reason="concurrent_habitat_operation")
        publish()
        count = _prefix(folder, stage)
        if count < 3 and recheck is None:
            required = size * (2 if count < 2 else 1)
            recheck = staging.enter_context(copy_space.reserve(folder, required, manager.root, manager.disk_floor))
        binding, disk, slot = (folder / name for name in _FILES)
        if count < 2:
            image = Path(profile.get("installation_template") or manager.image)
            if pin is None:
                content, pin = snapshots.pin_content(image, template_bytes, template=True)
                if content != profile["image_sha256"]:
                    raise ValueError("Debian template changed")
        if not authorized():
            raise PermissionError("Allocation authority changed")
        identity = _binding(binding, member_id, context.scope, count >= 1)
        if count <= 1:
            publish("binding")
            manager.checkpoint("allocation_binding")
        if count < 2:
            recheck()
            snapshots.copy_disk(image, disk, template_bytes, source_pin=pin, authorize=authorized, birth_bytes=size)
            manager.checkpoint("allocation_disk_copied")
        if count >= 2 or size != template_bytes:
            snapshot_digest, disk_pin = _initial_digest(disk, size, template_bytes, profile["image_sha256"])
        else:
            snapshot_digest = profile["image_sha256"]
            disk_pin = snapshots.checked_file(disk, size)
        if count <= 2:
            publish("disk")
            manager.checkpoint("allocation_disk")
        if count < 3:
            recheck(remaining=size)
            snapshots.copy_disk(disk, slot, size, authorize=authorized, source_pin=disk_pin)
            slot_pin = snapshots.checked_file(slot, size)
        else:
            saved, slot_pin = snapshots.pin_content(slot, size)
            if saved != snapshot_digest:
                raise ValueError("Snapshot differs from the original guest")
        publish("snapshot")
        manager.checkpoint("allocation_snapshot")
        _prefix(folder, "snapshot")
        for file, before in ((binding, identity), (disk, disk_pin), (slot, slot_pin)):
            if not snapshots._unchanged(before, snapshots.checked_file(file, before.st_size)):
                raise ValueError("Installation evidence changed")
        result = publish("ready")
    manager.checkpoint("allocation_created")
    return Outcome("known", result)
