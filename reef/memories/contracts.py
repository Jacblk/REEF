"""Storage budgets for member memory and isolated synthetic fixtures."""

from dataclasses import InitVar, dataclass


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


_SAVED_PROFILE = object()
# A source-free "experience" with a single ASCII byte, a 32-character member
# ID and its protected revision, collection and operation receipt.
INITIAL_RECORD_BYTES = 1728
WRITE_OVERHEAD_BYTES = 65536


def physical_reserve(ceiling):
    return min(65536, ceiling // 8)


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
    _stored: InitVar[object] = None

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
        return cls(**fields, _stored=_SAVED_PROFILE)

    def __post_init__(self, _stored):
        for value, minimum, maximum in (
                (self.max_member_bytes, 1024, 2 ** 63 - 1),
                (self.max_bytes, 1024, 2 ** 63 - 1),
                (self.max_physical_bytes, 65536, 2 ** 63 - 1),
                (self.reserve_bytes, 0, 2 ** 63 - 1)):
            if type(value) is not int or not minimum <= value <= maximum:
                raise ValueError("Invalid ordinary memory capacity")
        if self.max_member_bytes > self.max_bytes:
            raise ValueError("Member capacity exceeds the memory pool")
        if _stored is not _SAVED_PROFILE:
            self.validate_initial()

    def validate_initial(self):
        """Existing profiles remain readable. A new grant must fund a first record."""
        if (self.max_member_bytes - min(16384, self.max_member_bytes // 8) < INITIAL_RECORD_BYTES
                or self.max_bytes - min(65536, self.max_bytes // 8) < INITIAL_RECORD_BYTES):
            raise ValueError("memory_capacity_exhausted")
        if self.max_physical_bytes - physical_reserve(self.max_physical_bytes) < (
                WRITE_OVERHEAD_BYTES + 4 * INITIAL_RECORD_BYTES):
            raise ValueError("memory_physical_capacity_exhausted")
