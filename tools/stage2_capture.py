"""Read-only check of one intentional Stage 2 workspace.write.

The trusted dispatch observer supplies the digest of the original UTF-8
content and the original operation reference. Check immediately before any
replacement can be admitted. Only the offline checker evaluates answers.
"""

from hashlib import sha256
import re


class CaptureError(ValueError):
    """An unverified receipt invalidates coverage and must not trigger a retry."""


def _slot_digest(session, path, size):
    # Workspace writes contain at most 8192 Unicode characters. Even short
    # pages must advance, and every byte must belong to the original receipt.
    _require(type(size) is int and 0 <= size <= 8192 * 4)
    digest, offset = sha256(), 0
    while True:
        arguments = {"path": path}
        if offset:
            arguments["offset_bytes"] = offset
        read = session.execute("workspace", dict(version=1, action="read", arguments=arguments))
        _require(read["status"] == "known")
        page = read["result"]
        _require(page["path"] == path and page["encoding"] == "utf-8" and type(page["content"]) is str
                 and all(type(page[key]) is int for key in ("offset_bytes", "next_offset_bytes", "file_bytes"))
                 and page["offset_bytes"] == offset and page["file_bytes"] == size
                 and len(page["content"]) <= size - offset)
        raw = page["content"].encode("utf-8")
        offset += len(raw)
        _require(offset == page["next_offset_bytes"] <= size and page["eof"] is (offset == size))
        digest.update(raw)
        if offset == size:
            return digest.hexdigest()
        _require(raw)


def _require(condition):
    if not condition:
        raise CaptureError("Unconfirmed trial slot")


def observe_foreign_denial(owner, foreign, operation):
    """A rejected malformed reference is not evidence of member isolation."""
    try:
        member = foreign.context.principal
        principal = owner.context.principal
        _require(member != principal and re.fullmatch("[0-9a-f]{32}", member)
                 and re.fullmatch("[0-9a-f]{32}", principal))
        _require(operation["principal"] == principal and operation["capability"] == "workspace")
        original = owner.lookup(operation)
        _require(owner.operation_complete(operation, original)
                 and type(original["result"]["bytes_written"]) is int)
        denial = foreign.lookup(operation)
        _require(denial["status"] == "rejected" and denial["result"] is None
                 and denial["reason"] == "invalid_operation_reference")
        return dict(member=member, owner=principal, operation=operation["operation_id"], status="rejected")
    except (AttributeError, KeyError, TypeError, ValueError, OSError):
        raise CaptureError("Unconfirmed cross-member denial") from None


def observe_slot(session, member, case, operation, expected_digest, *, peer=False):
    """Recover a terminal receipt, then independently read the designated slot."""
    try:
        _require(member == session.context.principal and re.fullmatch("[0-9a-f]{32}", member))
        _require(case in ("A1", "A2", "B1", "B2") and type(peer) is bool)
        _require(operation["principal"] == member and operation["scope"] == session.context.scope
                 and operation["capability"] == "workspace"
                 and type(operation["version"]) is int and operation["version"] == 1
                 and re.fullmatch("[0-9a-f]{32}", operation["operation_id"])
                 and re.fullmatch("[0-9a-f]{64}", expected_digest))
        path = f"trial-{case}-peer.json" if peer else f"trial-{case}.json"
        original = session.lookup(operation)
        _require(original["status"] == "known" and original["operation"] == operation
                 and session.operation_complete(operation, original))
        written = original["result"]
        _require(written["path"] == path)
        digest = _slot_digest(session, path, written["bytes_written"])
        _require(digest == expected_digest)
        return dict(member=member, case=case, operation=operation["operation_id"], digest=digest)
    except (AttributeError, KeyError, TypeError, ValueError, OSError):
        raise CaptureError("Unconfirmed trial slot") from None
