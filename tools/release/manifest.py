"""One source revision and input inventory for the multi-user build."""

import ast
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tomllib


ROOT = Path(__file__).resolve().parents[2]
DESKTOP = ROOT / "desktop"
RELEASE = "https://github.com/Jacblk/REEF/releases/download/v0.2.1/"
BASE = {
    "url": RELEASE + "reef-desktop_0.2.1_amd64.deb",
    "sha256": "f1b7fc90efc28183180dcbc225565a6815b9cbf8796806d9c1fd00dd1a537228",
    "manifest_sha256": "639e74afdf73d01032400102a52f3873f039889fa026ddad09d6d037dcd058db",
    "guest_archive_sha256": "33a4a04aca87cb8624fad3c9ffefd82ca44dc9edcba27a11b7d456e90b75c85b",
    "debian_sources_url": RELEASE + "Reef-Debian-sources.tar",
    "debian_sources_sha256": "b270fa74189d7e3361f5817328ac91102990f2805c640b36e5b1d051928ee21e",
}
# Output disk after clearing the three unused MBR slots in the pinned input.
GUEST_IMAGE_SHA256 = "ffe21cdf469899980e8b612f9bb4a9dad527226c4953e7da2d94d72dd43d7714"
# Pin the sparse map and tar headers independently of the builder's gzip version.
GUEST_TAR_SHA256 = "ac2e5b885ce167e1fbe340fe30261ffd7e985e141a34a7426c1514c66bbd4e00"


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def git(*args):
    return subprocess.check_output(["git", "-C", str(ROOT), *args], timeout=60)


def fields(source):
    return {node.targets[0].id: ast.literal_eval(node.value) for node in ast.parse(source).body
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)}


def version():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]
    package = json.loads((DESKTOP / "package.json").read_bytes())
    lock = json.loads((DESKTOP / "package-lock.json").read_bytes())
    core = fields((ROOT / "reef/__init__.py").read_bytes())
    value = project["version"]
    if not re.fullmatch(r"\d+\.\d+\.\d+(?:-dev\.\d+)?", value) or {
            value, core["__version__"], package["version"], lock["version"],
            lock["packages"][""]["version"]} != {value}:
        raise ValueError("Align the Python, desktop and locked package versions")
    return value


def identity():
    result = {"version": version(), "commit": None, "modified": None}
    if (ROOT / ".git").exists():
        revision = git("rev-parse", "HEAD").decode("ascii").strip()
        if not re.fullmatch("[0-9a-f]{40}", revision):
            raise ValueError("Invalid source revision")
        result.update(commit=revision, modified=bool(git("status", "--porcelain", "--untracked-files=normal")))
    return result


def manifest():
    source = identity()
    revision = source["commit"]
    if not revision or source["modified"] is not False:
        raise ValueError("Stage from a clean Git checkout of the exact reviewed revision")
    label = source["version"]
    debian_version = label.replace("-", "~") + "-1"
    return {
        "schema": 1, "version": label, "debian_version": debian_version,
        "application_commit": revision, "packaging_commit": revision,
        "tree": git("rev-parse", revision + "^{tree}").decode("ascii").strip(),
        "source_date_epoch": int(git("show", "-s", "--format=%ct", revision)),
        "template": BASE,
        "packaged_image_sha256": GUEST_IMAGE_SHA256,
        "packaged_tar_sha256": GUEST_TAR_SHA256,
        "desktop_lock_sha256": hashlib.sha256(git("show", revision + ":desktop/package-lock.json")).hexdigest(),
        "artifacts": {
            "linux-amd64-core": f"reef-core_{debian_version}_amd64.deb",
            "linux-x64": f"Reef-Remote-{label}-linux-x86_64.AppImage",
            "mac-universal": f"Reef-Remote-{label}-mac-universal.dmg",
            "win-x64": f"Reef-Remote-{label}-win-x64.exe",
        },
    }


def encoded(record):
    return (json.dumps(record, sort_keys=True, indent=2) + "\n").encode("ascii")


if __name__ == "__main__":
    print(encoded(manifest()).decode("ascii"), end="")
