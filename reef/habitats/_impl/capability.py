"""Lifecycle operations are core authority, separate from member guest tools."""

from reef.capabilities.contracts import CommandSpec, Field


class HabitatsAdapter:
    name, version = "habitats", 1
    commands = {action: CommandSpec(description, {"member_id": Field(str, pattern="[0-9a-f]{32}")},
                                   mutating=action != "read", effects=effects)
                for action, description, effects in (
                    ("allocate", "Core allocation of one independent member habitat.", ("storage_reservation",)),
                    ("start", "Core launch of the original member KVM habitat.", ("qemu_process_start",)),
                    ("stop", "Core termination of the identity-verified original habitat.", ("qmp_quit",)),
                    ("snapshot", "Stop this QEMU and replace its one saved snapshot with the current disk.",
                     ("qmp_quit", "snapshot_replace")),
                    ("restore", "Stop this QEMU and overwrite its current disk with the saved snapshot.",
                     ("qmp_quit", "disk_restore")),
                    ("read", "Read the original habitat without launching or reconnecting work.", ("qmp_observation",)))}

    def __init__(self, context, manager):
        self.context, self.manager = context, manager

    def execute(self, action, arguments, operation_id):
        return self.manager.execute(self.context, action, arguments, operation_id)

    def lookup(self, operation_id):
        return self.manager.lookup(self.context, operation_id)

    def operation_complete(self, operation_id, outcome):
        return outcome.get("result", {}).get("operation_state") in {"completed", "failed"}
