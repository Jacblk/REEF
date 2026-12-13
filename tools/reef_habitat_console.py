"""QEMU hardware editor. Only the service can inspect or change the allocation."""

import re
from uuid import uuid4


def _integer(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError("Invalid hardware value.")
    return value


def hardware_view(result):
    """Project just the assigned hardware or the profile's first-allocation defaults."""
    state = result.get("habitat_state")
    if state not in ("unavailable", "ready", "stopped", "running", "unknown"):
        raise ValueError("Hardware state unavailable.")
    initial = state == "unavailable"
    settings = result["defaults"] if initial else result
    mib = 1048576
    disk = settings["disk_mb"] if initial else settings["disk_bytes"] // mib
    return {"state": state, "initial": initial, "can_edit": state in ("unavailable", "ready", "stopped"),
            "can_suggest": result.get("decision_model_configured") is True and state != "unknown",
            "vcpus": _integer(settings["vcpus"], 1, 16),
            "memory_mb": _integer(settings["memory_mb"], 128, 16384),
            "disk_mb": _integer(disk, 32, 1048576),
            "data_mb": [_integer(size // mib, 32, 1048576) for size in result.get("data_disk_bytes", [])]}


def hardware_changes(view, fields):
    """Send only changed values. A blank data-disk field never requests a new volume."""
    if not view["can_edit"]:
        raise ValueError("QEMU must be confirmed off before editing.")
    limits = {"vcpus": (1, 16), "memory_mb": (128, 16384)}
    if view["initial"]:
        limits["disk_mb"] = (view["disk_mb"], 1048576)
    else:
        limits["append_disk_mb"] = (32, 1048576)
    if set(fields) != set(limits):
        raise ValueError("Refresh the hardware before editing.")
    changes = {}
    for key, (low, high) in limits.items():
        text = fields[key].strip()
        if key == "append_disk_mb" and not text:
            continue
        if not re.fullmatch(r"[0-9]{1,7}", text) or not low <= int(text) <= high:
            raise ValueError(f"Enter a whole number from {low} to {high} for {key.replace('_', ' ')}.")
        if view["initial"] or int(text) != view.get(key):
            changes[key] = int(text)
    if not changes:
        raise ValueError("No hardware settings changed.")
    return changes


class HabitatConsole:
    """One window stays bound to one member even when the selection changes."""

    def __init__(self, parent, member_id, actions, *, theme, font, mono):
        import tkinter as tk
        from tkinter import ttk

        self.member_id, self.actions = member_id, actions
        self.view = self.pending = self.timer = None
        self.busy = False
        window = self.window = tk.Toplevel(parent)
        window.title("QEMU console")
        window.transient(parent)
        window.protocol("WM_DELETE_WINDOW", self.close)
        window.resizable(False, False)
        body = tk.Frame(window, padx=22, pady=18, background=theme["surface"])
        body.pack(fill="both", expand=True)
        header = tk.Frame(body, background=theme["surface"])
        header.pack(fill="x")
        tk.Label(header, text="QEMU hardware", font=(font, 15, "bold"), foreground=theme["ink"],
                 background=theme["surface"]).pack(side="left")
        self.refresh = ttk.Button(header, text="Refresh", command=self.read, style="Ghost.TButton")
        self.refresh.pack(side="right")
        tk.Label(body, text=member_id, font=(mono, 9), foreground=theme["text_secondary"],
                 background=theme["surface"]).pack(anchor="w", pady=(0, 12))
        self.state = tk.StringVar(window, "Reading hardware…")
        tk.Label(body, textvariable=self.state, anchor="w", justify="left", padx=10, pady=9,
                 font=(font, 10, "bold"), foreground=theme["violet_ink"],
                 background=theme["violet_soft"]).pack(fill="x")
        fields = tk.Frame(body, background=theme["surface"])
        fields.pack(fill="x", pady=(10, 8))
        self.disk_label = tk.StringVar(window)
        self.inputs = {}
        for index, key in enumerate(("vcpus", "memory_mb", "disk")):
            field = tk.Frame(fields, background=theme["surface"])
            field.grid(row=0, column=index, sticky="ew", padx=(0, 10 if index < 2 else 0))
            fields.columnconfigure(index, weight=1)
            caption = {"textvariable": self.disk_label} if key == "disk" else {
                "text": "Virtual CPUs" if key == "vcpus" else "Memory (MiB)"}
            tk.Label(field, **caption, font=(font, 9, "bold"), foreground=theme["ink"],
                     background=theme["surface"]).pack(anchor="w")
            self.inputs[key] = ttk.Entry(field, width=17, style="Reef.TEntry")
            self.inputs[key].pack(fill="x", pady=3)
        volumes = tk.Frame(body, background=theme["surface"])
        volumes.pack(fill="x")
        self.disks = tk.Listbox(volumes, height=3, width=62, borderwidth=0, highlightthickness=1,
                                highlightbackground=theme["border"], foreground=theme["ink"],
                                font=(mono, 9), background=theme["surface_subtle"])
        scroll = ttk.Scrollbar(volumes, orient="vertical", command=self.disks.yview,
                               style="Reef.Vertical.TScrollbar")
        self.disks.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.disks.pack(fill="x")
        self.explanation = tk.StringVar(window)
        tk.Label(body, textvariable=self.explanation, wraplength=510, justify="left", anchor="w",
                 foreground=theme["text_secondary"], font=(font, 9),
                 background=theme["surface"]).pack(fill="x", pady=(6, 12))
        controls = tk.Frame(body, background=theme["surface"])
        controls.pack(fill="x")
        self.advise = ttk.Button(controls, text="Ask decision model", command=self.suggest, style="Reef.TButton")
        self.advise.pack(side="left")
        self.save = ttk.Button(controls, text="Apply changes", command=self.apply, style="Primary.TButton")
        self.save.pack(side="right")
        self.notice = tk.StringVar(window)
        tk.Label(body, textvariable=self.notice, wraplength=510, anchor="nw", justify="left",
                 font=(font, 9), foreground=theme["ink"], background=theme["surface"],
                 height=2).pack(fill="x", pady=(10, 0))
        self.receipt = tk.StringVar(window, "No hardware operation submitted")
        ttk.Entry(body, textvariable=self.receipt, state="readonly", font=(mono, 9)).pack(fill="x")
        self.read()

    def _controls(self):
        ready = self.view is not None and not self.busy and not self.pending
        editable = ready and self.view["can_edit"]
        self.save.configure(state="normal" if editable else "disabled")
        self.advise.configure(state="normal" if ready and self.view["can_suggest"] else "disabled")
        self.refresh.configure(state="disabled" if self.busy else "normal",
                               text="Check receipt" if self.pending else "Refresh")
        for field in self.inputs.values():
            field.configure(state="normal" if editable else "disabled")

    def _request(self, action, **arguments):
        if self.actions.submit(action, **arguments):
            self.busy = True
            self._controls()
            self.timer = self.window.after(100, self._result)

    def read(self):
        if self.pending:
            self._request("lookup", operation_id=self.pending)
        else:
            self._request("habitat", member_id=self.member_id)

    def suggest(self):
        self.notice.set("Waiting for hardware advice. No changes will be applied.")
        self._request("habitat_suggest", member_id=self.member_id)

    def _fields(self, settings):
        disk = "disk_mb" if self.view["initial"] else "append_disk_mb"
        for key, field in self.inputs.items():
            source = disk if key == "disk" else key
            field.configure(state="normal")
            field.delete(0, "end")
            field.insert(0, str(settings.get(source, self.view.get(source, ""))))

    def _display(self, result):
        view = self.view = hardware_view(result)
        initial = view["initial"]
        self._fields({})
        self.state.set("First allocation  /  QEMU stays off" if initial else
                       f"QEMU {view['state']}  /  {view['vcpus']} vCPU  /  {view['memory_mb']} MiB RAM")
        self.disk_label.set("Boot disk (MiB)" if initial else "Append disk (MiB)")
        self.save.configure(text="Allocate QEMU" if initial else "Apply changes")
        self.disks.delete(0, "end")
        if initial:
            self.disks.insert("end", f"Template minimum    {view['disk_mb']} MiB")
        else:
            self.disks.insert("end", f"Boot disk           {view['disk_mb']} MiB   Size locked")
            for index, size in enumerate(view["data_mb"], 1):
                self.disks.insert("end", f"Data disk {index:<9} {size} MiB   Permanent")
        if initial:
            self.explanation.set("Choose the first disk size now. It cannot be resized or removed after allocation.")
        elif view["can_edit"]:
            self.explanation.set("Leave Append disk blank to keep existing disks. New volumes are permanent.")
        else:
            self.explanation.set("Read only until QEMU is confirmed off. This console never stops the guest.")

    def apply(self):
        from tkinter import messagebox

        initial = self.view["initial"]
        fields = {name: field.get() for name, field in self.inputs.items()}
        fields["disk_mb" if initial else "append_disk_mb"] = fields.pop("disk")
        try:
            changes = hardware_changes(self.view, fields)
        except ValueError as error:
            self.notice.set(str(error))
            return
        summary = ", ".join(f"{key.replace('_', ' ')} = {value}" for key, value in changes.items())
        if not messagebox.askyesno("Confirm QEMU hardware",
                f"Apply to {self.member_id}?\n\n{summary}\n\n"
                "Disk allocations are permanent. QEMU will remain off.", parent=self.window):
            return
        self.pending = uuid4().hex
        self.receipt.set("Operation  " + self.pending)
        self.notice.set("Waiting for Core to confirm this operation.")
        self._request("allocate" if initial else "habitat_configure",
                      member_id=self.member_id, operation_id=self.pending, **changes)

    def _result(self):
        event = self.actions.take_result()
        if event is None:
            self.timer = self.window.after(100, self._result)
            return
        self.timer = None
        self.busy = False
        action, reply = event["action"], event["reply"]
        result = reply.get("result") or {}
        try:
            if reply["status"] != "known":
                if action == "habitat":
                    self.view = None
                    self.state.set("Hardware unavailable")
                if action != "lookup" and reply["status"] == "rejected":
                    self.pending = None
                reason = (reply.get("reason") or "unconfirmed").replace("_", " ")
                self.notice.set(reason + (". Check the original receipt before proceeding." if self.pending else "."))
            elif action == "habitat":
                self._display(result)
            elif action == "habitat_suggest":
                expected = "allocate" if self.view["initial"] else "configure"
                if result["action"] != expected:
                    self.view = None
                    self.notice.set("The allocation changed. Refresh the hardware.")
                elif not result["settings"]:
                    self._fields({})
                    self.notice.set("The decision model suggests keeping the current configuration.")
                else:
                    self._fields(result["settings"])
                    self.notice.set("Suggested values shown. No changes have been applied.")
            elif result["operation_id"] != self.pending or result["member_id"] != self.member_id:
                self.notice.set("Receipt mismatch. Check the original operation.")
            elif result["state"] in ("accepted", "running"):
                self.busy = True
                self.timer = self.window.after(750, self.read)
            elif result["state"] in ("settled", "refused"):
                self.pending = None
                outcome = result["outcome"]
                self.notice.set("Hardware updated." if outcome.get("operation_state") == "completed"
                                else (outcome.get("reason") or "Change unconfirmed").replace("_", " "))
                self.read()
            else:
                self.notice.set("Result unknown. Check the original receipt. Do not submit a replacement.")
        except (ValueError, KeyError, TypeError, AttributeError):
            self.view = None
            self.notice.set("Could not confirm the hardware response.")
        self._controls()

    def close(self):
        if self.timer is not None:
            self.window.after_cancel(self.timer)
        self.actions.close()
        self.window.destroy()
