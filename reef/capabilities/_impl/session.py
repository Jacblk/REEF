"""Dispatch only explicitly registered capabilities under current authorization."""

from dataclasses import dataclass
import re
from uuid import UUID

from reef.capabilities.contracts import (COMMAND_BYTES, CommandSpec, Field, FrameTooLarge, Outcome, fields_schema,
                                         json_copy, response, validate_fields)


NAME = re.compile(r"[a-z][a-z0-9_.-]{0,63}")
OPERATION = re.compile(r"[0-9a-f]{32}")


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

    def __init__(self, context, adapters, *, authorize, discover=None):
        if not isinstance(context, Context) or not callable(authorize):
            raise ValueError("Trusted context and authorization policy are required")
        if discover is not None and not callable(discover):
            raise ValueError("Dynamic discovery requires a trusted adapter supplier")
        self.context = context
        self._adapters = {}
        for adapter in adapters:
            self._validate_adapter(adapter)
            if adapter.name in self._adapters:
                raise ValueError("Invalid, duplicate, or differently bound capability")
            self._adapters[adapter.name] = adapter
        self._authorize = authorize
        self._discover = discover
        if discover is not None:
            if "tools" in self._adapters:
                raise ValueError("Dynamic discovery reserves the tools capability")
            self._adapters["tools"] = _Discovery(self)

    def _validate_adapter(self, adapter):
        if (type(adapter.name) is not str or NAME.fullmatch(adapter.name) is None
                or type(adapter.version) is not int or adapter.version < 1
                or adapter.context != self.context or not adapter.commands
                or any(type(action) is not str or NAME.fullmatch(action) is None
                       or not isinstance(spec, CommandSpec) for action, spec in adapter.commands.items())):
            raise ValueError("Invalid or differently bound capability")

    def _candidates(self):
        """Suppliers construct facades only; installation is a separate command."""
        result = {}
        if self._discover is not None:
            for adapter in self._discover():
                self._validate_adapter(adapter)
                if adapter.name == "tools" or adapter.name in result:
                    raise ValueError("Invalid dynamic capability name")
                result[adapter.name] = adapter
        return result

    def _resolve(self, name):
        if name in self._adapters:
            return self._adapters[name]
        # Rebuild a facade after restart. This never runs an install or a tool
        # operation, and execute/lookup still check the current action grant.
        try:
            adapter = self._candidates().get(name)
            if adapter is not None:
                self._adapters[name] = adapter
            return adapter
        except Exception:
            return None

    def _applicable(self, adapter, action):
        hook = getattr(adapter, "applicable", None)
        if not callable(hook):
            return True
        try:
            return hook(action) is True
        except Exception:
            return False

    def _describe_adapter(self, name, adapter):
        lookup_allowed = self._allowed(name, "lookup", None)
        commands = {action: spec.describe() for action, spec in adapter.commands.items()
                    if (spec.lookup_argument is None or lookup_allowed) and self._allowed(name, action, None)
                    and self._applicable(adapter, action)}
        # A stateful adapter can filter the authorized catalog against one
        # observation. Never cache a filter across descriptions or execution.
        visible = getattr(adapter, "applicable_actions", None)
        if commands and callable(visible):
            try:
                selected = frozenset(visible(frozenset(commands)))
                commands = {key: spec for key, spec in commands.items() if key in selected}
            except Exception:
                commands = {}
        if not commands and not lookup_allowed:
            return None
        return {"name": name, "version": adapter.version, "commands": commands,
                "lookup_allowed": lookup_allowed,
                "lookup_effects": list(getattr(adapter, "lookup_effects", ())),
                "lookup_output_schema": fields_schema(getattr(adapter, "lookup_fields", None))}

    def _allowed(self, name, action, arguments, operation_id=None):
        try:
            return self._authorize(self.context, name, action, json_copy(arguments), operation_id) is True
        except Exception:
            return False

    def describe(self):
        result = []
        for name, adapter in sorted(self._adapters.items()):
            description = self._describe_adapter(name, adapter)
            if description is not None:
                result.append(description)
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
        if type(capability) is not str or (adapter := self._resolve(capability)) is None:
            return response("rejected", "capability_unavailable")
        try:
            command = json_copy(command, COMMAND_BYTES)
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
            if spec.lookup_argument is not None:
                original = command["arguments"].get(spec.lookup_argument)
                if spec.mutating or type(original) is not str or OPERATION.fullmatch(original) is None:
                    raise ValueError("An original operation ID is required")
        except FrameTooLarge:
            return response("rejected", "command_too_large")
        except (ValueError, TypeError, RecursionError, UnicodeError):
            return response("rejected", "invalid_command")
        if not self._allowed(capability, command["action"], command["arguments"], operation):
            return response("rejected", "not_authorized")
        if spec.lookup_argument is not None and not self._allowed(capability, "lookup", {}, original):
            return response("rejected", "not_authorized")
        reference = None if operation is None else {
            "principal": self.context.principal, "scope": self.context.scope,
            "capability": capability, "version": adapter.version, "operation_id": operation}
        return self._observe(lambda: adapter.execute(command["action"], command["arguments"], operation),
                             reference, spec.result_fields)

    def _operation_ref(self, operation_ref):
        ref = json_copy(operation_ref)
        if (type(ref) is not dict or set(ref) != {"principal", "scope", "capability", "version", "operation_id"}
                or ref["principal"] != self.context.principal or ref["scope"] != self.context.scope
                or type(ref["capability"]) is not str
                or type(ref["version"]) is not int or type(ref["operation_id"]) is not str
                or OPERATION.fullmatch(ref["operation_id"]) is None):
            raise ValueError("Invalid operation reference")
        adapter = self._resolve(ref["capability"])
        if adapter is None or adapter.version != ref["version"]:
            raise ValueError("Incompatible operation reference")
        return ref, adapter

    def lookup(self, operation_ref):
        try:
            ref, adapter = self._operation_ref(operation_ref)
        except (ValueError, TypeError, RecursionError, UnicodeError):
            return response("rejected", "invalid_operation_reference")
        if not self._allowed(ref["capability"], "lookup", {}, ref["operation_id"]):
            return response("rejected", "not_authorized")
        return self._observe(lambda: adapter.lookup(ref["operation_id"]), ref,
                             getattr(adapter, "lookup_fields", None))

    def operation_refused(self, operation_ref, outcome):
        """Classify a recorded original refusal. A denied lookup alone proves nothing."""
        try:
            ref, adapter = self._operation_ref(operation_ref)
            observed = json_copy(outcome)
            if (type(observed) is not dict or observed.get("status") != "rejected"
                    or observed.get("operation") != ref or observed.get("result") is not None
                    or type(observed.get("reason")) is not str):
                return False
            hook = getattr(adapter, "operation_refused", None)
            return callable(hook) and hook(ref["operation_id"], observed) is True
        except Exception:
            return False

    def operation_complete(self, operation_ref, outcome):
        """Ask the trusted adapter to classify an already authorized observation.

        ``known`` alone never proves a mutating operation has ended. An adapter
        may supply ``operation_complete(operation_id, outcome)`` to affirm that
        its original operation is terminal. The hook must be observational and
        must not dispatch, retry, refresh credentials or return new result data.
        Missing, invalid or failing evidence remains incomplete. This method is
        a coordinator seam, not a model-visible command or a new lookup grant.
        """
        try:
            ref, adapter = self._operation_ref(operation_ref)
            observed = json_copy(outcome)
            if (type(observed) is not dict or observed.get("status") != "known"
                    or observed.get("operation") != ref or type(observed.get("result")) is not dict):
                return False
            hook = getattr(adapter, "operation_complete", None)
            return callable(hook) and hook(ref["operation_id"], observed) is True
        except Exception:
            return False


class _Discovery:
    """Attach only trusted, currently supplied facades in this exact context."""

    name, version = "tools", 1
    commands = {
        "discover": CommandSpec("Discover additional capabilities available in this delegated environment.",
                                {}, result_fields={"capabilities": Field(list)}),
        "connect": CommandSpec("Connect a discovered capability by name; this grants no new authority.",
                               {"capability": Field(str, pattern=NAME.pattern)},
                               result_fields={"capability": Field(dict)}),
    }

    def __init__(self, session):
        self.session, self.context = session, session.context

    def execute(self, action, arguments, operation_id):
        candidates = self.session._candidates()
        if action == "discover":
            result = [description for name, adapter in sorted(candidates.items())
                      if (description := self.session._describe_adapter(name, adapter)) is not None]
            return Outcome("known", {"capabilities": result})
        name = arguments["capability"]
        adapter = candidates.get(name)
        if adapter is None or (description := self.session._describe_adapter(name, adapter)) is None:
            return Outcome("rejected", reason="capability_unavailable")
        existing = self.session._adapters.get(name)
        if existing is not None and existing.version != adapter.version:
            return Outcome("rejected", reason="capability_version_changed")
        self.session._adapters[name] = existing or adapter
        return Outcome("known", {"capability": description})

    def lookup(self, operation_id):
        return Outcome("unknown", reason="no_durable_operations")
