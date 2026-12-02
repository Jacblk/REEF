"""Bounded Codex app-server fixture; no model, network, or real OAuth credentials."""

import argparse
import json
import os
from pathlib import Path
import sys
import threading


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", default="echo")
    parser.add_argument("--audit", required=True)
    args = parser.parse_args()
    output_lock = threading.Lock()
    stop = threading.Event()
    counter = 0

    def send(message):
        with output_lock:
            sys.stdout.write(json.dumps(message) + "\n")
            sys.stdout.flush()

    def reply(identifier, result):
        send({"id": identifier, "result": result})

    def notice(method, params):
        send({"method": method, "params": params})

    def finish(thread_id, turn_id, state="completed"):
        notice("turn/completed", {"threadId": thread_id,
               "turn": {"id": turn_id, "status": state, "items": [], "error": None}})

    def prompt(message, turn_id):
        thread_id = message["params"]["threadId"]
        text = message["params"]["input"][0]["text"]
        if args.mode == "exit":
            os._exit(3)
        if args.mode == "foreign":
            notice("item/agentMessage/delta", {"threadId": "foreign-thread", "turnId": turn_id,
                   "itemId": "foreign", "delta": "Do not emit"})
            finish("foreign-thread", turn_id)
            notice("item/agentMessage/delta", {"threadId": thread_id, "turnId": "foreign-turn",
                   "itemId": "foreign", "delta": "Do not emit"})
            finish(thread_id, "foreign-turn")
        if args.mode != "early":
            reply(message["id"], {"turn": {"id": turn_id, "status": "inProgress", "items": []}})
        if args.mode in {"wait", "ack-only"}:
            stop.wait(4)
            if args.mode == "ack-only":
                return
        if args.mode == "malformed":
            notice("item/agentMessage/delta", {"threadId": thread_id, "turnId": turn_id,
                   "itemId": "item", "delta": {"private": "diagnostic"}})
        else:
            notice("item/agentMessage/delta", {"threadId": thread_id, "turnId": turn_id,
                   "itemId": "item", "delta": text})
        finish(thread_id, turn_id, "interrupted" if stop.is_set() else
               "failed" if args.mode == "failed" else "completed")
        if args.mode == "early":
            reply(message["id"], {"turn": {"id": turn_id, "status": "inProgress", "items": []}})

    for line in sys.stdin:
        message = json.loads(line)
        with open(args.audit, "a", encoding="utf-8") as audit:
            audit.write(json.dumps(message) + "\n")
        method = message.get("method")
        if method == "initialize":
            reply(message["id"], {"userAgent": "reef-fixture"})
        elif method == "account/read":
            authenticated = args.mode != "auth" or (Path(os.environ["CODEX_HOME"]) / "fixture-login").exists()
            reply(message["id"], {"account": {"type": "chatgpt"} if authenticated else None,
                                  "requiresOpenaiAuth": True})
        elif method in {"thread/start", "thread/resume"}:
            params = message["params"]
            reply(message["id"], {"thread": {"id": params.get("threadId", "fixture-thread")},
                  "approvalPolicy": "never", "modelProvider": "openai", "model": "fixture",
                  "cwd": params["cwd"], "sandbox": {
                      "type": "dangerFullAccess" if args.mode == "unsafe" else "readOnly"}})
        elif method == "turn/start":
            counter += 1
            stop.clear()
            threading.Thread(target=prompt, args=(message, "native-turn-" + str(counter)), daemon=True).start()
        elif method == "turn/interrupt":
            reply(message["id"], {})
            stop.set()


if __name__ == "__main__":
    main()
