"""Kimi Agent Protocol 1.0 over an ephemeral local Kimi Code process."""

from http.client import HTTPConnection, HTTPException
import json
import os
import re
import stat
import time
import tomllib
from uuid import uuid4

from reef._foundation import safe_directory
from reef.brains import AuthRequired
from reef.brains.contracts import ModelRequestBlocked
from reef._client_process import ClientProcess, exit_code
from .device_login import challenge
from .routes import KIMI_CODE


_MANAGED = "managed:kimi-code"
_ALIASES = ("kimi-for-coding", "kimi-for-coding-highspeed")


def _validate_file(path, limit):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_size > limit or info.st_nlink != 1
            or info.st_uid != os.geteuid() or info.st_mode & 0o077):
        raise ValueError("Invalid Kimi Code configuration")


def _initialize(path, data, *, fixed=False):
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        _validate_file(path, len(data) if fixed else 1048576)
        if fixed and path.read_bytes() != data:
            raise ValueError("Kimi Code agent configuration changed")
    else:
        with os.fdopen(fd, "wb") as output:
            output.write(data)


def accepts_kimi_model(name):
    return (type(name) is str and len(name) <= 100 and (name in _ALIASES or
            bool(re.fullmatch(r"(?:kimi-)?k2(?:\.[0-9]+)?(?:-code|-thinking|-highspeed)?", name))))


def _eligible(row, configured):
    alias = row["model"]
    name = alias.removeprefix("kimi-code/")
    if (row.get("provider") != _MANAGED or not alias.startswith("kimi-code/") or not accepts_kimi_model(name)
            or configured.get("provider") != _MANAGED or configured.get("model") != name):
        return False
    # KAP lists the alias. Check its CLI mapping and family too, since the
    # default model and even a previously usable alias can move to K3.
    for label in (row.get("display_name"), configured.get("display_name")):
        if name in _ALIASES:
            if not re.fullmatch(r"(?:kimi[ -]*)?k2(?:\.[0-9]+)?(?:[ -](?:code|thinking|highspeed))*",
                                label or "", re.I | re.ASCII):
                return False
        elif re.search(r"k[ ._-]*3", label or "", re.I):
            return False
    return True


class KimiClient(ClientProcess):
    folder = ".kimi-code"

    @staticmethod
    def serialize(data):
        prompt = uuid4().hex
        payload = {"prompt_id": prompt, "content": [{"type": "text", "text": data.decode("utf8")}]}
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf8")
        return (prompt, body), len(body)

    def clear_history(self):
        super().clear_history()
        # KAP :delete leaves searchable text in the local SQLite index.
        database = self.storage / "database"
        if database.exists():
            for path in safe_directory(database).glob("session-index-*.sqlite*"):
                path.unlink()
        (self.storage / "session_index.jsonl").unlink(missing_ok=True)

    def environment(self):
        return {"KIMI_CODE_HOME": str(self.storage), "KIMI_CODE_NO_AUTO_UPDATE": "1",
                "KIMI_CODE_MODEL_CATALOG_REFRESH_ON_START": "0", "KIMI_CODE_MODEL_CATALOG_REFRESH_INTERVAL_MS": "0",
                "KIMI_LOOP_MAX_STEPS_PER_TURN": "1", "KIMI_LOOP_MAX_ATTEMPTS_PER_STEP": "1"}

    def _start(self):
        _initialize(self.storage / "config.toml", b"telemetry = false\n")
        agents = self.storage / "agents"
        agents.mkdir(mode=0o700, exist_ok=True)
        definition = (b"---\nname: reef\ndescription: REEF member step\ntools: []\nsubagents: []\n---\n"
                      b"Use the REEF request format. Propose tools only through the JSON reply.\n")
        _initialize(safe_directory(agents) / "reef.md", definition, fixed=True)
        self.launch("web", "--port", "0", "--json")
        boot = json.loads(self.line(16384))
        match = re.fullmatch(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})", boot["origin"])
        if (not match or not 1024 <= int(match[1]) <= 65535 or boot["kimi_agent_protocol_version"] != "1.0.0"
                or not re.fullmatch(r"[A-Za-z0-9_-]{16,256}", boot["token"])):
            raise ValueError("Unexpected Kimi Code endpoint")
        self._port, self._token = int(match[1]), boot["token"]

    def _call(self, path, body=None, *, limit=1048576):
        if self.process is None:
            self._start()
        if exit_code(self.process) is not None:
            raise ConnectionError("Kimi Code exited")
        # The local KAP capability is process-scoped. No proxies, redirects,
        # cookies, arbitrary hosts, or bearer tokens from another CLI instance.
        conn = HTTPConnection("127.0.0.1", self._port, timeout=min(15, self.remaining()))
        try:
            headers = {"Authorization": "Bearer " + self._token}
            if body is not None:
                headers["Content-Type"] = "application/json"
                if type(body) is not bytes:
                    body = json.dumps(body, ensure_ascii=False).encode("utf8")
            conn.request("GET" if body is None else "POST", "/api/v1/" + path, body, headers)
            with conn.getresponse() as response:
                raw = response.read(limit + 1)
                if response.status != 200 or len(raw) > limit:
                    raise ValueError("Kimi Code request failed")
            envelope = json.loads(raw)
            if envelope.get("code") != 0 or type(envelope.get("data")) is not dict:
                raise ValueError("Unexpected Kimi Code response")
            return envelope["data"]
        except HTTPException:
            raise ConnectionError("Kimi Code transport unavailable") from None
        finally:
            conn.close()

    def start_login(self):
        flow = self._call("oauth/login", {})
        if flow["provider"] != _MANAGED or flow["status"] != "pending" or not flow["flow_id"]:
            raise ValueError("Missing Kimi Code login challenge")
        self.flow_id = flow["flow_id"]
        return challenge(KIMI_CODE, flow.get("verification_uri") or flow["verification_uri_complete"], flow["user_code"])

    def finish_login(self):
        while True:
            # Kimi owns provider polling. We only observe its local flow.
            time.sleep(min(.2, self.remaining()))
            flow = self._call("oauth/login")
            if flow["flow_id"] != self.flow_id or flow["provider"] != _MANAGED:
                raise ValueError("Different Kimi Code login")
            if flow["status"] == "authenticated":
                return
            if flow["status"] == "expired":
                raise AuthRequired("login_callback_timeout")
            if flow["status"] != "pending":
                raise AuthRequired("oauth_access_denied")

    def subject(self):
        result = self._call("oauth/userinfo")
        if result.get("kind") != "ok":
            if result.get("status") in (401, 403):
                raise AuthRequired("coding_cli_login_required")
            raise OSError("Kimi Code profile unavailable")
        user = result["userInfo"]
        region = user.get("region") or self._call("oauth/region")["region"]
        spaces = self._call("oauth/workspaces")
        if spaces.get("kind") != "ok":
            raise AuthRequired("coding_cli_login_required")
        current = [space for space in spaces["workspaces"] if space["current"] is True]
        if len(current) != 1 or current[0]["disabled"] is not False:
            raise AuthRequired("coding_cli_login_required")
        # One user can have several independent sources of allowance.
        space = current[0]
        if space["kind"] == "personal" and space["key"] == "personal":
            return user["userId"], region, "personal"
        if space["kind"] == "business" and space["key"] == "business:" + space["business_id"]:
            return user["userId"], region, "business", space["business_id"]
        raise AuthRequired("coding_cli_login_required")

    def logout(self):
        result = self._call("oauth/logout", {})
        if result.get("logged_out") is not True or result.get("provider") != _MANAGED:
            raise ValueError("Kimi Code logout unconfirmed")

    def close(self):
        self._token = None
        super().close()

    def models(self):
        providers = self._call("providers")["items"]
        managed, = (row for row in providers if row.get("id") == _MANAGED)
        if (managed.get("type") != "kimi" or managed.get("status") != "connected"
                or managed.get("has_api_key") is not False or managed.get("api_key_env")
                or managed.get("base_url") not in ("https://api.kimi.com/coding/v1", "https://api.kimi.ai/coding/v1")):
            raise AuthRequired("coding_cli_login_required")
        # A plain /models read can succeed from yesterday's cache even
        # when the upstream catalog is empty or its background fetch failed.
        refreshed = self._call("providers/managed:kimi-code:refresh", {})
        confirmed = refreshed["unchanged"] + [item["provider_id"] for item in refreshed["changed"]]
        if refreshed["failed"] != [] or confirmed != [_MANAGED]:
            return []
        rows = self._call("models")["items"]
        path = self.storage / "config.toml"
        _validate_file(path, 1048576)
        config = tomllib.loads(path.read_text(encoding="utf8"))
        provider = config.get("providers", {}).get(_MANAGED, {})
        if (provider.get("type") != "kimi" or provider.get("base_url") != managed["base_url"]
                or provider.get("api_key") or provider.get("api_key_env")
                or provider.get("oauth", {}).get("storage") != "file"):
            raise AuthRequired("coding_cli_login_required")
        models = config.get("models", {})
        return sorted({row["model"].removeprefix("kimi-code/") for row in rows
                       if _eligible(row, models.get(row["model"], {}))})

    def step(self, model, request, limit, dispatch):
        if model not in self.models():
            raise ModelRequestBlocked("kimi_model_unavailable")
        selection = {"model": "kimi-code/" + model, "permission_mode": "manual"}
        session = self._call("sessions", {"workspace_root": str(self.work), "title": "REEF",
            "agent_config": {**selection, "profile": "reef"}})
        if not re.fullmatch(r"session_[a-zA-Z0-9_-]{1,128}", session["id"]) or session["activity"] != "idle":
            raise ValueError("Unexpected Kimi Code session")
        path = "sessions/" + session["id"]
        # Session creation doesn't echo the effective agent settings. Check
        # the actual selection before supplying any member content.
        profile = self._call(path + "/profile", {"agent_config": selection})
        agent = profile["agent"]
        if (profile["session"]["id"] != session["id"] or agent.get("model") != selection["model"]
                or agent.get("permission_mode") != "manual" or agent.get("status") != "idle"
                or any(agent.get(key) is not False for key in ("plan_mode", "swarm_mode", "tower_mode"))):
            raise ModelRequestBlocked("kimi_model_unavailable")
        prompt, data = request
        dispatch()
        submitted = self._call(path + "/prompts", data, limit=len(data) + 16384)
        if submitted.get("status") != "running" or submitted.get("prompt_id") != prompt:
            raise ValueError("Unconfirmed Kimi Code prompt")
        while True:
            state = self._call(path + ":wait", {"timeout_ms": 400}, limit=16384)
            if state["session"]["id"] != session["id"] or state["pending_interactions"] != []:
                raise ValueError("Unexpected Kimi Code interaction")
            if not state["timed_out"]:
                break
        if state["session"].get("last_turn_outcome") != "completed" or state["session"]["activity"] != "idle":
            raise ValueError("Kimi Code step incomplete")
        # Repeated wait acknowledgements contain no model output. Only
        # confirmed completion starts the idle wait for the result page.
        self.progress()
        # Charge the entire turn, including the echoed prompt, reasoning
        # and KAP framing. Filtering for the user comes after the byte cap.
        result = self._call(path + "/agents/main/turns?page_size=2", limit=limit)
        turn, = result["turns"]
        step, = turn["steps"]
        if (result["has_more"] is not False or turn.get("continuation") != "none"
                or turn["kind"] != "agent" or turn["status"] != "ended" or turn["outcome"] != "completed"
                or step["outcome"] != "completed" or step["finish_reason"] != "end_turn"):
            raise ValueError("Kimi Code did not confirm exactly one completed step")
        items = [item for item in turn["items"] if item["type"] != "reasoning"]
        user, answer = items
        if (user["type"] != "user_message" or user["prompt_ids"] != [prompt]
                or answer["type"] != "assistant_message" or answer["status"] != "ended"
                or answer["outcome"] != "completed" or type(answer["text"]) is not str
                or len(answer["text"].encode("utf8")) > limit):
            raise ValueError("Unexpected Kimi Code reply")
        usage = turn["usage"]
        counts = [usage["input_other"], usage["input_cache_read"], usage["input_cache_creation"]]
        if any(type(n) is not int or n < 0 for n in counts):
            raise ValueError("Invalid Kimi Code usage")
        if self._call(path + ":delete", {}).get("deleted") is not True:
            raise ValueError("Kimi Code session cleanup unconfirmed")
        return answer["text"], {"input_tokens": sum(counts), "output_tokens": usage["output"]}
