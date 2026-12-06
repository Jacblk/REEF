"""Reef desktop for an existing local Linux graphical session.

Tk is an optional operating-system dependency. This tool only calls the public
Core interface; closing it never requests Core or member shutdown.
"""

import argparse
import errno
import hashlib
import json
import math
import os
from pathlib import Path
import queue
import re
import socket
import sys
import threading
import time
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4


ROOT = Path(__file__).resolve().parent.parent
POLL_SECONDS = 2.0
REQUEST_TIMEOUT_SECONDS = 3.0
LOGIN_STATES = frozenset({"starting", "waiting", "succeeded", "cancelled", "timed_out", "failed", "unknown"})
AUTONOMY_STATES = ("resting", "eligible", "blocked", "running", "recovery_needed", "unavailable")


def core_client(root):
    """Import the public service client only when a connection is requested."""
    from reef.core import CoreServiceClient

    return CoreServiceClient(root, timeout_seconds=REQUEST_TIMEOUT_SECONDS)


def public_login_url(value):
    """Accept only the Core listener's non-credential public entry URL."""
    if type(value) is not str or len(value) > 512 or any(char.isspace() for char in value):
        raise ValueError("Invalid public login URL")
    parsed = urlsplit(value)
    query = parse_qs(parsed.query, strict_parsing=True, keep_blank_values=True)
    if (parsed.scheme != "http" or parsed.hostname != "127.0.0.1"
            or parsed.username is not None or parsed.password is not None
            or parsed.port is None or not 1 <= parsed.port <= 65535
            or parsed.netloc != "127.0.0.1:" + str(parsed.port)
            or parsed.path != "/auth/start" or parsed.fragment
            or set(query) != {"state"} or len(query["state"]) != 1
            or re.fullmatch(r"[A-Za-z0-9_-]{32,128}", query["state"][0]) is None):
        raise ValueError("Invalid public login URL")
    return value


def open_login_browser(url, *, opener=None):
    """A launch result is not an OAuth result; keep the normal browser profile."""
    try:
        url = public_login_url(url)
        if local_display(os.environ) is None:
            return False
        if opener is None:
            import webbrowser
            opener = webbrowser.open
        return opener(url) is True
    except Exception:
        return False


class AccountActions:
    """One bounded background action at a time, without implicit mutation retry."""

    def __init__(self, root, *, client_factory=core_client, browser_opener=open_login_browser):
        self.root, self.client_factory = root, client_factory
        self.browser_opener = browser_opener
        self.results = queue.Queue(maxsize=1)
        self._lock = threading.Lock()
        self._busy = self._closed = False

    def submit(self, action, **arguments):
        with self._lock:
            if self._closed or self._busy or not self.results.empty():
                return False
            self._busy = True
        threading.Thread(target=self._run, args=(action, arguments),
                         name="reef-desktop-account", daemon=True).start()
        return True

    def _run(self, action, arguments):
        try:
            if action == "open_browser":
                url = public_login_url(arguments["url"])
                reply = {"status": "known", "result": {"opened": self.browser_opener(url) is True}}
            else:
                reply = self.client_factory(self.root).request(action, **arguments)
        except Exception:
            reply = {"status": "unknown", "reason": "service_reply_unknown", "result": None}
        # The worker consumes bodies and browser URLs; receipts need identifiers only.
        result_arguments = {key: value for key, value in arguments.items() if key not in {"url", "body"}}
        with self._lock:
            self._busy = False
            if not self._closed:
                self.results.put_nowait({"action": action, "arguments": result_arguments, "reply": reply})

    def take_result(self):
        try:
            return self.results.get_nowait()
        except queue.Empty:
            return None

    def close(self):
        with self._lock:
            self._closed = True
            self.take_result()


def label(value, fallback="Unknown", limit=120):
    if not isinstance(value, str) or not value:
        return fallback
    return "".join(char if char.isprintable() else " " for char in value)[:limit]


def wake_view(item):
    if type(item) is not dict:
        raise ValueError("Invalid wake observation")
    return {"member_id": label(item.get("member_id"), ""),
            "state": label(item.get("state"), "not_requested"),
            "reason": label(item.get("reason"), "")}


def wake_label(wake):
    text = {"admitted": "Wake accepted", "refused": "Wake failed", "unknown": "Wake outcome unknown",
            "not_requested": "No wake requested", "running": "Member is active", "held": "Activity is held",
            "ended": "Activity ended", "pending": "Wake outcome pending"}.get(wake["state"], wake["state"])
    return text + (": " + wake["reason"].replace("_", " ") if wake["reason"] else "")


def conversation_entry(item):
    if (type(item) is not dict or type(item.get("conversation_id")) is not str
            or re.fullmatch(r"[0-9a-f]{32}", item["conversation_id"]) is None):
        raise ValueError("Invalid conversation")
    kind = item.get("kind", "private")
    result = {"conversation_id": item["conversation_id"], "kind": kind}
    if kind == "private" and type(item.get("member_id")) is str:
        result.update(member_id=item["member_id"], name=label(item.get("name"), item["member_id"][:12]))
    elif (kind == "group" and item.get("state") in {"open", "closed"}
          and type(item.get("version")) is int and item["version"] > 0
          and type(item.get("membership_id")) is str
          and re.fullmatch(r"[0-9a-f]{32}", item["membership_id"]) is not None
          and type(item.get("membership_generation")) is int and item["membership_generation"] > 0):
        result.update(member_id=None, name=label(item.get("title"), "Group", 128),
            title=label(item.get("title"), "Group", 128), state=item["state"], version=item["version"],
            membership_id=item["membership_id"], membership_generation=item["membership_generation"],
            role=label(item.get("role"), "member"))
    else:
        raise ValueError("Invalid conversation membership")
    return result


def group_view(item):
    result = conversation_entry(item)
    if result["kind"] != "group" or type(item.get("members")) is not list or len(item["members"]) > 32:
        raise ValueError("Invalid group details")
    members = []
    for member in item["members"]:
        if (type(member) is not dict or type(member.get("member_id")) is not str
                or member.get("role") not in {"owner", "admin", "member"}):
            raise ValueError("Invalid group member")
        members.append({"member_id": member["member_id"], "role": member["role"],
                        "joined_ns": member.get("joined_ns") if type(member.get("joined_ns")) is int else None,
                        "membership_id": member.get("membership_id")})
    result.update(members=members, owner_id=label(item.get("owner_id"), ""),
                  permitted_actions=[name for name in item.get("permitted_actions", []) if name in {
                      "invite", "revoke", "remove", "promote", "demote", "transfer", "rename", "leave", "close"}],
                  invitations=[invitation_view(value) for value in item.get("invitations", [])[:32]])
    return result


def invitation_view(item):
    if (type(item) is not dict or type(item.get("invitation_id")) is not str
            or re.fullmatch(r"[0-9a-f]{32}", item["invitation_id"]) is None):
        raise ValueError("Invalid invitation")
    return {key: label(item.get(key), "", 128) for key in (
        "invitation_id", "conversation_id", "title", "inviter_id", "recipient_id", "state")}


def chat_time_label(timestamp_ns):
    """Show an original timestamp, falling back explicitly when zone data is absent."""
    if type(timestamp_ns) is not int:
        return "time unavailable"
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    try:
        zone, caption = ZoneInfo("America/New_York"), "America/New_York"
    except ZoneInfoNotFoundError:
        zone, caption = timezone.utc, "UTC"
    try:
        return datetime.fromtimestamp(timestamp_ns / 1_000_000_000, zone).strftime("%Y-%m-%d %H:%M:%S") + " " + caption
    except (ValueError, OverflowError, OSError):
        return "time unavailable"


def conversation_history_view(response, conversation_id, *, now_ns=None):
    """Keep only the selected viewer's bounded, unexpired chat page."""
    result = response.get("result") if type(response) is dict else None
    if (type(response) is not dict or response.get("status") != "known" or type(result) is not dict
            or result.get("conversation_id") != conversation_id
            or type(result.get("messages")) is not list or len(result["messages"]) > 32
            or type(result.get("human_id")) is not str):
        raise ValueError("Conversation history is unavailable")
    now = time.time_ns() if now_ns is None else now_ns
    messages = []
    for item in result["messages"]:
        if (type(item) is not dict or type(item.get("body")) is not str
                or len(item["body"].encode("utf-8")) > 8192
                or type(item.get("message_id")) is not str or type(item.get("author_id")) is not str
                or type(item.get("accepted_ns")) is not int or item["accepted_ns"] < 0
                or type(item.get("expires_ns")) is not int
                or item["expires_ns"] <= item["accepted_ns"]):
            raise ValueError("Invalid conversation history")
        expires = min(item["expires_ns"], item["accepted_ns"] + 604800 * 1_000_000_000)
        if expires <= now:
            continue
        messages.append({"message_id": item["message_id"], "author_id": item["author_id"],
                         "body": item["body"], "accepted_ns": item["accepted_ns"], "expires_ns": expires,
                         "wake": wake_view(item.get("wake") or {}),
                         "wakes": [wake_view(wake) for wake in item.get("wakes", [])[:32]]})
    usage = result.get("usage") or {}
    cursor = result.get("next_cursor", 0)
    if type(cursor) is not int or cursor < 0:
        raise ValueError("Invalid conversation cursor")
    return {"conversation_id": conversation_id, "messages": messages, "human_id": result["human_id"],
            "kind": result.get("kind", "private"), "membership_id": result.get("membership_id"),
            "membership_generation": result.get("membership_generation"),
            "next_cursor": cursor, "usage": {key: value for key in
                ("used_bytes", "limit_bytes", "max_age_seconds")
                if type(value := usage.get(key)) is int and value >= 0}}


class ConversationController:
    """A bounded chat view; uncertain sends are only inspected by their original ID."""

    def __init__(self, actions):
        self.actions = actions
        self.connected = self.closed = self.clear_draft = False
        self.conversations = []
        self.list_cursor = self.next_list_cursor = ""
        self.selected = self.selected_member = None
        self.selected_kind = "private"
        self.group = None
        self.group_min_version = 0
        self.membership = None
        self.selection_revision = 0
        self.history_request_revision = self.group_request_revision = None
        self.want_group = False
        self.reset_draft = False
        self.invitations = []
        self.invitation_cursor = self.next_invitation_cursor = ""
        self.next_invitation_poll = 0.0
        self.messages, self.usage = [], {}
        self.human_id = None
        self.before = self.next_cursor = 0
        self.pending = None
        self.inflight = False
        self.next_poll = 0.0
        self.want_list = True
        self.notice = ("Connect to Core to open a private conversation." if actions is not None
                       else "Messaging is not connected yet.")

    def set_connected(self, connected):
        if connected != self.connected:
            self.selection_revision += 1
            self.connected = connected
            self.next_poll = 0.0
            self.want_list = True
        if not connected:
            self.messages = []
            self.group = None
            self.reset_draft = True

    def refresh(self):
        self.next_poll = 0.0
        self.want_list = True
        self.want_group = self.selected_kind == "group"
        self.next_invitation_poll = 0.0

    def select(self, conversation_id):
        if self.pending or self.closed:
            return False
        if type(conversation_id) is not str or re.fullmatch(r"[0-9a-f]{32}", conversation_id) is None:
            return False
        self.selected = conversation_id
        entry = next((item for item in self.conversations if item["conversation_id"] == conversation_id), {})
        self.selected_member = entry.get("member_id")
        self.selected_kind = entry.get("kind", "private")
        self.membership = ((entry.get("membership_id"), entry.get("membership_generation"))
                           if self.selected_kind == "group" else None)
        self.group = None
        self.group_min_version = entry.get("version", 0)
        self.want_group = self.selected_kind == "group"
        self.selection_revision += 1
        self.reset_draft = True
        self.messages, self.usage = [], {}
        self.before = self.next_cursor = 0
        self.next_poll = 0.0
        return True

    def open_member(self, member_id):
        if not self.connected or self.pending or self.actions is None or self.closed:
            return False
        operation = uuid4().hex
        if not self.actions.submit("conversation_open", member_id=member_id, operation_id=operation):
            return False
        self.pending = {"kind": "open", "operation_id": operation, "member_id": member_id}
        self.inflight = True
        self.notice = "Opening this member's continuing private conversation..."
        return True

    def send(self, body, mentions=()):
        if not self.connected or not self.selected or self.pending or self.actions is None or self.closed:
            return False
        try:
            valid = (type(body) is str and bool(body.strip()) and len(body.encode("utf-8")) <= 8192
                     and len(json.dumps(body, ensure_ascii=True).encode("ascii")) <= 16384)
        except UnicodeError:
            valid = False
        if not valid:
            self.notice = "Enter a nonempty message. Long messages may need to be split into smaller parts."
            return False
        options = {}
        if self.selected_kind == "group":
            if self.group is None or self.group["state"] != "open":
                self.notice = "Refresh your current group membership before sending."
                return False
            current = {item["member_id"] for item in self.group["members"]}
            if len(mentions) > 32 or any(member not in current for member in mentions):
                self.notice = "A selected mention is no longer a current member. Please update it."
                return False
            options = {"mentions": sorted(set(mentions)), "membership_id": self.group["membership_id"]}
        operation = uuid4().hex
        if not self.actions.submit("conversation_send", conversation_id=self.selected,
                                   body=body, operation_id=operation, **options):
            self.notice = "The conversation is being refreshed. Please send again shortly."
            return False
        self.pending = {"kind": "send", "operation_id": operation, "conversation_id": self.selected,
                        "membership": self.membership}
        self.inflight = True
        self.clear_draft = False
        self.notice = "Saving message and checking whether the member can wake..."
        return True

    def group_command(self, action, **arguments):
        if not self.connected or self.pending or self.actions is None or self.closed:
            return False
        if action == "group_manage":
            if self.group is None or arguments.get("command") not in self.group["permitted_actions"]:
                self.notice = "This group action is not currently permitted."
                return False
            arguments.update(conversation_id=self.selected, expected_version=self.group["version"])
        if action == "group_create" or arguments.get("command") == "rename":
            title = arguments.get("title")
            if type(title) is not str or not title.strip() or len(title.encode("utf-8")) > 128:
                self.notice = "Enter a group name of up to 128 UTF-8 bytes."
                return False
        operation = uuid4().hex
        if not self.actions.submit(action, operation_id=operation, **arguments):
            self.notice = "A chat action is in progress. Please try again shortly."
            return False
        self.pending = {"kind": action, "operation_id": operation, **arguments}
        self.inflight = True
        self.notice = "Waiting for the original group action..."
        return True

    def invitation_page(self, *, first=False):
        if not self.pending:
            self.invitation_cursor = "" if first else self.next_invitation_cursor
            self.next_invitation_poll = 0.0
            self.next_poll = 0.0

    def observe_group(self, value):
        observed = group_view(value)
        if observed["conversation_id"] != self.selected:
            return
        if observed["version"] < self.group_min_version:
            return
        membership = observed["membership_id"], observed["membership_generation"]
        if self.membership != membership:
            self.messages, self.usage = [], {}
            self.before = self.next_cursor = 0
            self.reset_draft = True
            self.selection_revision += 1
        if observed["state"] == "closed":
            self.reset_draft = True
        self.membership = membership
        self.group = observed
        self.group_min_version = observed["version"]
        self.selected_kind = "group"
        self.want_group = False

    def lose_group_access(self):
        self.group = None
        self.membership = None
        self.messages, self.usage = [], {}
        self.before = self.next_cursor = 0
        self.reset_draft = True
        self.selection_revision += 1
        self.want_group = True
        self.notice = "Group access is unavailable. Rejoining starts a new history interval."

    def older(self):
        if self.next_cursor and not self.pending:
            self.before = self.next_cursor
            self.messages = []
            self.next_poll = 0.0

    def latest(self):
        if not self.pending:
            self.before = 0
            self.messages = []
            self.next_poll = 0.0

    def more_conversations(self):
        if self.next_list_cursor and not self.pending:
            self.list_cursor = self.next_list_cursor
            self.want_list = True
            self.next_poll = 0.0

    def apply_result(self, event):
        self.inflight = False
        action, arguments, reply = event["action"], event["arguments"], event["reply"]
        if type(reply) is not dict:
            reply = {"status": "unknown", "result": None}
        result = reply.get("result")
        if action in {"conversation_open", "conversation_send", "conversation_lookup", "group_create",
                      "group_manage", "invitation_respond"}:
            pending = self.pending
            if not pending or arguments.get("operation_id") != pending["operation_id"]:
                return
            if reply.get("status") == "rejected":
                self.notice = "Chat action refused: " + label(reply.get("reason"))
                self.pending = None
            elif reply.get("status") == "known" and type(result) is dict:
                if pending["kind"] in {"group_create", "group_manage", "invitation_respond"}:
                    self.pending = None
                    self.want_list = True
                    self.next_invitation_poll = 0.0
                    self.want_group = self.selected_kind == "group"
                    if result.get("state") == "refused":
                        self.notice = "Group action refused: " + label(result.get("reason")).replace("_", " ")
                        self.next_poll = 0.0
                        return
                    if pending["kind"] == "group_create":
                        if self.select(result.get("conversation_id")):
                            try:
                                self.observe_group(result)
                            except ValueError:
                                self.selected_kind, self.want_group = "group", True
                    elif pending["kind"] == "invitation_respond" and pending["decision"] == "accept":
                        if self.select(result.get("conversation_id")):
                            self.selected_kind, self.want_group = "group", True
                            self.membership = (result.get("membership_id"), result.get("membership_generation"))
                    elif pending.get("command") == "leave":
                        self.lose_group_access()
                        self.selected = None
                        self.selected_kind = "private"
                    self.notice = ("Group action confirmed. Invitations require acceptance; they do not wake members."
                                   if not result.get("expired") else "The original group action is recorded; its details have expired.")
                elif pending["kind"] == "open" and result.get("member_id") == pending["member_id"]:
                    identifier = result.get("conversation_id")
                    if type(identifier) is str and re.fullmatch(r"[0-9a-f]{32}", identifier):
                        self.pending = None
                        self.select(identifier)
                        self.selected_member = result["member_id"]
                        self.list_cursor = ""
                        self.notice = "Continuing private conversation."
                        self.want_list = True
                elif (pending["kind"] == "send" and result.get("conversation_id") == pending["conversation_id"]
                      and (type(result.get("saved")) is bool or result.get("expired") is True)):
                    wake = result.get("wake") or {}
                    self.notice = ("The original message record has expired." if result.get("expired") is True else
                                   "Message saved." if result["saved"] else "Message was not saved.")
                    state = wake.get("state")
                    if state == "admitted":
                        self.notice += " Member wake accepted. The member decides whether to reply."
                    elif state == "refused":
                        self.notice += " Wake failed: " + label(wake.get("reason")).replace("_", " ") + ". This wake will not be retried."
                    elif state == "unknown":
                        self.notice += " Wake outcome is unknown; the original activity needs inspection."
                    elif state == "ended":
                        self.notice += " The original activity has ended."
                    elif state == "running":
                        self.notice += " The member is active. It decides whether to reply."
                    elif state == "held":
                        self.notice += " The original activity is held; inspect the member's activity."
                    else:
                        self.notice += " No member wake was requested."
                    if type(result.get("wakes")) is list:
                        self.notice = ("The original message record has expired." if result.get("expired") else
                                       "Message saved." if result.get("saved") else "Message was not saved.")
                        outcomes = [wake_view(item) for item in result["wakes"][:32]]
                        if outcomes:
                            self.notice += "\n" + "\n".join(item["member_id"][:12] + ": " + wake_label(item)
                                                              for item in outcomes)
                        else:
                            self.notice += " No members were mentioned; no wake was requested."
                    retention = result.get("retention") or {}
                    own = retention.get("human") or {}
                    if own.get("state") in {"expired", "evicted", "unavailable"}:
                        self.notice += " This message is no longer in your retained history."
                    self.clear_draft = result.get("saved") is True or result.get("expired") is True
                    self.pending = None
                    self.before = 0
            if self.pending:
                self.notice = "Chat action result unknown. Checking the original operation; no replacement will be sent."
            if self.pending is None:
                self.next_poll = 0.0
            return
        if action == "conversations":
            if reply.get("status") == "known" and type(result) is dict and type(result.get("conversations")) is list:
                entries = []
                try:
                    entries = [conversation_entry(item) for item in result["conversations"][:128]]
                except ValueError:
                    self.notice = "Conversation list is unavailable."
                    return
                self.conversations = entries
                selected = next((item for item in entries if item["conversation_id"] == self.selected), None)
                if selected and selected["kind"] == "group":
                    membership = selected["membership_id"], selected["membership_generation"]
                    if membership != self.membership:
                        self.lose_group_access()
                        self.membership = membership
                    if selected["version"] >= self.group_min_version:
                        self.group_min_version = selected["version"]
                        self.want_group = True
                    self.selected_kind = "group"
                cursor = result.get("next_cursor", "")
                self.next_list_cursor = cursor if type(cursor) is str else ""
                self.want_list = False
                if self.selected is None and entries:
                    self.select(entries[0]["conversation_id"])
            else:
                self.notice = "Conversation list is unavailable."
            return
        if action == "invitations":
            if reply.get("status") == "known" and type(result) is dict:
                try:
                    self.invitations = [invitation_view(item) for item in result["invitations"][:32]]
                    self.next_invitation_cursor = result.get("next_cursor") or ""
                except (ValueError, KeyError, TypeError):
                    self.invitations = []
            else:
                self.invitations = []
            return
        if action == "group_read":
            if not self.connected or arguments.get("conversation_id") != self.selected or (
                    self.group_request_revision is not None and self.group_request_revision != self.selection_revision):
                return
            if reply.get("status") != "known" or type(result) is not dict:
                self.lose_group_access()
                return
            try:
                self.observe_group(result)
            except (ValueError, TypeError, KeyError):
                self.lose_group_access()
            return
        if action == "conversation_history":
            if arguments.get("conversation_id") != self.selected or arguments.get("before", 0) != self.before:
                return
            if not self.connected:
                return
            if self.history_request_revision is not None and self.history_request_revision != self.selection_revision:
                return
            try:
                view = conversation_history_view(reply, self.selected)
            except (ValueError, TypeError, UnicodeError, AttributeError):
                if self.selected_kind == "group":
                    self.lose_group_access()
                    return
                self.messages = []
                self.notice = "Conversation history is unavailable. Reconnect to refresh."
                return
            if self.selected_kind == "group" and (self.group is None or view["kind"] != "group"
                    or (view["membership_id"], view["membership_generation"]) != self.membership):
                self.messages = []
                self.want_group = True
                return
            self.messages, self.usage = view["messages"], view["usage"]
            self.human_id, self.next_cursor = view["human_id"], view["next_cursor"]
            self.want_group = self.selected_kind == "group"

    def tick(self, *, now=None, now_ns=None):
        if self.closed:
            return
        clock = time.monotonic() if now is None else now
        wall = time.time_ns() if now_ns is None else now_ns
        self.messages = [item for item in self.messages if item["expires_ns"] > wall]
        if self.actions is None:
            return
        event = self.actions.take_result()
        if event is not None:
            self.apply_result(event)
        if not self.connected or self.inflight or clock < self.next_poll:
            return
        if self.pending:
            action, arguments = "conversation_lookup", {"operation_id": self.pending["operation_id"]}
        elif self.want_list or self.selected is None:
            if not self.want_list and clock >= self.next_invitation_poll:
                action, arguments = "invitations", {"cursor": self.invitation_cursor}
            else:
                action, arguments = "conversations", {"cursor": self.list_cursor}
        elif clock >= self.next_invitation_poll:
            action, arguments = "invitations", {"cursor": self.invitation_cursor}
        elif self.selected_kind == "group" and self.want_group:
            action, arguments = "group_read", {"conversation_id": self.selected}
            self.group_request_revision = self.selection_revision
        else:
            action, arguments = "conversation_history", {"conversation_id": self.selected,
                                                         "before": self.before, "limit": 32}
            self.history_request_revision = self.selection_revision
        if self.actions.submit(action, **arguments):
            self.inflight = True
            self.next_poll = clock + POLL_SECONDS
            if action == "invitations":
                self.next_invitation_poll = clock + 10

    def close(self):
        self.closed = True
        self.messages = []
        if self.actions is not None:
            self.actions.close()


def _number(value):
    return value if type(value) in (int, float) and math.isfinite(value) and value >= 0 else None


def resource_view(value):
    """Project resource evidence without retaining prompts or provider secrets."""
    if type(value) is not dict:
        return None
    supply = value.get("supply")
    if type(supply) is dict:
        supply = {**{key: _number(supply.get(key)) for key in
                     ("worker_slots", "reserve_slots", "observed_at_ns")},
                  "source": label(supply.get("source"))}
    else:
        supply = None
    occupancy = value.get("occupancy") or {}
    activities, observations = [], []
    for item in value.get("activities", []):
        if (type(item) is not dict or type(item.get("member_id")) is not str
                or re.fullmatch(r"[0-9a-f]{32}", item.get("operation_id", "")) is None):
            continue
        activities.append({**{key: label(item.get(key), fallback="") for key in
            ("member_id", "operation_id", "account_ref", "route_id", "turn_id", "state", "stop_state", "reason")},
            "worker": item.get("worker") is True,
            "created_at_ns": _number(item.get("created_at_ns")),
            "updated_at_ns": _number(item.get("updated_at_ns"))})
    for item in value.get("observations", []):
        if type(item) is not dict:
            continue
        experiment = item.get("experiment") or {}
        observations.append({**{key: label(item.get(key)) for key in
            ("account_ref", "route_id", "source", "authorization", "availability", "included_only")},
            "observed_at_ns": _number(item.get("observed_at_ns")),
            "experiment": {"configured_fraction": _number(experiment.get("configured_fraction")),
                           "measured_fraction": _number(experiment.get("measured_fraction")),
                           "enforcement": label(experiment.get("enforcement"))}})
    decision = value.get("decision") or {}
    experiment = value.get("experiment_configuration") or {}
    observed = value.get("host_observation")
    host = None
    if type(observed) is dict:
        host = {"observed_at_ns": _number(observed.get("observed_at_ns")),
                "cpu_count": _number(observed.get("cpu_count")), "cpu_source": label(observed.get("cpu_source"))}
        for field in ("memory", "storage"):
            source = observed.get(field) or {}
            host[field] = {"total_bytes": _number(source.get("total_bytes")),
                           "available_bytes": _number(source.get("available_bytes")),
                           "source": label(source.get("source"))}
    return {"revision": _number(value.get("revision")), "supply": supply,
        "occupancy": {key: _number(occupancy.get(key)) for key in ("workers", "account_owners", "unresolved")},
        "activities": activities, "observations": observations,
        "host_observation": host,
        "truncated": bool(value.get("snapshot_truncated") or value.get("activities_truncated")),
        "experiment_configuration": {"configured_fraction": _number(experiment.get("configured_fraction")),
            **{key: label(experiment.get(key)) for key in ("enforcement", "scope", "account_ref")}},
        "decision": {key: label(decision.get(key)) for key in ("state", "reason")}}


def elapsed_label(started_at_ns, now_ns=None):
    if _number(started_at_ns) is None:
        return "Elapsed duration unknown"
    seconds = max(0, int(((time.time_ns() if now_ns is None else now_ns) - started_at_ns) / 1_000_000_000))
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return (f"{hours}h " if hours else "") + f"{minutes}m {seconds}s elapsed"


def autonomy_view(value):
    """Keep scheduling observations separate from authority to stop a live turn."""
    value = value if type(value) is dict else {}
    state = value.get("state")
    reason = value.get("reason")
    operation = value.get("operation_id")
    return {"state": state if type(state) is str and state in AUTONOMY_STATES else "unavailable",
            "reason": reason if type(reason) is str and re.fullmatch(r"[a-z][a-z0-9_]{0,127}", reason) else "",
            "operation_id": operation if type(operation) is str and re.fullmatch(r"[0-9a-f]{32}", operation) else None,
            **{key: value[key] if type(value.get(key)) is int and 0 <= value[key] <= 2**63 - 1 else None
               for key in ("next_at_ns", "updated_at_ns")}}


CHATGPT_SIGN_IN_BUTTON = "Continue with ChatGPT"
CHATGPT_ACCOUNT_NOTICE = "Connect a ChatGPT account using your system browser."
_AUTH_METHODS = {"oauth", "api_credentials"}


def _auth_method(value):
    auth = value.get("auth_method") if type(value) is dict else None
    return auth if auth in _AUTH_METHODS else ""


def default_model_view(value):
    """Keep the saved default visible. Never fill in a model name."""
    value = value if type(value) is dict else {}
    state = value.get("state")
    if state == "not_configured":
        reason = value.get("reason")
        usable = type(reason) is str and re.fullmatch(r"[a-z0-9_]{1,100}", reason)
        return {"state": "not_configured",
                "reason": reason if usable else "model_not_configured",
                "connection_id": "", "provider": "", "auth_method": "", "model": ""}
    if state == "configured":
        return {"state": "configured", "reason": "",
                "connection_id": label(value.get("connection_id"), fallback=""),
                "provider": label(value.get("provider"), fallback=""),
                "auth_method": _auth_method(value),
                "model": label(value.get("model"), fallback="")}
    return {"state": "unknown", "reason": "", "connection_id": "", "provider": "",
            "auth_method": "", "model": ""}


def member_connection_view(value):
    """Public route fields only. Credentials and endpoints stay out of the desktop."""
    if type(value) is not dict or _auth_method(value) == "":
        return None
    return {"connection_id": label(value.get("connection_id"), fallback=""),
            "provider": label(value.get("provider"), fallback=""),
            "auth_method": _auth_method(value),
            "model": label(value.get("model"), fallback="")}


def account_connection_copy(snapshot):
    """ChatGPT sign-in copy, the saved default, and the API-key command.

    The ChatGPT button remains the OpenAI OAuth action. An API-key member does
    not sign in through it; the operator installs that key with set-api-key.
    """
    snapshot = snapshot if type(snapshot) is dict else {}
    lines = [CHATGPT_ACCOUNT_NOTICE]
    model = snapshot.get("default_model") if type(snapshot.get("default_model")) is dict else {}
    if model.get("state") == "configured" and model.get("connection_id"):
        lines.append("Current default connection: {connection_id} ({provider}, {name}, {auth}).".format(
            connection_id=model.get("connection_id"),
            provider=model.get("provider") or "unknown",
            name=model.get("model") or "unknown",
            auth=model.get("auth_method") or "unknown"))
    elif model.get("state") == "not_configured":
        lines.append("Current default connection: not configured.")
    api_key_ids = []
    for member in snapshot.get("members") or []:
        if type(member) is not dict:
            continue
        connection = member.get("connection") if type(member.get("connection")) is dict else None
        if connection and connection.get("auth_method") == "api_credentials":
            api_key_ids.append(connection.get("connection_id") or "the member connection")
    if model.get("auth_method") == "api_credentials" and model.get("connection_id") not in api_key_ids:
        api_key_ids.insert(0, model["connection_id"])
    safe_ids = []
    for connection_id in dict.fromkeys(api_key_ids):
        if type(connection_id) is str and re.fullmatch(r"[a-z][a-z0-9-]{0,63}", connection_id):
            safe_ids.append(connection_id)
    if api_key_ids:
        if len(safe_ids) == 1:
            command = "`python -B -m reef.core set-api-key --connection " + safe_ids[0] + "`"
        elif safe_ids:
            command = "`python -B -m reef.core set-api-key --connection <id>` for " + ", ".join(safe_ids)
        else:
            command = "`python -B -m reef.core set-api-key --connection <id>`"
        lines.append("API-key members do not sign in with ChatGPT. Install a key with " + command + ".")
    return "\n".join(lines)


def default_model_label(model):
    """One status line. An unknown or missing default is not replaced."""
    if type(model) is not dict or model.get("state") not in {"configured", "not_configured"}:
        return "Default model: unknown"
    if model.get("state") == "not_configured":
        reason = model.get("reason") if type(model.get("reason")) is str and model.get("reason") else "model_not_configured"
        return "Default model: not configured (" + reason + ")"
    if model.get("model") and model.get("connection_id"):
        return "Default model: " + model["model"] + " via " + model["connection_id"]
    return "Default model: unknown"


def snapshot_view(response):
    """Keep only the public fields this desktop renders, never credential data."""
    if not isinstance(response, dict) or response.get("status") != "known":
        raise ValueError("snapshot_unavailable")
    result = response.get("result")
    if (not isinstance(result, dict) or not isinstance(result.get("service"), dict)
            or not isinstance(result.get("members"), list)
            or not isinstance(result.get("operations", []), list)):
        raise ValueError("snapshot_invalid")
    members = []
    for member in result["members"]:
        if not isinstance(member, dict) or not isinstance(member.get("member_id"), str):
            raise ValueError("snapshot_invalid")
        viewed = {**{field: label(member.get(field)) for field in (
            "member_id", "display_name", "identity_state", "brain_state", "habitat_state")},
            "autonomy": autonomy_view(member.get("autonomy"))}
        connection = member_connection_view(member.get("connection"))
        if connection is not None:
            viewed["connection"] = connection
        members.append(viewed)
    accounts, bindings, attempts = [], [], []
    for item in result.get("accounts", []):
        if type(item) is not dict or re.fullmatch(r"[0-9a-f]{32}", item.get("account_id", "")) is None:
            raise ValueError("snapshot_invalid")
        accounts.append({"account_id": item["account_id"], "alias": label(item.get("alias")),
                         "state": label(item.get("state")), "account_ref": label(item.get("account_ref"))})
    for item in result.get("account_bindings", []):
        if (type(item) is not dict or type(item.get("member_id")) is not str
                or type(item.get("version")) is not int or item["version"] < 0):
            raise ValueError("snapshot_invalid")
        bindings.append({"member_id": item["member_id"], "account_id": label(item.get("account_id")),
                         "version": item["version"], "state": label(item.get("state"))})
    for item in result.get("login_attempts", []):
        attempts.append(login_view(item))
    service = result["service"]
    return {
        "service": {"state": label(service.get("state")),
                    "instance_id": label(service.get("instance_id")),
                    "pid": str(service["pid"]) if type(service.get("pid")) is int else "Unknown"},
        "members": members,
        "accounts": accounts, "account_bindings": bindings, "login_attempts": attempts,
        "resources": resource_view(result.get("resources")),
        "default_model": default_model_view(result.get("default_model")),
        "recovery": recovery_view(result.get("recovery")),
        "operation_count": len(result.get("operations", [])),
        "snapshot_truncated": {name: value for name, value in result.get("snapshot_truncated", {}).items()
                               if name in {"members", "accounts", "account_bindings", "operations", "login_attempts"}},
    }


def recovery_view(value):
    """Separate local export, external coverage and recovery readiness.

    A verified repository copy is still not an operational encrypted backup.
    """
    value = value if isinstance(value, dict) else {}
    state = value.get("local_export", value.get("state"))
    if state not in {"not_configured", "local_staging_only"}:
        state = "unknown"
    external = value.get("external_coverage")
    if external not in {"not_attached", "none", "incomplete", "verified", "damaged",
                        "expired", "unavailable"}:
        external = "not_attached"
    stamp = value.get("last_local_capture_ns")
    return {"state": state if state in {"not_configured", "local_staging_only"} else "unknown",
            "local_export": state,
            "external_coverage": external,
            "recovery_readiness": "not_established",
            "last_local_capture_ns": stamp if type(stamp) is int and stamp > 0 else None,
            "backup_operational": False,
            "summary": "\n".join((
                f"Local export: {state}",
                f"External coverage: {external}",
                "Recovery readiness: not established",
                "External encrypted backup: not operational. Guest disks: uncovered.",
                "A verified repository copy is not key custody, an old-owner fence, or restore readiness."))}


def login_view(item, *, include_url=False):
    if (type(item) is not dict or re.fullmatch(r"[0-9a-f]{32}", item.get("operation_id", "")) is None
            or re.fullmatch(r"[0-9a-f]{32}", item.get("account_id", "")) is None
            or item.get("state") not in LOGIN_STATES):
        raise ValueError("Invalid login observation")
    result = {key: item[key] for key in ("operation_id", "account_id", "state")}
    result["reason"] = label(item.get("reason"), fallback="")
    result["updated_at_ns"] = item.get("updated_at_ns") if type(item.get("updated_at_ns")) is int else 0
    if include_url and item["state"] == "waiting" and item.get("public_url"):
        result["public_url"] = public_login_url(item["public_url"])
    return result


class SnapshotPoller:
    """Read snapshots off the Tk thread and retain only the newest update."""

    def __init__(self, root, *, client_factory=core_client, interval_seconds=POLL_SECONDS):
        if (not isinstance(interval_seconds, (int, float)) or isinstance(interval_seconds, bool)
                or not math.isfinite(interval_seconds) or interval_seconds <= 0):
            raise ValueError("A positive finite polling interval is required")
        self.root = root
        self.client_factory = client_factory
        self.interval_seconds = interval_seconds
        self.updates = queue.Queue(maxsize=1)
        self.stopped = threading.Event()
        self.wake = threading.Event()
        self.thread = None

    def start(self):
        if self.thread is not None or self.stopped.is_set():
            return
        self.thread = threading.Thread(target=self.run, name="reef-desktop-status", daemon=True)
        self.thread.start()

    def refresh(self):
        self.wake.set()

    def close(self):
        self.stopped.set()
        self.wake.set()

    def take_latest(self):
        try:
            return self.updates.get_nowait()
        except queue.Empty:
            return None

    def publish(self, update):
        if self.stopped.is_set():
            return
        try:
            self.updates.put_nowait(update)
        except queue.Full:
            self.take_latest()
            self.updates.put_nowait(update)

    def run(self):
        while not self.stopped.is_set():
            self.wake.clear()
            try:
                client = self.client_factory(self.root)
                response = client.request("snapshot")
                result = response.get("result") or {}
                if "resources" in result:
                    try:
                        resource_response = client.request("resources")
                        result["resources"] = (resource_response.get("result")
                            if resource_response.get("status") == "known" else None)
                    except Exception:
                        result["resources"] = None
                gaps = result.get("snapshot_truncated", {})
                if "accounts" in gaps or "account_bindings" in gaps:
                    accounts, bindings, cursor = [], [], ""
                    for _ in range(4):
                        page = client.request("accounts", cursor=cursor)
                        if page.get("status") != "known":
                            raise ValueError("Account page unavailable")
                        accounts.extend(page["result"]["accounts"])
                        bindings.extend(page["result"]["bindings"])
                        next_cursor = page["result"]["next_cursor"]
                        if not next_cursor:
                            break
                        if next_cursor <= cursor:
                            raise ValueError("Account page did not advance")
                        cursor = next_cursor
                    else:
                        raise ValueError("Account page capacity exceeded")
                    result["accounts"], result["account_bindings"] = accounts, bindings
                    for field in ("accounts", "account_bindings"):
                        gaps.pop(field, None)
                snapshot = snapshot_view(response)
                update = {"connected": True, "snapshot": snapshot}
            except Exception:
                # Provider errors, private paths and exception strings are not UI data.
                update = {"connected": False, "snapshot": None}
            self.publish(update)
            if self.stopped.is_set():
                break
            self.wake.wait(self.interval_seconds)


def local_display(environment):
    """Return one canonical local X display, including equivalent screen forms."""
    if any(environment.get(key) for key in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY")):
        return None
    match = re.fullmatch(r"(?:unix)?:([0-9]+)(?:\.[0-9]+)?", environment.get("DISPLAY", ""))
    return ":" + str(int(match.group(1))) if match else None


def acquire_session_lock(scope, *, uid=None):
    """Hold a Linux abstract socket; it vanishes automatically on process exit."""
    owner = os.getuid() if uid is None else uid
    digest = hashlib.sha256(scope.encode("utf-8")).hexdigest()[:32]
    lock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        lock.bind("\0reef-desktop-" + str(owner) + "-" + digest)
    except OSError as error:
        lock.close()
        if error.errno == errno.EADDRINUSE:
            return None
        raise
    return lock


# Visual theme tokens: Gemini Editorial (Warm Paper, Carbon Ink, Royal Violet-to-Blue & Signal Vermilion).
_THEME = {
    "rail_bg": "#141311",
    "rail_hover": "#24211d",
    "rail_active": "#5b21b6",
    "rail_accent": "#e84828",
    "rail_divider": "#2c2823",
    "rail_fg": "#e5dccb",
    "rail_fg_active": "#ffffff",
    "rail_muted": "#9c9182",
    "rail_close_bg": "#1f1c19",
    "rail_close_hover": "#302b26",
    "canvas_bg": "#f6f1e7",
    "sand_bg": "#ede5d6",
    "sand_hover": "#e4dac7",
    "surface": "#fffdf8",
    "surface_subtle": "#f3ece0",
    "surface_transcript": "#fffdf8",
    "ink": "#141311",
    "border": "#d4c8b4",
    "border_strong": "#141311",
    "border_input": "#141311",
    "primary": "#e84828",
    "primary_hover": "#cf381b",
    "primary_pressed": "#b02d14",
    "primary_soft": "#fdebe7",
    "primary_disabled": "#d9b7ad",
    "cobalt": "#1d4ed8",
    "cobalt_soft": "#e8eefc",
    "violet": "#5b21b6",
    "violet_bright": "#7c3aed",
    "violet_soft": "#efe8fc",
    "violet_ink": "#3b0764",
    "gradient_stops": ("#6d28d9", "#4f46e5", "#1d4ed8"),
    "danger": "#991b1b",
    "danger_bg": "#fef2f2",
    "danger_hover": "#fee2e2",
    "danger_border": "#991b1b",
    "text": "#141311",
    "text_secondary": "#4a443b",
    "text_muted": "#786f62",
    "text_disabled": "#a69c8e",
    "status_ok": "#15803d",
    "status_ok_bg": "#fffdf8",
    "status_ok_fg": "#141311",
    "status_warn": "#d97706",
    "status_warn_bg": "#fef3c7",
    "status_warn_fg": "#78350f",
    "mention_bg": "#efe8fc",
    "mention_fg": "#3b0764",
    "mention_stale_bg": "#fee2e2",
    "mention_stale_fg": "#991b1b",
    "scroll_thumb": "#bfb39f",
    "scroll_hover": "#8f8370",
}


def _hex_to_rgb(value):
    return int(value[1:3], 16), int(value[3:5], 16), int(value[5:7], 16)


def _gradient_bar(parent, *, height=4, stops=None):
    """Draw a lightweight horizontal multi-stop gradient bar on a Tk Canvas."""
    import tkinter as tk
    palette = [_hex_to_rgb(color) for color in (stops or _THEME["gradient_stops"])]
    canvas = tk.Canvas(parent, height=height, highlightthickness=0, borderwidth=0,
                       background=(stops or _THEME["gradient_stops"])[0])

    def _redraw(event):
        width = max(1, event.width)
        canvas.delete("grad")
        segments = min(width, 64)
        step = width / segments
        span = len(palette) - 1
        for idx in range(segments):
            pos = (idx / max(1, segments - 1)) * span
            lo = min(span - 1, int(pos))
            frac = pos - lo
            c0, c1 = palette[lo], palette[lo + 1]
            color = "#%02x%02x%02x" % (
                int(c0[0] + (c1[0] - c0[0]) * frac),
                int(c0[1] + (c1[1] - c0[1]) * frac),
                int(c0[2] + (c1[2] - c0[2]) * frac),
            )
            x0 = int(idx * step)
            x1 = int((idx + 1) * step) + 1
            canvas.create_rectangle(x0, 0, x1, height, fill=color, outline="", tags="grad")

    canvas.bind("<Configure>", _redraw, add="+")
    return canvas


def _ui_font_family(window):
    """Pick a clean local sans-serif font that pairs well with CJK fallback."""
    try:
        from tkinter import font as tkfont
        available = set(tkfont.families(window))
    except Exception:
        return "sans-serif"
    for candidate in ("Noto Sans", "Ubuntu", "Liberation Sans", "DejaVu Sans"):
        if candidate in available:
            return candidate
    return "sans-serif"


def _mono_font_family(window):
    """Pick a local monospace font for technical kickers, IDs, and badges."""
    try:
        from tkinter import font as tkfont
        available = set(tkfont.families(window))
    except Exception:
        return "monospace"
    for candidate in ("Noto Mono", "Liberation Mono", "DejaVu Sans Mono"):
        if candidate in available:
            return candidate
    return "monospace"


def _bind_wraplength(label_widget, *, pad=8, minimum=200):
    """Keep wrapped label text readable without clipping at narrow VM widths."""
    def _update(event):
        width = max(minimum, event.width - pad)
        if label_widget.cget("wraplength") != width:
            label_widget.configure(wraplength=width)
    label_widget.bind("<Configure>", _update, add="+")


def _bind_mousewheel(canvas, widget):
    """Support Linux X11 and cross-platform mouse-wheel scrolling on a canvas."""
    def _scroll(event):
        if getattr(event, "num", None) == 4:
            canvas.yview_scroll(-3, "units")
        elif getattr(event, "num", None) == 5:
            canvas.yview_scroll(3, "units")
        elif getattr(event, "delta", 0):
            canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

    def _enter(_event):
        canvas.bind_all("<Button-4>", _scroll)
        canvas.bind_all("<Button-5>", _scroll)
        canvas.bind_all("<MouseWheel>", _scroll)

    def _leave(_event):
        canvas.unbind_all("<Button-4>")
        canvas.unbind_all("<Button-5>")
        canvas.unbind_all("<MouseWheel>")

    widget.bind("<Enter>", _enter, add="+")
    widget.bind("<Leave>", _leave, add="+")


class ReefDesktop:
    """Widgets stay on the Tk thread; reads, commands and browser launch do not."""

    def __init__(self, window, poller, *, fullscreen=False, maximized=False, actions=None, chat_actions=None):
        import tkinter as tk
        from tkinter import ttk

        self.window, self.poller = window, poller
        self.actions = actions
        self.chat = ConversationController(chat_actions)
        self.chat_rendered = None
        self.mention_tags = {}
        self.mention_popup = self.group_window = self.invitation_window = None
        self.mention_candidates = []
        self.group_rendered = self.invitations_rendered = None
        self.connected = False
        self.attempts = {}
        self.login_operation = self.auto_open_operation = self.pending_lookup = None
        self.next_login_poll = 0.0
        self.member_choices = {}
        self.activity_target = self.pending_stop = None
        self.closed = False
        self.after_id = None
        self.last_snapshot = None
        self.current_page = "Conversations"
        self._font = _ui_font_family(window)
        self._mono = _mono_font_family(window)
        t = _THEME

        window.title("Reef")
        window.geometry("1160x760")
        window.minsize(920, 580)
        window.configure(background=t["canvas_bg"])
        if fullscreen:
            # Geometry also covers a bare X server without an EWMH window manager.
            window.overrideredirect(True)
            window.geometry(f"{window.winfo_screenwidth()}x{window.winfo_screenheight()}+0+0")
            window.after_idle(window.focus_force)
        elif maximized:
            def maximize():
                if sys.platform == "linux":
                    window.attributes("-zoomed", True)
                else:
                    window.state("zoomed")
            window.after_idle(maximize)
        window.protocol("WM_DELETE_WINDOW", self.close)
        window.bind("<Control-q>", lambda event: self.close())

        self._configure_styles(window, ttk)

        # Carbon-black editorial navigation rail
        rail = tk.Frame(window, background=t["rail_bg"], width=232)
        rail.pack(side="left", fill="y")
        rail.pack_propagate(False)
        brand = tk.Frame(rail, background=t["rail_bg"])
        brand.pack(fill="x", padx=20, pady=(24, 14))
        brand_row = tk.Frame(brand, background=t["rail_bg"])
        brand_row.pack(fill="x")
        tk.Label(brand_row, text="REEF", font=(self._font, 24, "bold"),
                 foreground=t["rail_fg_active"], background=t["rail_bg"], anchor="w").pack(side="left")
        tk.Frame(brand_row, background=t["violet_bright"], width=10, height=10).pack(side="left", padx=(8, 0), pady=(10, 0))
        tk.Label(brand, text="LOCAL CORE // CONSOLE", font=(self._mono, 8, "bold"),
                 foreground=t["rail_muted"], background=t["rail_bg"], anchor="w").pack(fill="x", pady=(4, 0))
        _gradient_bar(rail, height=3).pack(fill="x", padx=20, pady=(0, 18))

        self.navigation = {}
        self._nav_indicators = {}
        self._nav_rows = {}
        nav_labels = {
            "Conversations": "01  Conversations",
            "Members": "02  Members",
            "Accounts": "03  Accounts & resources",
            "Core status": "04  Core status",
        }
        for name in ("Conversations", "Members", "Accounts", "Core status"):
            row = tk.Frame(rail, background=t["rail_bg"])
            row.pack(fill="x", padx=12, pady=3)
            indicator = tk.Frame(row, background=t["rail_bg"], width=4)
            indicator.pack(side="left", fill="y")
            button = tk.Button(
                row, text=nav_labels[name],
                command=lambda page=name: self.show_page(page),
                anchor="w", relief="flat", borderwidth=0, highlightthickness=0,
                padx=14, pady=11, cursor="hand2",
                font=(self._font, 10), foreground=t["rail_fg"], background=t["rail_bg"],
                activebackground=t["rail_active"], activeforeground=t["rail_fg_active"],
            )
            button.pack(side="left", fill="x", expand=True)
            button.bind("<Enter>", lambda e, p=name: self._hover_nav(p, True))
            button.bind("<Leave>", lambda e, p=name: self._hover_nav(p, False))
            self.navigation[name] = button
            self._nav_indicators[name] = indicator
            self._nav_rows[name] = row

        close_frame = tk.Frame(rail, background=t["rail_bg"])
        close_frame.pack(side="bottom", fill="x", padx=16, pady=18)
        tk.Frame(close_frame, background=t["rail_divider"], height=1).pack(fill="x", pady=(0, 12))
        close_btn = tk.Button(
            close_frame, text="Close desktop", command=self.close,
            relief="flat", borderwidth=0, highlightthickness=1, highlightbackground=t["rail_divider"],
            cursor="hand2", font=(self._mono, 9, "bold"),
            background=t["rail_close_bg"], foreground=t["rail_fg"],
            activebackground=t["rail_close_hover"], activeforeground=t["rail_fg_active"], pady=9,
        )
        close_btn.pack(fill="x")
        close_btn.bind("<Enter>", lambda e: close_btn.configure(background=t["rail_close_hover"]))
        close_btn.bind("<Leave>", lambda e: close_btn.configure(background=t["rail_close_bg"]))

        # Main workspace canvas
        workspace = tk.Frame(window, background=t["canvas_bg"])
        workspace.pack(side="left", fill="both", expand=True, padx=24, pady=(16, 12))

        # Bold architectural masthead with 2px ink rule
        header = tk.Frame(workspace, background=t["canvas_bg"])
        header.pack(fill="x", pady=(0, 10))
        title_block = tk.Frame(header, background=t["canvas_bg"])
        title_block.pack(side="left")
        self._page_kicker_var = tk.StringVar(value="01 / WORKSPACE")
        tk.Label(title_block, textvariable=self._page_kicker_var, font=(self._mono, 8, "bold"),
                 foreground=t["violet"], background=t["canvas_bg"], anchor="w").pack(fill="x")
        self._page_title_var = tk.StringVar(value="Conversations")
        tk.Label(title_block, textvariable=self._page_title_var, font=(self._font, 22, "bold"),
                 foreground=t["ink"], background=t["canvas_bg"], anchor="w").pack(fill="x")

        header_right = tk.Frame(header, background=t["canvas_bg"])
        header_right.pack(side="right", anchor="s", pady=(0, 4))
        self._status_pill = tk.Frame(header_right, background=t["status_warn_bg"],
                                     highlightbackground=t["ink"], highlightthickness=1, padx=10, pady=5)
        self._status_pill.pack(side="left", padx=(0, 8))
        self._status_dot = tk.Canvas(self._status_pill, width=8, height=8,
                                     background=t["status_warn_bg"], highlightthickness=0)
        self._status_dot.pack(side="left", padx=(0, 6))
        self._status_dot_id = self._status_dot.create_rectangle(1, 1, 7, 7, fill=t["status_warn"], outline="")
        self.connection = tk.StringVar(value="Connecting to Core...")
        self._status_label = tk.Label(self._status_pill, textvariable=self.connection,
                                      background=t["status_warn_bg"], foreground=t["status_warn_fg"],
                                      font=(self._mono, 8, "bold"), anchor="w")
        self._status_label.pack(side="left")
        ttk.Button(header_right, text="Reconnect", style="Reef.TButton",
                   command=poller.refresh).pack(side="left")

        tk.Frame(workspace, background=t["ink"], height=2).pack(fill="x", pady=(0, 12))

        # Footer note pinned at bottom before pages expand
        tk.Label(workspace, text="Closing this window disconnects the desktop. Core keeps running.",
                 foreground=t["text_muted"], background=t["canvas_bg"], font=(self._mono, 8), anchor="w").pack(
                     side="bottom", fill="x", pady=(8, 0))

        self.pages = {}
        for name in self.navigation:
            page = tk.Frame(workspace, background=t["canvas_bg"])
            self.pages[name] = page

        # --- Conversations page ---
        conversation_page = self.pages["Conversations"]
        chat_open_row = tk.Frame(conversation_page, background=t["canvas_bg"])
        chat_open_row.pack(fill="x", pady=(0, 12))
        self.chat_member = tk.StringVar()
        self.chat_member_picker = ttk.Combobox(chat_open_row, textvariable=self.chat_member,
                                               state="readonly", style="Reef.TCombobox")
        self.chat_member_picker.pack(side="left", fill="x", expand=True)
        self.chat_open_button = ttk.Button(chat_open_row, text="Open private chat",
                                           style="Primary.TButton", command=self.open_chat)
        self.chat_open_button.pack(side="left", padx=(8, 0))
        self.chat_create_button = ttk.Button(chat_open_row, text="New group",
                                             style="Reef.TButton", command=self.create_group)
        self.chat_create_button.pack(side="left", padx=(6, 0))
        self.chat_invitations_button = ttk.Button(chat_open_row, text="Invitations",
                                                  style="Reef.TButton", command=self.show_invitations)
        self.chat_invitations_button.pack(side="left", padx=(6, 0))

        chat_body = tk.Frame(conversation_page, background=t["canvas_bg"])
        chat_body.pack(fill="both", expand=True)
        chat_body.columnconfigure(0, weight=0, minsize=224)
        chat_body.columnconfigure(1, weight=1)
        chat_body.rowconfigure(0, weight=1)

        # Left column: warm-sand conversation index
        conversation_list = tk.Frame(chat_body, background=t["sand_bg"], width=224,
                                     highlightbackground=t["ink"], highlightthickness=1)
        conversation_list.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        conversation_list.pack_propagate(False)
        conversation_list.grid_propagate(False)
        tk.Label(conversation_list, text="INDEX", background=t["ink"], foreground=t["surface"],
                 font=(self._mono, 8, "bold"), anchor="w", padx=12, pady=7).pack(fill="x")
        list_tree_wrap = tk.Frame(conversation_list, background=t["sand_bg"])
        list_tree_wrap.pack(fill="both", expand=True, padx=4, pady=4)
        self.chat_table = ttk.Treeview(list_tree_wrap, columns=(), show="tree",
                                       style="ChatList.Treeview", selectmode="browse")
        self.chat_table.column("#0", width=204, minwidth=140, stretch=True)
        self.chat_table.pack(fill="both", expand=True)
        self.chat_table.bind("<<TreeviewSelect>>", lambda event: self.select_chat())
        tk.Frame(conversation_list, background=t["ink"], height=1).pack(fill="x")
        list_controls = tk.Frame(conversation_list, background=t["sand_bg"], padx=8, pady=7)
        list_controls.pack(fill="x")
        ttk.Button(list_controls, text="First page", style="Ghost.TButton",
                   command=self.first_chats).pack(side="left")
        self.chat_more_button = ttk.Button(list_controls, text="More", style="Ghost.TButton",
                                           command=self.chat.more_conversations)
        self.chat_more_button.pack(side="right")

        # Right column: editorial ivory reading sheet with violet-to-blue gradient crown
        conversation_detail = tk.Frame(chat_body, background=t["surface"],
                                       highlightbackground=t["ink"], highlightthickness=1)
        conversation_detail.grid(row=0, column=1, sticky="nsew")
        _gradient_bar(conversation_detail, height=5).pack(fill="x")

        detail_header = tk.Frame(conversation_detail, background=t["surface"], padx=18, pady=10)
        detail_header.pack(fill="x")
        header_top = tk.Frame(detail_header, background=t["surface"])
        header_top.pack(fill="x")
        self.chat_title = tk.StringVar(value="Choose a member to begin")
        tk.Label(header_top, textvariable=self.chat_title, background=t["surface"], foreground=t["ink"],
                 font=(self._font, 15, "bold"), anchor="w").pack(side="left", fill="x", expand=True)
        ttk.Button(header_top, text="View member activity", style="Ghost.TButton",
                   command=self.chat_activity).pack(side="right")
        self.chat_group_button = ttk.Button(header_top, text="Group details", style="Ghost.TButton",
                                            command=self.show_group)
        self.chat_group_button.pack(side="right", padx=(0, 6))
        self.chat_usage = tk.StringVar(value="History lasts up to 7 days, within your 1 GiB allowance.")
        usage_label = tk.Label(detail_header, textvariable=self.chat_usage, background=t["surface"],
                               foreground=t["text_muted"], font=(self._mono, 8), anchor="w", justify="left")
        usage_label.pack(fill="x", pady=(4, 0))
        _bind_wraplength(usage_label, pad=8, minimum=240)
        tk.Frame(conversation_detail, background=t["border"], height=1).pack(fill="x")

        transcript_frame = tk.Frame(conversation_detail, background=t["surface_transcript"])
        transcript_frame.pack(fill="both", expand=True)
        self.chat_transcript = tk.Text(
            transcript_frame, wrap="word", state="disabled", relief="flat", borderwidth=0,
            highlightthickness=0, background=t["surface_transcript"], foreground=t["text"],
            padx=20, pady=14, font=(self._font, 10), width=32, height=8,
            selectbackground=t["violet_soft"], selectforeground=t["ink"],
        )
        transcript_scroll = ttk.Scrollbar(transcript_frame, style="Reef.Vertical.TScrollbar",
                                          command=self.chat_transcript.yview)
        self.chat_transcript.configure(yscrollcommand=transcript_scroll.set)
        transcript_scroll.pack(side="right", fill="y", padx=(0, 2), pady=4)
        self.chat_transcript.pack(side="left", fill="both", expand=True)
        self.chat_transcript.tag_configure("author", font=(self._font, 10, "bold"),
                                           foreground=t["primary_hover"], spacing1=13, spacing3=2)
        self.chat_transcript.tag_configure("author_you", font=(self._font, 10, "bold"),
                                           foreground=t["cobalt"], spacing1=13, spacing3=2)
        self.chat_transcript.tag_configure("body", font=(self._font, 10), foreground=t["ink"],
                                           spacing2=4, spacing3=3, lmargin1=2, lmargin2=2)
        self.chat_transcript.tag_configure("outcome", foreground=t["text_muted"],
                                           font=(self._mono, 8), spacing3=6, lmargin1=2, lmargin2=2)
        self.chat_transcript.tag_configure("empty", foreground=t["text_muted"],
                                           font=(self._font, 10), spacing1=16)

        tk.Frame(conversation_detail, background=t["ink"], height=2).pack(fill="x")
        composer_area = tk.Frame(conversation_detail, background=t["surface_subtle"], padx=16, pady=10)
        composer_area.pack(fill="x")

        history_controls = tk.Frame(composer_area, background=t["surface_subtle"])
        history_controls.pack(fill="x", pady=(0, 6))
        self.chat_older_button = ttk.Button(history_controls, text="Older", style="Ghost.TButton",
                                            command=self.chat.older)
        self.chat_older_button.pack(side="left")
        ttk.Button(history_controls, text="Latest", style="Ghost.TButton",
                   command=self.chat.latest).pack(side="left", padx=(6, 0))
        self.conversation_message = tk.StringVar(value=self.chat.notice)
        notice_label = tk.Label(composer_area, textvariable=self.conversation_message,
                                background=t["surface_subtle"], foreground=t["text_secondary"],
                                font=(self._font, 9), justify="left", anchor="w")
        notice_label.pack(fill="x", pady=(0, 6))
        _bind_wraplength(notice_label, pad=8, minimum=200)

        self._composer_frame = tk.Frame(composer_area, background=t["surface"],
                                        highlightbackground=t["ink"],
                                        highlightcolor=t["violet_bright"], highlightthickness=1)
        self._composer_frame.pack(fill="x")
        self.chat_composer = tk.Text(
            self._composer_frame, wrap="word", height=3, width=32,
            font=(self._font, 10), relief="flat", borderwidth=0, highlightthickness=0,
            padx=10, pady=8, background=t["surface"], foreground=t["ink"],
            insertbackground=t["violet"], spacing2=3,
            selectbackground=t["violet_soft"], selectforeground=t["ink"],
        )
        self.chat_composer.pack(fill="x")
        self.chat_composer.bind("<Control-Return>", lambda event: self.send_chat() or "break")
        self.chat_composer.bind("<KeyRelease>", self.update_mentions)
        self.chat_composer.bind("<Tab>", self.choose_mention)
        self.chat_composer.bind("<Down>", self.focus_mentions)
        self.chat_composer.bind("<Escape>", lambda event: self.hide_mentions())
        self.chat_composer.bind("<FocusIn>", lambda event: self._composer_frame.configure(
            highlightbackground=t["violet_bright"], highlightthickness=2))
        self.chat_composer.bind("<FocusOut>", lambda event: (
            self._composer_frame.configure(highlightbackground=t["ink"], highlightthickness=1),
            self.window.after_idle(self.hide_unfocused_mentions)))

        send_row = tk.Frame(composer_area, background=t["surface_subtle"])
        send_row.pack(fill="x", pady=(8, 0))
        tk.Label(send_row, text="Ctrl+Enter to send · @ to mention · 8 KiB",
                 background=t["surface_subtle"], foreground=t["text_muted"],
                 font=(self._mono, 8)).pack(side="left")
        self.chat_send_button = ttk.Button(send_row, text="Send", style="Primary.TButton",
                                           command=self.send_chat)
        self.chat_send_button.pack(side="right")

        # --- Members page ---
        member_page = self.pages["Members"]
        self.member_summary = tk.StringVar(value="Waiting for Core...")
        tk.Label(member_page, textvariable=self.member_summary, foreground=t["text_secondary"],
                 background=t["canvas_bg"], font=(self._mono, 9, "bold"), anchor="w").pack(fill="x", pady=(0, 8))
        table_frame = tk.Frame(member_page, background=t["surface"],
                               highlightbackground=t["ink"], highlightthickness=1)
        table_frame.pack(fill="both", expand=True)
        columns = ("name", "identity", "brain", "habitat", "autonomy")
        self.member_table = ttk.Treeview(table_frame, columns=columns, show="headings",
                                         style="Reef.Treeview", selectmode="browse")
        for column, title, width in (
            ("name", "MEMBER", 200), ("identity", "IDENTITY", 130), ("brain", "BRAIN", 120),
            ("habitat", "HABITAT", 120), ("autonomy", "AUTONOMY", 140),
        ):
            self.member_table.heading(column, text=title, anchor="w")
            self.member_table.column(column, width=width, minwidth=90, stretch=True, anchor="w")
        scroll = ttk.Scrollbar(table_frame, orient="vertical", style="Reef.Vertical.TScrollbar",
                               command=self.member_table.yview)
        self.member_table.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y", padx=(0, 2), pady=4)
        self.member_table.pack(fill="both", expand=True)
        self.member_table.bind("<<TreeviewSelect>>", lambda event: self.show_member_activity())

        member_card = tk.Frame(member_page, background=t["surface"],
                               highlightbackground=t["ink"], highlightthickness=1)
        member_card.pack(fill="x", pady=(12, 0))
        _gradient_bar(member_card, height=4).pack(fill="x")
        member_card_inner = tk.Frame(member_card, background=t["surface"], padx=18, pady=12)
        member_card_inner.pack(fill="x")
        tk.Label(member_card_inner, text="AUTONOMY", foreground=t["violet"], background=t["surface"],
                 font=(self._mono, 8, "bold"), anchor="w").pack(fill="x")
        self.autonomy_notice = tk.StringVar(value="Autonomous activity status is unavailable.")
        autonomy_label = tk.Label(member_card_inner, textvariable=self.autonomy_notice,
                                  foreground=t["ink"], background=t["surface"],
                                  font=(self._font, 10), justify="left", anchor="w")
        autonomy_label.pack(fill="x", pady=(3, 10))
        _bind_wraplength(autonomy_label, pad=12, minimum=300)
        tk.Frame(member_card_inner, background=t["border"], height=1).pack(fill="x", pady=(0, 10))
        activity_row = tk.Frame(member_card_inner, background=t["surface"])
        activity_row.pack(fill="x")
        activity_left = tk.Frame(activity_row, background=t["surface"])
        activity_left.pack(side="left", fill="x", expand=True)
        tk.Label(activity_left, text="CURRENT ACTIVITY", foreground=t["cobalt"], background=t["surface"],
                 font=(self._mono, 8, "bold"), anchor="w").pack(fill="x")
        self.activity_notice = tk.StringVar(value="Select a member to inspect its activity.")
        activity_label = tk.Label(activity_left, textvariable=self.activity_notice,
                                  foreground=t["text_secondary"], background=t["surface"],
                                  font=(self._font, 9), justify="left", anchor="w")
        activity_label.pack(fill="x", pady=(3, 0))
        _bind_wraplength(activity_label, pad=12, minimum=260)
        activity_actions = tk.Frame(activity_row, background=t["surface"])
        activity_actions.pack(side="right", padx=(14, 0), anchor="s")
        self.stop_button = ttk.Button(activity_actions, text="Stop current activity",
                                      style="Danger.TButton", command=self.stop_activity, state="disabled")
        self.stop_button.pack(side="right", padx=(8, 0))
        ttk.Button(activity_actions, text="Open chat", style="Primary.TButton",
                   command=self.open_selected_member_chat).pack(side="right")

        # --- Accounts and Resources page ---
        account_container = self.pages["Accounts"]
        account_tabs = ttk.Notebook(account_container, style="Reef.TNotebook")
        account_tabs.pack(fill="both", expand=True)
        provider_tab = tk.Frame(account_tabs, background=t["canvas_bg"])
        resources_container = tk.Frame(account_tabs, background=t["canvas_bg"], padx=0, pady=10)
        account_tabs.add(provider_tab, text="Provider accounts")
        account_tabs.add(resources_container, text="Resources and activity")

        # Resources tab
        self.resource_summary = tk.StringVar(value="Resource observations are unavailable.")
        resource_card = tk.Frame(resources_container, background=t["surface"],
                                 highlightbackground=t["ink"], highlightthickness=1)
        resource_card.pack(fill="both", expand=True)
        tk.Frame(resource_card, background=t["ink"], height=3).pack(fill="x")
        resource_body = tk.Frame(resource_card, background=t["surface"])
        resource_body.pack(fill="both", expand=True)
        resource_canvas = tk.Canvas(resource_body, background=t["surface"], highlightthickness=0)
        resource_scroll = ttk.Scrollbar(resource_body, orient="vertical", style="Reef.Vertical.TScrollbar",
                                        command=resource_canvas.yview)
        resource_canvas.configure(yscrollcommand=resource_scroll.set)
        resource_scroll.pack(side="right", fill="y", padx=(0, 2), pady=4)
        resource_canvas.pack(side="left", fill="both", expand=True)
        resource_inner = tk.Frame(resource_canvas, background=t["surface"], padx=20, pady=16)
        resource_label = tk.Label(resource_inner, textvariable=self.resource_summary,
                                  foreground=t["ink"], background=t["surface"],
                                  font=(self._font, 10), justify="left", anchor="nw")
        resource_label.pack(fill="both", expand=True)
        resource_window = resource_canvas.create_window((0, 0), window=resource_inner, anchor="nw")
        resource_inner.bind("<Configure>", lambda event: resource_canvas.configure(
            scrollregion=resource_canvas.bbox("all")))
        resource_canvas.bind("<Configure>", lambda event: (
            resource_canvas.itemconfigure(resource_window, width=event.width),
            resource_label.configure(wraplength=max(260, event.width - 44))))
        _bind_mousewheel(resource_canvas, resource_card)

        # Provider accounts tab (editorial ruled layout — fewer containers, bold section rules)
        account_canvas = tk.Canvas(provider_tab, background=t["canvas_bg"], highlightthickness=0)
        account_scroll = ttk.Scrollbar(provider_tab, orient="vertical", style="Reef.Vertical.TScrollbar",
                                       command=account_canvas.yview)
        account_canvas.configure(yscrollcommand=account_scroll.set)
        account_scroll.pack(side="right", fill="y", padx=(6, 0), pady=8)
        account_canvas.pack(side="left", fill="both", expand=True)
        account_page = tk.Frame(account_canvas, background=t["canvas_bg"], pady=8)
        account_window = account_canvas.create_window((0, 0), window=account_page, anchor="nw")
        account_page.bind("<Configure>", lambda event: account_canvas.configure(
            scrollregion=account_canvas.bbox("all")))
        account_canvas.bind("<Configure>", lambda event: account_canvas.itemconfigure(
            account_window, width=event.width))
        _bind_mousewheel(account_canvas, provider_tab)

        self.account_notice = tk.StringVar(value=CHATGPT_ACCOUNT_NOTICE)
        self.connection_notice = tk.StringVar(value=account_connection_copy({}))
        banner = tk.Frame(account_page, background=t["surface"],
                          highlightbackground=t["ink"], highlightthickness=1)
        banner.pack(fill="x", pady=(0, 10))
        tk.Frame(banner, background=t["violet"], width=6).pack(side="left", fill="y")
        account_notice_lbl = tk.Label(banner, textvariable=self.account_notice,
                                      foreground=t["ink"], background=t["surface"],
                                      font=(self._font, 9, "bold"), justify="left", anchor="w", padx=12, pady=7)
        account_notice_lbl.pack(side="left", fill="x", expand=True)
        _bind_wraplength(account_notice_lbl, pad=20, minimum=260)

        # Section 01: Registered accounts
        tk.Label(account_page, text="01 / REGISTERED ACCOUNTS", foreground=t["violet"],
                 background=t["canvas_bg"], font=(self._mono, 8, "bold"), anchor="w").pack(fill="x", pady=(0, 6))
        registration = tk.Frame(account_page, background=t["canvas_bg"])
        registration.pack(fill="x", pady=(0, 8))
        tk.Label(registration, text="Account label", background=t["canvas_bg"], foreground=t["ink"],
                 font=(self._font, 9, "bold")).pack(side="left", padx=(0, 10))
        self.account_alias = tk.StringVar()
        ttk.Entry(registration, textvariable=self.account_alias, width=26,
                  style="Reef.TEntry").pack(side="left", padx=(0, 8))
        self.register_button = ttk.Button(registration, text="Register account",
                                          style="Reef.TButton", command=self.register_account)
        self.register_button.pack(side="left")

        table_wrap = tk.Frame(account_page, background=t["surface"],
                              highlightbackground=t["ink"], highlightthickness=1)
        table_wrap.pack(fill="x")
        self.account_table = ttk.Treeview(table_wrap, columns=("alias", "state", "reference"),
                                          show="headings", height=3, style="Reef.Treeview", selectmode="browse")
        for column, title in (("alias", "ACCOUNT"), ("state", "AUTHORIZATION"), ("reference", "ACCOUNT REFERENCE")):
            self.account_table.heading(column, text=title, anchor="w")
            self.account_table.column(column, width=180, minwidth=100, stretch=True, anchor="w")
        self.account_table.pack(fill="x")
        self.account_table.bind("<<TreeviewSelect>>", lambda event: self.select_account())

        maintenance = tk.Frame(account_page, background=t["canvas_bg"])
        maintenance.pack(fill="x", pady=(8, 12))
        self.verify_account_button = ttk.Button(maintenance, text="Check saved account", style="Reef.TButton",
                                                command=lambda: self.maintain_account("account_verify"))
        self.verify_account_button.pack(side="left", padx=(0, 8))
        self.refresh_account_button = ttk.Button(maintenance, text="Refresh session", style="Reef.TButton",
                                                 command=lambda: self.maintain_account("account_refresh"))
        self.refresh_account_button.pack(side="left")
        allowance_lbl = tk.Label(maintenance,
                                 text="A verified saved account does not guarantee available model allowance.",
                                 foreground=t["text_muted"], background=t["canvas_bg"],
                                 font=(self._mono, 8), anchor="e", justify="right")
        allowance_lbl.pack(side="right", fill="x", expand=True, padx=(12, 0))
        _bind_wraplength(allowance_lbl, pad=12, minimum=180)

        tk.Frame(account_page, background=t["ink"], height=2).pack(fill="x", pady=(0, 10))

        # Section 02: Connections, browser sign-in, and member binding
        tk.Label(account_page, text="02 / CONNECTIONS, SIGN-IN & MEMBER BINDING", foreground=t["cobalt"],
                 background=t["canvas_bg"], font=(self._mono, 8, "bold"), anchor="w").pack(fill="x", pady=(0, 6))
        signin_sheet = tk.Frame(account_page, background=t["surface"],
                                highlightbackground=t["ink"], highlightthickness=1, padx=16, pady=12)
        signin_sheet.pack(fill="x")
        conn_lbl = tk.Label(signin_sheet, textvariable=self.connection_notice,
                            foreground=t["ink"], background=t["surface"],
                            font=(self._font, 9), justify="left", anchor="w")
        conn_lbl.pack(fill="x", pady=(0, 10))
        _bind_wraplength(conn_lbl, pad=12, minimum=260)

        login_actions = tk.Frame(signin_sheet, background=t["surface"])
        login_actions.pack(fill="x", pady=(0, 10))
        self.sign_in_button = ttk.Button(login_actions, text=CHATGPT_SIGN_IN_BUTTON,
                                         style="Primary.TButton", command=self.start_login)
        self.sign_in_button.pack(side="left", padx=(0, 8))
        self.browser_button = ttk.Button(login_actions, text="Open browser",
                                         style="Reef.TButton", command=self.open_browser)
        self.browser_button.pack(side="left", padx=(0, 8))
        self.copy_button = ttk.Button(login_actions, text="Copy sign-in link",
                                      style="Reef.TButton", command=self.copy_login_link)
        self.copy_button.pack(side="left", padx=(0, 8))
        self.cancel_login_button = ttk.Button(login_actions, text="Cancel sign-in",
                                              style="Ghost.TButton", command=self.cancel_login)
        self.cancel_login_button.pack(side="left")

        self.login_message = tk.StringVar(value="Select an account to sign in or inspect its login attempt.")
        login_box = tk.Frame(signin_sheet, background=t["sand_bg"],
                             highlightbackground=t["border"], highlightthickness=1, padx=12, pady=7)
        login_box.pack(fill="x", pady=(0, 12))
        login_lbl = tk.Label(login_box, textvariable=self.login_message, foreground=t["text_secondary"],
                             background=t["sand_bg"], font=(self._mono, 8), justify="left", anchor="w")
        login_lbl.pack(fill="x")
        _bind_wraplength(login_lbl, pad=12, minimum=260)

        tk.Frame(signin_sheet, background=t["border"], height=1).pack(fill="x", pady=(0, 10))

        binding_row = tk.Frame(signin_sheet, background=t["surface"])
        binding_row.pack(fill="x", pady=(0, 6))
        tk.Label(binding_row, text="Member", background=t["surface"], foreground=t["ink"],
                 font=(self._font, 9, "bold")).pack(side="left", padx=(0, 10))
        self.binding_member = tk.StringVar()
        self.member_picker = ttk.Combobox(binding_row, textvariable=self.binding_member,
                                          state="readonly", width=30, style="Reef.TCombobox")
        self.member_picker.pack(side="left", padx=(0, 8))
        self.member_picker.bind("<<ComboboxSelected>>", lambda event: self.show_binding())
        self.bind_button = ttk.Button(binding_row, text="Bind selected account",
                                      style="Primary.TButton", command=self.bind_account)
        self.bind_button.pack(side="left")
        self.binding_summary = tk.StringVar(value="No member bindings received.")
        binding_lbl = tk.Label(signin_sheet, textvariable=self.binding_summary,
                               foreground=t["text_secondary"], background=t["surface"],
                               font=(self._font, 9), justify="left", anchor="nw")
        binding_lbl.pack(fill="x")
        _bind_wraplength(binding_lbl, pad=12, minimum=260)
        self.update_account_controls()

        # --- Core status page ---
        status_page = self.pages["Core status"]
        status_card = tk.Frame(status_page, background=t["surface"],
                               highlightbackground=t["ink"], highlightthickness=1)
        status_card.pack(fill="both", expand=True)
        _gradient_bar(status_card, height=5).pack(fill="x")
        status_inner = tk.Frame(status_card, background=t["surface"], padx=24, pady=20)
        status_inner.pack(fill="both", expand=True)
        tk.Label(status_inner, text="SERVICE OVERVIEW", foreground=t["violet"], background=t["surface"],
                 font=(self._mono, 8, "bold"), anchor="w").pack(fill="x", pady=(0, 8))
        tk.Frame(status_inner, background=t["ink"], height=1).pack(fill="x", pady=(0, 14))
        self.core_status = tk.StringVar(value="Waiting for Core...\n\nThe desktop does not start or stop Core.")
        status_lbl = tk.Label(status_inner, textvariable=self.core_status, justify="left", anchor="nw",
                              font=(self._font, 10), background=t["surface"], foreground=t["ink"])
        status_lbl.pack(fill="both", expand=True)
        _bind_wraplength(status_lbl, pad=16, minimum=300)

        self.show_page("Conversations")
        poller.start()
        self.schedule_update()

    def _configure_styles(self, window, ttk):
        t = _THEME
        f = self._font
        m = self._mono
        style = ttk.Style(window)
        if "clam" in style.theme_names():
            style.theme_use("clam")

        style.configure(".", font=(f, 10), background=t["canvas_bg"], foreground=t["text"])
        style.configure("TFrame", background=t["canvas_bg"])
        style.configure("TLabel", background=t["canvas_bg"], foreground=t["text"], font=(f, 10))

        # Secondary button (sharp ink-bordered editorial button)
        style.configure(
            "Reef.TButton", font=(f, 9, "bold"), padding=(12, 5),
            background=t["surface"], foreground=t["ink"],
            bordercolor=t["ink"], lightcolor=t["ink"], darkcolor=t["ink"],
            borderwidth=1, relief="solid", focuscolor=t["primary"],
        )
        style.map(
            "Reef.TButton",
            background=[("disabled", t["surface_subtle"]), ("pressed", t["sand_hover"]), ("active", t["sand_bg"])],
            foreground=[("disabled", t["text_disabled"])],
            bordercolor=[("disabled", t["border"]), ("focus", t["primary"]), ("active", t["ink"])],
        )

        # Primary button (bold Signal Vermilion)
        style.configure(
            "Primary.TButton", font=(f, 9, "bold"), padding=(14, 5),
            background=t["primary"], foreground="#ffffff",
            bordercolor=t["ink"], lightcolor=t["ink"], darkcolor=t["ink"],
            borderwidth=1, relief="solid", focuscolor="#ffffff",
        )
        style.map(
            "Primary.TButton",
            background=[("disabled", t["primary_disabled"]), ("pressed", t["primary_pressed"]),
                        ("active", t["primary_hover"])],
            foreground=[("disabled", "#f9f3ef")],
            bordercolor=[("disabled", t["border"]), ("active", t["ink"])],
        )

        # Destructive button (high-contrast Crimson)
        style.configure(
            "Danger.TButton", font=(f, 9, "bold"), padding=(12, 5),
            background=t["danger_bg"], foreground=t["danger"],
            bordercolor=t["danger_border"], lightcolor=t["danger_border"], darkcolor=t["danger_border"],
            borderwidth=1, relief="solid", focuscolor=t["danger"],
        )
        style.map(
            "Danger.TButton",
            background=[("disabled", t["surface_subtle"]), ("pressed", "#fecaca"), ("active", t["danger"])],
            foreground=[("disabled", t["text_disabled"]), ("active", "#ffffff")],
            bordercolor=[("disabled", t["border"]), ("active", t["danger"])],
        )

        # Compact subtle button
        style.configure(
            "Ghost.TButton", font=(m, 8, "bold"), padding=(10, 4),
            background=t["surface"], foreground=t["ink"],
            bordercolor=t["border"], lightcolor=t["border"], darkcolor=t["border"],
            borderwidth=1, relief="solid", focuscolor=t["primary"],
        )
        style.map(
            "Ghost.TButton",
            background=[("disabled", t["surface_subtle"]), ("pressed", t["sand_hover"]), ("active", t["sand_bg"])],
            foreground=[("disabled", t["text_disabled"]), ("active", t["ink"])],
            bordercolor=[("disabled", t["border"]), ("active", t["ink"])],
        )

        # Entry & Combobox
        style.configure(
            "Reef.TEntry", font=(f, 10), padding=(8, 5),
            fieldbackground=t["surface"], foreground=t["ink"],
            bordercolor=t["ink"], lightcolor=t["surface"], darkcolor=t["ink"],
            insertcolor=t["primary"],
        )
        style.map("Reef.TEntry", bordercolor=[("focus", t["primary"])])

        style.configure(
            "Reef.TCombobox", font=(f, 10), padding=(8, 5),
            fieldbackground=t["surface"], background=t["sand_bg"], foreground=t["ink"],
            bordercolor=t["ink"], arrowcolor=t["ink"], arrowsize=13,
        )
        style.map(
            "Reef.TCombobox",
            fieldbackground=[("readonly", t["surface"]), ("disabled", t["surface_subtle"])],
            foreground=[("readonly", t["ink"]), ("disabled", t["text_disabled"])],
            bordercolor=[("focus", t["primary"])],
        )

        # Main data tables (Carbon-black headers, soft lavender-violet selection)
        style.layout("Reef.Treeview", [("Reef.Treeview.treearea", {"sticky": "nswe"})])
        style.configure(
            "Reef.Treeview", rowheight=34, font=(f, 10),
            background=t["surface"], fieldbackground=t["surface"], foreground=t["ink"],
            borderwidth=0, relief="flat",
        )
        style.map(
            "Reef.Treeview",
            background=[("selected", t["violet_soft"])],
            foreground=[("selected", t["ink"])],
        )
        style.configure(
            "Reef.Treeview.Heading", font=(m, 8, "bold"), padding=(10, 8),
            background=t["ink"], foreground=t["canvas_bg"],
            bordercolor=t["ink"], relief="flat",
        )
        style.map("Reef.Treeview.Heading", background=[("active", "#2a2723")])

        # Conversation index list (Warm sand with bold royal-violet selection)
        style.layout("ChatList.Treeview", [("ChatList.Treeview.treearea", {"sticky": "nswe"})])
        style.configure(
            "ChatList.Treeview", rowheight=34, font=(f, 10),
            background=t["sand_bg"], fieldbackground=t["sand_bg"], foreground=t["ink"],
            borderwidth=0, relief="flat",
        )
        style.map(
            "ChatList.Treeview",
            background=[("selected", t["violet"])],
            foreground=[("selected", "#ffffff")],
        )

        # Notebook tabs (Bold royal-violet active tab)
        style.configure(
            "Reef.TNotebook", background=t["canvas_bg"], borderwidth=0, tabmargins=(0, 0, 0, 0),
        )
        style.configure(
            "Reef.TNotebook.Tab", font=(m, 9, "bold"), padding=(16, 8),
            background=t["sand_bg"], foreground=t["text_secondary"],
            bordercolor=t["ink"], lightcolor=t["sand_bg"], borderwidth=1,
        )
        style.map(
            "Reef.TNotebook.Tab",
            background=[("selected", t["violet"]), ("active", t["sand_hover"])],
            foreground=[("selected", "#ffffff"), ("active", t["ink"])],
        )

        # Scrollbar
        style.configure(
            "Reef.Vertical.TScrollbar", gripcount=0, width=10, arrowsize=0,
            background=t["scroll_thumb"], troughcolor=t["surface_subtle"],
            bordercolor=t["surface_subtle"], lightcolor=t["scroll_thumb"], darkcolor=t["scroll_thumb"],
            relief="flat",
        )
        style.map("Reef.Vertical.TScrollbar", background=[("active", t["scroll_hover"])])

    def _hover_nav(self, page_name, entering):
        if page_name == self.current_page:
            return
        t = _THEME
        bg = t["rail_hover"] if entering else t["rail_bg"]
        fg = t["rail_fg_active"] if entering else t["rail_fg"]
        self.navigation[page_name].configure(background=bg, foreground=fg)
        self._nav_rows[page_name].configure(background=bg)
        self._nav_indicators[page_name].configure(background=bg)

    def _set_connection_style(self, connected):
        t = _THEME
        if connected:
            bg, fg, dot = t["status_ok_bg"], t["status_ok_fg"], t["status_ok"]
        else:
            bg, fg, dot = t["status_warn_bg"], t["status_warn_fg"], t["status_warn"]
        self._status_pill.configure(background=bg)
        self._status_dot.configure(background=bg)
        self._status_dot.itemconfigure(self._status_dot_id, fill=dot)
        self._status_label.configure(background=bg, foreground=fg)

    def show_page(self, name):
        t = _THEME
        self.current_page = name
        titles = {
            "Conversations": ("01 / WORKSPACE", "Conversations"),
            "Members": ("02 / DIRECTORY", "Members"),
            "Accounts": ("03 / PROVIDERS & CAPACITY", "Accounts & resources"),
            "Core status": ("04 / DAEMON HEALTH", "Core status"),
        }
        kicker, heading = titles.get(name, ("", name))
        self._page_kicker_var.set(kicker)
        self._page_title_var.set(heading)
        for page_name, page in self.pages.items():
            page.pack_forget()
            active = name == page_name
            bg = t["rail_active"] if active else t["rail_bg"]
            fg = t["rail_fg_active"] if active else t["rail_fg"]
            weight = "bold" if active else "normal"
            self.navigation[page_name].configure(
                background=bg, foreground=fg, font=(self._font, 10, weight))
            self._nav_rows[page_name].configure(background=bg)
            self._nav_indicators[page_name].configure(
                background=t["rail_accent"] if active else t["rail_bg"])
        self.pages[name].pack(fill="both", expand=True)
        if name == "Conversations":
            self.chat.refresh()

    def open_chat(self):
        member_id = self.member_choices.get(self.chat_member.get())
        if member_id:
            self.chat.open_member(member_id)
            self.render_chat()

    def open_selected_member_chat(self):
        selection = self.member_table.selection()
        if selection:
            self.show_page("Conversations")
            self.chat.open_member(selection[0])
            self.render_chat()

    def first_chats(self):
        if not self.chat.pending:
            self.chat.list_cursor = ""
            self.chat.refresh()

    def select_chat(self):
        selection = self.chat_table.selection()
        if selection and selection[0] != self.chat.selected:
            if self.chat.select(selection[0]):
                self.chat_composer.delete("1.0", "end")
                self.render_chat()

    def send_chat(self):
        if self.chat.send(self.chat_composer.get("1.0", "end-1c"), self.selected_mentions()):
            self.hide_mentions()
            self.render_chat()
        else:
            self.conversation_message.set(self.chat.notice)
        return "break"

    def member_names(self):
        return {item["member_id"]: item["display_name"] for item in (self.last_snapshot or {}).get("members", [])}

    def member_caption(self, member_id):
        return f"{self.member_names().get(member_id, 'Member')} · {member_id}"

    def clear_chat_draft(self):
        self.chat_composer.configure(state="normal")
        self.chat_composer.delete("1.0", "end")
        for tag in self.mention_tags:
            self.chat_composer.tag_delete(tag)
        self.mention_tags.clear()
        self.hide_mentions()

    def selected_mentions(self):
        """Only intact, explicitly selected tags authorize a structured mention."""
        t = _THEME
        current = {member["member_id"] for member in (self.chat.group or {}).get("members", [])}
        selected = set()
        for tag, (member_id, text) in list(self.mention_tags.items()):
            spans = self.chat_composer.tag_ranges(tag)
            if len(spans) == 2 and self.chat_composer.get(spans[0], spans[1]) == text:
                selected.add(member_id)
                self.chat_composer.tag_configure(
                    tag,
                    background=t["mention_bg"] if member_id in current else t["mention_stale_bg"],
                    foreground=t["mention_fg"] if member_id in current else t["mention_stale_fg"],
                )
            else:
                self.chat_composer.tag_delete(tag)
                del self.mention_tags[tag]
        return sorted(selected)

    def hide_mentions(self):
        if self.mention_popup is not None:
            self.mention_popup.destroy()
            self.mention_popup = None
        self.mention_candidates = []
        return "break"

    def hide_unfocused_mentions(self):
        if self.closed:
            return
        focused = self.window.focus_get()
        if focused not in (self.chat_composer, getattr(self, "mention_list", None)):
            self.hide_mentions()

    def update_mentions(self, event=None):
        self.selected_mentions()
        if event is not None and event.keysym == "Escape":
            return
        if (self.chat.selected_kind != "group" or not self.chat.group
                or self.chat.group["state"] != "open" or self.chat.pending):
            self.hide_mentions()
            return
        prefix = self.chat_composer.get("insert linestart", "insert")
        match = re.search(r"@([^@\s]*)$", prefix)
        if not match:
            self.hide_mentions()
            return
        query = match.group(1).casefold()
        start = self.chat_composer.index(f"insert - {len(match.group(1)) + 1} chars")
        if any(tag in self.mention_tags for tag in self.chat_composer.tag_names(start)):
            self.hide_mentions()
            return
        candidates = [member["member_id"] for member in self.chat.group["members"]
                      if query in self.member_caption(member["member_id"]).casefold()]
        import tkinter as tk
        if self.mention_popup is None:
            t = _THEME
            self.mention_popup = tk.Toplevel(self.window)
            self.mention_popup.overrideredirect(True)
            self.mention_popup.transient(self.window)
            self.mention_popup.configure(background=t["ink"], padx=1, pady=1)
            self.mention_list = tk.Listbox(
                self.mention_popup, exportselection=False, height=6, width=52,
                background=t["surface"], foreground=t["ink"],
                selectbackground=t["ink"], selectforeground=t["surface"],
                font=(self._font, 10), relief="flat", borderwidth=0, highlightthickness=0,
                activestyle="none",
            )
            self.mention_list.pack(fill="both", expand=True)
            self.mention_list.bind("<ButtonRelease-1>", self.choose_mention)
            self.mention_list.bind("<Return>", self.choose_mention)
            self.mention_list.bind("<Tab>", self.choose_mention)
            self.mention_list.bind("<Escape>", lambda event: self.hide_mentions())
            self.mention_list.bind("<FocusOut>", lambda event: self.window.after_idle(self.hide_unfocused_mentions))
        self.mention_start = start
        self.mention_candidates = candidates
        self.mention_list.delete(0, "end")
        for member_id in candidates:
            self.mention_list.insert("end", self.member_caption(member_id))
        if candidates:
            self.mention_list.selection_set(0)
            self.mention_list.activate(0)
        else:
            self.mention_list.insert("end", "No matching current members")
        self.mention_popup.geometry(f"+{self.chat_composer.winfo_rootx()}+{self.chat_composer.winfo_rooty() - 135}")

    def focus_mentions(self, event=None):
        if self.mention_popup is not None:
            self.mention_list.focus_set()
            return "break"
        return None

    def choose_mention(self, event=None):
        if self.mention_popup is None:
            return None
        selected = self.mention_list.curselection()
        if not selected or selected[0] >= len(self.mention_candidates):
            return "break"
        member_id = self.mention_candidates[selected[0]]
        current = {member["member_id"] for member in (self.chat.group or {}).get("members", [])}
        if member_id not in current:
            return self.hide_mentions()
        text = "@" + self.member_names().get(member_id, "Member")
        start = self.mention_start
        self.chat_composer.delete(start, "insert")
        self.chat_composer.insert(start, text + " ")
        tag = "mention_" + uuid4().hex
        self.chat_composer.tag_add(tag, start, f"{start} + {len(text)} chars")
        self.chat_composer.tag_configure(tag, background=_THEME["mention_bg"], foreground=_THEME["mention_fg"])
        self.mention_tags[tag] = member_id, text
        self.chat_composer.mark_set("insert", f"{start} + {len(text) + 1} chars")
        self.hide_mentions()
        self.chat_composer.focus_set()
        return "break"

    def create_group(self):
        from tkinter import simpledialog
        title = simpledialog.askstring("New group", "Group name (up to 128 UTF-8 bytes):", parent=self.window)
        if title is not None:
            self.chat.group_command("group_create", title=title)
            self.render_chat()

    def show_group(self):
        if self.chat.selected_kind != "group":
            return
        import tkinter as tk
        from tkinter import ttk
        if self.group_window is not None and self.group_window.winfo_exists():
            self.group_window.lift()
            return
        t = _THEME
        self.group_window = tk.Toplevel(self.window)
        self.group_window.title("Group details")
        self.group_window.geometry("720x580")
        self.group_window.configure(background=t["canvas_bg"])
        self.group_window.transient(self.window)
        frame = tk.Frame(self.group_window, background=t["canvas_bg"], padx=18, pady=16)
        frame.pack(fill="both", expand=True)
        self.group_summary = tk.StringVar()
        summary_lbl = tk.Label(frame, textvariable=self.group_summary, background=t["surface"],
                               foreground=t["ink"], font=(self._font, 10), justify="left", anchor="w",
                               padx=14, pady=10, highlightbackground=t["ink"], highlightthickness=1)
        summary_lbl.pack(fill="x", pady=(0, 12))
        _bind_wraplength(summary_lbl, pad=24, minimum=300)
        roster_wrap = tk.Frame(frame, background=t["surface"],
                               highlightbackground=t["ink"], highlightthickness=1)
        roster_wrap.pack(fill="both", expand=True)
        self.group_roster = ttk.Treeview(roster_wrap, columns=("role",), show="tree headings",
                                         height=7, style="Reef.Treeview", selectmode="browse")
        self.group_roster.heading("#0", text="Current members", anchor="w")
        self.group_roster.heading("role", text="Role", anchor="w")
        self.group_roster.column("#0", width=440)
        self.group_roster.column("role", width=100)
        self.group_roster.pack(fill="both", expand=True, padx=2, pady=2)
        self.group_roster.bind("<<TreeviewSelect>>", lambda event: self.render_group_controls())
        row = tk.Frame(frame, background=t["canvas_bg"])
        row.pack(fill="x", pady=10)
        self.group_buttons = {}
        for command in ("remove", "promote", "demote", "transfer"):
            style_name = "Danger.TButton" if command == "remove" else "Reef.TButton"
            button = ttk.Button(row, text=command.title(), style=style_name,
                                command=lambda command=command: self.manage_group(command))
            button.pack(side="left", padx=(0, 6))
            self.group_buttons[command] = button
        invite_row = tk.Frame(frame, background=t["canvas_bg"])
        invite_row.pack(fill="x", pady=(0, 10))
        self.group_invitee = tk.StringVar()
        self.group_invitee_picker = ttk.Combobox(invite_row, textvariable=self.group_invitee,
                                                 state="readonly", style="Reef.TCombobox")
        self.group_invitee_picker.pack(side="left", fill="x", expand=True)
        self.group_buttons["invite"] = ttk.Button(invite_row, text="Invite", style="Primary.TButton",
                                                  command=lambda: self.manage_group("invite"))
        self.group_buttons["invite"].pack(side="left", padx=(8, 0))
        pending_wrap = tk.Frame(frame, background=t["surface"],
                                highlightbackground=t["border"], highlightthickness=1)
        pending_wrap.pack(fill="x")
        self.group_pending = ttk.Treeview(pending_wrap, show="tree", height=3,
                                          style="Reef.Treeview", selectmode="browse")
        self.group_pending.pack(fill="x", padx=2, pady=2)
        self.group_pending.bind("<<TreeviewSelect>>", lambda event: self.render_group_controls())
        footer = tk.Frame(frame, background=t["canvas_bg"])
        footer.pack(fill="x", pady=10)
        for command, caption in (("revoke", "Revoke invitation"), ("rename", "Rename"),
                                 ("leave", "Leave"), ("close", "Close group")):
            style_name = "Danger.TButton" if command in {"leave", "close"} else "Reef.TButton"
            button = ttk.Button(footer, text=caption, style=style_name,
                                command=lambda command=command: self.manage_group(command))
            button.pack(side="left", padx=(0, 6))
            self.group_buttons[command] = button
        hint = tk.Label(frame, text="Invitations need acceptance. New members see only messages from their current membership.",
                        background=t["canvas_bg"], foreground=t["text_muted"], font=(self._font, 9),
                        justify="left", anchor="w")
        hint.pack(fill="x", pady=(2, 0))
        _bind_wraplength(hint, pad=12, minimum=300)
        self.group_rendered = None
        self.chat.want_group = True
        self.chat.next_poll = 0.0
        self.render_group_controls()

    def manage_group(self, command):
        from tkinter import messagebox, simpledialog
        arguments = {"command": command}
        if command in {"remove", "promote", "demote", "transfer"}:
            selection = self.group_roster.selection()
            if not selection:
                return
            arguments["member_id"] = selection[0]
        elif command == "invite":
            member_id = self.group_invitee_choices.get(self.group_invitee.get())
            if member_id is None:
                return
            arguments["member_id"] = member_id
        elif command == "revoke":
            selection = self.group_pending.selection()
            if not selection:
                return
            arguments["invitation_id"] = selection[0]
        elif command == "rename":
            title = simpledialog.askstring("Rename group", "New group name:", parent=self.group_window)
            if title is None:
                return
            arguments["title"] = title
        if command in {"leave", "close", "transfer", "remove"} and not messagebox.askyesno(
                "Confirm group action", {"leave": "Leave this group? Rejoining starts a new history interval.",
                    "close": "Close this group? Retained history stays available; no further messages can be sent.",
                    "transfer": "Transfer ownership to the selected member?", "remove": "Remove the selected member?"}[command],
                parent=self.group_window):
            return
        self.chat.group_command("group_manage", **arguments)
        self.render_chat()

    def render_group_controls(self):
        if self.group_window is None or not self.group_window.winfo_exists():
            return
        group = self.chat.group
        value = repr((group, self.member_names()))
        if value != self.group_rendered:
            self.group_rendered = value
            current = next((member for member in (group or {}).get("members", [])
                            if member.get("membership_id") == (group or {}).get("membership_id")), {})
            interval = ("\nCurrent membership #" + str(group["membership_generation"]) + " · joined " +
                        chat_time_label(current.get("joined_ns")) + ". Only messages from this membership are visible.") if group else ""
            self.group_summary.set((f"{group['title']} · {group['state']} · Your role: {group['role']}" + interval
                                    if group else "Group details unavailable. Refreshing current membership..."))
            for table in (self.group_roster, self.group_pending):
                table.delete(*table.get_children())
            for member in (group or {}).get("members", []):
                self.group_roster.insert("", "end", iid=member["member_id"], text=self.member_caption(member["member_id"]),
                                         values=(member["role"],))
            for invitation in (group or {}).get("invitations", []):
                self.group_pending.insert("", "end", iid=invitation["invitation_id"],
                                          text="Pending: " + self.member_caption(invitation["recipient_id"]))
            current = {member["member_id"] for member in (group or {}).get("members", [])}
            self.group_invitee_choices = {self.member_caption(member): member for member in self.member_names() if member not in current}
            self.group_invitee_picker.configure(values=list(self.group_invitee_choices))
            if self.group_invitee.get() not in self.group_invitee_choices:
                self.group_invitee.set(next(iter(self.group_invitee_choices), ""))
        permitted = (group or {}).get("permitted_actions", [])
        selected = self.group_roster.selection()
        target = next((member for member in (group or {}).get("members", []) if selected and member["member_id"] == selected[0]), {})
        for command, button in self.group_buttons.items():
            allowed = self.chat.connected and not self.chat.pending and command in permitted
            if command in {"remove", "promote", "demote", "transfer"}:
                allowed = allowed and bool(target) and target.get("role") != "owner"
                if command == "promote":
                    allowed = allowed and target.get("role") == "member"
                if command == "demote":
                    allowed = allowed and target.get("role") == "admin"
                if command == "remove" and (group or {}).get("role") == "admin":
                    allowed = allowed and target.get("role") == "member"
            elif command == "invite":
                allowed = allowed and bool(self.group_invitee_choices)
            elif command == "revoke":
                allowed = allowed and bool(self.group_pending.selection())
            button.configure(state="normal" if allowed else "disabled")

    def show_invitations(self):
        import tkinter as tk
        from tkinter import ttk
        if self.invitation_window is not None and self.invitation_window.winfo_exists():
            self.invitation_window.lift()
            return
        t = _THEME
        self.invitation_window = tk.Toplevel(self.window)
        self.invitation_window.title("Incoming group invitations")
        self.invitation_window.geometry("660x380")
        self.invitation_window.configure(background=t["canvas_bg"])
        self.invitation_window.transient(self.window)
        frame = tk.Frame(self.invitation_window, background=t["canvas_bg"], padx=18, pady=16)
        frame.pack(fill="both", expand=True)
        self.invitation_disclosure = ("Joining is voluntary. Invitation payloads last 7 days. Decision receipts remain for at least 30 days; "
                                      "bounded identity records can remain longer to prevent replay. "
                                      "You see only messages after joining. Accepting does not wake members.")
        disc_lbl = tk.Label(frame, text=self.invitation_disclosure, background=t["surface"],
                            foreground=t["ink"], font=(self._font, 9), justify="left", anchor="w",
                            padx=14, pady=10, highlightbackground=t["ink"], highlightthickness=1)
        disc_lbl.pack(fill="x", pady=(0, 12))
        _bind_wraplength(disc_lbl, pad=24, minimum=300)
        table_wrap = tk.Frame(frame, background=t["surface"],
                              highlightbackground=t["ink"], highlightthickness=1)
        table_wrap.pack(fill="both", expand=True)
        self.invitation_table = ttk.Treeview(table_wrap, show="tree", style="Reef.Treeview", selectmode="browse")
        self.invitation_table.pack(fill="both", expand=True, padx=2, pady=2)
        self.invitation_table.bind("<<TreeviewSelect>>", lambda event: self.render_invitations())
        row = tk.Frame(frame, background=t["canvas_bg"])
        row.pack(fill="x", pady=(12, 0))
        ttk.Button(row, text="First page / Refresh", style="Ghost.TButton",
                   command=lambda: self.chat.invitation_page(first=True)).pack(side="left")
        self.invitation_more = ttk.Button(row, text="More", style="Ghost.TButton",
                                          command=self.chat.invitation_page)
        self.invitation_more.pack(side="left", padx=(6, 0))
        self.invitation_buttons = {}
        for decision in ("decline", "accept"):
            style_name = "Primary.TButton" if decision == "accept" else "Reef.TButton"
            button = ttk.Button(row, text=decision.title(), style=style_name,
                                command=lambda decision=decision: self.respond_invitation(decision))
            button.pack(side="right", padx=(6, 0))
            self.invitation_buttons[decision] = button
        self.invitations_rendered = None
        self.chat.invitation_page(first=True)
        self.render_invitations()

    def respond_invitation(self, decision):
        selected = self.invitation_table.selection()
        if selected:
            self.chat.group_command("invitation_respond", invitation_id=selected[0], decision=decision)
            self.render_chat()

    def render_invitations(self):
        if self.invitation_window is None or not self.invitation_window.winfo_exists():
            return
        value = repr(self.chat.invitations)
        if value != self.invitations_rendered:
            self.invitations_rendered = value
            self.invitation_table.delete(*self.invitation_table.get_children())
            for item in self.chat.invitations:
                self.invitation_table.insert("", "end", iid=item["invitation_id"],
                    text=item["title"] + " · from " + self.member_caption(item["inviter_id"]))
        enabled = self.chat.connected and not self.chat.pending
        self.invitation_more.configure(state="normal" if enabled and self.chat.next_invitation_cursor else "disabled")
        for button in self.invitation_buttons.values():
            button.configure(state="normal" if enabled and self.invitation_table.selection() else "disabled")

    def chat_activity(self):
        member_id = self.chat.selected_member
        if member_id and self.member_table.exists(member_id):
            self.member_table.selection_set(member_id)
            self.show_member_activity()
            self.show_page("Members")

    def render_chat(self):
        chat = self.chat
        if chat.reset_draft or chat.clear_draft or (self.chat_rendered is not None and
                self.chat_rendered[0] != chat.selected and not chat.pending):
            self.clear_chat_draft()
            chat.reset_draft = chat.clear_draft = False
        self.selected_mentions()
        self.conversation_message.set(chat.notice)
        names = self.member_names()
        entries = [(item["conversation_id"], ("[Group] " + item["title"] +
                    (" (closed)" if item["state"] == "closed" else "") if item["kind"] == "group" else
                    names.get(item["member_id"], item["name"])))
                   for item in chat.conversations]
        current = [(row, self.chat_table.item(row, "text")) for row in self.chat_table.get_children()]
        if entries != current:
            for row in self.chat_table.get_children():
                self.chat_table.delete(row)
            for identifier, name in entries:
                self.chat_table.insert("", "end", iid=identifier, text=name)
        if chat.selected and self.chat_table.exists(chat.selected):
            self.chat_table.selection_set(chat.selected)
        selected_name = next((name for identifier, name in entries if identifier == chat.selected),
                             names.get(chat.selected_member, "Private conversation"))
        if chat.selected_kind == "group":
            selected_name = ((chat.group["title"] + " · " + chat.group["state"]) if chat.group else "Group · refreshing membership")
        self.chat_title.set(selected_name if chat.selected else "Choose a member to begin")
        usage = chat.usage
        used = usage.get("used_bytes")
        self.chat_usage.set((f"Your history: {used / 1048576:.2f} MiB / 1 GiB · up to 7 days"
                             if used is not None else "History lasts up to 7 days, within your 1 GiB allowance.") +
                            " · across all conversations")
        view = (chat.selected, chat.connected, chat.human_id, repr(chat.messages), chat.before)
        if self.chat_rendered != view:
            self.chat_rendered = view
            self.chat_transcript.configure(state="normal")
            self.chat_transcript.delete("1.0", "end")
            if not chat.connected:
                self.chat_transcript.insert("end", "Reconnect to read your available conversation history.", "empty")
            elif not chat.selected:
                self.chat_transcript.insert("end", "Open a private chat, create a group, or accept an invitation.", "empty")
            elif not chat.messages:
                self.chat_transcript.insert("end", "No retained messages are available on this page.", "empty")
            for item in chat.messages:
                is_you = item["author_id"] == chat.human_id
                author = "You" if is_you else names.get(item["author_id"], "Member")
                self.chat_transcript.insert("end", author + "\n", "author_you" if is_you else "author")
                self.chat_transcript.insert("end", item["body"] + "\n", "body")
                if chat.selected_kind == "group":
                    self.chat_transcript.insert("end", "Original expiry: " + chat_time_label(item["expires_ns"]) + "\n", "outcome")
                if is_you:
                    if chat.selected_kind == "group":
                        text = "\n".join(names.get(wake["member_id"], wake["member_id"]) + ": " + wake_label(wake)
                                         for wake in item.get("wakes", [])) or "No wake requested"
                    else:
                        text = wake_label(item["wake"])
                    self.chat_transcript.insert("end", text + "\n", "outcome")
            self.chat_transcript.configure(state="disabled")
            self.chat_transcript.see("end")
        enabled = chat.connected and chat.actions is not None and not chat.pending
        can_send = enabled and chat.selected and (chat.selected_kind != "group" or
                    (chat.group is not None and chat.group["state"] == "open"))
        self.chat_open_button.configure(state="normal" if enabled and self.member_choices else "disabled")
        self.chat_create_button.configure(state="normal" if enabled else "disabled")
        self.chat_invitations_button.configure(state="normal" if enabled else "disabled")
        self.chat_group_button.configure(state="normal" if chat.selected_kind == "group" else "disabled")
        self.chat_send_button.configure(state="normal" if can_send else "disabled")
        self.chat_older_button.configure(state="normal" if enabled and chat.next_cursor else "disabled")
        self.chat_more_button.configure(state="normal" if enabled and chat.next_list_cursor else "disabled")
        self.chat_composer.configure(state="normal" if can_send else "disabled")
        self.render_group_controls()
        self.render_invitations()

    def apply_update(self, update):
        if not update["connected"]:
            self.connected = False
            self._set_connection_style(False)
            self.chat.set_connected(False)
            self.render_chat()
            for row in self.member_table.get_children():
                self.member_table.set(row, "autonomy", "Unavailable")
            self.show_member_activity()
            self.show_resources()
            self.auto_open_operation = None
            self.update_account_controls()
            self.stop_button.configure(state="disabled")
            self.connection.set("Disconnected - showing last received state" if self.last_snapshot else
                                "Core unavailable - reconnecting...")
            if self.last_snapshot is None:
                self.member_summary.set("Members are unavailable while Core is disconnected.")
                self.core_status.set("Core could not be reached.\n\nThe desktop will retry automatically.\n"
                                     "You can also select Reconnect.")
            return
        snapshot = update["snapshot"]
        self.connected = True
        self._set_connection_style(True)
        self.chat.set_connected(True)
        self.last_snapshot = snapshot
        self.connection.set("Connected to Core - bounded status window" if snapshot.get("snapshot_truncated")
                            else "Connected to Core")
        members = snapshot["members"]
        self.member_summary.set(f"{len(members)} registered member(s)" if members else "No registered members.")
        selected_member = self.member_table.selection()
        for row in self.member_table.get_children():
            self.member_table.delete(row)
        for member in members:
            name = member["display_name"] if member["display_name"] != "Unknown" else member["member_id"]
            self.member_table.insert("", "end", iid=member["member_id"], values=(name, member["identity_state"], member["brain_state"],
                member["habitat_state"], member.get("autonomy", {}).get("state", "unavailable").replace("_", " ").capitalize()))
        if selected_member and self.member_table.exists(selected_member[0]):
            self.member_table.selection_set(selected_member[0])
        elif members:
            self.member_table.selection_set(members[0]["member_id"])
        self.show_resources()
        self.show_member_activity()
        service = snapshot["service"]
        self.connection_notice.set(account_connection_copy(snapshot))
        self.core_status.set(
            f"Service state: {service['state']}\nProcess ID: {service['pid']}\n"
            f"Service instance: {service['instance_id']}\n\n"
            f"Registered members: {len(members)}\nObserved operations: {snapshot['operation_count']}\n\n"
            f"Recovery: {snapshot['recovery']['state']}\n{snapshot['recovery']['summary']}\n\n"
            f"{default_model_label(snapshot.get('default_model'))}\n\n"
            "Account sign-in and binding are available under Accounts.\n"
            "No model request or member activity is started by viewing this desktop.")
        selected = self.selected_account()
        for row in self.account_table.get_children():
            self.account_table.delete(row)
        for account in snapshot["accounts"]:
            self.account_table.insert("", "end", iid=account["account_id"],
                                      values=(account["alias"], account["state"], account["account_ref"]))
        if selected and self.account_table.exists(selected):
            self.account_table.selection_set(selected)
        elif snapshot["accounts"]:
            self.account_table.selection_set(snapshot["accounts"][0]["account_id"])
        self.member_choices = {f"{member['display_name']} ({member['member_id'][:8]})": member["member_id"]
                               for member in members if member["identity_state"] == "registered"}
        self.member_picker.configure(values=list(self.member_choices))
        if self.binding_member.get() not in self.member_choices:
            self.binding_member.set(next(iter(self.member_choices), ""))
        self.chat_member_picker.configure(values=list(self.member_choices))
        if self.chat_member.get() not in self.member_choices:
            self.chat_member.set(next(iter(self.member_choices), ""))
        self.render_chat()
        self.show_binding()
        for attempt in snapshot["login_attempts"]:
            previous = self.attempts.get(attempt["operation_id"], {})
            if attempt["state"] == "waiting" and previous.get("public_url"):
                attempt = {**attempt, "public_url": previous["public_url"]}
            self.attempts[attempt["operation_id"]] = attempt
        self.select_account()

    def selected_account(self):
        selection = self.account_table.selection()
        return selection[0] if selection else None

    def show_resources(self):
        members = (self.last_snapshot or {}).get("members", [])
        autonomy = ["Autonomous activity (visible member window)"]
        if self.connected:
            autonomy.extend(state.replace("_", " ").capitalize() + ": " + str(sum(
                member.get("autonomy", {}).get("state", "unavailable") == state for member in members))
                for state in AUTONOMY_STATES)
        else:
            autonomy.append("Autonomous activity status is unavailable while disconnected.")
        if "members" in (self.last_snapshot or {}).get("snapshot_truncated", {}):
            autonomy.append("Member status is truncated; these counts do not cover every member.")
        autonomy.append("Eligible members still require admission; status reads do not schedule work.")
        autonomy.extend(["", ""])
        resources = (self.last_snapshot or {}).get("resources")
        if resources is None:
            self.resource_summary.set("\n".join(autonomy) + "Resource observations are unavailable.\n\n"
                "Provider allowance: Unknown\nMachine capacity: Unknown")
            return
        supply, occupancy = resources["supply"], resources["occupancy"]
        lines = autonomy + ["Local execution", ""]
        if supply:
            lines.extend([f"Authorized permits: {supply['worker_slots']}",
                f"Protected permits: {supply['reserve_slots']}", f"Supply source: {supply['source']}"])
        else:
            lines.append("Authorized execution capacity: Unknown")
        lines.extend([f"Occupied permits: {occupancy['workers']}",
            f"Unresolved activities: {occupancy['unresolved']}",
            ""])
        host = resources["host_observation"]
        if host:
            lines.extend([f"Observed CPU supply: {host['cpu_count']} ({host['cpu_source']})"])
            for field, title in (("memory", "Memory"), ("storage", "Storage")):
                available, total = host[field]["available_bytes"], host[field]["total_bytes"]
                lines.append(f"{title}: " + (f"{available / 2**30:.1f} GiB available / {total / 2**30:.1f} GiB total"
                    if available is not None and total is not None else "Unknown") + f" ({host[field]['source']})")
            lines.extend(["Measurement age: " + elapsed_label(host["observed_at_ns"]),
                          "Measurements do not reserve hardware capacity.", ""])
        else:
            lines.extend(["Machine RAM, CPU and storage measurements: Unknown", ""])
        lines.extend([
            "Account use", f"Whole-turn account owners: {occupancy['account_owners']}",
            "An account remains owned during tool work and model pauses.",
            "New activities have no total deadline; individual requests retain timeouts.", ""])
        configuration = resources["experiment_configuration"]
        if configuration["configured_fraction"] is not None:
            lines.extend([f"Selected experiment target: {configuration['configured_fraction']:.0%} of weekly allowance",
                          f"Enforcement: {configuration['enforcement']}",
                          f"Experiment account: {configuration['account_ref']}", ""])
        accounts = (self.last_snapshot or {}).get("accounts", [])
        for observation in resources["observations"]:
            name = next((item["alias"] for item in accounts
                         if item["account_id"] == observation["route_id"]), observation["account_ref"])
            experiment = observation["experiment"]
            fraction = experiment["configured_fraction"]
            measured = experiment["measured_fraction"]
            lines.extend([name, f"Provider availability: {observation['availability']}",
                f"Authorization: {observation['authorization']}",
                f"Included-only spending: {observation['included_only']}",
                "Configured weekly experiment: " + (f"{fraction:.0%}" if fraction is not None else "Not configured"),
                "Measured experiment consumption: " + (f"{measured:.1%}" if measured is not None else "Unknown"),
                f"Experiment enforcement: {experiment['enforcement']}",
                f"Observation source: {observation['source']}",
                "Observation age: " + elapsed_label(observation['observed_at_ns']), ""])
        if not resources["observations"]:
            lines.extend(["Provider allowance: Unknown", "No supported provider observation is available.", ""])
        if resources.get("truncated"):
            lines.append("This is a bounded resource window; use a scoped member read for missing details.")
        lines.extend([f"Automatic allocation: {resources['decision']['state']}",
                      "Chat history and lasting-memory capacity: Unavailable in this view."])
        self.resource_summary.set("\n".join(lines))

    def show_member_activity(self):
        selection = self.member_table.selection()
        member = next((member for member in (self.last_snapshot or {}).get("members", [])
                       if selection and member["member_id"] == selection[0]), {})
        autonomy = member.get("autonomy") or autonomy_view(None)
        if not self.connected:
            autonomy = autonomy_view(None)
        state = autonomy["state"]
        description = {"resting": "The member has no activity admitted at present.",
                       "eligible": "Eligible for admission; execution has not been promised.",
                       "blocked": "Admission is blocked by the observed condition.",
                       "running": "An autonomous activity is running.",
                       "recovery_needed": "The original activity needs recovery; it will not be restarted here.",
                       "unavailable": "No current autonomous status was provided."}[state]
        if not self.connected:
            description = "Current status is unavailable while disconnected."
        lines = ["Autonomy: " + state.replace("_", " ").capitalize() + " · " + description,
                 "Next self-chosen time: " + ("Unavailable" if state == "unavailable" else chat_time_label(autonomy["next_at_ns"])
                     if autonomy["next_at_ns"] is not None else "Not scheduled")]
        if autonomy["reason"]:
            lines.append("Reason: " + autonomy["reason"].replace("_", " "))
        self.autonomy_notice.set("\n".join(lines))
        if self.pending_stop:
            self.stop_button.configure(state="disabled")
            return
        resources = (self.last_snapshot or {}).get("resources") or {}
        activities = [item for item in resources.get("activities", [])
                      if selection and item["member_id"] == selection[0] and item["state"] != "ended"]
        self.activity_target = activities[0] if len(activities) == 1 else None
        if self.activity_target:
            activity = self.activity_target
            self.activity_notice.set(f"Activity: {activity['state']} / {activity['stop_state']}\n"
                f"{elapsed_label(activity['created_at_ns'])}\n"
                f"Original activity: {activity['operation_id']}")
        else:
            self.activity_notice.set("No current activity is confirmed for this member." if resources else
                                     "Current activity is unavailable.")
        enabled = (self.connected and self.actions is not None and self.pending_lookup is None
                   and self.activity_target is not None and self.activity_target["stop_state"] == "none")
        self.stop_button.configure(state="normal" if enabled else "disabled")

    def stop_activity(self):
        # Use the activity already displayed. Do not replace it with a current
        # server-side "latest activity" if the selection or reply has gone stale.
        if (not self.connected or self.actions is None or self.pending_stop
                or self.pending_lookup or self.activity_target is None):
            return
        arguments = {"member_id": self.activity_target["member_id"], "operation_id": uuid4().hex,
                     "target_operation_id": self.activity_target["operation_id"]}
        if self.actions.submit("activity_stop", **arguments):
            self.pending_stop = arguments
            self.activity_notice.set("Stop requested for the displayed original activity. Waiting for Core...")
            self.stop_button.configure(state="disabled")
        else:
            self.activity_notice.set("A control action is still in progress. Please wait.")

    def apply_stop_result(self, action, arguments, reply):
        pending = self.pending_stop
        if not pending or arguments.get("operation_id") != pending["operation_id"]:
            return
        result = reply.get("result") or {}
        if action == "lookup" and reply.get("status") == "known" and result.get("state") == "settled":
            outcome = result.get("outcome") or {}
            if outcome.get("status") == "known":
                stopped = outcome.get("activity") or outcome.get("result") or {}
                if not stopped:
                    resources = (self.last_snapshot or {}).get("resources") or {}
                    stopped = next((item for item in resources.get("activities", [])
                        if item["operation_id"] == pending["target_operation_id"]), {})
                stop_state = stopped.get("stop_state")
                if stop_state == "ended" or stopped.get("state") == "ended":
                    message = "The original activity has ended."
                elif stop_state == "recovery_needed":
                    message = "The original activity needs recovery; its account remains reserved."
                else:
                    message = "Stopping the original activity. Waiting for confirmed termination or recovery."
                self.activity_notice.set(message)
            else:
                self.activity_notice.set("Original stop was refused: " + label(outcome.get("reason")))
            self.pending_lookup = self.pending_stop = None
        elif reply.get("status") == "rejected":
            self.activity_notice.set("Stop refused: " + label(reply.get("reason")))
            self.pending_lookup = self.pending_stop = None
        else:
            self.pending_lookup = pending["operation_id"]
            self.activity_notice.set("Inspecting the original stop command; no replacement command will be sent.")
        self.update_account_controls()
        self.poller.refresh()

    def select_account(self):
        account = self.selected_account()
        attempt = self.attempts.get(self.login_operation)
        if attempt is None or attempt["account_id"] != account:
            candidates = [item for item in self.attempts.values() if item["account_id"] == account]
            attempt = max(candidates, key=lambda item: item["updated_at_ns"], default=None)
            self.login_operation = attempt["operation_id"] if attempt else None
        if attempt:
            states = {"starting": "Preparing sign-in...", "waiting": "Waiting for browser sign-in.",
                      "succeeded": "Sign-in verified by Core.", "cancelled": "Sign-in cancelled.",
                      "timed_out": "Sign-in timed out.", "failed": "Sign-in failed.",
                      "unknown": "Sign-in result is unknown. Inspect the original attempt before retrying."}
            text = states[attempt["state"]]
            if attempt["reason"]:
                text += "\nReason: " + attempt["reason"]
            self.login_message.set(text + "\nAttempt: " + attempt["operation_id"])
        else:
            self.login_message.set("Select " + CHATGPT_SIGN_IN_BUTTON + " to open your system browser.")
        self.update_account_controls()

    def update_account_controls(self):
        available = self.connected and self.actions is not None
        can_mutate = available and self.pending_lookup is None
        selected = self.selected_account()
        attempt = self.attempts.get(self.login_operation, {})
        active = attempt.get("state") in {"starting", "waiting"}
        has_url = active and bool(attempt.get("public_url"))
        for button, enabled in ((self.register_button, can_mutate),
                                (self.sign_in_button, can_mutate and selected and not active),
                                (self.browser_button, available and has_url),
                                (self.copy_button, available and has_url),
                                (self.cancel_login_button, available and active),
                                (self.verify_account_button, can_mutate and selected and not active),
                                (self.refresh_account_button, can_mutate and selected and not active),
                                (self.bind_button, can_mutate and selected and bool(self.member_choices))):
            button.configure(state="normal" if enabled else "disabled")

    def submit_account(self, action, **arguments):
        if not self.connected or self.actions is None:
            self.account_notice.set("Reconnect to Core before changing accounts.")
            return False
        if not self.actions.submit(action, **arguments):
            self.account_notice.set("An account action is still in progress. Please wait.")
            return False
        return True

    def register_account(self):
        if self.pending_lookup:
            return
        alias = self.account_alias.get().strip()
        if not alias or len(alias) > 80 or not alias.isprintable():
            self.account_notice.set("Enter a printable account label of 1 to 80 characters.")
            return
        if self.submit_account("account_register", alias=alias, operation_id=uuid4().hex):
            self.account_notice.set("Registering account...")

    def start_login(self):
        account = self.selected_account()
        if not account:
            self.account_notice.set("Select or register an account first.")
            return
        if self.attempts.get(self.login_operation, {}).get("state") in {"starting", "waiting"}:
            self.account_notice.set("This sign-in is already active. Open its browser link or cancel it.")
            return
        operation = uuid4().hex
        if self.submit_account("login_start", account_id=account, operation_id=operation):
            self.login_operation = self.auto_open_operation = operation
            self.attempts[operation] = {"operation_id": operation, "account_id": account,
                                        "state": "starting", "reason": "", "updated_at_ns": time.time_ns()}
            self.account_notice.set("Preparing sign-in. Your system browser will open when Core is ready.")
            self.select_account()

    def maintain_account(self, action):
        account = self.selected_account()
        if not account or self.pending_lookup:
            return
        if self.submit_account(action, account_id=account, operation_id=uuid4().hex):
            self.account_notice.set("Checking the saved account..." if action == "account_verify"
                                    else "Requesting session refresh...")

    def cancel_login(self):
        if self.login_operation and self.submit_account("login_cancel", operation_id=uuid4().hex,
                                                       target_operation_id=self.login_operation):
            self.auto_open_operation = None
            self.account_notice.set("Requesting sign-in cancellation...")

    def open_browser(self):
        attempt = self.attempts.get(self.login_operation, {})
        if attempt.get("state") != "waiting" or not attempt.get("public_url"):
            self.account_notice.set("The sign-in link is not currently available.")
            return
        if self.submit_account("open_browser", url=attempt["public_url"]):
            self.account_notice.set("Opening the system browser. Complete sign-in there, then return to Reef.")

    def copy_login_link(self):
        attempt = self.attempts.get(self.login_operation, {})
        if not self.connected or attempt.get("state") != "waiting" or not attempt.get("public_url"):
            return
        self.window.clipboard_clear()
        self.window.clipboard_append(public_login_url(attempt["public_url"]))
        self.account_notice.set("Sign-in link copied. Open it in a browser on this Reef machine.")

    def bind_account(self):
        if self.pending_lookup:
            return
        account = self.selected_account()
        member = self.member_choices.get(self.binding_member.get())
        if not account or not member or self.last_snapshot is None:
            self.account_notice.set("Select an account and a member first.")
            return
        binding = next((item for item in self.last_snapshot["account_bindings"]
                        if item["member_id"] == member), {})
        if self.submit_account("account_bind", member_id=member, account_id=account,
                               expected_version=binding.get("version", 0), operation_id=uuid4().hex):
            self.account_notice.set("Requesting account binding...")

    def show_binding(self):
        member = self.member_choices.get(self.binding_member.get())
        if not self.last_snapshot or not member:
            self.binding_summary.set("Select a member to inspect its current account binding.")
            return
        binding = next((item for item in self.last_snapshot["account_bindings"]
                        if item["member_id"] == member), None)
        if binding:
            alias = next((item["alias"] for item in self.last_snapshot["accounts"]
                          if item["account_id"] == binding["account_id"]), binding["account_id"][:8])
            self.binding_summary.set(f"Current account: {alias}\nBinding state: {binding['state']} "
                                     f"(version {binding['version']})")
        else:
            self.binding_summary.set("No explicit account binding for this member.")

    def apply_account_result(self, event):
        action, arguments, reply = event["action"], event["arguments"], event["reply"]
        if type(reply) is not dict or reply.get("status") not in {"known", "unknown", "rejected"}:
            reply = {"status": "unknown", "result": None}
        result = reply.get("result")
        if action == "activity_stop" or action == "lookup" and self.pending_stop:
            self.apply_stop_result(action, arguments, reply)
            return
        if action == "open_browser":
            opened = reply["status"] == "known" and type(result) is dict and result.get("opened") is True
            self.account_notice.set("Browser opened; waiting for Core to verify sign-in." if opened else
                "The browser could not be opened. Install a system browser if needed, then use Open browser "
                "or Copy sign-in link.")
            return
        if action in {"login_start", "login_status", "login_cancel"}:
            try:
                if reply["status"] != "known":
                    raise ValueError("Login observation unavailable")
                attempt = login_view(result, include_url=True)
                self.attempts[attempt["operation_id"]] = attempt
                if self.auto_open_operation == attempt["operation_id"]:
                    if attempt.get("public_url") and attempt["state"] == "waiting":
                        self.auto_open_operation = None
                        self.login_operation = attempt["operation_id"]
                        self.open_browser()
                    elif attempt["state"] not in {"starting", "waiting"}:
                        self.auto_open_operation = None
            except (ValueError, TypeError):
                self.auto_open_operation = None
                operation = arguments.get("target_operation_id") or arguments.get("operation_id")
                previous = self.attempts.get(operation)
                if previous:
                    previous.pop("public_url", None)
                    previous["state"] = "unknown" if reply["status"] == "unknown" else "failed"
                    previous["reason"] = label(reply.get("reason"), fallback="observation_unavailable")
                self.account_notice.set("Sign-in observation unavailable. Reef will inspect the original attempt.")
            self.select_account()
        elif action == "lookup":
            if reply["status"] == "known" and type(result) is dict and result.get("state") == "settled":
                self.pending_lookup = None
                outcome = result.get("outcome", {})
                outcome_result = outcome.get("result")
                authorization = outcome_result.get("authorization") if type(outcome_result) is dict else None
                if outcome.get("status") == "known" and type(authorization) is dict:
                    message = "Session refresh result: " + label(authorization.get("state"))
                    if authorization.get("reason"):
                        message += "\nReason: " + label(authorization["reason"])
                    self.account_notice.set(message)
                else:
                    self.account_notice.set("Original account action confirmed." if outcome.get("status") == "known"
                                            else "Original account action rejected. Refresh the account state before retrying.")
        elif reply["status"] == "known":
            messages = {"account_register": "Account registered. Select it and sign in.",
                        "account_bind": "Account binding updated.",
                        "account_verify": "Saved account check accepted. Waiting for the original result.",
                        "account_refresh": "Session refresh accepted. Waiting for the original result."}
            self.account_notice.set(messages.get(action, "Account action confirmed."))
            if action in {"account_refresh", "account_verify"}:
                self.pending_lookup = arguments["operation_id"]
            if action == "account_register":
                self.account_alias.set("")
        elif reply["status"] == "unknown":
            self.pending_lookup = arguments["operation_id"]
            self.account_notice.set("Account action result unknown. Inspecting original operation: " + self.pending_lookup)
        else:
            self.account_notice.set("Account action rejected: " + label(reply.get("reason")))
        self.update_account_controls()
        self.poller.refresh()

    def schedule_update(self):
        if self.closed:
            return
        update = self.poller.take_latest()
        if update is not None:
            self.apply_update(update)
        if self.actions is not None:
            event = self.actions.take_result()
            if event is not None:
                self.apply_account_result(event)
            if self.connected and time.monotonic() >= self.next_login_poll:
                self.next_login_poll = time.monotonic() + POLL_SECONDS
                if self.pending_lookup:
                    self.actions.submit("lookup", operation_id=self.pending_lookup)
                elif self.attempts.get(self.login_operation, {}).get("state") in {"starting", "waiting", "unknown"}:
                    self.actions.submit("login_status", operation_id=self.login_operation)
        self.chat.tick()
        self.render_chat()
        self.after_id = self.window.after(100, self.schedule_update)

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.poller.close()
        self.chat.close()
        if self.actions is not None:
            self.actions.close()
        self.attempts.clear()
        if self.after_id is not None:
            self.window.after_cancel(self.after_id)
        self.window.destroy()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True, help="Core service state directory.")
    parser.add_argument("--fullscreen", action="store_true", help="Use the entire display without a window manager.")
    parser.add_argument("--maximized", action="store_true", help="Maximize the managed desktop window.")
    args = parser.parse_args(argv)
    if sys.platform != "linux" or os.getuid() == 0 or os.getuid() != os.geteuid():
        parser.error("The desktop requires a non-root Linux user")
    display = local_display(os.environ)
    if display is None:
        parser.error("The desktop requires an existing local X display without an SSH session")
    sys.path.insert(0, str(ROOT))
    try:
        lock = acquire_session_lock("display:" + display)
    except OSError:
        print("Reef could not secure its desktop session.", file=sys.stderr)
        return 1
    if lock is None:
        print("Reef desktop is already open on this display.", file=sys.stderr)
        return 0
    try:
        try:
            import tkinter as tk
        except ImportError:
            print("Reef desktop requires the operating system's Python Tk package.", file=sys.stderr)
            return 1
        try:
            window = tk.Tk()
        except tk.TclError:
            print("Reef could not open the local graphical display.", file=sys.stderr)
            return 1
        app = ReefDesktop(window, SnapshotPoller(args.root), fullscreen=args.fullscreen,
                          maximized=args.maximized, actions=AccountActions(args.root),
                          chat_actions=AccountActions(args.root))
        try:
            window.mainloop()
        finally:
            if not app.closed:
                app.close()
    finally:
        lock.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
