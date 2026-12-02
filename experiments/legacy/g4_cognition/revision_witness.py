"""Bind the revision trial's optional single loopback relay to its original SSH session."""

import ipaddress
import os
import re

import rehearsal_witness as original


def socket_fds(row):
    result = {}
    for fd in (original.PROC / str(row["pid"]) / "fd").iterdir():
        try:
            target = os.readlink(fd)
        except FileNotFoundError:
            continue
        if target.startswith("socket:["):
            result[fd.name] = int(target[8:-1])
    return result


def bind_relay(port, rows, extra, chain):
    require = original.require
    require(type(port) is int and 1024 <= port <= 65535, "Invalid reverse relay port")
    address = ["127.0.0.1", port]
    listeners = [r for r in extra if r["local"] == address and r["state"] == "0A"]
    accepted = [r for r in extra if r["local"] == address and r["state"] == "01" and r["peer"][0] == address[0]]
    require(len(extra) == 2 and len(listeners) == len(accepted) == 1, "Unbound SSH relay socket")
    pair = [r for r in rows if r["state"] == "01" and r["peer"] == address and r["local"] == accepted[0]["peer"]]
    require(len(pair) == 1 and pair[0]["socket_inode"] > 0, "Missing unique loopback relay client")
    owners = []
    for row in chain:
        if row["comm"] in original.COMM:
            break
        fds = socket_fds(row)
        if pair[0]["socket_inode"] in fds.values():
            owners.append({"identity": row, "socket_fds": fds})
    require(owners, "Relay client does not belong to the admitting process ancestry")
    return {"address": address, "listener": listeners[0], "accepted": accepted[0], "client": pair[0], "owners": owners}


def bind_setup(connection, relay_port=None):
    if relay_port is None:
        return original.bind_setup(connection)
    # The original rehearsal admits no reverse forwards. This transport has one
    # named, authenticated loopback peer; preserve the original checks on port 22.
    require = original.require
    peer, peer_port, local, local_port = connection.split()
    client = [str(ipaddress.ip_address(peer)), int(peer_port)]
    server = [str(ipaddress.ip_address(local)), int(local_port)]
    require(client[0] == "192.168.184.1" and server == ["192.168.184.45", 22] and 0 < client[1] < 65536,
            "Unexpected setup transport")
    start, boot = original.stamp(), original.boot_id()
    chain, pid = [], os.getpid()
    while pid > 1:
        require(len(chain) < 64, "Unexpected SSH ancestry")
        entry = original.proc(pid)
        chain.append(entry)
        pid = entry["ppid"]
    ancestry = [r for r in chain if r["comm"] in original.COMM]
    require(len(ancestry) >= 2 and ancestry[-1]["comm"] == "sshd", "Unbound setup SSH process tree")
    listener, workers = ancestry[-1], ancestry[:-1]
    inventory = original.ssh_processes()
    require({(r["pid"], r["start_ticks"]) for r in inventory} == {(r["pid"], r["start_ticks"]) for r in ancestry},
            "Unbound concurrent SSH listener or session")
    tcp = original.tcp_table()
    active = [r for r in tcp if r["local"][1] == server[1] and r["state"] not in ("06", "07", "0A")]
    require(len(active) == 1 and active[0]["state"] == "01" and active[0]["local"] == server
            and active[0]["peer"] == client and active[0]["socket_inode"] > 0, "Setup TCP tuple differs")
    fds = {str(row["pid"]): socket_fds(row) for row in workers}
    owned = {inode for sockets in fds.values() for inode in sockets.values()}
    require(active[0]["socket_inode"] in owned, "Original TCP socket is outside SSH worker ownership")
    relay = bind_relay(relay_port, tcp, [r for r in tcp if r["socket_inode"] in owned and r not in active], chain)
    unix = []
    for line in (original.PROC / "net/unix").read_text().splitlines()[1:]:
        row = line.split(maxsplit=7)
        if int(row[6]) in owned:
            require(not int(row[3], 16) & 0x10000, "Unexpected Unix listener in bound SSH workers")
            unix.append({"flags": row[3], "state": row[5], "inode": int(row[6]), "path": row[7] if len(row) == 8 else None})
    journal = original.read_journal(boot)
    pattern = r"^Accepted [^ ]+ for reef-admin from " + re.escape(client[0]) + r" port " + str(client[1]) + r"\b"
    admissions = [r for r in journal if r.get("_COMM") in original.COMM and isinstance(r.get("MESSAGE"), str)
                  and re.search(pattern, r["MESSAGE"])]
    require(len(admissions) == 1, "Bound accepted-login journal entry missing or ambiguous")
    return {"boot_id": boot, "ssh_connection": connection, "client": client, "server": server,
            "setup_socket": active[0], "worker_socket_fds": fds, "worker_unix_sockets": unix, "ancestry": chain,
            "workers": workers, "listener": listener, "sshd_inventory": inventory, "relay": relay,
            "listeners": [r for r in tcp if r["local"][1] == server[1] and r["state"] == "0A"],
            "authenticated_journal_entry": admissions[0], "journal_anchor": journal[-1],
            "netns": original.netns(), "started": start, "ended": original.stamp()}


class Witness(original.Witness):
    def sample(self, arming=False):
        measured = super().sample(arming=arming)
        relay = self.binding.get("relay")
        if relay:
            bound = [relay[k] for k in ("listener", "accepted", "client")]
            live = [r for r in original.tcp_table() if relay["address"] in (r["local"], r["peer"])
                    and r["state"] not in ("06", "07")]
            self.emit("relay_sample", {"seq": self.samples, "rows": live, "time": original.stamp()})
            original.require(all(any(r["local"] == b["local"] and r["peer"] == b["peer"]
                                     and r["socket_inode"] in (0, b["socket_inode"]) for b in bound) for r in live),
                             "A different connection used the bound relay endpoint")
            if arming:
                original.require(live and {r["socket_inode"] for r in live} == {r["socket_inode"] for r in bound},
                                 "Relay changed before detached admission")
            if measured["closed"]:
                original.require(not live, "Bound forwarding path remains after SSH worker exit")
        return measured
