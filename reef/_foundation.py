"""Internal storage primitives shared by the member and brain modules.

These preserve the existing member registry encoding and directory checks.
Experiment-specific canonical encodings remain owned by their experiments.
"""

import hashlib
import json
from pathlib import Path


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def digest(value):
    return hashlib.sha256(canonical(value).encode("ascii")).hexdigest()


def safe_directory(path):
    path = Path(path).absolute()
    if path.resolve() != path or not path.is_dir():
        raise ValueError("Member directory must be an existing canonical directory")
    for part in (path, *path.parents):
        if part.is_symlink() or (hasattr(part, "is_junction") and part.is_junction()):
            raise ValueError("Redirected member directories are not supported")
    return path
