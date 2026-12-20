"""Exercise Linux QMP control with in-memory guests that ignore ACPI."""

from contextlib import contextmanager
from types import SimpleNamespace

from reef.habitats._impl.qemu import LinuxQemuDriver


class OfflineQmpDriver(LinuxQemuDriver):
    def __init__(self, processes):
        super().__init__(timeout_seconds=0.1, graceful_stop_seconds=0.001)
        self.processes = processes
        self.launches = processes.launches
        self.controls = []
        self.drop_launch_reply = False
        self.unconfirmed = None

    def check_launch(self, allocation):
        """The fixture needs neither KVM nor host ports."""

    def launch(self, allocation, *, authorize):
        identity = self.processes.launch(allocation, authorize=authorize)
        if self.drop_launch_reply:
            self.unconfirmed = allocation.start_id
            raise TimeoutError("Lost launch reply")
        return identity

    def observe(self, allocation):
        if self.drop_launch_reply and allocation.start_id == self.unconfirmed:
            return {"state": "unknown"}
        if self.processes.observe(allocation)["state"] == "stopped":
            return {"state": "stopped"}
        return super().observe(allocation)

    @contextmanager
    def _qmp(self, allocation):
        runtime = self.processes.runtimes[allocation.start_id]
        identity = {key: runtime[key] for key in ("pid", "process_start", "host_boot")}

        def command(name):
            if name == "query-status":
                return {"status": runtime["state"], "running": runtime["state"] == "running"}
            self.controls.append((allocation.member_id, name))
            if name == "quit":
                runtime["state"] = "stopped"
            elif name == "cont" and runtime["state"] == "io-error":
                runtime["state"] = "running"
            elif name != "system_powerdown":
                raise AssertionError(f"Unexpected QMP command {name}")
            return {}

        yield SimpleNamespace(identity=identity, command=command)
