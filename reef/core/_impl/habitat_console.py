"""Hardware-only decision projections for the operator's QEMU console."""

from reef._foundation import digest
from reef.capabilities.contracts import json_copy
from .accounts import identifier, reply
from .decision import consult


def defaults(core):
    return {key: core.profile[key] for key in ("vcpus", "memory_mb", "disk_mb")}


def hardware(core, member_id):
    observed = core.execute("habitats", "read", {"member_id": identifier(member_id)})
    if observed["status"] != "known":
        return None
    value = observed["result"]["habitat"]
    return {key: value[key] for key in (
        "state", "memory_mb", "vcpus", "disk_bytes", "data_disk_bytes") if key in value}


def _choices(initial, current, baseline):
    """The model selects a fixed proposal. It cannot supply command arguments."""
    choices = {"keep": {}}
    cpu, ram = ((baseline if initial else current)[key] for key in ("vcpus", "memory_mb"))
    for name, cores, memory in (
            ("baseline", baseline["vcpus"], baseline["memory_mb"]),
            ("reduce", max(1, cpu // 2), max(128, ram // 2)),
            ("expand", min(16, cpu * 2), min(16384, ram * 2))):
        settings = {"vcpus": cores, "memory_mb": memory}
        if initial:
            settings["disk_mb"] = baseline["disk_mb"]
        elif (cores, memory) == (cpu, ram):
            continue
        if settings not in choices.values():
            choices[name] = settings
    if not initial:
        choices["append"] = {"append_disk_mb": baseline["disk_mb"]}
    return choices


def suggest(core, member_id):
    if core._decision_model is None:
        return reply("rejected", reason="decision_model_not_configured")
    observed = hardware(core, member_id)
    if observed is None:
        return reply("rejected", reason="member_unavailable")
    if observed["state"] not in {"unavailable", "ready", "stopped", "running"}:
        return reply("rejected", reason="original_habitat_unresolved")
    initial = observed["state"] == "unavailable"
    choices = _choices(initial, observed, defaults(core))
    capacity = core.resource_snapshot().get("capacity") or {}
    projection = {
        "hardware": observed, "options": choices,
        "capacity": {key: capacity[key] for key in (
            "usable_slots", "available_slots", "reserve_slots", "limiting_reasons") if key in capacity},
    }
    revision = digest([member_id, observed])
    candidates = [{"id": name, "description": (
        "Make no change." if not settings else
        "Append one permanent data disk. Existing disks cannot be removed." if name == "append" else
        "Allocate a first disk and set CPU and RAM." if initial else
        "Set CPU and RAM while the VM is off. Leave all disks unchanged.")}
        for name, settings in choices.items()]
    if core._resources.host_frozen():
        return reply("rejected", reason="host_exhaustion_admission_frozen")
    decision = consult(core._decision_model, json_copy(projection), candidates,
        purpose="Recommend QEMU hardware within host capacity. Disk and memory units are MiB.",
        snapshot_revision=revision, policy_revision="qemu-hardware-v1")
    selected = decision.get("candidate_id")
    if decision["status"] != "selected" or type(selected) is not str or selected not in choices:
        return reply("rejected", reason=decision["reason"])
    return reply("known", {
        "candidate_id": selected, "settings": choices[selected],
        "action": "allocate" if initial else "configure", "snapshot_revision": revision,
    })
