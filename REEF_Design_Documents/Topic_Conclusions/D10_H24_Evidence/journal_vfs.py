"""Intercept one DELETE-mode journal removal in the witness process's SQLite DLL."""

import _sqlite3
import ctypes as C
import os
import sqlite3
import sys
import threading
from pathlib import Path


I, P = C.c_int, C.c_void_p

# Public sqlite3_vfs ABI. Forward the filename and buffer pointers intact, including any
# URI parameters following a filename's first NUL. Every delegate receives its own VFS.
METHODS = {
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
    "xGetSystemCall": (P, P),
    "xNextSystemCall": (P, P),
}


class VFS(C.Structure):
    _fields_ = [
        ("iVersion", I), ("szOsFile", I), ("mxPathname", I), ("pNext", P),
        ("zName", C.c_char_p), ("pAppData", P),
    ] + [(name, P) for name in METHODS]


def sqlite_dll():
    if os.name != "nt" or C.sizeof(P) != 8:
        raise RuntimeError("The H24 witness uses 64-bit Windows CPython")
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
    conn.close()
    if dll.sqlite3_sourceid().decode("ascii") != source_id:
        raise RuntimeError("Witness and VFS SQLite source IDs differ")
    dll.sqlite3_vfs_find.argtypes, dll.sqlite3_vfs_find.restype = [C.c_char_p], C.POINTER(VFS)
    dll.sqlite3_vfs_register.argtypes, dll.sqlite3_vfs_register.restype = [C.POINTER(VFS), I], I
    return dll, path, source_id


def normalized(name):
    return os.path.normcase(os.path.normpath(name))


class JournalInterceptor:
    def __init__(self, db_path):
        self.db_path = Path(db_path).resolve()
        self.journal_path = str(self.db_path) + "-journal"
        self.active = {}
        self.dll, self.dll_path, self.source_id = sqlite_dll()
        native = self.dll.sqlite3_vfs_find(None)
        if not native or native.contents.iVersion != 3 or native.contents.zName != b"win32":
            raise RuntimeError("Expected the native version-3 win32 VFS")
        self.name = b"reef-h24-journal"
        if self.dll.sqlite3_vfs_find(self.name):
            raise RuntimeError("H24 witness VFS name is already registered")
        self.native_address = C.cast(native, P).value
        self.native_name = native.contents.zName.decode("ascii")
        self.proxy = VFS(3, native.contents.szOsFile, native.contents.mxPathname, None, self.name, None)
        self.callbacks = []
        for name, (result, *args) in METHODS.items():
            address = getattr(native.contents, name)
            if address:
                signature = C.CFUNCTYPE(result, P, *args)
                callback = self.delegate(signature, address, name == "xDelete")
                self.callbacks.append(callback)
                setattr(self.proxy, name, C.cast(callback, P).value)
        if self.dll.sqlite3_vfs_register(C.byref(self.proxy), 1) != 0:
            raise RuntimeError("SQLite failed to register the journal witness VFS")
        if C.addressof(self.dll.sqlite3_vfs_find(None).contents) != C.addressof(self.proxy):
            raise RuntimeError("Witness SQLite did not select the journal VFS")

    def delegate(self, signature, address, is_delete):
        method = signature(address)

        @signature
        def forward(vfs, *args):
            try:
                if is_delete:
                    return self.delete(method, *args)
                return method(self.native_address, *args)
            except BaseException as exc:
                # ctypes callbacks must not leak a Python exception and return arbitrary
                # bits to the pager. A broken observer invalidates this witness instance.
                try:
                    sys.stderr.write(f"H24 VFS callback failed: {type(exc).__name__}: {exc}\n")
                    sys.stderr.flush()
                finally:
                    os._exit(86)

        return forward

    def arm(self, cut, callback):
        tid = threading.get_native_id()
        if cut not in ("undecided", "decided") or not callable(callback) or tid in self.active:
            raise ValueError("Invalid H24 journal barrier or duplicate arm on the request thread")
        self.active[tid] = (cut, callback)

    def disarm(self):
        self.active.pop(threading.get_native_id(), None)

    def delete(self, method, filename, sync_dir):
        tid = threading.get_native_id()
        request = self.active.get(tid)
        if not request or normalized(C.string_at(filename).decode("utf-8")) != normalized(self.journal_path):
            return method(self.native_address, filename, sync_dir)
        cut, callback = self.active.pop(tid)
        rc = None
        if cut == "decided":
            rc = method(self.native_address, filename, sync_dir)
            if rc != 0:
                return rc
        callback({
            "point": "before-journal-delete" if cut == "undecided" else "after-journal-delete",
            "journal_path": self.journal_path, "native_filename": C.string_at(filename).decode("utf-8"),
            "native_delete_return": rc, "sync_dir": sync_dir, "thread_id": tid,
            "vfs_name": self.name.decode("ascii"), "native_vfs": self.native_name,
            "sqlite_dll": str(self.dll_path), "sqlite_source_id": self.source_id,
        })
        raise RuntimeError("An armed journal barrier returned before forced witness termination")


_installed = None


def install(db_path):
    """Keep the registered VFS and its ctypes callbacks alive for the witness lifetime."""
    global _installed
    if _installed is None:
        _installed = JournalInterceptor(db_path)
    elif Path(db_path).resolve() != _installed.db_path:
        raise RuntimeError("Witness VFS is already installed for another database")
    return _installed
