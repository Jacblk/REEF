"""Conservative host sizing for deployment, live worker grants and VM launches."""

_DEFAULTS = {
    "host_cpus": 1, "host_memory_mb": 256,
    "laya_cpus": 0, "laya_memory_mb": 0,
    "model_cpus": 0, "model_memory_mb": 0,
    "vm_cpus": 1, "vm_memory_mb": 128,
}


def validate_peaks(peaks):
    if type(peaks) is not dict or peaks.keys() - (_DEFAULTS.keys() | {"worker_slots", "reserve_slots"}):
        raise ValueError("Expected a host peak configuration")
    for key, value in peaks.items():
        minimum = 0 if key.startswith(("laya_", "model_")) else 1
        maximum = 128 if key.endswith("_slots") else 2**31 - 1
        if type(value) is not int or not minimum <= value <= maximum:
            raise ValueError("Invalid peak or control reserve")
    if peaks.get("reserve_slots", 1) > peaks.get("worker_slots", 128):
        raise ValueError("The reserve cannot exceed the authorized supply")
    return dict(peaks)


def assess(measured, profile, vm, *, occupied=0, peaks=None, supply=None, blocked=None):
    """A trusted permit ceiling cannot raise the limits of the observed machine."""
    proposed = peaks is not None
    configured = peaks if proposed else (supply or {}).get("peaks", {})
    budget = {key: configured.get(key, default) for key, default in _DEFAULTS.items()}
    reserve = (supply or {}).get("reserve_slots", configured.get("reserve_slots", 1))
    workers = (supply or {}).get("worker_slots", configured.get("worker_slots", 128))
    limits = {"members": profile["max_members"], "permits": workers - reserve}
    reasons = {"members": "member_capacity", "permits": "worker_supply"}
    complete = vm is not None
    if vm is None:
        limits["vm"] = 0
        reasons["vm"] = "qemu_capacity_unknown"
    else:
        budget["vm_memory_mb"] = max(budget["vm_memory_mb"], vm[0])
        budget["vm_cpus"] = max(budget["vm_cpus"], vm[1])
    for resource, unit, observed in (
        ("cpu", "cpus", measured.get("cpu_count")),
        ("memory", "memory_mb", measured.get("memory", {}).get("available_bytes")),
    ):
        if type(observed) is not int or observed < 0:
            complete = False
            limits[resource] = 0
            reasons[resource] = "host_" + resource + "_unknown"
            continue
        if resource == "memory":
            observed //= 1048576
        remaining = observed - budget["host_" + unit] - budget["laya_" + unit]
        limits[resource] = max(0, remaining // (budget["model_" + unit] + budget["vm_" + unit]))
        reasons[resource] = "host_" + resource + "_capacity"
    usable = min(limits.values())
    limiting = [reasons[key] for key, count in limits.items() if count == usable]
    if supply is None and not proposed:
        limiting.insert(0, "resource_supply_unconfigured")
        usable = 0
    if blocked is not None:
        limiting.insert(0, blocked)
    if occupied and occupied >= usable:
        limiting.append("local_capacity_busy")
    return {"usable_slots": usable, "available_slots": 0 if blocked else max(0, usable - occupied),
            "occupied_slots": occupied, "reserve_slots": reserve, "limits": limits,
            "limiting_reasons": limiting, "peaks": budget, "proposed": proposed,
            "measurement_complete": complete}
