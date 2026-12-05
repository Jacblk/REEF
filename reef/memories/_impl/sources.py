"""Validation and bounded projections of trusted synthetic source observations."""

import re


def source_id(value, *, ordinary=False):
    if ordinary:
        if type(value) is not str or re.fullmatch(r"conversation:[0-9a-f]{32}:[0-9a-f]{32}", value) is None:
            raise ValueError("An exact conversation source identity is required")
        return value
    if (type(value) is not str or not value.startswith("synthetic:")
            or not 11 <= len(value) <= 128 or not value.isprintable()):
        raise ValueError("An exact synthetic source identity is required")
    return value


def reference(value, *, ordinary=False):
    if (type(value) is not dict or set(value) != {"source_id", "revision", "content_sha256"}
            or type(value["revision"]) is not str or not value["revision"].strip()
            or len(value["revision"]) > 128 or not value["revision"].isprintable()
            or type(value["content_sha256"]) is not str
            or re.fullmatch(r"[0-9a-f]{64}", value["content_sha256"]) is None):
        raise ValueError("An exact synthetic source reference is required")
    source_id(value["source_id"], ordinary=ordinary)
    return dict(value)


def recipient(value):
    if (type(value) is not dict
            or set(value) != {"connection_id", "revision", "provider", "model", "endpoint"}
            or type(value["revision"]) is not int or value["revision"] < 1
            or any(type(value[key]) is not str or not value[key] or not value[key].isprintable()
                   or len(value[key]) > 2048 for key in ("connection_id", "provider", "model", "endpoint"))):
        raise ValueError("An exact trusted recipient is required")
    return dict(value)


def observation(identity, value, *, ordinary=False):
    if (type(value) is not dict or set(value) != {
            "revision", "content_sha256", "current", "readable", "use_allowed", "recipients"}
            or any(type(value[key]) is not bool for key in ("current", "readable", "use_allowed"))
            or type(value["recipients"]) is not list or len(value["recipients"]) > 32):
        raise ValueError("A complete bounded source observation is required")
    reference({"source_id": identity, "revision": value["revision"], "content_sha256": value["content_sha256"]}, ordinary=ordinary)
    checked = [recipient(item) for item in value["recipients"]]
    if any(item in checked[:index] for index, item in enumerate(checked)):
        raise ValueError("Duplicate source recipients")
    return {**value, "recipients": checked}


def eligibility(expected, observed, destination=None):
    if observed is None:
        return "source_unknown"
    if any(expected[key] != observed[key] for key in ("revision", "content_sha256")):
        return "source_changed"
    if not observed["current"]:
        return "source_not_current"
    if not observed["readable"]:
        return "source_unreadable"
    if not observed["use_allowed"]:
        return "source_use_denied"
    if destination is not None and destination not in observed["recipients"]:
        return "source_recipient_denied"
    return None
