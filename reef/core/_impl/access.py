"""Coordinate managed Linux identities with the private Core human registry."""

import json
import socket
import sqlite3
import struct

from reef._foundation import digest, status_deadline
from . import domain_receipts, local_rpc


class AccountClient:
    """One bounded local request. Only the root broker may receive credentials."""

    def __init__(self, path):
        self.path = str(path)

    def __call__(self, action, **arguments):
        sent = False
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as peer:
                deadline = status_deadline(15)
                local_rpc.limit_wait(peer, deadline)
                peer.connect(self.path)
                _, uid, _ = struct.unpack("3i", peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
                if uid != 0:
                    raise PermissionError("Untrusted account service")
                local_rpc.limit_wait(peer, deadline)
                sent = True
                peer.sendall(json.dumps({"action": action, "arguments": arguments}).encode() + b"\n")
                reply = local_rpc.receive(peer, 4096, deadline)
                if type(reply) is dict and reply.get("status") in ("known", "rejected", "unknown"):
                    return reply
        except (OSError, ValueError, RecursionError):
            pass
        return {"status": "unknown" if sent else "rejected", "result": None,
                "reason": "account_operation_pending" if sent else "account_service_unavailable"}


def _reject(reason):
    return {"status": "rejected", "result": None, "reason": reason}


class ManagedAccounts:
    """Distinguish legacy UID bindings from broker-managed Linux accounts."""

    def __init__(self, humans):
        self.humans = humans
        self.host = None
        self._synchronized = {}

    def _call(self, action, **args):
        if self.host is None:
            return _reject("account_service_unavailable")
        return self.host(action, **args)

    def _account(self, action, human, op):
        return self._call(action, login_name=human["login_name"], linux_uid=human["linux_uid"], operation_id=op)

    def login_ready(self, human):
        if not human.get("login_name"):
            return True
        return self._call("login_ready", login_name=human["login_name"],
                          linux_uid=human["linux_uid"])["status"] == "known"

    def synchronize(self, human):
        if not human.get("login_name") or human["state"] not in ("active", "suspended"):
            return None
        key = human["human_id"]
        revision = human["access_revision"]
        if not revision or self._synchronized.get(key) == revision:
            return None
        action = "suspend" if human["state"] == "suspended" else "resume"
        reply = self._account(action, human, digest(["linux", key, revision])[:32])
        if reply["status"] == "known":
            self._synchronized[key] = revision
        return reply

    def recover(self):
        if self.host is not None:
            for op, pending in self.humans.pending_logins():
                self._provision(self.humans.admin_id, op, pending, observe_only=True)
            for human in self.humans.list_humans(caller_human_id=self.humans.admin_id)["result"]["humans"]:
                self.synchronize(human)

    def remove(self, human, operation_id):
        return self._account("delete", human, operation_id)

    def _cancel(self, op, fields):
        # The broker requires the original creation marker and no issued password.
        canceled = self._call("cancel", operation_id=op, **fields)
        if canceled["status"] != "known":
            return canceled
        self.humans.finish_account_change(op, "human_provision", "rejected", "linux_uid_in_use")
        return _reject("linux_uid_in_use")

    def _provision(self, actor, op, pending, *, observe_only=False):
        fields = pending["result"]
        if pending["reason"] == "account_cancellation_pending":
            return self._cancel(op, fields)
        login = fields["login_name"]
        created = self._call("prepared" if observe_only else "prepare", login_name=login, operation_id=op)
        if created["status"] != "known":
            if created["status"] == "rejected" and created["reason"] != "account_service_unavailable":
                self.humans.finish_account_change(op, "human_provision", "rejected", created["reason"])
            return created
        uid = created["result"]["linux_uid"]
        if not domain_receipts.authorized():
            return _reject("human_not_authorized")
        result = self.humans.add_human(actor, **fields, linux_uid=uid, operation_id=op)
        if result.get("reason") == "account_cancellation_pending":
            return self._cancel(op, result["result"])
        return result

    def _confirm(self, operation_id, action, *, status=None, reason=None):
        try:
            if action == "human_reset_password":
                self.humans.finish_account_change(operation_id, action, status, reason)
            else:
                self.humans.confirm_host_change(operation_id, action)
        except (OSError, ValueError, sqlite3.Error):
            # The host has completed the command. Preserve the one-time
            # reply even if only the service index can record that fact.
            pass

    def manage(self, actor, action, operation_id, *, human_id=None, login_name=None, display_name=None):
        if not self.humans.is_admin(actor):
            return _reject("admin_required")
        if action in ("human_provision", "human_reset_password"):
            if self.host is None:
                return _reject("account_service_unavailable")
            fields = ({"login_name": login_name, "display_name": display_name} if action == "human_provision"
                      else {"human_id": human_id})
            result = self.humans.reserve_account_change(actor, operation_id, action, fields)
            if result["status"] == "rejected":
                return result
            domain_receipts.admitted(operation_id)
            if not domain_receipts.authorized():
                return _reject("human_not_authorized")
            if action == "human_provision":
                if result["status"] != "known":
                    result = self._provision(actor, operation_id, result)
                if result["status"] != "known":
                    return result
                human_id = result["result"]["human"]["human_id"]
        if action in ("human_suspend", "human_resume"):
            result = self.humans.set_suspended(actor, human_id, action == "human_suspend", operation_id)
            if result["status"] != "known":
                return result
            domain_receipts.admitted(operation_id)
            # A stale receipt may describe a superseded transition. Only project
            # the latest durable state to the host, even on an old retry.
            human = self.humans.get(human_id)
            synced = self.synchronize(human)
            if synced and synced["status"] != "known":
                return {"status": "unknown", "reason": "account_sync_pending",
                        "result": {"human": human, "operation_id": operation_id}}
            self._confirm(operation_id, action)
            return result
        human = self.humans.get(human_id)
        if not human or not human.get("login_name") or human["state"] != "active":
            return _reject("managed_account_required")
        if not domain_receipts.authorized():
            return _reject("human_not_authorized")
        if result.get("host_confirmed"):
            return {"status": "known", "reason": None, "result": {"replayed": True,
                    "operation_id": operation_id, "human": human, "linux_uid": human["linux_uid"]}}
        reply = self._account("issue" if action == "human_provision" else "reset", human, operation_id)
        if action == "human_reset_password" and reply["status"] != "unknown":
            self._confirm(operation_id, action, status=reply["status"], reason=reply["reason"])
        if reply["status"] != "known":
            return {**reply, "result": {"human": human, "operation_id": operation_id}}
        if action == "human_provision":
            self._confirm(operation_id, action)
        # Never put this single response into an operation journal or profile.
        return {**reply, "result": {**reply["result"], "human": human, "operation_id": operation_id}}
