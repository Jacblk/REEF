"""Intercept hot-journal page replay, main-database sync, and journal deletion."""

import _sqlite3
import ctypes as C
import hashlib
import os
import sqlite3
import sys
import threading
from pathlib import Path


I, P, I64 = C.c_int, C.c_void_p, C.c_int64

VFS_METHODS = {
    "xOpen": (I, P, P, I, P),
    "xDelete": (I, P, I),
    "xAccess": (I, P, I, P),
    "xFullPathname": (I, P, I, P),
    "xDlOpen": (P, P),
    "xDlError": (None, I, P),
    "xDlSym": (P, P, P),
    "xDlClose": (None, P),
    "xRandomness": (I, I, P),
    "xSleep": (I, I),
    "xCurrentTime": (I, P),
    "xGetLastError": (I, I, P),
    "xCurrentTimeInt64": (I, P),
    "xSetSystemCall": (I, P, P),
    "xGetSystemCall": (P, P, P),
    "xNextSystemCall": (P, P),
}

IO_METHODS = {
    "xClose": (I,),
    "xRead": (I, P, I, I64),
    "xWrite": (I, P, I, I64),
    "xTruncate": (I, I64),
    "xSync": (I, I),
    "xFileSize": (I, P),
    "xLock": (I, I),
    "xUnlock": (I, I),
    "xCheckReservedLock": (I, P),
    "xFileControl": (I, I, P),
    "xSectorSize": (I,),
    "xDeviceCharacteristics": (I,),
    "xShmMap": (I, I, I, I, P),
    "xShmLock": (I, I, I, I),
    "xShmBarrier": (None,),
    "xShmUnmap": (I, I),
    "xFetch": (I, I, I, P),
    "xUnfetch": (I, I, I, P),
}


class VFS(C.Structure):
    _fields_ = [
        ("iVersion", I), ("szOsFile", I), ("mxPathname", I), ("pNext", P),
        ("zName", C.c_char_p), ("pAppData", P),
    ] + [(name, P) for name in VFS_METHODS]


class IO(C.Structure):
    _fields_ = [("iVersion", I)] + [(name, P) for name in IO_METHODS]


class File(C.Structure):
    _fields_ = [("pMethods", P)]


def sqlite_dll():
    if os.name != "nt" or C.sizeof(P) != 8:
        raise RuntimeError("H26 requires 64-bit Windows CPython")
    path = Path(_sqlite3.__file__).resolve().with_name("sqlite3.dll")
    find_loaded = C.WinDLL("kernel32", use_last_error=True).GetModuleHandleW
    find_loaded.argtypes, find_loaded.restype = [C.c_wchar_p], P
    handle = find_loaded(str(path))
    if not handle:
        raise RuntimeError("The SQLite DLL next to CPython's _sqlite3 module must already be loaded")
    dll = C.CDLL(str(path), handle=handle)
    dll.sqlite3_sourceid.argtypes, dll.sqlite3_sourceid.restype = [], C.c_char_p
    with sqlite3.connect(":memory:") as conn:
        source_id, = conn.execute("SELECT sqlite_source_id()").fetchone()
    if dll.sqlite3_sourceid().decode("ascii") != source_id:
        raise RuntimeError("Witness and interceptor SQLite source IDs differ")
    dll.sqlite3_vfs_find.argtypes, dll.sqlite3_vfs_find.restype = [C.c_char_p], C.POINTER(VFS)
    dll.sqlite3_vfs_register.argtypes, dll.sqlite3_vfs_register.restype = [C.POINTER(VFS), I], I
    return dll, path, source_id


def normalized(name):
    return os.path.normcase(os.path.normpath(name))


def fail(exc):
    try:
        sys.stderr.write(f"H26 I/O callback failed: {type(exc).__name__}: {exc}\n")
        sys.stderr.flush()
    finally:
        os._exit(86)


class ReplayInterceptor:
    def __init__(self, db_path, cut, barrier):
        if cut not in ("unsynced", "synced") or not callable(barrier):
            raise ValueError("Invalid H26 replay barrier")
        self.db_path = Path(db_path).resolve()
        self.journal_path = str(self.db_path) + "-journal"
        self.cut, self.barrier = cut, barrier
        self.dll, self.dll_path, self.source_id = sqlite_dll()
        native = self.dll.sqlite3_vfs_find(None)
        if not native or native.contents.iVersion != 3 or native.contents.zName != b"win32":
            raise RuntimeError("Expected the native version-3 win32 VFS")
        self.name = b"reef-h26-replay"
        if self.dll.sqlite3_vfs_find(self.name):
            raise RuntimeError("H26 replay VFS name is already registered")
        self.native_address = C.cast(native, P).value
        self.native_name = native.contents.zName.decode("ascii")
        self.proxy = VFS(3, native.contents.szOsFile, native.contents.mxPathname, None, self.name, None)
        self.callbacks = []
        self.handles = {}
        self.main_writes = []
        self.main_syncs = []
        self.parked = False
        self.native_target_deletes = 0
        for name, (result, *args) in VFS_METHODS.items():
            address = getattr(native.contents, name)
            if address:
                signature = C.CFUNCTYPE(result, P, *args)
                callback = self.vfs_delegate(signature, address, name)
                self.callbacks.append(callback)
                setattr(self.proxy, name, C.cast(callback, P).value)
        if self.dll.sqlite3_vfs_register(C.byref(self.proxy), 1) != 0:
            raise RuntimeError("SQLite failed to register the H26 replay VFS")
        if C.addressof(self.dll.sqlite3_vfs_find(None).contents) != C.addressof(self.proxy):
            raise RuntimeError("Witness SQLite did not select the H26 replay VFS")

    def vfs_delegate(self, signature, address, name):
        method = signature(address)

        @signature
        def forward(vfs, *args):
            try:
                if name == "xOpen":
                    return self.open(method, *args)
                if name == "xDelete":
                    return self.delete(method, *args)
                return method(self.native_address, *args)
            except BaseException as exc:
                fail(exc)

        return forward

    def open(self, method, filename, file, flags, out_flags):
        rc = method(self.native_address, filename, file, flags, out_flags)
        if rc != 0 or not filename:
            return rc
        path = C.string_at(filename).decode("utf-8")
        if normalized(path) not in {normalized(str(self.db_path)), normalized(self.journal_path)}:
            return rc
        native_methods = C.cast(file, C.POINTER(File)).contents.pMethods
        if not native_methods:
            raise RuntimeError("SQLite opened a database file without I/O methods")
        native = C.cast(native_methods, C.POINTER(IO)).contents
        if native.iVersion != 3:
            raise RuntimeError("Expected version-3 SQLite file I/O methods")
        state = {
            "path": normalized(path), "native_methods": native_methods,
            "proxy": IO(), "callbacks": [], "file_address": C.cast(file, P).value,
        }
        state["proxy"].iVersion = native.iVersion
        for name, (result, *args) in IO_METHODS.items():
            address = getattr(native, name)
            if address:
                signature = C.CFUNCTYPE(result, P, *args)
                callback = self.io_delegate(signature, address, name, state)
                state["callbacks"].append(callback)
                setattr(state["proxy"], name, C.cast(callback, P).value)
        C.cast(file, C.POINTER(File)).contents.pMethods = C.addressof(state["proxy"])
        self.handles[state["file_address"]] = state
        return rc

    def io_delegate(self, signature, address, name, state):
        method = signature(address)

        @signature
        def forward(file, *args):
            try:
                if name == "xWrite":
                    return self.write(method, state, file, *args)
                if name == "xSync":
                    return self.sync(method, state, file, *args)
                return method(file, *args)
            except BaseException as exc:
                fail(exc)

        return forward

    def write(self, method, state, file, buffer, amount, offset):
        is_main = state["path"] == normalized(str(self.db_path))
        data = C.string_at(buffer, amount) if is_main else None
        rc = method(file, buffer, amount, offset)
        if is_main and rc == 0:
            self.main_writes.append({
                "sequence": len(self.main_writes) + 1, "offset": offset, "amount": amount,
                "buffer_sha256": hashlib.sha256(data).hexdigest(), "native_write_return": rc,
            })
        return rc

    def sync(self, method, state, file, flags):
        is_main = state["path"] == normalized(str(self.db_path))
        if is_main and self.cut == "unsynced" and not self.parked:
            self.parked = True
            self.barrier(self.observation("after-last-journal-page-write-before-database-sync", None))
        rc = method(file, flags)
        if is_main:
            self.main_syncs.append({
                "sequence": len(self.main_syncs) + 1, "flags": flags, "native_sync_return": rc,
            })
        return rc

    def delete(self, method, filename, sync_dir):
        path = C.string_at(filename).decode("utf-8")
        if normalized(path) != normalized(self.journal_path) or self.parked:
            return method(self.native_address, filename, sync_dir)
        if self.cut != "synced" or not self.main_syncs or self.main_syncs[-1]["native_sync_return"] != 0:
            paths = [state["path"] for state in self.handles.values()]
            raise RuntimeError(f"Journal deletion arrived without a successful main-database sync: "
                               f"cut={self.cut} writes={len(self.main_writes)} syncs={self.main_syncs} "
                               f"paths={paths} main={normalized(str(self.db_path))}")
        self.parked = True
        self.barrier(self.observation("after-database-sync-before-journal-delete", 0))
        self.native_target_deletes += 1
        return method(self.native_address, filename, sync_dir)

    def observation(self, point, sync_return):
        return {
            "point": point, "cut": self.cut, "thread_id": threading.get_native_id(),
            "main_writes": list(self.main_writes), "main_syncs": list(self.main_syncs),
            "native_main_sync_return": sync_return, "native_journal_delete_called": False,
            "native_target_delete_count": self.native_target_deletes,
            "vfs_name": self.name.decode("ascii"), "native_vfs": self.native_name,
            "sqlite_dll": str(self.dll_path), "sqlite_source_id": self.source_id,
        }


_installed = None


def install(db_path, cut, barrier):
    global _installed
    if _installed is None:
        _installed = ReplayInterceptor(db_path, cut, barrier)
    else:
        raise RuntimeError("H26 replay VFS is already installed")
    return _installed
