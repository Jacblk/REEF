"""The member-bound memory interface, with no caller-selected owner."""

from reef.capabilities.contracts import CommandSpec, Field


REFERENCE = {"record_id": Field(str, pattern="[0-9a-f]{32}"),
             "revision": Field(str, pattern="[0-9a-f]{64}")}


class MemoriesAdapter:
    name, version = "memories", 1
    commands = {
        "catalog": CommandSpec("List this member's bounded memory references and explicit selections.", {},
            effects=("memory_metadata_read",)),
        "read": CommandSpec("Read one exact retained memory revision belonging to this member.", REFERENCE,
            effects=("memory_content_read",)),
        "commit": CommandSpec("Explicitly retain a synthetic record, optionally adopt and select it.",
            {"expected_head": Field(int, minimum=0), "record": Field(dict, max_length=4),
             "adopt": Field(bool), "initial": Field(str, choices=("none", "required", "optional"))},
            mutating=True, effects=("memory_retention", "memory_adoption", "initial_memory_selection")),
    }
    lookup_effects = ("original_memory_receipt_read",)

    def __init__(self, context, store):
        self.context, self.store = context, store

    def execute(self, action, arguments, operation_id):
        return self.store.execute(self.context, action, arguments, operation_id)

    def lookup(self, operation_id):
        return self.store.lookup(self.context, operation_id)

    def operation_complete(self, operation_id, outcome):
        return self.store.operation_complete(self.context, operation_id, outcome["result"])
