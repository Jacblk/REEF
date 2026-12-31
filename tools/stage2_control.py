"""Process-local Stage 2 admission for a single authorized pilot owner.

The controller still owns durable request recording, final transport checks,
read-only lookups, isolation and shutdown. Never resume by creating a new gate.
"""

import re
from threading import Lock
from time import monotonic_ns
from uuid import uuid4

from reef.brains.contracts import ModelRequestBlocked, ModelRequestPolicy, ModelStepError


# Freeze the same transport policy for every seat and compaction. Only the
# product owns retries. A connection attempt never consumes a gate handoff.
PILOT_REQUEST_POLICY = ModelRequestPolicy(first_response_seconds=90, idle_seconds=90,
                                          total_seconds=90, max_retries=2, backoff_seconds=1)


def _identifier(value):
    return type(value) is str and re.fullmatch("[0-9a-f]{32}", value) is not None


class PilotGate:
    """Use one monotonic anchor for Solo A, Pair and Solo B, including handovers."""

    def __init__(self, profiles, *, clock=monotonic_ns):
        self._plan = []
        identities = set()
        for (profile, seats), labels, offset in zip(profiles, ("A", "AB", "B"), (0, 8100, 16200),
                                                     strict=True):
            if type(seats) is not dict or set(seats) != set(labels):
                raise ValueError("Unexpected pilot seats")
            for identity in (profile, *seats.values()):
                if not _identifier(identity) or identity in identities:
                    raise ValueError("Expected separate pilot identities")
                identities.add(identity)
            self._plan.append((profile, dict(seats), offset))
        self._clock = clock
        self._lock = Lock()
        self._anchor = None
        self._active = self._frozen = self._stopped = False
        self._stop_reason = None
        self._used = set()
        self._pending = {}
        self._unknown = set()
        self._handoffs = set()
        self._isolated = {}
        self._offered = {}
        self._withheld = set()
        self._control_ids = {profile: uuid4().hex for profile, _, _ in self._plan}

    def bind(self, profile):
        """Bind a trusted Core dispatch observer to one planned profile."""
        if profile not in self._control_ids:
            raise ValueError("Unplanned pilot profile")
        return _DispatchControl(self, profile, self._control_ids[profile])

    def _second(self):
        return (self._clock() - self._anchor) // 10**9 - self._plan[0][2]

    def _halt(self, reason):
        self._stopped = True
        self._stop_reason = self._stop_reason or reason

    def status(self):
        """Separate irreversible admission closure from recoverable pending evidence."""
        with self._lock:
            return {"active": self._active, "frozen": self._frozen, "stopped": self._stopped,
                    "pending": len(self._pending), "unresolved": len(self._unknown) + len(self._isolated),
                    "isolated": len(self._isolated),
                    "stop_reason": self._stop_reason}

    def schedule(self, profile):
        """Return absolute monotonic targets after the first readiness check."""
        with self._lock:
            if self._anchor is None:
                raise ValueError("Pilot has no time anchor")
            for planned, _, offset in self._plan:
                if profile == planned:
                    start = self._anchor + offset * 10**9
                    return {"open_ns": start, "offers_ns": (start + 900 * 10**9, start + 4500 * 10**9),
                            "cutoff_ns": start + 7080 * 10**9, "freeze_ns": start + 7200 * 10**9}
            raise ValueError("No remaining window for this profile")

    def open(self, profile):
        """Call once per ready profile, after checking the previous release."""
        with self._lock:
            if self._stopped or self._active or not self._plan or profile != self._plan[0][0]:
                return False
            if self._anchor is None:
                self._anchor = self._clock()
            else:
                second = self._second()
                if second > 0:
                    self._halt("handover_window_missed")
                if second != 0:
                    return False
            self._active = True
            return True

    def _present(self, profile, member):
        return (self._active and not self._stopped and not self._frozen
                and profile == self._plan[0][0] and member in self._plan[0][1].values())

    def _current(self, profile, member):
        return self._present(profile, member) and (profile, member) not in self._isolated

    def _claim(self, operation, member, kind):
        if not _identifier(operation) or operation in self._used:
            return False
        self._used.add(operation)
        self._pending[operation] = (member, kind)
        return True

    def _offer_due(self, profile, member, case):
        return (self._present(profile, member) and case in ("A1", "A2", "B1", "B2")
                and self._plan[0][1].get(case[0]) == member
                and case not in self._offered and case not in self._withheld
                and self._second() == (900 if case[1] == "1" else 4500))

    def offer(self, profile, member, case, operation):
        """Admit the original offer once. Delivery and access need separate proof."""
        with self._lock:
            if (not self._offer_due(profile, member, case) or (profile, member) in self._isolated
                    or not self._claim(operation, member, "offer")):
                return False
            self._offered[case] = operation
            return True

    def withhold_offer(self, profile, member, case, original):
        """Account for a blocked time slot without admitting a message or wake."""
        with self._lock:
            if (not self._offer_due(profile, member, case) or not _identifier(original)
                    or self._isolated.get((profile, member)) != original):
                return False
            self._withheld.add(case)
            return True

    def admit(self, profile, member, kind, operation):
        """Check at final handoff. A queued intent is never a send permit."""
        with self._lock:
            return (kind in ("model", "tool", "compaction") and self._current(profile, member)
                    and 0 <= self._second() < 7080 and self._claim(operation, member, kind))

    def can_dispatch(self, profile, member):
        """A pre-connect check never authorizes the subsequent handoff."""
        with self._lock:
            return self._current(profile, member) and 0 <= self._second() < 7080

    def check(self, profile, member, kind, operation):
        with self._lock:
            if not _identifier(operation) or kind not in ("model", "compaction", "tool"):
                return False
            if operation in self._used and self._pending.get(operation) != (member, kind):
                return False
            # Only a model response already in flight may drain after cutoff.
            end = 7200 if kind != "tool" and operation in self._pending else 7080
            return self._current(profile, member) and 0 <= self._second() < end

    def guest_send(self, profile, member, operation):
        """Recheck the original tool admission after guest connection setup."""
        with self._lock:
            if not self._current(profile, member) or not 0 <= self._second() < 7080:
                return False
            if operation is None:  # Read-only commands have no guest mutation ID.
                return (member, "tool") in self._pending.values()
            return self._pending.get(operation) == (member, "tool")

    def observe_read(self, profile, member, path):
        """Allow independent slot readback through freeze, until stop or release."""
        with self._lock:
            if not self._active or self._stopped or self._plan[0][0] != profile or type(path) is not str:
                return False
            seats = self._plan[0][1]
            match = re.fullmatch(r"trial-([AB])[12](-peer)?\.json", path)
            if not match or member not in seats.values() or match[1] not in seats:
                return False
            owner = seats[match[1]]
            return owner != member if match[2] else owner == member

    def observe(self, profile, operation, status):
        if not self.settle(operation, status, profile=profile):
            return False
        with self._lock:
            return not self._stopped

    def model_handoff(self, profile, member, kind, operation):
        """Call once at the POST boundary instead of an assertion or cached permit."""
        with self._lock:
            if _identifier(operation) and operation in self._used:
                self._halt("duplicate_handoff")
                raise ModelStepError("model_stream_unconfirmed", uncertain=True, delivery="possibly_sent")
            if (kind not in ("model", "compaction") or not self._current(profile, member)
                    or not 0 <= self._second() < 7080 or not self._claim(operation, member, kind)):
                raise ModelRequestBlocked("dispatch_admission_denied")
            self._handoffs.add(operation)

    def isolate_response(self, profile, member, kind, operation, *, delivery, tool_side_effects):
        """Permanently fence a single stateless POST after independent transport checks.

        Only the trusted owner can attest the original handoff and absence of
        tool effects. A generic unknown observation still stops all admission.
        """
        with self._lock:
            if (not self._current(profile, member) or kind not in ("model", "compaction")
                    or not _identifier(operation) or operation not in self._handoffs
                    or self._pending.get(operation) != (member, kind)
                    or delivery not in ("response_received", "possibly_sent") or tool_side_effects is not False
                    or not 0 <= self._second() < 7200
                    or any(m == member and op != operation for op, (m, _) in self._pending.items())):
                self._halt("invalid_response_isolation")
                return False
            self._isolated[profile, member] = operation
            self._handoffs.remove(operation)
            del self._pending[operation]
            return True

    def isolated_operation(self, profile, member):
        """Return the unresolved original even after the observation window closes."""
        with self._lock:
            return self._isolated.get((profile, member))

    def settle(self, operation, status, *, profile=None):
        """Record a terminal observation or halt. Lookup remains outside admission."""
        with self._lock:
            if (not _identifier(operation) or operation not in self._pending
                    or profile is not None and profile != self._plan[0][0]):
                # Close in the same critical section. No peer may dispatch
                # between detecting lost coverage and reporting the refusal.
                self._halt("invalid_observation")
                return False
            if self._second() >= 7200:
                self._halt("settlement_after_cutoff")
            if status == "unknown":
                self._unknown.add(operation)
                self._halt("operation_unconfirmed")
            elif status in ("known", "rejected"):
                # A subsequent lookup can prove a local effect. It cannot
                # recover a stateless provider response or its usage.
                _, kind = self._pending[operation]
                if operation in self._unknown and (status == "rejected" or kind in ("model", "compaction")):
                    return False
                del self._pending[operation]
                self._handoffs.discard(operation)
                self._unknown.discard(operation)
                if status == "rejected" and operation in self._offered.values():
                    self._halt("offer_rejected")
            else:
                self._halt("invalid_observation")
                return False
            return True

    def can_submit(self, profile, member):
        """Only observe the output of admitted work during the drain window."""
        with self._lock:
            return self._current(profile, member) and 0 <= self._second() < 7200

    def _observational(self, profile):
        return any(p == profile for p, _ in self._isolated)

    def freeze(self, profile, *, observational=False):
        with self._lock:
            if not self._active or self._stopped or self._frozen or self._plan[0][0] != profile:
                return False
            second = self._second()
            if second < 7200 or observational is not self._observational(profile):
                return False
            slots = len(self._offered) + len(self._withheld)
            if second != 7200 or self._pending or slots != 2 * len(self._plan[0][1]):
                self._halt("freeze_window_missed" if second != 7200 else "incomplete_coverage")
                return False
            self._frozen = True
            return True

    def release(self, profile, *, observational=False):
        """Call only after independent reconciliation and verified resource release."""
        with self._lock:
            if (self._stopped or not self._frozen or self._plan[0][0] != profile
                    or observational is not self._observational(profile)):
                return False
            self._plan.pop(0)
            self._active = self._frozen = False
            self._offered.clear()
            self._withheld.clear()
            return True

    def stop(self):
        with self._lock:
            self._halt("operator_stop")


class _DispatchControl:
    """Observe original external outcomes separately from local resource settlement."""

    def __init__(self, gate, profile, identity):
        self.gate, self.profile, self.identity = gate, profile, identity

    def check(self, member, kind, operation):
        return self.gate.check(self.profile, member, kind, operation)

    def guest_send(self, member, operation):
        return self.gate.guest_send(self.profile, member, operation)

    def observe_read(self, member, path):
        return self.gate.observe_read(self.profile, member, path)

    def handoff(self, member, kind, operation):
        if kind == "tool":
            return self.gate.admit(self.profile, member, kind, operation)
        self.gate.model_handoff(self.profile, member, kind, operation)
        return True

    def observe(self, operation, status):
        return self.gate.observe(self.profile, operation, status)
