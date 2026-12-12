"""Bounded member registration and local first-activity interface.

The embedding application constructs the registry and adapter with trusted
authorization. Runtime and registry storage details remain private.
"""

from ._impl.capability import MembersAdapter
from ._impl.registry import MemberRegistry, retention_allows_activity
from ._impl.runtime import LocalRuntime

__all__ = ["LocalRuntime", "MemberRegistry", "MembersAdapter", "retention_allows_activity"]
