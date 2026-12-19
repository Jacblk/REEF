"""Member-scoped birth capability, hardware bounds, and fail-closed review facts."""

from reef._foundation import digest
from reef.capabilities.contracts import CommandSpec, Field, Outcome

from .birth_requests import (
    _EXCLUDED_COPY_FIELDS,
    _EXCLUDED_GOAL_FIELDS,
    _display_name_valid,
    _note_valid,
)
from .model_bindings import ModelBindingError, UNSET, snapshot_member_model_binding


HARDWARE_BOUNDS = {
    "vcpus": (1, 16),
    "memory_mb": (128, 16384),
    "disk_mb": (32, 1048576),
}
DEFAULT_PENDING_LIMIT = 1
DEFAULT_COOLDOWN_NS = 0
MEMBER_BIRTH_FIELDS = frozenset({
    "request_id", "intent", "display_name", "initial_note",
    "vcpus", "memory_mb", "disk_mb", "model", "reasoning_effort",
})
_EXCLUDED_MEMBER_CREDENTIAL_FIELDS = frozenset({
    "brain", "connection", "connection_id", "provider", "api_key",
    "credentials", "credential", "account", "account_id", "account_ref",
    "oauth", "oauth_profile", "endpoint", "credential_ref",
})
_EXCLUDED_MEMBER_CONTROL_FIELDS = frozenset({
    "nested_virtualization", "reviewer_note", "requester",
    "requested_by_member_id", "creator_human_id",
})
PIPELINE_STEPS = ("registered", "bound", "allocated", "started")


def member_birth_operation(request_id, step):
    """Derive a stable 32-hex operation ID for one pipeline step."""
    return digest(["member-birth", request_id, step])[:32]


def member_birth_settings(profile):
    """Return administrator ceilings and anti-runaway limits with defaults."""
    raw = profile.get("member_birth") if isinstance(profile, dict) else None
    settings = {
        "pending_limit": DEFAULT_PENDING_LIMIT,
        "cooldown_ns": DEFAULT_COOLDOWN_NS,
        "max_vcpus": HARDWARE_BOUNDS["vcpus"][1],
        "max_memory_mb": HARDWARE_BOUNDS["memory_mb"][1],
        "max_disk_mb": HARDWARE_BOUNDS["disk_mb"][1],
        "max_members_per_human": None,
    }
    if raw is None:
        return settings
    if type(raw) is not dict:
        raise ValueError("Invalid member birth settings")
    allowed = set(settings)
    if set(raw) - allowed:
        raise ValueError("Invalid member birth settings")
    pending = raw.get("pending_limit", DEFAULT_PENDING_LIMIT)
    cooldown = raw.get("cooldown_ns", DEFAULT_COOLDOWN_NS)
    if type(pending) is not int or pending < 1:
        raise ValueError("Invalid member birth pending limit")
    if type(cooldown) is not int or cooldown < 0:
        raise ValueError("Invalid member birth cooldown")
    settings["pending_limit"] = pending
    settings["cooldown_ns"] = cooldown
    for key, bound_key in (("max_vcpus", "vcpus"), ("max_memory_mb", "memory_mb"), ("max_disk_mb", "disk_mb")):
        if key not in raw:
            continue
        value = raw[key]
        low, high = HARDWARE_BOUNDS[bound_key]
        if type(value) is not int or not low <= value <= high:
            raise ValueError("Invalid member birth hardware ceiling")
        settings[key] = value
    if "max_members_per_human" in raw:
        value = raw["max_members_per_human"]
        if value is not None and (type(value) is not int or value < 1):
            raise ValueError("Invalid member birth enrollment ceiling")
        settings["max_members_per_human"] = value
    return settings


def validate_member_birth_settings(profile):
    if "member_birth" in profile:
        member_birth_settings(profile)


def resolve_hardware(profile, request):
    """Fill omitted hardware from the Core profile and apply member-birth ceilings."""
    settings = member_birth_settings(profile)
    template_disk = profile["disk_mb"]
    chosen = {
        "vcpus": profile["vcpus"] if request.get("vcpus") is None else request.get("vcpus"),
        "memory_mb": profile["memory_mb"] if request.get("memory_mb") is None else request.get("memory_mb"),
        "disk_mb": template_disk if request.get("disk_mb") is None else request.get("disk_mb"),
    }
    ceilings = {
        "vcpus": settings["max_vcpus"],
        "memory_mb": settings["max_memory_mb"],
        "disk_mb": settings["max_disk_mb"],
    }
    for key, (low, high) in HARDWARE_BOUNDS.items():
        value = chosen[key]
        if type(value) is not int or not low <= value <= min(high, ceilings[key]):
            return None, "birth_hardware_out_of_bounds"
        if key == "disk_mb" and value < template_disk:
            return None, "birth_disk_smaller_than_template"
    return chosen, None


def excluded_member_birth_reason(fields):
    extra = set(fields) - MEMBER_BIRTH_FIELDS
    if extra & _EXCLUDED_GOAL_FIELDS:
        return "birth_goal_or_personality_excluded"
    if extra & _EXCLUDED_MEMBER_CREDENTIAL_FIELDS:
        return "birth_model_or_credential_excluded"
    if extra & _EXCLUDED_COPY_FIELDS:
        return "birth_copy_or_inheritance_excluded"
    if extra & _EXCLUDED_MEMBER_CONTROL_FIELDS or "nested_virtualization" in fields:
        return "birth_field_not_permitted"
    if extra:
        return "birth_field_not_permitted"
    return None


def evaluate_member_birth_guardrails(facts):
    """Return a refusal reason, or None when every deterministic guardrail holds."""
    if not facts.get("requester_active"):
        return "member_unavailable"
    if facts.get("requester_sealed"):
        return "member_sealed"
    if not facts.get("root_human_active"):
        return "human_suspended"
    if facts.get("host_frozen"):
        return "host_exhaustion_admission_frozen"
    if facts.get("pending_count", 0) >= facts.get("pending_limit", DEFAULT_PENDING_LIMIT):
        return "member_birth_pending_limit"
    cooldown_until = facts.get("cooldown_until_ns")
    now = facts.get("now_ns")
    if type(cooldown_until) is int and type(now) is int and now < cooldown_until:
        return "member_birth_cooldown"
    if not facts.get("enrollment_admissible"):
        return facts.get("enrollment_reason") or "capacity_unavailable"
    per_human_limit = facts.get("max_members_per_human")
    if type(per_human_limit) is int and facts.get("root_human_members", 0) >= per_human_limit:
        return "member_birth_human_enrollment_limit"
    if facts.get("storage_threshold_exceeded"):
        return "habitat_storage_threshold_exceeded"
    if not facts.get("disk_copy_margin"):
        return "habitat_disk_space_insufficient"
    if not facts.get("port_block_available"):
        return "habitat_ports_exhausted"
    if not facts.get("hardware_headroom"):
        return facts.get("hardware_reason") or "host_capacity_unavailable"
    if facts.get("hardware_reason"):
        return facts["hardware_reason"]
    if facts.get("model_reason"):
        return facts["model_reason"]
    return None


def public_model_options(options):
    """Strip any residual secret-bearing keys from a member catalog projection."""
    hidden = {
        "credential_ref", "connection_id", "source_connection_id", "account_id",
        "account_ref", "endpoint", "owner_human_id", "allow_env",
    }
    return {key: value for key, value in options.items() if key not in hidden}


class MemberBirthAdapter:
    name, version = "birth", 1
    commands = {
        "options": CommandSpec(
            "Read your non-secret birth options: supported models and reasoning tiers, "
            "hardware bounds, pending or cooldown status, and non-private capacity readiness.",
            {}),
        "status": CommandSpec(
            "Read one of your own birth requests, or list your requests when request_id is omitted.",
            {"request_id": Field(str, required=False, pattern="[0-9a-f]{32}")}),
        "submit": CommandSpec(
            "Request the birth of a new independent member. Core applies hard guardrails, "
            "asks the decision backend, and commits only after an explicit approval.",
            {"request_id": Field(str, pattern="[0-9a-f]{32}"),
             "intent": Field(str, choices=("create_member",)),
             "display_name": Field(str, required=False, max_length=80),
             "initial_note": Field(str, required=False, max_length=4096),
             "vcpus": Field(int, required=False, minimum=1, maximum=16),
             "memory_mb": Field(int, required=False, minimum=128, maximum=16384),
             "disk_mb": Field(int, required=False, minimum=32, maximum=1048576),
             "model": Field(str, required=False, max_length=200),
             "reasoning_effort": Field(str, required=False, max_length=32)},
            mutating=True, effects=("member_birth_review", "member_birth_commit")),
        "lookup": CommandSpec(
            "Read your original birth submission receipt by operation ID. This never submits a replacement.",
            {"operation_id": Field(str, pattern="[0-9a-f]{32}")}, lookup_argument="operation_id"),
    }

    def __init__(self, context, core):
        self.context, self.core = context, core

    def execute(self, action, arguments, operation_id):
        member_id = self.context.principal
        if action == "options":
            return self._outcome(self.core.member_birth_options(member_id))
        if action == "status":
            return self._outcome(self.core.member_birth_status(member_id, arguments.get("request_id")))
        if action == "lookup":
            return self.lookup(arguments["operation_id"])
        if action != "submit":
            return Outcome("rejected", reason="invalid_command")
        return self._outcome(self.core.submit_member_birth(member_id, arguments, operation_id))

    def lookup(self, operation_id):
        return self._outcome(self.core.lookup_member_birth(self.context.principal, operation_id))

    def operation_complete(self, operation_id, outcome):
        receipt = self.lookup(operation_id)
        return (receipt.status == "known" and receipt.result == outcome.get("result")
                and receipt.reason == outcome.get("reason"))

    @staticmethod
    def _outcome(reply):
        if type(reply) is not dict:
            return Outcome("unknown", reason="outcome_unavailable")
        result = reply.get("result")
        if result is not None and type(result) is not dict:
            result = None
        return Outcome(reply.get("status") or "unknown", result, reply.get("reason"))


def snapshot_requester_binding(core, member_id, *, model=None, reasoning_effort=UNSET):
    try:
        return snapshot_member_model_binding(
            core, member_id, model=model, reasoning_effort=reasoning_effort,
        ), None
    except ModelBindingError as exc:
        return None, exc.reason
    except PermissionError:
        return None, "member_unavailable"


def note_fields_valid(display_name, initial_note):
    if display_name not in (None, "") and not _display_name_valid(display_name):
        return "invalid_display_name"
    if initial_note not in (None, "") and not _note_valid(initial_note):
        return "invalid_initial_note"
    return None
