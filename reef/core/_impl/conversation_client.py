"""Chat client framing. Each socket exchange has its own authenticated, bounded envelope."""

import hashlib
import re

from reef._foundation import canonical, digest


_ID = re.compile(r"[a-f0-9]{32}\Z")


def _unavailable(operation=None):
    return {"status": "unknown", "reason": "conversation_view_changed",
            "result": {"operation_id": operation} if operation else None}


def _send(exchange, arguments):
    body, mentions = arguments.get("body"), arguments.get("mentions", [])
    operation = arguments.get("operation_id")
    if (set(arguments) - {"conversation_id", "membership_id", "body", "mentions", "operation_id"}
            or type(body) is not str or not body.strip() or "\x00" in body
            or type(mentions) is not list or any(type(m) is not str or not _ID.fullmatch(m) for m in mentions)
            or len(set(mentions)) != len(mentions)
            or any(type(key) is not str or not _ID.fullmatch(key) for key in (
                operation, arguments.get("conversation_id"), arguments.get("membership_id", operation)))):
        return {"status": "rejected", "reason": "invalid_service_request", "result": None}
    mentions = sorted(mentions)
    previous = None
    # Even fully escaped non-BMP text and a full mention slice fit the command budget.
    for index in range(max((len(body) + 4095) // 4096, (len(mentions) + 127) // 128)):
        part_id = digest(["chat_part", operation, index])[:32]
        options = {name: arguments[name] for name in ("conversation_id", "membership_id") if name in arguments}
        if previous:
            options["previous_id"] = previous
        try:
            response = exchange("conversation_stage", **options, operation_id=part_id,
                                body=body[index * 4096:(index + 1) * 4096],
                                mentions=mentions[index * 128:(index + 1) * 128])
        except (OSError, ValueError):
            response = {"status": "unknown"}
        if response["status"] != "known" or (response.get("result") or {}).get("operation_id") != part_id:
            # No publish request followed this incomplete upload. Preserve the user's ID.
            return {"status": "rejected" if response["status"] == "rejected" else "unknown",
                    "reason": response.get("reason") or "message_part_unconfirmed",
                    "result": {"operation_id": operation, "staging_operation_id": part_id,
                               "publication_requested": False}}
        previous = part_id
    return exchange("conversation_publish", operation_id=operation, last_part_id=previous)


def _history(exchange, result):
    for item in result["messages"]:
        if item.get("next_part") is None:
            continue
        text = [item["body"]]
        while item.get("next_part") is not None:
            part = item["next_part"]
            if part != len(text):
                return False
            response = exchange("conversation_part", message_id=item["message_id"], part=part)
            page = response.get("result") or {}
            if (response["status"] != "known" or page.get("part") != part or any(
                    page.get(key) != item[key] for key in ("message_id", "author_id", "conversation_id",
                                                         "sequence", "source_ref", "accepted_ns", "expires_ns"))):
                return False
            text.append(page["body"])
            for key in ("mentions", "wakes"):
                if key in item:
                    item[key].extend(page[key])
            item["next_part"] = page.get("next_part")
        item["body"] = "".join(text)
        if hashlib.sha256(item["body"].encode("utf8")).hexdigest() != item["source_ref"]["content_sha256"]:
            return False
        item.pop("part", None)
        item.pop("next_part", None)
    return True


def _complete(exchange, action, result):
    if action == "group_read":
        read, args = "group_read", {"conversation_id": result["conversation_id"]}
        keys, identity = ("members", "invitations"), ("conversation_id", "membership_id", "version")
    else:
        read, args = "conversation_lookup", {"operation_id": result["operation_id"]}
        keys, identity = ("recipients", "mentions", "wakes"), ("operation_id", "message_id", "author_id")
    cursor = result["next_cursor"]
    while cursor:
        page = exchange(read, **args, cursor=cursor)
        value = page.get("result") or {}
        if page["status"] != "known" or any(value.get(key) != result[key] for key in identity):
            return False
        for key in keys:
            if key in result:
                result[key].extend(value[key])
        if "retention" in result:
            result["retention"].update(value["retention"])
        following = value["next_cursor"]
        if following and (following.split(":")[0] != cursor.split(":")[0]
                          or int(following.split(":")[1]) <= int(cursor.split(":")[1])):
            return False
        cursor = following
    result["next_cursor"] = ""
    return all(len(result[key]) == result[key[:-1] + "_count"] for key in keys if key in result)


def request(exchange, action, arguments, limit):
    """Assemble only complete original views. No mutation retries after an uncertain reply."""
    body = arguments.get("body")
    if action == "conversation_send" and (
            type(body) is str and len(body) > limit or len(canonical(arguments)) > limit):
        response = _send(exchange, arguments)
    else:
        response = exchange(action, **arguments)
    if response["status"] != "known" or "cursor" in arguments:
        return response
    value = response.get("result") or {}
    try:
        if action == "conversation_history":
            if not _history(exchange, value):
                return _unavailable()
        elif value.get("next_cursor") and not _complete(exchange, action, value):
            return _unavailable(arguments.get("operation_id"))
    except (KeyError, ValueError, TypeError, IndexError):
        return _unavailable(arguments.get("operation_id"))
    return response
