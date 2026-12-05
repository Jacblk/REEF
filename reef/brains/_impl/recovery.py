"""Frozen brain journal metadata without manager startup or provider access."""

from contextlib import contextmanager
from pathlib import Path

from reef._foundation import canonical, recovery_read
from reef.capabilities.contracts import json_copy


MAX_ROWS = 65536
MAX_BYTES = 8 * 1048576


def _allowed(authorize, members, context):
    try:
        return (authorize(context, "brains", "recovery_snapshot", {}, None) is True
                and members.inspect_capacity(context).status == "known")
    except Exception:
        return False


def _rows(database, statement, budget):
    result = []
    for row in database.execute(statement):
        value = dict(row)
        budget[0] += 1
        budget[1] += len(canonical(value).encode("ascii"))
        if budget[0] > MAX_ROWS or budget[1] > MAX_BYTES:
            raise ValueError("Brain recovery metadata exceeds its finite export budget")
        result.append(value)
    return result


@contextmanager
def snapshot(root, context, *, members, authorize):
    if not _allowed(authorize, members, context):
        raise PermissionError("Brain recovery requires current operator authority")
    with recovery_read(Path(root) / "brains.sqlite") as database:
        if not _allowed(authorize, members, context):
            raise PermissionError("Brain recovery requires current operator authority")
        if database.execute("PRAGMA user_version").fetchone()[0] != 1:
            raise ValueError("Unknown brain recovery schema")
        budget = [0, 0]
        value = {"format": "reef-brains-recovery-v1", "observation": "journal_only",
            "coverage": "metadata_only",
            "bindings": _rows(database, """SELECT member_id, generation, connection_id,
                revision, fingerprint, session_id, turn_id, state, active_key
                FROM bindings ORDER BY member_id""", budget),
            "operations": _rows(database, """SELECT operation_key, caller, scope, operation_id,
                action, arguments_hash, member_id, generation, phase, state, owner, target_key
                FROM operations ORDER BY operation_key""", budget),
            "permissions": _rows(database, """SELECT member_id, generation, request_id,
                operation_key, resolved FROM permissions
                ORDER BY member_id, generation, request_id""", budget),
            "uncovered": ["credentials", "connection_profiles", "transcripts", "events",
                "provider_sessions", "executions", "harness_operations"]}
        yield json_copy(value, MAX_BYTES)
