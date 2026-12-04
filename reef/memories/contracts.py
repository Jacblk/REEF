"""Bounded, explicitly synthetic admission for member memory."""

from dataclasses import dataclass


@dataclass(frozen=True)
class SyntheticMemoryProfile:
    """Trusted test-data custody declaration; not permission for real records.

    Expiry stops access and admission. The named owner remains responsible for
    removing the isolated profile; this milestone performs no physical erasure.
    Limits apply to the whole store. ``max_records`` counts retained revisions,
    including withdrawn ones. ``max_bytes`` bounds serialized record and
    receipt payloads; it is not a physical database-file quota. Row counts also
    bound the associated references and database bookkeeping.
    """

    expires_ns: int
    cleanup_owner: str
    max_records: int = 8
    max_bytes: int = 32768
    max_operations: int = 32

    def __post_init__(self):
        if (type(self.expires_ns) is not int or self.expires_ns <= 0
                or type(self.cleanup_owner) is not str or not self.cleanup_owner.strip()
                or not self.cleanup_owner.isprintable() or len(self.cleanup_owner) > 128):
            raise ValueError("A finite synthetic-data lifetime and cleanup owner are required")
        for value, maximum in ((self.max_records, 32), (self.max_bytes, 1048576),
                               (self.max_operations, 1024)):
            if type(value) is not int or not 1 <= value <= maximum:
                raise ValueError("Invalid synthetic memory capacity")
