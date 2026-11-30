"""Exact third-source associations, retaining incomplete native facts without replay."""

import hashlib
from types import SimpleNamespace

from .autonomous_protocol import final_result, scope
from .autonomous_turn_result import is_supported_result_schema


def activity_business_state(connection):
    executions = []
    for row in connection.execute(
        "SELECT a.*,e.* FROM autonomous_attempts a "
        "JOIN autonomous_execution e ON e.attempt_id=a.id ORDER BY e.stream_id"
    ):
        item = dict(row)
        item.setdefault("result_version", 1)
        item.setdefault("service_revision", None)
        executions.append(item)
    return {"executions": executions}


def _partial_protocol(journal, attempt, snapshot):
    if snapshot["work"] is not None or snapshot["stream"]["unit"] != attempt["unit_name"]:
        raise ValueError("Activity stream ownership differs from its original execution")
    if hashlib.sha256(attempt["input_text"].encode()).hexdigest() != attempt["input_digest"]:
        raise ValueError("Activity input differs from its original digest")
    starts = []
    for _, event in snapshot["entries"]:
        if event.get("kind") == "process" and event.get("phase") == "launch_intent":
            if (
                event.get("activity_attempt_id") != attempt["id"]
                or event.get("native_policy", {}).get("digest") != attempt["native_policy_digest"]
            ):
                raise ValueError("Activity launch differs from its recorded identity")
        if event.get("kind") != "intent":
            continue
        request = event["request"]
        if request["method"] not in {"initialize", "thread/resume", "turn/start", "turn/interrupt"}:
            raise ValueError("Activity contains an unrelated native request")
        if request["method"] != "turn/start":
            continue
        starts.append(request)
        params = request.get("params", {})
        if (
            event.get("activity") != scope(attempt)
            or request["id"] != attempt["request_id"]
            or params.get("threadId") != attempt["native_thread_id"]
            or params.get("clientUserMessageId") != attempt["input_id"]
            or params.get("input") != [{"type": "text", "text": attempt["input_text"]}]
            or not is_supported_result_schema(params.get("outputSchema"), attempt["result_version"])
        ):
            raise ValueError("Activity native request differs from its original frozen input")
    if len(starts) > 1:
        raise ValueError("An activity opportunity cannot contain multiple native turns")
    for _, event in snapshot["entries"]:
        if event.get("kind") == "response" and event.get("id") == attempt["request_id"]:
            turn = event.get("response", {}).get("result", {}).get("turn", {}).get("id")
            if turn is not None and attempt["accepted_turn_id"] not in {None, turn}:
                raise ValueError("Activity native acceptance conflicts with its saved fact")
        message = event.get("message", {})
        if event.get("kind") == "notification" and message.get("method") == "turn/completed":
            params = message.get("params", {})
            turn = params.get("turn", {})
            if (
                params.get("threadId") != attempt["native_thread_id"]
                or (
                    attempt["accepted_turn_id"] is not None
                    and turn.get("id") != attempt["accepted_turn_id"]
                )
                or (attempt["terminal"] is not None and turn.get("status") != attempt["terminal"])
                or (
                    attempt["terminal_at"] is not None
                    and event.get("activity_observed_at") != attempt["terminal_at"]
                )
            ):
                raise ValueError("Activity native terminal conflicts with its saved fact")


def check_activity_association(business, database, journal, streams):
    projected = business.get("autonomous")
    if projected is None:
        if streams:
            raise ValueError("Activity streams require their explicit paired scope")
        return
    if database is None:
        raise ValueError("Activity association requires its exact business snapshot")
    linked = journal.business_binding()
    actual = {row["stream_id"]: row for row in streams}
    expected = {row["stream_id"]: row for row in projected["executions"]}
    if not set(actual).issubset(expected):
        raise ValueError("Activity stream has no original business execution")
    for stream_id, attempt in expected.items():
        with database.snapshot() as connection:
            source = connection.execute(
                "SELECT p.workspace_id FROM autonomous_opportunities o "
                "JOIN autonomous_policy_revisions p ON p.revision=o.policy_revision WHERE o.id=?",
                (attempt["opportunity_id"],),
            ).fetchone()
            result = connection.execute(
                "SELECT * FROM autonomous_results WHERE attempt_id=?", (attempt["id"],)
            ).fetchone()
        if (
            attempt["binding_id"] != linked.binding_id
            or attempt["fingerprint"] != linked.fingerprint
            or attempt["native_thread_id"] != journal.binding().thread_id
            or source is None
            or source["workspace_id"] != linked.workspace_id
        ):
            raise ValueError("Activity business scope belongs to another original main")
        if stream_id not in actual:
            if attempt["request_id"] is not None or result is not None:
                raise ValueError("Activity native evidence is missing from its generation")
            continue  # Reservation before stream creation is retained, never called stopped.
        snapshot = journal.stream_snapshot(stream_id)
        _partial_protocol(journal, attempt, snapshot)
        if result is not None:
            original = final_result(SimpleNamespace(journal=journal, database=database), attempt)
            if (
                original is None
                or original.model_dump_json() != result["result"]
                or (
                    hashlib.sha256(result["result"].encode()).hexdigest() != result["result_digest"]
                    or attempt["terminal_at"] != result["completed_at"]
                )
            ):
                raise ValueError("Activity sealed result differs from its original native turn")
