"""Register members and request their bounded first activity."""

from reef.capabilities.contracts import CommandSpec, Field


MEMBER_ID = Field(str, pattern="[0-9a-f]{32}")
RESULT = {"member": Field(dict), "operation_state": Field(str, required=False)}


class MembersAdapter:
    name = "members"
    version = 1
    commands = {
        "create": CommandSpec(
            "Register one member with immutable initial materials and reserved storage.",
            {"name": Field(str, max_length=80), "initial_note": Field(str, max_length=4096),
             "storage_bytes": Field(int, minimum=1048576, maximum=1073741824),
             "retention_seconds": Field(int, required=False, minimum=60, maximum=2678400)},
            mutating=True, effects=("member_registration", "private_initialization", "storage_reservation"),
            result_fields=RESULT),
        "read": CommandSpec("Read authorized member metadata without exposing private contents.",
            {"member_id": MEMBER_ID}, effects=("member_metadata_read",), result_fields=RESULT),
        "list": CommandSpec("Page through visible member metadata without reading private contents.",
            {"cursor": Field(str, pattern="(?:[0-9a-f]{32})?"),
             "limit": Field(int, minimum=1, maximum=32)}, effects=("member_metadata_read",),
            result_fields={"members": Field(list), "next_cursor": Field(str)}),
        "rename": CommandSpec("Change a member's display name without changing its immutable identity or initialization.",
            {"member_id": MEMBER_ID, "name": Field(str, max_length=80)}, mutating=True,
            effects=("member_display_name_update",), result_fields=RESULT),
        "remove": CommandSpec("Permanently retire a member identity while preserving its original operation history.",
            {"member_id": MEMBER_ID}, mutating=True,
            effects=("member_identity_removal",), result_fields=RESULT),
        "activate": CommandSpec("Request the original bounded local first activity once.",
            {"member_id": MEMBER_ID}, mutating=True,
            effects=("first_activity_reservation", "local_process_start"), result_fields=RESULT),
    }
    lookup_fields = RESULT
    lookup_effects = ("member_metadata_read", "original_activity_observation")

    def __init__(self, context, registry):
        self.context, self.registry = context, registry

    def execute(self, action, arguments, operation_id):
        return self.registry.execute(self.context, action, arguments, operation_id)

    def lookup(self, operation_id):
        return self.registry.lookup(self.context, operation_id)

    def operation_complete(self, operation_id, outcome):
        # Member mutations and the bounded first activity use the same terminal
        # marker; pending/running/unknown observations do not establish it.
        return outcome["result"].get("operation_state") == "completed"
