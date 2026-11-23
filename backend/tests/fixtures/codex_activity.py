"""Activity stdio peer with real framing and process lifetime; no upstream access."""

import json
import os
import sys
import time
from pathlib import Path

scenario, output = sys.argv[1:]
thread_id = None
turn_id = None


def send(message):
    os.write(1, (json.dumps(message, ensure_ascii=False) + "\n").encode())


def event(method, **params):
    send({"method": method, "params": {"threadId": thread_id, **params}})


for line in sys.stdin:
    request = json.loads(line)
    with Path(output).open("a") as stream:
        stream.write(json.dumps(request, ensure_ascii=False) + "\n")
    method = request["method"]
    if "id" not in request:
        continue
    result = {}
    if method == "thread/resume":
        params = request["params"]
        thread_id = params["threadId"]
        result = {
            "thread": {"id": thread_id, "status": {"type": "idle"}},
            "model": params["model"],
            "modelProvider": "synthetic-provider",
            "cwd": params["cwd"],
            "sandbox": {"type": "workspaceWrite"},
            "approvalPolicy": "on-request",
            "approvalsReviewer": "auto_review",
        }
    if method == "turn/start":
        turn_id = "activity-" + request["params"]["clientUserMessageId"]
        turn = {"id": turn_id, "status": "inProgress"}
        event("turn/started", turn=turn)
        if scenario == "lost":
            time.sleep(60)
        send({"id": request["id"], "result": {"turn": turn}})
        if scenario == "wait":
            continue
        for number in range(3):
            event(
                "item/completed",
                turnId=turn_id,
                item={"type": "commandExecution", "id": "tool-" + str(number)},
            )
        result = {
            "version": 1,
            "receipt": "这一轮先歇一会。",
            "choice": "rest",
            "goal_completed": False,
            "next_check_at": None,
            "intention": None,
        }
        text = json.dumps(result, ensure_ascii=False)
        if scenario == "invalid":
            text = "invalid structured activity result"
        elif scenario == "sensitive":
            result["receipt"] = "synthetic-private-file-key"
            text = json.dumps(result)
        for number in range(2 if scenario == "duplicate" else 1):
            event(
                "item/completed",
                turnId=turn_id,
                item={
                    "type": "agentMessage",
                    "id": "answer-" + str(number),
                    "phase": "final_answer",
                    "text": text,
                },
            )
        event("turn/completed", turn={"id": turn_id, "status": "completed"})
        continue
    if method == "turn/interrupt":
        assert request["params"] == {"threadId": thread_id, "turnId": turn_id}
        event("turn/completed", turn={"id": turn_id, "status": "interrupted"})
    send({"id": request["id"], "result": result})
