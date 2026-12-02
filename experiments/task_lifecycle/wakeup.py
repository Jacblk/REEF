"""Register and query bounded opportunities without claiming or starting them."""

from reef.capabilities.contracts import CommandSpec, Field, Outcome


REGISTRATION_FIELDS = {
    "operation": Field(str, pattern="[0-9a-f]{32}"),
    "state": Field(str, choices=("pending", "revoked", "claimed", "completed", "expired")),
    "stored_state": Field(str, choices=("pending", "revoked", "claimed", "completed", "expired")),
    "unit": Field(str), "issued_ns": Field(int), "due_ns": Field(int), "expires_ns": Field(int),
    "issued_guest": Field(str), "delay_seconds": Field(int), "width_seconds": Field(int),
    "purpose": Field(str),
}


class WakeupAdapter:
    """Adapt the B-only trial ledger within its original run and outer boot."""

    name = "wakeup"
    version = 1
    # The legacy row also carries nullable claim/completion details. Those remain
    # in the backend; expose only the stable registration and current state here.
    lookup_fields = REGISTRATION_FIELDS
    commands = {
        "register": CommandSpec(
            description=("Register one single-use B opportunity, without launching a Habitat. "
                         "At most two pending opportunities; each purpose is usable once per run. "
                         "Delay: 5-600 seconds; width: 5-180 seconds. "
                         "The ledger remains bound to one run and outer-system boot."),
            fields={
                "delay_seconds": Field(kind=int, minimum=5, maximum=600),
                "width_seconds": Field(kind=int, minimum=5, maximum=180),
                "purpose": Field(kind=str, choices=("visit-2", "visit-3")),
            },
            mutating=True,
            effects=("register_single_use_opportunity",),
            result_fields=REGISTRATION_FIELDS,
        ),
    }

    def __init__(self, context, ledger):
        if context.principal != "B" or context.scope != f"{ledger.run_id}:{ledger.reef_boot}":
            raise ValueError("Wake-up ledger does not match the trusted B run/boot binding")
        self.context = context
        self._ledger = ledger

    def execute(self, action, args, operation_id):
        if action != "register":
            return Outcome(status="rejected", reason="unsupported_action")
        try:
            original = self._ledger.lookup(operation_id)
            if original is not None:
                expected = (args["delay_seconds"], args["width_seconds"], args["purpose"])
                actual = (original["delay_seconds"], original["width_seconds"], original["purpose"])
                if expected != actual:
                    return Outcome(status="rejected", reason="operation_conflict")
                return Outcome(status="known", result=self._registration(original))
            self._ledger.grant(operation_id, args["delay_seconds"], args["width_seconds"],
                               self.context.guest_boot, args["purpose"])
            return self.lookup(operation_id)
        except Exception:
            # An exception can follow a committed grant, including in logging.
            # Report uncertainty; never repeat registration to recover a reply.
            return Outcome(status="unknown", reason="registration_unconfirmed")

    def lookup(self, operation_id):
        try:
            original = self._ledger.lookup(operation_id)
        except Exception:
            return Outcome(status="unknown", reason="opportunity_unavailable")
        if original is None:
            return Outcome(status="unknown", reason="operation_not_found")
        return Outcome(status="known", result=self._registration(original))

    @staticmethod
    def _registration(row):
        return {key: row[key] for key in REGISTRATION_FIELDS}
