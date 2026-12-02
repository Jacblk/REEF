"""One authored, bounded task policy over the public capability Interface.

The supervisor may host this dedicated workflow, but every capability call in a
Habitat visit crosses the authenticated guest relay. No operator checkpoint or
private task content is supplied when constructing a new workflow.
"""

import hashlib
import json
from uuid import UUID, uuid5


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).encode("ascii")


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def operation_id(task_id, label):
    return uuid5(UUID(task_id), "reef-task-v1:" + label).hex


def reference(context, capability, operation):
    return {"principal": context.principal, "scope": context.scope,
            "capability": capability, "version": 1, "operation_id": operation}


class Uncertain(Exception):
    """Stop this visit without inferring that a dispatched effect failed."""


class TaskWorkflow:
    def __init__(self, session, *, source_sha256, decision="perform", trace=None):
        if decision not in ("perform", "defer", "decline"):
            raise ValueError("Unbound authored decision")
        self.session, self.source_sha256, self.decision = session, source_sha256, decision
        self.trace = trace or (lambda row: None)
        self.task = None

    def call(self, capability, action, arguments, operation=None):
        command = {"version": 1, "action": action, "arguments": arguments}
        if operation is not None:
            command["operation_id"] = operation
        result = self.session.execute(capability, command)
        self.trace({"kind": "call", "capability": capability, "command": command, "response": result})
        return result

    def lookup(self, ref):
        response = self.session.lookup(ref)
        self.trace({"kind": "lookup", "reference": ref, "response": response})
        return response

    @staticmethod
    def known(response):
        if response["status"] != "known":
            raise Uncertain(response.get("reason") or response["status"])
        return response["result"]

    def recover(self):
        capabilities = self.session.describe()
        self.trace({"kind": "discovery", "capabilities": capabilities})
        if {item["name"] for item in capabilities} != {"memory", "rules", "cognition", "messaging", "wakeup"}:
            raise Uncertain("capability_discovery_incomplete")
        found = self.known(self.call("memory", "discover", {}))
        self.task = self.known(self.call("memory", "read", {"task_id": found["task_id"]}))["task"]
        binding = self.task["binding"]
        if binding["source_sha256"] != self.source_sha256 or digest(binding["fixture"]) != binding["fixture_sha256"]:
            raise Uncertain("source_binding_changed")
        return self.task

    def save(self, event, data, label=None):
        task_id = self.task["binding"]["task_id"]
        operation = operation_id(task_id, "memory:" + (label or event))
        previous = next((row for row in self.task["history"] if row["operation_id"] == operation), None)
        if previous is not None:
            original = self.lookup(reference(self.session.context, "memory", operation))
            receipt = self.known(original)["receipt"]
            if receipt != previous or receipt["event"] != event or receipt["data"] != data:
                raise Uncertain("original_memory_operation_conflict")
            # Its original expected version belongs to its immutable request.
            # A current version must never be substituted into that request.
            return original
        response = self.call("memory", "transition", {
            "task_id": task_id, "expected_version": self.task["version"], "event": event, "data": data,
        }, operation)
        if response["status"] == "unknown":
            response = self.lookup(reference(self.session.context, "memory", operation))
        self.known(response)
        self.task = self.known(self.call("memory", "read", {"task_id": task_id}))["task"]
        return response

    def rules(self):
        current = self.known(self.call("rules", "read", {}))
        expected = self.task["binding"]["rule_ref"]
        observed = {"generation": current["generation"], "head_sha256": current["head_sha256"],
                    "rule_version": current["rule"]["rule_version"], "rule_sha256": current["rule"]["rule_sha256"]}
        if current["generation"] != 7 or observed != expected:
            raise Uncertain("rule_binding_changed")

    def effect(self, slot, capability, action, arguments):
        task_id = self.task["binding"]["task_id"]
        ref = reference(self.session.context, capability, operation_id(task_id, slot))
        intent = {"slot": slot, "operation": ref, "request_sha256": digest(arguments)}
        old = self.task["intents"].get(slot)
        if old is None:
            self.save("intent", intent, "intent:" + slot)
            response = self.call(capability, action, arguments, ref["operation_id"])
        else:
            if old != intent:
                raise Uncertain("durable_intent_changed")
            response = self.lookup(ref)
        data = {"slot": slot, "status": response["status"],
                "reason": response.get("reason") or "observed"}
        if response["status"] == "known":
            data["receipt_sha256"] = digest(response["result"])
        observations = [row for row in self.task["observations"] if row["slot"] == slot]
        if data not in observations:
            self.save("observation", data, ("reconciled:" if observations else "observation:") + slot)
        return response, ref

    def window(self, visit):
        slot = "visit-" + str(visit)
        response, ref = self.effect(slot, "wakeup", "register", {
            "delay_seconds": 5, "width_seconds": 180, "purpose": slot})
        row = self.known(response)
        if row["state"] != "pending" or row["operation"] != ref["operation_id"]:
            raise Uncertain("original_window_unavailable")
        return ref["operation_id"]

    def waiting(self, visit, reason):
        self.save("waiting", {"state": "unknown", "reason": reason[:160]}, "waiting:" + str(visit))
        return {"state": "unknown", "next_opportunity": None, "reason": reason}

    def run(self, visit):
        if type(visit) is not int or visit not in (1, 2, 3):
            raise ValueError("Only three visits are supported")
        try:
            self.recover()
            if self.task["state"] in ("completed", "deferred", "declined"):
                return {"state": self.task["state"], "next_opportunity": None}
            self.rules()
            return (self.intake if visit == 1 else self.execute if visit == 2 else self.confirm)()
        except Uncertain as error:
            if self.task is not None:
                try:
                    return self.waiting(visit, str(error))
                except Uncertain:
                    pass
            return {"state": "unknown", "next_opportunity": None, "reason": str(error)}

    def intake(self):
        binding = self.task["binding"]
        items = self.known(self.call("messaging", "inbox", {"kind": "request"}))["items"]
        if (len(items) != 1 or items[0]["sender"] != "A" or items[0]["recipient"] != "B"
                or items[0]["scope"] != binding["scope"]
                or items[0]["operation_id"] != binding["request_ref"]["operation_id"]
                or items[0]["payload"] != {"task_id": binding["task_id"],
                    "fixture_sha256": binding["fixture_sha256"], "non_binding": True}):
            raise Uncertain("request_unavailable_or_conflicting")
        self.save("decision", {"choice": self.decision,
                               "reason": "Authored bounded private task policy; no collaboration commitment."})
        if self.decision != "perform":
            return {"state": "deferred" if self.decision == "defer" else "declined", "next_opportunity": None}
        args = {"task_id": binding["task_id"], "fixture_sha256": binding["fixture_sha256"],
                "source_sha256": binding["source_sha256"], "rule_sha256": binding["rule_ref"]["rule_sha256"],
                "projection": binding["fixture"]}
        response, _ = self.effect("cognition", "cognition", "submit", args)
        if response["status"] == "rejected":
            raise Uncertain(response["reason"])
        window = self.window(2)
        self.save("checkpoint", {"visit": 1, "state": "recoverable", "reason": "Recover original cognition operation."},
                  "checkpoint:1")
        return {"state": "recoverable", "next_opportunity": window}

    def execute(self):
        from experiments.task_lifecycle.task_cognition import validate_candidate
        binding = self.task["binding"]
        intent = self.task["intents"].get("cognition")
        if intent is None:
            raise Uncertain("cognition_intent_missing")
        original = self.known(self.lookup(intent["operation"]))
        if original.get("state") != "candidate":
            raise Uncertain("original_candidate_unavailable")
        try:
            candidate = validate_candidate(original["candidate"])
        except (ValueError, TypeError):
            raise Uncertain("candidate_rejected") from None
        if candidate["operation"] not in binding["fixture"]["allowed_operations"]:
            raise Uncertain("candidate_operation_not_permitted")
        candidate_sha = digest(candidate)
        self.save("candidate", {"operation": candidate["operation"], "input_sha256": binding["fixture_sha256"],
                                "candidate_sha256": candidate_sha, "provenance": intent["operation"]})
        first, second = binding["fixture"]["measurements"]
        result = {"operation": candidate["operation"],
                  "value": (first > second) - (first < second) if candidate["operation"] == "compare" else first + second}
        result_sha = digest(result)
        self.save("result", {**result, "result_sha256": result_sha, "candidate_sha256": candidate_sha})
        response, ref = self.effect("result", "messaging", "send_result", {
            "task_id": binding["task_id"], "fixture_sha256": binding["fixture_sha256"],
            "result_digest": result_sha, "result": result})
        if response["status"] == "unknown":
            response = self.lookup(ref)
        receipt = self.known(response)["receipt"]
        self.save("delivery", {"message": ref, "result_sha256": result_sha, "receipt_sha256": digest(receipt)})
        window = self.window(3)
        self.save("checkpoint", {"visit": 2, "state": "waiting", "reason": "Await identified recipient acknowledgement."},
                  "checkpoint:2")
        return {"state": "waiting", "next_opportunity": window}

    def confirm(self):
        binding, result, delivery = self.task["binding"], self.task["result"], self.task["delivery"]
        if not result or not delivery:
            raise Uncertain("result_delivery_unavailable")
        items = self.known(self.call("messaging", "inbox", {"kind": "acknowledgement"}))["items"]
        expected = {"task_id": binding["task_id"], "result_operation": delivery["message"]["operation_id"],
                    "result_digest": result["result_sha256"], "acknowledged": True}
        if (len(items) != 1 or items[0]["sender"] != "A" or items[0]["recipient"] != "B"
                or items[0]["scope"] != self.session.context.scope or items[0]["payload"] != expected):
            raise Uncertain("acknowledgement_missing_or_conflicting")
        item = items[0]
        ack = {"sender": "A", "task_id": binding["task_id"], "result_operation": delivery["message"],
               "result_sha256": result["result_sha256"], "message_operation": {
                   "principal": "A", "scope": self.session.context.scope, "capability": "messaging",
                   "version": 1, "operation_id": item["operation_id"]}, "receipt_sha256": digest(item)}
        self.save("acknowledgement", ack)
        self.save("completion", {"acknowledgement_sha256": digest(ack), "result_sha256": result["result_sha256"]})
        return {"state": "completed", "next_opportunity": None}


def a_worker(session, task_id, fixture_sha256, phase):
    """Called inside an actual A identity worker; deterministic, not a Habitat."""
    def call(action, args, label=None):
        command = {"version": 1, "action": action, "arguments": args}
        if label:
            command["operation_id"] = operation_id(task_id, label)
        return session.execute("messaging", command)
    if phase == "request":
        return call("send_request", {"task_id": task_id, "fixture_sha256": fixture_sha256,
                                     "non_binding": True}, "request")
    if phase != "acknowledge":
        raise ValueError("Unsupported A worker phase")
    inbox = call("inbox", {"kind": "result"})
    if inbox["status"] != "known":
        return inbox
    items = inbox["result"]["items"]
    if len(items) != 1:
        raise ValueError("A has no single identified result")
    row, payload = items[0], items[0]["payload"]
    if (row["sender"] != "B" or row["recipient"] != "A" or row["scope"] != session.context.scope
            or payload["task_id"] != task_id or payload["fixture_sha256"] != fixture_sha256
            or digest(payload["result"]) != payload["result_digest"]
            or payload["result"] not in ({"operation": "compare", "value": -1}, {"operation": "sum", "value": 46})):
        raise ValueError("A rejected the task reference, result or digest")
    return call("send_acknowledgement", {"task_id": task_id, "result_operation": row["operation_id"],
                                        "result_digest": payload["result_digest"], "acknowledged": True}, "acknowledgement")
