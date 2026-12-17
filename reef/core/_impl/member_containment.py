"""Member requests for a bounded, reviewed lifecycle control."""

from reef._foundation import digest
from reef.capabilities.contracts import CommandSpec, Field, Outcome

from .decision_execution import InvalidControl


class MemberContainmentAdapter:
    name, version = "containment", 1
    commands = {
        "read": CommandSpec("Read your member ID and Core's current Unix time in nanoseconds.", {}),
        "request": CommandSpec(
            "Ask for a temporary emergency stop, suspension or isolation. Omit member_id for yourself. "
            "Specify a printable reason, scope (usually member_execution) and a future Unix expiry in "
            "nanoseconds. Only an approved request can take effect. It can interrupt the target activity. "
            "This cannot terminate a member or delete data.",
            {"control": Field(str, choices=("emergency_stop", "suspend", "isolate")),
             "member_id": Field(str, required=False, pattern="[0-9a-f]{32}"),
             "reason": Field(str, max_length=160),
             "scope": Field(str, pattern="[a-z][a-z0-9_]{0,63}"),
             "expires_at_ns": Field(int, minimum=1, maximum=2**63 - 1)},
            mutating=True, effects=("temporary_containment", "activity_interrupt")),
        "receipt": CommandSpec(
            "Read your original containment decision by operation ID. This never requests another review.",
            {"operation_id": Field(str, pattern="[0-9a-f]{32}")}, lookup_argument="operation_id"),
    }

    def __init__(self, context, core):
        self.context, self.core = context, core

    def _key(self, operation_id):
        # Like member habitat operations, keep delegated IDs out of the operator namespace.
        return digest([self.name, self.context.scope, self.context.principal, operation_id])[:32]

    def _project(self, operation_id, reply):
        value = reply.get("result")
        if value is not None:
            # A peer's activity and any other actor's control scope are private.
            keys = ("action", "state", "member_id", "executed", "effective", "model_consulted", "expires_at_ns")
            fields = {key: value[key] for key in keys if key in value}
            if value.get("member_id") == self.context.principal and "activity_interrupt" in value:
                fields["activity_interrupt"] = value["activity_interrupt"]
            value = {**fields, "operation_id": operation_id}
        return Outcome(reply["status"], value, reply.get("reason"))

    def execute(self, action, arguments, operation_id):
        member = self.context.principal
        if action == "read":
            return Outcome("known", {"member_id": member, "now_ns": self.core._decision_clock()})
        if action == "receipt":
            return self.lookup(arguments["operation_id"])
        if action != "request":
            return Outcome("rejected", reason="invalid_command")
        try:
            reply = self.core.execute_decision(
                arguments["control"], self._key(operation_id), actor={"kind": "member", "member_id": member},
                member_id=arguments.get("member_id", member), reason=arguments["reason"],
                scope=arguments["scope"], expires_at_ns=arguments["expires_at_ns"])
        except InvalidControl:
            return Outcome("rejected", reason="invalid_command")
        return self._project(operation_id, reply)

    def lookup(self, operation_id):
        member = self.context.principal
        if not self.core._member_available(member):
            return Outcome("rejected", reason="member_unavailable")
        return self._project(operation_id, self.core._decisions.member_control_receipt(member, self._key(operation_id)))

    def operation_complete(self, operation_id, observed):
        receipt = self.lookup(operation_id)
        return (receipt.status == "known" and receipt.result == observed.get("result")
                and receipt.reason == observed.get("reason"))
