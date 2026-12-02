"""A bounded app-server stand-in used only by local operator CLI tests."""

import argparse
import json
import os
from pathlib import Path
import sys


parser = argparse.ArgumentParser()
parser.add_argument("--audit", type=Path, required=True)
parser.add_argument("--mode", default="normal")
options = parser.parse_args()
home = Path(os.environ["CODEX_HOME"])
authenticated = options.mode not in {"signed-out", "login-timeout"} or (home / "fixture-login").exists()


def send(message):
    print(json.dumps(message), flush=True)


for line in sys.stdin:
    message = json.loads(line)
    with options.audit.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(message) + "\n")
    method = message.get("method")
    if method == "initialize":
        send({"id": message["id"], "result": {"userAgent": "reef-fixture"}})
    elif method == "initialized":
        continue
    elif method == "account/read":
        send({"id": message["id"], "result": {"account":
            {"type": "chatgpt", "email": "private-account@example.invalid", "planType": "unknown"}
            if authenticated else None, "requiresOpenaiAuth": True}})
    elif method == "account/login/start":
        send({"id": message["id"], "result": {"type": "chatgpt", "loginId": "fixture-login",
                                               "authUrl": "https://auth.openai.com/authorize?state=fixture"}})
        if options.mode != "login-timeout":
            authenticated = True
            (home / "fixture-login").write_text("authenticated", encoding="ascii")
            send({"method": "account/login/completed", "params": {"loginId": "fixture-login", "success": True}})
    elif method == "account/login/cancel":
        send({"id": message["id"], "result": {"status": "canceled"}})
    elif method in {"thread/start", "thread/resume"}:
        send({"id": message["id"], "result": {"thread": {"id": "fixture-thread"},
            "approvalPolicy": "never", "modelProvider": "openai", "cwd": message["params"]["cwd"],
            "sandbox": {"type": "readOnly"}}})
    elif method == "turn/start":
        if options.mode == "lost-turn":
            raise SystemExit(0)
        send({"id": message["id"], "result": {"turn": {"id": "fixture-turn", "status": "inProgress"}}})
        if options.mode == "hanging-turn":
            continue
        send({"method": "item/agentMessage/delta", "params": {"threadId": "fixture-thread",
            "turnId": "fixture-turn", "itemId": "fixture-item", "delta": "Reef fixture connected."}})
        send({"method": "turn/completed", "params": {"threadId": "fixture-thread",
            "turn": {"id": "fixture-turn", "status": "completed"}}})
    elif method == "turn/interrupt":
        send({"id": message["id"], "result": {}})
    elif "id" in message:
        send({"id": message["id"], "error": {"code": -32601, "message": "Unsupported fixture method"}})
