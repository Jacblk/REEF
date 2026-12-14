"""Group automatic Core restarts across a single systemd failure episode."""

import os
import stat
from uuid import uuid4

from reef._foundation import safe_directory
from .accounts import identifier


class ManagedStart:
    """The private runtime directory survives restarts, but never host reboot."""

    def __init__(self, directory):
        if not directory:
            raise ValueError("A private systemd runtime directory is required")
        root = safe_directory(directory)
        parent = root.stat()
        if os.name == "posix" and (parent.st_uid != os.geteuid() or parent.st_mode & 0o077):
            raise PermissionError("Private service runtime required")
        markers = list(root.glob("startup-*"))
        if not markers:
            self.group = uuid4().hex
            self.marker = root / ("startup-" + self.group)
            os.close(os.open(self.marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        else:
            self.marker, = markers
            info = self.marker.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                    or os.name == "posix" and (info.st_uid != os.geteuid() or info.st_mode & 0o077)):
                raise PermissionError("Invalid service startup marker")
            self.group = identifier(self.marker.name.removeprefix("startup-"))

    def finish(self):
        self.marker.unlink(missing_ok=True)
