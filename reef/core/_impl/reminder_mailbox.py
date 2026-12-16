"""Restricted owner-configured reminder delivery and clock-stop-only replies."""

from email.message import EmailMessage
from email.parser import BytesParser
from email import policy
from email.utils import getaddresses
import imaplib
from ipaddress import ip_address
import json
import os
from pathlib import Path
import re
import secrets
import smtplib
import socket
import ssl
import stat
import threading
import time

from reef._foundation import canonical, digest, safe_directory


_ID = re.compile(r"[0-9a-f]{32}\Z")
_ADDRESS = re.compile(
    r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@"
    r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?\Z"
)
_CONFIG_BYTES = 16384
_SECRET_BYTES = 4096
_STATE_BYTES = 1048576
_HEADER_FIELDS = (
    "FROM SENDER RETURN-PATH DATE MESSAGE-ID IN-REPLY-TO REFERENCES SUBJECT "
    "AUTO-SUBMITTED PRECEDENCE AUTHENTICATION-RESULTS"
)
_BIRTH_KEYS = {"template_id", "request_id", "state", "ready_since_ns", "sent_at_ns"}
_TERMINATION_KEYS = {"template_id", "member_id", "stage_a_id", "state", "ready_since_ns", "sent_at_ns"}


class ReminderMailboxError(Exception):
    """A configuration or delivery failure whose text contains no mailbox data."""


def _error(message="Reminder mailbox operation failed"):
    raise ReminderMailboxError(message)


def _is_forbidden_ip(addr):
    mapped = getattr(addr, "ipv4_mapped", None)
    if mapped is not None:
        addr = mapped
    return (not addr.is_global or addr.is_private or addr.is_loopback or addr.is_link_local
            or addr.is_multicast or addr.is_reserved or addr.is_unspecified)


def _validate_public_host(host, *, resolve=False, port=443):
    lowered = host.lower().rstrip(".")
    if lowered in {"localhost"} or lowered.endswith(".localhost") or lowered.endswith(".local"):
        _error("Reminder mailbox host cannot target local or private networks")
    try:
        parsed = ip_address(host)
    except ValueError:
        parsed = None
    if parsed is not None:
        if _is_forbidden_ip(parsed):
            _error("Reminder mailbox host cannot target local or private networks")
        return
    if resolve:
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError:
            _error("Reminder mailbox host resolution failed")
        if not infos:
            _error("Reminder mailbox host resolution failed")
        for info in infos:
            raw_ip = info[4][0].split("%", 1)[0]
            try:
                addr = ip_address(raw_ip)
            except ValueError:
                _error("Reminder mailbox host resolution failed")
            if _is_forbidden_ip(addr):
                _error("Reminder mailbox host cannot target local or private networks")


def _private_file(path, maximum):
    path = Path(path).absolute()
    try:
        info = path.lstat()
    except (OSError, ValueError):
        _error("Reminder mailbox private file is unavailable")
    if (path.is_symlink() or path.resolve() != path or not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1 or info.st_size > maximum):
        _error("Reminder mailbox private file has invalid storage properties")
    if os.name == "posix" and (info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) not in {0o600, 0o400}):
        _error("Reminder mailbox private file must be owner-only")
    return path


def _read_private(path, maximum):
    path = _private_file(path, maximum)
    try:
        with path.open("rb") as stream:
            data = stream.read(maximum + 1)
    except (OSError, ValueError):
        _error("Reminder mailbox private file could not be read")
    if len(data) > maximum:
        _error("Reminder mailbox private file exceeds its size limit")
    return data


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            _error("Reminder mailbox configuration contains duplicate keys")
        result[key] = value
    return result


def _address(value):
    if (type(value) is not str or value != value.strip() or len(value) > 254
            or "\r" in value or "\n" in value or _ADDRESS.fullmatch(value) is None):
        _error("Reminder mailbox requires one normalized address")
    parsed = getaddresses([value])
    if len(parsed) != 1 or parsed[0][0] or parsed[0][1] != value:
        _error("Reminder mailbox requires one normalized address")
    local, domain = value.rsplit("@", 1)
    labels = domain.split(".")
    if (len(local) > 64 or local.startswith(".") or local.endswith(".") or ".." in local
            or any(not 1 <= len(label) <= 63 or label.startswith("-") or label.endswith("-")
                   or re.fullmatch(r"[A-Za-z0-9-]+", label) is None for label in labels)):
        _error("Reminder mailbox requires one normalized address")
    return local + "@" + domain.lower()


def _text(value, maximum=1024):
    return (type(value) is str and 0 < len(value) <= maximum and value == value.strip()
            and value.isprintable() and not any(char.isspace() for char in value))


def _timeout(value):
    if type(value) is not int or not 1 <= value <= 30:
        _error("Reminder mailbox timeout must be between 1 and 30 seconds")
    return value


def _server(value, *, imap=False):
    required = {"host", "port", "security", "username", "password_file"}
    optional = {"timeout_seconds"} | ({"folder", "require_auth_pass"} if imap else set())
    if type(value) is not dict or not required <= set(value) or set(value) - required - optional:
        _error("Reminder mailbox server configuration is invalid")
    if not _text(value["host"], 255) or type(value["port"]) is not int or not 1 <= value["port"] <= 65535:
        _error("Reminder mailbox server endpoint is invalid")
    if value["security"] not in {"ssl", "starttls"} or not _text(value["username"], 512):
        _error("Reminder mailbox requires verified TLS and valid authentication settings")
    timeout = _timeout(value.get("timeout_seconds", 10))
    result = {key: value[key] for key in required}
    result["timeout_seconds"] = timeout
    if imap:
        folder = value.get("folder", "INBOX")
        if (type(folder) is not str or not 1 <= len(folder) <= 255 or not folder.isprintable()
                or "\r" in folder or "\n" in folder):
            _error("Reminder mailbox folder is invalid")
        require_auth = value.get("require_auth_pass", False)
        if type(require_auth) is not bool:
            _error("Reminder mailbox authentication requirement is invalid")
        result.update(folder=folder, require_auth_pass=require_auth)
    return result


def _secret(path):
    try:
        text = _read_private(path, _SECRET_BYTES).decode("utf-8")
    except (UnicodeDecodeError, ReminderMailboxError):
        _error("Reminder mailbox password file is invalid")
    lines = text.splitlines()
    if len(lines) != 1 or not lines[0].strip() or lines[0] != lines[0].strip():
        _error("Reminder mailbox password file must contain one trimmed secret line")
    return lines[0]


def _validate_config(value):
    if type(value) is not dict or set(value) - {"version", "sender_address", "recipient_address", "smtp", "imap"}:
        _error("Reminder mailbox configuration has unknown keys")
    if (value.get("version") != 1 or type(value.get("version")) is not int
            or not {"sender_address", "recipient_address", "smtp"} <= set(value)):
        _error("Reminder mailbox configuration schema is invalid")
    result = {
        "version": 1,
        "sender_address": _address(value["sender_address"]),
        "recipient_address": _address(value["recipient_address"]),
        "smtp": _server(value["smtp"]),
    }
    if "imap" in value:
        result["imap"] = _server(value["imap"], imap=True)
    return result


def _new_state():
    return {"version": 1, "correlations": [], "imap": None}


def _validate_state(value):
    if type(value) is not dict or set(value) != {"version", "correlations", "imap"} or value["version"] != 1:
        _error("Reminder mailbox state is invalid")
    if type(value["correlations"]) is not list or len(value["correlations"]) > 4096:
        _error("Reminder mailbox state is invalid")
    correlations = []
    for item in value["correlations"]:
        if (type(item) is not dict or set(item) - {"stage_a_id"} != {
                "kind", "target_id", "message_id", "token", "issued_at_ns", "active", "consumed"}
                or item["kind"] not in {"birth", "termination"}
                or ("stage_a_id" in item and (item["kind"] != "termination"
                    or type(item["stage_a_id"]) is not str or _ID.fullmatch(item["stage_a_id"]) is None))
                or type(item["target_id"]) is not str or _ID.fullmatch(item["target_id"]) is None
                or type(item["message_id"]) is not str or not 1 <= len(item["message_id"]) <= 256
                or "\r" in item["message_id"] or "\n" in item["message_id"]
                or type(item["token"]) is not str or re.fullmatch(r"[0-9a-f]{24}", item["token"]) is None
                or type(item["issued_at_ns"]) is not int or item["issued_at_ns"] < 0
                or type(item["active"]) is not bool or type(item["consumed"]) is not bool):
            _error("Reminder mailbox state is invalid")
        correlations.append(dict(item))
    cursor = value["imap"]
    keys = {"uidvalidity", "last_seen_uid"}
    if cursor is not None and (type(cursor) is not dict or set(cursor) not in (keys, keys | {"scope"})
            or "scope" in cursor and (type(cursor["scope"]) is not str
                                      or re.fullmatch(r"[0-9a-f]{64}", cursor["scope"]) is None)
            or type(cursor["uidvalidity"]) is not int or cursor["uidvalidity"] < 1
            or type(cursor["last_seen_uid"]) is not int or cursor["last_seen_uid"] < 0):
        _error("Reminder mailbox state is invalid")
    return {"version": 1, "correlations": correlations,
            "imap": None if cursor is None else dict(cursor)}


class ReminderMailbox:
    """Send allowlisted reminders and accept only correlated human clock stops."""

    def __init__(self, config, *, state_root, state_dir=None, owner_human_id=None,
                 allow_private_hosts=True, smtp_factory=None, imap_factory=None):
        self._config = _validate_config(config)
        self._allow_private_hosts = allow_private_hosts is True
        if not self._allow_private_hosts:
            _validate_public_host(self._config["smtp"]["host"], resolve=False)
            if "imap" in self._config:
                _validate_public_host(self._config["imap"]["host"], resolve=False)
        if owner_human_id is not None and (type(owner_human_id) is not str or _ID.fullmatch(owner_human_id) is None):
            _error("Reminder mailbox owner identifier is invalid")
        self._owner_human_id = owner_human_id
        if state_dir is not None:
            target_dir = Path(state_dir).absolute()
            safe_directory(target_dir.parent)
            target_dir.mkdir(mode=0o700, exist_ok=True)
            self._root = safe_directory(target_dir)
        else:
            self._root = safe_directory(state_root) / "decisions"
            self._root.mkdir(mode=0o700, exist_ok=True)
            self._root = safe_directory(self._root)
        self._state_path = self._root / "reminder_mailbox_state.json"
        self._smtp_factory = smtp_factory
        self._imap_factory = imap_factory
        self._lock = threading.RLock()
        self._state = self._read_state()

    @property
    def has_imap(self):
        return "imap" in self._config

    def __repr__(self):
        return "ReminderMailbox(configured=True)"

    @classmethod
    def from_config_file(cls, config_path, *, state_root, smtp_factory=None, imap_factory=None):
        try:
            raw = _read_private(config_path, _CONFIG_BYTES).decode("utf-8")
            value = json.loads(raw, object_pairs_hook=_unique,
                parse_constant=lambda _value: _error("Reminder mailbox configuration number is invalid"))
        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
            _error("Reminder mailbox configuration is not valid JSON")
        config = _validate_config(value)
        base = Path(config_path).absolute().parent
        for name in ("smtp", "imap"):
            if name not in config:
                continue
            password_path = Path(config[name]["password_file"])
            if not password_path.is_absolute():
                password_path = base / password_path
            _secret(password_path)
            config[name]["password_file"] = str(password_path.absolute())
        return cls(config, state_root=state_root, smtp_factory=smtp_factory,
                   imap_factory=imap_factory)

    def _read_state(self):
        if not os.path.lexists(self._state_path):
            return _new_state()
        try:
            value = json.loads(_read_private(self._state_path, _STATE_BYTES).decode("ascii"),
                object_pairs_hook=_unique)
        except (UnicodeDecodeError, json.JSONDecodeError):
            _error("Reminder mailbox state is invalid")
        return _validate_state(value)

    def _write_state(self):
        data = (canonical(self._state) + "\n").encode("ascii")
        temporary = self._root / (".reminder-mailbox-" + secrets.token_hex(12))
        try:
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self._state_path)
            if os.name == "posix":
                descriptor = os.open(self._root, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
                try:
                    os.fsync(descriptor)
                finally:
                    os.close(descriptor)
        except OSError:
            _error("Reminder mailbox state could not be saved")
        finally:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass

    def _payload(self, payload):
        if type(payload) is not dict:
            _error("Reminder payload is invalid")
        template = payload.get("template_id")
        if template == "reef-birth-reminder-v1":
            kind, target_key, expected_state, keys = "birth", "request_id", "queued", _BIRTH_KEYS
        elif template == "reef-termination-reminder-v1":
            kind, target_key, expected_state, keys = "termination", "member_id", "stage_a", _TERMINATION_KEYS
        else:
            _error("Reminder payload template is invalid")
        target = payload.get(target_key)
        if (set(payload) != keys or payload.get("state") != expected_state
                or type(target) is not str or _ID.fullmatch(target) is None
                or (kind == "termination" and (type(payload["stage_a_id"]) is not str
                    or _ID.fullmatch(payload["stage_a_id"]) is None))
                or type(payload.get("ready_since_ns")) is not int or payload["ready_since_ns"] < 0
                or type(payload.get("sent_at_ns")) is not int or payload["sent_at_ns"] < 0):
            _error("Reminder payload fields are invalid")
        return kind, target

    def _smtp(self, password, message):
        settings = self._config["smtp"]
        if not self._allow_private_hosts:
            _validate_public_host(settings["host"], resolve=self._smtp_factory is None, port=settings["port"])
        context = ssl.create_default_context()
        try:
            if settings["security"] == "ssl":
                factory = self._smtp_factory or smtplib.SMTP_SSL
                client = factory(settings["host"], settings["port"],
                                 timeout=settings["timeout_seconds"], context=context)
            else:
                factory = self._smtp_factory or smtplib.SMTP
                client = factory(settings["host"], settings["port"], timeout=settings["timeout_seconds"])
            with client:
                if settings["security"] == "starttls":
                    client.starttls(context=context)
                client.login(settings["username"], password)
                refused = client.send_message(message)
                if refused:
                    _error("Reminder mailbox recipient was refused")
        except ReminderMailboxError:
            raise
        except Exception:
            _error("Reminder delivery failed")
        finally:
            password = ""

    def _active_correlations(self, core):
        active = []
        for item in self._state["correlations"]:
            if not item["active"] or item["consumed"]:
                continue
            try:
                if item["kind"] == "birth":
                    reply = core.birth_request_status(item["target_id"])
                    request = (reply.get("result") or {}).get("request") or {}
                    current = (reply.get("status") == "known" and request.get("state") == "queued"
                               and bool((request.get("reminder") or {}).get("clock_active")))
                else:
                    # Pre-upgrade correlations have no intent binding and cannot stop a clock.
                    if "stage_a_id" not in item:
                        continue
                    reply = core.decision_status(item["target_id"])
                    termination = (reply.get("result") or {}).get("termination") or {}
                    current = (reply.get("status") == "known" and termination.get("stage") == "stage_a"
                               and termination.get("stage_a_id") == item["stage_a_id"]
                               and bool((termination.get("reminder") or {}).get("clock_active")))
            except Exception:
                current = False
            if current:
                active.append(item)
        return active

    def _imap(self):
        settings = self._config["imap"]
        if not self._allow_private_hosts:
            _validate_public_host(settings["host"], resolve=self._imap_factory is None, port=settings["port"])
        context = ssl.create_default_context()
        client = None
        try:
            if settings["security"] == "ssl":
                factory = self._imap_factory or imaplib.IMAP4_SSL
                client = factory(settings["host"], settings["port"],
                                 timeout=settings["timeout_seconds"], ssl_context=context)
            else:
                factory = self._imap_factory or imaplib.IMAP4
                client = factory(settings["host"], settings["port"], timeout=settings["timeout_seconds"])
                client.starttls(ssl_context=context)
            return client
        except ReminderMailboxError:
            if client is not None:
                try:
                    client.logout()
                except Exception:
                    pass
            raise
        except Exception:
            if client is not None:
                try:
                    client.logout()
                except Exception:
                    pass
            _error("Reminder reply polling is unavailable")

    @staticmethod
    def _response_ok(response):
        return type(response) is tuple and len(response) == 2 and response[0] == "OK"

    @staticmethod
    def _header_bytes(response):
        chunks = []
        if type(response) is not tuple or len(response) != 2 or response[0] != "OK":
            _error("Reminder reply polling returned an invalid response")
        data = response[1]
        if type(data) is not list:
            _error("Reminder reply polling returned an invalid response")
        for item in data:
            if type(item) is tuple:
                chunks.extend(part for part in item[1:] if type(part) is bytes)
        if not chunks:
            _error("Reminder reply polling returned no headers")
        return b"\r\n".join(chunks)

    def _accepted_sender(self, message):
        from_values = message.get_all("From", [])
        addresses = getaddresses(from_values)
        if len(addresses) != 1 or addresses[0][1].lower() != self._config["recipient_address"].lower():
            return False
        automated = message.get("Auto-Submitted")
        if automated is not None and str(automated).strip().lower() != "no":
            return False
        if str(message.get("Return-Path", "")).strip() == "<>":
            return False
        if str(message.get("Precedence", "")).strip().lower() in {"bulk", "auto_reply", "junk", "list"}:
            return False
        if self._config["imap"]["require_auth_pass"]:
            results = " ".join(str(value) for value in message.get_all("Authentication-Results", [])).lower()
            if re.search(r"(?:spf|dkim|dmarc)\s*=\s*pass(?:\s|;|$)", results) is None:
                return False
        return True

    @staticmethod
    def _matches(message, correlation):
        references = " ".join(str(value) for value in (
            message.get_all("In-Reply-To", []) + message.get_all("References", [])))
        if re.fullmatch(r"(?:\s*<[^<>\s]+>)+\s*", references):
            identifiers = re.findall(r"<[^<>\s]+>", references)
            if correlation["message_id"] in identifiers:
                return True
        tag = ("[REEF-REMINDER:" + correlation["kind"] + ":" + correlation["target_id"]
               + ":" + correlation["token"] + "]")
        return tag in str(message.get("Subject", ""))

    def poll_replies(self, core):
        empty = {"birth_clock_stopped_count": 0, "termination_clock_stopped_count": 0,
                 "candidate_count": 0}
        if "imap" not in self._config:
            return {"state": "imap_not_configured", **empty}
        actor = ({"kind": "human"} if self._owner_human_id is None
                 else {"kind": "human", "human_id": self._owner_human_id})
        with self._lock:
            self._state = self._read_state()
            active = self._active_correlations(core)
            if not active:
                return {"state": "no_active_clocks", **empty}
            client = self._imap()
            try:
                settings = self._config["imap"]
                password = _secret(settings["password_file"])
                try:
                    response = client.login(settings["username"], password)
                finally:
                    password = ""
                if not self._response_ok(response):
                    _error("Reminder reply authentication failed")
                if not self._response_ok(client.select(settings["folder"], readonly=True)):
                    _error("Reminder reply folder could not be selected")
                validity_response = client.response("UIDVALIDITY")
                if (type(validity_response) is not tuple or len(validity_response) != 2
                        or type(validity_response[1]) is not list or not validity_response[1]):
                    _error("Reminder reply folder has no valid UID validity")
                try:
                    uidvalidity = int(validity_response[1][0])
                except (TypeError, ValueError):
                    _error("Reminder reply folder has no valid UID validity")
                if uidvalidity < 1:
                    _error("Reminder reply folder has no valid UID validity")
                previous = self._state["imap"]
                # UIDs belong to one mailbox. Re-scan legacy cursors and moved
                # inboxes while retaining the durable consumed correlations.
                scope = digest([settings[k] for k in ("host", "port", "username", "folder")])
                same_inbox = previous and previous.get("scope") == scope and previous["uidvalidity"] == uidvalidity
                last_seen = previous["last_seen_uid"] if same_inbox else 0
                search = client.uid("SEARCH", "ALL")
                if not self._response_ok(search) or type(search[1]) is not list or not search[1]:
                    _error("Reminder reply search failed")
                try:
                    raw_uids = search[1][0] if search[1][0] is not None else b""
                    uids = sorted({int(value) for value in raw_uids.split()})
                except (TypeError, ValueError):
                    _error("Reminder reply search returned invalid identifiers")
                pending = [uid for uid in uids if uid > last_seen][:256]
                counts = {"birth_clock_stopped_count": 0, "termination_clock_stopped_count": 0}
                for uid in pending:
                    fetched = client.uid("FETCH", str(uid), "(BODY.PEEK[HEADER.FIELDS (" + _HEADER_FIELDS + ")])")
                    raw = self._header_bytes(fetched)
                    try:
                        message = BytesParser(policy=policy.default).parsebytes(raw, headersonly=True)
                    except Exception:
                        message = None
                    if message is not None and self._accepted_sender(message):
                        for correlation in active:
                            if not correlation["active"] or not self._matches(message, correlation):
                                continue
                            kind, target, token = (correlation["kind"], correlation["target_id"],
                                                   correlation["token"])
                            operation_id = digest([kind, target, token, uidvalidity, uid])[:32]
                            try:
                                if kind == "birth":
                                    outcome = core.stop_birth_clock(
                                        target, operation_id=operation_id,
                                        actor=actor, channel="email_reply")
                                else:
                                    outcome = core.stop_termination_clock(
                                        target, operation_id=operation_id,
                                        stage_a_id=correlation["stage_a_id"],
                                        actor=actor, channel="email_reply")
                            except Exception:
                                _error("Reminder reply clock stop failed")
                            if type(outcome) is dict and outcome.get("status") == "known":
                                correlation["active"] = False
                                correlation["consumed"] = True
                                counts[kind + "_clock_stopped_count"] += 1
                            break
                    last_seen = max(last_seen, uid)
                self._state["imap"] = {"uidvalidity": uidvalidity, "last_seen_uid": last_seen, "scope": scope}
                self._write_state()
                return {"state": "polled", "candidate_count": len(pending), **counts}
            except ReminderMailboxError:
                raise
            except Exception:
                _error("Reminder reply polling failed")
            finally:
                try:
                    client.logout()
                except Exception:
                    pass

    def __call__(self, payload):
        kind, target = self._payload(payload)
        token = secrets.token_hex(12)
        message_id = "<reef-reminder-" + token + "@reef.local>"
        tag = "[REEF-REMINDER:" + kind + ":" + target + ":" + token + "]"
        timestamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(payload["sent_at_ns"] // 1_000_000_000))
        message = EmailMessage()
        message["From"] = self._config["sender_address"]
        message["To"] = self._config["recipient_address"]
        message["Message-ID"] = message_id
        message["Subject"] = "REEF " + kind + " reminder " + tag
        message.set_content(
            "REEF reminder type: " + kind + "\n"
            "REEF identifier: " + target + "\n"
            "State: " + payload["state"] + "\n"
            "Reminder issued at (UTC): " + timestamp + "\n\n"
            "Replying to this email only stops the 7-day timeout clock.\n"
            "It does not commit birth or Stage B termination; those require formal confirmation inside REEF.\n"
        )
        password_path = Path(self._config["smtp"]["password_file"])
        self._smtp(_secret(password_path), message)
        with self._lock:
            self._state = self._read_state()
            self._state["correlations"] = [item for item in self._state["correlations"]
                if (item["kind"], item["target_id"]) != (kind, target)]
            correlation = {
                "kind": kind, "target_id": target, "message_id": message_id,
                "token": token, "issued_at_ns": payload["sent_at_ns"],
                "active": True, "consumed": False,
            }
            if kind == "termination":
                correlation["stage_a_id"] = payload["stage_a_id"]
            self._state["correlations"].append(correlation)
            self._write_state()
        return {"state": "sent", "kind": kind, "target_id": target}
