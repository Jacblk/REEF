"""Lifecycle operations are core authority, separate from member guest tools."""

from reef.capabilities.contracts import CommandSpec, Field


_MEMBER = {"member_id": Field(str, pattern="[0-9a-f]{32}")}
_HARDWARE = {**_MEMBER, "memory_mb": Field(int, required=False, minimum=128, maximum=16384),
             "vcpus": Field(int, required=False, minimum=1, maximum=16)}
_DISK_MB = Field(int, required=False, minimum=32, maximum=1048576)


class HabitatsAdapter:
    name, version = "habitats", 1
    commands = {action: CommandSpec(description, _MEMBER,
                                   mutating=action != "read", effects=effects)
                for action, description, effects in (
                    ("start", "Core launch of the original member KVM habitat.", ("qemu_process_start",)),
                    ("stop", "Core termination of the identity-verified original habitat.", ("qmp_quit",)),
                    ("snapshot", "Stop this QEMU and replace its saved snapshot with the current boot disk.",
                     ("qmp_quit", "snapshot_replace")),
                    ("restore", "Stop this QEMU and overwrite only its boot disk with the saved snapshot.",
                     ("qmp_quit", "disk_restore")),
                    ("read", "Read the original habitat without launching or reconnecting work.", ("qmp_observation",)))}
    commands["allocate"] = CommandSpec(
        "Allocate a member habitat with a boot disk at least as large as the pinned template.",
        {**_HARDWARE, "disk_mb": _DISK_MB}, mutating=True, effects=("storage_reservation",))
    commands["configure"] = CommandSpec(
        "Change offline CPU or memory settings or append a new data disk in MiB.",
        {**_HARDWARE, "append_disk_mb": _DISK_MB}, mutating=True,
        effects=("hardware_configuration", "storage_reservation"))

    def __init__(self, context, manager):
        self.context, self.manager = context, manager

    def execute(self, action, arguments, operation_id):
        return self.manager.execute(self.context, action, arguments, operation_id)

    def lookup(self, operation_id):
        return self.manager.lookup(self.context, operation_id)

    def operation_complete(self, operation_id, outcome):
        return outcome.get("result", {}).get("operation_state") in {"completed", "failed"}
