"""Service-owned measurement and containment of host resource exhaustion."""

import re
import threading
import time
from uuid import uuid4

from .measurements import observe_host


_SITUATION = "host_collapse_resource_use"
_FRESH_NS = 10 * 1_000_000_000


class HostPressure:
    """Escalate only on fresh repeated observations. Never replay a stop."""

    def __init__(self, core, memory_mb, storage_mb, stop_members, sample):
        if any(type(n) is not int or not 1 <= n <= (2**63 - 1) // 1048576 for n in (memory_mb, storage_mb)):
            raise ValueError("Pressure thresholds must be positive MiB counts")
        if (type(stop_members) not in (tuple, list)
                or any(type(m) is not str or not re.fullmatch(r"[0-9a-f]{32}", m) for m in stop_members)):
            raise ValueError("Pressure stops require explicit member IDs")
        if sample is not None and not callable(sample):
            raise ValueError("Host sampler must be callable")
        self.core = core
        self.minimum = {"memory": memory_mb * 1048576, "storage": storage_mb * 1048576}
        self.members = tuple(dict.fromkeys(stop_members))
        self.sample = sample if sample is not None else observe_host
        self._gate = threading.Lock()
        self._shutdown = threading.Event()
        self._worker = None
        self.status = {"state": "not_checked", "reason": None}
        self._last = 0
        self._low = set()

    def start(self):
        self._shutdown.clear()
        self._low.clear()
        self.poll()
        self._worker = threading.Thread(target=self._loop, name="reef-host-pressure", daemon=False)
        self._worker.start()

    def close(self):
        self._shutdown.set()
        if self._worker is not None and self._worker.ident is not None:
            self._worker.join()
        self._worker = None

    def _loop(self):
        while not self._shutdown.wait(1.0):
            self.poll()

    def poll(self):
        with self._gate:
            if self._shutdown.is_set():
                return {"state": "stopping", "reason": "service_stopping"}
            if not self.core._execution.owned:
                raise RuntimeError("Host monitoring requires the service owner")
            try:
                self.status = self._observe()
            except Exception:
                self._low.clear()
                # Keep the last durable freeze. A failed probe cannot authorize
                # either stopping another process or lifting containment.
                self.status = {"state": "unavailable", "reason": "host_observation_unavailable"}
            return dict(self.status)

    def _measurement(self, episode):
        reading = self.sample(self.core.root)
        at = reading["observed_at_ns"]
        if type(at) is not int or at <= self._last or not 0 <= time.time_ns() - at <= _FRESH_NS:
            raise ValueError("A fresh host measurement is required")
        if at - self._last > _FRESH_NS:
            self._low.clear()
        self._last = at
        minimum = episode["minimum"] if episode else self.minimum
        facts = {"observed_at_ns": at, "authorized_count": len(self.members),
                 "pending_stops": len(episode["stops"]) if episode else 0}
        low, incomplete, triggered = [], False, set()
        for key in self.minimum:
            available = reading[key]["available_bytes"]
            limit = max(minimum[key], self.minimum[key])
            facts[key + "_minimum_bytes"] = limit
            if type(available) is not int or available < 0:
                incomplete = True
                continue
            facts[key + "_available_bytes"] = available
            if available <= limit:
                low.append(key)
            # An earlier deployment's stricter floor can delay restoration.
            # It cannot extend current authorization to stop a member.
            if available <= self.minimum[key]:
                triggered.add(key)
        escalate = self._low & triggered
        self._low = set() if incomplete else triggered
        return facts, low, incomplete, escalate

    def _observe(self):
        self.core._current()
        ledger = self.core._resources
        episode = ledger.host_pressure()
        facts, low, incomplete, escalate = self._measurement(episode)
        at = facts["observed_at_ns"]
        if low and episode is None:
            ledger.freeze_admissions(_SITUATION, uuid4().hex,
                pressure={"observed_at_ns": at, "minimum": self.minimum})
            episode = ledger.host_pressure()
        if incomplete:
            return {**facts, "state": "unavailable", "reason": "host_observation_unavailable"}
        if episode is None:
            return {**facts, "state": "normal", "reason": None}
        pending = [member for member, target in episode["stops"].items() if not self._released(member, target)]
        facts["pending_stops"] = len(pending)
        if escalate:
            selected = self._stop_one(episode, at, "_and_".join(sorted(escalate)) + "_pressure")
            if selected:
                facts["pending_stops"] += 1
                return {**facts, **selected, "state": "stopping"}
        if pending:
            return {**facts, "state": "awaiting_release", "reason": "release_unconfirmed",
                    "member_id": pending[0], **episode["stops"][pending[0]]}
        if low:
            reason = "no_authorized_target" if escalate else "_and_".join(low) + "_pressure"
            return {**facts, "state": "frozen", "reason": reason}
        if not 0 <= time.time_ns() - at <= _FRESH_NS:
            raise ValueError("Host sample expired during release checks")
        result = ledger.restore_admissions({"source": "host_pressure_monitor", "observed_at_ns": at,
            "safe_headroom": True}, ledger.fresh_id(), pressure_id=episode["operation_id"])
        if result["status"] != "known":
            return {**facts, "state": "frozen", "reason": result["reason"]}
        if result["result"]["admission_frozen"]:
            return {**facts, "state": "frozen", "reason": "independent_host_freeze"}
        return {**facts, "state": "restored", "reason": None}

    def _habitat(self, member):
        result = self.core.execute("habitats", "read", {"member_id": member})
        return (result.get("result") or {}).get("habitat") or {}

    def _released(self, member, target):
        # An interrupt receipt says nothing about a VM or even the local
        # worker. Preserve unresolved remote grants and all retained bytes.
        owner = self.core._resources.owner(member)
        if owner and owner["worker"]:
            return False
        # A failed read at escalation can also yield no start ID. Inspect
        # retained runtime evidence even if the member has since been removed.
        try:
            return self.core.habitats.release_confirmed(self.core.context, member, target["start_id"])
        except (ValueError, OSError):
            return False

    def _stop_one(self, episode, at, reason):
        ledger = self.core._resources
        for member in self.members:
            if member in episode["stops"]:
                continue
            vm = self._habitat(member)
            owner = ledger.owner(member)
            if not (owner and owner["worker"]) and vm.get("state") != "running" and not vm.get("io_error"):
                continue
            if self._shutdown.is_set() or not 0 <= time.time_ns() - at <= _FRESH_NS:
                break
            start = vm.get("start_id") if vm.get("state") in {"running", "unknown"} else None
            target = {"control_id": uuid4().hex, "stop_id": uuid4().hex, "start_id": start}
            ledger.reserve_pressure_stop(episode["operation_id"], member, target)
            expires = self.core._decision_clock() + 60 * 1_000_000_000
            result = self.core.execute_decision("emergency_stop", target["control_id"],
                actor={"kind": "core", "situation": _SITUATION}, member_id=member,
                reason=reason, scope="host", expires_at_ns=expires)
            if not (result.get("result") or {}).get("effective"):
                reason = "pressure_control_unconfirmed"
            elif start is not None and self.core._decision_clock() < expires:
                self.core._stop_pressure_habitat(member, start, target["stop_id"], expires)
            return {"member_id": member, **target, "reason": reason}
