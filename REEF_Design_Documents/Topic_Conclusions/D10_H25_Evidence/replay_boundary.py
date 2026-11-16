"""Interrupt genuine SQLite hot-journal playback in a restarting H20 witness on Windows."""

import argparse
import ctypes as C
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import threading
import time
from http.server import ThreadingHTTPServer

HERE = Path(__file__).resolve().parent
H24 = HERE.parent / "D10_H24_Evidence"
sys.path.insert(0, str(H24))
import journal_vfs
from page_evidence import rollback_pages

spec = importlib.util.spec_from_file_location("h24_witness_hook_for_replay", H24 / "witness_boundary.py")
h24 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h24)
witness, require, sha = h24.witness, h24.require, h24.witness.sha
P, I = C.c_void_p, C.c_int
OPEN = C.CFUNCTYPE(I, P, P, P, I, P)
WRITE = C.CFUNCTYPE(I, P, P, I, C.c_int64)
SYNC = C.CFUNCTYPE(I, P, I)


def protected(signature, operation):
    """A Python callback must never leak an exception across SQLite's C ABI."""
    @signature
    def call(*args):
        try:
            return operation(*args)
        except BaseException as exc:
            try:
                print(f"H25 replay callback failed: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
            finally:
                os._exit(86)
    return call


class ReplayObserver(journal_vfs.JournalInterceptor):
    def __init__(self, db, cut, park):
        self.cut = cut
        self.park = park
        self.writes = []
        self.syncs = []
        self.owner_tid = threading.get_native_id()
        # Raw input bytes do not trigger SQLite recovery.
        self.initial_main = db.read_bytes()
        self.initial_journal = db.with_name(db.name + "-journal").read_bytes()
        self.original, info = rollback_pages(self.initial_main, self.initial_journal)
        self.page_size = info["page_size"]
        self.expected_pages = [r["page"] for r in info["records"]]
        self.changed = set(info["changed_pages"])
        require(len(self.changed) > 1, "Expected multiple changed pages in H24's hot journal")
        super().__init__(db)
        native = C.cast(self.native_address, C.POINTER(journal_vfs.VFS)).contents
        self.native_open = OPEN(native.xOpen)
        self.open_callback = protected(OPEN, self.open_file)
        self.proxy.xOpen = C.cast(self.open_callback, P).value
        self.file_interfaces = []

    def open_file(self, _vfs, filename, file_pointer, flags, output_flags):
        rc = self.native_open(self.native_address, filename, file_pointer, flags, output_flags)
        if rc or not filename or not flags & 0x100:  # SQLITE_OPEN_MAIN_DB
            return rc
        actual = C.string_at(filename).decode("utf-8")
        if journal_vfs.normalized(actual) == journal_vfs.normalized(str(self.db_path)):
            require(threading.get_native_id() == self.owner_tid, "Unexpected recovery connection thread")
            self.trace_file(file_pointer)
        return rc

    def trace_file(self, file_pointer):
        # sqlite3_file starts with a pointer to sqlite3_io_methods. Win32 owns all
        # file storage; its callbacks keep receiving the very same sqlite3_file*.
        slot = C.cast(file_pointer, C.POINTER(P))
        native = slot[0]
        version = I.from_address(native).value
        require(version in (1, 2, 3), "Unsupported sqlite3_io_methods version")
        methods = ["xClose","xRead","xWrite","xTruncate","xSync","xFileSize","xLock",
                   "xUnlock","xCheckReservedLock","xFileControl","xSectorSize","xDeviceCharacteristics"]
        if version >= 2:
            methods += ["xShmMap","xShmLock","xShmBarrier","xShmUnmap"]
        if version >= 3:
            methods += ["xFetch","xUnfetch"]

        class Methods(C.Structure):
            _fields_ = [("iVersion", I)] + [(name, P) for name in methods]

        proxy = Methods.from_buffer_copy(C.string_at(native, C.sizeof(Methods)))
        native_write = WRITE(proxy.xWrite)
        native_sync = SYNC(proxy.xSync)

        def write(file, data, amount, offset):
            payload = C.string_at(data, amount)
            rc = native_write(file, data, amount, offset)
            if rc == 0:
                page = offset // self.page_size + 1
                require(amount == self.page_size and offset == (page-1)*self.page_size
                        and page in self.expected_pages and payload == self.original[offset:offset+amount],
                        "Unexpected native main-file write during journal playback")
                require(page not in [w["page"] for w in self.writes], "Repeated page during this playback")
                self.writes.append({"page":page, "offset":offset, "amount":amount,
                                    "native_rc":rc, "sha256":sha(payload)})
                if self.cut == "partial" and page in self.changed and page != 1:
                    require(len(self.writes) == 1, "Expected the first replayed write to be a changed data page")
                    self.park(self, False)
            return rc

        def sync(file, flags):
            rc = native_sync(file, flags)
            self.syncs.append({"flags":flags, "native_rc":rc, "after_writes":len(self.writes)})
            return rc

        traced_write, traced_sync = protected(WRITE, write), protected(SYNC, sync)
        proxy.xWrite, proxy.xSync = C.cast(traced_write, P).value, C.cast(traced_sync, P).value
        self.file_interfaces.append((proxy, traced_write, traced_sync))
        slot[0] = C.addressof(proxy)

    def delete(self, method, filename, sync_dir):
        actual = C.string_at(filename).decode("utf-8")
        if journal_vfs.normalized(actual) == journal_vfs.normalized(self.journal_path):
            require(self.cut == "full" and [w["page"] for w in self.writes] == self.expected_pages,
                    "Journal deletion arrived before observing the requested recovery writes")
            require(self.syncs and self.syncs[-1]["native_rc"] == 0
                    and self.syncs[-1]["after_writes"] == len(self.writes), "Missing final main-file sync")
            self.park(self, True)
            raise RuntimeError("Replay barrier unexpectedly returned")
        return method(self.native_address, filename, sync_dir)


def serve(args):
    db = args.db.resolve()
    instance = secrets.token_hex(8)
    token = os.environ["H14_WITNESS_TOKEN"]
    require(len(token) >= 24, "Expected the H24 witness credential")

    def park(observer, before_delete):
        frame = sys._getframe()
        while frame and frame.f_code is not witness.initialize.__code__:
            frame = frame.f_back
        require(frame and frame.f_locals["instance"] == instance and frame.f_locals["path"] == db
                and observer.owner_tid == threading.get_native_id(), "Recovery outside original witness startup")
        images = args.marker.parent / ("replay-images-" + args.cut)
        images.mkdir()
        main = h24.capture_file(db, images/"main.sqlite")
        journal = h24.capture_file(Path(str(db)+"-journal"), images/"main.sqlite-journal")
        require(journal["sha256"] == sha(observer.initial_journal), "Journal changed during replay")
        expected = bytearray(observer.initial_main)
        for write in observer.writes:
            start, end = write["offset"], write["offset"]+write["amount"]
            expected[start:end] = observer.original[start:end]
        require(main["sha256"] == sha(expected), "Captured database differs from the actual replayed writes")
        require((main["sha256"] == sha(observer.original)) == before_delete, "Incorrect recovery cut")
        h24.publish(args.marker, {"cut":args.cut,
            "point":"after-all-replayed-pages-before-journal-delete" if before_delete else "after-first-replayed-page",
            "utc":witness.checkpoint.utc(),"pid":os.getpid(),"instance":instance,"port":args.port,
            "domain":args.domain,"db_path":str(db),"thread_id":observer.owner_tid,"initialize_on_callback_stack":True,
            "journal_delete_called":before_delete,"journal_delete_forwarded":False,"http_dispatch_started":False,
            "initial_main_sha256":sha(observer.initial_main),"initial_journal_sha256":sha(observer.initial_journal),
            "expected_pages":observer.expected_pages,"writes":observer.writes,"syncs":observer.syncs,
            "files":{"main":main,"journal":journal},"native_vfs":observer.native_name,
            "sqlite_source_id":observer.source_id,"sqlite_dll":str(observer.dll_path)})
        threading.Event().wait()
        raise RuntimeError("Replay barrier unexpectedly returned")

    observer = ReplayObserver(db, args.cut, park)
    with ThreadingHTTPServer(("127.0.0.1", args.port), witness.Handler) as server:
        server.authorization = ("Bearer "+token).encode()
        server.db, server.instance = db, instance
        witness.initialize(db, instance, args.port)
        raise RuntimeError("Witness finished startup without the requested recovery boundary")


def start_recovery(db, token, port, *, cut, marker, domain):
    db, marker = Path(db).resolve(), Path(marker).resolve()
    require(cut in ("partial","full") and not marker.exists()
            and not (marker.parent/("replay-images-"+cut)).exists(), "Invalid or previously used replay cut")
    env = os.environ.copy()
    for key in ("REEF_LAB_AUTH", "SSH_ASKPASS", "SSH_ASKPASS_REQUIRE"):
        env.pop(key, None)
    env["H14_WITNESS_TOKEN"] = token
    args = [sys.executable, "-B", str(Path(__file__).resolve()), "--db",str(db),"--port",str(port),
            "--cut",cut,"--marker",str(marker),"--domain",domain]
    proc = subprocess.Popen(args,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,text=True,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        deadline = time.monotonic()+12
        while time.monotonic()<deadline:
            if proc.poll() is not None:
                raise RuntimeError("Recovery process exited: "+proc.stderr.read()[-1600:])
            if marker.exists():
                record = json.loads(marker.read_bytes())
                require(record["pid"]==proc.pid and record["cut"]==cut and record["domain"]==domain
                        and record["db_path"]==str(db),"Replay marker did not identify the running witness")
                return proc, record
            time.sleep(0.01)
        raise TimeoutError("Witness did not reach the recovery cut")
    except BaseException:
        proc.kill()
        proc.wait(timeout=8)
        proc.stderr.close()
        raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--marker", type=Path, required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--cut", choices=("partial","full"), required=True)
    parser.add_argument("--domain", required=True)
    serve(parser.parse_args())
