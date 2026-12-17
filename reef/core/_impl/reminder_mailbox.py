"""Restricted owner-configured reminder delivery and clock-stop-only replies."""

from email.message import EmailMessage
from email.parser import BytesParser
from email import policy
from email.utils import getaddresses, parsedate_to_datetime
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
from weakref import WeakValueDictionary

from reef._foundation import canonical, digest, safe_directory


_ID = re.compile(r"[0-9a-f]{32}\Z")
_ADDRESS = re.compile(
    r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@"
    r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?\Z"
)
_CONFIG_BYTES = 16384
_SECRET_BYTES = 4096
_STATE_BYTES = 1048576
_CURSOR_RESERVE_BYTES = 192
_SCAN_RESERVE_BYTES = 128
_PAGE_SIZE = 256
_MAX_UID = 2**32 - 1
REMINDER_TIMEOUT_NS = 7 * 86400 * 10**9
_STATE_LOCKS = WeakValueDictionary()
_LOCK_GUARD = threading.Lock()
_HEADER_FIELDS = (
    "FROM SENDER RETURN-PATH DATE MESSAGE-ID IN-REPLY-TO REFERENCES SUBJECT "
    "AUTO-SUBMITTED PRECEDENCE AUTHENTICATION-RESULTS"
)
_BIRTH_KEYS = {"template_id", "request_id", "state", "ready_since_ns", "sent_at_ns"}
_TERMINATION_KEYS = {"template_id", "member_id", "stage_a_id", "state", "ready_since_ns", "sent_at_ns"}


class ReminderMailboxError(Exception):
    """A configuration or delivery failure whose text contains no mailbox data."""


class ReminderDeliveryUncertain(ReminderMailboxError):
    """The same delivery must not be attempted again automatically."""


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
    return {"version": 2, "correlations": [], "imap": None}


def _validate_state(value):
    if (type(value) is not dict or set(value) != {"version", "correlations", "imap"}
            or type(value["version"]) is not int or value["version"] not in (1, 2)):
        _error("Reminder mailbox state is invalid")
    if type(value["correlations"]) is not list or len(value["correlations"]) > 4096:
        _error("Reminder mailbox state is invalid")
    correlations = []
    optional = {"stage_a_id"}
    if value["version"] == 2:
        optional.update({"ready_since_ns", "pending", "reply_operation_id", "scan"})
    for item in value["correlations"]:
        if (type(item) is not dict or set(item) - optional != {
                "kind", "target_id", "message_id", "token", "issued_at_ns", "active", "consumed"}
                or item["kind"] not in ("birth", "termination")
                or ("ready_since_ns" in item and (type(item["ready_since_ns"]) is not int
                                                  or item["ready_since_ns"] < 0))
                or ("pending" in item and (item["pending"] is not True or "ready_since_ns" not in item
                                           or item["active"] or item["consumed"]))
                or ("reply_operation_id" in item and (not item.get("pending")
                    or type(item["reply_operation_id"]) is not str or not _ID.fullmatch(item["reply_operation_id"])))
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
    shapes = [keys, keys | {"scope"}]
    if value["version"] == 2:
        shapes.append(keys | {"scope", "through_uid", "observed_at_ns"})
    if cursor is not None and (type(cursor) is not dict or set(cursor) not in shapes
            or "scope" in cursor and (type(cursor["scope"]) is not str
                                      or re.fullmatch(r"[0-9a-f]{64}", cursor["scope"]) is None)
            or type(cursor["uidvalidity"]) is not int or not 1 <= cursor["uidvalidity"] <= _MAX_UID
            or type(cursor["last_seen_uid"]) is not int or not 0 <= cursor["last_seen_uid"] <= _MAX_UID
            or "through_uid" in cursor and (
                type(cursor["through_uid"]) is not int or not cursor["last_seen_uid"] <= cursor["through_uid"] <= _MAX_UID
                or type(cursor["observed_at_ns"]) is not int or cursor["observed_at_ns"] < 0)):
        _error("Reminder mailbox state is invalid")
    for item in correlations:
        if "scan" not in item:
            continue
        scan = item["scan"]
        if (not cursor or "through_uid" not in cursor or type(scan) is not dict
                or set(scan) != {"deadline_ns", "through_uid", "on_time_uid", "complete"}
                or type(scan["deadline_ns"]) is not int or scan["deadline_ns"] < item["issued_at_ns"]
                or type(scan["through_uid"]) is not int or type(scan["on_time_uid"]) is not int
                or not 0 <= scan["on_time_uid"] <= scan["through_uid"] <= cursor["through_uid"]
                or scan["complete"] is not (cursor["last_seen_uid"] >= scan["through_uid"])):
            _error("Reminder mailbox scan is invalid")
    return {"version": 2, "correlations": correlations,
            "imap": None if cursor is None else dict(cursor)}


def _state_bytes(state):
    data = (canonical(_validate_state(state)) + "\n").encode("ascii")
    if len(data) > _STATE_BYTES:
        _error("Reminder mailbox state exceeds its size limit")
    return data


def deliver_reminder(sender, payload):
    if isinstance(sender, ReminderMailbox):
        return sender.deliver_once(payload)
    return sender(payload)


def scans_replies(sender):
    return isinstance(sender, ReminderMailbox) and sender.has_imap


def awaiting_replies(sender, kind, target, sent_at, stage_a_id=None, *, cache=None, required=None):
    """Only a completed scan for this inbox and clock permits timeout."""
    if required == 0:
        return False
    if not scans_replies(sender):
        # Missing settings cannot prove an IMAP clock was SMTP-only. Legacy
        # clocks need a functioning sender to establish their delivery mode.
        return bool(required) or sender is None
    if cache is None:
        cache = {}
    if sender not in cache:
        # An atomic snapshot avoids taking the transport lock under Core locks.
        try:
            state = sender._read_state()
        except ReminderMailboxError:
            return True
        same_inbox = not sender._checkpoint_pending and (state["imap"] or {}).get("scope") == sender._scope()
        cache[sender] = {
            (item["kind"], item["target_id"], item.get("stage_a_id")):
                item["scan"]["deadline_ns"] if same_inbox and item.get("scan", {}).get("complete") else None
            for item in state["correlations"] if item["active"] and not item["consumed"]
        }
    key = (kind, target, stage_a_id)
    # With IMAP enabled, a missing correlation or lost checkpoint is no
    # evidence of silence. Only a completed scan for this clock can expire it.
    return cache[sender].get(key) != sent_at + REMINDER_TIMEOUT_NS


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
        # Configuration rotation can create another adapter for the same file.
        with _LOCK_GUARD:
            self._lock = _STATE_LOCKS.setdefault(self._state_path, threading.RLock())
        self._state = self._read_state()
        self._checkpoint_pending = False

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
        except (ValueError, RecursionError):
            _error("Reminder mailbox state is invalid")
        return _validate_state(value)

    def _write_state(self):
        data = _state_bytes(self._state)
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
        submitted = accepted = False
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
                # Track the submission outside the context. QUIT can raise
                # another exception and obscure the original DATA outcome.
                submitted = True
                try:
                    refused = client.send_message(message)
                except (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused,
                        smtplib.SMTPHeloError, smtplib.SMTPNotSupportedError):
                    submitted = False
                    raise
                except smtplib.SMTPDataError as error:
                    if 400 <= error.smtp_code < 600:
                        submitted = False
                    raise
                if type(refused) is not dict:
                    raise ValueError("Missing delivery acknowledgement")
                if refused:
                    submitted = False
                    raise ValueError("Reminder mailbox recipient was refused")
                accepted = True
        except Exception:
            # A failure during QUIT cannot undo an accepted DATA command.
            if submitted and not accepted:
                raise ReminderDeliveryUncertain("Reminder delivery outcome unavailable") from None
            if not accepted:
                _error("Reminder delivery failed")
        finally:
            password = ""

    def _scope(self):
        settings = self._config["imap"]
        return digest([settings[k] for k in ("host", "port", "username", "folder")])

    @staticmethod
    def _active_correlations(core, state):
        active = []
        retained = []
        for item in state["correlations"]:
            if item["consumed"] or not (item["active"] or item.get("pending")):
                continue
            if item["kind"] == "birth":
                reply = core.birth_request_status(item["target_id"])
                request = (reply.get("result") or {}).get("request") or {}
                if reply.get("status") != "known":
                    if reply.get("reason") == "birth_request_not_found":
                        # An unknown lookup is not evidence of a closed cycle.
                        retained.append(item)
                        continue
                    _error("Reminder clock lookup failed")
                if request.get("state") in ("committed", "withdrawn", "rejected"):
                    continue
                if request.get("state") != "queued":
                    retained.append(item)
                    continue
                reminder = request.get("reminder") or {}
                ready = request.get("ready_since_ns")
            else:
                if "stage_a_id" not in item:
                    # A legacy termination cannot be bound to a specific intent.
                    continue
                status = getattr(core, "_termination_reminder_status", core.decision_status)
                reply = status(item["target_id"])
                if reply.get("status") != "known":
                    _error("Reminder clock lookup failed")
                termination = (reply.get("result") or {}).get("termination") or {}
                if (termination.get("stage") in ("sealed", "withdrawn")
                        or termination.get("stage_a_id") not in (None, item["stage_a_id"])):
                    continue
                reminder = termination.get("reminder") or {}
                ready = reminder.get("ready_since_ns")
                if termination.get("stage") != "stage_a" or termination.get("stage_a_id") is None:
                    retained.append(item)
                    continue
            if ready is not None and ready != item.get("ready_since_ns", ready):
                continue
            if (not reminder.get("clock_active") and reminder.get("clock_stopped_at_ns") is not None
                    and reminder["clock_stopped_at_ns"] >= item["issued_at_ns"]):
                continue
            retained.append(item)
            if item["active"] and reminder.get("clock_active"):
                active.append((item, reminder.get("sent_at_ns")))
            elif ready is not None and ready == item.get("ready_since_ns") and not reminder.get("clock_active"):
                # The mailbox confirmation can survive an interrupted Core
                # transaction. Reconcile this gap exactly like a reservation.
                item.update(active=False, pending=True)
                if "reply_operation_id" not in item:
                    active.append((item, None))
        state["correlations"] = retained
        return active

    def _save_poll(self, previous, state):
        if state == previous and not self._checkpoint_pending:
            return previous
        with self._lock:
            # Never hold a mailbox lock across a call into Core. A simultaneous
            # delivery must not be overwritten by an older poll snapshot.
            if self._read_state() != previous:
                _error("Reminder mailbox changed during polling")
            self._state = state
            # A visible rename is not a durable checkpoint until directory
            # sync succeeds. Prevent the concurrent sweep from using it.
            self._checkpoint_pending = True
            self._write_state()
            self._checkpoint_pending = False
            return _validate_state(state)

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
        if (len(from_values) != 1 or len(addresses) != 1
                or addresses[0][1].lower() != self._config["recipient_address"].lower()):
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

    def _search(self, client, uid_range, *sequence_range):
        response = client.uid("SEARCH", "UID", uid_range, *sequence_range)
        if (not self._response_ok(response) or type(response[1]) is not list
                or len(response[1]) != 1 or type(response[1][0]) is not bytes):
            _error("Reminder reply search failed")
        uids = set()
        for raw in response[1][0].split():
            if not raw.isdigit() or not 1 <= int(raw) <= _MAX_UID:
                _error("Reminder reply search returned invalid identifiers")
            uids.add(int(raw))
        return sorted(uids)

    def _begin_page(self, client, state, active, clock):
        validity = client.response("UIDVALIDITY")
        if (type(validity) is not tuple or len(validity) != 2 or type(validity[1]) is not list
                or len(validity[1]) != 1 or not 1 <= int(validity[1][0]) <= _MAX_UID):
            _error("Reminder reply folder has no valid UID validity")
        uidvalidity = int(validity[1][0])
        scope = self._scope()
        cursor = state["imap"] or {}
        if cursor.get("scope") != scope or cursor.get("uidvalidity") != uidvalidity:
            cursor = {}
            for item in state["correlations"]:
                item.pop("scan", None)
        last = cursor.get("last_seen_uid", 0)
        # UID * selects just the highest extant UID. Retain the earlier high
        # water mark across expunges within the same UIDVALIDITY.
        started = clock()
        highest = max(self._search(client, "*"), default=0)
        highest = max(highest, cursor.get("through_uid", last))
        observed = clock()
        if any(sent_at is not None and started < sent_at + REMINDER_TIMEOUT_NS <= observed
               for _, sent_at in active):
            # SEARCH may have sampled the folder before the last timely
            # delivery. A fresh post-deadline observation is required.
            return None
        state["imap"] = {"scope": scope, "uidvalidity": uidvalidity, "last_seen_uid": last,
                         "through_uid": highest, "observed_at_ns": observed}
        bounds = []
        for item, sent_at in active:
            if sent_at is None or observed < sent_at + REMINDER_TIMEOUT_NS:
                bounds.append(highest)
                continue
            deadline = sent_at + REMINDER_TIMEOUT_NS
            scan = item.get("scan", {})
            if scan.get("deadline_ns") != deadline:
                # Mail seen on or before the deadline remains eligible even if
                # it takes several polls to read its headers. For a later first
                # observation we need the server's delivery time as evidence.
                on_time = highest if observed == deadline else last
                if observed > deadline and cursor.get("observed_at_ns", observed) <= deadline:
                    on_time = cursor["through_uid"]
                scan = item["scan"] = {"deadline_ns": deadline, "through_uid": highest,
                                       "on_time_uid": on_time, "complete": last >= highest}
            bounds.append(scan["through_uid"])
        return max(bounds)

    def _page(self, client, start, limit, exists):
        """Search bounded UID ranges, skipping large holes after expunges."""
        end = min(limit, start + _PAGE_SIZE - 1)
        uids = [uid for uid in self._search(client, f"{start}:{end}") if start <= uid <= end]
        if uids or end == limit:
            return uids, end

        # Locate the first unseen message by sequence number. Each probe can
        # return at most one UID. Only UIDs survive beyond this selection.
        left, right = 1, exists + 1
        while start > 1 and left < right:
            mid = (left + right) // 2
            before = self._search(client, f"1:{start - 1}", f"{mid}:{mid}")
            if before:
                left = mid + 1
            else:
                right = mid
        page = self._search(client, f"1:{limit}", f"{left}:{left + _PAGE_SIZE - 1}")
        uids = [uid for uid in page if start <= uid <= limit][:_PAGE_SIZE]
        if len(page) >= _PAGE_SIZE and not uids:
            _error("Reminder reply sequence changed during polling")
        return uids, uids[-1] if len(page) >= _PAGE_SIZE else limit

    @staticmethod
    def _on_time(fetched, uid, scan):
        if not scan:
            return True
        if uid > scan["through_uid"]:
            return False
        if uid <= scan["on_time_uid"]:
            return True
        # Date is sender-controlled. Only inspect IMAP metadata, never a
        # timestamp supplied in the message or its body.
        for part in fetched[1]:
            metadata = part[0] if type(part) is tuple else part
            if type(metadata) is bytes:
                match = re.search(rb'INTERNALDATE "([^"]+)"', metadata, re.I)
                if match:
                    received = parsedate_to_datetime(match[1].decode("ascii"))
                    if received.tzinfo is not None:
                        return int(received.timestamp()) * 10**9 <= scan["deadline_ns"]
        _error("Reminder reply delivery time unavailable")

    def _process_reply(self, core, active, fetched, validity, uid, counts):
        raw = self._header_bytes(fetched)
        try:
            message = BytesParser(policy=policy.default).parsebytes(raw, headersonly=True)
            if not self._accepted_sender(message):
                return
        except (ValueError, UnicodeError, IndexError):
            return
        for item, sent_at in active:
            if item["consumed"] or "reply_operation_id" in item or not self._matches(message, item):
                continue
            if not self._on_time(fetched, uid, item.get("scan")):
                continue
            kind, target = item["kind"], item["target_id"]
            operation_id = digest([kind, target, item["token"], validity, uid])[:32]
            if item.get("pending"):
                # The recipient may have seen a message even when confirmation
                # failed. Keep matching evidence without inventing a sent clock.
                item["reply_operation_id"] = operation_id
                counts["unconfirmed_reply_count"] += 1
                break
            actor = ({"kind": "human"} if self._owner_human_id is None
                     else {"kind": "human", "human_id": self._owner_human_id})
            if sent_at is not None and hasattr(core, "_stop_reminder_clock"):
                outcome = core._stop_reminder_clock(kind, target, operation_id, actor, sent_at,
                                                    item.get("stage_a_id"))
            elif kind == "birth":
                outcome = core.stop_birth_clock(target, operation_id=operation_id,
                                                actor=actor, channel="email_reply")
            else:
                outcome = core.stop_termination_clock(target, operation_id=operation_id,
                    stage_a_id=item["stage_a_id"], actor=actor, channel="email_reply")
            if type(outcome) is not dict or outcome.get("status") != "known":
                _error("Reminder reply clock stop failed")
            item.update(active=False, consumed=True)
            counts[kind + "_clock_stopped_count"] += 1
            break

    def poll_replies(self, core):
        counts = {"birth_clock_stopped_count": 0, "termination_clock_stopped_count": 0,
                  "candidate_count": 0, "no_reply_count": 0}
        client = None
        try:
            previous = self._read_state()
            state = _validate_state(previous)
            active = self._active_correlations(core, state)
            counts["unconfirmed_reply_count"] = sum("reply_operation_id" in item for item in state["correlations"])
            if not self.has_imap or not active:
                self._save_poll(previous, state)
                return {"state": "no_active_clocks" if self.has_imap else "imap_not_configured", **counts}
            client = self._imap()
            settings = self._config["imap"]
            if not self._response_ok(client.login(settings["username"], _secret(settings["password_file"]))):
                _error("Reminder reply authentication failed")
            selected = client.select(settings["folder"], readonly=True)
            if not self._response_ok(selected):
                _error("Reminder reply folder could not be selected")
            exists = int(selected[1][0])
            if not 0 <= exists <= _MAX_UID:
                _error("Reminder reply folder size is invalid")
            limit = self._begin_page(client, state, active, getattr(core, "_decision_clock", time.time_ns))
            if limit is None:
                return {"state": "incomplete", "scan_complete": False, **counts}
            # Freeze the coverage before the first FETCH, even if it fails.
            previous = self._save_poll(previous, state)
            cursor = state["imap"]
            start = cursor["last_seen_uid"] + 1
            if start <= limit:
                page, end = self._page(client, start, limit, exists)
                for uid in page:
                    fetched = client.uid("FETCH", str(uid),
                        "(INTERNALDATE BODY.PEEK[HEADER.FIELDS (" + _HEADER_FIELDS + ")])")
                    self._process_reply(core, active, fetched, cursor["uidvalidity"], uid, counts)
                    counts["candidate_count"] += 1
                cursor["last_seen_uid"] = end
            complete = True
            for item, _ in active:
                scan = item.get("scan")
                if scan:
                    done = cursor["last_seen_uid"] >= scan["through_uid"]
                    item["scan"] = dict(scan, complete=done)
                    if item["active"] and done:
                        counts["no_reply_count"] += 1
                else:
                    done = cursor["last_seen_uid"] >= cursor["through_uid"]
                if not item["consumed"] and "reply_operation_id" not in item and not done:
                    complete = False
            self._save_poll(previous, state)
            return {"state": "polled" if complete else "incomplete", "scan_complete": complete, **counts}
        except ReminderMailboxError:
            raise
        except Exception:
            _error("Reminder reply polling failed")
        finally:
            if client is not None:
                try:
                    client.logout()
                except Exception:
                    pass

    def __call__(self, payload):
        return self._deliver(payload, once=False)

    def deliver_once(self, payload):
        """Core retries an episode only until its first possible acceptance."""
        return self._deliver(payload, once=True)

    def _deliver(self, payload, *, once):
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
        with self._lock:
            self._state = self._read_state()
            records = [item for item in self._state["correlations"]
                       if item.get("pending") or (item["active"] and not item["consumed"])]
            for item in records:
                if ((item["kind"], item["target_id"]) == (kind, target)
                        and item.get("stage_a_id") == payload.get("stage_a_id")
                        and item.get("ready_since_ns") == payload["ready_since_ns"]
                        and (item.get("pending") or once)):
                    raise ReminderDeliveryUncertain("Reminder delivery requires reconciliation")
            correlation = {
                "kind": kind, "target_id": target, "message_id": message_id,
                "token": token, "issued_at_ns": payload["sent_at_ns"],
                "ready_since_ns": payload["ready_since_ns"],
                "active": True, "consumed": False,
            }
            if kind == "termination":
                correlation["stage_a_id"] = payload["stage_a_id"]
            accepted = [item for item in records if (item["kind"], item["target_id"]) != (kind, target)]
            accepted.append(correlation)
            final = _state_bytes(dict(self._state, correlations=accepted))
            if self.has_imap:
                # Leave room for a full-width cursor and a cutoff or reply
                # receipt per record even if every clock expires together.
                reserve = _CURSOR_RESERVE_BYTES + sum(
                    _SCAN_RESERVE_BYTES for item in accepted if "scan" not in item)
                if len(final) + reserve > _STATE_BYTES:
                    _error("Reminder mailbox has insufficient scan capacity")
            # Preserve the old correlation until acceptance. An interrupted
            # delivery can collect reply evidence but cannot start a clock.
            self._state["correlations"] = records + [dict(correlation, active=False, pending=True)]
            self._write_state()
            try:
                self._smtp(_secret(password_path), message)
            except ReminderDeliveryUncertain:
                raise
            except ReminderMailboxError:
                self._state["correlations"] = records
                self._write_state()
                raise
            self._state["correlations"] = accepted
            try:
                self._write_state()
            except (OSError, ReminderMailboxError):
                # A directory sync can fail after replace already succeeded.
                # Restore the reservation if it is still possible to write.
                self._state["correlations"] = records + [dict(correlation, active=False, pending=True)]
                try:
                    self._write_state()
                except (OSError, ReminderMailboxError):
                    pass
                raise ReminderDeliveryUncertain("Reminder delivery confirmation unavailable") from None
        return {"state": "sent", "kind": kind, "target_id": target}
