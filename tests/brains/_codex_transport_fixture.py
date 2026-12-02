"""Controlled app-server wire peer; never uses a real account or network."""

import argparse
import json
import os
from pathlib import Path
import sys
import time


parser = argparse.ArgumentParser()
parser.add_argument("--audit", required=True)
parser.add_argument("--mode", default="normal")
parser.add_argument("--url", default="https://auth.openai.com/oauth/authorize?state=fixture")
options = parser.parse_args()
authenticated = options.mode != "signed-out"
initialized = False
pending_approval = None
approval_replies = []


def send(message):
    print(json.dumps(message), flush=True)


def respond(message, result):
    send({"id": message["id"], "result": result})


def notice(method, params):
    send({"method": method, "params": params})


for line in sys.stdin:
    message = json.loads(line)
    with Path(options.audit).open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(message) + "\n")
    method = message.get("method")
    if method == "initialize":
        respond(message, {"userAgent": "fixture/1"})
    elif method == "initialized":
        initialized = True
    elif method == "fixture/barrier":
        respond(message, {"initialized": initialized})
    elif method == "account/read":
        account = None if not authenticated else {"type": "chatgpt", "email": "private@example.invalid",
            "planType": "pro", "workspaceName": "Private fixture workspace"}
        if options.mode == "api-key":
            account = {"type": "apiKey"}
        respond(message, {"account": account, "requiresOpenaiAuth": True,
                          "userId": "private-fixture-user"})
    elif method == "account/login/start":
        authenticated = options.mode != "login-no-account"
        notice("account/login/completed", {"loginId": "foreign-login", "success": True})
        if options.mode != "foreign-only":
            notice("account/login/completed", {"loginId": "fixture-login", "success": True})
        respond(message, {"type": "chatgpt", "loginId": "fixture-login", "authUrl": options.url})
    elif method == "account/login/cancel":
        respond(message, {"status": "canceled"})
    elif method == "fixture/environment":
        names = ["CODEX_HOME", "OPENAI_API_KEY", "REEF_SECRET_TEST", "NODE_OPTIONS", "PYTHONPATH"]
        respond(message, {name: os.environ.get(name) for name in names})
    elif method == "fixture/error":
        send({"id": message["id"], "error": {"code": -32602,
              "message": "fixture-secret-error", "data": {"token": "fixture-secret-token"}}})
    elif method == "fixture/notice":
        notice("fixture/update", {"value": "hello"})
        respond(message, {})
    elif method == "fixture/approvals":
        pending_approval = message
        for index, requested in enumerate(("item/commandExecution/requestApproval",
                "item/fileChange/requestApproval", "item/permissions/requestApproval", "fixture/unknown")):
            send({"id": "approval-" + str(index), "method": requested, "params": {}})
    elif method is None and str(message.get("id", "")).startswith("approval-"):
        approval_replies.append(message)
        if len(approval_replies) == 4:
            respond(pending_approval, {"replies": approval_replies})
    elif method == "fixture/fault":
        if options.mode == "eof":
            sys.exit(0)
        if options.mode == "invalid-json":
            print("not a json frame", flush=True)
        elif options.mode == "oversized":
            print("x" * 1048577, flush=True)
        elif options.mode == "timeout":
            time.sleep(60)
    else:
        respond(message, {})
