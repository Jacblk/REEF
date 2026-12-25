#!/usr/bin/env python3
"""Owner-private NDJSON stdio bridge between REEF Desktop and CoreService.

Runs on the Linux Core host, either launched directly by a local desktop client
or invoked over OpenSSH stdin/stdout from a Windows/macOS/Linux client. Never
opens any network listening socket, never reads Core SQLite stores or private
files directly, and communicates exclusively through the public CoreServiceClient
Unix socket transport (SO_PEERCRED authenticated).
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import math
import os
from pathlib import Path
import select
import signal
import time
import sys
import threading

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import reef


def build_identity():
    # Older host libraries have no stamp. Keep protocol-v1 discovery usable.
    identity = getattr(reef, "build_identity", None)
    return identity() if identity is not None else None


BRIDGE_VERSION = 1
MAX_INPUT_LINE_BYTES = 2 * 1024 * 1024  # 2 MiB ceiling for multipart chat payloads
DEFAULT_TIMEOUT_SECONDS = 8.0
SLOW_TIMEOUT_SECONDS = 28.0

CONTROL_ACTIONS = frozenset({"lifecycle_control", "activity_stop", "interrupt", "stop", "login_cancel"})
OBSERVATION_ACTIONS = frozenset({
    "bridge_ping", "lookup", "conversation_lookup", "collaboration_lookup", "login_status", "recovery_lookup",
})
# Counts and wire bytes include running frames. An overloaded collection of
# lookups or ordinary requests cannot consume the workers for containment.
LANE_LIMITS = {
    "control": {"count": 16, "bytes": 4 * 1024**2},
    "observation": {"count": 12, "bytes": 4 * 1024**2},
    "normal": {"count": 24, "bytes": 8 * 1024**2},
}
QUEUE_SECONDS = 2.0
SESSION_SECONDS = 1.5

SLOW_ACTIONS = frozenset({
    "birth_submit", "birth_reorder", "birth_precheck", "birth_approve",
    "termination_stage_b",
    "recovery_export_metadata",
    "migrate_deployment",
    "rollback_deployment",
    "allocate",
    "habitat_configure",
    "habitat_suggest",
    "habitat_apply_suggestion",
    "habitat_snapshot",
    "habitat_restore",
    "conversation_send",
    "conversation_history",
    "group_read",
    "account_status",
    "account_logout",
    "connection_models", "connection_configure", "member_create", "member_remove",
    "subscription_check",
    "account_verify",
    "account_refresh",
    "human_remove",
    "human_provision",
    "human_suspend",
    "human_resume",
    "human_reset_password",
    "password_change",
    "human_leave_confirm",
})

CORE_ALLOWED_ACTIONS = frozenset({
    # Snapshots, status, recovery
    "snapshot",
    "snapshot_page",
    "events",
    "lookup",
    "read",
    "resources",
    "resource_events",
    "recovery_status",
    "recovery_lookup",
    "recovery_export_metadata",
    "retained_storage_configure",
    "retained_storage_release",
    "resource_admissions_restore",
    "governance_change",
    # Conversations & groups
    "conversation_open",
    "conversations",
    "conversation_history",
    "conversation_send",
    "conversation_lookup",
    "group_create",
    "group_read",
    "group_manage",
    "invitations",
    "invitation_respond",
    "collaboration_publish",
    "collaboration_contact",
    "collaboration_invite",
    "collaboration_inbox",
    "collaboration_status",
    "collaboration_decide",
    "collaboration_lookup",
    # Activity & execution controls
    "model_recovery_check",
    "model_recovery_fence",
    "run",
    "resume",
    "interrupt",
    "activity_stop",
    # Habitats / QEMU hardware
    "habitat",
    "habitat_capacity",
    "allocate",
    "start",
    "stop",
    "habitat_resume",
    "habitat_configure",
    "habitat_suggest",
    "habitat_apply_suggestion",
    "habitat_snapshot",
    "habitat_restore",
    "resume_allocation",
    "migrate_ports",
    "release_ports",
    "preview_deployment",
    "migrate_deployment",
    "rollback_deployment",
    # Accounts, connections and device login
    "accounts",
    "account_register",
    "account_status",
    "account_bind",
    "account_verify",
    "account_refresh",
    "account_logout",
    "subscription_check",
    "connections",
    "connection_models", "connection_policy", "connection_configure",
    "member_create", "member_rename", "member_remove",
    "connection_set_default",
    "connection_register",
    "connection_origin",
    "connection_set_key",
    "connection_remove_key",
    "connection_bind_member",
    "connection_assign",
    "login_start",
    "login_status",
    "login_cancel",
    # Per-human reminder mailbox
    "mailbox_status",
    "mailbox_configure",
    "mailbox_disable",
    # Multi-human management & voluntary departure
    "humans",
    "human_add",
    "human_provision",
    "human_reset_password",
    "human_remove_preview",
    "human_suspend",
    "human_resume",
    "human_remove",
    "human_leave_request",
    "human_leave_confirm",
    "human_departure_status",
    # Birth queue & two-step approval
    "birth_submit",
    "birth_precheck",
    "birth_approve",
    "birth_withdraw",
    "birth_reject",
    "birth_clock_stop",
    "birth_reorder",
    "birth_status",
    "birth_reviewer_note_read",
    "birth_reviewer_note_delete",
    "birth_record_delete",
    # Lifecycle, containment, two-stage termination, deletion, state loss
    "lifecycle_status",
    "lifecycle_control",
    "termination_stage_a",
    "termination_stage_b",
    "termination_withdraw",
    "termination_clock_stop",
    "deletion_authorize",
    "deletion_schedule",
    "private_state_inspect",
    "state_loss_disclosures",
    "state_loss_continue",
})

BRIDGE_ONLY_ACTIONS = frozenset({
    "bridge_ping",
    "snapshot_bundle",
    "password_change",
})

ALLOWED_ACTIONS = CORE_ALLOWED_ACTIONS | BRIDGE_ONLY_ACTIONS

SENSITIVE_ARG_KEYS = frozenset({
    "body",
    "terms",
    "initial_password",
    "objective",
    "destination",
    "initial_note",
    "reviewer_note",
    "api_key",
    "endpoint",
    "password",
    "configuration",
    "url",
})


def _make_client(core_root: Path | None, timeout_seconds: float, *, socket_path: Path | None = None):
    from reef.core import CoreServiceClient

    clamped = max(0.1, min(30.0, float(timeout_seconds)))
    return CoreServiceClient(core_root, socket_path=socket_path, timeout_seconds=clamped)


class _SnapshotReader:
    """Spend one host wait on the initial snapshot and every follow-up read."""

    def __init__(self, create_client, timeout):
        self.create_client = create_client
        self.deadline = time.monotonic() + timeout

    def request(self, action, /, **arguments):
        remaining = self.deadline - time.monotonic()
        if remaining < .1:  # Smallest supported CoreServiceClient wait.
            raise TimeoutError("Snapshot wait ended")
        return self.create_client(remaining).request(action, **arguments)


def _collect_pages(client, section: str, version: str | None) -> list:
    items: list = []
    cursor = ""
    while True:
        page = client.request("snapshot_page", section=section, cursor=cursor)
        if page.get("status") != "known":
            raise ValueError("Status page unavailable")
        result = page.get("result") or {}
        if version is not None and result.get("version") != version:
            raise ValueError("Status page changed")
        if result.get("offset") != len(items):
            raise ValueError("Unexpected status page offset")
        version = result.get("version")
        batch = result.get("items") or []
        items.extend(batch)
        cursor = result.get("next_cursor") or ""
        available = result.get("available", len(items))
        if not cursor and len(items) == available:
            return items
        if not cursor or not batch or len(items) >= available:
            raise ValueError("Incomplete status collection")


def _fill_section(client, target: dict, section: str) -> None:
    gaps = target.get("snapshot_truncated")
    if not isinstance(gaps, dict) or section not in gaps:
        return
    try:
        versions = target.get("section_versions")
        version = versions.get(section) if isinstance(versions, dict) else None
        items = _collect_pages(client, section, version)
        expected = gaps[section].get("available", len(items)) if isinstance(gaps[section], dict) else len(items)
        if len(items) != expected:
            return
        target[section] = items
        gaps.pop(section, None)
    except Exception:
        return


def _fill_member_activity(client, result, selected):
    """Complete at most one authorized member's active turn outside the global window."""
    resources = result.get("resources")
    members = result.get("members") or []
    if not isinstance(resources, dict) or not members or result.get("member_page_failed"):
        return
    if "activities" not in (resources.get("snapshot_truncated") or {}):
        return
    selected = selected or members[0].get("member_id")
    member = next((row for row in members if row.get("member_id") == selected), None)
    rows = resources.get("activities") or []
    if not selected or member is None or any(
            row.get("member_id") == selected and row.get("state") != "ended" for row in rows):
        return
    try:
        reply = client.request("resources", member_id=selected)
        scoped = reply.get("result") or {}
        if reply.get("status") != "known" or not isinstance(scoped.get("activities"), list):
            raise ValueError("Member activities unavailable")
        active = [row for row in scoped["activities"] if row.get("member_id") == selected and row.get("state") != "ended"]
        if len(active) > 1 or (not active and "activities" in scoped.get("snapshot_truncated", {})
                              and not scoped["activities"]):
            raise ValueError("Member activity unresolved")
        resources["activities"] = rows + active
        resources["activity_member_id"] = selected
    except (OSError, ValueError, TypeError, RuntimeError, AttributeError):
        member["unavailable"] = sorted(set(member.get("unavailable", [])) | {"activities"})


def fetch_snapshot_bundle(client, arguments: dict) -> dict:
    """Assemble snapshot + resources + truncated sections in one host round trip."""
    member_cursor = arguments.get("member_cursor")
    member_item_id = arguments.get("member_item_id")
    resource_id = arguments.get("member_resource_id")
    if resource_id is not None and (type(resource_id) is not str or len(resource_id) > 192):
        return {"status": "rejected", "result": None, "reason": "invalid_bridge_request"}
    if member_cursor is not None and type(member_cursor) is not str:
        return {"status": "rejected", "result": None, "reason": "invalid_bridge_request"}
    if member_item_id is not None and (type(member_item_id) is not str or len(member_item_id) > 192):
        return {"status": "rejected", "result": None, "reason": "invalid_bridge_request"}

    response = client.request("snapshot")
    if response.get("status") != "known" or not isinstance(response.get("result"), dict):
        return response

    result = dict(response["result"])
    result["bridge_build"] = build_identity()
    if isinstance(result.get("snapshot_truncated"), dict):
        result["snapshot_truncated"] = dict(result["snapshot_truncated"])

    if "resources" in result:
        try:
            resource_reply = client.request("resources")
            result["resources"] = (
                dict(resource_reply["result"])
                if resource_reply.get("status") == "known" and isinstance(resource_reply.get("result"), dict)
                else None
            )
        except Exception:
            result["resources"] = None

    if result.get("status_pages") == 1:
        member_req = (
            {"item_id": member_item_id}
            if member_item_id
            else {"cursor": member_cursor}
            if member_cursor
            else {}
        )
        if member_req:
            try:
                page_reply = client.request("snapshot_page", section="members", **member_req)
                if page_reply.get("status") != "known":
                    raise ValueError("Member page unavailable")
                page = page_reply["result"]
                if (
                    page.get("version") != result.get("member_version")
                    or page.get("returned") != len(page.get("items") or [])
                    or not page.get("items")
                    or (member_item_id and (len(page["items"]) != 1 or page["items"][0].get("member_id") != member_item_id))
                ):
                    raise ValueError("Member page changed")
                result["members"] = page["items"]
                result["member_page"] = page
                result["member_selected"] = "item_id" in member_req
            except Exception:
                result["member_page_failed"] = True

        _fill_member_activity(client, result, member_item_id or resource_id)
        for section in ("accounts", "account_bindings", "connections"):
            _fill_section(client, result, section)
        if isinstance(result.get("resources"), dict):
            if isinstance(result["resources"].get("snapshot_truncated"), dict):
                result["resources"]["snapshot_truncated"] = dict(result["resources"]["snapshot_truncated"])
            _fill_section(client, result["resources"], "observations")
    else:
        gaps = result.get("snapshot_truncated")
        if isinstance(gaps, dict) and ("accounts" in gaps or "account_bindings" in gaps):
            accounts: list = []
            bindings: list = []
            cursor = ""
            while True:
                try:
                    page = client.request("accounts", cursor=cursor)
                    if page.get("status") != "known":
                        break
                    page_result = page["result"]
                    accounts.extend(page_result.get("accounts") or [])
                    bindings.extend(page_result.get("bindings") or [])
                    following = page_result.get("next_cursor") or ""
                    if not following:
                        result["accounts"] = accounts
                        result["account_bindings"] = bindings
                        gaps.pop("accounts", None)
                        gaps.pop("account_bindings", None)
                        break
                    if following <= cursor:
                        break
                    cursor = following
                except Exception:
                    break

    return {"status": "known", "result": result, "reason": None}


def redact_arguments(arguments: dict) -> dict:
    """Return a log-safe copy of request arguments with private payloads removed."""
    return {k: v for k, v in arguments.items() if k not in SENSITIVE_ARG_KEYS}


def bridge_policy():
    """The packaged Electron client uses a checked copy of this standalone host policy."""
    return {"controls": sorted(CONTROL_ACTIONS), "observations": sorted(OBSERVATION_ACTIONS),
            "slow": sorted(SLOW_ACTIONS), "limits": LANE_LIMITS, "maxFrame": MAX_INPUT_LINE_BYTES,
            "defaultSeconds": DEFAULT_TIMEOUT_SECONDS, "slowSeconds": SLOW_TIMEOUT_SECONDS}


def _lane(action):
    if action in CONTROL_ACTIONS:
        return "control"
    return "observation" if action in OBSERVATION_ACTIONS else "normal"


class _Lane:
    def __init__(self, name, workers):
        self.limits = LANE_LIMITS[name]
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="reef-bridge-" + name)
        self.checks = threading.BoundedSemaphore(workers)
        self.lock = threading.Lock()
        self.count = self.size = 0

    def submit(self, size, function, *args):
        with self.lock:
            if self.count >= self.limits["count"] or self.size + size > self.limits["bytes"]:
                return False
            self.count += 1
            self.size += size
        try:
            self.pool.submit(self._run, size, function, args)
        except RuntimeError:
            self._release(size)
            return False
        return True

    def _run(self, size, function, args):
        try:
            function(*args)
        finally:
            self._release(size)

    def _release(self, size):
        with self.lock:
            self.count -= 1
            self.size -= size


def _frame_object(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("Duplicate bridge field")
    return value


def _finite_number(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("Invalid bridge number")
    return value


class DesktopBridge:
    """Isolate controls and observations from ordinary NDJSON requests."""

    def __init__(
        self,
        core_root: Path | None = None,
        *,
        socket_path: Path | None = None,
        client_factory=_make_client,
        account_client=None,
        input_stream=None,
        output_stream=None,
        priority_workers: int = 4,
        normal_workers: int = 6,
    ):
        if core_root is None and socket_path is None:
            raise ValueError("Either core_root or socket_path is required")
        self.core_root = Path(core_root).expanduser() if core_root is not None else None
        self.socket_path = Path(socket_path).expanduser() if socket_path is not None else None
        self.client_factory = client_factory
        self._account = account_client
        self._session_lock = threading.Lock()
        self._changing = False
        self._epoch = None
        self.session_poll = 3.0
        self.session_timeout = SESSION_SECONDS
        # The managed broker accepts eight concurrent connections per UID.
        # Leave room for two independent controls and one idle session check.
        managed = account_client is not None
        self._lanes = {"normal": _Lane("normal", min(4, normal_workers) if managed else normal_workers),
                       "control": _Lane("control", min(2, priority_workers) if managed else priority_workers),
                       "observation": _Lane("observation", 1 if managed else 2)}
        self._monitor_check = threading.BoundedSemaphore(1)
        if account_client is not None:
            session = self._observe_session(self._monitor_check)
            if session.get("status") == "known":
                self._epoch = (session.get("result") or {}).get("epoch")
        self.input_stream = input_stream if input_stream is not None else sys.stdin.buffer
        self.output_stream = output_stream if output_stream is not None else sys.stdout.buffer
        self._write_lock = threading.Lock()
        self._stopping = threading.Event()
        self._output_closed = threading.Event()

    def _emit(self, payload: dict) -> None:
        encoded = (json.dumps(payload, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")
        with self._write_lock:
            if self._output_closed.is_set():
                return
            try:
                self.output_stream.write(encoded)
                self.output_stream.flush()
            except OSError:
                self._output_closed.set()
                self._stopping.set()

    def _observe_session(self, slots):
        # A late broker read owns only its read slot. It has no arguments,
        # authorization callback, or ability to dispatch the original action.
        denied = {"status": "rejected", "result": None, "reason": "session_check_unavailable"}
        if not slots.acquire(blocking=False):
            return {**denied, "reason": "session_check_busy"}
        ready, reply = threading.Event(), []
        account = self._account

        def read():
            try:
                value = account("session")
                if type(value) is dict and type(value.get("result") or {}) is dict:
                    reply.append(value)
            except Exception:
                pass
            finally:
                slots.release()
                ready.set()

        try:
            threading.Thread(target=read, name="reef-session-read", daemon=True).start()
        except RuntimeError:
            slots.release()
            return denied
        if not ready.wait(self.session_timeout):
            return {**denied, "reason": "session_check_timeout"}
        return reply[0] if reply else denied

    def _session(self, action, arguments, *, monitor=False):
        denied = {"status": "rejected", "reason": "session_revoked", "result": None}
        if self._account is None:
            if action == "password_change":
                return {**denied, "reason": "managed_account_required"}
            return None
        with self._session_lock:
            if self._changing:
                return {**denied, "reason": "session_check_busy"}
            epoch = self._epoch
        slots = self._monitor_check if monitor else self._lanes[_lane(action)].checks
        session = self._observe_session(slots)
        if session.get("reason") in {"session_check_busy", "session_check_timeout", "session_check_unavailable"}:
            return {**denied, "reason": session["reason"]}
        data = session.get("result") or {}
        with self._session_lock:
            if self._changing or self._epoch != epoch:
                return {**denied, "reason": "session_check_busy"}
            if not epoch or epoch != data.get("epoch") or session.get("status") != "known":
                self._epoch = None
                return denied
            if action != "password_change":
                if not data.get("password_change_required"):
                    return None
                if action == "bridge_ping":
                    return {"status": "known", "reason": None,
                            "result": {"bridge_version": BRIDGE_VERSION, "password_change_required": True}}
                return {**denied, "reason": "password_change_required"}
            if set(arguments) != {"password"}:
                return {**denied, "reason": "invalid_new_password"}
            self._changing = True
        try:
            changed = self._account("change_password", epoch=epoch, password=arguments["password"])
            if changed["status"] != "known":
                return changed
            with self._session_lock:
                self._epoch = changed["result"]["epoch"]
            return {"status": "known", "reason": None, "result": {"password_change_required": False}}
        except Exception:
            return {"status": "unknown", "reason": "account_operation_pending", "result": None}
        finally:
            with self._session_lock:
                self._changing = False

    def dispatch_one(self, action: str, arguments: dict) -> dict:
        if action not in ALLOWED_ACTIONS:
            return {"status": "rejected", "result": None, "reason": "bridge_action_not_allowed"}
        if type(arguments) is not dict:
            return {"status": "rejected", "result": None, "reason": "invalid_bridge_request"}
        guarded = self._session(action, arguments)
        if guarded is not None:
            return guarded
        if action == "bridge_ping":
            return {
                "status": "known",
                "result": {
                    "bridge_version": BRIDGE_VERSION,
                    "platform": sys.platform,
                    "build": build_identity(),
                    "managed_login": self._account is not None,
                    "pid": os.getpid(),
                },
                "reason": None,
            }
        timeout = SLOW_TIMEOUT_SECONDS if action in SLOW_ACTIONS else DEFAULT_TIMEOUT_SECONDS
        handed_off = False
        def create_client(seconds):
            if self.socket_path is not None:
                return self.client_factory(self.core_root, seconds, socket_path=self.socket_path)
            return self.client_factory(self.core_root, seconds)

        try:
            if action == "snapshot_bundle":
                return fetch_snapshot_bundle(_SnapshotReader(create_client, timeout), arguments)
            client = create_client(timeout)
            handed_off = True
            return client.request(action, **arguments)
        except PermissionError:
            return {"status": "rejected", "result": None, "reason": "service_permission_denied"}
        except Exception as error:
            if not handed_off and isinstance(error, OSError) and not isinstance(error, TimeoutError):
                return {"status": "rejected", "result": None, "reason": "service_unavailable"}
            # No private text or diagnostics. Preserve the original ID after a lost reply.
            op = arguments.get("operation_id")
            return {"status": "unknown", "result": {"operation_id": op} if type(op) is str else None,
                    "reason": "service_reply_unknown"}

    def _handle_frame(self, request_id, action, arguments, start_by):
        if time.monotonic() > start_by:
            reply = {"status": "rejected", "reason": "bridge_queue_expired", "result": None}
        else:
            reply = self.dispatch_one(action, arguments)
        self._emit({"id": request_id, "reply": reply})

    def process_line(self, raw_line: bytes) -> None:
        if not raw_line or not raw_line.strip():
            return
        if len(raw_line) > MAX_INPUT_LINE_BYTES:
            self._emit({
                "id": None,
                "reply": {"status": "rejected", "result": None, "reason": "bridge_frame_too_large"},
            })
            return
        try:
            frame = json.loads(raw_line.decode("utf-8"), object_pairs_hook=_frame_object,
                               parse_float=_finite_number, parse_constant=_finite_number)
            # An escaped unpaired surrogate decodes successfully but cannot
            # be carried by the UTF-8 service or acknowledged by this bridge.
            if b"\\u" in raw_line:
                json.dumps(frame, ensure_ascii=False).encode("utf-8")
        except (ValueError, RecursionError):
            self._emit({
                "id": None,
                "reply": {"status": "rejected", "result": None, "reason": "invalid_bridge_json"},
            })
            return
        if not isinstance(frame, dict):
            self._emit({
                "id": None,
                "reply": {"status": "rejected", "result": None, "reason": "invalid_bridge_request"},
            })
            return
        request_id = frame.get("id")
        action = frame.get("action")
        arguments = frame.get("arguments", {})
        lane = frame.get("lane", "normal")
        if (
            type(request_id) is not str
            or not 1 <= len(request_id) <= 128
            or type(action) is not str
            or type(arguments) is not dict
            or lane not in ("normal", "priority")
        ):
            self._emit({
                "id": request_id if isinstance(request_id, str) else None,
                "reply": {"status": "rejected", "result": None, "reason": "invalid_bridge_request"},
            })
            return

        # The protocol-v1 lane field is only a hint. The host owns classification.
        if not self._lanes[_lane(action)].submit(len(raw_line), self._handle_frame, request_id, action,
                                                arguments, time.monotonic() + QUEUE_SECONDS):
            self._emit({"id": request_id, "reply": {
                "status": "rejected", "reason": "bridge_overloaded", "result": None}})

    def _serve_managed(self):
        """Close revoked SSH sessions even while a client is idle or mid-frame."""
        live = self.input_stream.fileno()
        buffered = bytearray()

        def observe():
            while not self._stopping.wait(self.session_poll):
                guard = self._session("bridge_ping", {}, monitor=True)
                if guard and guard["status"] != "known" and guard.get("reason") != "session_check_busy":
                    self._stopping.set()
                    return

        threading.Thread(target=observe, name="reef-session-monitor", daemon=True).start()
        while not self._stopping.is_set():
            if not select.select([live], [], [], min(.25, self.session_poll))[0]:
                continue
            chunk = os.read(live, 65536)
            if not chunk:
                break
            buffered.extend(chunk)
            while (end := buffered.find(b"\n")) >= 0:
                self.process_line(bytes(buffered[:end + 1]))
                del buffered[:end + 1]
            if len(buffered) > MAX_INPUT_LINE_BYTES:
                break

    def serve_forever(self) -> int:
        try:
            if self._account is not None:
                self._serve_managed()
                return 0
            while not self._stopping.is_set():
                line = self.input_stream.readline(MAX_INPUT_LINE_BYTES + 1)
                if not line:
                    break
                if len(line) > MAX_INPUT_LINE_BYTES and not line.endswith(b"\n"):
                    # Drain remainder of oversized line safely before rejecting.
                    while True:
                        chunk = self.input_stream.readline(65536)
                        if not chunk or chunk.endswith(b"\n"):
                            break
                    self._emit({
                        "id": None,
                        "reply": {"status": "rejected", "result": None, "reason": "bridge_frame_too_large"},
                    })
                    continue
                self.process_line(line)
        finally:
            self.close()
        return 0

    def close(self) -> None:
        self._stopping.set()
        for lane in self._lanes.values():
            lane.pool.shutdown(wait=True, cancel_futures=False)
        self._output_closed.set()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Owner-private NDJSON stdio bridge for REEF Desktop")
    parser.add_argument("--root", type=Path, default=None, help="Private Core profile root directory")
    parser.add_argument("--socket", type=Path, default=None,
                        help="Shared Core control socket path for non-admin SSH clients")
    args = parser.parse_args(argv)
    if args.root is None and args.socket is None:
        parser.error("either --root or --socket is required")

    bridge = DesktopBridge(args.root, socket_path=args.socket)

    def _stop(_signum, _frame):
        bridge._stopping.set()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    return bridge.serve_forever()


if __name__ == "__main__":
    raise SystemExit(main())
