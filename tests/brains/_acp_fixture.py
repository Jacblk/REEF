"""Local ACP wire fixture. No provider, model, credentials, or network is used."""

import argparse
import json
import os
import sys
import threading


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", default="echo")
    parser.add_argument("--audit", required=True)
    args = parser.parse_args()
    output_lock = threading.Lock()
    audit_lock = threading.Lock()
    stop = threading.Event()
    permission = threading.Event()
    permission_reply = {}

    def send(message):
        with output_lock:
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
            sys.stdout.flush()

    def reply(identifier, result):
        send({"id": identifier, "result": result})

    def prompt(message):
        identifier = message["id"]
        session = message["params"]["sessionId"]
        stop.clear()
        permission.clear()
        permission_reply.clear()
        if args.mode == "prompt-auth-env" and os.environ.get("REEF_FIXTURE_TOKEN") != "ready":
            send({"id": identifier, "error": {"code": -32000, "message": "private diagnostic"}})
            return
        if args.mode == "slow-reply":
            stop.wait(.35)
        if args.mode == "exit":
            os._exit(3)
        if args.mode == "oversized":
            with output_lock:
                sys.stdout.write("x" * (1024 * 1024 + 2) + "\n")
                sys.stdout.flush()
            return
        if args.mode == "late-permission":
            stop.wait(5)
        if args.mode in {"permission", "permission-context", "late-permission"}:
            if args.mode == "permission-context":
                send({"method": "session/update", "params": {"sessionId": session, "update": {
                    "sessionUpdate": "tool_call", "toolCallId": "tool-1", "title": "Read fixture context",
                    "rawInput": {"path": "fixture-context.txt"}}}})
            send({"id": "permission-wire", "method": "session/request_permission", "params": {
                "sessionId": session, "toolCall": {"toolCallId": "tool-1", **({} if args.mode == "permission-context"
                    else {"title": "Read the fixture file"})},
                "options": [{"optionId": "allow", "name": "Allow once", "kind": "allow_once"},
                            {"optionId": "deny", "name": "Reject once", "kind": "reject_once"}]}})
            permission.wait(5)
            if permission_reply.get("outcome", {}).get("outcome") == "cancelled":
                stop.set()
        if args.mode == "host-tools":
            for index, method in enumerate(("fs/read_text_file", "fs/write_text_file", "terminal/create")):
                send({"id": "host-" + str(index), "method": method,
                      "params": {"sessionId": session, "path": "must-not-be-used", "command": "must-not-run"}})
        if args.mode in {"wait", "permission"} and not permission.is_set():
            stop.wait(5)
        content = message["params"]["prompt"][0]["text"]
        if args.mode in {"secret", "secret-split"}:
            content = os.environ.get("REEF_FIXTURE_TOKEN", "missing")
        if args.mode == "environment":
            content = json.dumps({"selected": "REEF_FIXTURE_TOKEN" in os.environ,
                                  "unrelated": "REEF_UNRELATED_SECRET" in os.environ})
        chunks = [content[:len(content) // 2], content[len(content) // 2:]] if args.mode == "secret-split" else [content]
        for chunk in chunks:
            send({"method": "session/update", "params": {"sessionId": session, "update": {
                "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": chunk}}}})
        reason = args.mode.removeprefix("stop-") if args.mode.startswith("stop-") else "end_turn"
        reply(identifier, {"stopReason": "cancelled" if stop.is_set() else reason})

    for line in sys.stdin:
        message = json.loads(line)
        with audit_lock, open(args.audit, "a", encoding="utf-8") as audit:
            audit.write(json.dumps(message) + "\n")
        method = message.get("method")
        if method == "initialize":
            reply(message["id"], {"protocolVersion": 2 if args.mode == "version" else 1,
                  "agentCapabilities": {"loadSession": args.mode != "no-load"}, "authMethods": []})
        elif method == "session/new":
            if args.mode == "auth" or (args.mode == "auth-env" and os.environ.get("REEF_FIXTURE_TOKEN") != "ready"):
                send({"id": message["id"], "error": {"code": -32000, "message": "private diagnostic"}})
            else:
                reply(message["id"], {"sessionId": "fixture-session"})
        elif method == "session/load":
            # Replayed history must not become new output events.
            send({"method": "session/update", "params": {"sessionId": message["params"]["sessionId"],
                  "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "old"}}}})
            reply(message["id"], {})
        elif method == "session/prompt":
            threading.Thread(target=prompt, args=(message,), daemon=True).start()
        elif method == "session/cancel":
            stop.set()
        elif message.get("id") == "permission-wire":
            permission_reply.update(message.get("result", {}))
            permission.set()


if __name__ == "__main__":
    main()
