"""Build B's normal private-plan guest from the measured stock image."""
import hashlib
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
HELPERS = HERE.parents[1] / "REEF_Design_Documents/Topic_Conclusions/D10_G2c_Dual_Habitat"
sys.path.insert(0, str(HERE if (HERE / "cpu_guest_image.py").is_file() else HELPERS))
from cpu_guest_image import build as replace_init


KERNEL_SHA256 = "0ad39b13e289e1a5cf806d14541ac8f221eefe849017f5915e0846917ed67785"
STOCK_SHA256 = "1ae1dbcacde22adeab2ec3505675cf4b1ee9b1f980cec7955dc83f21940f63c0"


def build(out: Path, stock: Path) -> Path:
    with (stock / "vmlinuz").open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != KERNEL_SHA256:
            raise ValueError("Unexpected stock kernel")
    with (stock / "initramfs.cpio").open("rb") as stream:
        raw = stream.read(3 * 1024 * 1024 + 1)
    if hashlib.sha256(raw).hexdigest() != STOCK_SHA256:
        raise ValueError("Unexpected stock initramfs")
    image, report = replace_init(raw, (HERE / "guest_init.sh").read_bytes())
    path = out / "g4-private-window-b.cpio"
    with path.open("xb") as stream:
        stream.write(image)
    path.chmod(0o444)
    if hashlib.sha256(path.read_bytes()).hexdigest() != report["image_sha256"]:
        raise ValueError("Written B guest image digest differs")
    return path
