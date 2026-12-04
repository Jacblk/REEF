"""Core-owned, member-bound QEMU habitats with original-operation recovery.

Frozen: bug and security fixes only. ``reef.brains.agent`` is the product path being extended.
"""

from .contracts import QemuAllocation
from ._impl.manager import QemuManager
from ._impl.capability import HabitatsAdapter

__all__ = ["QemuAllocation", "QemuManager", "HabitatsAdapter"]
