"""Classify bounded native facts; a failed HTTP request never erases earlier effects."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Category = Literal[
    "transient",
    "rate_limited",
    "authentication",
    "quota",
    "configuration",
    "invalid_result",
    "unknown",
    "cancelled",
]
TRANSIENT = {"transient", "rate_limited"}
ADMINISTRATIVE = {"authentication", "quota", "configuration"}
SAFE_ITEMS = {"userMessage", "agentMessage", "reasoning", "imageView", "webSearch", "plan"}


class FailureEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    category: Category = "unknown"
    stream_id: str
    turn_id: str | None = None
    error_kind: str | None = None
    http_status: int | None = Field(default=None, ge=100, le=599)
    error_sequence: int | None = None
    terminal_sequence: int | None = None
    terminal: str | None = None
    accepted: bool = False
    acknowledged: bool = False
    stopped: bool = False
    final_present: bool = False
    automatic_safe: bool = False

    @property
    def known(self):
        return (
            self.accepted
            and self.acknowledged
            and self.stopped
            and self.terminal in {"completed", "failed", "interrupted"}
        )


def classify(error):
    info = error.get("codexErrorInfo") if isinstance(error, dict) else None
    name = info if isinstance(info, str) else None
    status = None
    if isinstance(info, dict) and len(info) == 1:
        name, detail = next(iter(info.items()))
        if isinstance(detail, dict):
            value = detail.get("httpStatusCode")
            if type(value) is int and 100 <= value <= 599:
                status = value
    if name in {
        "usageLimitExceeded",
        "quotaExceeded",
        "apiSpendLimitExceeded",
        "sessionBudgetExceeded",
        "usageNotIncluded",
        "usageAccountingFailed",
    }:
        category = "quota"
    elif name in {"unauthorized", "authorizationFailed"} or status in {401, 403}:
        category = "authentication"
    elif name in {"badRequest", "contextWindowExceeded", "modelNotFound"}:
        category = "configuration"
    elif status == 429:
        category = "rate_limited"
    elif status in {408, 500, 502, 503, 504} or name in {
        "responseStreamConnectionFailed",
        "responseStreamDisconnected",
        "responseTooManyFailedAttempts",
        "internalServerError",
    }:
        category = "transient"
    elif name == "httpConnectionFailed" and status is None:
        category = "transient"
    elif status is not None and 400 <= status < 500:
        category = "configuration"
    else:
        category = "unknown"
    # Persist enum names only, never provider-controlled prose or URLs.
    safe_name = name if isinstance(name, str) and name.isidentifier() and len(name) <= 80 else None
    return category, safe_name, status


def inspect_failure(snapshot, thread_id, *, failure_code=None):
    stream = snapshot["stream"]
    entries = snapshot["entries"]
    facts = FailureEvidence(
        stream_id=stream["id"],
        acknowledged=all(row["state"] == "acknowledged" for row in snapshot["requests"]),
        stopped=stream["state"] == "closed"
        and any(
            entry.get("kind") == "work_stop"
            or (entry.get("kind") == "process" and entry.get("phase") == "stop_confirmed")
            for _, entry in entries
        ),
    )
    intents = [
        entry["request"]
        for _, entry in entries
        if entry.get("kind") == "intent"
        and entry.get("request", {}).get("method") == "turn/start"
        and entry["request"]["params"].get("threadId") == thread_id
    ]
    if not intents:
        return facts.model_copy(update={"category": "configuration"})
    # A work window may contain multiple serial inputs. Only the last turn's
    # failure is classified; its identity must still have one exact response.
    request = intents[-1]
    responses = [
        entry["response"].get("result", {}).get("turn", {})
        for _, entry in entries
        if entry.get("kind") == "response" and entry.get("id") == request["id"]
    ]
    if len(responses) != 1 or not isinstance(responses[0].get("id"), str):
        return facts
    turn_id = responses[0]["id"]
    messages = [
        (sequence, entry.get("message", {}))
        for sequence, entry in entries
        if entry.get("kind") == "notification"
        and entry.get("message", {}).get("params", {}).get("threadId") == thread_id
    ]
    terminals = [
        (sequence, message["params"]["turn"])
        for sequence, message in messages
        if message.get("method") == "turn/completed"
        and message.get("params", {}).get("turn", {}).get("id") == turn_id
    ]
    if len(terminals) != 1:
        return facts.model_copy(update={"turn_id": turn_id, "accepted": True})
    terminal_sequence, terminal = terminals[0]
    errors = [
        (sequence, message["params"]["error"])
        for sequence, message in messages
        if message.get("method") == "error"
        and message.get("params", {}).get("turnId") == turn_id
        and message["params"].get("willRetry") is False
    ]
    error = terminal.get("error") or (errors[-1][1] if errors else None)
    category, error_kind, status = classify(error)
    items = [
        message["params"].get("item", {})
        for _, message in messages
        if message.get("method") in {"item/started", "item/completed"}
        and message.get("params", {}).get("turnId") == turn_id
    ]
    items.extend(terminal.get("items") or [])
    final_present = any(
        item.get("type") == "agentMessage" and item.get("phase") != "commentary" for item in items
    )
    if terminal.get("status") == "interrupted":
        category = "cancelled"
    elif failure_code == "invalid_result" or terminal.get("status") == "completed":
        category = "invalid_result"
    elif terminal.get("status") != "failed":
        category = "unknown"
    if terminal.get("error") and errors and classify(errors[-1][1]) != classify(terminal["error"]):
        category = "unknown"
    known = facts.acknowledged and facts.stopped
    return facts.model_copy(
        update={
            "category": category if known else "unknown",
            "turn_id": turn_id,
            "accepted": True,
            "terminal": terminal.get("status"),
            "terminal_sequence": terminal_sequence,
            "error_sequence": errors[-1][0] if errors else None,
            "error_kind": error_kind,
            "http_status": status,
            "final_present": final_present,
            "automatic_safe": known
            and not final_present
            and all(item.get("type") in SAFE_ITEMS for item in items),
        }
    )
