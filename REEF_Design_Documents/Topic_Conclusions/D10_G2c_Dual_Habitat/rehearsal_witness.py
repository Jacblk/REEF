"""Observe one bound SSH management connection on outer Reef from a detached service."""
from datetime import datetime
import ipaddress
import os
from pathlib import Path
import json
import re
import select
import socket
import subprocess
import time
from zoneinfo import ZoneInfo


NY = ZoneInfo("America/New_York")
PROC = Path("/proc")
COMM = {"sshd", "sshd-session", "sshd-auth"}
DWELL_NS = 5_000_000_000
MAX_GAP_NS = 250_000_000
JOURNAL_FIELDS = "MESSAGE,_PID,_COMM,_EXE,_SYSTEMD_UNIT,SYSLOG_IDENTIFIER,MESSAGE_ID,_UID"


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def stamp():
    return {"monotonic_ns": time.monotonic_ns(), "wall_epoch_ns": time.time_ns(),
            "new_york": datetime.now(NY).isoformat(timespec="microseconds")}


def boot_id():
    return (PROC / "sys/kernel/random/boot_id").read_text().strip()


def proc(pid):
    path = PROC / str(pid)
    raw = (path / "stat").read_text()
    name, sep, suffix = raw.partition("(")[2].rpartition(")")
    require(sep, "Malformed process stat")
    fields = suffix.split()
    return {"pid": pid, "comm": name, "state": fields[0], "ppid": int(fields[1]),
            "start_ticks": int(fields[19])}


def ssh_processes():
    found = []
    for path in PROC.iterdir():
        if not path.name.isdecimal():
            continue
        try:
            if (path / "comm").read_text().strip() in COMM:
                row = proc(int(path.name))
                if row["comm"] in COMM and row["state"] != "Z":
                    found.append(row)
        except (FileNotFoundError, ProcessLookupError):
            continue
    return sorted(found, key=lambda row: row["pid"])


def ip_port(encoded):
    address, port = encoded.split(":")
    # Linux /proc/net/tcp6 prints each native-endian 32-bit word separately.
    raw = bytes.fromhex(address)
    raw = b"".join(raw[n:n+4][::-1] for n in range(0,len(raw),4))
    ip = ipaddress.ip_address(raw)
    return [str(getattr(ip, "ipv4_mapped", None) or ip), int(port, 16)]


def tcp_table():
    rows = []
    for name in ("tcp", "tcp6"):
        for line in (PROC / "net" / name).read_text().splitlines()[1:]:
            fields = line.split()
            rows.append({"table": name, "local": ip_port(fields[1]), "peer": ip_port(fields[2]),
                         "state": fields[3], "socket_inode": int(fields[9]), "socket_uid": int(fields[7])})
    return rows


def netns():
    return os.readlink(PROC / "self/ns/net")


def read_journal(boot, cursor=None):
    require(boot_id() == boot, "Reef boot changed before journal read")
    argv = ["/usr/bin/journalctl", "--no-pager", "--quiet", "-b", "--output=json",
            "--output-fields="+JOURNAL_FIELDS]
    if cursor is None:
        argv += ["-n", "96"]
    else:
        argv += ["--cursor="+cursor]
    argv += ["_COMM="+name for name in ("sshd","sshd-session","sshd-auth","systemd-journal","systemd-journald")]
    child = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           stdin=subprocess.DEVNULL, timeout=3, check=False,
                           env={"LC_ALL":"C", "PATH":"/usr/bin:/bin", "SYSTEMD_COLORS":"0"})
    require(child.returncode == 0 and not child.stderr and len(child.stdout) <= 2*1024*1024,
            f"SSH journal read exited {child.returncode}: {child.stderr[:512]!r}")
    rows = [json.loads(line) for line in child.stdout.splitlines()]
    require(0 < len(rows) <= 512 and all(row["_BOOT_ID"] == boot.replace("-","")
            and row.get("__CURSOR") and row.get("__MONOTONIC_TIMESTAMP") for row in rows),
            "Missing boot-scoped SSH journal entries")
    if cursor is not None:
        # journalctl's inclusive seek can land on a later entry if the exact
        # bookmark vanished. Reject such reads instead of continuing from there.
        require(rows[0]["__CURSOR"] == cursor, "SSH journal cursor unavailable or rotated away")
        return rows[1:]
    return rows


def bind_setup(ssh_connection, setup_pid=None):
    """Capture under sudo while executing inside the bound login's original ancestry."""
    peer, peer_port, local, local_port = ssh_connection.split()
    client, server = [str(ipaddress.ip_address(peer)),int(peer_port)], [str(ipaddress.ip_address(local)),int(local_port)]
    require(client[0] == "192.168.184.1" and server == ["192.168.184.45",22]
            and 0 < client[1] < 65536, "Unexpected setup transport")
    boot = boot_id()
    timers = stamp()
    chain, pid = [], setup_pid or os.getpid()
    while pid > 1:
        require(len(chain) < 64, "Unexpected process ancestry")
        row = proc(pid)
        chain.append(row)
        pid = row["ppid"]
    ancestors = [row for row in chain if row["comm"] in COMM]
    require(len(ancestors) >= 2 and ancestors[-1]["comm"]=="sshd", "Missing setup SSH ancestry")
    listener, workers = ancestors[-1], ancestors[:-1]
    inventory = ssh_processes()
    require({r["pid"] for r in inventory} == {r["pid"] for r in ancestors},
            "Unbound concurrent SSH daemon/session during admission")
    sockets = tcp_table()
    active = [t for t in sockets if t["local"][1] == server[1] and t["state"] not in {"06","07","0A"}]
    require(len(active)==1 and active[0]["state"]=="01" and active[0]["local"]==server
            and active[0]["peer"]==client and active[0]["socket_inode"]>0, "Setup TCP tuple is not uniquely established")
    all_fds = {}
    for row in workers:
        fds = {}
        for node in (PROC / str(row["pid"]) / "fd").iterdir():
            try:
                target = os.readlink(node)
            except FileNotFoundError:
                continue
            if target.startswith("socket:["):
                fds[node.name] = int(target[8:-1])
        all_fds[str(row["pid"])] = fds
    owned = {inode for fds in all_fds.values() for inode in fds.values()}
    require(active[0]["socket_inode"] in owned, "Bound TCP socket absent from SSH worker FD inventory")
    owned_tcp = [s for s in sockets if s["socket_inode"] in owned]
    require(owned_tcp == active, "Additional TCP path in bound SSH workers")
    owned_unix = []
    for line in (PROC/"net/unix").read_text().splitlines()[1:]:
        fields = line.split(maxsplit=7)
        if int(fields[6]) in owned:
            owned_unix.append({"flags":fields[3], "state":fields[5], "inode":int(fields[6]),
                               "path":fields[7] if len(fields)>7 else None})
    require(not any(int(s["flags"],16) & 0x10000 for s in owned_unix),
            "Unexpected Unix listener in setup workers")
    rows = read_journal(boot)
    refs = [r for r in rows if r.get("_COMM") in COMM and isinstance(r.get("MESSAGE"),str)
            and re.search(r"^Accepted [^ ]+ for reef-admin from "+re.escape(client[0])
                          +r" port "+str(client[1])+r"\b",r["MESSAGE"])]
    require(len(refs)==1, "Matching authenticated setup login missing or ambiguous in boot journal")
    return {"boot_id":boot,"ssh_connection":ssh_connection,"client":client,"server":server,
            "setup_socket":active[0],"worker_socket_fds":all_fds,"worker_unix_sockets":owned_unix,
            "ancestry":chain,"workers":workers,"listener":listener,"sshd_inventory":inventory,
            "authenticated_journal_entry":refs[0],"journal_anchor":rows[-1],
            "listeners":[s for s in sockets if s["local"][1]==server[1] and s["state"]=="0A"],
            "netns":netns(),"started":timers,"ended":stamp()}


class Witness:
    def __init__(self, binding, emit):
        self.binding,self.emit = binding,emit
        self.closed_ns = self.last_ns = None
        self.previous_start = None
        self.gap_max = 0
        self.match = None
        self.match_reason = None
        self.handles = {}
        self.cursor = binding["journal_anchor"]["__CURSOR"]
        self.poller = select.poll()
        self.samples = 0
        self.boot = binding["boot_id"]
        try:
            require(boot_id()==self.boot and netns()==binding["netns"], "Witness boot or network namespace differs")
            for row in binding["workers"]:
                pid = row["pid"]
                handle = os.pidfd_open(pid)
                self.handles[handle] = pid
                current = proc(pid)
                require(current["start_ticks"] == row["start_ticks"] and current["comm"]==row["comm"]
                        and current["state"]!="Z", "Original SSH worker changed during pidfd binding")
                self.poller.register(handle, select.POLLIN)
            self.emit("witness_bound",{"time":stamp(),"binding":binding,"original_pidfds":{
                str(fd):pid for fd,pid in self.handles.items()},"max_sample_gap_ns":MAX_GAP_NS,
                "ssh_scope":"Bound port/tuple, daemon inventory, original worker pidfds and boot journal. "
                            "Operator console and unrelated application protocols lie outside this witness."})
            self.sample(arming=True)
        except BaseException:
            self.close()
            raise

    def _journal(self):
        rows = read_journal(self.boot,self.cursor)
        worker_ids = set(self.handles.values())
        client_ip, port = self.binding["client"]
        for row in rows:
            self.emit("journal_entry",row)
            msg = row.get("MESSAGE")
            require(isinstance(msg,str), "Missing or truncated journal text")
            if row.get("_COMM") in {"systemd-journal","systemd-journald"}:
                require(not re.search(r"suppress|dropped|missed|corrupt|truncat|failed to (?:write|rotate)",
                                      msg,re.I), "Journal reports a potential evidence gap")
            else:
                pid = int(row["_PID"])
                pair = re.search(r"(?<![0-9.])"+re.escape(client_ip)+r" port "+str(port)+r"\b",msg)
                terminal = re.search(r"disconnect|connection closed|connection reset|unexpected EOF|end of file",msg,re.I)
                bound_listener_line = pid == self.binding["listener"]["pid"] and pair and terminal
                require(pid in worker_ids or bound_listener_line, "Unbound SSH journal activity during rehearsal")
                require(not msg.startswith("Accepted ") and "session opened for user" not in msg,
                        "New SSH authentication/session before seal")
                pam = re.search(r"pam_unix\(sshd:session\): session closed for user reef-admin\b",msg)
                if (pair and terminal) or (pid in worker_ids and pam):
                    if self.match is None:
                        self.match=row
                        self.match_reason = ("Bound SSH process and exact peer IP/port terminal message"
                                             if pair and terminal else "Original SSH worker PID and authenticated PAM account close")
            self.cursor = row["__CURSOR"]
        return len(rows)

    def sample(self, arming=False):
        t0 = stamp()
        events = self._journal()
        sockets = [s for s in tcp_table() if s["local"][1] == self.binding["server"][1]]
        active = [s for s in sockets if s["state"] not in {"06","07","0A"}]
        exact = [s for s in active if s["local"]==self.binding["server"] and s["peer"]==self.binding["client"]]
        # A closing TCP record may already have an orphaned zero inode.
        alternate = [s for s in active if s not in exact or
                     s["socket_inode"] not in (0,self.binding["setup_socket"]["socket_inode"])]
        dead = {self.handles[fd] for fd,flags in self.poller.poll(0) if flags & select.POLLIN}
        live = sorted(set(self.handles.values())-dead)
        inventory = ssh_processes()
        listener = self.binding["listener"]
        allowed = {(r["pid"],r["start_ticks"]) for r in [listener,*self.binding["workers"]]}
        extra = [r for r in inventory if (r["pid"],r["start_ticks"]) not in allowed]
        listener_live = any(r["pid"]==listener["pid"] and r["start_ticks"]==listener["start_ticks"] for r in inventory)
        t1 = stamp()
        now = t1["monotonic_ns"]
        # A full measurement must fit between consecutive end and start bounds.
        # Retain both actual start gaps and the conservative inter-sample envelope.
        gap = 0 if self.previous_start is None else now-self.previous_start
        self.gap_max = max(self.gap_max,gap)
        self.samples += 1
        self.emit("ssh_sample",{"seq":self.samples,"start":t0,"end":t1,"journal_cursor":self.cursor,
                                "journal_new_entries":events,"tcp_rows":sockets,"worker_pidfds_live":live,
                                "worker_pidfds_exited":sorted(dead),"sshd_processes":inventory,
                                "previous_start_to_current_end_ns":gap})
        require(gap<=MAX_GAP_NS and now-t0["monotonic_ns"]<=MAX_GAP_NS, "Witness sampling gap exceeded 250 ms")
        require(not alternate and not extra and listener_live, "New SSH transport, changed daemon or unknown session")
        if arming:
            require(len(exact)==1 and exact[0]["state"]=="01" and len(live)==len(self.handles),
                    "Setup was not live at detached witness admission")
        if self.closed_ns is not None:
            require(not active and not live, "Management transport reopened following confirmed disconnect")
        elif not active and not live and self.match is not None:
            self.closed_ns = now
            self.emit("ssh_closed",{"time":t1,"setup":self.binding["ssh_connection"],
                                    "journal_event":self.match,"journal_match_reason":self.match_reason,
                                    "original_pidfds_exited":sorted(dead)})
        self.last_ns,self.previous_start = now,t0["monotonic_ns"]
        return {"closed":self.closed_ns is not None,"closed_ns":self.closed_ns,
                "continuous_ns":0 if self.closed_ns is None else now-self.closed_ns,"sample_ns":now,
                "journal_cursor":self.cursor,"samples":self.samples,"max_gap_ns":self.gap_max}

    def finish(self):
        result=self.sample()
        require(result["closed"] and result["continuous_ns"]>=DWELL_NS,"Offline dwell was incomplete")
        return result

    def close(self):
        for fd in self.handles:
            os.close(fd)
        self.handles.clear()
