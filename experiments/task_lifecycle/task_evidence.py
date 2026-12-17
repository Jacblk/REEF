"""Bounded raw evidence capture; verdicts belong to the independent auditor."""

import hashlib
import json
import os
from pathlib import Path

from experiments.task_lifecycle.task_workflow import canonical, digest


ROOT = Path(__file__).resolve().parents[2]
RUNTIME_SUPPORT = (
    "experiments/support/g2b/build_initramfs.py",
    "experiments/support/g2c/cpu_guest_image.py",
    "experiments/support/g2c/rehearsal_service.py",
    "experiments/support/g2c/rehearsal_witness.py",
    "experiments/support/g2c/rehearsal_notice.py",
)


SOURCE_LAYOUT = "reef-source-layout-v2"
SOURCE_ROOTS = ("reef", "experiments", "verification", "tests")
LAYOUT_PATH = "experiments/source-layout.json"
HISTORICAL_BASELINE = "3f675ba3b66ee49dee3c00269505ad67c2400ca8"
CORE_SOURCES = (
    'reef/__init__.py',
    'reef/_foundation.py',
    'reef/brains/__init__.py',
    'reef/brains/_impl/__init__.py',
    'reef/brains/_impl/acp.py',
    'reef/brains/_impl/auth.py',
    'reef/brains/_impl/capability.py',
    'reef/brains/_impl/manager.py',
    'reef/brains/_impl/model.py',
    'reef/brains/contracts.py',
    'reef/capabilities/__init__.py',
    'reef/capabilities/_impl/__init__.py',
    'reef/capabilities/_impl/session.py',
    'reef/capabilities/contracts.py',
    'reef/members/__init__.py',
    'reef/members/__main__.py',
    'reef/members/_impl/__init__.py',
    'reef/members/_impl/capability.py',
    'reef/members/_impl/registry.py',
    'reef/members/_impl/runtime.py',
    'reef/members/_impl/worker.py',
    'tests/experiments/legacy/g4_cognition/test_revision_store.py',
    'experiments/legacy/g4_cognition/return_store.py',
    'experiments/legacy/g4_cognition/persistent_store.py',
    'experiments/legacy/g4_cognition/followup_store.py',
    'experiments/legacy/g4_cognition/index_store.py',
    'experiments/legacy/g4_cognition/review_store.py',
    'experiments/legacy/g4_cognition/resume_store.py',
    'experiments/legacy/g4_cognition/observation_store.py',
    'experiments/legacy/g4_cognition/revision_store.py',
)


# Explicit dynamic/native runtime dependencies; never inferred from archived code.
DYNAMIC_SOURCES = {
    'experiments/legacy/d05_recovery': (
        'guest_images.py',
        'guest_init.sh',
    ),
    'experiments/legacy/g4_cognition': (
        'approved_checkpoint.py',
        'fern_sample.txt',
        'followup_guest.sh',
        'followup_protocol.py',
        'followup_stage.py',
        'followup_store.py',
        'guest_image.py',
        'guest_init.sh',
        'idle_guest.sh',
        'idle_protocol.py',
        'idle_stage.py',
        'inbox_submit.py',
        'index_guest.sh',
        'index_pages.txt',
        'index_protocol.py',
        'index_stage.py',
        'index_store.py',
        'observation_guest.sh',
        'observation_stage.py',
        'observation_store.py',
        'persistent_stage.py',
        'persistent_store.py',
        'resume_guest.sh',
        'resume_protocol.py',
        'resume_stage.py',
        'resume_store.py',
        'return_controls.py',
        'return_full_stage8.py',
        'return_guest.sh',
        'return_live_stage.py',
        'return_protocol.py',
        'return_stage.py',
        'return_store.py',
        'review_guest.sh',
        'review_stage.py',
        'review_store.py',
        'revision_guest.sh',
        'revision_protocol.py',
        'revision_stage.py',
        'revision_store.py',
        'revision_witness.py',
        'rule_revision_guest.sh',
        'rule_revision_stage.py',
        'run_stage.py',
        'service.py',
        'trial_windows.py',
    ),
    'experiments/legacy/g4_habitat_cycle': (
        'guest_images.py',
        'guest_init.sh',
        'run_stage.py',
        'service.py',
        'verify_policy.py',
    ),
    'experiments/legacy/g4_private_window': (
        'guest_image.py',
        'guest_init.sh',
        'observation.py',
        'run_stage.py',
        'service.py',
    ),
    'experiments/legacy/rest_preference': (
        'client.py',
        'g4_client.py',
        'g4_inbox.py',
        'g4_trial.py',
        'g4_watch.py',
        'reef-rest-preference.service',
        'service.py',
        'verify.py',
    ),
    'experiments/support/g2b': (
        'build_initramfs.py',
    ),
    'experiments/support/g2c': (
        'cpu_guest_image.py',
        'cpu_guest_init.sh',
        'rehearsal_notice.py',
        'rehearsal_service.py',
        'rehearsal_witness.py',
    ),
}
DYNAMIC_PATHS = {folder + "/" + name for folder, names in DYNAMIC_SOURCES.items() for name in names}


def source_locator(name):
    """Only reviewed repository-relative source trees may enter a new seal."""
    from pathlib import PurePosixPath
    if type(name) is not str or not name or "\\" in name or ":" in name:
        return False
    path = PurePosixPath(name)
    return (not path.is_absolute() and path.as_posix() == name
            and all(part not in ("", ".", "..") for part in path.parts)
            and len(path.parts) > 1 and path.parts[0] in SOURCE_ROOTS
            and "__pycache__" not in path.parts)


def _source_imports(name, raw):
    """Reuse parsing only for identical source bytes; membership is checked separately."""
    import ast
    from collections import deque

    package = name[:-3].split("/")[:-1]
    tree = ast.parse(raw, filename=name)
    modules = []
    # Parse all bytes, but only statement suites can contain an import.
    # Keep handlers and match cases, including unreachable branches. A full
    # expression walk here delays a cold restart past short wake windows.
    pending = deque([tree])
    suites = (ast.stmt, ast.ExceptHandler, ast.match_case)
    while pending:
        node = pending.popleft()
        if isinstance(node, ast.Import):
            modules.extend(tuple(alias.name.split(".")) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            prefix = package[:len(package) - node.level + 1] if node.level else []
            modules.append(tuple(prefix + (node.module.split(".") if node.module else [])))
        else:
            pending.extend(child for child in ast.iter_child_nodes(node) if isinstance(child, suites))
    return tuple(modules)


# Keep one complete scan. A per-file LRU smaller than the tree can evict
# every entry before its next use. Readers never mutate a published map.
_previous_imports = {}


def _check_import_closure(root, names):
    global _previous_imports
    previous = _previous_imports
    current = {}
    for name in names:
        if not name.endswith(".py"):
            continue
        key = name, (root / name).read_bytes()
        modules = previous.get(key)
        if modules is None:
            modules = _source_imports(*key)
        current[key] = modules
        for module in modules:
            if not module or module[0] not in SOURCE_ROOTS:
                continue
            stem = "/".join(module)
            if stem + ".py" not in names and stem + "/__init__.py" not in names:
                raise ValueError("Unsealed local import: " + name + " -> " + stem)
            for index in range(1, len(module)):
                if "/".join(module[:index]) + "/__init__.py" not in names:
                    raise ValueError("Unsealed package initializer: " + stem)
    _previous_imports = current


def source_inventory(root=ROOT):
    root = Path(root).resolve()
    layout = json.loads((root / LAYOUT_PATH).read_bytes())
    if layout != {"format": SOURCE_LAYOUT, "baseline_commit": HISTORICAL_BASELINE,
                  "roots": list(SOURCE_ROOTS)}:
        raise ValueError("Unsupported source layout; historical evidence requires design at " + HISTORICAL_BASELINE)
    files = []
    for name in SOURCE_ROOTS:
        folder = root / name
        if not folder.is_dir() or folder.is_symlink():
            raise ValueError("Source tree is missing or redirected: " + name)
        for path in folder.rglob("*"):
            if "__pycache__" in path.parts:
                continue
            if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
                raise ValueError("Redirected source member")
            if path.is_file() and (path.suffix in (".py", ".sh", ".txt", ".md", ".json", ".service")
                                   or path.name == "guest-init"):
                if not path.resolve().is_relative_to(root):
                    raise ValueError("Source member leaves the frozen root")
                files.append(path)
    required = {LAYOUT_PATH, *RUNTIME_SUPPORT, *CORE_SOURCES, *DYNAMIC_PATHS, "experiments/support/g2b/guest-init",
                "experiments/support/g2c/cpu_guest_init.sh", "reef/capabilities/contracts.py",
                "reef/capabilities/_impl/session.py", "reef/members/_impl/registry.py",
                "reef/members/_impl/runtime.py", "reef/members/_impl/worker.py",
                "reef/brains/_impl/manager.py", "reef/brains/contracts.py",
                "experiments/task_lifecycle/task_guest.sh"}
    found = {path.relative_to(root).as_posix() for path in files}
    if not required <= found:
        raise ValueError("Source seal is missing required runtime members: " + ", ".join(sorted(required - found)))
    _check_import_closure(root, found)
    return {path.relative_to(root).as_posix(): {"bytes": path.stat().st_size,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest()} for path in sorted(files)}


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
        if manifest != source_inventory(root):
            raise ValueError("Cannot freeze an incomplete or changed source inventory")
        for name in manifest:
            self.copy(Path(root) / name, "source/" + name)
        self.write("source-manifest.json", manifest)

    def seal(self, binding):
        members = {p.relative_to(self.path).as_posix(): {"bytes": p.stat().st_size,
                   "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
                   for p in sorted(self.path.rglob("*")) if p.is_file()}
        if len(members) > 1000 or sum(row["bytes"] for row in members.values()) > 64 << 20:
            raise ValueError("Evidence package exceeded its finite budget")
        self.write("manifest.json", {**binding, "source_layout": SOURCE_LAYOUT, "members": members})
