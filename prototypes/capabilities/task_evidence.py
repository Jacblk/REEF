"""Bounded raw evidence capture; verdicts belong to the independent auditor."""

import hashlib
import json
import os
from pathlib import Path

from .task_workflow import canonical, digest


ROOT = Path(__file__).resolve().parents[2]
RUNTIME_SUPPORT = (
    "REEF_Design_Documents/Topic_Conclusions/D10_G2b_Fixture/build_initramfs.py",
    "REEF_Design_Documents/Topic_Conclusions/D10_G2c_Dual_Habitat/cpu_guest_image.py",
    "REEF_Design_Documents/Topic_Conclusions/D10_G2c_Dual_Habitat/rehearsal_service.py",
    "REEF_Design_Documents/Topic_Conclusions/D10_G2c_Dual_Habitat/rehearsal_witness.py",
    "REEF_Design_Documents/Topic_Conclusions/D10_G2c_Dual_Habitat/rehearsal_notice.py",
)


def source_inventory(root=ROOT):
    root = Path(root)
    # The retained Habitat/image loaders resolve these existing helpers by
    # repository-relative path. A prototypes-only archive is not executable.
    files = sorted([path for path in (root / "prototypes").rglob("*")
                    if path.is_file() and path.suffix in (".py", ".sh", ".txt", ".md")
                    and "__pycache__" not in path.parts] + [root / name for name in RUNTIME_SUPPORT])
    return {path.relative_to(root).as_posix(): {"bytes": path.stat().st_size,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest()} for path in files}


class Evidence:
    def __init__(self, directory, *, existing=False):
        self.path = Path(directory)
        self.path.mkdir(mode=0o700, exist_ok=existing)
        self.sequence = 0

    def write(self, name, value):
        path = self.path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            stream.write(canonical(value) + b"\n")
            stream.flush()
            os.fsync(stream.fileno())

    def append(self, name, value):
        raw = canonical(value) + b"\n"
        if len(raw) > 256 << 10:
            raise ValueError("Evidence event exceeded its bound")
        with (self.path / name).open("ab") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())

    def session(self, session, visit):
        evidence = self
        class RecordingSession:
            context = session.context

            def observe(self, request, response):
                evidence.sequence += 1
                evidence.append("events.jsonl", {"sequence": evidence.sequence, "visit": visit,
                    "guest_boot": self.context.guest_boot, "principal": self.context.principal,
                    "kind": "session", "request": request, "response": response})
                return response

            def describe(self):
                return self.observe({"method": "describe"}, session.describe())

            def execute(self, capability, command):
                return self.observe({"method": "execute", "capability": capability, "command": command},
                                    session.execute(capability, command))

            def lookup(self, operation_ref):
                return self.observe({"method": "lookup", "operation": operation_ref}, session.lookup(operation_ref))
        return RecordingSession()

    def copy(self, source, name):
        target = self.path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(Path(source).read_bytes())

    def freeze(self, manifest, root=ROOT):
        for name in manifest:
            self.copy(Path(root) / name, "source/" + name)
        self.write("source-manifest.json", manifest)

    def seal(self, binding):
        members = {p.relative_to(self.path).as_posix(): {"bytes": p.stat().st_size,
                   "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
                   for p in sorted(self.path.rglob("*")) if p.is_file()}
        if len(members) > 1000 or sum(row["bytes"] for row in members.values()) > 64 << 20:
            raise ValueError("Evidence package exceeded its finite budget")
        self.write("manifest.json", {**binding, "members": members})
