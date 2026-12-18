"""Synthetic Grok Build ACP and Kimi Code KAP clients. Loopback only."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import sys
import time


client = Path(sys.argv[0])
args = sys.argv[1:]
control = client.parent
home = Path.home()
assert home != Path.cwd() and Path.cwd().is_relative_to(home)
assert not set(os.environ) & {"XAI_API_KEY", "KIMI_API_KEY", "MOONSHOT_API_KEY", "GITHUB_TOKEN",
                              "OPENAI_API_KEY", "KIMI_CODE_BASE_URL", "GROK_CLI_CHAT_PROXY_BASE_URL"}
assert home.stat().st_mode & 0o077 == 0
grok = client.name == "grok"
state = Path(os.environ["GROK_HOME" if grok else "KIMI_CODE_HOME"])
assert state.is_relative_to(home)
identity = state / "fixture-user"
approved = control / "approve"
challenge = "GROK-1234" if grok else "KIMI-1234"
site = "https://accounts.x.ai/oauth2/device" if grok else "https://www.kimi.com/code/authorize_device"
if (control / "unsafe").exists():
    site += ".invalid/redirect"
target = site + "?user_code=" + challenge
mode = (control / "mode").read_text() if (control / "mode").exists() else ""
if mode == "close-once":
    (control / "mode").unlink()
    sys.exit(1)


def approve():
    if approved.exists():
        identity.write_text(approved.read_text(encoding="ascii"), encoding="ascii")
        return True
    return False


def authenticated():
    # The client owns renewal. A read of Core's local status must not run it.
    if mode == "renew" and identity.exists():
        (state / "fixture-refresh").write_text("rotated")
    return identity.exists() and mode != "revoked"


def kimi_catalog():
    change = control / "change"
    variant = change.read_text() if change.exists() else ""
    label = {"k3": "Kimi K3", "unresolved": "Kimi for Coding"}.get(variant, "Kimi K2.6")
    resolved = "k3" if variant == "redirected" else "kimi-for-coding"
    # KAP lists aliases. The CLI stores their target IDs in its own TOML.
    (state / "config.toml").write_text(f'''telemetry = false
default_model = "kimi-code/k3"
[providers."managed:kimi-code"]
base_url = "https://api.kimi.com/coding/v1"
type = "kimi"
api_key = ""
[providers."managed:kimi-code".oauth]
storage = "file"
key = "oauth/kimi-code"
[models."kimi-code/kimi-for-coding"]
provider = "managed:kimi-code"
model = "{resolved}"
display_name = "{label}"
''')
    return {"items": [{"provider": "managed:kimi-code", "model": "kimi-code/k3", "display_name": "K3"},
                      {"provider": "managed:kimi-code", "model": "kimi-code/kimi-for-coding",
                       "display_name": label}]}


def emit(data):
    print(json.dumps(data), flush=True)


def wait_for_other_account():
    if mode != "overlap":
        return
    account = state.parents[2].name if len(state.parents) > 2 else state.name
    live = control / "live"
    live.mkdir(mode=0o700, exist_ok=True)
    (live / account).write_text(str(state), encoding="utf8")
    deadline = time.time() + 8
    while time.time() < deadline and len([item for item in live.iterdir() if item.is_file()]) < 2:
        time.sleep(.02)
    if len([item for item in live.iterdir() if item.is_file()]) < 2:
        raise SystemExit(1)


def respond(prompt):
    wait_for_other_account()
    if mode == "overlap":
        return json.dumps({"answer": "together"})
    assert identity.exists()
    assert "Offline" not in str(args)
    payload = json.loads(prompt.split("\n")[-1])
    assert payload["model"] == ("grok-4.7" if grok else "kimi-for-coding")
    assert "Offline" in prompt
    assert "not-granted" not in prompt and "person-private" not in prompt
    with (control / "requests").open("a", encoding="utf8") as out:
        out.write("call\n")
    # Both official clients persist transcripts even with no conversation
    # resume. Kimi's local search index can outlive a deleted session.
    for name in ("sessions/chat", "logs/log", "database/session-index-v5.sqlite" if not grok else "sessions/index"):
        path = state / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(prompt, encoding="utf8")
    if mode == "timeout":
        time.sleep(5)
    if mode in ("count", "long-reasoning"):
        return json.dumps({"answer": "Measured"})
    if mode == "oversized":
        return json.dumps({"answer": "x" * 10000})
    if mode == "ambiguous":
        return '{"answer":"not completed","answer":"second"}'
    if mode == "unauthorized":
        return json.dumps({"tool": "local_shell", "arguments": {}})
    if mode in ("failed", "unexpected-turn"):
        return json.dumps({"answer": "private diagnostic"})
    if "long-message" in prompt:
        assert "界" * 64000 + "finish" in prompt
        return json.dumps({"answer": "Full transcript received."})
    results = [m for m in payload["items"] if m["role"] == "tool"]
    if results:
        assert "workspace" in results[-1]["content"]
        previous = next(m["tool_calls"][0] for m in payload["items"] if m.get("tool_calls"))
        assert previous["id"] == results[-1]["tool_call_id"]
        return json.dumps({"answer": "Verified REEF tools."})
    tool = next(t for t in payload["tools"] if t["description"].startswith("tools.discover:"))
    return json.dumps({"tool": tool["name"], "arguments": {}})


def grok_main():
    if "login" in args:
        assert "--device-auth" in args
        print("To sign in, open this URL in your browser:\n\n  " + target +
              "\n\nConfirm this code in your browser:\n\n  " + challenge + "\n\nWaiting for authorization...",
              file=sys.stderr, flush=True)
        if mode == "denied":
            sys.exit("private failure")
        while not approve():
            time.sleep(.02)
        return
    if "logout" in args:
        identity.unlink(missing_ok=True)
        return
    if "--prompt-file" in args:
        assert "--no-leader" in args and "--no-auto-update" in args
        assert {"--no-plan", "--no-memory", "--no-subagents", "--disable-web-search"} <= set(args)
        assert "--yolo" not in args and "--always-approve" not in args
        assert args[args.index("--max-turns") + 1] == "1"
        assert args[args.index("--tools") + 1] == "mcp__reef__none"
        assert args[args.index("--disallowed-tools") + 1] == "search_tool,use_tool"
        assert args[args.index("--model") + 1] == "grok-4.7"
        prompt = Path(args[args.index("--prompt-file") + 1])
        assert prompt.stat().st_mode & 0o077 == 0
        assert "--verbatim" in args and "--system-prompt-override" in args
        assert os.environ["GROK_MAX_RETRIES"] == "0"
        assert os.environ["GROK_TURN_SUMMARY"] == "0" and os.environ["GROK_SESSION_RECAP"] == "0"
        blocks = json.loads(prompt.read_text(encoding="utf8"))
        if mode == "count":
            (control / "bytes").write_text(str(prompt.stat().st_size))
        for i, block in enumerate(blocks):
            assert block["type"] == "resource"
            assert block["resource"]["uri"] == f"reef://member/turn/{i}"
            assert len(block["resource"]["text"].encode("utf8")) < 20000
        text = respond("".join(block["resource"]["text"] for block in blocks))
        emit({"text": text, "result": text, "type": "result", "subtype": "success", "is_error": mode == "failed",
              "stopReason": "end_turn", "num_turns": 2 if mode == "unexpected-turn" else 1, "thought": "private thinking",
              "usage": {"input_tokens": 9, "cache_read_input_tokens": 2, "output_tokens": 5},
              "modelUsage": {"grok-4.7": {"modelCalls": 1}}})
        return
    assert args[-3:] == ["agent", "--no-leader", "stdio"]
    for line in sys.stdin:
        command = json.loads(line)
        match command["method"]:
            case "initialize":
                result = {"protocolVersion": 1, "agentCapabilities": {}, "authMethods": [{"id": "cached_token"}],
                          "_meta": {"defaultAuthMethodId": "cached_token" if identity.exists() else None}}
            case "authenticate":
                assert command["params"]["methodId"] == "cached_token"
                result = {"_meta": {"auth_mode": "Oidc" if authenticated() else None, "backend_billed": mode == "external-billing",
                                    "gate": {"message": "private reason"} if mode == "paywall" else None}}
            case "_x.ai/auth/info":
                result = {"methodId": "cached_token", "principalId": identity.read_text(), "principalType": "user"}
            case _:
                raise AssertionError("Unrecognized ACP method")
        emit({"jsonrpc": "2.0", "id": command["id"], "result": result})
    (control / "acp-exit").touch()


class Kimi(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.reply("GET", None)

    def do_POST(self):
        self.reply("POST", json.loads(self.rfile.read(int(self.headers["Content-Length"]))))

    def reply(self, method, payload):
        assert self.headers.get("Authorization") == "Bearer fixture-local-only"
        data = json.dumps({"code": 0, "data": self.handle_request(method, payload)}).encode("utf8")
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def handle_request(self, method, body):
        auth = {"provider": "managed:kimi-code", "flow_id": "oauth_fixture", "status": "pending",
                "verification_uri": site, "verification_uri_complete": target,
                "user_code": challenge, "interval": 1, "expires_in": 300}
        path = self.path.removeprefix("/api/v1/")
        if path == "oauth/login":
            if method == "GET" and approve():
                auth["status"] = "authenticated"
            return auth
        if path == "oauth/userinfo":
            if not authenticated():
                return {"kind": "error", "status": 401}
            return {"kind": "ok", "userInfo": {"userId": identity.read_text(), "region": "US" if mode == "region" else "CN"}}
        if path == "oauth/workspaces":
            if mode == "business":
                return {"kind": "ok", "workspaces": [{"kind": "business", "key": "business:other",
                        "business_id": "other", "current": True, "disabled": False}]}
            return {"kind": "ok", "workspaces": [{"kind": "personal", "key": "personal",
                    "current": True, "disabled": mode == "disabled"}]}
        if method == "POST" and path == "oauth/logout":
            identity.unlink(missing_ok=True)
            return {"provider": "managed:kimi-code", "logged_out": True}
        if path == "providers":
            return {"items": [{"id": "managed:kimi-code", "type": "kimi", "has_api_key": False,
                               "base_url": "https://api.kimi.com/coding/v1", "status": "connected",
                               "default_model": "kimi-code/k3"}]}
        if method == "POST" and path == "providers/managed:kimi-code:refresh":
            assert os.environ["KIMI_CODE_MODEL_CATALOG_REFRESH_ON_START"] == "0"
            assert os.environ["KIMI_CODE_MODEL_CATALOG_REFRESH_INTERVAL_MS"] == "0"
            changed = [{"provider_id": "managed:kimi-code"}] if mode == "updated" else []
            failed = [{"provider": "managed:kimi-code", "reason": "private failure"}] if mode == "offline" else []
            unchanged = [] if changed or failed or mode == "empty" else ["managed:kimi-code"]
            return {"changed": changed, "unchanged": unchanged, "failed": failed}
        if path == "models":
            return kimi_catalog()
        if path == "sessions":
            assert os.environ["KIMI_LOOP_MAX_ATTEMPTS_PER_STEP"] == os.environ["KIMI_LOOP_MAX_STEPS_PER_TURN"] == "1"
            assert body["workspace_root"] == str(Path.cwd())
            assert body["agent_config"]["model"] == "kimi-code/kimi-for-coding"
            assert body["agent_config"]["profile"] == "reef" and body["agent_config"]["permission_mode"] == "manual"
            assert "tools: []" in (state / "agents" / "reef.md").read_text()
            return {"id": "session_fixture", "activity": "idle"}
        if path == "sessions/session_fixture/profile":
            assert body["agent_config"] == {"model": "kimi-code/kimi-for-coding", "permission_mode": "manual"}
            expected = "kimi-code/kimi-for-coding"
            if (control / "override").exists():
                expected = "kimi-code/k3"
            return {"session": {"id": "session_fixture"},
                    "agent": {"status": "idle", "model": expected, "permission_mode": "manual",
                              "plan_mode": False, "swarm_mode": False, "tower_mode": False}}
        if path == "sessions/session_fixture/prompts":
            if mode == "count":
                (control / "bytes").write_text(self.headers["Content-Length"])
            self.server.text = respond(body["content"][0]["text"])
            self.server.prompt = body["prompt_id"]
            return {"status": "running", "prompt_id": self.server.prompt}
        if path == "sessions/session_fixture:wait":
            return {"timed_out": False, "pending_interactions": [],
                    "session": {"id": "session_fixture", "activity": "idle", "last_turn_outcome": "completed"}}
        if path.startswith("sessions/session_fixture/agents/main/turns"):
            return {"turns": [{"kind": "agent", "status": "ended", "outcome": "completed", "continuation": "none",
                "items": [{"type": "user_message", "prompt_ids": [self.server.prompt]},
                          {"type": "reasoning", "text": "private thinking" * (512 if mode == "long-reasoning" else 1)},
                          {"type": "assistant_message", "status": "ended", "outcome": "failed" if mode == "failed" else "completed",
                           "text": self.server.text}],
                "steps": [{"outcome": "completed", "finish_reason": "end_turn"}] * (2 if mode == "unexpected-turn" else 1),
                "usage": {"input_other": 9, "input_cache_read": 2, "input_cache_creation": 0, "output": 5}}],
                "has_more": False}
        if path == "sessions/session_fixture:delete":
            return {"deleted": True}
        raise AssertionError("Unrecognized KAP method")


if grok:
    grok_main()
else:
    assert set(args) == {"web", "--json", "--port", "0"}
    with HTTPServer(("127.0.0.1", 0), Kimi) as server:
        emit({"origin": f"http://127.0.0.1:{server.server_port}", "token": "fixture-local-only",
              "kimi_agent_protocol_version": "1.0.0"})
        server.serve_forever()
