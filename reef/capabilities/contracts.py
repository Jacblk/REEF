"""Small typed contracts for trusted adapters; no wire transport or plugin loading."""

from dataclasses import dataclass
import json
import re


COMMAND_BYTES = 16384


class FrameTooLarge(ValueError):
    """A valid JSON value exceeds this interface's serialized byte budget."""


def response(status, reason=None, operation=None, result=None):
    return {"status": status, "reason": reason, "operation": operation, "result": result}


def json_copy(value, limit=32768):
    """Reject ambiguous/non-JSON values before copying across the interface."""
    def check(item):
        if type(item) is dict:
            if any(type(key) is not str for key in item):
                raise ValueError("JSON object keys must be strings")
            for child in item.values():
                check(child)
        elif type(item) is list:
            for child in item:
                check(child)
        elif item is not None and type(item) not in (str, int, float, bool):
            raise ValueError("Not a JSON value")
    check(value)
    raw = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    if len(raw) > limit:
        raise FrameTooLarge("Capability frame is too large")
    return json.loads(raw)


@dataclass(frozen=True)
class Field:
    """A primitive parameter with executable validation and a matching schema."""

    kind: type
    required: bool = True
    minimum: int | None = None
    maximum: int | None = None
    max_length: int | None = None
    pattern: str | None = None
    choices: tuple | None = None

    def __post_init__(self):
        if self.kind not in (str, int, bool, dict, list):
            raise ValueError("Unsupported field type")
        if self.pattern is not None:
            re.compile(self.pattern)

    def validate(self, value):
        if type(value) is not self.kind:
            raise ValueError("Wrong argument type")
        if self.choices is not None and value not in self.choices:
            raise ValueError("Argument outside registered choices")
        if self.minimum is not None and value < self.minimum:
            raise ValueError("Argument below minimum")
        if self.maximum is not None and value > self.maximum:
            raise ValueError("Argument above maximum")
        if self.max_length is not None and len(value) > self.max_length:
            raise ValueError("Argument too long")
        if self.pattern is not None and re.fullmatch(self.pattern, value) is None:
            raise ValueError("Argument does not match format")

    def schema(self):
        result = {"type": {str: "string", int: "integer", bool: "boolean", dict: "object", list: "array"}[self.kind]}
        for key, value in (("minimum", self.minimum), ("maximum", self.maximum)):
            if value is not None:
                result[key] = value
        if self.max_length is not None:
            result["maxItems" if self.kind is list else "maxProperties" if self.kind is dict else "maxLength"] = self.max_length
        if self.pattern is not None:
            result["pattern"] = "^(?:" + self.pattern + ")(?![\\s\\S])"
        if self.choices is not None:
            result["enum"] = list(self.choices)
        return result


def validate_fields(fields, value):
    if type(value) is not dict or set(value) - set(fields):
        raise ValueError("Unexpected object fields")
    for name, field in fields.items():
        if name not in value:
            if field.required:
                raise ValueError("Missing object field")
        else:
            field.validate(value[name])


def fields_schema(fields):
    if fields is None:
        return {"type": "object"}
    return {"type": "object", "additionalProperties": False,
            "properties": {name: field.schema() for name, field in fields.items()},
            "required": [name for name, field in fields.items() if field.required]}


@dataclass(frozen=True)
class CommandSpec:
    description: str
    fields: dict
    mutating: bool = False
    effects: tuple = ()
    result_fields: dict | None = None
    # A query delegated to lookup also needs the current original-operation grant.
    lookup_argument: str | None = None

    def validate(self, arguments):
        validate_fields(self.fields, arguments)

    def describe(self):
        return {"description": self.description, "operation_id_required": self.mutating,
                "effects": list(self.effects), "input_schema": fields_schema(self.fields),
                "output_schema": fields_schema(self.result_fields)}


@dataclass(frozen=True)
class Outcome:
    """Evidence status; domain facts in result retain their own lifecycle."""

    status: str
    result: dict | None = None
    reason: str | None = None
