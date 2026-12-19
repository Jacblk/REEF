"""Lifecycle operations are core authority, separate from member guest tools."""

from reef.capabilities.contracts import CommandSpec, Field
from reef.habitats.contracts import PORTS_PER_MEMBER


_MEMBER = {"member_id": Field(str, pattern="[0-9a-f]{32}")}
_REVIEW = {**_MEMBER, "review": Field(str, required=False, choices=("snapshot", "restore"))}
_CONFIRM = {**_MEMBER, "confirmation": Field(str, required=False, pattern="[0-9a-f]{64}"),
            "accept_disk_loss": Field(bool, required=False)}
_STOP = {**_MEMBER, "force": Field(bool, required=False)}
_FIELDS = {"read": _REVIEW, "stop": _STOP, "snapshot": _CONFIRM, "restore": _CONFIRM}
_HARDWARE = {**_MEMBER, "memory_mb": Field(int, required=False, minimum=128, maximum=16384),
             "vcpus": Field(int, required=False, minimum=1, maximum=16)}
_DISK_MB = Field(int, required=False, minimum=32, maximum=1048576)


class HabitatsAdapter:
    name, version = "habitats", 1
    commands = {action: CommandSpec(description, _FIELDS.get(action, _MEMBER),
                                    mutating=action != "read", effects=effects)
                for action, description, effects in (
                    ("start", "Core launch of the original member KVM habitat.", ("qemu_process_start",)),
                    ("stop", "Core stop of the identity-verified original habitat, graceful first.", ("qemu_graceful_stop", "qmp_quit")),
                    ("resume", "Core resume of an identity-verified habitat paused on storage io-error via QMP cont.", ("qmp_cont",)),
                    ("snapshot", "Stop this QEMU and replace its saved snapshot with the current boot disk.",
                     ("qmp_quit", "snapshot_replace")),
                    ("restore", "Stop this QEMU and overwrite only its boot disk with the saved snapshot.",
                     ("qmp_quit", "disk_restore")),
                    ("read", "Read the original habitat without launching or reconnecting work.", ("qmp_observation",)))}
    commands["allocate"] = CommandSpec(
        "Allocate a member habitat with a boot disk at least as large as the pinned template.",
        {**_HARDWARE, "disk_mb": _DISK_MB}, mutating=True, effects=("storage_reservation",))
    commands["configure"] = CommandSpec(
        "Change offline CPU, memory or nested virtualization settings or append a new data disk in MiB.",
        {**_HARDWARE, "append_disk_mb": _DISK_MB, "nested_virtualization": Field(bool, required=False)},
        mutating=True, effects=("hardware_configuration", "storage_reservation"))

    _block = Field(int, minimum=1024, maximum=65536 - PORTS_PER_MEMBER)
    commands["migrate_ports"] = CommandSpec(
        "Move a confirmed offline guest from an expected assignment to another whole block.",
        {**_MEMBER, "expected_first": _block, "target_first": _block},
        mutating=True, effects=("port_reassignment",))
    commands["release_ports"] = CommandSpec(
        "Release a confirmed offline port block after permanent exit, preserving the disks.",
        {**_MEMBER, "expected_first": _block}, mutating=True, effects=("port_release",))

    for _action in ("migrate_deployment", "rollback_deployment"):
        commands[_action] = CommandSpec(
            "Switch one offline guest to the reviewed deployment or its prior version, retaining all disks.",
            {**_MEMBER, "expected_version": Field(str, pattern="[0-9a-f]{64}"),
             "target_version": Field(str, pattern="[0-9a-f]{64}"),
             "verified_runtime": Field(str, required=False, pattern="[0-9a-f]{64}")},
            mutating=True, effects=("deployment_binding",))

    def __init__(self, context, manager):
        self.context, self.manager = context, manager

    def execute(self, action, arguments, operation_id):
        return self.manager.execute(self.context, action, arguments, operation_id)

    def lookup(self, operation_id):
        return self.manager.lookup(self.context, operation_id)

    def operation_complete(self, operation_id, outcome):
        return outcome.get("result", {}).get("operation_state") in {"completed", "failed"}
