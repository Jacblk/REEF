"""Build Linux release resources without exposing the checkout to the container."""

from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))
from build_debian_guest import PACKAGES, write_overlay


def main():
    desktop = TOOLS.parent / "desktop"
    with tempfile.TemporaryDirectory() as scratch:
        context = Path(scratch)
        write_overlay(context / "reef.tar")
        for name in ("guest.Dockerfile", "assemble_guest.py"):
            shutil.copyfile(desktop / "scripts" / name, context / name)
        subprocess.run([
            "docker", "build", "--platform", "linux/amd64", "--file", "guest.Dockerfile",
            "--secret", "id=tls,src=/etc/ssl/certs/ca-certificates.crt",
            "--build-arg", "PACKAGES=" + ",".join(PACKAGES),
            "--output", "type=local,dest=" + str(desktop / "build"), ".",
        ], cwd=context, check=True)
    build = desktop / "build"
    # Make every guest license readable on the host before any VM is run.
    notices = (TOOLS.parent / "THIRD_PARTY_NOTICES.md").read_bytes()
    guest = (build / "debian-notices.md").read_bytes()
    if not guest:
        raise ValueError("Missing Debian copyright notices")
    (build / "THIRD_PARTY_NOTICES.md").write_bytes(notices + guest)


if __name__ == "__main__":
    main()
