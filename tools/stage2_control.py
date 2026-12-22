"""Process-local Stage 2 admission for a single authorized pilot owner.

The controller still owns durable request recording, final transport checks,
read-only lookups, isolation and shutdown. Never resume by creating a new gate.
"""

import re
from threading import Lock
from time import monotonic_ns

from reef.brains.contracts import ModelRequestBlocked, ModelStepError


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
        self._used = set()
        self._pending = set()
        self._unknown = set()
        self._offered = {}

    def _second(self):
        return (self._clock() - self._anchor) // 10**9 - self._plan[0][2]

    def open(self, profile):
        """Call once per ready profile, after checking the previous release."""
        with self._lock:
            if self._stopped or self._active or not self._plan or profile != self._plan[0][0]:
                return False
            if self._anchor is None:
                self._anchor = self._clock()
            if self._second() != 0:
                return False
            self._active = True
            return True

    def _current(self, profile, member):
        return (self._active and not self._stopped and not self._frozen
                and profile == self._plan[0][0] and member in self._plan[0][1].values())

    def _claim(self, operation):
        if not _identifier(operation) or operation in self._used:
            return False
        self._used.add(operation)
        self._pending.add(operation)
        return True

    def offer(self, profile, member, case, operation):
        """Admit the original offer once. Delivery and access need separate proof."""
        with self._lock:
            if (not self._current(profile, member) or case not in ("A1", "A2", "B1", "B2")
                    or self._plan[0][1].get(case[0]) != member or case in self._offered
                    or self._second() != (900 if case[1] == "1" else 4500)
                    or not self._claim(operation)):
                return False
            self._offered[case] = operation
            return True

    def admit(self, profile, member, kind, operation):
        """Check at final handoff. A queued intent is never a send permit."""
        with self._lock:
            return (kind in ("model", "tool", "compaction") and self._current(profile, member)
                    and 0 <= self._second() < 7080 and self._claim(operation))

    def can_dispatch(self, profile, member):
        """A pre-connect check never authorizes the subsequent handoff."""
        with self._lock:
            return self._current(profile, member) and 0 <= self._second() < 7080

    def model_handoff(self, profile, member, kind, operation):
        """Call once at the POST boundary instead of an assertion or cached permit."""
        with self._lock:
            if _identifier(operation) and operation in self._used:
                self._stopped = True
                raise ModelStepError("model_stream_unconfirmed", uncertain=True, delivery="possibly_sent")
            if (kind not in ("model", "compaction") or not self._current(profile, member)
                    or not 0 <= self._second() < 7080 or not self._claim(operation)):
                raise ModelRequestBlocked("dispatch_admission_denied")

    def settle(self, operation, status):
        """Record a terminal observation or halt. Lookup remains outside admission."""
        with self._lock:
            if not _identifier(operation) or operation not in self._pending:
                return False
            if self._second() >= 7200:
                self._stopped = True
            if status == "unknown":
                self._unknown.add(operation)
                self._stopped = True
            elif status in ("known", "rejected"):
                if operation in self._unknown and status == "rejected":
                    return False
                self._pending.remove(operation)
                self._unknown.discard(operation)
                if status == "rejected" and operation in self._offered.values():
                    self._stopped = True
            else:
                self._stopped = True
                return False
            return True

    def can_submit(self, profile, member):
        """Only observe the output of admitted work during the drain window."""
        with self._lock:
            return self._current(profile, member) and 0 <= self._second() < 7200

    def freeze(self, profile):
        with self._lock:
            if not self._active or self._stopped or self._frozen or self._plan[0][0] != profile:
                return False
            second = self._second()
            if second < 7200:
                return False
            if second != 7200 or self._pending or len(self._offered) != 2 * len(self._plan[0][1]):
                self._stopped = True
                return False
            self._frozen = True
            return True

    def release(self, profile):
        """Call only after independent reconciliation and verified resource release."""
        with self._lock:
            if self._stopped or not self._frozen or self._plan[0][0] != profile:
                return False
            self._plan.pop(0)
            self._active = self._frozen = False
            self._offered.clear()
            return True

    def stop(self):
        with self._lock:
            self._stopped = True
