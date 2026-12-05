"""Explicit offline evidence, never inferred from a mock model's existence."""

import time
from uuid import uuid4


def observe(core, account_id="0" * 32):
    return core.observe_resources(account_id, {
        "source": "authorized_offline_fixture", "observed_at_ns": time.time_ns(),
        "valid_for_seconds": 3600, "authorization": "authorized", "availability": "available",
        "included_only": "verified", "experiment": {"configured_fraction": .15,
            "enforcement": "verified", "measured_fraction": .01}}, uuid4().hex)


def prepare(core):
    if core.resource_snapshot()["supply"] is None:
        core.configure_resources({"worker_slots": 2, "reserve_slots": 0,
            "source": "authorized_offline_fixture", "observed_at_ns": time.time_ns()}, uuid4().hex)
        core.verify_account("0" * 32)
        observe(core)
    return core
