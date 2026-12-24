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


def assess(measured, profile, vm, *, occupied=0, peaks=None, supply=None, blocked=None,
           commitments=(), launching=False):
    """A trusted permit ceiling cannot raise the limits of the observed machine."""
    proposed = peaks is not None
    configured = peaks if proposed else (supply or {}).get("peaks", {})
    budget = {key: configured.get(key, default) for key, default in _DEFAULTS.items()}
    reserve = (supply or {}).get("reserve_slots", configured.get("reserve_slots", 1))
    workers = (supply or {}).get("worker_slots", configured.get("worker_slots", 128))
    limits = {} if launching else {"permits": workers - reserve}
    if vm is not None and not launching and profile["max_members"] is not None:
        limits["members"] = profile["max_members"]
    reasons = {"members": "member_capacity", "permits": "worker_supply"}
    complete = commitments is not None
    if not complete:
        limits["vm"] = 0
        reasons["vm"] = "qemu_capacity_unknown"
    # The VM floor is per existing runtime. A future default or a large new
    # guest does not change the price of other running members' activities.
    committed = {"memory_mb": sum(max(budget["vm_memory_mb"], m) for m, _ in commitments or ()),
                 "cpus": sum(max(budget["vm_cpus"], c) for _, c in commitments or ())}
    if vm is not None:
        budget["vm_memory_mb"] = max(budget["vm_memory_mb"], vm[0])
        budget["vm_cpus"] = max(budget["vm_cpus"], vm[1])

    calculation = {}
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
        remaining -= committed[unit]
        # Keep the previous minimum scheduling unit for a worker even when
        # the provider runs elsewhere and no local model peak was specified.
        worker = max(_DEFAULTS["vm_" + unit], budget["model_" + unit])
        if launching:
            remaining -= occupied * worker
            incremental = budget["vm_" + unit]
        elif vm is not None:
            incremental = budget["model_" + unit] + budget["vm_" + unit]
        else:
            incremental = worker
        calculation[resource] = {"unit": "MiB" if resource == "memory" else "cpus", "observed": observed,
                                 "host_reserve": budget["host_" + unit], "laya_reserve": budget["laya_" + unit],
                                 "runtime_commitments": committed[unit] if commitments is not None else None,
                                 "occupied_workers": occupied * worker if launching else 0,
                                 "remaining": remaining if commitments is not None else None, "per_slot": incremental}
        limits[resource] = max(0, remaining // incremental)
        reasons[resource] = "host_" + resource + "_capacity"
    usable = min(limits.values())
    limiting = [reasons[key] for key, count in limits.items() if count == usable]
    if supply is None and not proposed:
        limiting.insert(0, "resource_supply_unconfigured")
        usable = 0
    if blocked is not None:
        limiting.insert(0, blocked)
    if not launching and occupied and occupied >= usable:
        limiting.append("local_capacity_busy")
    return {"usable_slots": usable, "available_slots": 0 if blocked else max(0, usable - (0 if launching else occupied)),
            "runtime_commitments": committed if complete else None,
            "occupied_slots": occupied, "reserve_slots": reserve, "limits": limits,
            "limiting_reasons": limiting, "peaks": budget, "proposed": proposed,
            "measurement_complete": complete, "calculation": calculation}
