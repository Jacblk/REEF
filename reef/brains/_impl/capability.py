"""Unified member brain commands over trusted, registered protocol adapters."""

from reef.capabilities.contracts import CommandSpec, Field, json_copy


MEMBER_ID = Field(str, pattern="[0-9a-f]{32}")
GENERATION = Field(int, minimum=1, maximum=9223372036854775807)
MEMBER = {"member_id": MEMBER_ID}
BOUND = {**MEMBER, "generation": GENERATION}


class PermissionResponseSpec(CommandSpec):
    def validate(self, arguments):
        super().validate(arguments)
        response = json_copy(arguments["response"], 4096)
        if response == {"cancelled": True} and type(response["cancelled"]) is bool:
            return
        if (set(response) != {"option_id"} or type(response["option_id"]) is not str
                or not response["option_id"] or len(response["option_id"]) > 200):
            raise ValueError("Expected an offered permission option or explicit cancellation")


class BrainsAdapter:
    name = "brains"
    version = 1
    commands = {
        "bind": CommandSpec("Bind an approved connection revision using the expected current generation.",
            {**MEMBER, "connection_id": Field(str, pattern="[A-Za-z0-9_.-]{1,80}"),
             "revision": Field(int, minimum=1, maximum=9223372036854775807),
             "expected_generation": Field(int, minimum=0, maximum=9223372036854775806)},
            mutating=True, effects=("brain_connection_binding",)),
        "rotate": CommandSpec("Fence an unresolved turn and bind a new generation under operator authority.",
            {**MEMBER, "connection_id": Field(str, pattern="[A-Za-z0-9_.-]{1,80}"),
             "revision": Field(int, minimum=1, maximum=9223372036854775807),
             "expected_generation": Field(int, minimum=1, maximum=9223372036854775806)},
            mutating=True, effects=("brain_runtime_fencing", "brain_connection_binding")),
        "repair": CommandSpec("Choose an approved connection for a held original turn without resuming it.",
            {**MEMBER, "connection_id": Field(str, pattern="[A-Za-z0-9_.-]{1,80}"),
             "revision": Field(int, minimum=1, maximum=9223372036854775807),
             "expected_generation": GENERATION},
            mutating=True, effects=("brain_held_turn_repair", "brain_connection_binding")),
        "open": CommandSpec("Open the bound brain session under current authority.", BOUND,
            mutating=True, effects=("brain_session_open",)),
        "submit": CommandSpec("Submit one durable turn; never replay an uncertain external effect.",
            {**BOUND, "prompt": Field(str, max_length=4096)},
            mutating=True, effects=("brain_turn_submission", "approved_provider_disclosure")),
        "read": CommandSpec("Read persisted brain status without polling a protocol backend.", MEMBER,
            effects=("brain_status_read",)),
        "events": CommandSpec("Read a bounded event page after the supplied cursor.",
            {**BOUND, "cursor": Field(int, minimum=0, maximum=9223372036854775807),
             "limit": Field(int, minimum=1, maximum=32)}, effects=("brain_event_read",)),
        "interrupt": CommandSpec("Request interruption of the original bound turn.",
            {**BOUND, "expected_turn_id": Field(str, required=False, pattern="[0-9a-f]{32}")},
            mutating=True, effects=("brain_interrupt_request",)),
        "respond": PermissionResponseSpec("Resolve one original permission request for this generation.",
            {**BOUND, "request_id": Field(str, max_length=200), "response": Field(dict, max_length=1)},
            mutating=True, effects=("brain_permission_response",)),
        "resume": CommandSpec("Reconcile the original session only when its protocol supports recovery.",
            {**BOUND, "expected_turn_id": Field(str, required=False, pattern="[0-9a-f]{32}")},
            mutating=True, effects=("brain_session_recovery",)),
    }
    lookup_fields = None
    lookup_effects = ("brain_operation_read",)

    def __init__(self, context, manager):
        self.context, self.manager = context, manager

    def execute(self, action, arguments, operation_id):
        return self.manager.execute(self.context, action, arguments, operation_id)

    def lookup(self, operation_id):
        return self.manager.lookup(self.context, operation_id)

    def operation_complete(self, operation_id, outcome):
        # A ready session completes open/resume; turn and cancellation evidence
        # must be terminal. Known queued/running/auth-required/held remain unresolved.
        return outcome["result"].get("operation_state") in {"ready", "completed", "failed", "cancelled"}
