"""The member-bound memory interface, with no caller-selected owner."""

from reef.capabilities.contracts import CommandSpec, Field


REFERENCE = {"record_id": Field(str, pattern="[0-9a-f]{32}"),
             "revision": Field(str, pattern="[0-9a-f]{64}")}


class MemoriesAdapter:
    name, version = "memories", 1
    commands = {
        "catalog": CommandSpec("Page through one collection head and its explicit selections.",
            {"expected_head": Field(int, required=False, minimum=0),
             "expected_source_epoch": Field(int, required=False, minimum=0),
             "cursor": Field(int, required=False, minimum=0),
             "limit": Field(int, required=False, minimum=1, maximum=32)},
            effects=("memory_metadata_read",)),
        "read": CommandSpec("Read one exact retained memory revision belonging to this member.", REFERENCE,
            effects=("memory_content_read",)),
        "commit": CommandSpec("Atomically retain revisions, adopt current memory, select entries or withdraw use.",
            {"expected_head": Field(int, minimum=0), "record": Field(dict, required=False, max_length=4),
             "adopt": Field(bool, required=False),
             "initial": Field(str, required=False, choices=("none", "required", "optional")),
             "current": Field(dict, required=False, max_length=2),
             "selection": Field(list, required=False, max_length=32),
             "withdraw": Field(list, required=False, max_length=32)},
            mutating=True, effects=("memory_retention", "memory_adoption", "initial_memory_selection")),
    }
    ordinary_commands = {**commands,
        "read": CommandSpec("Read an exact revision. Set history_limit for the recent deliberate "
            "recollections, their total and the effective event correction.",
            {**REFERENCE, "history_limit": Field(int, required=False, minimum=1, maximum=32)},
            effects=commands["read"].effects),
        "recall": CommandSpec("Look up allowed associations by member-supplied topic or topics.",
            {"perspectives": Field(bool, required=False),
             "topic": Field(str, required=False, max_length=64), "topics": Field(list, required=False, max_length=16),
             "limit": Field(int, required=False, minimum=1, maximum=32)}, effects=("memory_metadata_read",)),
        "review_forgetting": CommandSpec("Review irreversible loss and uses of an exact revision.",
            {"reference": Field(dict, max_length=2)}, effects=("memory_metadata_read",)),
        "forget": CommandSpec("Confirm irreversible key destruction for your reviewed revision.",
            {"reference": Field(dict, max_length=2), "confirmation": Field(str, pattern="[0-9a-f]{64}"),
             "accept_irreversible_loss": Field(bool), "remove_selection": Field(bool)},
            mutating=True, effects=("permanent_forgetting",)),
        "capacity": CommandSpec("Inspect storage, protected space and estimated time remaining.", {},
                                effects=("memory_metadata_read",)),
        "commit": CommandSpec(
            "Retain one record or atomic records with one event_id. Each has record_id, kind, body and "
            "optional source. Save judgments, preferences or habits with adopt for current use. "
            "Use views [{reference, standing}] to mark adopted, considering or historical. "
            "Supply topics for associative recall and optional influence {scope, cue, depends_on}. "
            "Use recollection with influence {target} to keep a deliberate recall, or event_assignment "
            "with influence {target}, event_id and optional possible_repeat_of to correct an event link. "
            "An exact selection may pin just this revision's cue with presentation: cue. "
            "Use require_on with optional selections to require them for listed wake sources "
            "(manual, startup, private, mention, timer, message, invitation, resource). "
            "A choice needs event_id and influence {target, outcome: followed/departed/blocked/unknown, "
            "optional alternative for departed, situation, confirmed, started_ns}. "
            "For trial use influence {target, measure: attempts/days/active_ns/calendar/event/open, "
            "limit or event if applicable, optional scope, alternative, policy: hold/evolve}. "
            "For trial_update use influence {target, action: extend/end/event, limit or event if applicable}. "
            "For relationship use influence {earlier, later, relation}. For explanation use influence "
            "{target: change reference, origin: member/model/program, certainty: unknown/possible/likely/certain}. "
            "Seal or unseal exact references. "
            "Reserve emergency_bytes or explicitly use_emergency on a save. "
            "A standalone storage_lease can request bytes with purpose (project, practice, migration, review) "
            "and expires_at_ns, renew a grant_id with a later expiry, convert to long term or release unused space. "
            "Request additional_bytes for long-term use from uncommitted shared space.",
            {**commands["commit"].fields, "record": Field(dict, required=False, max_length=9),
             "views": Field(list, required=False, max_length=16),
             "records": Field(list, required=False, max_length=32),
             "seal": Field(list, required=False, max_length=32),
             "unseal": Field(list, required=False, max_length=32),
             "storage_lease": Field(dict, required=False, max_length=4),
             "additional_bytes": Field(int, required=False, minimum=1, maximum=2 ** 63 - 1),
             "emergency_bytes": Field(int, required=False, minimum=0, maximum=2 ** 63 - 1),
             "use_emergency": Field(bool, required=False)},
            mutating=True, effects=commands["commit"].effects)}
    lookup_effects = ("original_memory_receipt_read",)

    def __init__(self, context, store):
        self.context, self.store = context, store
        if store.ordinary:
            self.commands = self.ordinary_commands

    def execute(self, action, arguments, operation_id):
        return self.store.execute(self.context, action, arguments, operation_id)

    def lookup(self, operation_id):
        return self.store.lookup(self.context, operation_id)

    def operation_complete(self, operation_id, outcome):
        return self.store.operation_complete(self.context, operation_id, outcome["result"])
