"""Read-only Reef desktop for an existing local Linux graphical session.

Tk is an optional operating-system dependency. This tool only calls the public
Core snapshot interface; closing it never requests Core or member shutdown.
"""

import argparse
import errno
import hashlib
import math
import os
from pathlib import Path
import queue
import re
import socket
import sys
import threading


ROOT = Path(__file__).resolve().parent.parent
POLL_SECONDS = 2.0
REQUEST_TIMEOUT_SECONDS = 3.0


def core_client(root):
    """Import the public service client only when a connection is requested."""
    from reef.core import CoreServiceClient

    return CoreServiceClient(root, timeout_seconds=REQUEST_TIMEOUT_SECONDS)


def label(value, fallback="Unknown", limit=120):
    if not isinstance(value, str) or not value:
        return fallback
    return "".join(char if char.isprintable() else " " for char in value)[:limit]


def snapshot_view(response):
    """Keep only the snapshot fields this read-only desktop renders."""
    if not isinstance(response, dict) or response.get("status") != "known":
        raise ValueError("snapshot_unavailable")
    result = response.get("result")
    if (not isinstance(result, dict) or not isinstance(result.get("service"), dict)
            or not isinstance(result.get("members"), list)
            or not isinstance(result.get("operations", []), list)):
        raise ValueError("snapshot_invalid")
    members = []
    for member in result["members"]:
        if not isinstance(member, dict) or not isinstance(member.get("member_id"), str):
            raise ValueError("snapshot_invalid")
        members.append({field: label(member.get(field)) for field in (
            "member_id", "display_name", "identity_state", "brain_state", "habitat_state")})
    service = result["service"]
    return {
        "service": {"state": label(service.get("state")),
                    "instance_id": label(service.get("instance_id")),
                    "pid": str(service["pid"]) if type(service.get("pid")) is int else "Unknown"},
        "members": members,
        "operation_count": len(result.get("operations", [])),
    }


class SnapshotPoller:
    """Read snapshots off the Tk thread and retain only the newest update."""

    def __init__(self, root, *, client_factory=core_client, interval_seconds=POLL_SECONDS):
        if (not isinstance(interval_seconds, (int, float)) or isinstance(interval_seconds, bool)
                or not math.isfinite(interval_seconds) or interval_seconds <= 0):
            raise ValueError("A positive finite polling interval is required")
        self.root = root
        self.client_factory = client_factory
        self.interval_seconds = interval_seconds
        self.updates = queue.Queue(maxsize=1)
        self.stopped = threading.Event()
        self.wake = threading.Event()
        self.thread = None

    def start(self):
        if self.thread is not None or self.stopped.is_set():
            return
        self.thread = threading.Thread(target=self.run, name="reef-desktop-status", daemon=True)
        self.thread.start()

    def refresh(self):
        self.wake.set()

    def close(self):
        self.stopped.set()
        self.wake.set()

    def take_latest(self):
        try:
            return self.updates.get_nowait()
        except queue.Empty:
            return None

    def publish(self, update):
        if self.stopped.is_set():
            return
        try:
            self.updates.put_nowait(update)
        except queue.Full:
            self.take_latest()
            self.updates.put_nowait(update)

    def run(self):
        while not self.stopped.is_set():
            self.wake.clear()
            try:
                client = self.client_factory(self.root)
                snapshot = snapshot_view(client.request("snapshot"))
                update = {"connected": True, "snapshot": snapshot}
            except Exception:
                # Provider errors, private paths and exception strings are not UI data.
                update = {"connected": False, "snapshot": None}
            self.publish(update)
            if self.stopped.is_set():
                break
            self.wake.wait(self.interval_seconds)


def local_display(environment):
    """Return one canonical local X display, including equivalent screen forms."""
    if any(environment.get(key) for key in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY")):
        return None
    match = re.fullmatch(r"(?:unix)?:([0-9]+)(?:\.[0-9]+)?", environment.get("DISPLAY", ""))
    return ":" + str(int(match.group(1))) if match else None


def acquire_session_lock(scope, *, uid=None):
    """Hold a Linux abstract socket; it vanishes automatically on process exit."""
    owner = os.getuid() if uid is None else uid
    digest = hashlib.sha256(scope.encode("utf-8")).hexdigest()[:32]
    lock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        lock.bind("\0reef-desktop-" + str(owner) + "-" + digest)
    except OSError as error:
        lock.close()
        if error.errno == errno.EADDRINUSE:
            return None
        raise
    return lock


class ReefDesktop:
    """Tk widgets stay on the creating thread; only snapshot reads use a worker."""

    def __init__(self, window, poller, *, fullscreen=False):
        import tkinter as tk
        from tkinter import ttk

        self.window, self.poller = window, poller
        self.closed = False
        self.after_id = None
        self.last_snapshot = None
        self.current_page = "Conversations"
        window.title("Reef")
        window.geometry("1100x720")
        window.minsize(780, 480)
        window.configure(background="#f2f5f3")
        if fullscreen:
            # Geometry also covers a bare X server without an EWMH window manager.
            window.overrideredirect(True)
            window.geometry(f"{window.winfo_screenwidth()}x{window.winfo_screenheight()}+0+0")
            window.after_idle(window.focus_force)
        window.protocol("WM_DELETE_WINDOW", self.close)
        window.bind("<Control-q>", lambda event: self.close())
        style = ttk.Style(window)
        if "clam" in style.theme_names():
            style.theme_use("clam")
        style.configure("Reef.Treeview", rowheight=34, font=("sans-serif", 10),
                        background="#ffffff", fieldbackground="#ffffff", borderwidth=0)
        style.configure("Reef.Treeview.Heading", font=("sans-serif", 10, "bold"),
                        padding=(8, 10))

        rail = tk.Frame(window, background="#123c33", width=210)
        rail.pack(side="left", fill="y")
        rail.pack_propagate(False)
        tk.Label(rail, text="REEF", font=("sans-serif", 24, "bold"),
                 foreground="#e3f6ea", background="#123c33", anchor="w").pack(
                     fill="x", padx=24, pady=(28, 6))
        tk.Label(rail, text="YOUR LOCAL WORKSPACE", font=("sans-serif", 8),
                 foreground="#9fc4b7", background="#123c33", anchor="w").pack(
                     fill="x", padx=24, pady=(0, 32))
        self.navigation = {}
        for name in ("Conversations", "Members", "Core status"):
            button = tk.Button(rail, text=name, command=lambda page=name: self.show_page(page),
                               anchor="w", relief="flat", borderwidth=0, padx=18, pady=13,
                               font=("sans-serif", 11), foreground="#e3f6ea", background="#123c33",
                               activebackground="#24564a", activeforeground="#ffffff")
            button.pack(fill="x", padx=12, pady=3)
            self.navigation[name] = button
        tk.Button(rail, text="Close desktop", command=self.close, relief="flat", borderwidth=0,
                  font=("sans-serif", 10), background="#24564a", foreground="#e3f6ea",
                  activebackground="#326c5d", activeforeground="#ffffff", pady=12).pack(
                      side="bottom", fill="x", padx=16, pady=22)

        workspace = tk.Frame(window, background="#f2f5f3")
        workspace.pack(side="left", fill="both", expand=True, padx=32, pady=26)
        header = tk.Frame(workspace, background="#f2f5f3")
        header.pack(fill="x", pady=(0, 24))
        self.connection = tk.StringVar(value="Connecting to Core...")
        tk.Label(header, textvariable=self.connection, background="#f2f5f3", foreground="#4d665d",
                 font=("sans-serif", 10), anchor="w").pack(side="left", fill="x", expand=True)
        ttk.Button(header, text="Reconnect", command=poller.refresh).pack(side="right")
        self.pages = {}
        for name in self.navigation:
            page = tk.Frame(workspace, background="#f2f5f3")
            self.pages[name] = page
            tk.Label(page, text=name, font=("sans-serif", 26, "bold"), foreground="#173f34",
                     background="#f2f5f3", anchor="w").pack(fill="x", pady=(0, 22))

        conversation_page = self.pages["Conversations"]
        card = tk.Frame(conversation_page, background="white", padx=32, pady=36)
        card.pack(fill="both", expand=True)
        tk.Label(card, text="A place for your conversations", background="white", foreground="#214d3f",
                 font=("sans-serif", 18, "bold"), anchor="w").pack(fill="x", pady=(12, 14))
        self.conversation_message = tk.StringVar(value=(
            "Messaging is not connected yet.\n\n"
            "This desktop shows member and Core status.\n"
            "Private chats and groups will appear here when messaging is available."))
        tk.Label(card, textvariable=self.conversation_message, background="white", foreground="#61746b",
                 font=("sans-serif", 12), justify="left", anchor="nw", wraplength=510).pack(fill="both")

        member_page = self.pages["Members"]
        self.member_summary = tk.StringVar(value="Waiting for Core...")
        tk.Label(member_page, textvariable=self.member_summary, foreground="#61746b", background="#f2f5f3",
                 font=("sans-serif", 11), anchor="w").pack(fill="x", pady=(0, 14))
        table_frame = tk.Frame(member_page)
        table_frame.pack(fill="both", expand=True)
        columns = ("name", "identity", "brain", "habitat")
        self.member_table = ttk.Treeview(table_frame, columns=columns, show="headings", style="Reef.Treeview")
        for column, title in zip(columns, ("Member", "Identity", "Brain", "Habitat")):
            self.member_table.heading(column, text=title)
            self.member_table.column(column, width=160, minwidth=100, stretch=True)
        scroll = ttk.Scrollbar(table_frame, orient="vertical", command=self.member_table.yview)
        self.member_table.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.member_table.pack(fill="both", expand=True)

        status_page = self.pages["Core status"]
        self.core_status = tk.StringVar(value="Waiting for Core...\n\nThe desktop does not start or stop Core.")
        tk.Label(status_page, textvariable=self.core_status, justify="left", anchor="nw", padx=28, pady=28,
                 font=("sans-serif", 12), background="white", foreground="#345b4d", wraplength=580).pack(
                     fill="both", expand=True)
        tk.Label(workspace, text="Closing this window disconnects the desktop. Core keeps running.",
                 foreground="#75877f", background="#f2f5f3", font=("sans-serif", 9), anchor="w").pack(
                     side="bottom", fill="x", pady=(20, 0))
        self.show_page("Conversations")
        poller.start()
        self.schedule_update()

    def show_page(self, name):
        self.current_page = name
        for page_name, page in self.pages.items():
            page.pack_forget()
            self.navigation[page_name].configure(background="#24564a" if name == page_name else "#123c33")
        self.pages[name].pack(fill="both", expand=True)

    def apply_update(self, update):
        if not update["connected"]:
            self.connection.set("Disconnected - showing last received state" if self.last_snapshot else
                                "Core unavailable - reconnecting...")
            if self.last_snapshot is None:
                self.member_summary.set("Members are unavailable while Core is disconnected.")
                self.core_status.set("Core could not be reached.\n\nThe desktop will retry automatically.\n"
                                     "You can also select Reconnect.")
            return
        snapshot = update["snapshot"]
        self.last_snapshot = snapshot
        self.connection.set("Connected to Core")
        members = snapshot["members"]
        self.member_summary.set(f"{len(members)} registered member(s)" if members else "No registered members.")
        for row in self.member_table.get_children():
            self.member_table.delete(row)
        for member in members:
            name = member["display_name"] if member["display_name"] != "Unknown" else member["member_id"]
            self.member_table.insert("", "end", values=(name, member["identity_state"], member["brain_state"],
                                                       member["habitat_state"]))
        service = snapshot["service"]
        self.core_status.set(
            f"Service state: {service['state']}\nProcess ID: {service['pid']}\n"
            f"Service instance: {service['instance_id']}\n\n"
            f"Registered members: {len(members)}\nObserved operations: {snapshot['operation_count']}\n\n"
            "This desktop reads status only. No model request or member activity is started here.")

    def schedule_update(self):
        if self.closed:
            return
        update = self.poller.take_latest()
        if update is not None:
            self.apply_update(update)
        self.after_id = self.window.after(100, self.schedule_update)

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.poller.close()
        if self.after_id is not None:
            self.window.after_cancel(self.after_id)
        self.window.destroy()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True, help="Core service state directory.")
    parser.add_argument("--fullscreen", action="store_true", help="Use the entire display without a window manager.")
    args = parser.parse_args(argv)
    if sys.platform != "linux" or os.getuid() == 0 or os.getuid() != os.geteuid():
        parser.error("The desktop requires a non-root Linux user")
    display = local_display(os.environ)
    if display is None:
        parser.error("The desktop requires an existing local X display without an SSH session")
    sys.path.insert(0, str(ROOT))
    try:
        lock = acquire_session_lock("display:" + display)
    except OSError:
        print("Reef could not secure its desktop session.", file=sys.stderr)
        return 1
    if lock is None:
        print("Reef desktop is already open on this display.", file=sys.stderr)
        return 0
    try:
        try:
            import tkinter as tk
        except ImportError:
            print("Reef desktop requires the operating system's Python Tk package.", file=sys.stderr)
            return 1
        try:
            window = tk.Tk()
        except tk.TclError:
            print("Reef could not open the local graphical display.", file=sys.stderr)
            return 1
        app = ReefDesktop(window, SnapshotPoller(args.root), fullscreen=args.fullscreen)
        try:
            window.mainloop()
        finally:
            if not app.closed:
                app.close()
    finally:
        lock.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
