"""Dispatch only explicitly registered capabilities under current authorization."""

from dataclasses import dataclass
import re
from uuid import UUID

from .contracts import CommandSpec, Outcome, fields_schema, json_copy, validate_fields


NAME = re.compile(r"[a-z][a-z0-9_.-]{0,63}")
OPERATION = re.compile(r"[0-9a-f]{32}")


def response(status, reason=None, operation=None, result=None):
    return {"status": status, "reason": reason, "operation": operation, "result": result}


@dataclass(frozen=True)
class Context:
    """Trusted supervisor binding, not credentials supplied by an Agent."""

    principal: str
    scope: str
    guest_boot: str

    def __post_init__(self):
        for value in (self.principal, self.scope):
            if not isinstance(value, str) or not value.isprintable() or not value.strip() or len(value) > 128:
                raise ValueError("Invalid trusted session binding")
        if str(UUID(self.guest_boot)) != self.guest_boot:
            raise ValueError("Noncanonical guest boot")


class Session:
    """Public seam. Construction belongs to the trusted embedding application."""

    def __init__(self, context, adapters, *, authorize):
        if not isinstance(context, Context) or not callable(authorize):
            raise ValueError("Trusted context and authorization policy are required")
        self.context = context
        self._adapters = {}
        for adapter in adapters:
            if (type(adapter.name) is not str or NAME.fullmatch(adapter.name) is None
                    or type(adapter.version) is not int or adapter.version < 1
                    or adapter.name in self._adapters or adapter.context != context
                    or not adapter.commands or any(not isinstance(spec, CommandSpec)
                                                  for spec in adapter.commands.values())):
                raise ValueError("Invalid, duplicate, or differently bound capability")
            self._adapters[adapter.name] = adapter
        self._authorize = authorize

    def _allowed(self, name, action, arguments, operation_id=None):
        try:
            return self._authorize(self.context, name, action, json_copy(arguments), operation_id) is True
        except Exception:
            return False

    def describe(self):
        result = []
        for name, adapter in sorted(self._adapters.items()):
            commands = {action: spec.describe() for action, spec in adapter.commands.items()
                        if self._allowed(name, action, None)}
            lookup_allowed = self._allowed(name, "lookup", None)
            if commands or lookup_allowed:
                result.append({"name": name, "version": adapter.version, "commands": commands,
                               "lookup_allowed": lookup_allowed,
                               "lookup_effects": list(getattr(adapter, "lookup_effects", ())),
                               "lookup_output_schema": fields_schema(getattr(adapter, "lookup_fields", None))})
        return json_copy(result)

    def _observe(self, call, reference, result_fields=None):
        try:
            outcome = call()
            if (not isinstance(outcome, Outcome) or outcome.status not in ("known", "unknown", "rejected")
                    or (outcome.result is not None and type(outcome.result) is not dict)
                    or (outcome.status == "known" and outcome.result is None)
                    or (outcome.reason is not None and (type(outcome.reason) is not str
                                                       or len(outcome.reason) > 160))):
                raise ValueError("Invalid adapter observation")
            if outcome.status == "known" and result_fields is not None:
                validate_fields(result_fields, outcome.result)
            return json_copy(response(outcome.status, outcome.reason, reference, outcome.result))
        except Exception:
            # The effect may already have happened. Never retry or infer noncommit.
            return response("unknown", "outcome_unavailable", reference)

    def execute(self, capability, command):
        if type(capability) is not str or capability not in self._adapters:
            return response("rejected", "capability_unavailable")
        adapter = self._adapters[capability]
        try:
            command = json_copy(command, 16384)
            if (type(command) is not dict or not {"version", "action", "arguments"} <= set(command)
                    or set(command) - {"version", "action", "arguments", "operation_id"}
                    or type(command["version"]) is not int or command["version"] != adapter.version
                    or type(command["action"]) is not str or command["action"] not in adapter.commands):
                raise ValueError("Invalid command envelope")
            spec = adapter.commands[command["action"]]
            spec.validate(command["arguments"])
            operation = command.get("operation_id")
            if spec.mutating:
                if type(operation) is not str or OPERATION.fullmatch(operation) is None:
                    raise ValueError("A durable operation ID is required")
            elif "operation_id" in command:
                raise ValueError("This query takes no operation ID")
        except (ValueError, TypeError, RecursionError, UnicodeError):
            return response("rejected", "invalid_command")
        if not self._allowed(capability, command["action"], command["arguments"], operation):
            return response("rejected", "not_authorized")
        reference = None if operation is None else {
            "principal": self.context.principal, "scope": self.context.scope,
            "capability": capability, "version": adapter.version, "operation_id": operation}
        return self._observe(lambda: adapter.execute(command["action"], command["arguments"], operation),
                             reference, spec.result_fields)

    def lookup(self, operation_ref):
        try:
            ref = json_copy(operation_ref)
            if (type(ref) is not dict or set(ref) != {"principal", "scope", "capability", "version", "operation_id"}
                    or ref["principal"] != self.context.principal or ref["scope"] != self.context.scope
                    or type(ref["capability"]) is not str or ref["capability"] not in self._adapters
                    or type(ref["version"]) is not int or type(ref["operation_id"]) is not str
                    or OPERATION.fullmatch(ref["operation_id"]) is None):
                raise ValueError("Invalid operation reference")
            adapter = self._adapters[ref["capability"]]
            if adapter.version != ref["version"]:
                raise ValueError("Incompatible operation reference")
        except (ValueError, TypeError, RecursionError, UnicodeError):
            return response("rejected", "invalid_operation_reference")
        if not self._allowed(ref["capability"], "lookup", {}, ref["operation_id"]):
            return response("rejected", "not_authorized")
        return self._observe(lambda: adapter.lookup(ref["operation_id"]), ref,
                             getattr(adapter, "lookup_fields", None))
