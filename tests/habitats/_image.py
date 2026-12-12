"""Small sparse fixtures for offline disk and Core tests."""

from pathlib import Path


def raw_image(folder):
    path = Path(folder) / "trixie.raw"
    with path.open("xb") as stream:
        path.chmod(0o600)
        stream.write(b"fixture-volume")
        stream.seek(510)
        stream.write(b"\x55\xaa")
        stream.truncate(32 * 1048576)
    return path
