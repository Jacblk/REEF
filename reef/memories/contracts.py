"""Storage budgets for member memory and isolated synthetic fixtures."""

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


@dataclass(frozen=True)
class OrdinaryMemoryProfile:
    """Finite member and pool custody for ordinary memory.

    Retained revisions, sources, receipts and attributed bookkeeping all count.
    Withdrawal changes eligibility, never custody or consumed capacity.
    """

    max_member_bytes: int
    max_bytes: int
    max_physical_bytes: int
    reserve_bytes: int

    @classmethod
    def from_config(cls, value):
        """Retain existing byte commitments when opening the original profile."""
        fields = dict(value)
        legacy = {"max_member_records", "max_records", "max_member_operations", "max_operations"}
        if legacy.intersection(fields):
            if any(type(fields.get(name)) is not int or fields[name] < 1 for name in legacy):
                raise ValueError("Incomplete legacy memory profile")
            for name in legacy:
                del fields[name]
        if set(fields) != {"max_member_bytes", "max_bytes", "max_physical_bytes", "reserve_bytes"}:
            raise ValueError("Unknown ordinary memory profile")
        return cls(**fields)

    def __post_init__(self):
        for value, minimum, maximum in (
                (self.max_member_bytes, 1024, 2 ** 63 - 1),
                (self.max_bytes, 1024, 2 ** 63 - 1),
                (self.max_physical_bytes, 65536, 2 ** 63 - 1),
                (self.reserve_bytes, 0, 2 ** 63 - 1)):
            if type(value) is not int or not minimum <= value <= maximum:
                raise ValueError("Invalid ordinary memory capacity")
        if self.max_member_bytes > self.max_bytes:
            raise ValueError("Member capacity exceeds the memory pool")
