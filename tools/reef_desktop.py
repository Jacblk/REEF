"""Open Reef in a Linux desktop session or over SSH X11 forwarding (ssh -X).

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
import secrets
import socket
import subprocess
import sys
import threading
import time
from uuid import uuid4


ROOT = Path(__file__).resolve().parent.parent
POLL_SECONDS = 2.0
LOGIN_STATES = frozenset({"starting", "waiting", "succeeded", "cancelled", "timed_out", "failed", "unknown"})
AUTONOMY_STATES = ("resting", "eligible", "blocked", "running", "recovery_needed", "unavailable")
BIRTH_STATES = ("submitted", "queued", "committed", "withdrawn", "rejected")
LIFECYCLE_CONTROL_ACTIONS = ("emergency_stop", "suspend", "isolate")
BASELINE_RESOURCE_DISCLOSURE = (
    "Default v1 baseline (core_default_baseline_v1): finite shared host resources; "
    "no promise of unlimited growth or permanent free storage; zero implicit inheritance (B61); "
    "birth application rights end on commit (B38). The creator keeps model, task and VM controls. "
    "Manual byte/duration quotas, fixed personality or lifelong goals, model/API credentials, "
    "and copy/fork options are excluded in v1."
)
_HEX32 = re.compile(r"[0-9a-f]{32}\Z")
_REASON_RE = re.compile(r"[a-z0-9_]{1,100}\Z")
_SCOPE_RE = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")


def core_client(root, *, action="snapshot"):
    """Share the bridge's action wait across all pages of one Tk request."""
    from reef.core import CoreServiceClient
    from tools import reef_desktop_bridge as bridge

    timeout = bridge.SLOW_TIMEOUT_SECONDS if action in bridge.SLOW_ACTIONS else bridge.DEFAULT_TIMEOUT_SECONDS
    return bridge._SnapshotReader(lambda seconds: CoreServiceClient(root, timeout_seconds=seconds), timeout)


def _read_detail(client, action, arguments, closed):
    """Accumulate one consistent revision and never replay a mutation."""
    changed = {"status": "unknown", "reason": "snapshot_changed", "result": None}
    for _ in range(2):
        first = client.request(action, **arguments)
        base = first.get("result") or {}
        if first["status"] != "known" or "next_cursor" not in base:
            return first
        version, sizes = base["version"], base["available"]
        if base["offset"] != 0 or any(type(n) is not int or n < 0 for n in sizes.values()):
            return changed
        rows = {field: list(base[field]) for field in sizes}
        cursor, offset = base["next_cursor"], 0
        while cursor and not closed():
            end = max(map(len, rows.values()), default=0)
            if end <= offset or cursor != f"{version}:{end}":
                return changed
            offset = end
            page = client.request(action, **arguments, cursor=cursor)
            if page.get("reason") == "snapshot_changed":
                break
            if page["status"] != "known":
                return page
            data = page["result"]
            if data["version"] != version or data["offset"] != offset or data["available"] != sizes:
                return changed
            for field, total in sizes.items():
                if len(rows[field]) != min(offset, total) or type(data[field]) is not list:
                    return changed
                rows[field].extend(data[field])
            cursor = data["next_cursor"]
        if closed():
            return changed
        if not cursor:
            if any(len(rows[field]) != total for field, total in sizes.items()):
                return changed
            return {**first, "result": {**base, **rows, "next_cursor": ""}}
    return changed


class AccountActions:
    """One outstanding request per control, observation and ordinary lane."""

    def __init__(self, root, *, client_factory=core_client):
        self.root, self.client_factory = root, client_factory
        self.results = queue.Queue(maxsize=3)
        self._lock = threading.Lock()
        self._busy = set()
        self._closed = False

    def submit(self, action, /, **arguments):
        from tools.reef_desktop_bridge import _lane
        lane = _lane(action)
        with self._lock:
            if self._closed or lane in self._busy:
                return False
            self._busy.add(lane)
        try:
            threading.Thread(target=self._run, args=(action, arguments),
                             name="reef-desktop-" + lane, daemon=True).start()
        except RuntimeError:
            with self._lock:
                self._busy.discard(lane)
            return False
        return True

    def _run(self, action, arguments):
        from tools.reef_desktop_bridge import redact_arguments
        try:
            client = (core_client(self.root, action=action) if self.client_factory is core_client
                      else self.client_factory(self.root))
            if action in {"birth_status", "lifecycle_status", "private_state_inspect", "state_loss_disclosures"}:
                reply = _read_detail(client, action, arguments, lambda: self._closed)
            else:
                reply = client.request(action, **arguments)
        except PermissionError:
            reply = {"status": "rejected", "reason": "service_permission_denied", "result": None}
        except (FileNotFoundError, ConnectionRefusedError):
            reply = {"status": "rejected", "reason": "service_unavailable", "result": None}
        except Exception:
            reply = {"status": "unknown", "reason": "service_reply_unknown", "result": None}
        with self._lock:
            if not self._closed:
                self.results.put_nowait({"action": action, "arguments": redact_arguments(arguments), "reply": reply})

    def take_result(self):
        from tools.reef_desktop_bridge import _lane
        with self._lock:
            try:
                result = self.results.get_nowait()
            except queue.Empty:
                return None
            self._busy.discard(_lane(result["action"]))
            return result

    def close(self):
        with self._lock:
            self._closed = True
            self._busy.clear()
            while True:
                try:
                    self.results.get_nowait()
                except queue.Empty:
                    break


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
    if kind == "private" and item.get("read_only") is True:
        parties = item.get("participant_ids")
        if (type(parties) is not list or len(parties) != 2
                or any(type(p) is not str or not re.fullmatch("[0-9a-f]{32}", p) for p in parties)):
            raise ValueError("Invalid shared chat")
        result.update(member_id=None, read_only=True, participant_ids=parties,
                      name="Read only · " + " / ".join(p[:8] for p in parties))
    elif kind == "private" and type(item.get("member_id")) is str:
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
    if result["kind"] != "group" or type(item.get("members")) is not list:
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
                  invitations=[invitation_view(value) for value in item.get("invitations", [])])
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
                or "\x00" in item["body"] or item.get("next_part") is not None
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
                         "wakes": [wake_view(wake) for wake in item.get("wakes", [])]})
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
        self.read_only = False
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
            if connected and self.actions is not None:
                self.notice = ("Checking the original chat operation." if self.pending else
                               "Choose a conversation or open a private chat.")
        if not connected:
            # Keep uncertain operations for lookup by their original IDs only.
            self.messages, self.usage = [], {}
            self.conversations, self.invitations = [], []
            self.list_cursor = self.next_list_cursor = ""
            self.invitation_cursor = self.next_invitation_cursor = ""
            self.selected = self.selected_member = self.human_id = None
            self.selected_kind = "private"
            self.group = self.membership = None
            self.before = self.next_cursor = 0
            self.reset_draft = True

    def refresh(self):
        self.next_poll = 0.0
        self.want_list = True
        self.want_group = self.selected_kind == "group"
        self.next_invitation_poll = 0.0

    def select(self, conversation_id):
        if self.pending or self.closed or not self.connected:
            return False
        if type(conversation_id) is not str or re.fullmatch(r"[0-9a-f]{32}", conversation_id) is None:
            return False
        self.selected = conversation_id
        entry = next((item for item in self.conversations if item["conversation_id"] == conversation_id), {})
        self.selected_member = entry.get("member_id")
        self.read_only = entry.get("read_only", False)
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
        if self.read_only:
            self.notice = "The participants shared this conversation for reading only."
            return False
        if not self.connected or not self.selected or self.pending or self.actions is None or self.closed:
            return False
        try:
            valid = type(body) is str and bool(body.strip()) and "\x00" not in body and bool(body.encode("utf-8"))
        except UnicodeError:
            valid = False
        if not valid:
            self.notice = "Enter a nonempty UTF-8 message without NUL characters."
            return False
        options = {}
        if self.selected_kind == "group":
            if self.group is None or self.group["state"] != "open":
                self.notice = "Refresh your current group membership before sending."
                return False
            current = {item["member_id"] for item in self.group["members"]}
            if any(member not in current for member in mentions):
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
            if (action == "conversation_send" and type(result) is dict
                    and result.get("operation_id") == pending["operation_id"]
                    and result.get("publication_requested") is False):
                self.notice = ("Draft upload interrupted. This upload did not request publication. "
                               "Review the draft before sending again. " + label(reply.get("reason")))
                self.pending = None
            elif action == "conversation_lookup" and reply.get("reason") == "conversations_database_malformed":
                self.notice = "Chat unavailable. Keep the original operation ID for recovery."
                return
            elif reply.get("status") == "rejected":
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
                        outcomes = [wake_view(item) for item in result["wakes"]]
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
        # Resolve original receipts even while offline, but never restore stale views.
        if not self.connected:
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
                if self.read_only:
                    self.conversations = [item for item in self.conversations if item["conversation_id"] != self.selected]
                    self.selected = None
                    self.messages, self.usage = [], {}
                    self.want_list = True
                    self.notice = "Shared conversation access is unavailable."
                    return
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
            self.read_only = result.get("read_only") is True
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


_CAPACITY_REASONS = {
    "member_capacity": "member limit", "worker_supply": "authorized permits after reserve",
    "host_cpu_capacity": "CPU headroom", "host_memory_capacity": "available memory",
    "host_cpu_unknown": "CPU measurement unavailable", "host_memory_unknown": "memory measurement unavailable",
    "qemu_capacity_unknown": "VM settings unavailable", "resource_supply_unconfigured": "no authorized supply",
    "resource_ledger_capacity": "ledger storage", "host_exhaustion_admission_frozen": "host protection",
    "local_capacity_busy": "all workers occupied",
}


def resource_view(value):
    """Project resource evidence without retaining prompts or provider secrets."""
    if type(value) is not dict:
        return None
    prefix = value.get("operation_prefix", "")
    if type(prefix) is not str or prefix and not re.fullmatch(r"[0-9a-f]{12}", prefix):
        return None
    supply = value.get("supply")
    if type(supply) is dict:
        supply = {**{key: _number(supply.get(key)) for key in
                     ("worker_slots", "reserve_slots", "observed_at_ns")},
                  "source": label(supply.get("source"))}
    else:
        supply = None
    occupancy = value.get("occupancy") or {}
    capacity = value.get("capacity")
    if type(capacity) is dict and type(capacity.get("limiting_reasons")) is list:
        capacity = {"usable_slots": _number(capacity.get("usable_slots")),
                    "available_slots": _number(capacity.get("available_slots")),
                    "limits": [_CAPACITY_REASONS[key] for key in capacity["limiting_reasons"]
                               if type(key) is str and key in _CAPACITY_REASONS]}
    else:
        capacity = None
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
        observations.append({**{key: label(item.get(key)) for key in
            ("account_ref", "route_id", "source", "authorization", "availability", "included_only")},
            "admission_reason": (reason if type(reason := item.get("admission_reason")) is str
                                 and re.fullmatch(r"[a-z_]{1,80}", reason) else ""),
            "observed_at_ns": _number(item.get("observed_at_ns")),
            "expires_at_ns": _number(item.get("expires_at_ns")),
            "renewal_due": item.get("renewal_due") is True})
    decision = value.get("decision") or {}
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
        "operation_prefix": prefix,
        "occupancy": {key: _number(occupancy.get(key)) for key in ("workers", "account_owners", "unresolved")},
        "activities": activities, "observations": observations,
        "host_observation": host, "capacity": capacity,
        "snapshot_truncated": _gaps(value),
        "truncated": bool(value.get("snapshot_truncated") or value.get("activities_truncated")),
        "decision": {key: label(decision.get(key)) for key in ("state", "reason")}}


def new_activity_operation_id(snapshot):
    """Mint a new command ID without changing the displayed activity or any pending command."""
    prefix = snapshot["resources"].get("operation_prefix", "")
    return prefix + secrets.token_hex(10) if prefix else uuid4().hex


def elapsed_label(started_at_ns, now_ns=None):
    if _number(started_at_ns) is None:
        return "Elapsed duration unknown"
    seconds = max(0, int(((time.time_ns() if now_ns is None else now_ns) - started_at_ns) / 1_000_000_000))
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return (f"{hours}h " if hours else "") + f"{minutes}m {seconds}s elapsed"


def _restart_view(value):
    """Only public progress codes belong on the member card."""
    if type(value) is not dict or value.get("state") not in (
            "pending", "accepted", "blocked", "completed", "cancelled", "failed", "unknown",
            "held", "auth_required", "waiting_permission", "rejected", "abstained", "declined", "submitted"):
        return None
    reason = value.get("reason")
    return {"state": value["state"], "reason": reason if type(reason) is str
            and re.fullmatch(r"[a-z0-9_]{1,100}", reason) else ""}


def autonomy_view(value):
    """Keep scheduling observations separate from authority to stop a live turn."""
    value = value if type(value) is dict else {}
    state = value.get("state")
    reason = value.get("reason")
    operation = value.get("operation_id")
    view = {"state": state if type(state) is str and state in AUTONOMY_STATES else "unavailable",
            "reason": reason if type(reason) is str and re.fullmatch(r"[a-z][a-z0-9_]{0,127}", reason) else "",
            "operation_id": operation if type(operation) is str and re.fullmatch(r"[0-9a-f]{32}", operation) else None,
            **{key: value[key] if type(value.get(key)) is int and 0 <= value[key] <= 2**63 - 1 else None
               for key in ("next_at_ns", "updated_at_ns")}}
    if type(value.get("next_check_ns")) is int and 0 <= value["next_check_ns"] <= 2**63 - 1:
        view["next_check_ns"] = value["next_check_ns"]
    for key, allowed in (
        ("rest_reason", ("default_rest", "member_rest", "waiting_for_member_rule")),
        ("habitat_reason", ("habitat_not_started", "habitat_stopped", "habitat_runtime_unverified",
                            "habitat_unavailable")),
    ):
        if value.get(key) in allowed:
            view[key] = value[key]
    wake = _restart_view(value.get("startup_wake"))
    if wake:
        view["startup_wake"] = wake
    return view


ACCOUNT_SECTION_NOTICE = "Manage model connections and subscription accounts."
_AUTH_METHODS = {"oauth", "api_credentials", "none"}


def _auth_method(value):
    auth = value.get("auth_method") if type(value) is dict else None
    return auth if auth in _AUTH_METHODS else ""


def member_connection_view(value):
    """Public route fields only. Credentials and endpoints stay out of the desktop."""
    if type(value) is not dict or _auth_method(value) == "":
        return None
    return {"connection_id": label(value.get("connection_id"), fallback=""),
            "provider": label(value.get("provider"), fallback=""),
            "auth_method": _auth_method(value),
            "model": label(value.get("model"), fallback="")}


def connection_entry_view(value):
    """Public connection summary for Accounts and Core status without secrets or endpoints."""
    base = member_connection_view(value)
    if base is None:
        return None
    cred = value.get("credential") if type(value.get("credential")) is dict else {}
    source = cred.get("source") if cred.get("source") in {"saved", "environment", "oauth", "none"} else ""
    ready = bool(cred.get("ready")) if type(cred.get("ready")) is bool else False
    return {
        **base,
        "protocol": label(value.get("protocol"), fallback=""),
        "is_default_fallback": bool(value.get("is_default_fallback")),
        "credential": {
            "state": "ready" if ready else "auth_required",
            "source": source,
            "ready": ready,
        },
    }


def account_connection_copy(snapshot):
    """Provider-neutral connection summary covering API-key, local, and optional OAuth routes."""
    snapshot = snapshot if type(snapshot) is dict else {}
    lines = [ACCOUNT_SECTION_NOTICE]
    connections = [item for item in (snapshot.get("connections") or []) if type(item) is dict]
    if connections:
        summary_parts = []
        for item in connections:
            cid = item.get("connection_id") or "unknown"
            provider = item.get("provider") or "unknown"
            model_name = item.get("model") or "unknown"
            auth = item.get("auth_method") or "unknown"
            cred = item.get("credential") if type(item.get("credential")) is dict else {}
            readiness = "ready" if cred.get("ready") else "auth required"
            summary_parts.append(f"{cid} ({provider}, {model_name}, {auth}, {readiness})")
        lines.append("Configured connections: " + "; ".join(summary_parts) + ".")
    api_key_ids = []
    for item in connections:
        if item.get("auth_method") == "api_credentials" and item.get("connection_id"):
            api_key_ids.append(item["connection_id"])
    for member in snapshot.get("members") or []:
        if type(member) is not dict:
            continue
        connection = member.get("connection") if type(member.get("connection")) is dict else None
        if connection and connection.get("auth_method") == "api_credentials":
            api_key_ids.append(connection.get("connection_id") or "the member connection")
    safe_ids = [cid for cid in dict.fromkeys(api_key_ids)
                if type(cid) is str and re.fullmatch(r"[a-z][a-z0-9-]{0,63}", cid)]
    if api_key_ids:
        if len(safe_ids) == 1:
            command = "`python -B -m reef.core set-api-key --connection " + safe_ids[0] + "`"
        elif safe_ids:
            command = "`python -B -m reef.core set-api-key --connection <id>` for " + ", ".join(safe_ids)
        else:
            command = "`python -B -m reef.core set-api-key --connection <id>`"
        lines.append("API-key connections use core-saved keys via " + command + " or `reef.core login <service>`.")
    has_oauth = any(item.get("auth_method") == "oauth" for item in connections)
    if has_oauth or not connections:
        lines.append("OpenAI subscriptions use a private Codex CLI login for each registration.")
    return "\n".join(lines)


def connections_summary_label(snapshot):
    """Summarize registered connections without framing a global default model."""
    snapshot = snapshot if type(snapshot) is dict else {}
    connections = [item for item in (snapshot.get("connections") or []) if type(item) is dict]
    if not connections:
        return "Model connections: none configured"
    ready = sum(1 for item in connections if type(item.get("credential")) is dict and item["credential"].get("ready"))
    names = ", ".join(f"{item.get('connection_id')} ({item.get('provider')}/{item.get('model')})"
                      for item in connections[:6])
    line = f"Model connections: {len(connections)} configured ({ready} ready) — {names}"
    fallback = snapshot.get("default_connection")
    if type(fallback) is str and fallback:
        line += f"\nOptional fallback for new members: {fallback}"
    return line


def _timestamp(value):
    return value if type(value) is int and 0 <= value <= 2**63 - 1 else None


def _nonneg_int(value):
    return value if type(value) is int and value >= 0 else None


def _bytes_label(value):
    if type(value) is not int or value < 0:
        return "Unknown"
    if value >= 1024**3:
        return f"{value / 1024**3:.2f} GiB"
    if value >= 1024**2:
        return f"{value / 1024**2:.2f} MiB"
    if value >= 1024:
        return f"{value / 1024:.1f} KiB"
    return f"{value} B"


def _unwrap_known(value):
    if type(value) is not dict:
        return None
    if "status" in value:
        if value.get("status") != "known":
            return None
        result = value.get("result")
        return result if type(result) is dict else None
    return value


def _birth_reminder_view(value, *, mailbox_configured=False):
    raw = value if type(value) is dict else {}
    configured = bool(raw.get("mailbox_configured", mailbox_configured))
    return {
        "mailbox_configured": configured,
        "ready": bool(raw.get("ready")),
        "sent_at_ns": _timestamp(raw.get("sent_at_ns")),
        "timeout_due_at_ns": _timestamp(raw.get("timeout_due_at_ns")),
        "clock_stopped_at_ns": _timestamp(raw.get("clock_stopped_at_ns")),
        "clock_stop_channel": label(raw.get("clock_stop_channel"), fallback="", limit=40),
        "clock_active": bool(raw.get("clock_active")),
    }


def _birth_request_summary(item, *, mailbox_configured=False):
    """Allowlist strictly non-private birth request metadata; never retain note bodies."""
    if type(item) is not dict:
        return None
    request_id = item.get("request_id")
    if type(request_id) is not str or _HEX32.fullmatch(request_id) is None:
        return None
    state = item.get("state")
    if state not in BIRTH_STATES:
        state = "submitted"
    raw_name = item.get("display_name")
    display_name = label(raw_name, fallback="", limit=120) if isinstance(raw_name, str) and raw_name.strip() else ""
    member_id = item.get("member_id")
    member_id = member_id if type(member_id) is str and _HEX32.fullmatch(member_id) else None
    queue_order = item.get("queue_order")
    queue_order = queue_order if type(queue_order) is int and queue_order >= 0 else None
    reminder = _birth_reminder_view(item.get("reminder"), mailbox_configured=mailbox_configured)
    return {
        "request_id": request_id,
        "state": state,
        "display_name": display_name,
        "requester": label(item.get("requester"), fallback="", limit=120),
        "approver": label(item.get("approver"), fallback="", limit=120),
        "queue_order": queue_order,
        "submitted_at_ns": _timestamp(item.get("submitted_at_ns")),
        "queued_at_ns": _timestamp(item.get("queued_at_ns")),
        "ready_since_ns": _timestamp(item.get("ready_since_ns")),
        "approved_at_ns": _timestamp(item.get("approved_at_ns")),
        "committed_at_ns": _timestamp(item.get("committed_at_ns")),
        "member_id": member_id,
        "creator_rights_ended": bool(item.get("creator_rights_ended")),
        "terminal_at_ns": _timestamp(item.get("terminal_at_ns")),
        "terminal_reason": label(item.get("terminal_reason"), fallback="", limit=100),
        "initial_note_present": bool(item.get("initial_note_present")),
        "initial_note_sha256": label(item.get("initial_note_sha256"), fallback="", limit=64),
        "initial_note_discarded": bool(item.get("initial_note_discarded")),
        "reviewer_note_present": bool(item.get("reviewer_note_present")),
        "reviewer_note_sha256": label(item.get("reviewer_note_sha256"), fallback="", limit=64),
        "reviewer_note_discarded": bool(item.get("reviewer_note_discarded")),
        "reviewer_note_deleted_at_ns": _timestamp(item.get("reviewer_note_deleted_at_ns")),
        "reminder": reminder,
        "fallback_used": bool(item.get("fallback_used")),
    }


def _birth_event_summary(item):
    """Allowlist strictly non-private append-only birth stage log entries."""
    if type(item) is not dict:
        return None
    stage = label(item.get("stage"), fallback="unknown", limit=80)
    actor_role = label(item.get("actor_role"), fallback="", limit=40)
    ts = _timestamp(item.get("timestamp_ns"))
    fallback_used = bool(item.get("fallback_used"))
    reason = label(item.get("reason") or item.get("fallback_reason") or item.get("terminal_reason"),
                   fallback="", limit=100)
    outcome = label(item.get("commit_outcome") or item.get("recheck_outcome"), fallback="", limit=60)
    channel = label(item.get("channel"), fallback="", limit=40)
    parts = [stage]
    if actor_role:
        parts.append(f"by {actor_role}")
    if outcome:
        parts.append(f"[{outcome}]")
    if fallback_used:
        parts.append("(fallback)")
    if channel:
        parts.append(f"via {channel}")
    if reason:
        parts.append(reason.replace("_", " "))
    if ts is not None:
        parts.append("@ " + chat_time_label(ts))
    return {
        "sequence": _nonneg_int(item.get("sequence")),
        "stage": stage,
        "timestamp_ns": ts,
        "actor_role": actor_role,
        "fallback_used": fallback_used,
        "reason": reason,
        "outcome": outcome,
        "channel": channel,
        "summary": " ".join(parts),
    }


def _births_snapshot_view(value):
    raw = value if type(value) is dict else {}
    mailbox_configured = bool(raw.get("mailbox_configured"))
    queue_ids = [item for item in raw.get("queue", [])
                 if type(item) is str and _HEX32.fullmatch(item)]
    requests = []
    for item in raw.get("requests", []):
        projected = _birth_request_summary(item, mailbox_configured=mailbox_configured)
        if projected is not None:
            requests.append(projected)
    raw_counts = raw.get("counts") if type(raw.get("counts")) is dict else {}
    counts = {
        "total": _nonneg_int(raw_counts.get("total")) if "total" in raw_counts else len(requests),
        "submitted": _nonneg_int(raw_counts.get("submitted")) if "submitted" in raw_counts else sum(
            item["state"] == "submitted" for item in requests),
        "queued": _nonneg_int(raw_counts.get("queued")) if "queued" in raw_counts else sum(
            item["state"] == "queued" for item in requests),
        "in_progress": _nonneg_int(raw_counts.get("in_progress")) if "in_progress" in raw_counts else sum(
            item["state"] in {"submitted", "queued"} for item in requests),
        "ready_for_reminder": (_nonneg_int(raw_counts.get("ready_for_reminder"))
                               if "ready_for_reminder" in raw_counts
                               else sum(item["reminder"]["ready"] for item in requests)),
        "clock_active": (_nonneg_int(raw_counts.get("clock_active"))
                         if "clock_active" in raw_counts
                         else sum(item["reminder"]["clock_active"] for item in requests)),
        "committed": _nonneg_int(raw_counts.get("committed")) if "committed" in raw_counts else sum(
            item["state"] == "committed" for item in requests),
        "withdrawn": _nonneg_int(raw_counts.get("withdrawn")) if "withdrawn" in raw_counts else sum(
            item["state"] == "withdrawn" for item in requests),
        "rejected": _nonneg_int(raw_counts.get("rejected")) if "rejected" in raw_counts else sum(
            item["state"] == "rejected" for item in requests),
    }
    return {
        "mailbox_configured": mailbox_configured,
        "reminder_timer_active": bool(raw.get("reminder_timer_active", counts["clock_active"] > 0)),
        "queue": queue_ids,
        "counts": counts,
        "requests": requests,
    }


def _retained_storage_view(value):
    raw = value if type(value) is dict else {}
    return {
        "capacity_bytes": _nonneg_int(raw.get("capacity_bytes")),
        "alert_remaining_bytes": _nonneg_int(raw.get("alert_remaining_bytes")) or 0,
        "occupied_bytes": _nonneg_int(raw.get("occupied_bytes")) or 0,
        "pressure": bool(raw.get("pressure")),
        "alert": bool(raw.get("alert")),
        "obligation_count": _nonneg_int(raw.get("obligation_count")) or 0,
        "admission_frozen": bool(raw.get("admission_frozen")),
        "admission_freeze_reason": label(raw.get("admission_freeze_reason"), fallback="", limit=100),
    }


def _stage_a_id(value):
    return value if type(value) is str and _HEX32.fullmatch(value) else None


def _member_lifecycle_summary(value):
    raw = value if type(value) is dict else {}
    stage = raw.get("termination_stage")
    if stage not in {"stage_a", "withdrawn", "sealed"}:
        stage = None
    deletions = []
    for item in raw.get("deletions") or []:
        if type(item) is dict and type(item.get("scope")) is str:
            deletions.append({
                "scope": label(item.get("scope"), fallback="", limit=64),
                "state": label(item.get("state"), fallback="unknown", limit=40),
            })
    raw_loss = raw.get("state_loss") if type(raw.get("state_loss")) is dict else {}
    cont_state = raw_loss.get("continuation_state")
    if cont_state not in {"birth_initial", "post_total_state_loss"}:
        cont_state = "post_total_state_loss" if raw_loss.get("continued_after_total_state_loss") else "birth_initial"
    return {
        "admissions_closed": bool(raw.get("admissions_closed")),
        "active_control_count": _nonneg_int(raw.get("active_control_count")) or 0,
        "termination_stage": stage,
        "stage_a_id": _stage_a_id(raw.get("stage_a_id")),
        "termination_clock_active": bool(raw.get("termination_clock_active")),
        "b55_suspended": bool(raw.get("b55_suspended")),
        "deletions": deletions,
        "state_loss": {
            "disclosure_count": _nonneg_int(raw_loss.get("disclosure_count")) or 0,
            "continued_after_total_state_loss": bool(raw_loss.get("continued_after_total_state_loss")),
            "continuation_state": cont_state,
            "latest_detected_at_ns": _timestamp(raw_loss.get("latest_detected_at_ns")),
        },
    }


def _lifecycle_snapshot_view(value, *, fallback_mailbox_configured=False, fallback_retained=None):
    raw = value if type(value) is dict else {}
    term = raw.get("terminations") if type(raw.get("terminations")) is dict else {}
    stage_a_ids = [item for item in term.get("stage_a_member_ids", []) if type(item) is str]
    sealed_ids = [item for item in term.get("sealed_member_ids", []) if type(item) is str]
    b55_ids = [item for item in term.get("b55_suspended_member_ids", []) if type(item) is str]
    term_counts = term.get("counts") if type(term.get("counts")) is dict else {}
    controls = []
    for item in raw.get("active_controls") or []:
        if type(item) is not dict or type(item.get("member_id")) is not str:
            continue
        controls.append({
            "member_id": label(item.get("member_id"), fallback="", limit=64),
            "operation_id": label(item.get("operation_id"), fallback="", limit=64),
            "action": label(item.get("action"), fallback="control", limit=40),
            "actor_kind": label(item.get("actor_kind"), fallback="", limit=40),
            "scope": label(item.get("scope"), fallback="", limit=64),
            "effective_scope": label(item.get("effective_scope"), fallback="", limit=80),
            "expires_at_ns": _timestamp(item.get("expires_at_ns")),
            "situation": label(item.get("situation"), fallback="", limit=80),
        })
    retained_raw = raw.get("retained_storage") if type(raw.get("retained_storage")) is dict else fallback_retained
    retained = _retained_storage_view(retained_raw)
    rem = raw.get("reminders") if type(raw.get("reminders")) is dict else {}
    mailbox = bool(rem.get("mailbox_configured", fallback_mailbox_configured))
    rem_state = "configured" if mailbox else "paused_unconfigured"
    if rem.get("state") in {"configured", "paused_unconfigured"}:
        rem_state = rem["state"]
    sl = raw.get("state_loss") if type(raw.get("state_loss")) is dict else {}
    affected_ids = [item for item in sl.get("affected_member_ids", []) if type(item) is str]
    return {
        "terminations": {
            "stage_a_member_ids": stage_a_ids,
            "sealed_member_ids": sealed_ids,
            "b55_suspended_member_ids": b55_ids,
            "counts": {
                "stage_a": (_nonneg_int(term_counts.get("stage_a"))
                            if "stage_a" in term_counts else len(stage_a_ids)),
                "sealed": (_nonneg_int(term_counts.get("sealed"))
                           if "sealed" in term_counts else len(sealed_ids)),
                "b55_suspended": (_nonneg_int(term_counts.get("b55_suspended"))
                                  if "b55_suspended" in term_counts else len(b55_ids)),
            },
        },
        "active_controls": controls,
        "retained_storage": retained,
        "reminders": {
            "mailbox_configured": mailbox,
            "state": rem_state,
            "timeout_clock_started": bool(rem.get("timeout_clock_started")),
            "birth_clock_active_count": _nonneg_int(rem.get("birth_clock_active_count")) or 0,
            "termination_clock_active_count": _nonneg_int(rem.get("termination_clock_active_count")) or 0,
        },
        "state_loss": {
            "affected_member_count": (_nonneg_int(sl.get("affected_member_count"))
                                      if "affected_member_count" in sl else len(affected_ids)),
            "total_disclosure_count": _nonneg_int(sl.get("total_disclosure_count")) or 0,
            "affected_member_ids": affected_ids,
        },
    }


def host_pressure_label(value):
    if type(value) is not dict or value.get("state") not in (
            "normal", "frozen", "stopping", "awaiting_release", "restored", "unavailable"):
        return "Host pressure data unavailable"
    parts = ["Host pressure: " + value["state"].replace("_", " ")]
    reason = value.get("reason")
    if type(reason) is str and _REASON_RE.fullmatch(reason):
        parts.append(reason.replace("_", " "))
    pending = _nonneg_int(value.get("pending_stops"))
    if pending is not None:
        parts.append(f"Pending stops: {pending}")
    return "  ·  ".join(parts)


_STATUS_SECTIONS = frozenset({
    "members", "accounts", "account_bindings", "operations", "login_attempts", "births", "active_controls",
    "connections", "obligations", "activities", "observations", "birth_queue", "stage_a_member_ids",
    "sealed_member_ids", "b55_suspended_member_ids", "affected_member_ids", "recovery", "resources", "lifecycle",
})


def _gaps(result):
    return {key: {field: number for field, number in info.items()
                 if field in {"available", "available_in_window", "returned"} and _nonneg_int(number) is not None}
            for key, info in result.get("snapshot_truncated", {}).items()
            if key in _STATUS_SECTIONS and type(info) is dict}


def _window_view(result, members):
    gaps = _gaps(result)
    totals = {key: count for key, count in result.get("totals", {}).items()
              if key in _STATUS_SECTIONS and _nonneg_int(count) is not None}
    available = totals.setdefault("members", gaps.get("members", {}).get("available", len(members)))
    returned = len(result.get("operations", []))
    totals.setdefault("operations", gaps.get("operations", {}).get("available", returned))
    registered = _nonneg_int(result.get("registered_members"))
    if registered is None and "members" not in gaps and "members" not in result.get("snapshot_unavailable", ()):
        registered = sum(row["identity_state"] == "registered" for row in members)
    page = result.get("member_page") or {}
    version = page.get("version", result.get("member_version"))
    if type(version) is not str or not re.fullmatch(r"[0-9a-f]{64}", version):
        version = ""
    offset = _nonneg_int(page.get("offset")) or 0
    end = offset + len(members)
    focused = bool(result.get("member_selected"))
    following = f"{version}:{end}" if version and end < available and not focused else ""
    if page and (offset or len(members) < available):
        gaps["members"] = {"available": available, "returned": len(members)}
    operation_count = None if "operations" in result.get("snapshot_unavailable", ()) else totals["operations"]
    return {"totals": totals, "registered_members": registered, "operation_count": operation_count,
            "operation_window": returned, "snapshot_truncated": gaps,
            "snapshot_unavailable": [key for key in result.get("snapshot_unavailable", [])
                                     if type(key) is str and key in _STATUS_SECTIONS],
            "member_page": {"offset": offset, "next_cursor": following,
                            "previous_cursor": f"{version}:{max(0, offset - 32)}" if offset and version else "",
                            "failed": result.get("member_page_failed") is True, "focused": focused,
                            "supported": bool(version)}}


_MEMBER_GUIDANCE = {
    "expiring": "Ask the creator to review the term before expiry. This registry has no automatic or "
                "in-place renewal. For permanent exit, confirm the Habitat is stopped and use member_remove.",
    "expired": "The activity term has ended. Only the creator may request permanent exit with member_remove "
               "after confirming the member ID and verifying the Habitat is stopped.",
    "preparing": "Registration is incomplete. Check the original operation ID before retrying.",
    "removed": "Removal is permanent. Review the original exit receipt. This identity cannot be restored.",
    "sealed": "Termination is permanent. Review the verification record and retained storage.",
    "unavailable": "Member status could not be verified. Refresh lifecycle and check Core diagnostics.",
}


def _availability(member, now):
    identity = member.get("identity_state", "registered")
    if identity in ("removed", "preparing"):
        return identity
    if identity != "registered":
        return "unavailable"
    if (member.get("lifecycle") or {}).get("termination_stage") == "sealed":
        return "sealed"
    deadline = member.get("retention_until_ns")
    if deadline is not None:
        if _timestamp(deadline) is None:
            return "unavailable"
        if now >= deadline:
            return "expired"
    state = member.get("availability", "available")
    return state if type(state) is str and (state == "available" or state in _MEMBER_GUIDANCE) else "unavailable"


def _can_use_member(member):
    if not member or member.get("identity_state") != "registered":
        return False
    lifecycle = member.get("lifecycle") or {}
    return (_availability(member, time.time_ns()) in {"available", "expiring"}
            and "lifecycle" not in member.get("unavailable", ())
            and not lifecycle.get("admissions_closed") and not lifecycle.get("b55_suspended")
            and lifecycle.get("termination_stage") not in {"stage_a", "sealed"})


def _chat_problem(snapshot):
    if snapshot.get("conversations_available", True):
        return ""
    fault = snapshot.get("conversations_store") or {}
    if fault.get("reason") == "conversations_database_malformed" and fault.get("preserved") is True:
        return ("Chat unavailable. Core preserved the damaged database and its recovery files. "
                "Stop Core, keep the files together and have an operator verify recovery before restarting.")
    return "Chat unavailable. Check Core diagnostics. Other controls remain connected."


def _renewal_hint(routes, provider):
    if type(routes) is not list:
        return ""
    matches = [row for row in routes if type(row) is dict and row.get("provider") == provider]
    if len(matches) != 1 or type(matches[0].get("version")) is not int or matches[0]["version"] != 1:
        return ""
    owner, method = matches[0].get("renewal_owner"), matches[0].get("method")
    if provider == "OpenAI" and owner == "core_service" and method == "codex_cli":
        return "Core refreshes access through the linked Codex CLI."
    if provider in ("GitHub-Copilot", "Grok", "Kimi-Code") and owner == "host_operator":
        if method == "private_feed":
            return "The host operator publishes fresh evidence to the private feed."
        if method == "offline_import":
            return "The host operator must import fresh evidence offline or configure a private feed."
    return ""


def snapshot_view(response):
    """Keep only the public fields this desktop renders, never credential or note data."""
    if not isinstance(response, dict) or response.get("status") != "known":
        raise ValueError("snapshot_unavailable")
    result = response.get("result")
    if (not isinstance(result, dict) or not isinstance(result.get("service"), dict)
            or not isinstance(result.get("members"), list)
            or not isinstance(result.get("operations", []), list)):
        raise ValueError("snapshot_invalid")
    members = []
    now = time.time_ns()
    for member in result["members"]:
        if not isinstance(member, dict) or not isinstance(member.get("member_id"), str):
            raise ValueError("snapshot_invalid")
        viewed = {**{field: label(member.get(field)) for field in (
            "member_id", "display_name", "identity_state", "brain_state", "habitat_state")},
            "autonomy": autonomy_view(member.get("autonomy")),
            "lifecycle": _member_lifecycle_summary(member.get("lifecycle"))}
        viewed["availability"] = _availability({**member, "lifecycle": viewed["lifecycle"]}, now)
        viewed["retention_until_ns"] = _timestamp(member.get("retention_until_ns"))
        if member.get("unavailable"):
            viewed["unavailable"] = [key for key in member["unavailable"] if type(key) is str
                                     and key in _STATUS_SECTIONS | {"brain", "habitat", "autonomy", "activity_recovery"}]
        connection = member_connection_view(member.get("connection"))
        recovery = _restart_view(member.get("restart_recovery"))
        if recovery:
            viewed["restart_recovery"] = recovery
        if connection is not None:
            viewed["connection"] = connection
        reason = member.get("model_hold_reason")
        if type(reason) is str and re.fullmatch(r"[a-z0-9_]{1,100}", reason):
            viewed["model_hold_reason"] = reason
        members.append(viewed)
    accounts, bindings, attempts = [], [], []
    for item in result.get("accounts", []):
        if type(item) is not dict or re.fullmatch(r"[0-9a-f]{32}", item.get("account_id", "")) is None:
            raise ValueError("snapshot_invalid")
        sample = item.get("subscription")
        check = ({"eligible": sample.get("eligible") is True, "reason": label(sample.get("reason"), fallback="")}
                 if isinstance(sample, dict) else {})
        accounts.append({"account_id": item["account_id"], "alias": label(item.get("alias")),
                         "provider": label(item.get("provider", "OpenAI")), "subscription": check,
                         "renewal": _renewal_hint(result["service"].get("subscription_routes"), item.get("provider")),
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
    births = _births_snapshot_view(result.get("births"))
    raw_resources = result.get("resources") if type(result.get("resources")) is dict else {}
    lifecycle = _lifecycle_snapshot_view(
        result.get("lifecycle"),
        fallback_mailbox_configured=births["mailbox_configured"],
        fallback_retained=raw_resources.get("retained_storage"),
    )
    connections = []
    for item in result.get("connections") or []:
        projected = connection_entry_view(item)
        if projected is not None:
            connections.append(projected)
    default_conn = result.get("default_connection")
    fault = result.get("conversations_store")
    malformed = type(fault) is dict and fault.get("reason") == "conversations_database_malformed"
    if type(default_conn) is not str or not re.fullmatch(r"[a-z][a-z0-9-]{0,63}", default_conn):
        default_conn = None
    return {
        "service": {"state": label(service.get("state")),
                    "instance_id": label(service.get("instance_id")),
                    **{key: {flag: service[key].get(flag) is True for flag in ("alert", "admission_closed")}
                       for key in ("chat_storage", "control_storage") if type(service.get(key)) is dict},
                    "pid": str(service["pid"]) if type(service.get("pid")) is int else "Unknown"},
        "members": members,
        "expiring_members": _nonneg_int(result.get("expiring_members")),
        "conversations_available": result.get("conversations_available", True) is True and not malformed,
        "conversations_store": ({"reason": "conversations_database_malformed",
                                 "preserved": fault.get("preserved") is True} if malformed else None),
        "accounts": accounts, "account_bindings": bindings, "login_attempts": attempts,
        "connections": connections,
        "default_connection": default_conn,
        "resources": resource_view(result.get("resources")),
        "host_pressure": host_pressure_label(result.get("host_pressure")),
        "births": births,
        "lifecycle": lifecycle,
        "recovery": recovery_view(result.get("recovery")),
        **_window_view(result, members),
    }


def recovery_view(value):
    """Separate local export, external coverage and recovery readiness.

    A verified repository copy is still not an operational encrypted backup.
    """
    value = value if isinstance(value, dict) else {}
    state = value.get("local_export", value.get("state"))
    if state not in {"not_configured", "local_staging_only"}:
        state = "unknown"
    # Older local-only replies may only contain state=not_configured.
    external = value.get("external_coverage", "not_attached" if state == "not_configured" else "unknown")
    if type(external) is not str or external not in {"not_attached", "none", "incomplete", "verified", "damaged",
                        "expired", "unavailable", "multiple_scopes"}:
        external = "unknown"
    stamp = _timestamp(value.get("last_local_capture_ns"))
    attempt = _timestamp(value.get("last_attempt_ns"))
    verified = _timestamp(value.get("last_external_capture_ns")) if external == "verified" else None
    stale = verified is not None and value.get("checkpoint_age_alert") is True
    timed_out = value.get("last_attempt_reason") == "capture_busy_timeout"
    used = _nonneg_int(value.get("receipt_storage_bytes"))
    repository = _nonneg_int(value.get("repository_storage_bytes"))
    peak = _nonneg_int(value.get("next_publication_peak_bytes"))
    pressure = value.get("storage_alert") is True
    receipt_alert = value.get("receipt_storage_alert") is True
    estimate = ("Minimum publication space" if value.get("publication_estimate_basis") == "minimum_only"
                else "Next publication peak")
    count = value.get("unconfirmed_exports")
    count = count if type(count) is int and count > 0 else 0
    blocked = value.get("export_blocked")
    messages = {"recovery_receipt_capacity": "Check recovery receipt capacity.",
                "recovery_staging_capacity": "Check recovery staging capacity.",
                "recovery_receipt_unavailable": "Recovery receipts are unavailable. Check the original operation."}
    if type(blocked) is not str or blocked not in messages:
        blocked = None
    return {"state": state if state in {"not_configured", "local_staging_only"} else "unknown",
            "local_export": state,
            "external_coverage": external,
            "recovery_readiness": "not_established",
            "last_local_capture_ns": stamp if type(stamp) is int and stamp > 0 else None,
            "last_attempt_ns": attempt, "last_external_capture_ns": verified,
            "receipt_storage_bytes": used, "checkpoint_age_alert": stale,
            "storage_alert": pressure, "receipt_storage_alert": receipt_alert,
            "repository_storage_bytes": repository, "next_publication_peak_bytes": peak,
            "unconfirmed_exports": count, "export_blocked": blocked,
            "backup_operational": False,
            "summary": "\n".join((
                f"Local export: {state}",
                f"Last attempt: {chat_time_label(attempt)}",
                f"Local capture: {chat_time_label(stamp)}",
                f"Receipt storage: {_bytes_label(used)}",
                *((messages[blocked],) if blocked else ()),
                *(("The last capture timed out waiting for a busy store.",) if timed_out else ()),
                *(("Recovery receipt space is low or unavailable.",) if receipt_alert else ()),
                *((f"{count} local exports unconfirmed. Check the original receipts.",) if count else ()),
                *(("Off-host backup is optional. No repository attached.",) if external == "not_attached"
                  else (f"External coverage: {external}",)),
                *((f"Repository storage: {_bytes_label(repository)}",) if repository is not None else ()),
                *((f"{estimate}: {_bytes_label(peak)}",) if peak is not None else ()),
                *(("Check repository and verification space before publication.",) if pressure else ()),
                *((f"Verified external capture: {chat_time_label(verified)}",) if verified is not None else ()),
                *(("The verified checkpoint is older than one hour.",) if stale else ()),
                "Recovery readiness: not established",
                *(("Guest disks are outside local exports. Host loss can also destroy local copies.",)
                  if external == "not_attached" else (
                      "External encrypted backup: not operational. Guest disks: uncovered.",
                      "A verified repository copy alone cannot establish restore readiness."))))}


def login_view(item):
    if (type(item) is not dict or re.fullmatch(r"[0-9a-f]{32}", item.get("operation_id", "")) is None
            or re.fullmatch(r"[0-9a-f]{32}", item.get("account_id", "")) is None
            or item.get("state") not in LOGIN_STATES):
        raise ValueError("Invalid login observation")
    result = {key: item[key] for key in ("operation_id", "account_id", "state")}
    result["reason"] = label(item.get("reason"), fallback="")
    result["updated_at_ns"] = item.get("updated_at_ns") if type(item.get("updated_at_ns")) is int else 0
    return result


def birth_queue_view(snapshot, birth_status=None):
    """Project the non-private birth queue and append-only stage log summaries.

    Never retains initial_note or reviewer_note plaintext.
    """
    snap = _unwrap_known(snapshot) or {}
    snap_births = _births_snapshot_view(snap.get("births"))
    status_data = _unwrap_known(birth_status) or {}
    mailbox_configured = bool(status_data.get("mailbox_configured", snap_births["mailbox_configured"]))

    by_id = {item["request_id"]: dict(item) for item in snap_births["requests"]}
    queue_ids = list(snap_births["queue"])
    events_by_id = {}

    if isinstance(status_data.get("queue"), list):
        queue_ids = [item for item in status_data["queue"] if type(item) is str and _HEX32.fullmatch(item)]
    if isinstance(status_data.get("requests"), list):
        for raw_item in status_data["requests"]:
            projected = _birth_request_summary(raw_item, mailbox_configured=mailbox_configured)
            if projected is not None:
                by_id[projected["request_id"]] = projected
    if isinstance(status_data.get("requests_by_id"), dict):
        for raw_item in status_data["requests_by_id"].values():
            projected = _birth_request_summary(raw_item, mailbox_configured=mailbox_configured)
            if projected is not None:
                by_id[projected["request_id"]] = projected
    if isinstance(status_data.get("request"), dict):
        projected = _birth_request_summary(status_data["request"], mailbox_configured=mailbox_configured)
        if projected is not None:
            by_id[projected["request_id"]] = projected
            if isinstance(status_data.get("events"), list):
                events_by_id[projected["request_id"]] = [
                    ev for ev in (_birth_event_summary(entry) for entry in status_data["events"])
                    if ev is not None
                ]
    if isinstance(status_data.get("events_by_request"), dict):
        for req_id, raw_events in status_data["events_by_request"].items():
            if type(req_id) is str and _HEX32.fullmatch(req_id) and isinstance(raw_events, list):
                events_by_id[req_id] = [
                    ev for ev in (_birth_event_summary(entry) for entry in raw_events)
                    if ev is not None
                ]

    queue_index = {req_id: idx + 1 for idx, req_id in enumerate(queue_ids)}
    state_labels = {
        "submitted": "Submitted",
        "queued": "Queued",
        "committed": "Committed",
        "withdrawn": "Withdrawn",
        "rejected": "Rejected",
    }

    items = []
    for req_id, item in by_id.items():
        events = list(events_by_id.get(req_id, []))
        reminder = _birth_reminder_view(item.get("reminder"), mailbox_configured=mailbox_configured)
        state = item["state"]
        if reminder["clock_active"]:
            reminder_state = "clock_active"
            due = chat_time_label(reminder["timeout_due_at_ns"]) if reminder["timeout_due_at_ns"] else "7d"
            reminder_label = f"7-day clock active (due {due})"
        elif reminder["clock_stopped_at_ns"] is not None:
            reminder_state = "clock_stopped"
            channel = reminder["clock_stop_channel"] or "in_reef"
            reminder_label = f"Clock stopped via {channel} (fresh 24h cycle; not committed)"
        elif reminder["ready"] and not reminder["mailbox_configured"]:
            reminder_state = "ready_paused_mailbox"
            reminder_label = "Reminder ready (mailbox paused under B54; no 7-day clock)"
        elif reminder["ready"]:
            reminder_state = "ready"
            reminder_label = "Reminder ready (24h elapsed)"
        elif state == "queued":
            reminder_state = "waiting"
            reminder_label = ("Waiting in queue" if reminder["mailbox_configured"]
                              else "Waiting (mailbox unconfigured - B54 paused)")
        else:
            reminder_state = "inactive"
            reminder_label = ""
        fallback_used = bool(item.get("fallback_used")) or any(ev["fallback_used"] for ev in events)
        stage_log_summary = ("\n".join(ev["summary"] for ev in events) if events
                             else f"Current state: {state_labels.get(state, state)} (select Refresh details for full stage log)")
        reviewer_readable = bool(item["reviewer_note_present"] and not item["reviewer_note_discarded"])
        items.append({
            **item,
            "state_label": state_labels.get(state, state),
            "queue_position": queue_index.get(req_id) if state == "queued" else None,
            "reviewer_note_readable": reviewer_readable,
            "reminder": reminder,
            "reminder_state": reminder_state,
            "reminder_label": reminder_label,
            "fallback_used": fallback_used,
            "stage_events": events,
            "stage_log_summary": stage_log_summary,
        })

    def _sort_key(entry):
        state = entry["state"]
        if state == "queued":
            return (0, entry["queue_position"] if entry["queue_position"] is not None else 10**9,
                    entry["submitted_at_ns"] or 0, entry["request_id"])
        if state == "submitted":
            return (1, entry["submitted_at_ns"] or 0, 0, entry["request_id"])
        return (2, -(entry["terminal_at_ns"] or entry["committed_at_ns"] or entry["submitted_at_ns"] or 0),
                0, entry["request_id"])

    items.sort(key=_sort_key)
    counts = {
        "total": len(items),
        "submitted": sum(item["state"] == "submitted" for item in items),
        "queued": sum(item["state"] == "queued" for item in items),
        "in_progress": sum(item["state"] in {"submitted", "queued"} for item in items),
        "ready_for_reminder": sum(item["reminder"]["ready"] for item in items),
        "clock_active": sum(item["reminder"]["clock_active"] for item in items),
        "committed": sum(item["state"] == "committed" for item in items),
        "withdrawn": sum(item["state"] == "withdrawn" for item in items),
        "rejected": sum(item["state"] == "rejected" for item in items),
    }
    truncated = "births" in (snap.get("snapshot_truncated") or {})
    return {
        "mailbox_configured": mailbox_configured,
        "reminder_timer_active": counts["clock_active"] > 0,
        "queue": queue_ids,
        "counts": counts,
        "truncated": truncated,
        "requests": items,
    }


def _project_what_lost(items):
    projected = []
    for item in items or []:
        if type(item) is not dict:
            continue
        projected.append({
            "store": label(item.get("store"), fallback="private_state", limit=80),
            "condition": label(item.get("condition"), fallback="unavailable", limit=60),
            "reason": label(item.get("reason"), fallback="", limit=100),
            "private_content_reconstructed": False,
        })
    return projected


def _project_disclosure(item):
    if type(item) is not dict:
        return None
    what_lost = _project_what_lost(item.get("what_lost"))
    detected_ns = _timestamp(item.get("detected_at_ns"))
    detected_at = chat_time_label(detected_ns) if detected_ns is not None else "time unavailable"
    cf_raw = item.get("continued_from") if type(item.get("continued_from")) is dict else {}
    reinit_stores = [label(entry, fallback="", limit=80)
                     for entry in (cf_raw.get("reinitialized_stores") or [])
                     if isinstance(entry, str) and entry]
    continued_from = {
        "state": label(cf_raw.get("state"), fallback="post_total_state_loss_baseline", limit=80),
        "baseline_kind": label(cf_raw.get("baseline_kind"), fallback="verified_empty_continuation_baseline", limit=80),
        "preserved_identity": bool(cf_raw.get("preserved_identity", True)),
        "is_fresh_birth": False,
        "reconstructed_private_state": False,
        "reinitialized_stores": reinit_stores,
    }
    lost_parts = []
    for entry in what_lost:
        detail = f"{entry['store']} ({entry['condition']}" + (
            f": {entry['reason'].replace('_', ' ')}" if entry["reason"] else "") + ")"
        lost_parts.append(detail)
    what_lost_label = "; ".join(lost_parts) if lost_parts else "private runtime/memory state"
    continued_from_label = (
        f"{continued_from['baseline_kind'].replace('_', ' ')} "
        f"(same identity preserved, not fresh birth, no reconstructed private state)"
    )
    return {
        "event_id": label(item.get("event_id"), fallback="", limit=64),
        "what_lost": what_lost,
        "what_lost_label": what_lost_label,
        "detected_at_ns": detected_ns,
        "detected_at": detected_at,
        "continued_from": continued_from,
        "continued_from_label": continued_from_label,
        "identity_preserved": True,
        "termination_triggered": False,
        "new_birth_created": False,
        "private_content": False,
    }


def member_lifecycle_view(member, lifecycle_status=None, disclosures=None, *, now_ns=None, inspection=None):
    """Project one member's control badge, termination record, deletions, and B46 disclosures."""
    member_dict = member if type(member) is dict else {}
    snap_lc = _member_lifecycle_summary(member_dict.get("lifecycle"))
    status_data = _unwrap_known(lifecycle_status) or {}
    insp_data = _unwrap_known(inspection) or {}

    member_id = label(member_dict.get("member_id") or insp_data.get("member_id"), fallback="", limit=64)
    display_name = label(member_dict.get("display_name"), fallback=member_id or "Member", limit=120)
    identity_state = label(member_dict.get("identity_state") or insp_data.get("identity_state"),
                           fallback="registered", limit=40)

    now = time.time_ns() if now_ns is None else now_ns
    availability = _availability(member_dict, now)
    deadline = _timestamp(member_dict.get("retention_until_ns"))
    advice = _MEMBER_GUIDANCE.get(availability, "")
    if deadline is not None:
        advice = f"Activity deadline {chat_time_label(deadline)}. " + advice
    active_controls = []
    if isinstance(status_data.get("controls"), list):
        for ctrl in status_data["controls"]:
            if type(ctrl) is not dict:
                continue
            expires = _timestamp(ctrl.get("expires_at_ns"))
            if not ctrl.get("effective") or expires is None or expires <= now:
                continue
            active_controls.append({
                "operation_id": label(ctrl.get("operation_id"), fallback="", limit=64),
                "action": label(ctrl.get("action"), fallback="control", limit=40),
                "actor_kind": label(ctrl.get("actor_kind"), fallback="", limit=40),
                "reason": label(ctrl.get("reason"), fallback="", limit=160),
                "scope": label(ctrl.get("scope"), fallback="", limit=64),
                "effective_scope": label(ctrl.get("effective_scope"), fallback="", limit=80),
                "expires_at_ns": expires,
                "expires_at_label": chat_time_label(expires),
                "situation": label(ctrl.get("situation"), fallback="", limit=80),
                "model_consulted": bool(ctrl.get("model_consulted")),
            })
    active_control_count = (len(active_controls) if isinstance(status_data.get("controls"), list)
                            else snap_lc["active_control_count"])

    term_raw = status_data.get("termination") if type(status_data.get("termination")) is dict else None
    if "termination" in status_data:
        term_stage = (term_raw or {}).get("stage")
        if term_stage not in {"stage_a", "withdrawn", "sealed"}:
            term_stage = "none"
        stage_a_id = _stage_a_id((term_raw or {}).get("stage_a_id"))
    else:
        term_stage = snap_lc["termination_stage"] or "none"
        stage_a_id = snap_lc["stage_a_id"]
    raw_susp = status_data.get("suspension") if type(status_data.get("suspension")) is dict else None
    b55_active = raw_susp is not None or snap_lc["b55_suspended"]
    suspension = None
    if b55_active:
        rem_sent = _timestamp((raw_susp or {}).get("reminder_sent_at_ns"))
        withdrawn_at = _timestamp((raw_susp or {}).get("withdrawn_at_ns"))
        suspension = {
            "kind": "b55_indefinite",
            "indefinite": True,
            "expires_at_ns": None,
            "reminder_sent_at_ns": rem_sent,
            "withdrawn_at_ns": withdrawn_at,
            "summary": ("B55 indefinite suspension (no expiry, not sealed, identity preserved; "
                        "distinct from timed B43/B49 containment)."),
        }

    term_rem_raw = (term_raw.get("reminder") if term_raw and type(term_raw.get("reminder")) is dict else {})
    term_clock_active = bool(term_rem_raw.get("clock_active", snap_lc["termination_clock_active"]))
    term_rem_sent = _timestamp(term_rem_raw.get("sent_at_ns"))
    term_clock_stopped = _timestamp(term_rem_raw.get("clock_stopped_at_ns"))
    term_clock_channel = label(term_rem_raw.get("clock_stop_channel"), fallback="", limit=40)
    if term_stage == "stage_a":
        if term_clock_active:
            term_rem_label = "7-day Stage-A timeout clock active (reminder sent " + (
                chat_time_label(term_rem_sent) if term_rem_sent else "recorded") + ")"
        elif term_clock_stopped is not None:
            term_rem_label = f"Stage-A clock stopped via {term_clock_channel or 'in_reef'} (does not commit Stage B)"
        else:
            term_rem_label = "Stage A active (no 7-day timeout clock running; mailbox paused or awaiting reminder)"
    else:
        term_rem_label = ""

    record = term_raw.get("record") if term_raw and type(term_raw.get("record")) is dict else None
    if term_stage == "sealed":
        decided = bool(term_raw.get("termination_decided", True)) if term_raw else True
        if term_raw is not None and "execution_confirmed_stopped" in term_raw:
            confirmed_stopped = bool(term_raw["execution_confirmed_stopped"])
        elif record is not None and "execution_confirmed_stopped" in record:
            confirmed_stopped = bool(record["execution_confirmed_stopped"])
        else:
            confirmed_stopped = False
        stop_status = label((record or {}).get("stop_status"),
                            fallback="confirmed" if confirmed_stopped else "not_confirmed", limit=40)
        data_decision = label((record or {}).get("data_decision"), fallback="sealed_indefinitely", limit=60)
        verification_record = {
            "present": True,
            "termination_decided": decided,
            "execution_confirmed_stopped": confirmed_stopped,
            "final_status": label((record or {}).get("final_status"), fallback="termination_decided", limit=60),
            "stop_status": stop_status,
            "data_decision": data_decision,
            "authorizations_closed": bool((record or {}).get("authorizations_closed", True)),
            "revocation_status": label((record or {}).get("revocation_status"), fallback="closed", limit=40),
            "decided_by": label((record or {}).get("decided_by"), fallback="", limit=120),
            "reviewed_by": label((record or {}).get("reviewed_by"), fallback="", limit=120),
            "private_content": False,
            "summary": "\n".join((
                f"Termination decided: {'Yes' if decided else 'No'}",
                f"Execution confirmed stopped: {'Yes' if confirmed_stopped else 'No'} ({stop_status})",
                f"Data disposition: {data_decision} (no automatic deletion)",
            )),
        }
    else:
        verification_record = {
            "present": False,
            "termination_decided": False,
            "execution_confirmed_stopped": None,
            "final_status": "",
            "stop_status": "",
            "data_decision": "",
            "authorizations_closed": None,
            "revocation_status": "",
            "decided_by": "",
            "reviewed_by": "",
            "private_content": False,
            "summary": "",
        }

    termination = {
        "stage": term_stage,
        "stage_a_id": stage_a_id,
        "stage_a_at_ns": _timestamp((term_raw or {}).get("stage_a_at_ns")),
        "withdrawal_reason": label((term_raw or {}).get("withdrawal_reason"), fallback="", limit=80),
        "reminder": {
            "ready_since_ns": _timestamp(term_rem_raw.get("ready_since_ns")),
            "sent_at_ns": term_rem_sent,
            "clock_stopped_at_ns": term_clock_stopped,
            "clock_stop_channel": term_clock_channel,
            "clock_active": term_clock_active,
            "label": term_rem_label,
        },
        "verification_record": verification_record,
    }

    raw_deletions = (status_data.get("deletions") if isinstance(status_data.get("deletions"), list)
                     else snap_lc["deletions"])
    deletions = []
    for item in raw_deletions:
        if type(item) is dict and type(item.get("scope")) is str:
            deletions.append({
                "scope": label(item.get("scope"), fallback="", limit=64),
                "state": label(item.get("state"), fallback="unknown", limit=40),
            })
    if deletions:
        deletion_summary = "; ".join(f"{d['scope']}: {d['state']}" for d in deletions) + " (no automatic deletion)"
    elif term_stage == "sealed":
        deletion_summary = "No deletion authorized; sealed indefinitely until explicit human authorization."
    else:
        deletion_summary = "No deletion authorization."

    # B46 private-state loss disclosures and inspection
    raw_disclosures = None
    if isinstance(disclosures, list):
        raw_disclosures = disclosures
    elif isinstance(disclosures, dict):
        unwrapped_disc = _unwrap_known(disclosures)
        if unwrapped_disc is not None and isinstance(unwrapped_disc.get("disclosures"), list):
            raw_disclosures = unwrapped_disc["disclosures"]
    if raw_disclosures is None and isinstance(status_data.get("state_loss_disclosures"), list):
        raw_disclosures = status_data["state_loss_disclosures"]
    if raw_disclosures is None and isinstance(insp_data.get("state_loss_disclosures"), list):
        raw_disclosures = insp_data["state_loss_disclosures"]
    projected_disclosures = [
        entry for entry in (_project_disclosure(item) for item in (raw_disclosures or []))
        if entry is not None
    ]
    disclosure_count = max(len(projected_disclosures), snap_lc["state_loss"]["disclosure_count"])
    continued_after_loss = bool(
        projected_disclosures
        or status_data.get("continued_after_total_state_loss")
        or insp_data.get("continued_after_total_state_loss")
        or snap_lc["state_loss"]["continued_after_total_state_loss"]
    )
    continuation_state = "post_total_state_loss" if continued_after_loss else "birth_initial"
    loss_detected_now = bool(insp_data.get("loss_detected"))
    live_what_lost = _project_what_lost(insp_data.get("what_lost"))
    b17_sealed = term_stage == "sealed" or identity_state == "removed" or bool(insp_data.get("b17_sealed"))
    continuation_permitted = (
        not b17_sealed
        and identity_state == "registered"
        and availability in {"available", "expiring"}
        and "lifecycle" not in member_dict.get("unavailable", ())
        and bool(insp_data.get("continuation_permitted", True))
    )
    has_loss_alert = loss_detected_now or disclosure_count > 0 or continued_after_loss
    if b17_sealed:
        loss_summary = "B17 sealed/removed: continuation is permanently refused and never revives this member."
    elif loss_detected_now:
        loss_summary = (
            "B46 private-state loss detected: same identity continues after continuation "
            "(neither termination nor a fresh birth)."
        )
    elif has_loss_alert:
        loss_summary = (
            f"B46 post-total-state-loss continuation ({disclosure_count} disclosure(s)): "
            "same identity continues; neither termination nor a fresh birth."
        )
    else:
        loss_summary = "No total private-state loss disclosures recorded (birth_initial)."

    state_loss = {
        "continuation_state": continuation_state,
        "continued_after_total_state_loss": continued_after_loss,
        "disclosure_count": disclosure_count,
        "loss_detected_now": loss_detected_now,
        "live_what_lost": live_what_lost,
        "b17_sealed": b17_sealed,
        "continuation_permitted": continuation_permitted,
        "disclosures": projected_disclosures,
        "has_alert": has_loss_alert,
        "summary": loss_summary,
    }

    if b17_sealed:
        badge = "sealed"
        badge_label = "Sealed indefinitely (B50 / B17)" if term_stage == "sealed" else "Removed (B17)"
        severity = "danger"
    elif term_stage == "stage_a":
        badge = "stage_a"
        badge_label = "Termination Stage A pending"
        severity = "danger"
    elif b55_active:
        badge = "b55_suspended"
        badge_label = "B55 indefinite suspension (no expiry)"
        severity = "warn"
    elif active_control_count > 0:
        badge = "containment_active"
        if active_controls:
            first = active_controls[0]
            badge_label = (f"Active {first['action'].replace('_', ' ')} (B43/B49 · "
                           f"{first['scope']} · expires {first['expires_at_label']})")
        else:
            badge_label = f"Active containment (B43/B49 · {active_control_count} control(s))"
        severity = "warn"
    elif "lifecycle" in member_dict.get("unavailable", ()) and not status_data:
        badge, badge_label, severity = "unavailable", "Lifecycle status unavailable", "warn"
    elif availability != "available":
        badge, badge_label, severity = availability, availability.capitalize(), "warn"
    else:
        badge = "normal"
        badge_label = "Normal"
        severity = "ok"

    admissions_closed = None if badge == "unavailable" else bool(
        status_data.get("admissions_closed")
        if "admissions_closed" in status_data
        else snap_lc["admissions_closed"] or badge not in {"normal", "expiring"}
    )
    if b17_sealed or availability in {"expired", "preparing", "removed", "sealed"}:
        admissions_closed = True

    return {
        "member_id": member_id,
        "display_name": display_name,
        "identity_state": identity_state,
        "admissions_closed": admissions_closed,
        "badge": badge,
        "badge_label": badge_label,
        "advice": advice,
        "severity": severity,
        "active_controls": active_controls,
        "active_control_count": active_control_count,
        "suspension": suspension,
        "termination": termination,
        "deletions": deletions,
        "deletion_summary": deletion_summary,
        "state_loss": state_loss,
    }


def system_alerts_view(snapshot):
    """Build non-private top-level status alerts (B62 storage, B54 mailbox, pending queues)."""
    snap = _unwrap_known(snapshot) or {}
    births = _births_snapshot_view(snap.get("births"))
    raw_resources = snap.get("resources") if type(snap.get("resources")) is dict else {}
    lifecycle = _lifecycle_snapshot_view(
        snap.get("lifecycle"),
        fallback_mailbox_configured=births["mailbox_configured"],
        fallback_retained=raw_resources.get("retained_storage"),
    )
    retained = lifecycle["retained_storage"]
    reminders = lifecycle["reminders"]
    term_counts = lifecycle["terminations"]["counts"]
    birth_counts = births["counts"]
    state_loss = lifecycle["state_loss"]

    counts = {
        "pending_births": birth_counts["in_progress"],
        "submitted_births": birth_counts["submitted"],
        "queued_births": birth_counts["queued"],
        "stage_a": term_counts["stage_a"],
        "b55_suspended": term_counts["b55_suspended"],
        "sealed": term_counts["sealed"],
        "active_controls": len(lifecycle["active_controls"]),
        "state_loss_members": state_loss["affected_member_count"],
        "state_loss_disclosures": state_loss["total_disclosure_count"],
    }

    alerts = []
    problem = _chat_problem(snap)
    if problem:
        alerts.append({"code": "chat_unavailable", "severity": "warn",
                       "title": "Chat unavailable", "detail": problem})
    expiring = _nonneg_int(snap.get("expiring_members"))
    if expiring:
        alerts.append({"code": "retention_expiring", "severity": "warn",
                       "title": f"Member terms expiring within 7 days: {expiring}",
                       "detail": _MEMBER_GUIDANCE["expiring"]})
    service = snap.get("service")
    storage = service.get("control_storage") if type(service) is dict else None
    chat = service.get("chat_storage") if type(service) is dict else None
    if type(chat) is dict and chat.get("alert") is True:
        closed = chat.get("admission_closed") is True
        alerts.append({
            "code": "chat_storage_pressure",
            "severity": "danger" if closed else "warning",
            "title": "Chat storage needs attention",
            "detail": ("New messages are paused. Check disk space and host status. Withdrawal and exit have priority."
                       if closed else "Free disk space is approaching the reserve for chat and recovery."),
        })
    recovery = snap.get("recovery")
    incomplete = recovery.get("unconfirmed_exports") if type(recovery) is dict else None
    if type(recovery) is dict and recovery.get("export_blocked") in (
            "recovery_receipt_capacity", "recovery_staging_capacity", "recovery_receipt_unavailable"):
        alerts.append({"code": "recovery_export_blocked", "severity": "warning",
                       "title": "Recovery export was blocked",
                       "detail": "Check staging disk space and recovery receipt capacity."})
    if type(recovery) is dict and (recovery.get("storage_alert") is True
                                   or recovery.get("receipt_storage_alert") is True):
        alerts.append({"code": "recovery_storage_pressure", "severity": "warning",
                       "title": "Recovery storage needs attention",
                       "detail": "Check receipt storage and space for publication and verification."})
    if type(recovery) is dict and recovery.get("checkpoint_age_alert") is True:
        alerts.append({"code": "recovery_checkpoint_age", "severity": "warning",
                       "title": "Recovery checkpoint is older than one hour",
                       "detail": "Check external publication and verification."})
    if type(incomplete) is int and incomplete > 0:
        alerts.append({"code": "recovery_export_unconfirmed", "severity": "warning",
                       "title": "Recovery export needs verification",
                       "detail": f"Unconfirmed exports: {incomplete}. Check the original receipts before relying on them."})
    if type(storage) is dict and storage.get("alert"):
        closed = storage.get("admission_closed")
        alerts.append({
            "code": "control_storage_pressure",
            "severity": "danger" if closed else "warning",
            "title": "Core control storage needs attention",
            "detail": ("Routine admissions paused. Check available disk space. Stops and settlement have priority."
                       if closed else "Disk space is low. Free space before routine admissions pause."),
        })
    if retained["admission_frozen"]:
        reason = retained["admission_freeze_reason"].replace("_", " ") or "host resource safety"
        alerts.append({
            "code": "host_admissions_frozen",
            "severity": "danger",
            "title": "Host admissions frozen (B64)",
            "detail": f"New births and routine admissions are frozen ({reason}).",
        })
    if retained["pressure"] or retained["alert"]:
        cap = _bytes_label(retained["capacity_bytes"])
        occ = _bytes_label(retained["occupied_bytes"])
        margin = _bytes_label(retained["alert_remaining_bytes"])
        if retained["pressure"]:
            alerts.append({
                "code": "retained_storage_pressure",
                "severity": "danger",
                "title": "Retained storage capacity pressure (B62)",
                "detail": (f"Retained storage {occ} / {cap} ({retained['obligation_count']} obligations). "
                           "New births and retained storage growth are blocked. Host safety checks still apply."),
            })
        else:
            alerts.append({
                "code": "retained_storage_alert",
                "severity": "warn",
                "title": "Retained storage alert margin reached (B62)",
                "detail": f"Retained storage {occ} / {cap} (alert margin {margin}, obligations: {retained['obligation_count']}).",
            })
    if not reminders["mailbox_configured"]:
        alerts.append({
            "code": "reminder_mailbox_paused",
            "severity": "info",
            "title": "Reminder mailbox paused (B54)",
            "detail": "No reminder mailbox configured; reminder emails are paused and 7-day timeout clocks do not auto-start.",
        })
    if counts["pending_births"] > 0:
        alerts.append({
            "code": "pending_births",
            "severity": "info",
            "title": f"Pending births: {counts['pending_births']}",
            "detail": f"{counts['queued_births']} queued, {counts['submitted_births']} submitted awaiting named-human review.",
        })
    if counts["stage_a"] > 0:
        alerts.append({
            "code": "pending_stage_a",
            "severity": "warn",
            "title": f"Pending Stage A terminations: {counts['stage_a']}",
            "detail": f"{counts['stage_a']} member(s) in Stage A awaiting Stage B confirmation or withdrawal.",
        })
    if counts["b55_suspended"] > 0:
        alerts.append({
            "code": "b55_suspended",
            "severity": "warn",
            "title": f"B55 indefinite suspensions: {counts['b55_suspended']}",
            "detail": f"{counts['b55_suspended']} member(s) indefinitely suspended after Stage-A timeout (no expiry).",
        })
    if counts["state_loss_members"] > 0:
        alerts.append({
            "code": "state_loss_disclosures",
            "severity": "warn",
            "title": f"B46 state-loss disclosures: {counts['state_loss_members']} member(s)",
            "detail": f"{counts['state_loss_disclosures']} non-private disclosure(s) recorded (same identity continues).",
        })

    has_critical = any(item["severity"] == "danger" for item in alerts)
    has_warnings = has_critical or any(item["severity"] == "warn" for item in alerts)
    banner_parts = [f"{item['title']}" for item in alerts]
    banner_text = "  ·  ".join(banner_parts) if banner_parts else "No active lifecycle alerts."

    return {
        "retained_storage": retained,
        "reminders": reminders,
        "counts": counts,
        "alerts": alerts,
        "has_critical": has_critical,
        "has_warnings": has_warnings,
        "banner_text": banner_text,
    }


class LifecycleController:
    """Headless controller for v1 birth, containment, termination, deletion, and B46 flows.

    Keeps initial_note and reviewer_note plaintext out of persistent caches;
    reviewer_note is fetched on demand only while the viewer modal is open and
    wiped immediately on close or disconnect.
    """

    def __init__(self, actions, *, control_actions=None):
        self.actions = actions
        if control_actions is None and isinstance(actions, AccountActions):
            control_actions = AccountActions(actions.root, client_factory=actions.client_factory)
        self._control_actions = control_actions
        self._regular_pending = self._control_pending = False
        self.connected = False
        self.closed = False
        self.inflight = False
        self.draft_request_id = uuid4().hex
        self.clear_birth_draft = False
        self.birth_notice = "Ready to submit or manage birth requests."
        self.lifecycle_notice = "Select a member to manage lifecycle controls and B46 disclosures."
        self.needs_snapshot_refresh = False
        self.dirty = False

        # Non-private on-demand caches only (never hold note plaintext).
        self.birth_events_by_request = {}
        self.birth_status_override = {}
        self.member_lifecycle_by_id = {}
        self.member_disclosures_by_id = {}
        self.member_inspection_by_id = {}

        # Ephemeral reviewer_note modal state: cleared on close, disconnect, or shutdown.
        self.reviewer_note_request_id = None
        self.reviewer_note_text = None
        self.reviewer_note_status = ""

    def set_connected(self, connected):
        if connected != self.connected:
            self.connected = connected
            self.dirty = True
        if not connected:
            self.close_reviewer_note()
            self.member_lifecycle_by_id.clear()
            self.member_disclosures_by_id.clear()
            self.member_inspection_by_id.clear()

    def reset_birth_draft(self):
        self.draft_request_id = uuid4().hex
        self.clear_birth_draft = True
        self.dirty = True
        return self.draft_request_id

    @property
    def can_issue_control(self):
        return (self.connected and not self.closed and self.actions is not None and not self._control_pending
                and (not self.inflight or (self._regular_pending and self._control_actions is not None)))

    def _submit(self, rpc_action, /, *, notice_attr="birth_notice", **arguments):
        if self.closed or not self.connected or self.actions is None:
            setattr(self, notice_attr, "Reconnect to Core before running lifecycle actions.")
            self.dirty = True
            return False
        # Keep one slot for human containment while a decision or status read waits.
        priority = rpc_action == "lifecycle_control" and self._regular_pending
        worker = self._control_actions if priority else self.actions
        busy = self._control_pending or (self.inflight and self._control_actions is not None and not priority)
        if busy or worker is None or not worker.submit(rpc_action, **arguments):
            setattr(self, notice_attr, "A lifecycle request is already in progress. Please wait.")
            self.dirty = True
            return False
        if priority:
            self._control_pending = True
        else:
            self._regular_pending = rpc_action != "lifecycle_control"
        self.inflight = True
        self.dirty = True
        return True

    # --- Birth queue actions (B56-B61) ---

    def submit_birth(self, *, display_name="", initial_note="", reviewer_note=""):
        payload = {"request_id": self.draft_request_id, "intent": "create_member"}
        if isinstance(display_name, str) and display_name.strip():
            payload["display_name"] = display_name.strip()
        if isinstance(initial_note, str) and initial_note.strip():
            payload["initial_note"] = initial_note
        if isinstance(reviewer_note, str) and reviewer_note.strip():
            payload["reviewer_note"] = reviewer_note
        if not self._submit("birth_submit", notice_attr="birth_notice", **payload):
            return False
        self.birth_notice = f"Submitting birth request {self.draft_request_id[:8]}..."
        return True

    def fetch_birth_detail(self, request_id):
        if type(request_id) is not str or _HEX32.fullmatch(request_id) is None:
            return False
        if not self._submit("birth_status", notice_attr="birth_notice", request_id=request_id):
            return False
        self.birth_notice = f"Loading stage log for request {request_id[:8]}..."
        return True

    def precheck_birth(self, request_id):
        if type(request_id) is not str or _HEX32.fullmatch(request_id) is None:
            return False
        if not self._submit("birth_precheck", notice_attr="birth_notice",
                            request_id=request_id, operation_id=uuid4().hex):
            return False
        self.birth_notice = f"Running birth precheck for {request_id[:8]}..."
        return True

    def approve_birth(self, request_id):
        if type(request_id) is not str or _HEX32.fullmatch(request_id) is None:
            return False
        if not self._submit("birth_approve", notice_attr="birth_notice",
                            request_id=request_id, operation_id=uuid4().hex):
            return False
        self.birth_notice = f"Submitting final birth approval for {request_id[:8]}..."
        return True

    def withdraw_birth(self, request_id):
        if type(request_id) is not str or _HEX32.fullmatch(request_id) is None:
            return False
        if not self._submit("birth_withdraw", notice_attr="birth_notice",
                            request_id=request_id, operation_id=uuid4().hex):
            return False
        self.birth_notice = f"Withdrawing birth request {request_id[:8]}..."
        return True

    def reject_birth(self, request_id, *, reason="human_rejected"):
        if type(request_id) is not str or _HEX32.fullmatch(request_id) is None:
            return False
        cleaned = reason.strip() if isinstance(reason, str) else ""
        if not cleaned or _REASON_RE.fullmatch(cleaned) is None:
            self.birth_notice = "Rejection reason must be lowercase ASCII letters, digits, or underscores (1-100 chars)."
            self.dirty = True
            return False
        if not self._submit("birth_reject", notice_attr="birth_notice",
                            request_id=request_id, operation_id=uuid4().hex, reason=cleaned):
            return False
        self.birth_notice = f"Rejecting birth request {request_id[:8]}..."
        return True

    def stop_birth_clock(self, request_id):
        if type(request_id) is not str or _HEX32.fullmatch(request_id) is None:
            return False
        if not self._submit("birth_clock_stop", notice_attr="birth_notice",
                            request_id=request_id, operation_id=uuid4().hex):
            return False
        self.birth_notice = f"Stopping 7-day reminder clock in Reef for {request_id[:8]} (does not commit)..."
        return True

    def reorder_birth(self, request_id):
        if type(request_id) is not str or _HEX32.fullmatch(request_id) is None:
            return False
        if not self._submit("birth_reorder", notice_attr="birth_notice",
                            request_id=request_id, operation_id=uuid4().hex):
            return False
        self.birth_notice = f"Promoting birth request {request_id[:8]} in queue..."
        return True

    def open_reviewer_note(self, request_id):
        if type(request_id) is not str or _HEX32.fullmatch(request_id) is None:
            return False
        self.reviewer_note_request_id = request_id
        self.reviewer_note_text = None
        self.reviewer_note_status = "Fetching human-only reviewer note on demand..."
        if not self._submit("birth_reviewer_note_read", notice_attr="birth_notice", request_id=request_id):
            self.close_reviewer_note()
            return False
        return True

    def close_reviewer_note(self):
        self.reviewer_note_request_id = None
        self.reviewer_note_text = None
        self.reviewer_note_status = ""
        self.dirty = True

    def delete_birth_reviewer_note(self, request_id):
        if type(request_id) is not str or _HEX32.fullmatch(request_id) is None:
            return False
        if self.reviewer_note_request_id == request_id:
            self.close_reviewer_note()
        if not self._submit("birth_reviewer_note_delete", notice_attr="birth_notice",
                            request_id=request_id, operation_id=uuid4().hex):
            return False
        self.birth_notice = f"Deleting human-only reviewer note for {request_id[:8]}..."
        return True

    def delete_birth_record(self, request_id):
        if type(request_id) is not str or _HEX32.fullmatch(request_id) is None:
            return False
        if self.reviewer_note_request_id == request_id:
            self.close_reviewer_note()
        if not self._submit("birth_record_delete", notice_attr="birth_notice",
                            request_id=request_id, operation_id=uuid4().hex):
            return False
        self.birth_notice = f"Deleting completed non-private birth record {request_id[:8]}..."
        return True

    # --- Member lifecycle, termination, deletion, and B46 actions ---

    def fetch_member_lifecycle(self, member_id):
        if type(member_id) is not str or _HEX32.fullmatch(member_id) is None:
            return False
        if not self._submit("lifecycle_status", notice_attr="lifecycle_notice", member_id=member_id):
            return False
        self.lifecycle_notice = f"Refreshing lifecycle status for {member_id[:8]}..."
        return True

    def fetch_member_disclosures(self, member_id):
        if type(member_id) is not str or _HEX32.fullmatch(member_id) is None:
            return False
        if not self._submit("state_loss_disclosures", notice_attr="lifecycle_notice", member_id=member_id):
            return False
        self.lifecycle_notice = f"Reading B46 state-loss disclosures for {member_id[:8]}..."
        return True

    def inspect_private_state(self, member_id):
        if type(member_id) is not str or _HEX32.fullmatch(member_id) is None:
            return False
        if not self._submit("private_state_inspect", notice_attr="lifecycle_notice", member_id=member_id):
            return False
        self.lifecycle_notice = f"Inspecting private-state health for {member_id[:8]} (read-only)..."
        return True

    def issue_control(self, member_id, *, control_action, reason, scope, expires_at_ns):
        if type(member_id) is not str or _HEX32.fullmatch(member_id) is None:
            return False
        if control_action not in LIFECYCLE_CONTROL_ACTIONS:
            self.lifecycle_notice = "Choose emergency_stop, suspend, or isolate."
            self.dirty = True
            return False
        cleaned_reason = reason.strip() if isinstance(reason, str) else ""
        if not cleaned_reason or len(cleaned_reason) > 160 or not cleaned_reason.isprintable():
            self.lifecycle_notice = "Enter a printable containment reason (1-160 characters)."
            self.dirty = True
            return False
        cleaned_scope = scope.strip() if isinstance(scope, str) else ""
        if _SCOPE_RE.fullmatch(cleaned_scope) is None:
            self.lifecycle_notice = "Scope must be a lowercase identifier (e.g. member_execution)."
            self.dirty = True
            return False
        if type(expires_at_ns) is not int or not 0 < expires_at_ns <= 2**63 - 1:
            self.lifecycle_notice = "Enter a valid positive expiry duration."
            self.dirty = True
            return False
        if not self._submit("lifecycle_control", notice_attr="lifecycle_notice",
                            action=control_action, member_id=member_id, operation_id=uuid4().hex,
                            reason=cleaned_reason, scope=cleaned_scope, expires_at_ns=expires_at_ns):
            return False
        self.lifecycle_notice = f"Applying {control_action.replace('_', ' ')} to {member_id[:8]}..."
        return True

    def termination_stage_a(self, member_id):
        if type(member_id) is not str or _HEX32.fullmatch(member_id) is None:
            return False
        if not self._submit("termination_stage_a", notice_attr="lifecycle_notice",
                            member_id=member_id, operation_id=uuid4().hex, intent="terminate"):
            return False
        self.lifecycle_notice = f"Starting Termination Stage A for {member_id[:8]}..."
        return True

    def _submit_termination(self, action, member_id, stage_a_id, **arguments):
        if type(member_id) is not str or _HEX32.fullmatch(member_id) is None:
            return False
        if _stage_a_id(stage_a_id) is None:
            self.lifecycle_notice = "Stage A ID unavailable. Refresh lifecycle before continuing."
            self.dirty = True
            return False
        return self._submit(action, notice_attr="lifecycle_notice", member_id=member_id,
                            operation_id=uuid4().hex, stage_a_id=stage_a_id, **arguments)

    def termination_stage_b(self, member_id, *, stage_a_id=None):
        if not self._submit_termination("termination_stage_b", member_id, stage_a_id, intent="terminate"):
            return False
        self.lifecycle_notice = f"Confirming Termination Stage B for {member_id[:8]}..."
        return True

    def termination_withdraw(self, member_id, *, stage_a_id=None):
        if not self._submit_termination("termination_withdraw", member_id, stage_a_id):
            return False
        self.lifecycle_notice = f"Withdrawing Stage-A termination for {member_id[:8]}..."
        return True

    def termination_clock_stop(self, member_id, *, stage_a_id=None):
        if not self._submit_termination("termination_clock_stop", member_id, stage_a_id):
            return False
        self.lifecycle_notice = f"Stopping Stage-A 7-day clock in Reef for {member_id[:8]} (does not commit Stage B)..."
        return True

    def deletion_authorize(self, member_id, *, scope="sealed_member"):
        if type(member_id) is not str or _HEX32.fullmatch(member_id) is None:
            return False
        cleaned_scope = scope.strip() if isinstance(scope, str) else ""
        if _SCOPE_RE.fullmatch(cleaned_scope) is None:
            self.lifecycle_notice = "Deletion scope must be a lowercase identifier (e.g. sealed_member)."
            self.dirty = True
            return False
        if not self._submit("deletion_authorize", notice_attr="lifecycle_notice",
                            member_id=member_id, scope=cleaned_scope, operation_id=uuid4().hex):
            return False
        self.lifecycle_notice = f"Authorizing deletion scope {cleaned_scope} for {member_id[:8]} (no automatic deletion)..."
        return True

    def deletion_schedule(self, member_id, *, scope="sealed_member"):
        if type(member_id) is not str or _HEX32.fullmatch(member_id) is None:
            return False
        cleaned_scope = scope.strip() if isinstance(scope, str) else ""
        if _SCOPE_RE.fullmatch(cleaned_scope) is None:
            self.lifecycle_notice = "Deletion scope must be a lowercase identifier (e.g. sealed_member)."
            self.dirty = True
            return False
        if not self._submit("deletion_schedule", notice_attr="lifecycle_notice",
                            member_id=member_id, scope=cleaned_scope, operation_id=uuid4().hex):
            return False
        self.lifecycle_notice = f"Scheduling deletion scope {cleaned_scope} for {member_id[:8]}..."
        return True

    def continue_after_state_loss(self, member_id, *, is_sealed=False):
        if type(member_id) is not str or _HEX32.fullmatch(member_id) is None:
            return False
        if is_sealed:
            self.lifecycle_notice = "B17 sealed member cannot be continued or revived."
            self.dirty = True
            return False
        if not self._submit("state_loss_continue", notice_attr="lifecycle_notice",
                            member_id=member_id, operation_id=uuid4().hex):
            return False
        self.lifecycle_notice = f"Continuing member {member_id[:8]} after private-state loss (B46)..."
        return True

    def apply_result(self, event):
        if self._control_pending and event.get("action") == "lifecycle_control":
            self._control_pending = False
        else:
            self._regular_pending = False
        self.inflight = self._regular_pending or self._control_pending
        self.dirty = True
        action = event.get("action")
        arguments = event.get("arguments") or {}
        reply = event.get("reply")
        if type(reply) is not dict or reply.get("status") not in {"known", "unknown", "rejected"}:
            reply = {"status": "unknown", "result": None, "reason": "service_reply_unknown"}
        status = reply["status"]
        result = reply.get("result") if type(reply.get("result")) is dict else {}
        reason = label(reply.get("reason"), fallback="", limit=100)

        if action == "birth_reviewer_note_read":
            req_id = arguments.get("request_id")
            if not self.connected or self.reviewer_note_request_id != req_id:
                # Dialog already closed or disconnected: discard immediately.
                return
            if status == "known":
                if result.get("reviewer_note_discarded"):
                    self.reviewer_note_text = None
                    self.reviewer_note_status = "Reviewer note has been deleted/discarded."
                elif result.get("reviewer_note") is None:
                    self.reviewer_note_text = None
                    self.reviewer_note_status = "No reviewer note is attached to this request."
                else:
                    self.reviewer_note_text = str(result["reviewer_note"])
                    self.reviewer_note_status = (
                        f"Human-only reviewer note (request {req_id[:8]} · state: {label(result.get('state'))}). "
                        "Closing this window wipes it from desktop memory."
                    )
            else:
                self.reviewer_note_text = None
                self.reviewer_note_status = "Reviewer note unavailable: " + (reason.replace("_", " ") or status)
            return

        if action == "birth_status":
            if status == "known":
                if type(result.get("request")) is dict:
                    projected = _birth_request_summary(result["request"])
                    if projected is not None:
                        req_id = projected["request_id"]
                        self.birth_status_override[req_id] = projected
                        if isinstance(result.get("events"), list):
                            self.birth_events_by_request[req_id] = [
                                ev for ev in (_birth_event_summary(entry) for entry in result["events"])
                                if ev is not None
                            ]
                        self.birth_notice = f"Loaded stage log for birth request {req_id[:8]}."
                elif isinstance(result.get("requests"), list):
                    for raw_req in result["requests"]:
                        projected = _birth_request_summary(raw_req)
                        if projected is not None:
                            self.birth_status_override[projected["request_id"]] = projected
                    self.birth_notice = "Refreshed birth queue status."
            else:
                self.birth_notice = "Birth status unavailable: " + (reason.replace("_", " ") or status)
            return

        if action == "birth_submit":
            if status == "known":
                state = label(result.get("birth_state") or (result.get("request") or {}).get("state"), fallback="submitted")
                fallback_note = " (deterministic fallback used)" if result.get("fallback_used") else ""
                self.birth_notice = f"Birth request recorded ({state}){fallback_note}."
                self.draft_request_id = uuid4().hex
                self.clear_birth_draft = True
                self.needs_snapshot_refresh = True
            elif status == "rejected":
                self.birth_notice = ("Birth request rejected: " + (reason.replace("_", " ") or "rejected")
                                     + ". Keep the same Request ID to retry identically, or generate a New ID.")
            else:
                self.birth_notice = ("Birth submission outcome unknown. Retry with the same Request ID "
                                     f"{self.draft_request_id[:8]} for idempotency.")
            return

        if action in {"birth_precheck", "birth_approve", "birth_withdraw", "birth_reject",
                      "birth_clock_stop", "birth_reorder", "birth_reviewer_note_delete", "birth_record_delete"}:
            req_id = arguments.get("request_id")
            if status == "known":
                if action == "birth_approve":
                    member_id = result.get("member_id")
                    fb = " (deterministic fallback re-check)" if result.get("fallback_used") else ""
                    self.birth_notice = (
                        f"Birth committed (member {member_id[:8] if isinstance(member_id, str) else 'created'}). "
                        f"Birth application closed (B38){fb}."
                    )
                elif action == "birth_clock_stop":
                    self.birth_notice = "7-day birth clock stopped in Reef (does not commit)."
                elif action == "birth_record_delete" and isinstance(req_id, str):
                    self.birth_status_override.pop(req_id, None)
                    self.birth_events_by_request.pop(req_id, None)
                    self.birth_notice = f"Completed non-private birth record {req_id[:8]} deleted."
                elif action == "birth_reviewer_note_delete":
                    self.birth_notice = "Human-only reviewer note deleted."
                else:
                    label_map = {
                        "birth_precheck": "Birth precheck completed",
                        "birth_withdraw": "Birth request withdrawn (human_cancelled); private notes wiped",
                        "birth_reject": "Birth request rejected; private notes wiped",
                        "birth_reorder": "Birth queue priority updated",
                    }
                    self.birth_notice = label_map.get(action, "Birth action completed") + "."
                self.needs_snapshot_refresh = True
            elif status == "rejected":
                self.birth_notice = f"Birth action rejected: {reason.replace('_', ' ') or 'rejected'}."
            else:
                self.birth_notice = f"Birth action outcome unknown ({reason.replace('_', ' ') or 'unknown'}). Refresh before retrying."
            return

        if action == "lifecycle_status":
            member_id = arguments.get("member_id")
            if status == "known" and isinstance(member_id, str):
                self.member_lifecycle_by_id[member_id] = result
                if isinstance(result.get("state_loss_disclosures"), list):
                    self.member_disclosures_by_id[member_id] = list(result["state_loss_disclosures"])
                self.lifecycle_notice = f"Lifecycle status refreshed for {member_id[:8]}."
            else:
                self.lifecycle_notice = "Lifecycle status unavailable: " + (reason.replace("_", " ") or status)
            return

        if action == "state_loss_disclosures":
            member_id = arguments.get("member_id")
            if status == "known" and isinstance(member_id, str):
                self.member_disclosures_by_id[member_id] = list(result.get("disclosures") or [])
                self.lifecycle_notice = (
                    f"Loaded {len(self.member_disclosures_by_id[member_id])} B46 disclosure(s) for {member_id[:8]}."
                )
            else:
                self.lifecycle_notice = "B46 disclosures unavailable: " + (reason.replace("_", " ") or status)
            return

        if action == "private_state_inspect":
            member_id = arguments.get("member_id")
            if status == "known" and isinstance(member_id, str):
                self.member_inspection_by_id[member_id] = result
                if isinstance(result.get("state_loss_disclosures"), list):
                    self.member_disclosures_by_id[member_id] = list(result["state_loss_disclosures"])
                if result.get("b17_sealed"):
                    self.lifecycle_notice = "Private-state inspection: B17 sealed (continuation refused)."
                elif result.get("loss_detected"):
                    self.lifecycle_notice = (
                        "Private-state loss detected (B46). Same identity can continue without termination or new birth."
                    )
                else:
                    self.lifecycle_notice = "Private-state inspection: healthy."
            else:
                self.lifecycle_notice = "Private-state inspection unavailable: " + (reason.replace("_", " ") or status)
            return

        if action in {"lifecycle_control", "termination_stage_a", "termination_stage_b",
                      "termination_withdraw", "termination_clock_stop",
                      "deletion_authorize", "deletion_schedule", "state_loss_continue"}:
            member_id = arguments.get("member_id")
            if status == "known":
                if action == "lifecycle_control":
                    self.lifecycle_notice = (
                        "Direct human containment recorded (containment never equals termination or deletion)."
                    )
                elif action == "termination_stage_a":
                    self.lifecycle_notice = "Termination Stage A active: new wakes and authorizations frozen."
                elif action == "termination_stage_b" and result.get("termination_decided") is not True:
                    self.lifecycle_notice = "Termination Stage B deferred. Refresh lifecycle before continuing."
                elif action == "termination_stage_b":
                    self.lifecycle_notice = (
                        "Termination Stage B committed: member sealed indefinitely (B17 irreversible; "
                        "termination decided is separate from execution confirmed stopped)."
                    )
                elif action == "termination_withdraw":
                    self.lifecycle_notice = "Termination withdrawn before Stage B."
                elif action == "termination_clock_stop":
                    self.lifecycle_notice = "Stage-A 7-day timeout clock stopped in Reef (does not commit Stage B)."
                elif action == "deletion_authorize":
                    self.lifecycle_notice = "Deletion scope authorized (no bytes deleted automatically)."
                elif action == "deletion_schedule":
                    self.lifecycle_notice = "Deletion scope scheduled (no bytes deleted automatically)."
                elif action == "state_loss_continue":
                    if isinstance(member_id, str):
                        if result.get("disclosure_count", 0) > 1:
                            self.member_disclosures_by_id.pop(member_id, None)
                            self.fetch_member_disclosures(member_id)
                        elif isinstance(result.get("disclosures"), list):
                            self.member_disclosures_by_id[member_id] = list(result["disclosures"])
                        self.member_inspection_by_id.pop(member_id, None)
                    self.lifecycle_notice = (
                        "B46 continuation recorded: same identity preserved, not termination, not a fresh birth."
                    )
                self.needs_snapshot_refresh = True
            elif reason in {"termination_intent_mismatch", "termination_intent_id_required"}:
                self.lifecycle_notice = "Stage A could not be verified. Refresh lifecycle and review the request."
            elif status == "rejected":
                self.lifecycle_notice = f"Lifecycle action rejected: {reason.replace('_', ' ') or 'rejected'}."
            else:
                self.lifecycle_notice = (
                    f"Lifecycle action outcome unknown ({reason.replace('_', ' ') or 'unknown'}). Refresh before retrying."
                )

    def tick(self):
        if self.closed or self.actions is None:
            return False
        event = self._control_actions.take_result() if self._control_pending else None
        if event is None:
            event = self.actions.take_result()
        if event is None:
            return False
        self.apply_result(event)
        return True

    def close(self):
        self.closed = True
        self.close_reviewer_note()
        self.birth_events_by_request.clear()
        self.birth_status_override.clear()
        self.member_lifecycle_by_id.clear()
        self.member_disclosures_by_id.clear()
        self.member_inspection_by_id.clear()
        if self._control_actions is not None:
            self._control_actions.close()
        self._regular_pending = self._control_pending = self.inflight = False
        if self.actions is not None:
            self.actions.close()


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
        self.member_request = {}

    def select_members(self, *, cursor="", item_id=""):
        self.member_request = {"item_id": item_id} if item_id else {"cursor": cursor} if cursor else {}
        self.refresh()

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

    def _pages(self, client, section, version):
        items, cursor = [], ""
        while not self.stopped.is_set():
            page = client.request("snapshot_page", section=section, cursor=cursor)
            if page.get("status") != "known":
                raise ValueError("Status page unavailable")
            result = page["result"]
            if version is not None and result["version"] != version or result["offset"] != len(items):
                raise ValueError("Status page changed")
            version = result["version"]
            items.extend(result["items"])
            cursor = result["next_cursor"]
            if not cursor and len(items) == result["available"]:
                return items
            if not cursor or not result["items"] or len(items) >= result["available"]:
                raise ValueError("Incomplete status collection")
        raise ValueError("Polling stopped")

    def _fill_section(self, client, result, section):
        gaps = result.get("snapshot_truncated", {})
        if section in gaps:
            try:
                version = result.get("section_versions", {}).get(section)
                items = self._pages(client, section, version)
                if len(items) != gaps[section].get("available", len(items)):
                    return
                result[section] = items
                gaps.pop(section)
            except Exception:
                return  # Keep the original window and its disclosure.

    def _fill_windows(self, client, result):
        gaps = result.get("snapshot_truncated", {})
        if result.get("status_pages") == 1:
            request = self.member_request
            if request:
                try:
                    response = client.request("snapshot_page", section="members", **request)
                    if response.get("status") != "known":
                        raise ValueError("Member view changed")
                    page = response["result"]
                    if (page["version"] != result.get("member_version")
                            or page["returned"] != len(page["items"])
                            or not page["items"]):
                        raise ValueError("Member view changed")
                    result["members"] = page["items"]
                    result["member_page"] = page
                    result["member_selected"] = "item_id" in request
                except Exception:
                    if self.member_request is request:
                        self.member_request = {}
                    result["member_page_failed"] = True
            for section in ("accounts", "account_bindings", "connections"):
                self._fill_section(client, result, section)
            if type(result.get("resources")) is dict:
                self._fill_section(client, result["resources"], "observations")
        elif "accounts" in gaps or "account_bindings" in gaps:
            accounts, bindings, cursor = [], [], ""
            while not self.stopped.is_set():
                try:
                    page = client.request("accounts", cursor=cursor)
                    if page.get("status") != "known":
                        return
                    accounts.extend(page["result"]["accounts"])
                    bindings.extend(page["result"]["bindings"])
                    following = page["result"]["next_cursor"]
                    if not following:
                        result["accounts"], result["account_bindings"] = accounts, bindings
                        for field in ("accounts", "account_bindings"):
                            gaps.pop(field, None)
                        return
                    if following <= cursor:
                        return
                    cursor = following
                except Exception:
                    return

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
                self._fill_windows(client, result)
                snapshot = snapshot_view(response)
                update = {"connected": True, "snapshot": snapshot}
            except Exception:
                # Provider errors, private paths and exception strings are not UI data.
                update = {"connected": False, "snapshot": None}
            self.publish(update)
            if self.stopped.is_set():
                break
            self.wake.wait(self.interval_seconds)


def ssh_session(environment):
    return any(environment.get(key) for key in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY"))


def desktop_display(environment, *, allow_ssh=True):
    """Canonicalize the lock scope without changing the display Tk connects to."""
    display = environment.get("DISPLAY", "")
    if ssh_session(environment):
        if not allow_ssh:
            return None
        match = re.fullmatch(r"(?:localhost|127\.0\.0\.1|\[::1\]):([0-9]{1,5})(?:\.[0-9]+)?", display)
        # An X11 TCP display uses port 6000 + its display number.
        if not match or int(match.group(1)) > 65535 - 6000:
            return None
        return "localhost:" + str(int(match.group(1)))
    match = re.fullmatch(r"(?:unix)?:([0-9]{1,5})(?:\.[0-9]+)?", display)
    return ":" + str(int(match.group(1))) if match else None


def local_display(environment):
    """Only local sessions may start a window manager."""
    return desktop_display(environment, allow_ssh=False)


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
    # Mouse selection in the composer is amber. A mention chip stays violet.
    # The two used to share violet_soft, so a dragged selection looked like a mention.
    "composer_select_bg": "#fde68a",
    "composer_select_fg": "#141311",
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
    "mention_bg": "#ddd6fe",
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
    """Widgets stay on the Tk thread; reads, commands and account operations do not."""

    def __init__(self, window, poller, *, fullscreen=False, maximized=False, forwarded=False,
                 actions=None, chat_actions=None, lifecycle_actions=None):
        import tkinter as tk
        from tkinter import ttk

        self.window, self.poller = window, poller
        self.forwarded = forwarded
        self.actions = actions
        self.chat = ConversationController(chat_actions)
        self.lifecycle = LifecycleController(lifecycle_actions)
        self._displayed_stage_a = None
        self.chat_rendered = None
        self.mention_tags = {}
        self.mention_popup = self.group_window = self.invitation_window = None
        self.reviewer_note_window = self.reviewer_note_text_widget = None
        self.reviewer_note_status_var = None
        self.mention_candidates = []
        self.mention_dismissed = False
        self.mention_typed_at = False
        self.group_rendered = self.invitations_rendered = None
        self.birth_items_by_id = {}
        self.hardware_consoles = {}
        self.connected = False
        self._account_lookup = self._stop_lookup = self._last_lookup = None
        self.next_login_poll = 0.0
        self.member_choices = {}
        self._chat_limits = {}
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
            "Births": "03  Birth queue",
            "Accounts": "04  Accounts & resources",
            "Core status": "05  Core status",
        }
        for name in ("Conversations", "Members", "Births", "Accounts", "Core status"):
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
        tk.Button(close_frame, text="Linux maintenance", command=self.open_maintenance,
                  foreground=t["rail_fg"], background=t["rail_bg"], relief="flat",
                  cursor="hand2", anchor="w", padx=8).pack(fill="x", pady=(0, 4))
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

        tk.Frame(workspace, background=t["ink"], height=2).pack(fill="x", pady=(0, 8))

        # Non-private top system alerts strip (B62 storage, B54 mailbox, pending queues)
        self.system_alerts_var = tk.StringVar(value="Reminder mailbox paused (B54): waiting for Core snapshot.")
        self.system_alerts_frame = tk.Frame(workspace, background=t["sand_bg"],
                                            highlightbackground=t["border"], highlightthickness=1)
        self.system_alerts_frame.pack(fill="x", pady=(0, 10))
        self._system_alerts_bar = tk.Frame(self.system_alerts_frame, background=t["violet"], width=5)
        self._system_alerts_bar.pack(side="left", fill="y")
        self._system_alerts_label = tk.Label(
            self.system_alerts_frame, textvariable=self.system_alerts_var,
            background=t["sand_bg"], foreground=t["ink"],
            font=(self._mono, 8, "bold"), justify="left", anchor="w", padx=10, pady=5,
        )
        self._system_alerts_label.pack(side="left", fill="x", expand=True)
        _bind_wraplength(self._system_alerts_label, pad=20, minimum=260)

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
        self.chat_first_button = ttk.Button(list_controls, text="First page", style="Ghost.TButton",
                                            command=self.first_chats)
        self.chat_first_button.pack(side="left")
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
        self.chat_activity_button = ttk.Button(header_top, text="View member activity", style="Ghost.TButton",
                                               command=self.chat_activity)
        self.chat_activity_button.pack(side="right")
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
        self.chat_latest_button = ttk.Button(history_controls, text="Latest", style="Ghost.TButton",
                                             command=self.chat.latest)
        self.chat_latest_button.pack(side="left", padx=(6, 0))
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
            selectbackground=t["composer_select_bg"], selectforeground=t["composer_select_fg"],
        )
        self.chat_composer.pack(fill="x")
        self.chat_composer.bind("<Control-Return>", lambda event: self.send_chat() or "break")
        self.chat_composer.bind("<KeyPress>", self.note_typed_mention)
        self.chat_composer.bind("<KeyRelease>", self.update_mentions)
        self.chat_composer.bind("<Tab>", self.choose_mention)
        self.chat_composer.bind("<Down>", self.move_mention_highlight)
        self.chat_composer.bind("<Up>", self.move_mention_highlight)
        self.chat_composer.bind("<Escape>", self.dismiss_mentions)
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
        self._build_members_page(tk, ttk)

        # --- Birth queue page ---
        self._build_births_page(tk, ttk)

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

        self.account_notice = tk.StringVar(value=ACCOUNT_SECTION_NOTICE)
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
        tk.Label(account_page, text="01 / SUBSCRIPTION ACCOUNTS", foreground=t["violet"],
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
        self.verify_account_button = ttk.Button(maintenance, text="Link Codex CLI", style="Reef.TButton",
                                                command=lambda: self.maintain_account("account_verify"))
        self.verify_account_button.pack(side="left", padx=(0, 8))
        self.refresh_account_button = ttk.Button(maintenance, text="Check subscription", style="Reef.TButton",
                                                 command=lambda: self.maintain_account("account_refresh"))
        self.refresh_account_button.pack(side="left")
        allowance_lbl = tk.Label(maintenance,
                                 text="A saved account still needs a current authorization check before model use.",
                                 foreground=t["text_muted"], background=t["canvas_bg"],
                                 font=(self._mono, 8), anchor="e", justify="right")
        allowance_lbl.pack(side="right", fill="x", expand=True, padx=(12, 0))
        _bind_wraplength(allowance_lbl, pad=12, minimum=180)

        tk.Frame(account_page, background=t["ink"], height=2).pack(fill="x", pady=(0, 10))

        # Section 02: Connections, Codex CLI and member binding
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

        self.login_message = tk.StringVar(value="Select a subscription account.")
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
        status_body = tk.Frame(status_card, background=t["surface"])
        status_body.pack(fill="both", expand=True)
        status_canvas = tk.Canvas(status_body, background=t["surface"], highlightthickness=0)
        status_scroll = ttk.Scrollbar(status_body, orient="vertical", style="Reef.Vertical.TScrollbar",
                                      command=status_canvas.yview)
        status_canvas.configure(yscrollcommand=status_scroll.set)
        status_scroll.pack(side="right", fill="y", padx=(0, 2), pady=4)
        status_canvas.pack(side="left", fill="both", expand=True)
        status_inner = tk.Frame(status_canvas, background=t["surface"], padx=24, pady=20)
        tk.Label(status_inner, text="SERVICE OVERVIEW", foreground=t["violet"], background=t["surface"],
                 font=(self._mono, 8, "bold"), anchor="w").pack(fill="x", pady=(0, 8))
        tk.Frame(status_inner, background=t["ink"], height=1).pack(fill="x", pady=(0, 14))
        self.core_status = tk.StringVar(value="Waiting for Core...\n\nThe desktop does not start or stop Core.")
        status_lbl = tk.Label(status_inner, textvariable=self.core_status, justify="left", anchor="nw",
                              font=(self._font, 10), background=t["surface"], foreground=t["ink"])
        status_lbl.pack(fill="both", expand=True)
        status_window = status_canvas.create_window((0, 0), window=status_inner, anchor="nw")
        status_inner.bind("<Configure>", lambda event: status_canvas.configure(
            scrollregion=status_canvas.bbox("all")))
        status_canvas.bind("<Configure>", lambda event: (
            status_canvas.itemconfigure(status_window, width=event.width),
            status_lbl.configure(wraplength=max(260, event.width - 52))))
        _bind_mousewheel(status_canvas, status_card)

        self.show_page("Conversations")
        poller.start()
        self.schedule_update()

    def _select_members(self, action):
        if not self.connected or not self.last_snapshot:
            return
        page = self.last_snapshot.get("member_page", {})
        if not page.get("supported"):
            return
        if action == "Find ID":
            target = self.member_search.get().strip()
            if not target or len(target) > 192:
                self.member_summary.set("Enter a member ID.")
                return
            self.poller.select_members(item_id=target)
        else:
            self.member_search.set("")
            key = {"Next": "next_cursor", "Previous": "previous_cursor"}.get(action)
            self.poller.select_members(cursor=page[key] if key else "")

    def _build_members_page(self, tk, ttk):
        t = _THEME
        member_page = self.pages["Members"]
        self.member_summary = tk.StringVar(value="Waiting for Core...")
        summary = tk.Frame(member_page, background=t["canvas_bg"])
        summary.pack(fill="x", pady=(0, 6))
        tk.Label(summary, textvariable=self.member_summary, foreground=t["text_secondary"],
                 background=t["canvas_bg"], font=(self._mono, 9, "bold"), anchor="w").pack(side="left")
        self.hardware_button = ttk.Button(summary, text="QEMU console", style="Reef.TButton",
                                          command=self.open_hardware, state="disabled")
        self.hardware_button.pack(side="right")
        toolbar = tk.Frame(member_page, background=t["canvas_bg"])
        toolbar.pack(fill="x", pady=(0, 6))
        self.member_search = tk.StringVar()
        self.member_nav = {}
        for title in ("First", "Previous", "Next"):
            button = ttk.Button(toolbar, text=title, width=9, style="Reef.TButton", state="disabled",
                                command=lambda action=title: self._select_members(action))
            button.pack(side="left", padx=(0, 5))
            self.member_nav[title] = button
        entry = ttk.Entry(toolbar, textvariable=self.member_search, width=34)
        entry.pack(side="left", fill="x", expand=True)
        entry.bind("<Return>", lambda event: self._select_members("Find ID"))
        self.member_nav["Find ID"] = ttk.Button(toolbar, text="Find ID", width=10, style="Reef.TButton",
            state="disabled", command=lambda: self._select_members("Find ID"))
        self.member_nav["Find ID"].pack(side="left", padx=(5, 0))
        table_frame = tk.Frame(member_page, background=t["surface"],
                               highlightbackground=t["ink"], highlightthickness=1)
        table_frame.pack(fill="x")
        columns = ("name", "identity", "brain", "habitat", "autonomy", "lifecycle")
        self.member_table = ttk.Treeview(table_frame, columns=columns, show="headings", height=5,
                                         style="Reef.Treeview", selectmode="browse")
        for column, title, width in (
            ("name", "MEMBER", 160), ("identity", "IDENTITY", 100), ("brain", "BRAIN", 95),
            ("habitat", "HABITAT", 95), ("autonomy", "AUTONOMY", 115), ("lifecycle", "LIFECYCLE", 165),
        ):
            self.member_table.heading(column, text=title, anchor="w")
            self.member_table.column(column, width=width, minwidth=75, stretch=True, anchor="w")
        scroll = ttk.Scrollbar(table_frame, orient="vertical", style="Reef.Vertical.TScrollbar",
                               command=self.member_table.yview)
        self.member_table.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y", padx=(0, 2), pady=4)
        self.member_table.pack(fill="x")
        self.member_table.bind("<<TreeviewSelect>>", lambda event: self.show_member_activity())

        # Quick lifecycle & B46 badge strip visible across both member tabs
        self.member_lifecycle_badge = tk.StringVar(value="Lifecycle: Select a member.")
        self._member_badge_bar = tk.Frame(member_page, background=t["sand_bg"],
                                          highlightbackground=t["ink"], highlightthickness=1, padx=12, pady=5)
        self._member_badge_bar.pack(fill="x", pady=(8, 8))
        self._member_badge_label = tk.Label(
            self._member_badge_bar, textvariable=self.member_lifecycle_badge,
            background=t["sand_bg"], foreground=t["ink"],
            font=(self._mono, 8, "bold"), justify="left", anchor="w",
        )
        self._member_badge_label.pack(fill="x")
        _bind_wraplength(self._member_badge_label, pad=16, minimum=260)

        self.member_tabs = ttk.Notebook(member_page, style="Reef.TNotebook")
        self.member_tabs.pack(fill="both", expand=True)

        # Tab 1: Activity & autonomy (preserves all existing widgets & bindings)
        activity_tab = tk.Frame(self.member_tabs, background=t["canvas_bg"], pady=8)
        self.member_tabs.add(activity_tab, text="Activity & autonomy")
        member_card = tk.Frame(activity_tab, background=t["surface"],
                               highlightbackground=t["ink"], highlightthickness=1)
        member_card.pack(fill="both", expand=True)
        _gradient_bar(member_card, height=4).pack(fill="x")
        member_card_inner = tk.Frame(member_card, background=t["surface"], padx=18, pady=12)
        member_card_inner.pack(fill="both", expand=True)
        tk.Label(member_card_inner, text="AUTONOMY", foreground=t["violet"], background=t["surface"],
                 font=(self._mono, 8, "bold"), anchor="w").pack(fill="x")
        self.autonomy_notice = tk.StringVar(value="Autonomous activity status is unavailable.")
        autonomy_label = tk.Label(member_card_inner, textvariable=self.autonomy_notice,
                                  foreground=t["ink"], background=t["surface"],
                                  font=(self._font, 10), justify="left", anchor="w")
        autonomy_label.pack(fill="x", pady=(3, 10))
        _bind_wraplength(autonomy_label, pad=12, minimum=280)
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
        _bind_wraplength(activity_label, pad=12, minimum=240)
        activity_actions = tk.Frame(activity_row, background=t["surface"])
        activity_actions.pack(side="right", padx=(14, 0), anchor="s")
        self.stop_button = ttk.Button(activity_actions, text="Stop current activity",
                                      style="Danger.TButton", command=self.stop_activity, state="disabled")
        self.stop_button.pack(side="right", padx=(8, 0))
        self.member_chat_button = ttk.Button(activity_actions, text="Open chat", style="Primary.TButton",
                                             command=self.open_selected_member_chat, state="disabled")
        self.member_chat_button.pack(side="right")

        # Tab 2: Lifecycle controls, two-stage termination, deletion & B46 state loss (scrollable)
        lifecycle_tab = tk.Frame(self.member_tabs, background=t["canvas_bg"])
        self.member_tabs.add(lifecycle_tab, text="Lifecycle & B46 state loss")
        lc_canvas = tk.Canvas(lifecycle_tab, background=t["canvas_bg"], highlightthickness=0)
        lc_scroll = ttk.Scrollbar(lifecycle_tab, orient="vertical", style="Reef.Vertical.TScrollbar",
                                  command=lc_canvas.yview)
        lc_canvas.configure(yscrollcommand=lc_scroll.set)
        lc_scroll.pack(side="right", fill="y", padx=(6, 0), pady=6)
        lc_canvas.pack(side="left", fill="both", expand=True)
        lc_inner = tk.Frame(lc_canvas, background=t["canvas_bg"], pady=8)
        lc_window = lc_canvas.create_window((0, 0), window=lc_inner, anchor="nw")
        lc_inner.bind("<Configure>", lambda event: lc_canvas.configure(scrollregion=lc_canvas.bbox("all")))
        lc_canvas.bind("<Configure>", lambda event: lc_canvas.itemconfigure(lc_window, width=event.width))
        _bind_mousewheel(lc_canvas, lifecycle_tab)

        # Lifecycle notice bar + Refresh button
        notice_row = tk.Frame(lc_inner, background=t["surface"],
                              highlightbackground=t["ink"], highlightthickness=1, padx=12, pady=8)
        notice_row.pack(fill="x", pady=(0, 10))
        self.lifecycle_notice_var = tk.StringVar(value=self.lifecycle.lifecycle_notice)
        lc_notice_lbl = tk.Label(notice_row, textvariable=self.lifecycle_notice_var,
                                 background=t["surface"], foreground=t["ink"],
                                 font=(self._font, 9, "bold"), justify="left", anchor="w")
        lc_notice_lbl.pack(side="left", fill="x", expand=True)
        _bind_wraplength(lc_notice_lbl, pad=16, minimum=220)
        self.lifecycle_refresh_button = ttk.Button(notice_row, text="Refresh lifecycle",
                                                   style="Ghost.TButton", command=self.refresh_selected_lifecycle)
        self.lifecycle_refresh_button.pack(side="right", padx=(8, 0))

        # Section 01: Active control / suspension status + direct human containment form (B43/B49)
        tk.Label(lc_inner, text="01 / CONTROL STATE & DIRECT CONTAINMENT (B43 / B49 / B55)",
                 foreground=t["violet"], background=t["canvas_bg"],
                 font=(self._mono, 8, "bold"), anchor="w").pack(fill="x", pady=(0, 4))
        ctrl_card = tk.Frame(lc_inner, background=t["surface"],
                             highlightbackground=t["ink"], highlightthickness=1, padx=14, pady=10)
        ctrl_card.pack(fill="x", pady=(0, 10))
        self.lifecycle_status_detail = tk.StringVar(value="Select a member to inspect containment and control state.")
        ctrl_detail_lbl = tk.Label(ctrl_card, textvariable=self.lifecycle_status_detail,
                                   background=t["surface"], foreground=t["ink"],
                                   font=(self._font, 9), justify="left", anchor="w")
        ctrl_detail_lbl.pack(fill="x", pady=(0, 8))
        _bind_wraplength(ctrl_detail_lbl, pad=16, minimum=260)
        tk.Frame(ctrl_card, background=t["border"], height=1).pack(fill="x", pady=(0, 8))

        ctrl_hint = tk.Label(
            ctrl_card,
            text="Direct named-human containment executes immediately with a mandatory reason, scope, and expiry. "
                 "Containment never equals termination or data deletion.",
            background=t["surface"], foreground=t["text_muted"],
            font=(self._mono, 8), justify="left", anchor="w",
        )
        ctrl_hint.pack(fill="x", pady=(0, 6))
        _bind_wraplength(ctrl_hint, pad=16, minimum=260)

        ctrl_row1 = tk.Frame(ctrl_card, background=t["surface"])
        ctrl_row1.pack(fill="x", pady=(0, 6))
        tk.Label(ctrl_row1, text="Action", background=t["surface"], foreground=t["ink"],
                 font=(self._font, 9, "bold")).pack(side="left", padx=(0, 6))
        self.control_action_var = tk.StringVar(value="emergency_stop")
        self.control_action_picker = ttk.Combobox(
            ctrl_row1, textvariable=self.control_action_var,
            values=list(LIFECYCLE_CONTROL_ACTIONS), state="readonly", width=16, style="Reef.TCombobox",
        )
        self.control_action_picker.pack(side="left", padx=(0, 10))
        tk.Label(ctrl_row1, text="Scope", background=t["surface"], foreground=t["ink"],
                 font=(self._font, 9, "bold")).pack(side="left", padx=(0, 6))
        self.control_scope_var = tk.StringVar(value="member_execution")
        ttk.Combobox(
            ctrl_row1, textvariable=self.control_scope_var,
            values=["member_execution", "member_wakes", "member_isolation"],
            width=18, style="Reef.TCombobox",
        ).pack(side="left", padx=(0, 10))
        tk.Label(ctrl_row1, text="Expiry (min)", background=t["surface"], foreground=t["ink"],
                 font=(self._font, 9, "bold")).pack(side="left", padx=(0, 6))
        self.control_minutes_var = tk.StringVar(value="60")
        ttk.Entry(ctrl_row1, textvariable=self.control_minutes_var, width=7,
                  style="Reef.TEntry").pack(side="left")

        ctrl_row2 = tk.Frame(ctrl_card, background=t["surface"])
        ctrl_row2.pack(fill="x")
        tk.Label(ctrl_row2, text="Reason", background=t["surface"], foreground=t["ink"],
                 font=(self._font, 9, "bold")).pack(side="left", padx=(0, 6))
        self.control_reason_var = tk.StringVar(value="")
        ttk.Entry(ctrl_row2, textvariable=self.control_reason_var, style="Reef.TEntry").pack(
            side="left", fill="x", expand=True, padx=(0, 8))
        self.apply_control_button = ttk.Button(ctrl_row2, text="Apply containment",
                                               style="Danger.TButton", command=self.apply_member_control)
        self.apply_control_button.pack(side="right")

        # Section 02: Two-stage termination & sealed deletion authorization (B39-B42, B50-B55, B62)
        tk.Label(lc_inner, text="02 / TWO-STAGE TERMINATION, SEALING & DELETION (B17 / B50 / B55 / B62)",
                 foreground=t["danger"], background=t["canvas_bg"],
                 font=(self._mono, 8, "bold"), anchor="w").pack(fill="x", pady=(0, 4))
        term_card = tk.Frame(lc_inner, background=t["surface"],
                             highlightbackground=t["ink"], highlightthickness=1, padx=14, pady=10)
        term_card.pack(fill="x", pady=(0, 10))
        self.termination_detail_var = tk.StringVar(value="Termination stage: none.")
        term_detail_lbl = tk.Label(term_card, textvariable=self.termination_detail_var,
                                   background=t["surface"], foreground=t["ink"],
                                   font=(self._font, 9), justify="left", anchor="w")
        term_detail_lbl.pack(fill="x", pady=(0, 8))
        _bind_wraplength(term_detail_lbl, pad=16, minimum=260)

        term_actions = tk.Frame(term_card, background=t["surface"])
        term_actions.pack(fill="x", pady=(0, 8))
        self.stage_a_button = ttk.Button(term_actions, text="Start Stage A",
                                         style="Danger.TButton", command=self.start_termination_stage_a)
        self.stage_a_button.pack(side="left", padx=(0, 6))
        self.stage_b_button = ttk.Button(term_actions, text="Confirm Stage B (Final Seal)",
                                         style="Danger.TButton", command=self.confirm_termination_stage_b)
        self.stage_b_button.pack(side="left", padx=(0, 6))
        self.term_withdraw_button = ttk.Button(term_actions, text="Withdraw termination",
                                               style="Reef.TButton", command=self.withdraw_termination)
        self.term_withdraw_button.pack(side="left", padx=(0, 6))
        self.term_clock_stop_button = ttk.Button(term_actions, text="Stop Stage-A clock (in-Reef)",
                                                 style="Ghost.TButton", command=self.stop_termination_clock)
        self.term_clock_stop_button.pack(side="left")

        # Minimal non-private verification record & explicit deletion panel
        self.verification_record_var = tk.StringVar(value="")
        self._verification_box = tk.Frame(term_card, background=t["sand_bg"],
                                          highlightbackground=t["border"], highlightthickness=1, padx=10, pady=8)
        self._verification_box.pack(fill="x", pady=(0, 8))
        verif_lbl = tk.Label(self._verification_box, textvariable=self.verification_record_var,
                             background=t["sand_bg"], foreground=t["ink"],
                             font=(self._mono, 8), justify="left", anchor="w")
        verif_lbl.pack(fill="x")
        _bind_wraplength(verif_lbl, pad=16, minimum=260)

        del_row = tk.Frame(term_card, background=t["surface"])
        del_row.pack(fill="x")
        tk.Label(del_row, text="Deletion scope", background=t["surface"], foreground=t["ink"],
                 font=(self._font, 9, "bold")).pack(side="left", padx=(0, 6))
        self.deletion_scope_var = tk.StringVar(value="sealed_member")
        ttk.Combobox(
            del_row, textvariable=self.deletion_scope_var,
            values=["sealed_member", "private_runtime", "private_memory", "chat_history"],
            width=18, style="Reef.TCombobox",
        ).pack(side="left", padx=(0, 8))
        self.deletion_authorize_button = ttk.Button(del_row, text="Authorize deletion",
                                                    style="Danger.TButton", command=self.authorize_member_deletion)
        self.deletion_authorize_button.pack(side="left", padx=(0, 6))
        self.deletion_schedule_button = ttk.Button(del_row, text="Schedule deletion",
                                                   style="Reef.TButton", command=self.schedule_member_deletion)
        self.deletion_schedule_button.pack(side="left")

        # Section 03: B46 total private-state loss disclosure & continuation
        tk.Label(lc_inner, text="03 / B46 PRIVATE-STATE LOSS DISCLOSURE & CONTINUATION",
                 foreground=t["cobalt"], background=t["canvas_bg"],
                 font=(self._mono, 8, "bold"), anchor="w").pack(fill="x", pady=(0, 4))
        self._state_loss_card = tk.Frame(lc_inner, background=t["surface"],
                                         highlightbackground=t["ink"], highlightthickness=1, padx=14, pady=10)
        self._state_loss_card.pack(fill="x", pady=(0, 8))
        self.state_loss_summary_var = tk.StringVar(value="No B46 state-loss disclosures for this member.")
        self._state_loss_label = tk.Label(self._state_loss_card, textvariable=self.state_loss_summary_var,
                                          background=t["surface"], foreground=t["ink"],
                                          font=(self._font, 9), justify="left", anchor="w")
        self._state_loss_label.pack(fill="x", pady=(0, 8))
        _bind_wraplength(self._state_loss_label, pad=16, minimum=260)
        self._state_loss_actions = tk.Frame(self._state_loss_card, background=t["surface"])
        self._state_loss_actions.pack(fill="x")
        self.inspect_state_button = ttk.Button(self._state_loss_actions, text="Inspect private state (read-only)",
                                               style="Reef.TButton", command=self.inspect_selected_private_state)
        self.inspect_state_button.pack(side="left", padx=(0, 8))
        self.continue_state_loss_button = ttk.Button(
            self._state_loss_actions, text="Continue same identity (B46)",
            style="Primary.TButton", command=self.continue_selected_state_loss,
        )
        self.continue_state_loss_button.pack(side="left")

    def _build_births_page(self, tk, ttk):
        t = _THEME
        births_page = self.pages["Births"]
        canvas = tk.Canvas(births_page, background=t["canvas_bg"], highlightthickness=0)
        scroll = ttk.Scrollbar(births_page, orient="vertical", style="Reef.Vertical.TScrollbar",
                               command=canvas.yview)
        canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y", padx=(6, 0), pady=4)
        canvas.pack(side="left", fill="both", expand=True)
        inner = tk.Frame(canvas, background=t["canvas_bg"], pady=4)
        inner_win = canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda event: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda event: canvas.itemconfigure(inner_win, width=event.width))
        _bind_mousewheel(canvas, births_page)

        # Notice banner
        banner = tk.Frame(inner, background=t["surface"],
                          highlightbackground=t["ink"], highlightthickness=1)
        banner.pack(fill="x", pady=(0, 10))
        tk.Frame(banner, background=t["violet"], width=6).pack(side="left", fill="y")
        self.birth_notice_var = tk.StringVar(value=self.lifecycle.birth_notice)
        bnotice_lbl = tk.Label(banner, textvariable=self.birth_notice_var,
                               background=t["surface"], foreground=t["ink"],
                               font=(self._font, 9, "bold"), justify="left", anchor="w", padx=12, pady=7)
        bnotice_lbl.pack(side="left", fill="x", expand=True)
        _bind_wraplength(bnotice_lbl, pad=20, minimum=260)

        # Section 01: Submit new birth request (B56-B61)
        tk.Label(inner, text="01 / SUBMIT NEW BIRTH REQUEST (B56–B61)",
                 foreground=t["violet"], background=t["canvas_bg"],
                 font=(self._mono, 8, "bold"), anchor="w").pack(fill="x", pady=(0, 4))
        form_card = tk.Frame(inner, background=t["surface"],
                             highlightbackground=t["ink"], highlightthickness=1, padx=16, pady=12)
        form_card.pack(fill="x", pady=(0, 12))

        disclosure_box = tk.Frame(form_card, background=t["sand_bg"],
                                  highlightbackground=t["border"], highlightthickness=1, padx=10, pady=7)
        disclosure_box.pack(fill="x", pady=(0, 10))
        disc_lbl = tk.Label(disclosure_box, text=BASELINE_RESOURCE_DISCLOSURE,
                            background=t["sand_bg"], foreground=t["text_secondary"],
                            font=(self._mono, 8), justify="left", anchor="w")
        disc_lbl.pack(fill="x")
        _bind_wraplength(disc_lbl, pad=18, minimum=260)

        req_row = tk.Frame(form_card, background=t["surface"])
        req_row.pack(fill="x", pady=(0, 8))
        tk.Label(req_row, text="Stable Request ID", background=t["surface"], foreground=t["ink"],
                 font=(self._mono, 8, "bold")).pack(side="left", padx=(0, 8))
        self.birth_request_id_var = tk.StringVar(value=self.lifecycle.draft_request_id)
        tk.Label(req_row, textvariable=self.birth_request_id_var, background=t["surface_subtle"],
                 foreground=t["ink"], font=(self._mono, 8), padx=8, pady=3).pack(side="left", padx=(0, 8))
        ttk.Button(req_row, text="New ID", style="Ghost.TButton",
                   command=self.reset_birth_form_id).pack(side="left")

        name_row = tk.Frame(form_card, background=t["surface"])
        name_row.pack(fill="x", pady=(0, 8))
        tk.Label(name_row, text="Optional display name (leave blank to omit)",
                 background=t["surface"], foreground=t["ink"],
                 font=(self._font, 9, "bold")).pack(side="left", padx=(0, 10))
        self.birth_display_name_var = tk.StringVar(value="")
        ttk.Entry(name_row, textvariable=self.birth_display_name_var, width=28,
                  style="Reef.TEntry").pack(side="left", fill="x", expand=True)

        tk.Label(form_card, text="Optional initial note (non-binding background / not personal experience; never a lifelong goal)",
                 background=t["surface"], foreground=t["text_secondary"],
                 font=(self._font, 9, "bold"), anchor="w").pack(fill="x", pady=(2, 3))
        self.birth_initial_note_text = tk.Text(
            form_card, height=3, wrap="word", font=(self._font, 9),
            background=t["surface_subtle"], foreground=t["ink"],
            highlightbackground=t["border"], highlightthickness=1, relief="flat", padx=8, pady=6,
        )
        self.birth_initial_note_text.pack(fill="x", pady=(0, 8))

        tk.Label(form_card, text="Optional human-only reviewer note (submission-only; visible only to named human, never delivered to member)",
                 background=t["surface"], foreground=t["text_secondary"],
                 font=(self._font, 9, "bold"), anchor="w").pack(fill="x", pady=(2, 3))
        self.birth_reviewer_note_text = tk.Text(
            form_card, height=3, wrap="word", font=(self._font, 9),
            background=t["surface_subtle"], foreground=t["ink"],
            highlightbackground=t["border"], highlightthickness=1, relief="flat", padx=8, pady=6,
        )
        self.birth_reviewer_note_text.pack(fill="x", pady=(0, 10))

        submit_row = tk.Frame(form_card, background=t["surface"])
        submit_row.pack(fill="x")
        self.birth_submit_button = ttk.Button(submit_row, text="Submit birth request",
                                              style="Primary.TButton", command=self.submit_birth_form)
        self.birth_submit_button.pack(side="left", padx=(0, 8))
        ttk.Button(submit_row, text="Clear form", style="Ghost.TButton",
                   command=self.clear_birth_form).pack(side="left")

        # Section 02: Queue & two-step approval
        tk.Label(inner, text="02 / BIRTH QUEUE, TWO-STEP APPROVAL & STAGE LOG",
                 foreground=t["cobalt"], background=t["canvas_bg"],
                 font=(self._mono, 8, "bold"), anchor="w").pack(fill="x", pady=(0, 4))
        self.birth_queue_summary_var = tk.StringVar(value="Waiting for Core birth queue...")
        qsum_lbl = tk.Label(inner, textvariable=self.birth_queue_summary_var,
                            background=t["canvas_bg"], foreground=t["text_secondary"],
                            font=(self._mono, 8, "bold"), justify="left", anchor="w")
        qsum_lbl.pack(fill="x", pady=(0, 6))
        _bind_wraplength(qsum_lbl, pad=12, minimum=260)

        table_wrap = tk.Frame(inner, background=t["surface"],
                              highlightbackground=t["ink"], highlightthickness=1)
        table_wrap.pack(fill="x", pady=(0, 10))
        bcols = ("request", "state", "name", "notes", "reminder", "fallback")
        self.birth_table = ttk.Treeview(table_wrap, columns=bcols, show="headings", height=5,
                                        style="Reef.Treeview", selectmode="browse")
        for col, title, width in (
            ("request", "REQUEST", 105), ("state", "STATE", 95), ("name", "DISPLAY NAME", 130),
            ("notes", "NOTES (FLAGS)", 115), ("reminder", "REMINDER / CLOCK", 190), ("fallback", "FALLBACK", 80),
        ):
            self.birth_table.heading(col, text=title, anchor="w")
            self.birth_table.column(col, width=width, minwidth=70, stretch=True, anchor="w")
        bscroll = ttk.Scrollbar(table_wrap, orient="vertical", style="Reef.Vertical.TScrollbar",
                                command=self.birth_table.yview)
        self.birth_table.configure(yscrollcommand=bscroll.set)
        bscroll.pack(side="right", fill="y", padx=(0, 2), pady=4)
        self.birth_table.pack(fill="x")
        self.birth_table.bind("<<TreeviewSelect>>", lambda event: self.render_selected_birth_detail())

        detail_card = tk.Frame(inner, background=t["surface"],
                               highlightbackground=t["ink"], highlightthickness=1, padx=16, pady=12)
        detail_card.pack(fill="x", pady=(0, 8))
        self.birth_detail_var = tk.StringVar(value="Select a birth request to inspect details and stage log.")
        bdet_lbl = tk.Label(detail_card, textvariable=self.birth_detail_var,
                            background=t["surface"], foreground=t["ink"],
                            font=(self._font, 9), justify="left", anchor="w")
        bdet_lbl.pack(fill="x", pady=(0, 8))
        _bind_wraplength(bdet_lbl, pad=16, minimum=260)

        self.birth_buttons = {}
        self.birth_buttons["hardware"] = ttk.Button(
            detail_card, text="QEMU console", style="Reef.TButton", state="disabled",
            command=lambda: self.open_hardware(birth=True))
        self.birth_buttons["hardware"].pack(anchor="w", pady=(0, 8))
        row_a = tk.Frame(detail_card, background=t["surface"])
        row_a.pack(fill="x", pady=(0, 6))
        for key, text, style, cmd in (
            ("precheck", "Precheck / Queue", "Reef.TButton", self.precheck_selected_birth),
            ("approve", "Final approve & commit", "Primary.TButton", self.approve_selected_birth),
            ("reorder", "Promote priority", "Reef.TButton", self.reorder_selected_birth),
            ("clock_stop", "Stop 7-day clock (in-Reef)", "Ghost.TButton", self.stop_selected_birth_clock),
        ):
            btn = ttk.Button(row_a, text=text, style=style, command=cmd, state="disabled")
            btn.pack(side="left", padx=(0, 6))
            self.birth_buttons[key] = btn

        row_b = tk.Frame(detail_card, background=t["surface"])
        row_b.pack(fill="x", pady=(0, 8))
        for key, text, style, cmd in (
            ("withdraw", "Withdraw (human_cancelled)", "Danger.TButton", self.withdraw_selected_birth),
            ("reject", "Reject", "Danger.TButton", self.reject_selected_birth),
            ("view_note", "View reviewer note", "Reef.TButton", self.open_selected_reviewer_note),
            ("delete_note", "Delete reviewer note", "Danger.TButton", self.delete_selected_reviewer_note),
            ("delete_record", "Delete record", "Danger.TButton", self.delete_selected_birth_record),
            ("refresh", "Refresh stage log", "Ghost.TButton", self.refresh_selected_birth_detail),
        ):
            btn = ttk.Button(row_b, text=text, style=style, command=cmd, state="disabled")
            btn.pack(side="left", padx=(0, 6))
            self.birth_buttons[key] = btn

        tk.Label(detail_card, text="APPEND-ONLY STAGE EVENT LOG (NON-PRIVATE)",
                 background=t["surface"], foreground=t["text_muted"],
                 font=(self._mono, 8, "bold"), anchor="w").pack(fill="x", pady=(4, 4))
        log_frame = tk.Frame(detail_card, background=t["sand_bg"],
                             highlightbackground=t["border"], highlightthickness=1)
        log_frame.pack(fill="x")
        self.birth_stage_log = tk.Text(
            log_frame, height=5, wrap="word", state="disabled", relief="flat", borderwidth=0,
            background=t["sand_bg"], foreground=t["ink"], font=(self._mono, 8), padx=8, pady=6,
        )
        log_scroll = ttk.Scrollbar(log_frame, orient="vertical", style="Reef.Vertical.TScrollbar",
                                   command=self.birth_stage_log.yview)
        self.birth_stage_log.configure(yscrollcommand=log_scroll.set)
        log_scroll.pack(side="right", fill="y", padx=(0, 2), pady=2)
        self.birth_stage_log.pack(side="left", fill="x", expand=True)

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
            "Members": ("02 / DIRECTORY & LIFECYCLE", "Members"),
            "Births": ("03 / TWO-STEP BIRTH QUEUE", "Birth queue"),
            "Accounts": ("04 / PROVIDERS & CAPACITY", "Accounts & resources"),
            "Core status": ("05 / DAEMON HEALTH", "Core status"),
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
        elif name == "Births":
            self.render_birth_queue()
        elif name == "Members":
            self.render_member_lifecycle()

    def open_chat(self):
        member_id = self.member_choices.get(self.chat_member.get())
        if member_id and _can_use_member(self._member_by_id(member_id)):
            self.chat.open_member(member_id)
            self.render_chat()

    def open_selected_member_chat(self):
        member = self._selected_member_dict()
        if self.chat.connected and _can_use_member(member):
            self.show_page("Conversations")
            self.chat.open_member(member["member_id"])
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
        if not self.chat.connected or self._chat_target_blocked():
            self.render_chat()
            return "break"
        if self.chat.send(self.chat_composer.get("1.0", "end-1c"), self.selected_mentions()):
            self.hide_mentions()
            self.render_chat()
        else:
            self.conversation_message.set(self.chat.notice)
        return "break"

    def _chat_target_blocked(self):
        # Paging away must not reopen a known restriction. A chat peer
        # may also be a human or an ID outside the authorized directory.
        limit = self._chat_limits.get(self.chat.selected_member)
        return limit is not None and time.time_ns() >= limit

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
        self.mention_dismissed = False
        self.mention_typed_at = False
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
            # Move typing focus back before the popup is destroyed. Destroying the
            # focused list first leaves keyboard focus nowhere, so later keystrokes
            # never reach this chat or another one.
            if self.window.focus_get() == getattr(self, "mention_list", None):
                self.chat_composer.focus_set()
            self.mention_popup.destroy()
            self.mention_popup = None
        self.mention_candidates = []
        return "break"

    def dismiss_mentions(self, event=None):
        """Escape closes the picker until the composer receives another @."""
        self.mention_dismissed = True
        self.mention_typed_at = False
        return self.hide_mentions()

    def note_typed_mention(self, event):
        """KeyRelease on this Tk carries an empty character, so remember @ at press time."""
        if getattr(event, "char", "") == "@" or getattr(event, "keysym", "") == "at":
            self.mention_typed_at = True
        return None

    def hide_unfocused_mentions(self):
        if self.closed:
            return
        focused = self.window.focus_get()
        if focused not in (self.chat_composer, getattr(self, "mention_list", None)):
            self.hide_mentions()

    def update_mentions(self, event=None):
        self.selected_mentions()
        # KeyRelease reopens the picker whenever the cursor is still in an @ query.
        # Escape used to be the only key that returned early, so Shift or any other
        # key showed the list again. Stay shut until a new @ is typed.
        if event is not None and getattr(event, "keysym", "") == "Escape":
            return
        typed_at = self.mention_typed_at or (
            event is not None and (getattr(event, "char", "") == "@" or getattr(event, "keysym", "") == "at"))
        self.mention_typed_at = False
        if typed_at:
            self.mention_dismissed = False
        if event is not None and event.keysym in {"Up", "Down"} and self.mention_popup is not None:
            return
        if event is not None and self.mention_dismissed:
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
            # A separate X11 toplevel under the pointer can take focus while
            # mapping. Keep this list in the composer's existing focus scope.
            self.mention_popup = tk.Frame(self.window, background=t["ink"], padx=1, pady=1)
            self.mention_list = tk.Listbox(
                self.mention_popup, exportselection=False, height=6, width=52, takefocus=0,
                background=t["surface"], foreground=t["ink"],
                selectbackground=t["ink"], selectforeground=t["surface"],
                font=(self._font, 10), relief="flat", borderwidth=0, highlightthickness=0,
                activestyle="none",
            )
            self.mention_list.pack(fill="both", expand=True)
            self.mention_list.bind("<Button-1>", self.point_mention)
            self.mention_list.bind("<ButtonRelease-1>", self.choose_mention)
            self.mention_list.bind("<Return>", self.choose_mention)
            self.mention_list.bind("<Tab>", self.choose_mention)
            self.mention_list.bind("<Escape>", self.dismiss_mentions)
            self.mention_list.bind("<FocusIn>", self.keep_composer_focus)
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
        x = self.chat_composer.winfo_rootx() - self.window.winfo_rootx()
        y = self.chat_composer.winfo_rooty() - self.window.winfo_rooty()
        width = self.mention_list.winfo_reqwidth() + 2
        height = self.mention_list.winfo_reqheight() + 2
        left = max(0, min(x, self.window.winfo_width() - width))
        top = y - height - 4 if y >= height + 4 else y + self.chat_composer.winfo_height() + 4
        self.mention_popup.place(x=left, y=max(0, min(top, self.window.winfo_height() - height)))
        self.mention_popup.lift()

    def keep_composer_focus(self, event=None):
        """The mention list is a display. Typing and the IME stay in the composer."""
        if not self.closed:
            self.chat_composer.focus_set()

    def point_mention(self, event):
        """Highlight the clicked row without the list taking keyboard focus."""
        if self.mention_popup is None:
            return "break"
        index = self.mention_list.index(f"@{event.x},{event.y}")
        try:
            index = int(index)
        except (TypeError, ValueError):
            return "break"
        self.mention_list.selection_clear(0, "end")
        self.mention_list.selection_set(index)
        self.mention_list.activate(index)
        return "break"

    def move_mention_highlight(self, event):
        """Arrow keys move the mention highlight and leave the composer focused."""
        if self.mention_popup is None:
            return None
        if not self.mention_candidates:
            return "break"
        current = self.mention_list.curselection()
        index = current[0] if current else 0
        if index >= len(self.mention_candidates):
            index = 0
        step = -1 if event.keysym == "Up" else 1
        index = min(max(index + step, 0), len(self.mention_candidates) - 1)
        self.mention_list.selection_clear(0, "end")
        self.mention_list.selection_set(index)
        self.mention_list.activate(index)
        self.mention_list.see(index)
        return "break"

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
        self.chat_composer.focus_set()
        self.hide_mentions()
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
            if not _can_use_member(self._member_by_id(member_id)):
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
        value = repr((group, self.member_names(), self.member_choices))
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
            self.group_invitee_choices = {self.member_caption(member): member
                                          for member in self.member_choices.values() if member not in current}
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
        self.invitation_first = ttk.Button(row, text="First page / Refresh", style="Ghost.TButton",
                                           command=lambda: self.chat.invitation_page(first=True))
        self.invitation_first.pack(side="left")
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
        self.invitation_first.configure(state="normal" if enabled else "disabled")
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
        problem = _chat_problem(self.last_snapshot or {}) if self.connected else ""
        blocked = self._chat_target_blocked()
        self.conversation_message.set(problem or ("Member unavailable. Review the member's lifecycle."
                                                  if blocked else chat.notice))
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
        view = (chat.selected, chat.connected, chat.human_id, repr(chat.messages), chat.before, problem)
        if self.chat_rendered != view:
            self.chat_rendered = view
            self.chat_transcript.configure(state="normal")
            self.chat_transcript.delete("1.0", "end")
            if problem:
                self.chat_transcript.insert("end", problem, "empty")
            elif not chat.connected:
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
        can_send = enabled and chat.selected and not blocked and not chat.read_only and (chat.selected_kind != "group" or
                    (chat.group is not None and chat.group["state"] == "open"))
        self._update_member_chat_button()
        target = self._member_by_id(self.member_choices.get(self.chat_member.get()))
        self.chat_member_picker.configure(state="readonly" if enabled and self.member_choices else "disabled")
        self.chat_open_button.configure(state="normal" if enabled and _can_use_member(target) else "disabled")
        self.chat_first_button.configure(state="normal" if enabled else "disabled")
        self.chat_latest_button.configure(state="normal" if enabled and chat.selected else "disabled")
        self.chat_activity_button.configure(state="normal" if chat.connected and chat.selected_member in names else "disabled")
        self.chat_create_button.configure(state="normal" if enabled else "disabled")
        self.chat_invitations_button.configure(state="normal" if enabled else "disabled")
        self.chat_group_button.configure(state="normal" if enabled and chat.selected_kind == "group" else "disabled")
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
            self.lifecycle.set_connected(False)
            self.close_reviewer_note_dialog()
            self.render_chat()
            for row in self.member_table.get_children():
                self.member_table.set(row, "autonomy", "Unavailable")
            self.show_member_activity()
            self.render_member_lifecycle()
            self.show_resources()
            self.render_system_alerts()
            self.render_birth_queue()
            self.update_account_controls()
            self.stop_button.configure(state="disabled")
            for button in self.member_nav.values():
                button.configure(state="disabled")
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
        self.chat.set_connected(snapshot.get("conversations_available", True))
        self.lifecycle.set_connected(True)
        self._refresh_member_access(snapshot)
        self.last_snapshot = snapshot
        unavailable = ", ".join(snapshot.get("snapshot_unavailable", ()))
        self.connection.set("Connected - unavailable: " + unavailable if unavailable else
                            "Connected to Core - bounded status window" if snapshot.get("snapshot_truncated")
                            else "Connected to Core")
        members = snapshot["members"]
        page = snapshot.get("member_page", {})
        shown = len(members)
        total = snapshot.get("totals", {}).get("members", shown)
        registered = snapshot.get("registered_members")
        registered = registered if registered is not None else "unknown"
        offset = page.get("offset", 0)
        window = "ID match" if page.get("focused") else f"{offset + 1}–{offset + shown}" if shown else "0"
        notice = "Page changed or unavailable. " if page.get("failed") else ""
        if "members" in snapshot.get("snapshot_unavailable", ()):
            total = "unknown"
            self.member_summary.set("Member directory unavailable. Counts unknown.")
        else:
            self.member_summary.set(f"{notice}Showing {window} of {total} visible · {registered} registered")
        for key, enabled in (("First", offset or page.get("focused")), ("Previous", page.get("previous_cursor")),
                             ("Next", page.get("next_cursor")), ("Find ID", page.get("supported"))):
            self.member_nav[key].configure(state="normal" if enabled else "disabled")
        selected_member = self.member_table.selection()
        for row in self.member_table.get_children():
            self.member_table.delete(row)
        for member in members:
            name = member["display_name"] if member["display_name"] != "Unknown" else member["member_id"]
            cached = self.lifecycle.member_lifecycle_by_id.get(member["member_id"])
            if cached is not None:
                previous = cached.get("termination") if type(cached.get("termination")) is dict else {}
                summary = member.get("lifecycle") or {}
                if (previous.get("stage") != summary.get("termination_stage")
                        or previous.get("stage_a_id") != summary.get("stage_a_id")):
                    self.lifecycle.member_lifecycle_by_id.pop(member["member_id"])
                    cached = None
            lc = member_lifecycle_view(
                member,
                cached,
                self.lifecycle.member_disclosures_by_id.get(member["member_id"]),
                inspection=self.lifecycle.member_inspection_by_id.get(member["member_id"]),
            )
            short_badge = {
                "normal": "Normal",
                "containment_active": "B43/B49 Active",
                "stage_a": "Stage A",
                "b55_suspended": "B55 Suspended",
                "unavailable": "Unavailable",
                "expired": "Expired",
                "expiring": "Expiring soon",
                "preparing": "Preparing",
                "sealed": "Sealed",
            }.get(lc["badge"], lc["badge"])
            if lc["state_loss"]["has_alert"]:
                short_badge += " · B46"
            brain_state = member["brain_state"]
            if member.get("model_hold_reason") and brain_state not in {"running", "unknown"}:
                brain_state = "Paused"
            self.member_table.insert("", "end", iid=member["member_id"], values=(
                name, member["identity_state"], brain_state,
                member["habitat_state"],
                member.get("autonomy", {}).get("state", "unavailable").replace("_", " ").capitalize(),
                short_badge,
            ))
        if selected_member and self.member_table.exists(selected_member[0]):
            self.member_table.selection_set(selected_member[0])
        elif members:
            self.member_table.selection_set(members[0]["member_id"])
        self.show_resources()
        self.show_member_activity()
        self.render_system_alerts()
        self.render_birth_queue()
        service = snapshot["service"]
        alerts = system_alerts_view(snapshot)
        retained = alerts["retained_storage"]
        rem = alerts["reminders"]
        counts = alerts["counts"]
        retained_cap = _bytes_label(retained["capacity_bytes"])
        retained_occ = _bytes_label(retained["occupied_bytes"])
        self.connection_notice.set(account_connection_copy(snapshot))
        self.core_status.set(
            f"Service state: {service['state']}\nProcess ID: {service['pid']}\n"
            f"Service instance: {service['instance_id']}\n\n"
            f"{_chat_problem(snapshot) or 'Chat available'}\n\n"
            f"{snapshot.get('host_pressure', 'Host pressure data unavailable')}\n\n"
            f"Registered members: {registered} · Visible: {total} · Shown: {shown}\n"
            f"Observed operations: {snapshot['operation_count'] if snapshot['operation_count'] is not None else 'unknown'} · Shown: {snapshot.get('operation_window', 0)}\n"
            f"Partial: {', '.join(snapshot.get('snapshot_truncated', {})) or 'none'}\n"
            f"Unavailable: {unavailable or 'none'}\n\n"
            f"Lifecycle summary (non-private):\n"
            f"  Pending births: {counts['pending_births']} (queued: {counts['queued_births']}, submitted: {counts['submitted_births']})\n"
            f"  Terminations: Stage A {counts['stage_a']} · B55 suspended {counts['b55_suspended']} · Sealed {counts['sealed']}\n"
            f"  Active B43/B49 controls: {counts['active_controls']} · B46 state-loss members: {counts['state_loss_members']}\n"
            f"  Retained storage (B62): {retained_occ} / {retained_cap} "
            f"(obligations: {retained['obligation_count']}, alert: {retained['alert']}, pressure: {retained['pressure']})\n"
            f"  Reminder mailbox (B54): {rem['state']} (timeout clock started: {rem['timeout_clock_started']})\n\n"
            f"Recovery: {snapshot['recovery']['state']}\n{snapshot['recovery']['summary']}\n\n"
            f"{connections_summary_label(snapshot)}\n\n"
            "Manage model connections and link the Codex CLI under Accounts.\n"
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
        previous_choices = self.member_choices
        self.member_choices = {f"{member['display_name']} ({member['member_id'][:8]})": member["member_id"]
                               for member in members if _can_use_member(member)}
        for picker, selection in ((self.member_picker, self.binding_member), (self.chat_member_picker, self.chat_member)):
            picker.configure(values=list(self.member_choices))
            # Never redirect a pending choice to a different member on refresh.
            prior = previous_choices.get(selection.get())
            selected_label = next((key for key, value in self.member_choices.items() if value == prior), "")
            selection.set(selected_label if previous_choices else next(iter(self.member_choices), ""))
        self.render_chat()
        self.show_binding()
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
                "Provider authorization: Unknown\nMachine capacity: Unknown")
            return
        supply, occupancy = resources["supply"], resources["occupancy"]
        lines = autonomy + ["Local execution", ""]
        capacity = resources.get("capacity")
        if capacity and capacity["usable_slots"] is not None and capacity["available_slots"] is not None:
            lines.append(f"Available workers: {capacity['available_slots']} of {capacity['usable_slots']}")
            if capacity["limits"]:
                lines.append("Limited by: " + ", ".join(capacity["limits"]))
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
        accounts = (self.last_snapshot or {}).get("accounts", [])
        by_route = {(item["account_id"], item["account_ref"]): item for item in accounts}
        for observation in sorted(resources["observations"], key=lambda item: not item["renewal_due"]):
            account = by_route.get((observation["route_id"], observation["account_ref"]), {})
            name = account.get("alias", observation["account_ref"])
            lines.extend([name, f"Provider availability: {observation['availability']}",
                f"Authorization: {observation['authorization']}",
                f"Observation source: {observation['source']}",
                "Observation age: " + elapsed_label(observation['observed_at_ns']),
                "Valid until: " + (chat_time_label(observation["expires_at_ns"])
                                  if observation.get("expires_at_ns") else "Unknown")])
            if observation.get("admission_reason"):
                lines.append("On hold. " + observation["admission_reason"].replace("_", " ").capitalize() + ".")
            if account.get("renewal"):
                lines.append(account["renewal"])
            if observation.get("renewal_due"):
                lines.append("Renewal due. New subscription requests require current evidence.")
            lines.append("")
        if not resources["observations"]:
            lines.extend(["Provider authorization: Unknown", "No supported provider observation is available.", ""])
        if resources.get("truncated"):
            lines.append("Use a scoped member read for missing resource details.")
            for key, counts in resources.get("snapshot_truncated", {}).items():
                lines.append(f"{key.title()} shown {counts.get('returned', '?')} of {counts.get('available', '?')}"
                             f" (source window {counts.get('available_in_window', '?')})")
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
        if autonomy.get("next_check_ns") is not None:
            lines.append("Next selection check: " + chat_time_label(autonomy["next_check_ns"]))
        if autonomy["reason"]:
            lines.append("Reason: " + autonomy["reason"].replace("_", " "))
        rest = {"member_rest": "The member chose to rest.",
                "default_rest": "Resting by default.",
                "waiting_for_member_rule": "Waiting for the member's wake rule."}
        offline = {"habitat_not_started": "QEMU has not started.",
                   "habitat_stopped": "QEMU is offline.",
                   "habitat_runtime_unverified": "QEMU runtime could not be verified.",
                   "habitat_unavailable": "No prepared QEMU is available."}
        if autonomy.get("rest_reason") in rest:
            lines.append(rest[autonomy["rest_reason"]])
        if autonomy.get("habitat_reason") in offline:
            lines.append(offline[autonomy["habitat_reason"]])
        if self.connected:
            for title, observation in (("Startup wake", autonomy.get("startup_wake")),
                                       ("Recovery decision", member.get("restart_recovery"))):
                if observation:
                    detail = " · " + observation["reason"].replace("_", " ") if observation["reason"] else ""
                    lines.append(title + " · " + observation["state"].replace("_", " ") + detail)
        if self.connected and member.get("model_hold_reason"):
            lines.append("Model paused · " + member["model_hold_reason"].replace("_", " "))
        self.autonomy_notice.set("\n".join(lines))
        self.render_member_lifecycle()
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
        enabled = (self.connected and self.actions is not None and self.pending_stop is None
                   and self.activity_target is not None and self.activity_target["stop_state"] == "none")
        self.stop_button.configure(state="normal" if enabled else "disabled")

    # --- Top non-private system alerts ---

    def render_system_alerts(self):
        t = _THEME
        if not self.last_snapshot:
            self.system_alerts_var.set(
                "Core disconnected: lifecycle alerts unavailable." if not self.connected
                else "Waiting for Core lifecycle summary."
            )
            self.system_alerts_frame.configure(background=t["sand_bg"], highlightbackground=t["border"])
            self._system_alerts_label.configure(background=t["sand_bg"], foreground=t["text_secondary"])
            self._system_alerts_bar.configure(background=t["violet"])
            return
        alerts = system_alerts_view(self.last_snapshot)
        self.system_alerts_var.set(alerts["banner_text"])
        if alerts["has_critical"]:
            bg, fg, bar, border = t["danger_bg"], t["danger"], t["danger"], t["danger_border"]
        elif alerts["has_warnings"]:
            bg, fg, bar, border = t["status_warn_bg"], t["status_warn_fg"], t["status_warn"], t["ink"]
        else:
            bg, fg, bar, border = t["sand_bg"], t["ink"], t["violet"], t["border"]
        self.system_alerts_frame.configure(background=bg, highlightbackground=border)
        self._system_alerts_label.configure(background=bg, foreground=fg)
        self._system_alerts_bar.configure(background=bar)

    # --- Birth queue panel (B56-B61) ---

    def _current_birth_queue_view(self):
        status_overlay = {
            "requests_by_id": self.lifecycle.birth_status_override,
            "events_by_request": self.lifecycle.birth_events_by_request,
        }
        return birth_queue_view(self.last_snapshot, status_overlay)

    def reset_birth_form_id(self):
        self.lifecycle.reset_birth_draft()
        self.lifecycle.clear_birth_draft = False
        self.birth_request_id_var.set(self.lifecycle.draft_request_id)
        self.birth_notice_var.set("Generated fresh Request ID for a new birth request.")

    def clear_birth_form(self):
        self.birth_display_name_var.set("")
        self.birth_initial_note_text.delete("1.0", "end")
        self.birth_reviewer_note_text.delete("1.0", "end")

    def submit_birth_form(self):
        display_name = self.birth_display_name_var.get()
        initial_note = self.birth_initial_note_text.get("1.0", "end-1c")
        reviewer_note = self.birth_reviewer_note_text.get("1.0", "end-1c")
        self.lifecycle.submit_birth(
            display_name=display_name,
            initial_note=initial_note,
            reviewer_note=reviewer_note,
        )
        self.render_birth_queue()

    def _selected_birth_id(self):
        selection = self.birth_table.selection()
        return selection[0] if selection else None

    def render_birth_queue(self):
        self.birth_request_id_var.set(self.lifecycle.draft_request_id)
        self.birth_notice_var.set(self.lifecycle.birth_notice)
        if self.lifecycle.clear_birth_draft:
            self.clear_birth_form()
            self.lifecycle.clear_birth_draft = False
        can_submit = self.connected and self.lifecycle.actions is not None and not self.lifecycle.inflight
        self.birth_submit_button.configure(state="normal" if can_submit else "disabled")

        view = self._current_birth_queue_view()
        counts = view["counts"]
        mailbox_note = ("Mailbox configured" if view["mailbox_configured"]
                        else "Mailbox unconfigured (B54 paused — no 7-day timeout clock)")
        trunc_note = " · bounded snapshot window" if view["truncated"] else ""
        self.birth_queue_summary_var.set(
            f"Total: {counts['total']} · Queued: {counts['queued']} · Submitted: {counts['submitted']} · "
            f"Committed: {counts['committed']} · Withdrawn: {counts['withdrawn']} · Rejected: {counts['rejected']} · "
            f"{mailbox_note}{trunc_note}"
        )
        selected = self._selected_birth_id()
        for row in self.birth_table.get_children():
            self.birth_table.delete(row)
        self.birth_items_by_id = {}
        for item in view["requests"]:
            req_id = item["request_id"]
            self.birth_items_by_id[req_id] = item
            note_flags = []
            if item["initial_note_present"]:
                note_flags.append("Init(wiped)" if item["initial_note_discarded"] else "Init")
            if item["reviewer_note_present"]:
                note_flags.append("Rev(deleted)" if item["reviewer_note_discarded"] else "Rev")
            notes_col = " · ".join(note_flags) if note_flags else "None"
            state_col = item["state_label"]
            if item["queue_position"] is not None:
                state_col = f"#{item['queue_position']} {state_col}"
            self.birth_table.insert("", "end", iid=req_id, values=(
                req_id[:10],
                state_col,
                item["display_name"] or "(omitted)",
                notes_col,
                item["reminder_label"] or "—",
                "Yes" if item["fallback_used"] else "No",
            ))
        if selected and self.birth_table.exists(selected):
            self.birth_table.selection_set(selected)
        elif view["requests"]:
            self.birth_table.selection_set(view["requests"][0]["request_id"])
        self.render_selected_birth_detail()
        self.render_reviewer_note_dialog()

    def render_selected_birth_detail(self):
        req_id = self._selected_birth_id()
        item = self.birth_items_by_id.get(req_id) if req_id else None
        can_act = self.connected and self.lifecycle.actions is not None and not self.lifecycle.inflight
        if item is None:
            self.birth_detail_var.set("No birth request selected.")
            self.birth_stage_log.configure(state="normal")
            self.birth_stage_log.delete("1.0", "end")
            self.birth_stage_log.insert("end", "No stage log selected.")
            self.birth_stage_log.configure(state="disabled")
            for btn in self.birth_buttons.values():
                btn.configure(state="disabled")
            return

        state = item["state"]
        lines = [
            f"Request ID: {item['request_id']}   ·   State: {item['state_label']}"
            + (f" (Queue #{item['queue_position']})" if item["queue_position"] is not None else ""),
            f"Display name: {item['display_name'] or '(omitted)'}   ·   Requester: {item['requester'] or 'Unknown'}"
            + (f"   ·   Approver: {item['approver']}" if item["approver"] else ""),
            f"Initial note: {'attached' if item['initial_note_present'] else 'none'}"
            + (" (discarded/moved)" if item["initial_note_discarded"] else "")
            + f"   ·   Reviewer note: {'attached' if item['reviewer_note_present'] else 'none'}"
            + (" (deleted)" if item["reviewer_note_discarded"] else " (on-demand read only)" if item["reviewer_note_present"] else ""),
        ]
        if item["reminder_label"]:
            lines.append("Reminder / clock: " + item["reminder_label"])
        if item["fallback_used"]:
            lines.append("Decision fallback: deterministic rule-based fallback used.")
        if item["member_id"]:
            lines.append(
                f"Committed member ID: {item['member_id']}   ·   "
                f"Birth application closed (B38): {'Yes' if item['creator_rights_ended'] else 'No'}"
            )
        if item["terminal_reason"]:
            lines.append("Terminal reason: " + item["terminal_reason"].replace("_", " "))
        self.birth_detail_var.set("\n".join(lines))

        self.birth_stage_log.configure(state="normal")
        self.birth_stage_log.delete("1.0", "end")
        self.birth_stage_log.insert("end", item["stage_log_summary"])
        self.birth_stage_log.configure(state="disabled")

        queue_len = sum(1 for entry in self.birth_items_by_id.values() if entry["state"] == "queued")
        in_progress = state in {"submitted", "queued"}
        terminal = state in {"committed", "withdrawn", "rejected"}
        states = {
            "hardware": self.connected and state == "committed" and _can_use_member(self._member_by_id(item["member_id"])),
            "precheck": can_act and state == "submitted",
            "approve": can_act and state == "queued",
            "reorder": can_act and state == "queued" and queue_len >= 2,
            "clock_stop": can_act and state == "queued",
            "withdraw": can_act and in_progress,
            "reject": can_act and in_progress,
            "view_note": can_act and item["reviewer_note_readable"],
            "delete_note": can_act and state == "committed" and item["reviewer_note_readable"],
            "delete_record": can_act and terminal,
            "refresh": can_act,
        }
        for key, enabled in states.items():
            self.birth_buttons[key].configure(state="normal" if enabled else "disabled")

    def refresh_selected_birth_detail(self):
        req_id = self._selected_birth_id()
        if req_id:
            self.lifecycle.fetch_birth_detail(req_id)
            self.render_birth_queue()

    def precheck_selected_birth(self):
        req_id = self._selected_birth_id()
        if req_id:
            self.lifecycle.precheck_birth(req_id)
            self.render_birth_queue()

    def approve_selected_birth(self):
        from tkinter import messagebox
        req_id = self._selected_birth_id()
        if not req_id:
            return
        if not messagebox.askyesno(
            "Confirm final birth commit",
            "Commit this birth request now?\n\n"
            "• A new member identity will be created under the default v1 baseline.\n"
            "• Approval ends the application (B38). The creator keeps model, task and VM controls.\n"
            "• This action cannot be undone.",
            parent=self.window,
        ):
            return
        self.lifecycle.approve_birth(req_id)
        self.render_birth_queue()

    def withdraw_selected_birth(self):
        from tkinter import messagebox
        req_id = self._selected_birth_id()
        if not req_id:
            return
        if not messagebox.askyesno(
            "Withdraw birth request",
            "Withdraw this uncommitted birth request (human_cancelled)?\n"
            "Attached private notes will be zero-wiped immediately.",
            parent=self.window,
        ):
            return
        self.lifecycle.withdraw_birth(req_id)
        self.render_birth_queue()

    def reject_selected_birth(self):
        from tkinter import simpledialog
        req_id = self._selected_birth_id()
        if not req_id:
            return
        reason = simpledialog.askstring(
            "Reject birth request",
            "Normalized rejection reason (lowercase letters, digits, underscores):",
            initialvalue="human_rejected",
            parent=self.window,
        )
        if reason is None:
            return
        self.lifecycle.reject_birth(req_id, reason=reason)
        self.render_birth_queue()

    def stop_selected_birth_clock(self):
        req_id = self._selected_birth_id()
        if req_id:
            self.lifecycle.stop_birth_clock(req_id)
            self.render_birth_queue()

    def reorder_selected_birth(self):
        req_id = self._selected_birth_id()
        if req_id:
            self.lifecycle.reorder_birth(req_id)
            self.render_birth_queue()

    def open_selected_reviewer_note(self):
        import tkinter as tk
        from tkinter import ttk
        req_id = self._selected_birth_id()
        if not req_id:
            return
        self.close_reviewer_note_dialog()
        if not self.lifecycle.open_reviewer_note(req_id):
            self.render_birth_queue()
            return
        t = _THEME
        win = tk.Toplevel(self.window)
        win.title("Human-only reviewer note (ephemeral)")
        win.geometry("560x320")
        win.configure(background=t["canvas_bg"])
        win.transient(self.window)
        win.protocol("WM_DELETE_WINDOW", self.close_reviewer_note_dialog)
        win.bind("<Escape>", lambda event: self.close_reviewer_note_dialog())
        frame = tk.Frame(win, background=t["canvas_bg"], padx=16, pady=14)
        frame.pack(fill="both", expand=True)
        self.reviewer_note_status_var = tk.StringVar(value=self.lifecycle.reviewer_note_status)
        status_lbl = tk.Label(frame, textvariable=self.reviewer_note_status_var,
                              background=t["sand_bg"], foreground=t["ink"],
                              font=(self._mono, 8, "bold"), justify="left", anchor="w",
                              padx=10, pady=7, highlightbackground=t["ink"], highlightthickness=1)
        status_lbl.pack(fill="x", pady=(0, 10))
        _bind_wraplength(status_lbl, pad=20, minimum=260)
        text = tk.Text(
            frame, wrap="word", state="disabled", height=8,
            background=t["surface"], foreground=t["ink"], font=(self._font, 10),
            highlightbackground=t["ink"], highlightthickness=1, relief="flat", padx=10, pady=8,
        )
        text.pack(fill="both", expand=True, pady=(0, 10))
        ttk.Button(frame, text="Close & wipe from memory", style="Primary.TButton",
                   command=self.close_reviewer_note_dialog).pack(side="right")
        self.reviewer_note_window = win
        self.reviewer_note_text_widget = text
        self.render_reviewer_note_dialog()

    def render_reviewer_note_dialog(self):
        if self.reviewer_note_window is None or not self.reviewer_note_window.winfo_exists():
            return
        if self.reviewer_note_status_var is not None:
            self.reviewer_note_status_var.set(self.lifecycle.reviewer_note_status)
        if self.reviewer_note_text_widget is not None:
            self.reviewer_note_text_widget.configure(state="normal")
            self.reviewer_note_text_widget.delete("1.0", "end")
            if self.lifecycle.reviewer_note_text is not None:
                self.reviewer_note_text_widget.insert("end", self.lifecycle.reviewer_note_text)
            self.reviewer_note_text_widget.configure(state="disabled")

    def close_reviewer_note_dialog(self):
        self.lifecycle.close_reviewer_note()
        if self.reviewer_note_text_widget is not None:
            try:
                self.reviewer_note_text_widget.configure(state="normal")
                self.reviewer_note_text_widget.delete("1.0", "end")
                self.reviewer_note_text_widget.configure(state="disabled")
            except Exception:
                pass
            self.reviewer_note_text_widget = None
        if self.reviewer_note_window is not None:
            try:
                if self.reviewer_note_window.winfo_exists():
                    self.reviewer_note_window.destroy()
            except Exception:
                pass
            self.reviewer_note_window = None
        self.reviewer_note_status_var = None

    def delete_selected_reviewer_note(self):
        from tkinter import messagebox
        req_id = self._selected_birth_id()
        if not req_id:
            return
        if not messagebox.askyesno(
            "Delete human-only reviewer note",
            "Permanently delete the human-only reviewer note for this committed birth request?",
            parent=self.window,
        ):
            return
        self.close_reviewer_note_dialog()
        self.lifecycle.delete_birth_reviewer_note(req_id)
        self.render_birth_queue()

    def delete_selected_birth_record(self):
        from tkinter import messagebox
        req_id = self._selected_birth_id()
        if not req_id:
            return
        if not messagebox.askyesno(
            "Delete non-private birth record",
            "Delete this completed non-private birth workflow record and its stage log?\n"
            "This does not affect any committed member identity.",
            parent=self.window,
        ):
            return
        self.close_reviewer_note_dialog()
        self.lifecycle.delete_birth_record(req_id)
        self.render_birth_queue()

    # --- Member lifecycle controls & B46 state-loss panel ---

    def _refresh_member_access(self, snapshot):
        current = {row["member_id"]: row for row in snapshot["members"]}
        for previous in (self.last_snapshot or {}).get("members", []):
            member_id = previous["member_id"]
            row = current.get(member_id, {})
            if any(previous.get(key) != row.get(key)
                   for key in ("identity_state", "availability", "lifecycle", "unavailable")):
                self.lifecycle.member_lifecycle_by_id.pop(member_id, None)
                self.lifecycle.member_inspection_by_id.pop(member_id, None)
                self.lifecycle.member_disclosures_by_id.pop(member_id, None)
        for member_id, member in current.items():
            if not _can_use_member(member):
                self._chat_limits[member_id] = 0
            elif member.get("retention_until_ns") is not None:
                self._chat_limits[member_id] = member["retention_until_ns"]
            else:
                self._chat_limits.pop(member_id, None)
        for member_id, console in list(self.hardware_consoles.items()):
            if member_id in current and not _can_use_member(current[member_id]) and not console.pending:
                if console.window.winfo_exists():
                    console.close()
                del self.hardware_consoles[member_id]

    def _selected_member_dict(self):
        selection = self.member_table.selection()
        return self._member_by_id(selection[0]) if selection else None

    def _member_by_id(self, member_id):
        return next((item for item in (self.last_snapshot or {}).get("members", [])
                     if item["member_id"] == member_id), None)

    def _update_member_chat_button(self):
        enabled = (self.chat.connected and self.chat.actions is not None and not self.chat.pending
                   and _can_use_member(self._selected_member_dict()))
        self.member_chat_button.configure(state="normal" if enabled else "disabled")

    def open_maintenance(self):
        """A service started by the operator must outlive the read-only desktop."""
        from tkinter import messagebox
        try:
            child = subprocess.Popen([sys.executable, "-I", "-B", str(ROOT / "tools" / "reef_maintenance.py"),
                                      "--root", str(self.poller.root)], start_new_session=True)
        except OSError:
            messagebox.showerror("Linux maintenance", "Unable to open the local console.", parent=self.window)
            return
        threading.Thread(target=child.wait, daemon=True).start()

    def open_hardware(self, *, birth=False):
        from reef.core import CoreServiceClient
        from tools.reef_habitat_console import HabitatConsole

        selected = self.birth_items_by_id.get(self._selected_birth_id()) if birth else self._selected_member_dict()
        member_id = (selected or {}).get("member_id")
        if not self.connected or not member_id:
            return
        current = self._member_by_id(member_id)
        if not _can_use_member(current):
            return
        console = self.hardware_consoles.get(member_id)
        if console is not None and console.window.winfo_exists():
            console.window.lift()
            return
        actions = AccountActions(self.poller.root, client_factory=lambda root: CoreServiceClient(root, timeout_seconds=30))
        self.hardware_consoles[member_id] = HabitatConsole(
            self.window, member_id, actions, theme=_THEME, font=self._font, mono=self._mono)

    def render_member_lifecycle(self):
        t = _THEME
        self._displayed_stage_a = None
        self.lifecycle_notice_var.set(self.lifecycle.lifecycle_notice)
        member = self._selected_member_dict()
        self._update_member_chat_button()
        self.hardware_button.configure(state="normal" if self.connected and _can_use_member(member) else "disabled")
        can_act = self.connected and self.lifecycle.actions is not None and not self.lifecycle.inflight
        if member is None:
            self.member_lifecycle_badge.set("Lifecycle: Select a member to inspect controls and B46 disclosures.")
            self._member_badge_bar.configure(background=t["sand_bg"])
            self._member_badge_label.configure(background=t["sand_bg"], foreground=t["ink"])
            self.lifecycle_status_detail.set("No member selected.")
            self.termination_detail_var.set("No member selected.")
            self.verification_record_var.set("No sealed verification record.")
            self.state_loss_summary_var.set("No member selected.")
            for btn in (
                self.lifecycle_refresh_button, self.apply_control_button,
                self.stage_a_button, self.stage_b_button, self.term_withdraw_button,
                self.term_clock_stop_button, self.deletion_authorize_button,
                self.deletion_schedule_button, self.inspect_state_button,
                self.continue_state_loss_button,
            ):
                btn.configure(state="disabled")
            return

        member_id = member["member_id"]
        view = member_lifecycle_view(
            member,
            self.lifecycle.member_lifecycle_by_id.get(member_id),
            self.lifecycle.member_disclosures_by_id.get(member_id),
            inspection=self.lifecycle.member_inspection_by_id.get(member_id),
        )
        badge_line = f"Control state: {view['badge_label']}"
        if view["state_loss"]["has_alert"]:
            badge_line += f"   ·   B46: {view['state_loss']['continuation_state']} ({view['state_loss']['disclosure_count']} disclosure(s))"
        self.member_lifecycle_badge.set(badge_line)
        if view["severity"] == "danger":
            bg, fg = t["danger_bg"], t["danger"]
        elif view["severity"] == "warn" or view["state_loss"]["has_alert"]:
            bg, fg = t["status_warn_bg"], t["status_warn_fg"]
        else:
            bg, fg = t["sand_bg"], t["ink"]
        self._member_badge_bar.configure(background=bg)
        self._member_badge_label.configure(background=bg, foreground=fg)

        ctrl_lines = [
            f"Badge: {view['badge_label']}   ·   Admissions closed: "
            f"{'Unknown' if view['admissions_closed'] is None else 'Yes' if view['admissions_closed'] else 'No'}",
        ]
        if view["advice"]:
            ctrl_lines.append(view["advice"])
        if member.get("unavailable"):
            ctrl_lines.append("Missing details: " + ", ".join(member["unavailable"]))
        if view["suspension"] is not None:
            ctrl_lines.append(view["suspension"]["summary"])
        if view["active_controls"]:
            ctrl_lines.append("Active timed B43/B49 controls:")
            for ctrl in view["active_controls"]:
                ctrl_lines.append(
                    f"  • {ctrl['action']} ({ctrl['actor_kind'] or 'human'}) — scope: {ctrl['scope']} · "
                    f"reason: {ctrl['reason'] or 'n/a'} · expires: {ctrl['expires_at_label']}"
                )
        elif view["active_control_count"] > 0:
            ctrl_lines.append(
                f"{view['active_control_count']} active timed B43/B49 control(s) reported in snapshot "
                "(select Refresh lifecycle for full reason/scope/expiry)."
            )
        elif "lifecycle" not in member.get("unavailable", ()):
            ctrl_lines.append("No active timed B43/B49 containment controls.")
        self.lifecycle_status_detail.set("\n".join(ctrl_lines))

        term = view["termination"]
        stage = term["stage"]
        term_lines = [f"Termination stage: {stage}"]
        if stage == "stage_a":
            if term["stage_a_id"]:
                self._displayed_stage_a = (member_id, term["stage_a_id"])
                term_lines.append("Stage A ID: " + term["stage_a_id"])
            else:
                term_lines.append("Stage A ID unavailable. Refresh lifecycle before continuing.")
            if term["stage_a_at_ns"] is not None:
                term_lines.append("Stage A started: " + chat_time_label(term["stage_a_at_ns"]))
            term_lines.append("Reminder / clock: " + term["reminder"]["label"])
            term_lines.append("Stage A freezes new wakes & authorizations immediately (no waiting period). "
                              "Withdraw is available only before Stage B.")
        elif stage == "withdrawn":
            term_lines.append("Previous Stage A was withdrawn (" + (term["withdrawal_reason"] or "manual") + ").")
        elif stage == "sealed":
            term_lines.append("Member is permanently sealed (B17 irreversible; default indefinite seal B50).")
        elif "lifecycle" in member.get("unavailable", ()):
            term_lines = ["Termination status unavailable. Refresh lifecycle before continuing."]
        else:
            term_lines.append("No termination in progress. Stage A immediately freezes new wakes and authorizations.")
        self.termination_detail_var.set("\n".join(term_lines))

        verif = term["verification_record"]
        retained = system_alerts_view(self.last_snapshot)["retained_storage"]
        if verif["present"]:
            verif_text = (
                verif["summary"]
                + f"\nRetained storage (B62): {_bytes_label(retained['occupied_bytes'])} / "
                f"{_bytes_label(retained['capacity_bytes'])} (obligations: {retained['obligation_count']})\n"
                f"Deletion status: {view['deletion_summary']}"
            )
        else:
            verif_text = (
                "Minimal non-private termination verification record appears after Stage B seal.\n"
                f"Deletion status: {view['deletion_summary']}"
            )
        self.verification_record_var.set(verif_text)

        sl = view["state_loss"]
        sl_lines = [sl["summary"]]
        if sl["loss_detected_now"] and sl["live_what_lost"]:
            sl_lines.append("Live inspection findings:")
            for item in sl["live_what_lost"]:
                sl_lines.append(f"  • Lost: {item['store']} ({item['condition']}: {item['reason'] or 'unavailable'})")
        if sl["disclosures"]:
            sl_lines.append("Recorded B46 non-private disclosures:")
            for disc in sl["disclosures"]:
                sl_lines.append(
                    f"  • What lost: {disc['what_lost_label']}\n"
                    f"    Detected at: {disc['detected_at']}\n"
                    f"    Continued from: {disc['continued_from_label']}"
                )
        elif sl["disclosure_count"] > 0:
            sl_lines.append(
                f"{sl['disclosure_count']} disclosure(s) recorded in Core "
                "(select Refresh lifecycle or Inspect private state for full details)."
            )
        self.state_loss_summary_var.set("\n".join(sl_lines))
        sl_bg = t["status_warn_bg"] if sl["has_alert"] and not sl["b17_sealed"] else t["surface"]
        self._state_loss_card.configure(
            background=sl_bg,
            highlightbackground=t["danger_border"] if sl["b17_sealed"] else t["ink"],
        )
        self._state_loss_label.configure(background=sl_bg)
        self._state_loss_actions.configure(background=sl_bg)

        is_sealed = sl["b17_sealed"]
        self.lifecycle_refresh_button.configure(state="normal" if can_act else "disabled")
        registered = member["identity_state"] == "registered" and not is_sealed
        self.apply_control_button.configure(
            state="normal" if self.lifecycle.can_issue_control and registered else "disabled")
        self.stage_a_button.configure(state="normal" if can_act and registered and stage != "stage_a"
                                      and view["admissions_closed"] is not None else "disabled")
        for button in (self.stage_b_button, self.term_withdraw_button, self.term_clock_stop_button):
            button.configure(state="normal" if can_act and registered and self._displayed_stage_a else "disabled")
        self.deletion_authorize_button.configure(state="normal" if can_act and stage == "sealed" else "disabled")
        self.deletion_schedule_button.configure(state="normal" if can_act and stage == "sealed" else "disabled")
        self.inspect_state_button.configure(state="normal" if can_act else "disabled")
        if is_sealed:
            self.continue_state_loss_button.pack_forget()
            self.continue_state_loss_button.configure(state="disabled")
        else:
            if not self.continue_state_loss_button.winfo_manager():
                self.continue_state_loss_button.pack(side="left")
            self.continue_state_loss_button.configure(
                state="normal" if can_act and _can_use_member(member) and sl["continuation_permitted"] else "disabled"
            )

    def refresh_selected_lifecycle(self):
        member = self._selected_member_dict()
        if member:
            self.lifecycle.fetch_member_lifecycle(member["member_id"])
            self.render_member_lifecycle()

    def apply_member_control(self):
        member = self._selected_member_dict()
        if not member:
            return
        try:
            minutes = int(self.control_minutes_var.get().strip())
            if minutes <= 0:
                raise ValueError
        except ValueError:
            self.lifecycle.lifecycle_notice = "Enter a positive integer number of minutes for containment expiry."
            self.render_member_lifecycle()
            return
        expires_at_ns = time.time_ns() + minutes * 60 * 1_000_000_000
        self.lifecycle.issue_control(
            member["member_id"],
            control_action=self.control_action_var.get(),
            reason=self.control_reason_var.get(),
            scope=self.control_scope_var.get(),
            expires_at_ns=expires_at_ns,
        )
        self.render_member_lifecycle()

    def start_termination_stage_a(self):
        from tkinter import messagebox
        member = self._selected_member_dict()
        if not member:
            return
        if not messagebox.askyesno(
            "Confirm Termination Stage A",
            f"Start Termination Stage A for {member['display_name']}?\n\n"
            "• New wakes, authorizations, and routine admissions freeze immediately (no waiting period).\n"
            "• Stage A can still be withdrawn before Stage B is confirmed.",
            parent=self.window,
        ):
            return
        self.lifecycle.termination_stage_a(member["member_id"])
        self.render_member_lifecycle()

    def _selected_stage_a(self):
        # Tk can process snapshot updates while a confirmation dialog is open.
        member = self._selected_member_dict()
        if member and self._displayed_stage_a and self._displayed_stage_a[0] == member["member_id"]:
            return member, self._displayed_stage_a[1]
        return None, None

    def confirm_termination_stage_b(self):
        from tkinter import messagebox
        member, stage_a_id = self._selected_stage_a()
        if not member:
            return
        if not messagebox.askyesno(
            "FINAL CONFIRMATION: Termination Stage B",
            f"Permanently commit Termination Stage B for {member['display_name']}?\n"
            f"Stage A ID: {stage_a_id}\n\n"
            "• B17: Termination is permanent and irreversible. This member can NEVER be revived.\n"
            "• B50: Data is sealed indefinitely by default (no automatic deletion).\n"
            "• Termination decided is recorded separately from execution confirmed stopped.",
            parent=self.window,
        ):
            return
        self.lifecycle.termination_stage_b(member["member_id"], stage_a_id=stage_a_id)
        self.render_member_lifecycle()

    def withdraw_termination(self):
        from tkinter import messagebox
        member, stage_a_id = self._selected_stage_a()
        if not member:
            return
        if not messagebox.askyesno(
            "Withdraw Termination Stage A",
            f"Withdraw Stage-A termination for {member['display_name']}?\n"
            f"Stage A ID: {stage_a_id}\n\n"
            "This is only available before Stage B is committed.",
            parent=self.window,
        ):
            return
        self.lifecycle.termination_withdraw(member["member_id"], stage_a_id=stage_a_id)
        self.render_member_lifecycle()

    def stop_termination_clock(self):
        member, stage_a_id = self._selected_stage_a()
        if member:
            self.lifecycle.termination_clock_stop(member["member_id"], stage_a_id=stage_a_id)
            self.render_member_lifecycle()

    def authorize_member_deletion(self):
        from tkinter import messagebox
        member = self._selected_member_dict()
        if not member:
            return
        scope = self.deletion_scope_var.get().strip() or "sealed_member"
        if not messagebox.askyesno(
            "Confirm deletion authorization",
            f"Authorize deletion scope '{scope}' for sealed member {member['display_name']}?\n\n"
            "• Authorization records explicit human consent for that scope only.\n"
            "• No bytes are automatically deleted by this action.",
            parent=self.window,
        ):
            return
        self.lifecycle.deletion_authorize(member["member_id"], scope=scope)
        self.render_member_lifecycle()

    def schedule_member_deletion(self):
        from tkinter import messagebox
        member = self._selected_member_dict()
        if not member:
            return
        scope = self.deletion_scope_var.get().strip() or "sealed_member"
        if not messagebox.askyesno(
            "Confirm deletion scheduling",
            f"Schedule deletion for already-authorized scope '{scope}' on {member['display_name']}?\n\n"
            "• Scheduling records the plan only; there is no automatic byte deletion.",
            parent=self.window,
        ):
            return
        self.lifecycle.deletion_schedule(member["member_id"], scope=scope)
        self.render_member_lifecycle()

    def inspect_selected_private_state(self):
        member = self._selected_member_dict()
        if member:
            self.lifecycle.inspect_private_state(member["member_id"])
            self.render_member_lifecycle()

    def continue_selected_state_loss(self):
        from tkinter import messagebox
        member = self._selected_member_dict()
        if not member:
            return
        view = member_lifecycle_view(
            member,
            self.lifecycle.member_lifecycle_by_id.get(member["member_id"]),
            self.lifecycle.member_disclosures_by_id.get(member["member_id"]),
            inspection=self.lifecycle.member_inspection_by_id.get(member["member_id"]),
        )
        if view["state_loss"]["b17_sealed"]:
            self.lifecycle.lifecycle_notice = "B17 sealed member cannot be continued or revived."
            self.render_member_lifecycle()
            return
        if not messagebox.askyesno(
            "Continue member after private-state loss (B46)",
            f"Continue {member['display_name']} with the exact same member identity?\n\n"
            "• B46: Same identity continues (not termination, not a fresh birth).\n"
            "• Private state is not reconstructed; a non-private disclosure is recorded.",
            parent=self.window,
        ):
            return
        self.lifecycle.continue_after_state_loss(member["member_id"], is_sealed=False)
        self.render_member_lifecycle()

    @property
    def pending_lookup(self):
        if self._account_lookup and self._stop_lookup == self._last_lookup:
            return self._account_lookup
        return self._stop_lookup or self._account_lookup

    def stop_activity(self):
        # Use the activity already displayed. Do not replace it with a current
        # server-side "latest activity" if the selection or reply has gone stale.
        if not self.connected or self.actions is None or self.pending_stop or self.activity_target is None:
            return
        arguments = {"member_id": self.activity_target["member_id"],
                     "operation_id": new_activity_operation_id(self.last_snapshot),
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
            self._stop_lookup = self.pending_stop = None
        elif action != "lookup" and reply.get("status") == "rejected":
            self.activity_notice.set("Stop refused: " + label(reply.get("reason")))
            self._stop_lookup = self.pending_stop = None
        else:
            self._stop_lookup = pending["operation_id"]
            self.activity_notice.set("Inspecting the original stop command; no replacement command will be sent.")
        self.update_account_controls()
        self.poller.refresh()

    def select_account(self):
        account = self.selected_account()
        current = next((item for item in (self.last_snapshot or {}).get("accounts", [])
                        if item["account_id"] == account), {})
        check = current.get("subscription", {})
        if current.get("provider", "OpenAI") != "OpenAI":
            message = "Use Authorization Center to manage this provider's CLI login."
        elif check.get("eligible"):
            message = "Codex CLI verified. Core checks the member's model and reasoning effort at binding."
        elif check.get("reason") == "codex_relink_required":
            message = "This sign-in is retired. Register a Codex account and rebind the member."
        else:
            message = "Run codex login in this registration's Codex home as the Core user, then choose Link Codex CLI."
            if check.get("reason"):
                message += "  " + check["reason"]
        if current.get("state") == "verified" and current.get("renewal"):
            message += "  " + current["renewal"]
        self.login_message.set(message)
        self.update_account_controls()

    def update_account_controls(self):
        can_mutate = self.connected and self.actions is not None and self.pending_lookup is None
        selected = self.selected_account()
        current = next((item for item in (self.last_snapshot or {}).get("accounts", [])
                        if item["account_id"] == selected), {})
        check = current.get("subscription", {})
        active = can_mutate and selected and check.get("reason") != "codex_relink_required"
        for button, enabled in ((self.register_button, can_mutate),
                                (self.verify_account_button, active and current.get("provider", "OpenAI") == "OpenAI"),
                                (self.refresh_account_button, active),
                (self.bind_button, active and self.binding_member.get() in self.member_choices and check.get("eligible", True))):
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

    def maintain_account(self, action):
        account = self.selected_account()
        if not account or self.pending_lookup:
            return
        if self.submit_account(action, account_id=account, operation_id=uuid4().hex):
            self.account_notice.set("Checking the saved account..." if action == "account_verify"
                                    else "Requesting session refresh...")

    def bind_account(self):
        if self.pending_lookup:
            return
        account = self.selected_account()
        member = self.member_choices.get(self.binding_member.get())
        if not account or not _can_use_member(self._member_by_id(member)):
            self.account_notice.set("Select an account and a member first.")
            return
        binding = next((item for item in self.last_snapshot["account_bindings"]
                        if item["member_id"] == member), {})
        if self.submit_account("account_bind", member_id=member, account_id=account,
                               expected_version=binding.get("version", 0), operation_id=uuid4().hex):
            self.account_notice.set("Requesting account binding...")

    def show_binding(self):
        self.update_account_controls()
        member = self.member_choices.get(self.binding_member.get())
        if not self.last_snapshot or not member:
            self.binding_summary.set("Select a member to inspect its current account binding.")
            return
        binding = next((item for item in self.last_snapshot["account_bindings"]
                        if item["member_id"] == member), None)
        if binding and binding.get("state") != "unbound":
            alias = next((item["alias"] for item in self.last_snapshot["accounts"]
                          if item["account_id"] == binding["account_id"]), binding["account_id"][:8])
            self.binding_summary.set(f"Current account: {alias}\nBinding state: {binding['state']} "
                                     f"(version {binding['version']})")
        else:
            self.binding_summary.set("No subscription account binding for this member.")

    def apply_account_result(self, event):
        action, arguments, reply = event["action"], event["arguments"], event["reply"]
        if type(reply) is not dict or reply.get("status") not in {"known", "unknown", "rejected"}:
            reply = {"status": "unknown", "result": None}
        result = reply.get("result")
        if action == "activity_stop" or action == "lookup" and arguments.get("operation_id") == self._stop_lookup:
            self.apply_stop_result(action, arguments, reply)
            return
        if action == "lookup":
            if arguments.get("operation_id") != self._account_lookup:
                return
            if reply["status"] == "known" and type(result) is dict and result.get("state") == "settled":
                self._account_lookup = None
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
            messages = {"account_register": "Account registered. Select it and link Codex CLI.",
                        "account_bind": "Account binding updated.",
                        "account_verify": "Saved account check accepted. Waiting for the original result.",
                        "account_refresh": "Session refresh accepted. Waiting for the original result."}
            self.account_notice.set(messages.get(action, "Account action confirmed."))
            if action in {"account_refresh", "account_verify"}:
                self._account_lookup = arguments["operation_id"]
            if action == "account_register":
                self.account_alias.set("")
        elif reply["status"] == "unknown":
            self._account_lookup = arguments["operation_id"]
            self.account_notice.set("Account action result unknown. Inspecting original operation " + self._account_lookup)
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
                operation_id = self.pending_lookup
                if operation_id and self.actions.submit("lookup", operation_id=operation_id):
                    self._last_lookup = operation_id
        self.chat.tick()
        self.render_chat()
        if self.lifecycle.tick() or self.lifecycle.dirty:
            self.lifecycle.dirty = False
            self.render_birth_queue()
            self.render_member_lifecycle()
            if self.lifecycle.needs_snapshot_refresh:
                self.lifecycle.needs_snapshot_refresh = False
                self.poller.refresh()
        self.after_id = self.window.after(100, self.schedule_update)

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.close_reviewer_note_dialog()
        for console in self.hardware_consoles.values():
            if console.window.winfo_exists():
                console.close()
        self.hardware_consoles.clear()
        self.poller.close()
        self.chat.close()
        self.lifecycle.close()
        if self.actions is not None:
            self.actions.close()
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
    display = desktop_display(os.environ)
    if display is None:
        parser.error("Start Reef inside a graphical desktop (X11 or XWayland) or reconnect "
                     "with ssh -X and X11 forwarding enabled. Do not set DISPLAY manually.")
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
            print("Reef could not open the display. Check X access and, for ssh -X, "
                  "the client X server and xauth.", file=sys.stderr)
            return 1
        app = ReefDesktop(window, SnapshotPoller(args.root), fullscreen=args.fullscreen,
                          forwarded=ssh_session(os.environ),
                          maximized=args.maximized, actions=AccountActions(args.root),
                          chat_actions=AccountActions(args.root),
                          lifecycle_actions=AccountActions(args.root))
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
