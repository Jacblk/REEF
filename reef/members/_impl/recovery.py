"""Bounded operator-only metadata exports; private member files stay outside."""

from contextlib import contextmanager
import json

from reef._foundation import recovery_query, recovery_read
from reef.capabilities.contracts import json_copy


def _member(row):
    value = {key: row[key] for key in (
        "member_id", "creator", "scope", "identity_state", "activation_key")}
    definition = json.loads(row["definition"])
    value["definition"] = {key: definition[key] for key in (
        "member_id", "name", "created_at_ns", "retention_until_ns", "storage_bytes",
        "runtime_profile", "registry_id", "creation_key", "initial_sha256")}
    return value


@contextmanager
def snapshot(registry, context, *, emit=None, defer=False):
    if not registry._allowed(context, "recovery_snapshot", {}, None):
        raise PermissionError("Member recovery requires current operator authority")
    with recovery_read(registry.path) as database:
        configuration = registry._configuration(database)
        if (not registry._capacity_operator(database, context, configuration)
                or not registry._allowed(context, "recovery_snapshot", {}, None)):
            raise PermissionError("Member recovery requires current operator authority")
        if database.execute("PRAGMA user_version").fetchone()[0] != 1:
            raise ValueError("Unknown member recovery schema")

        def project():
            rows = recovery_query(database, emit, json_copy)
            value = {"format": "reef-members-recovery-v1", "observation": "journal_only",
                "coverage": "metadata_only",
                "configuration": {key: configuration[key] for key in (
                    "format", "registry_id", "max_members", "capacity_bytes",
                    "max_active", "max_retention_seconds")},
                "members": rows("members", """SELECT member_id, creator, scope, definition,
                    identity_state, activation_key FROM members ORDER BY member_id""", _member),
                "operations": rows("operations", """SELECT operation_key, caller, scope, operation_id,
                    action, arguments_hash, member_id, phase, activation_id FROM operations
                    ORDER BY operation_key"""),
                "display_names": [] if emit is None else 0, "capacity_operations": [] if emit is None else 0,
                "uncovered": ["private_initial_notes", "private_runtime", "executions"]}
            tables = {row[0] for row in database.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "display_names" in tables:
                value["display_names"] = rows("display_names",
                    "SELECT member_id, name FROM display_names ORDER BY member_id")
            if "capacity_operations" in tables:
                value["capacity_operations"] = rows("capacity_operations", """SELECT operation_key, caller,
                    scope, operation_id, arguments_hash, created_at_ns,
                    'expand_capacity' AS action, 'completed' AS phase FROM capacity_operations
                    ORDER BY operation_key""")
            return value

        yield project if defer else project()
