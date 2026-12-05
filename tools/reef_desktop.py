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
        wake = item.get("wake") or {}
        messages.append({"message_id": item["message_id"], "author_id": item["author_id"],
                         "body": item["body"], "accepted_ns": item["accepted_ns"], "expires_ns": expires,
                         "wake": {"state": label(wake.get("state"), "not_requested"),
                                  "reason": label(wake.get("reason"), "")}})
    usage = result.get("usage") or {}
    cursor = result.get("next_cursor", 0)
    if type(cursor) is not int or cursor < 0:
        raise ValueError("Invalid conversation cursor")
    return {"conversation_id": conversation_id, "messages": messages, "human_id": result["human_id"],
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
            self.connected = connected
            self.next_poll = 0.0
            self.want_list = True
        if not connected:
            self.messages = []

    def refresh(self):
        self.next_poll = 0.0
        self.want_list = True

    def select(self, conversation_id):
        if self.pending or self.closed:
            return False
        if type(conversation_id) is not str or re.fullmatch(r"[0-9a-f]{32}", conversation_id) is None:
            return False
        self.selected = conversation_id
        self.selected_member = next((item["member_id"] for item in self.conversations
                                     if item["conversation_id"] == conversation_id), None)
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

    def send(self, body):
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
        operation = uuid4().hex
        if not self.actions.submit("conversation_send", conversation_id=self.selected,
                                   body=body, operation_id=operation):
            self.notice = "The conversation is being refreshed. Please send again shortly."
            return False
        self.pending = {"kind": "send", "operation_id": operation, "conversation_id": self.selected}
        self.inflight = True
        self.clear_draft = False
        self.notice = "Saving message and checking whether the member can wake..."
        return True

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
        if action in {"conversation_open", "conversation_send", "conversation_lookup"}:
            pending = self.pending
            if not pending or arguments.get("operation_id") != pending["operation_id"]:
                return
            if reply.get("status") == "rejected":
                self.notice = "Chat action refused: " + label(reply.get("reason"))
                self.pending = None
            elif reply.get("status") == "known" and type(result) is dict:
                if pending["kind"] == "open" and result.get("member_id") == pending["member_id"]:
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
                for item in result["conversations"][:128]:
                    if (type(item) is not dict or type(item.get("conversation_id")) is not str
                            or re.fullmatch(r"[0-9a-f]{32}", item["conversation_id"]) is None
                            or type(item.get("member_id")) is not str):
                        self.notice = "Conversation list is unavailable."
                        return
                    entries.append({"conversation_id": item["conversation_id"], "member_id": item["member_id"],
                                    "name": label(item.get("name"), item["member_id"][:12])})
                self.conversations = entries
                cursor = result.get("next_cursor", "")
                self.next_list_cursor = cursor if type(cursor) is str else ""
                self.want_list = False
                if self.selected is None and entries:
                    self.select(entries[0]["conversation_id"])
            else:
                self.notice = "Conversation list is unavailable."
            return
        if action == "conversation_history":
            if arguments.get("conversation_id") != self.selected or arguments.get("before", 0) != self.before:
                return
            if not self.connected:
                return
            try:
                view = conversation_history_view(reply, self.selected)
            except (ValueError, TypeError, UnicodeError, AttributeError):
                self.messages = []
                self.notice = "Conversation history is unavailable. Reconnect to refresh."
                return
            self.messages, self.usage = view["messages"], view["usage"]
            self.human_id, self.next_cursor = view["human_id"], view["next_cursor"]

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
            action, arguments = "conversations", {"cursor": self.list_cursor}
        else:
            action, arguments = "conversation_history", {"conversation_id": self.selected,
                                                         "before": self.before, "limit": 32}
        if self.actions.submit(action, **arguments):
            self.inflight = True
            self.next_poll = clock + POLL_SECONDS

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
        members.append({field: label(member.get(field)) for field in (
            "member_id", "display_name", "identity_state", "brain_state", "habitat_state")})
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
        "operation_count": len(result.get("operations", [])),
        "snapshot_truncated": {name: value for name, value in result.get("snapshot_truncated", {}).items()
                               if name in {"members", "accounts", "account_bindings", "operations", "login_attempts"}},
    }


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


class ReefDesktop:
    """Widgets stay on the Tk thread; reads, commands and browser launch do not."""

    def __init__(self, window, poller, *, fullscreen=False, maximized=False, actions=None, chat_actions=None):
        import tkinter as tk
        from tkinter import ttk

        self.window, self.poller = window, poller
        self.actions = actions
        self.chat = ConversationController(chat_actions)
        self.chat_rendered = None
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
        window.title("Reef")
        window.geometry("1100x720")
        window.minsize(780, 480)
        window.configure(background="#f2f5f3")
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
        style = ttk.Style(window)
        if "clam" in style.theme_names():
            style.theme_use("clam")
        style.configure("Reef.Treeview", rowheight=34, font=("sans-serif", 10),
                        background="#ffffff", fieldbackground="#ffffff", borderwidth=0)
        style.configure("Reef.Treeview.Heading", font=("sans-serif", 10, "bold"),
                        padding=(8, 10))

        rail = tk.Frame(window, background="#123c33", width=210)
        rail.pack(side="left", fill="y")
        rail.pack_propagate(False)
        tk.Label(rail, text="REEF", font=("sans-serif", 24, "bold"),
                 foreground="#e3f6ea", background="#123c33", anchor="w").pack(
                     fill="x", padx=24, pady=(28, 6))
        tk.Label(rail, text="YOUR LOCAL WORKSPACE", font=("sans-serif", 8),
                 foreground="#9fc4b7", background="#123c33", anchor="w").pack(
                     fill="x", padx=24, pady=(0, 32))
        self.navigation = {}
        for name in ("Conversations", "Members", "Accounts", "Core status"):
            button = tk.Button(rail, text="Accounts and resources" if name == "Accounts" else name,
                               command=lambda page=name: self.show_page(page),
                               anchor="w", relief="flat", borderwidth=0, padx=18, pady=13,
                               font=("sans-serif", 11), foreground="#e3f6ea", background="#123c33",
                               activebackground="#24564a", activeforeground="#ffffff")
            button.pack(fill="x", padx=12, pady=3)
            self.navigation[name] = button
        tk.Button(rail, text="Close desktop", command=self.close, relief="flat", borderwidth=0,
                  font=("sans-serif", 10), background="#24564a", foreground="#e3f6ea",
                  activebackground="#326c5d", activeforeground="#ffffff", pady=12).pack(
                      side="bottom", fill="x", padx=16, pady=22)

        workspace = tk.Frame(window, background="#f2f5f3")
        workspace.pack(side="left", fill="both", expand=True, padx=32, pady=26)
        header = tk.Frame(workspace, background="#f2f5f3")
        header.pack(fill="x", pady=(0, 24))
        self.connection = tk.StringVar(value="Connecting to Core...")
        tk.Label(header, textvariable=self.connection, background="#f2f5f3", foreground="#4d665d",
                 font=("sans-serif", 10), anchor="w").pack(side="left", fill="x", expand=True)
        ttk.Button(header, text="Reconnect", command=poller.refresh).pack(side="right")
        self.pages = {}
        for name in self.navigation:
            page = tk.Frame(workspace, background="#f2f5f3")
            self.pages[name] = page
            tk.Label(page, text=name, font=("sans-serif", 26, "bold"), foreground="#173f34",
                     background="#f2f5f3", anchor="w").pack(fill="x", pady=(0, 22))

        conversation_page = self.pages["Conversations"]
        chat_open_row = tk.Frame(conversation_page, background="#f2f5f3")
        chat_open_row.pack(fill="x", pady=(0, 12))
        self.chat_member = tk.StringVar()
        self.chat_member_picker = ttk.Combobox(chat_open_row, textvariable=self.chat_member, state="readonly")
        self.chat_member_picker.pack(side="left", fill="x", expand=True)
        self.chat_open_button = ttk.Button(chat_open_row, text="Open private chat", command=self.open_chat)
        self.chat_open_button.pack(side="left", padx=(10, 0))
        panes = ttk.Panedwindow(conversation_page, orient="horizontal")
        panes.pack(fill="both", expand=True)
        conversation_list = tk.Frame(panes, background="white", width=200)
        conversation_detail = tk.Frame(panes, background="white", padx=16, pady=12)
        panes.add(conversation_list, weight=1)
        panes.add(conversation_detail, weight=4)
        tk.Label(conversation_list, text="PRIVATE CHATS", background="white", foreground="#61746b",
                 font=("sans-serif", 9, "bold"), anchor="w", padx=12, pady=12).pack(fill="x")
        self.chat_table = ttk.Treeview(conversation_list, columns=("name",), show="tree",
                                      style="Reef.Treeview", selectmode="browse")
        self.chat_table.column("#0", width=180, minwidth=110)
        self.chat_table.pack(fill="both", expand=True)
        self.chat_table.bind("<<TreeviewSelect>>", lambda event: self.select_chat())
        list_controls = tk.Frame(conversation_list, background="white")
        list_controls.pack(fill="x", pady=8)
        ttk.Button(list_controls, text="First page", command=self.first_chats).pack(side="left", padx=4)
        self.chat_more_button = ttk.Button(list_controls, text="More", command=self.chat.more_conversations)
        self.chat_more_button.pack(side="right", padx=4)
        self.chat_title = tk.StringVar(value="Choose a member to begin")
        tk.Label(conversation_detail, textvariable=self.chat_title, background="white", foreground="#214d3f",
                 font=("sans-serif", 16, "bold"), anchor="w").pack(fill="x", pady=(0, 6))
        self.chat_usage = tk.StringVar(value="History lasts up to 7 days, within your 1 GiB allowance.")
        tk.Label(conversation_detail, textvariable=self.chat_usage, background="white", foreground="#61746b",
                 font=("sans-serif", 9), anchor="w", wraplength=520).pack(fill="x", pady=(0, 12))
        transcript_frame = tk.Frame(conversation_detail, background="white")
        transcript_frame.pack(fill="both", expand=True)
        self.chat_transcript = tk.Text(transcript_frame, wrap="word", state="disabled", relief="flat",
                                       background="#f7faf8", foreground="#214d3f", padx=14, pady=12,
                                       font=("sans-serif", 11), width=32, height=8)
        transcript_scroll = ttk.Scrollbar(transcript_frame, command=self.chat_transcript.yview)
        self.chat_transcript.configure(yscrollcommand=transcript_scroll.set)
        transcript_scroll.pack(side="right", fill="y")
        self.chat_transcript.pack(side="left", fill="both", expand=True)
        self.chat_transcript.tag_configure("author", font=("sans-serif", 10, "bold"), spacing1=10)
        self.chat_transcript.tag_configure("outcome", foreground="#61746b", font=("sans-serif", 9), spacing3=8)
        history_controls = tk.Frame(conversation_detail, background="white")
        history_controls.pack(fill="x", pady=(8, 10))
        self.chat_older_button = ttk.Button(history_controls, text="Older", command=self.chat.older)
        self.chat_older_button.pack(side="left")
        ttk.Button(history_controls, text="Latest", command=self.chat.latest).pack(side="left", padx=6)
        ttk.Button(history_controls, text="View member activity", command=self.chat_activity).pack(side="right")
        self.chat_composer = tk.Text(conversation_detail, wrap="word", height=3, width=32,
                                     font=("sans-serif", 11), relief="solid", borderwidth=1,
                                     padx=10, pady=8, background="white", foreground="#214d3f")
        self.chat_composer.pack(fill="x")
        self.chat_composer.bind("<Control-Return>", lambda event: self.send_chat() or "break")
        send_row = tk.Frame(conversation_detail, background="white")
        send_row.pack(fill="x", pady=(8, 0))
        tk.Label(send_row, text="Ctrl+Enter to send · 8 KiB maximum", background="white", foreground="#61746b",
                 font=("sans-serif", 9)).pack(side="left")
        self.chat_send_button = ttk.Button(send_row, text="Send", command=self.send_chat)
        self.chat_send_button.pack(side="right")
        self.conversation_message = tk.StringVar(value=self.chat.notice)
        tk.Label(conversation_page, textvariable=self.conversation_message, background="#f2f5f3", foreground="#345b4d",
                 font=("sans-serif", 10), justify="left", anchor="w", wraplength=720).pack(fill="x", pady=(10, 0))

        member_page = self.pages["Members"]
        self.member_summary = tk.StringVar(value="Waiting for Core...")
        tk.Label(member_page, textvariable=self.member_summary, foreground="#61746b", background="#f2f5f3",
                 font=("sans-serif", 11), anchor="w").pack(fill="x", pady=(0, 14))
        table_frame = tk.Frame(member_page)
        table_frame.pack(fill="both", expand=True)
        columns = ("name", "identity", "brain", "habitat")
        self.member_table = ttk.Treeview(table_frame, columns=columns, show="headings",
                                         style="Reef.Treeview", selectmode="browse")
        for column, title in zip(columns, ("Member", "Identity", "Brain", "Habitat")):
            self.member_table.heading(column, text=title)
            self.member_table.column(column, width=160, minwidth=100, stretch=True)
        scroll = ttk.Scrollbar(table_frame, orient="vertical", command=self.member_table.yview)
        self.member_table.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.member_table.pack(fill="both", expand=True)
        self.member_table.bind("<<TreeviewSelect>>", lambda event: self.show_member_activity())
        activity_row = tk.Frame(member_page, background="#f2f5f3")
        activity_row.pack(fill="x", pady=(14, 0))
        self.activity_notice = tk.StringVar(value="Select a member to inspect its activity.")
        tk.Label(activity_row, textvariable=self.activity_notice, foreground="#345b4d", background="#f2f5f3",
                 font=("sans-serif", 10), justify="left", anchor="w", wraplength=520).pack(
                     side="left", fill="x", expand=True)
        self.stop_button = ttk.Button(activity_row, text="Stop current activity", command=self.stop_activity,
                                      state="disabled")
        self.stop_button.pack(side="right", padx=(12, 0))
        ttk.Button(activity_row, text="Open chat", command=self.open_selected_member_chat).pack(side="right", padx=(8, 0))

        account_container = self.pages["Accounts"]
        account_tabs = ttk.Notebook(account_container)
        account_tabs.pack(fill="both", expand=True)
        account_container = tk.Frame(account_tabs, background="#f2f5f3")
        resources_container = tk.Frame(account_tabs, background="#f2f5f3", padx=16, pady=16)
        account_tabs.add(account_container, text="Provider accounts")
        account_tabs.add(resources_container, text="Resources and activity")
        self.resource_summary = tk.StringVar(value="Resource observations are unavailable.")
        resource_canvas = tk.Canvas(resources_container, background="#f2f5f3", highlightthickness=0)
        resource_scroll = ttk.Scrollbar(resources_container, orient="vertical", command=resource_canvas.yview)
        resource_canvas.configure(yscrollcommand=resource_scroll.set)
        resource_scroll.pack(side="right", fill="y")
        resource_canvas.pack(side="left", fill="both", expand=True)
        resource_label = tk.Label(resource_canvas, textvariable=self.resource_summary, foreground="#345b4d",
            background="#f2f5f3", font=("sans-serif", 11), justify="left", anchor="nw", wraplength=620)
        resource_window = resource_canvas.create_window((0, 0), window=resource_label, anchor="nw")
        resource_label.bind("<Configure>", lambda event: resource_canvas.configure(scrollregion=resource_canvas.bbox("all")))
        resource_canvas.bind("<Configure>", lambda event: resource_canvas.itemconfigure(resource_window, width=event.width))
        account_canvas = tk.Canvas(account_container, background="#f2f5f3", highlightthickness=0)
        account_scroll = ttk.Scrollbar(account_container, orient="vertical", command=account_canvas.yview)
        account_canvas.configure(yscrollcommand=account_scroll.set)
        account_scroll.pack(side="right", fill="y")
        account_canvas.pack(side="left", fill="both", expand=True)
        account_page = tk.Frame(account_canvas, background="#f2f5f3")
        account_window = account_canvas.create_window((0, 0), window=account_page, anchor="nw")
        account_page.bind("<Configure>", lambda event: account_canvas.configure(
            scrollregion=account_canvas.bbox("all")))
        account_canvas.bind("<Configure>", lambda event: account_canvas.itemconfigure(
            account_window, width=event.width))
        self.account_notice = tk.StringVar(value="Connect a ChatGPT account using your system browser.")
        tk.Label(account_page, textvariable=self.account_notice, foreground="#61746b", background="#f2f5f3",
                 font=("sans-serif", 10), justify="left", anchor="w", wraplength=660).pack(fill="x", pady=(0, 12))
        registration = tk.Frame(account_page, background="#f2f5f3")
        registration.pack(fill="x", pady=(0, 12))
        tk.Label(registration, text="Account label", background="#f2f5f3").pack(side="left", padx=(0, 10))
        self.account_alias = tk.StringVar()
        ttk.Entry(registration, textvariable=self.account_alias, width=24).pack(side="left", padx=(0, 10))
        self.register_button = ttk.Button(registration, text="Register account", command=self.register_account)
        self.register_button.pack(side="left")
        self.account_table = ttk.Treeview(account_page, columns=("alias", "state", "reference"),
                                         show="headings", height=4, style="Reef.Treeview", selectmode="browse")
        for column, title in (("alias", "Account"), ("state", "Authorization"), ("reference", "Account reference")):
            self.account_table.heading(column, text=title)
            self.account_table.column(column, width=190, minwidth=100, stretch=True)
        self.account_table.pack(fill="x")
        self.account_table.bind("<<TreeviewSelect>>", lambda event: self.select_account())
        maintenance = tk.Frame(account_page, background="#f2f5f3")
        maintenance.pack(fill="x", pady=(10, 0))
        self.verify_account_button = ttk.Button(maintenance, text="Check saved account",
                                               command=lambda: self.maintain_account("account_verify"))
        self.verify_account_button.pack(side="left", padx=(0, 8))
        self.refresh_account_button = ttk.Button(maintenance, text="Refresh session",
                                                command=lambda: self.maintain_account("account_refresh"))
        self.refresh_account_button.pack(side="left")
        tk.Label(account_page, text="A verified saved account does not guarantee available model allowance.",
                 foreground="#61746b", background="#f2f5f3", font=("sans-serif", 9),
                 anchor="w", wraplength=620).pack(fill="x", pady=(8, 0))
        login_actions = tk.Frame(account_page, background="#f2f5f3")
        login_actions.pack(fill="x", pady=12)
        self.sign_in_button = ttk.Button(login_actions, text="Continue with ChatGPT", command=self.start_login)
        self.sign_in_button.grid(row=0, column=0, sticky="w", padx=(0, 8), pady=(0, 8))
        self.browser_button = ttk.Button(login_actions, text="Open browser", command=self.open_browser)
        self.browser_button.grid(row=0, column=1, sticky="w", padx=(0, 8), pady=(0, 8))
        self.copy_button = ttk.Button(login_actions, text="Copy sign-in link", command=self.copy_login_link)
        self.copy_button.grid(row=1, column=0, sticky="w", padx=(0, 8))
        self.cancel_login_button = ttk.Button(login_actions, text="Cancel sign-in", command=self.cancel_login)
        self.cancel_login_button.grid(row=1, column=1, sticky="w")
        self.login_message = tk.StringVar(value="Select an account to sign in or inspect its login attempt.")
        tk.Label(account_page, textvariable=self.login_message, foreground="#345b4d", background="white",
                 padx=14, pady=14, font=("sans-serif", 10), justify="left", anchor="w", wraplength=640).pack(fill="x")
        binding_row = tk.Frame(account_page, background="#f2f5f3")
        binding_row.pack(fill="x", pady=(18, 10))
        tk.Label(binding_row, text="Member", background="#f2f5f3").pack(side="left", padx=(0, 10))
        self.binding_member = tk.StringVar()
        self.member_picker = ttk.Combobox(binding_row, textvariable=self.binding_member, state="readonly", width=31)
        self.member_picker.pack(side="left", padx=(0, 10))
        self.member_picker.bind("<<ComboboxSelected>>", lambda event: self.show_binding())
        self.bind_button = ttk.Button(binding_row, text="Bind selected account", command=self.bind_account)
        self.bind_button.pack(side="left")
        self.binding_summary = tk.StringVar(value="No member bindings received.")
        tk.Label(account_page, textvariable=self.binding_summary, foreground="#61746b", background="#f2f5f3",
                 font=("sans-serif", 10), justify="left", anchor="nw", wraplength=660).pack(fill="both", expand=True)
        self.update_account_controls()

        status_page = self.pages["Core status"]
        self.core_status = tk.StringVar(value="Waiting for Core...\n\nThe desktop does not start or stop Core.")
        tk.Label(status_page, textvariable=self.core_status, justify="left", anchor="nw", padx=28, pady=28,
                 font=("sans-serif", 12), background="white", foreground="#345b4d", wraplength=580).pack(
                     fill="both", expand=True)
        tk.Label(workspace, text="Closing this window disconnects the desktop. Core keeps running.",
                 foreground="#75877f", background="#f2f5f3", font=("sans-serif", 9), anchor="w").pack(
                     side="bottom", fill="x", pady=(20, 0))
        self.show_page("Conversations")
        poller.start()
        self.schedule_update()

    def show_page(self, name):
        self.current_page = name
        for page_name, page in self.pages.items():
            page.pack_forget()
            self.navigation[page_name].configure(background="#24564a" if name == page_name else "#123c33")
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
        if self.chat.send(self.chat_composer.get("1.0", "end-1c")):
            self.render_chat()
        else:
            self.conversation_message.set(self.chat.notice)
        return "break"

    def chat_activity(self):
        member_id = self.chat.selected_member
        if member_id and self.member_table.exists(member_id):
            self.member_table.selection_set(member_id)
            self.show_member_activity()
            self.show_page("Members")

    def render_chat(self):
        chat = self.chat
        if self.chat_rendered is not None and self.chat_rendered[0] != chat.selected and not chat.pending:
            self.chat_composer.configure(state="normal")
            self.chat_composer.delete("1.0", "end")
        self.conversation_message.set(chat.notice)
        names = {item["member_id"]: item["display_name"] for item in (self.last_snapshot or {}).get("members", [])}
        entries = [(item["conversation_id"], names.get(item["member_id"], item["name"]))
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
                self.chat_transcript.insert("end", "Reconnect to read your available conversation history.")
            elif not chat.selected:
                self.chat_transcript.insert("end", "Open a member's private chat to begin.")
            elif not chat.messages:
                self.chat_transcript.insert("end", "No retained messages are available on this page.")
            for item in chat.messages:
                author = "You" if item["author_id"] == chat.human_id else names.get(item["author_id"], "Member")
                self.chat_transcript.insert("end", author + "\n", "author")
                self.chat_transcript.insert("end", item["body"] + "\n")
                if item["author_id"] == chat.human_id:
                    wake = item["wake"]
                    state = wake["state"]
                    text = {"admitted": "Wake accepted", "refused": "Wake failed",
                            "unknown": "Wake outcome unknown", "not_requested": "No wake requested",
                            "running": "Member is active", "held": "Activity is held", "ended": "Activity ended"}.get(state, state)
                    if wake["reason"]:
                        text += ": " + wake["reason"].replace("_", " ")
                    self.chat_transcript.insert("end", text + "\n", "outcome")
            self.chat_transcript.configure(state="disabled")
            self.chat_transcript.see("end")
        enabled = chat.connected and chat.actions is not None and not chat.pending
        self.chat_open_button.configure(state="normal" if enabled and self.member_choices else "disabled")
        self.chat_send_button.configure(state="normal" if enabled and chat.selected else "disabled")
        self.chat_older_button.configure(state="normal" if enabled and chat.next_cursor else "disabled")
        self.chat_more_button.configure(state="normal" if enabled and chat.next_list_cursor else "disabled")
        self.chat_composer.configure(state="normal" if not chat.pending else "disabled")
        if chat.clear_draft:
            self.chat_composer.delete("1.0", "end")
            chat.clear_draft = False

    def apply_update(self, update):
        if not update["connected"]:
            self.connected = False
            self.chat.set_connected(False)
            self.render_chat()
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
                                                       member["habitat_state"]))
        if selected_member and self.member_table.exists(selected_member[0]):
            self.member_table.selection_set(selected_member[0])
        elif members:
            self.member_table.selection_set(members[0]["member_id"])
        self.show_resources()
        self.show_member_activity()
        service = snapshot["service"]
        self.core_status.set(
            f"Service state: {service['state']}\nProcess ID: {service['pid']}\n"
            f"Service instance: {service['instance_id']}\n\n"
            f"Registered members: {len(members)}\nObserved operations: {snapshot['operation_count']}\n\n"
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
        resources = (self.last_snapshot or {}).get("resources")
        if resources is None:
            self.resource_summary.set("Resource observations are unavailable.\n\n"
                "Provider allowance: Unknown\nMachine capacity: Unknown")
            return
        supply, occupancy = resources["supply"], resources["occupancy"]
        lines = ["Local execution", ""]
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
        if self.pending_stop:
            self.stop_button.configure(state="disabled")
            return
        selection = self.member_table.selection()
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
            self.login_message.set("Select Continue with ChatGPT to open your system browser.")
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
