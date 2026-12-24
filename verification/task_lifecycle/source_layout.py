"""Independent validation of the versioned source layout, without runtime imports."""

import hashlib
import json
from pathlib import PurePosixPath

FORMAT = "reef-source-layout-v2"
BASELINE = "3f675ba3b66ee49dee3c00269505ad67c2400ca8"
ROOTS = ("reef", "experiments", "verification", "tests")
MARKER = "experiments/source-layout.json"
REQUIRED = {
    MARKER, "reef/capabilities/contracts.py", "reef/capabilities/_impl/session.py",
    "reef/members/_impl/registry.py", "reef/members/_impl/runtime.py", "reef/members/_impl/worker.py",
    "reef/brains/_impl/manager.py", "reef/brains/contracts.py",
    "experiments/task_lifecycle/task_guest.sh", "experiments/task_lifecycle/task_evidence.py",
    "experiments/support/g2b/build_initramfs.py", "experiments/support/g2b/guest-init",
    "experiments/support/g2c/cpu_guest_image.py", "experiments/support/g2c/cpu_guest_init.sh",
    "experiments/support/g2c/rehearsal_service.py", "experiments/support/g2c/rehearsal_witness.py",
    "experiments/support/g2c/rehearsal_notice.py",
}

REQUIRED.update((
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
))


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
REQUIRED.update(DYNAMIC_PATHS)


def validate_source_members(manifest, inventory, members):
    """Validate either an in-memory archive or a directory without executing source."""
    if manifest.get("source_layout") != FORMAT:
        raise ValueError("Unsupported source layout; reproduce historical evidence with design at " + BASELINE)
    if type(inventory) is not dict or not REQUIRED <= set(inventory):
        raise ValueError("Incomplete v2 source inventory")
    if set(members) != set(inventory):
        raise ValueError("V2 source membership differs")
    for name, expected in inventory.items():
        _locator(name)
        raw = members[name]
        if type(raw) is not bytes or expected != {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}:
            raise ValueError("V2 source bytes differ")
    marker = json.loads(members[MARKER])
    if marker != {"format": FORMAT, "baseline_commit": BASELINE, "roots": list(ROOTS)}:
        raise ValueError("Invalid v2 source layout marker")
    _imports(members)


def _locator(name):
    if type(name) is not str or "\\" in name or ":" in name:
        raise ValueError("Unsafe v2 source locator")
    pure = PurePosixPath(name)
    if (pure.is_absolute() or pure.as_posix() != name or len(pure.parts) < 2
            or pure.parts[0] not in ROOTS or any(part in (".", "..") for part in pure.parts)):
        raise ValueError("Unsafe v2 source locator")


def validate_source_layout(root, manifest, inventory, *, byte_limit=None):
    if manifest.get("source_layout") != FORMAT:
        raise ValueError("Unsupported source layout; reproduce historical evidence with design at " + BASELINE)
    if type(inventory) is not dict or not REQUIRED <= set(inventory):
        raise ValueError("Incomplete v2 source inventory")
    source = root / "source"
    if source.is_symlink() or source.resolve() != source:
        raise ValueError("Missing or redirected v2 source root")
    members = {}
    for path in source.rglob("*"):
        if "__pycache__" in path.parts:
            continue
        if path.is_symlink() or path.resolve() != path:
            raise ValueError("Redirected v2 source member")
        if path.is_file():
            if byte_limit is None:
                raw = path.read_bytes()
            else:
                size = path.stat().st_size
                if size > byte_limit:
                    raise ValueError("Source members exceed the proof budget")
                with path.open("rb") as stream:
                    raw = stream.read(size + 1)
                    if len(raw) != size:
                        raise ValueError("Source member size changed during validation")
                byte_limit -= len(raw)
            members[path.relative_to(source).as_posix()] = raw
    if not set(inventory) <= set(members):
        raise ValueError("Missing v2 source file")
    validate_source_members(manifest, inventory, members)


def _imports(members):
    """Independently require package-local imports to be present in the sealed tree."""
    import ast
    names = set(members)
    for name in sorted(names):
        if not name.endswith(".py"):
            continue
        parent = name.split("/")[:-1]
        imports = []
        try:
            tree = ast.parse(members[name], filename=name)
        except (SyntaxError, ValueError) as error:
            raise ValueError("Invalid frozen Python source: " + name) from error
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports += [item.name.split(".") for item in node.names]
            elif isinstance(node, ast.ImportFrom):
                package = parent[:len(parent) + 1 - node.level] if node.level else []
                imports.append(package + (node.module.split(".") if node.module else []))
        for parts in imports:
            if parts and parts[0] in ROOTS:
                stem = "/".join(parts)
                if not ({stem + ".py", stem + "/__init__.py"} & names):
                    raise ValueError("Unsealed local import: " + stem)
                if any("/".join(parts[:n]) + "/__init__.py" not in names for n in range(1, len(parts))):
                    raise ValueError("Unsealed package initializer: " + stem)
