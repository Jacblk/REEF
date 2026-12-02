"""Same-boot connector transport for one original, active guest visit."""

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time
from uuid import uuid4

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    __package__ = "reef.capabilities"

from experiments.task_lifecycle.connector_bridge import LocalStream
from reef.capabilities.contracts import json_copy
from experiments.task_lifecycle.task_evidence import source_inventory
from experiments.task_lifecycle.task_protocol import CHUNK, MAX_BYTES, canonical, controller_item, guest_init
from experiments.task_lifecycle.task_recovery import RunLock, append_json, connect, observe_outer_boot, outer_boot_matches, process_alive, process_start, require


class ConnectorLost(ConnectionError):
    """The coordinator lost its transport subprocess before receiving its answer."""


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def remaining(deadline_ns):
    left = (deadline_ns - time.time_ns()) / 1e9
    if left <= 0:
        raise TimeoutError("Original connector deadline expired")
    return left


def transport_identity(transport):
    return {k: transport[k] for k in ("kind", "guest_pid", "process_start", "unit", "invocation",
                                      "instance", "uid", "gid") if k in transport}


class VisitConnector:
    def __init__(self, root, config):
        self.root = root
        self.deadline_ns = config["deadline_ns"]
        self.generation = config["generation"]
        self.binding = config["binding"]
        self.transport = config["transport"]
        self.expected = config.get("pending")
        self.db = self.stream = None
        remaining(self.deadline_ns)
        self.lock = RunLock(root / "connector.lock")
        try:
            self._open()
        except BaseException:
            self.close()
            raise

    def _open(self):
        run, desc = self.binding, self.transport
        boot, scope, source = (run[k] for k in ("guest_boot", "scope", "source_sha256"))
        require(run["visit"] == 1 and all(type(value) is str and value and not any(
            c.isspace() for c in value) for value in (run["run_id"], run["task_id"], boot, scope))
            and len(source) == 64 and all(c in "0123456789abcdef" for c in source), "Invalid visit binding")
        if "controller_sha256" in run:
            require(sha(guest_init()) == run["controller_sha256"], "Guest controller source changed")
            require(sha(canonical(source_inventory())) == source, "Frozen connector source changed")
        require(process_alive(desc["guest_pid"], desc["process_start"]), "Original guest identity differs")
        path = self.root / "connector.sqlite"
        g = self.generation
        require(g in (1, 2), "Connector generation is outside the bound")
        if g == 1:
            path.touch(mode=0o600, exist_ok=False)
        self.db = connect(path)
        bind = canonical(run).decode()
        identity = canonical(transport_identity(desc)).decode()
        fingerprint = sha(canonical(desc))
        if g == 1:
            observation = observe_outer_boot(run["reef_boot"])
            self.db.executescript("""
                CREATE TABLE meta(binding TEXT NOT NULL, transport_identity TEXT NOT NULL,
                    deadline_ns INTEGER NOT NULL, descriptor_sha TEXT NOT NULL, outer_boot TEXT NOT NULL);
                CREATE TABLE events(sequence INTEGER PRIMARY KEY, generation INTEGER NOT NULL,
                    kind TEXT NOT NULL, data TEXT NOT NULL, created_ns INTEGER NOT NULL);
                CREATE TABLE requests(wire_id TEXT PRIMARY KEY, request TEXT NOT NULL, request_sha TEXT NOT NULL,
                    response TEXT, response_sha TEXT, stage TEXT NOT NULL, accepted_generation INTEGER NOT NULL,
                    sent_generation INTEGER, stream_offset INTEGER NOT NULL);
            """)
            self.db.execute("INSERT INTO meta VALUES(?,?,?,?,?)",
                            (bind, identity, self.deadline_ns, fingerprint, canonical(observation).decode()))
        meta = self.db.execute("SELECT * FROM meta").fetchall()
        require(len(meta) == 1 and meta[0]["binding"] == bind and meta[0]["transport_identity"] == identity
                and meta[0]["descriptor_sha"] == fingerprint and meta[0]["deadline_ns"] == self.deadline_ns
                and outer_boot_matches({**run, "outer_boot_observation": json.loads(meta[0]["outer_boot"])}),
                "Original connector binding changed")
        previous = None
        if g == 2:
            previous = self._original_answer()
        if desc["kind"] == "local":
            self.stream = LocalStream(desc, self.deadline_ns, previous["stream_offset"] if g == 2 else 0)
        elif desc["kind"] == "native":
            from experiments.task_lifecycle.connector_native_transport import open_native_transport
            self.stream = open_native_transport(desc, run, self.deadline_ns, g)
        else:
            raise ValueError("Unsupported guest transport")
        self.event("online", {"pid": os.getpid(), "process_start": process_start(os.getpid())})
        if g == 2:
            self._resume(previous)
            return
        if desc["kind"] == "local":
            require(self.read() == f"G4 READY {boot} fixture", "Guest READY differs")
            nonce = uuid4().hex
            self.send("CHALLENGE " + nonce)
            require(self.read() == f"G4 CHALLENGE {nonce} {boot}", "Original guest challenge differs")
        self.send(f"BIND B {boot} {scope} {source} RECONNECT1")

    def event(self, kind, value):
        self.db.execute("INSERT INTO events(generation,kind,data,created_ns) VALUES(?,?,?,?)",
                        (self.generation, kind, canonical(value).decode(), time.time_ns()))

    def send(self, line):
        remaining(self.deadline_ns)
        require(len(line) <= 1024 and "\n" not in line and "\r" not in line, "Invalid outgoing frame")
        self.stream.send(line)
        self.event("frame", {"direction": "connector", "line": line})

    def read(self):
        line = self.stream.line("G4 ", min(15, remaining(self.deadline_ns)))
        require(len(line) <= 1024, "Oversized guest frame")
        self.event("frame", {"direction": "guest", "line": line})
        return line

    def _original_answer(self):
        owners = self.db.execute("SELECT data FROM events WHERE generation=1 AND kind='online'").fetchall()
        require(len(owners) == 1, "Original connector process binding is unavailable")
        owner = json.loads(owners[0][0])
        require(type(owner["pid"]) is int and type(owner["process_start"]) is str
                and not process_alive(owner["pid"], owner["process_start"]), "Original connector is still active")
        rows = self.db.execute("SELECT * FROM requests WHERE stage!='received'").fetchall()
        require(len(rows) == 1 and rows[0]["stage"] == "answered" and rows[0]["sent_generation"] is None
                and rows[0]["accepted_generation"] == 1, "Guest response position is unresolved")
        row = rows[0]
        require(sha(row["request"].encode()) == row["request_sha"]
                and sha(row["response"].encode()) == row["response_sha"], "Original response binding differs")
        require(self.expected == self._marker(row), "Original coordinator request or response differs")
        require(not self.db.execute("SELECT 1 FROM events WHERE generation=2").fetchone(),
                "A replacement connector already entered")
        return row

    @staticmethod
    def _marker(row):
        return {"correlation": row["wire_id"], "request_sha": row["request_sha"], "response_sha": row["response_sha"]}

    def _resume(self, row):
        nonce = uuid4().hex
        self.send("RESUME " + nonce)
        run = self.binding
        expected = (f"G4 RESUME {nonce} {run['guest_boot']} {run['scope']} {run['source_sha256']} "
                    f"{row['wire_id']} {row['request_sha']} awaiting-response")
        require(self.read() == expected, "Active guest resume challenge or cursor differs")
        self.event("resumed", {**self._marker(row), "guest_boot": run["guest_boot"], "nonce": nonce})

    def next_request(self):
        existing = self.db.execute("SELECT wire_id,stage FROM requests").fetchall()
        require(all(row["stage"] == "received" for row in existing) and len(existing) < 128,
                "Previous response is unresolved or guest budget exhausted")
        require(not self.db.execute("SELECT 1 FROM events WHERE kind='outcome'").fetchone(),
                "Guest outcome already recorded")
        wire, value = controller_item(self.read, self.binding["guest_boot"], {r["wire_id"] for r in existing})
        if wire is None:
            self.event("outcome", value)
        else:
            raw = canonical(value)
            self.db.execute("INSERT INTO requests(wire_id,request,request_sha,stage,accepted_generation,stream_offset) "
                            "VALUES(?,?,?,'pending',?,?)", (wire, raw.decode(), sha(raw), self.generation,
                            getattr(self.stream, "offset", 0)))
        return [wire, value]

    def answer(self, wire, response, hold):
        raw = canonical(json_copy(response, MAX_BYTES))
        require(0 < len(raw) <= MAX_BYTES, "Response exceeds the bounded guest payload")
        changed = self.db.execute("UPDATE requests SET response=?,response_sha=?,stage='answered' "
                                  "WHERE wire_id=? AND stage='pending'", (raw.decode(), sha(raw), wire))
        require(changed.rowcount == 1, "Request is unavailable or already answered")
        row = self.db.execute("SELECT * FROM requests WHERE wire_id=?", (wire,)).fetchone()
        if hold:
            require(self.generation == 1, "A second fault exceeds the run bound")
            self.event("held", self._marker(row))

    def deliver(self, marker):
        wire = marker["correlation"]
        row = self.db.execute("SELECT * FROM requests WHERE wire_id=?", (wire,)).fetchone()
        require(row is not None and self._marker(row) == marker, "Authorized delivery binding differs")
        self.event("delivery-authorized", marker)
        raw = row["response"].encode()
        digest = sha(raw)
        require(digest == row["response_sha"], "Original response digest changed")
        changed = self.db.execute("UPDATE requests SET stage='sending',sent_generation=? "
                                  "WHERE wire_id=? AND stage='answered'", (self.generation, wire))
        require(changed.rowcount == 1, "Response send already entered")
        encoded = base64.b64encode(raw).decode()
        chunks = [encoded[i:i + CHUNK] for i in range(0, len(encoded), CHUNK)]
        self.send(f"RES {wire} {len(raw)} {digest} {len(chunks)}")
        for index, chunk in enumerate(chunks):
            self.send(f"DATA {wire} {index} {chunk}")
        self.send(f"END {wire}")
        require(self.read() == f"G4 RECEIVED {wire} {len(raw)} {digest}", "Guest response receipt differs")
        self.db.execute("UPDATE requests SET stage='received' WHERE wire_id=?", (wire,))

    def finish(self):
        require(self.db.execute("SELECT COUNT(*) FROM events WHERE kind='outcome'").fetchone()[0] == 1
                and not self.db.execute("SELECT 1 FROM events WHERE kind='release'").fetchone(),
                "Original guest outcome is unavailable")
        boot = self.binding["guest_boot"]
        self.send("CLOSE " + boot)
        require(self.read() == "G4 POWEROFF " + boot, "Original poweroff receipt differs")
        self.event("release", {"guest_boot": boot})
        return {"guest_boot": boot, "poweroff": True}

    def close(self):
        try:
            if self.stream is not None:
                self.stream.close()
        finally:
            if self.db is not None:
                self.db.close()
            self.lock.close()


def child(root):
    service = None
    try:
        service = VisitConnector(root, json.loads(sys.stdin.buffer.readline(131072)))
        print('{"ok":true,"result":null}', flush=True)
        for raw in sys.stdin.buffer:
            require(len(raw) <= 131072, "Oversized coordinator command")
            remaining(service.deadline_ns)
            command = json.loads(raw)
            action = command["action"]
            if action == "next":
                result = service.next_request()
            elif action in ("prepare", "hold"):
                result = service.answer(command["correlation"], command["response"], action == "hold")
            elif action == "deliver":
                result = service.deliver(command["marker"])
            elif action == "finish":
                result = service.finish()
            else:
                raise ValueError("Unknown coordinator command")
            print(canonical({"ok": True, "result": result}).decode(), flush=True)
            if action == "finish":
                return 0
        return 2
    except Exception as error:
        print(canonical({"ok": False, "reason": str(error)[:240]}).decode(), flush=True)
        return 2
    finally:
        if service is not None:
            service.close()


class ConnectorPair:
    """Drive two independent transport processes from a single surviving coordinator."""

    def __init__(self, root, *, deadline_ns):
        self.root = Path(root).resolve(strict=True)
        self.deadline_ns = deadline_ns
        self.generation = 0
        self.process = self.reader = self.responses = None
        self.held = False
        self.pending = self.current = None

    def record(self, kind, **details):
        append_json(self.root / "connector-processes.jsonl", {"kind": kind, "generation": self.generation,
            "pid": self.process.pid, "process_start": self.process_start,
            "recorded_ns": time.time_ns(), **details})

    def start(self, transport, binding):
        require(self.generation == 0, "Connector trial already started")
        (self.root / "connector-processes.jsonl").touch(mode=0o600, exist_ok=False)
        self.transport = json.loads(canonical(transport))
        self.binding = json.loads(canonical(binding))
        self._spawn()

    def _spawn(self):
        remaining(self.deadline_ns)
        self.generation += 1
        proc = subprocess.Popen([sys.executable, "-I", "-B", str(Path(__file__).resolve()),
                                 "--root", str(self.root)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, bufsize=0)
        self.process = proc
        self.process_start = process_start(proc.pid)
        require(self.process_start is not None, "Connector process identity is unavailable")
        self.record("start")
        responses = queue.Queue()
        self.responses = responses

        def read_responses():
            try:
                while True:
                    raw = proc.stdout.readline(131073)
                    responses.put(raw)
                    if not raw or len(raw) > 131072:
                        return
            except (ValueError, OSError):
                responses.put(b"")

        self.reader = threading.Thread(target=read_responses, daemon=True)
        self.reader.start()
        self._call({"generation": self.generation, "binding": self.binding, "transport": self.transport,
                    "deadline_ns": self.deadline_ns, "pending": self.pending})

    def _call(self, command):
        remaining(self.deadline_ns)
        if self.process is None or self.process.poll() is not None:
            raise ConnectorLost("Connector is unavailable")
        raw = canonical(command) + b"\n"
        require(len(raw) <= 131072, "Oversized coordinator command")
        try:
            self.process.stdin.write(raw)
            self.process.stdin.flush()
        except (BrokenPipeError, OSError) as error:
            raise ConnectorLost("Connector input closed") from error
        try:
            raw = self.responses.get(timeout=remaining(self.deadline_ns))
        except queue.Empty as error:
            raise TimeoutError("Connector deadline expired") from error
        if not raw:
            raise ConnectorLost("Connector exited without a complete observation")
        require(len(raw) <= 131072, "Oversized connector observation")
        row = json.loads(raw)
        require(row.get("ok") is True, row.get("reason") or "Connector refused command")
        return row["result"]

    def next_request(self):
        require(not self.held, "Connector is held before response delivery")
        wire, request = self._call({"action": "next"})
        self.current = None if wire is None else {"correlation": wire, "request_sha": sha(canonical(request))}
        return wire, request

    def _prepare(self, correlation, response, action):
        require(self.current is not None and correlation == self.current["correlation"] and self.pending is None,
                "Response correlation differs from the current guest request")
        self.pending = {**self.current, "response_sha": sha(canonical(response))}
        self._call({"action": action, "correlation": correlation, "response": response})

    def _deliver(self, before_delivery):
        remaining(self.deadline_ns)
        if before_delivery is not None:
            require(before_delivery() is not False, "Response delivery authority is unavailable")
        self._call({"action": "deliver", "marker": self.pending})
        self.pending = self.current = None

    def answer(self, correlation, response, *, before_delivery=None):
        require(not self.held, "Connector is held before response delivery")
        try:
            self._prepare(correlation, response, "prepare")
            self._deliver(before_delivery)
        except ConnectorLost:
            self.recover_lost(before_delivery=before_delivery)

    def hold_answer(self, correlation, response):
        require(self.generation == 1 and not self.held, "Connector fault budget already consumed")
        self._prepare(correlation, response, "hold")
        self.held = True

    def _retire(self, kind, *, force):
        proc = self.process
        if force and proc.poll() is None:
            proc.kill()
        try:
            code = proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            code = proc.wait(timeout=5)
            kind = "cleanup"
        if self.reader is not None:
            self.reader.join(5)
        proc.stdin.close()
        proc.stdout.close()
        self.record(kind, returncode=code)
        self.process = None
        return code

    def recover_lost(self, *, before_delivery=None):
        """Resume only when a real prior process has exited and no response send began."""
        require(self.generation == 1 and self.pending is not None and self.process is not None,
                "No original connector response is eligible for recovery")
        try:
            self.process.wait(timeout=min(2, remaining(self.deadline_ns)))
        except subprocess.TimeoutExpired as error:
            raise ValueError("Original connector is still active") from error
        pid, started = self.process.pid, self.process_start
        self._retire("loss", force=False)
        require(not process_alive(pid, started), "Original connector exit was not established")
        self._spawn()
        self._deliver(before_delivery)
        self.held = False

    def replace(self, *, before_delivery=None):
        remaining(self.deadline_ns)
        require(self.generation == 1 and self.held and self.process.poll() is None
                and process_alive(self.process.pid, self.process_start), "Original held connector is unavailable")
        pid, started = self.process.pid, self.process_start
        require(self._retire("kill", force=True) != 0 and not process_alive(pid, started),
                "Original connector loss was not observed")
        self._spawn()
        self._deliver(before_delivery)
        self.held = False

    def finish(self):
        require(not self.held, "Original response remains held")
        release = self._call({"action": "finish"})
        require(self._retire("exit", force=False) == 0, "Connector did not finish normally")
        return release

    def close(self):
        if self.process is not None:
            self._retire("cleanup", force=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    raise SystemExit(child(parser.parse_args().root))
