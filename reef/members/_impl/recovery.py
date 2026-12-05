"""Bounded operator-only metadata exports; private member files stay outside."""

from contextlib import contextmanager
import json

from reef._foundation import canonical, recovery_read
from reef.capabilities.contracts import json_copy


MAX_ROWS = 65536
MAX_BYTES = 8 * 1048576


def _rows(database, statement, budget, project=dict):
    result = []
    for row in database.execute(statement):
        value = project(row)
        budget[0] += 1
        budget[1] += len(canonical(value).encode("ascii"))
        if budget[0] > MAX_ROWS or budget[1] > MAX_BYTES:
            raise ValueError("Member recovery metadata exceeds its finite export budget")
        result.append(value)
    return result


def _member(row):
    value = {key: row[key] for key in (
        "member_id", "creator", "scope", "identity_state", "activation_key")}
    definition = json.loads(row["definition"])
    value["definition"] = {key: definition[key] for key in (
        "member_id", "name", "created_at_ns", "retention_until_ns", "storage_bytes",
        "runtime_profile", "registry_id", "creation_key", "initial_sha256")}
    return value


@contextmanager
def snapshot(registry, context):
    if not registry._allowed(context, "recovery_snapshot", {}, None):
        raise PermissionError("Member recovery requires current operator authority")
    with recovery_read(registry.path) as database:
        configuration = registry._configuration(database)
        if (not registry._capacity_operator(database, context, configuration)
                or not registry._allowed(context, "recovery_snapshot", {}, None)):
            raise PermissionError("Member recovery requires current operator authority")
        if database.execute("PRAGMA user_version").fetchone()[0] != 1:
            raise ValueError("Unknown member recovery schema")
        budget = [0, 0]
        value = {"format": "reef-members-recovery-v1", "observation": "journal_only",
            "coverage": "metadata_only",
            "configuration": {key: configuration[key] for key in (
                "format", "registry_id", "max_members", "capacity_bytes",
                "max_active", "max_retention_seconds")},
            "members": _rows(database, """SELECT member_id, creator, scope, definition,
                identity_state, activation_key FROM members ORDER BY member_id""", budget, _member),
            "operations": _rows(database, """SELECT operation_key, caller, scope, operation_id,
                action, arguments_hash, member_id, phase, activation_id FROM operations
                ORDER BY operation_key""", budget),
            "display_names": [], "capacity_operations": [],
            "uncovered": ["private_initial_notes", "private_runtime", "executions"]}
        tables = {row[0] for row in database.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "display_names" in tables:
            value["display_names"] = _rows(database,
                "SELECT member_id, name FROM display_names ORDER BY member_id", budget)
        if "capacity_operations" in tables:
            value["capacity_operations"] = _rows(database, """SELECT operation_key, caller,
                scope, operation_id, arguments_hash, created_at_ns,
                'expand_capacity' AS action, 'completed' AS phase FROM capacity_operations
                ORDER BY operation_key""", budget)
        yield json_copy(value, MAX_BYTES)
