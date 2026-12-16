"""Offline Core for the Electron loopback SSH test. All Linux identities are synthetic."""

from functools import partial
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
import time

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from reef.core import Core, CoreService
from tests.habitats._image import raw_image
from tests.tools.test_reef_accounts import FakeLinux
from tools.reef_account_service import AccountBroker
from tools.reef_desktop_bridge import DesktopBridge


class _SyntheticPeer:
    """Project an authenticated test UID without creating users on the build machine."""

    def __init__(self, service, uid):
        self.service, self.uid = service, uid

    def request(self, action, /, **arguments):
        actor = self.service._resolve_peer_human(self.uid)
        if not actor:
            return {"status": "rejected", "reason": "session_revoked", "result": None}
        return self.service.request_as(actor, action, **arguments)


def _serve(folder):
    linux = FakeLinux()
    linux.passwords["owner"] = json.loads(sys.stdin.readline())["owner"]
    broker = AccountBroker(folder / "accounts.db", 1000, linux)
    root = Core.provision(folder / "core", image=raw_image(folder), disk_mb=32, principal="uid:1000")
    stop = threading.Event()
    sessions = {}
    with CoreService(Core(root, principal="uid:1000", host_boot="11111111-1111-1111-1111-111111111111"),
                     account_host=partial(broker.call, 1000)) as service:
        socket = folder / "shared.sock"
        server = threading.Thread(target=service.serve_forever, kwargs={
            "stop_event": stop, "socket_path": socket, "socket_mode": 0o660,
        }, daemon=True)
        server.start()
        try:
            end = time.monotonic() + 5
            while not socket.exists() and time.monotonic() < end:
                time.sleep(.01)
            for line in sys.stdin:
                message = json.loads(line)
                session = message["session"]
                if "login" in message:
                    name = message["login"]
                    allowed = (name in linux.identities and name not in linux.locked
                               and linux.passwords.get(name) == message["password"])
                    if allowed and name == "owner":
                        sessions[session] = DesktopBridge(socket_path=socket)
                    elif allowed:
                        uid = linux.identities[name]
                        sessions[session] = DesktopBridge(socket_path=socket,
                            client_factory=lambda *a, uid=uid, **kw: _SyntheticPeer(service, uid),
                            account_client=partial(broker.call, uid))
                    print(json.dumps(allowed), flush=True)
                else:
                    frame = message["frame"]
                    reply = sessions[session].dispatch_one(frame["action"], frame["arguments"])
                    print(json.dumps({"id": frame["id"], "reply": reply}), flush=True)
        finally:
            for bridge in sessions.values():
                bridge.close()
            stop.set()
            server.join(5)


if __name__ == "__main__":
    with TemporaryDirectory(prefix="reef-desktop-loopback-") as temporary:
        _serve(Path(temporary))
