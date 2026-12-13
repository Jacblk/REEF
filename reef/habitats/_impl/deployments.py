"""Versioned host settings, independent of a guest's installed system."""

from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat

from reef._foundation import canonical, digest
from reef.capabilities.contracts import Outcome
from . import snapshots


def binary_digest(program):
    """Identify a host program by content without running it."""
    path = shutil.which(program)
    if not path:
        return None
    try:
        binary = Path(path).resolve(strict=True)
        before = binary.stat()
        if not stat.S_ISREG(before.st_mode) or before.st_mode & 0o022:
            return None
        with binary.open("rb") as source:
            if not snapshots._unchanged(before, os.fstat(source.fileno())):
                return None
            content = hashlib.file_digest(source, "sha256").hexdigest()
        return content if snapshots._unchanged(before, binary.stat()) else None
    except OSError:
        return None


def validate(settings):
    if (type(settings) is not dict or set(settings) != {
            "format", "image_sha256", "disk_bytes", "memory_mb", "vcpus", "qemu_binary", "qemu_sha256"}
            or settings["format"] != "reef-qemu-deployment-v1"
            or type(settings["qemu_binary"]) is not str or not settings["qemu_binary"].isprintable()
            or not settings["qemu_binary"].strip()):
        raise ValueError("Invalid Habitat deployment")
    for field in ("image_sha256", "qemu_sha256"):
        value = settings[field]
        if value is not None and (type(value) is not str or not re.fullmatch("[a-f0-9]{64}", value)):
            raise ValueError("Invalid Habitat fingerprint")
    for key, low, high in (("memory_mb", 128, 16384), ("vcpus", 1, 16), ("disk_bytes", 32 * 1048576, 1024**4)):
        if type(settings[key]) is not int or not low <= settings[key] <= high:
            raise ValueError("Invalid habitat resource budget")
    if settings["disk_bytes"] % 1048576:
        raise ValueError("Invalid habitat disk budget")
    return settings


def describe(image_sha256, memory_mb, vcpus, disk_mb, binary):
    if type(disk_mb) is not int:
        raise ValueError("Invalid habitat disk budget")
    return validate({"format": "reef-qemu-deployment-v1", "image_sha256": image_sha256,
                     "memory_mb": memory_mb, "vcpus": vcpus, "disk_bytes": disk_mb * 1048576,
                     "qemu_binary": binary, "qemu_sha256": binary_digest(binary)})


def legacy_signature(profile, settings):
    """Only the exact previous settings can witness a v1 deployment."""
    old = {key: value for key, value in settings.items() if key not in {"format", "qemu_sha256"}}
    hardware = [profile[field] for field in ("memory_mb", "vcpus", "disk_bytes")]
    if hardware == [old["memory_mb"], old["vcpus"], old["disk_bytes"]] and not profile.get("data_disks"):
        return digest(old)
    return digest([digest(old), hardware, profile.get("data_disks", [])])


def signature(profile):
    """Bind the effective hardware and both runtime choices to this guest."""
    validate(profile["deployment"])
    previous = profile.get("previous_deployment")
    if previous is not None:
        validate(previous)
    # Include the installation progress, source and saved slot. Losing a
    # committed file must never look like an earlier, resumable step.
    return digest(profile)


def pin_legacy(db, settings, image):
    """Preserve matching legacy settings before an operator replaces defaults."""
    for row in db.execute("SELECT * FROM allocations WHERE profile IS NOT NULL").fetchall():
        try:
            profile = json.loads(row["profile"])
            if ("deployment" in profile or profile.get("image_sha256") != settings["image_sha256"]
                    or "host_port_start" not in profile or row["configuration"] != legacy_signature(profile, settings)):
                continue
            profile["deployment"] = settings
            if row["state"] == "preparing" and image is not None:
                profile["installation_template"] = str(image)
            updated = signature(profile)
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
        db.execute("UPDATE allocations SET profile=?,configuration=? WHERE member_id=?",
                   (canonical(profile), updated, row["member_id"]))


def _compatibility(manager, current, target):
    from .qemu import LinuxQemuDriver

    if target["image_sha256"] is None or target["format"] != current["format"]:
        return "unconfirmed"
    before, after = current["qemu_sha256"], target["qemu_sha256"]
    if after is not None and binary_digest(target["qemu_binary"]) != after:
        return "runtime_unavailable"
    if isinstance(manager.driver, LinuxQemuDriver) and after is None:
        return "runtime_unavailable"
    if before != after or before is None and current["qemu_binary"] != target["qemu_binary"]:
        return "runtime_verification_required" if after else "unconfirmed"
    return "compatible"


def preview(manager, context, target):
    """This is a version and space estimate. Verify actual files at offline commit."""
    if not manager._allowed(context, "preview_deployment", None):
        raise PermissionError("Deployment inventory is not visible")
    version = digest(target)
    changed = sorted(key for key in target if target[key] != manager.deployment[key])
    affected, reversible = [], []
    with manager._db() as db:
        rows = db.execute("SELECT * FROM allocations WHERE scope=? AND state!='retired' ORDER BY member_id",
                          (context.scope,)).fetchall()
    for row in rows:
        member = row["member_id"]
        if manager._inventory_identity(context, member) == "removed" or manager.members.enrollment_closed(context, member):
            continue
        info = {"member_id": member, "version": None, "state": "unknown",
                "compatibility": "unconfirmed", "additional_guest_bytes": 0}
        try:
            profile = json.loads(row["profile"])
            if row["configuration"] != signature(profile):
                raise ValueError("Unverified source configuration")
            pinned = profile["deployment"]
            info["version"] = digest(pinned)
            if "previous_deployment" in profile:
                reversible.append({"member_id": member, "version": info["version"],
                                   "target_version": digest(profile["previous_deployment"])})
            if info["version"] == version:
                continue
            if row["state"] == "preparing":
                info["state"] = "preparing"
            else:
                vm = manager.allocation(context, member)
                info["state"] = vm.state
                info["compatibility"] = (_compatibility(manager, pinned, target)
                                         if vm.state in {"ready", "stopped"} else "offline_required")
        except (ValueError, TypeError, KeyError, OSError):
            pass
        affected.append(info)
    return {"current_version": manager.configuration, "target_version": version,
            "target_runtime_sha256": target["qemu_sha256"], "changed_defaults": changed,
            "affected": affected, "rollback": reversible, "additional_guest_bytes": 0}


def _verify_guest(vm, profile):
    """Check host bindings and the chosen slot without interpreting guest data."""
    expected = canonical({"principal": vm.member_id, "scope": vm.scope}).encode("ascii")
    binding = vm.runtime_dir / "member.json"
    snapshots.checked_file(binding, len(expected))
    if binding.read_bytes() != expected:
        raise ValueError("Guest identity changed")
    snapshots.check_disks(vm)
    content, _ = snapshots.pin_content(vm.runtime_dir / "snapshot.raw", vm.disk_bytes)
    if content != profile.get("snapshot_sha256"):
        raise ValueError("Snapshot is not the saved version")


def migrate(manager, context, action, request, operation_id, key):
    """Switch only the verified runtime binding. Never rewrite the guest or its slot."""
    member = request["member_id"]
    row, instance = manager._rows(member)
    if refused := manager._mutation_refusal(context, row):
        return refused
    profile = json.loads(row["profile"])
    source = profile["deployment"]
    target = manager.deployment if action == "migrate_deployment" else profile.get("previous_deployment")
    if (target is None or target == source or digest(source) != request["expected_version"]
            or digest(target) != request["target_version"]):
        return Outcome("rejected", reason="habitat_deployment_changed")
    vm = manager._object(row, instance)
    with snapshots.disk_lock(vm.runtime_dir) as locked:
        if not locked:
            return Outcome("rejected", reason="concurrent_habitat_operation")
        if not manager._release_confirmed(context, member, vm.start_id):
            return Outcome("rejected", reason="stopped_habitat_required")
        try:
            _verify_guest(vm, profile)
        except (OSError, ValueError):
            return Outcome("rejected", reason="habitat_disk_unconfirmed")
        compatibility = _compatibility(manager, source, target)
        if compatibility != "compatible" and not (
                compatibility == "runtime_verification_required"
                and request.get("verified_runtime") == target["qemu_sha256"]):
            return Outcome("rejected", reason="habitat_runtime_unverified")
        profile.update(deployment=target, previous_deployment=source)
        current = manager._object({**row, "profile": canonical(profile)}, instance)
        state = "stopped" if instance else "ready"
        result = {"action": action, "operation_state": "completed",
                  "request_digest": digest([action, {**request, "operation_id": operation_id}]),
                  "habitat": replace(current, state=state).public(), "previous_version": digest(source)}
        with manager._publication(row) as db:
            if db is None:
                return Outcome("rejected", reason="concurrent_habitat_operation")
            if not manager._admitted(context, action, member, operation_id, request):
                return Outcome("rejected", reason="not_authorized")
            manager._reserve(db, context, action, member, operation_id, key, vm.start_id, arguments=request)
            manager._save_binding(db, row, profile)
            manager._record_result(db, key, result)
            manager.checkpoint(action + "_publishing")
        manager.checkpoint(action + "_published")
        return Outcome("known", result)
