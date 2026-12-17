"""Explicit offline evidence, never inferred from a mock model's existence."""

from contextlib import contextmanager
import tempfile
import time
from unittest.mock import patch
from uuid import uuid4


from tests.habitats._network import isolated_network


@contextmanager
def offline_host():
    """Keep mock VM and model workloads independent of the test runner's hardware."""
    def cpu_memory():
        return 4, "fixture", {"total_bytes": 16 * 1024**3, "available_bytes": 8 * 1024**3, "source": "fixture"}

    with (tempfile.TemporaryDirectory() as folder, isolated_network(folder),
          patch("reef.core._impl.measurements._cpu_memory", cpu_memory)):
        yield


def default_account_id(core):
    accounts = core.accounts_snapshot()["accounts"]
    if not accounts:
        created = core.register_account("Fixture OpenAI OAuth account", uuid4().hex)
        return created["result"]["account"]["account_id"]
    return accounts[0]["account_id"]


def bind_default_account(core, member_id):
    binding = core.member_account(member_id)
    if binding["state"] == "unbound":
        account_id = default_account_id(core)
        core.bind_account(member_id, account_id, 0, uuid4().hex)
    return core.member_account(member_id)


def observe(core, account_id=None):
    target = default_account_id(core) if account_id is None else account_id
    return core.observe_resources(target, {
        "source": "authorized_offline_fixture", "observed_at_ns": time.time_ns(),
        "valid_for_seconds": 3600, "authorization": "authorized", "availability": "available",
        "included_only": "verified"}, uuid4().hex)


def assert_expiry_and_renewal(case, account_id, member, **request):
    """Exercise the actual route grant with dated evidence and no model traffic while held."""
    core = case.core
    start = time.time_ns() - 120_000_000_000
    expired = core.observe_resources(account_id, {
        "source": "authorized_offline_fixture", "observed_at_ns": start, "valid_for_seconds": 60,
        "authorization": "authorized", "availability": "available", "included_only": "verified"}, uuid4().hex)
    case.assertEqual(expired["status"], "known", expired)
    held = core.brain(member, "run", operation_id=uuid4().hex, **request)
    case.assertEqual(held["status"], "rejected", held)
    case.assertEqual(held["reason"], "provider_observation_expired", held)
    renewed = observe(core, account_id)
    case.assertEqual(renewed["status"], "known", renewed)


def prepare(core):
    if core.resource_snapshot()["supply"] is None:
        core.configure_resources({"worker_slots": 2, "reserve_slots": 0,
            "source": "authorized_offline_fixture", "observed_at_ns": time.time_ns()}, uuid4().hex)
        account_id = default_account_id(core)
        core.verify_account(account_id)
        observe(core, account_id)
    return core
