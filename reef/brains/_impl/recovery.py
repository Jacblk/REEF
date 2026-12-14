"""Frozen brain journal metadata without manager startup or provider access."""

from contextlib import contextmanager
from pathlib import Path

from reef._foundation import recovery_query, recovery_read
from reef.capabilities.contracts import json_copy


def _allowed(authorize, members, context):
    try:
        return (authorize(context, "brains", "recovery_snapshot", {}, None) is True
                and members.inspect_capacity(context).status == "known")
    except Exception:
        return False


@contextmanager
def snapshot(root, context, *, members, authorize, emit=None, defer=False):
    if not _allowed(authorize, members, context):
        raise PermissionError("Brain recovery requires current operator authority")
    with recovery_read(Path(root) / "brains.sqlite") as database:
        if not _allowed(authorize, members, context):
            raise PermissionError("Brain recovery requires current operator authority")
        if database.execute("PRAGMA user_version").fetchone()[0] != 1:
            raise ValueError("Unknown brain recovery schema")

        def project():
            rows = recovery_query(database, emit, json_copy)
            value = {"format": "reef-brains-recovery-v1", "observation": "journal_only",
                "coverage": "metadata_only",
                "bindings": rows("bindings", """SELECT member_id, generation, connection_id,
                    revision, fingerprint, session_id, turn_id, state, active_key
                    FROM bindings ORDER BY member_id"""),
                "operations": rows("operations", """SELECT operation_key, caller, scope, operation_id,
                    action, arguments_hash, member_id, generation, phase, state, owner, target_key
                    FROM operations ORDER BY operation_key"""),
                "permissions": rows("permissions", """SELECT member_id, generation, request_id,
                    operation_key, resolved FROM permissions
                    ORDER BY member_id, generation, request_id"""),
                "uncovered": ["credentials", "connection_profiles", "transcripts", "events",
                    "provider_sessions", "executions", "harness_operations"]}
            return value

        yield project if defer else project()
