"""Member-scoped requests to Core, independent of the guest serial channel."""

from reef._foundation import digest
from reef.capabilities.contracts import CommandSpec, Field, Outcome


def operator_id(scope, member_id, operation_id):
    """Map a member request into the separate operator journal namespace."""
    return digest(["habitat", scope, member_id, operation_id])[:32]


def disk_request_allowed(core, member_id, operation_id):
    """Check outstanding host obligations without requiring a guest history."""
    owner = core._resources.owner(member_id)
    if owner is None:
        return True
    if owner["stop_state"] != "none":
        return False
    for item in core._resources.dispatches(owner["operation_id"]):
        if item["state"] == "settled":
            continue
        # The member's own request is itself a journaled tool dispatch.
        if (item["kind"] != "tool" or item["state"] != "active"
                or operator_id(core.context.scope, member_id, item["dispatch_id"]) != operation_id):
            return False
    return True


_CONFIRM = {"confirmation": Field(str, required=False, pattern="[0-9a-f]{64}"),
            "accept_disk_loss": Field(bool, required=False)}


class MemberHabitatAdapter:
    name, version = "habitat", 1
    commands = {
        "read": CommandSpec(
            "Read your own QEMU state, disk and memory budget, and inclusive public host port range. "
            "QEMU forwards each port to the same TCP and UDP number in your guest. "
            "For an offline loss review, set review to snapshot or restore. Pass the returned confirmation "
            "and accept_disk_loss=true to bind that operation to both reviewed disks.",
            {"review": Field(str, required=False, choices=("snapshot", "restore"))}),
        "snapshot": CommandSpec(
            "Stop your QEMU and replace the saved snapshot of your first disk. Added disks are excluded. "
            "Flush applications first. RAM and unsaved changes will be lost. The VM stays off.", _CONFIRM,
            mutating=True, effects=("qmp_quit", "replace_saved_disk")),
        "restore": CommandSpec(
            "Ask Core to stop your QEMU and overwrite only your first disk with your saved snapshot, "
            "initially your birth image. Later disk changes and RAM will be lost. The VM stays off.", _CONFIRM,
            mutating=True, effects=("qmp_quit", "replace_working_disk")),
        "start": CommandSpec(
            "Ask Core to start your allocated QEMU from its current disk. Use a new session for guest tools.", {},
            mutating=True, effects=("qemu_process_start",)),
    }

    def __init__(self, context, core):
        self.context, self.core = context, core

    def _operation(self, operation_id):
        # The member supplies neither the operator operation ID nor the target.
        return operator_id(self.context.scope, self.context.principal, operation_id)

    def _project(self, observation):
        if observation["status"] != "known":
            details = observation.get("result") or {}
            if observation["reason"] == "habitat_disk_space_insufficient" and "shortfall_bytes" in details:
                return Outcome("rejected", {"shortfall_bytes": details["shortfall_bytes"]}, reason=observation["reason"])
            return Outcome(observation["status"], reason=observation["reason"])
        result = observation["result"]
        habitat = result["habitat"]
        if habitat["member_id"] != self.context.principal:
            return Outcome("rejected", reason="member_operation_mismatch")
        view = {key: habitat[key] for key in ("member_id", "state", "memory_mb", "vcpus", "disk_bytes",
            "data_disk_bytes", "host_port_start", "host_port_end", "external_network") if key in habitat}
        return Outcome("known", {"habitat": view, **{key: result[key] for key in
            ("action", "operation_state", "reason", "shortfall_bytes", "disk_review",
             "confirmation", "accept_disk_loss") if key in result}})

    def execute(self, action, arguments, operation_id):
        try:
            self.commands[action].validate(arguments)
        except (ValueError, TypeError, KeyError):
            return Outcome("rejected", reason="invalid_command")
        return self._project(self.core.execute("habitats", action, {**arguments, "member_id": self.context.principal},
            self._operation(operation_id) if operation_id else None))

    def lookup(self, operation_id):
        return self._project(self.core.lookup({"principal": self.core.context.principal,
            "scope": self.context.scope, "capability": "habitats", "version": 1,
            "operation_id": self._operation(operation_id)}))

    def operation_complete(self, operation_id, outcome):
        return outcome["result"].get("operation_state") in {"completed", "failed"}
