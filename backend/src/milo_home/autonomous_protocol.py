"""Exact native protocol evidence for one frozen activity input, without sending requests."""

import hashlib

from .autonomous_admission import opportunity_row
from .autonomous_turn_result import is_supported_result_schema, parse_result
from .codex_execution_policy import NativeExecutionPolicy
from .codex_rpc import ProtocolError
from .work_output import _items
from .work_stop import recorded_identity, stop_shape


def scope(attempt):
    return {
        key: attempt[key]
        for key in (
            "id",
            "opportunity_id",
            "binding_id",
            "fingerprint",
            "native_policy_digest",
            "native_thread_id",
            "input_id",
            "input_digest",
        )
    }


def protocol_proof(runtime, attempt, *, closed=True):
    journal = runtime.journal
    linked = journal.business_binding()
    if (
        linked is None
        or linked.binding_id != attempt["binding_id"]
        or journal.fingerprint() != attempt["fingerprint"]
    ):
        raise ProtocolError("Activity evidence belongs to another native main")
    snapshot = journal.stream_snapshot(attempt["stream_id"])
    if snapshot["stream"]["unit"] != attempt["unit_name"]:
        raise ProtocolError("Activity stream family differs")
    if closed and (
        snapshot["stream"]["state"] != "closed"
        or any(row["state"] != "acknowledged" for row in snapshot["requests"])
    ):
        raise ProtocolError("Activity delivery still requires reconciliation")
    entries = snapshot["entries"]
    intents = [event for _, event in entries if event.get("kind") == "intent"]
    if any(
        event["request"]["method"]
        not in {"initialize", "thread/resume", "turn/start", "turn/interrupt"}
        for event in intents
    ):
        raise ProtocolError("Activity cannot redirect or replace its native history")
    starts = [event for event in intents if event["request"]["method"] == "turn/start"]
    if len(starts) != 1 or starts[0].get("activity") != scope(attempt):
        raise ProtocolError("Activity requires its single original native turn")
    request = starts[0]["request"]
    params = request["params"]
    if (
        request["id"] != attempt["request_id"]
        or params.get("threadId") != attempt["native_thread_id"]
        or params.get("clientUserMessageId") != attempt["input_id"]
        or params.get("input") != [{"type": "text", "text": attempt["input_text"]}]
        or not is_supported_result_schema(params.get("outputSchema"), attempt["result_version"])
        or hashlib.sha256(attempt["input_text"].encode()).hexdigest() != attempt["input_digest"]
    ):
        raise ProtocolError("Native activity request differs from its frozen source")
    responses = [
        e["response"]["result"].get("turn", {})
        for _, e in entries
        if e.get("kind") == "response"
        and e.get("id") == request["id"]
        and "result" in e.get("response", {})
    ]
    if len(responses) != 1 or responses[0].get("id") != attempt["accepted_turn_id"]:
        raise ProtocolError("Activity acceptance is not known")
    terminals = [
        e
        for _, e in entries
        if e.get("kind") == "notification"
        and e.get("message", {}).get("method") == "turn/completed"
        and e["message"].get("params", {}).get("threadId") == attempt["native_thread_id"]
        and e["message"]["params"].get("turn", {}).get("id") == attempt["accepted_turn_id"]
    ]
    if not terminals:
        raise ProtocolError("Activity native completion is not known")
    outcome = terminals[0]["message"]["params"]["turn"].get("status")
    completed_at = terminals[0].get("activity_observed_at")
    if (
        outcome not in {"completed", "failed", "interrupted"}
        or type(completed_at) is not int
        or completed_at < attempt["created_at"]
        or any(e["message"]["params"]["turn"].get("status") != outcome for e in terminals)
        or attempt["terminal"] != outcome
        or attempt["terminal_at"] != completed_at
    ):
        raise ProtocolError("Activity terminal facts differ from the original protocol")
    _require_original_resume(journal, entries, intents, attempt)
    if closed:
        _require_stopped(entries, attempt)
    return entries, outcome, completed_at


def _require_original_resume(journal, entries, intents, attempt):
    launches = [
        e for _, e in entries if e.get("kind") == "process" and e.get("phase") == "launch_intent"
    ]
    if (
        len(launches) != 1
        or launches[0].get("activity_attempt_id") != attempt["id"]
        or launches[0].get("native_policy", {}).get("digest") != attempt["native_policy_digest"]
    ):
        raise ProtocolError("Activity original native policy evidence is missing")
    resumes = [e["request"] for e in intents if e["request"]["method"] == "thread/resume"]
    if len(resumes) != 1:
        raise ProtocolError("Activity must resume its original thread exactly once")
    resume = resumes[0]
    original = journal.binding()
    expected_model = launches[0]["native_policy"]["model"]
    resumed = [
        e["response"].get("result", {})
        for _, e in entries
        if e.get("kind") == "response" and e.get("id") == resume["id"]
    ]
    if (
        resume["params"].get("threadId") != attempt["native_thread_id"]
        or resume["params"].get("model") != expected_model
        or resume["params"].get("cwd") != str(original.cwd)
        or len(resumed) != 1
        or resumed[0].get("thread", {}).get("id") != attempt["native_thread_id"]
        or resumed[0].get("model") != expected_model
        or resumed[0].get("modelProvider") != original.provider
        or resumed[0].get("cwd") != str(original.cwd)
        or not NativeExecutionPolicy.AUTO_REVIEW.matches(resumed[0])
    ):
        raise ProtocolError("Activity changed its original native execution settings")


def _require_stopped(entries, attempt):
    stopped = any(
        e.get("kind") == "process" and e.get("phase") == "stop_confirmed" for _, e in entries
    )
    for _, event in entries:
        if event.get("kind") == "work_stop":
            stop_shape(event)
            if {
                key: value for key, value in event.items() if key not in {"kind", "checked_at"}
            } != recorded_identity(entries, attempt["unit_name"]):
                raise ProtocolError("Activity recovery stop belongs to another original family")
            stopped = True
    if attempt["stop_confirmed_at"] is None or not stopped:
        raise ProtocolError("Activity process stop has not been confirmed")


def final_result(runtime, attempt, *, closed=True, output_policy=None):
    entries, outcome, completed_at = protocol_proof(runtime, attempt, closed=closed)
    if outcome != "completed":
        return None
    items, ambiguous = _items(entries, attempt["native_thread_id"], attempt["accepted_turn_id"])
    finals = [
        item.get("text")
        for item in items
        if item["type"] == "agentMessage" and item.get("phase") == "final_answer"
    ]
    if (
        ambiguous
        or len(finals) != 1
        or not isinstance(finals[0], str)
        or len(finals[0].encode()) > 128 * 1024
    ):
        raise ValueError("Activity requires one bounded unambiguous final JSON result")
    result = parse_result(finals[0], version=attempt["result_version"])
    with runtime.database.snapshot() as connection:
        opportunity = opportunity_row(connection, attempt["opportunity_id"])
        result.require_scope(opportunity, completed_at)
    texts = [result.receipt]
    if result.intention is not None:
        texts.extend(
            (result.intention.title, result.intention.summary, result.intention.description)
        )
    # Include independent content copies, filenames and links in the same secret boundary.
    texts.append(result.model_dump_json())
    if output_policy is not None and not all(output_policy.permits(text) for text in texts):
        raise ValueError("Activity result contains protected runtime details")
    digest = hashlib.sha256(result.model_dump_json().encode()).hexdigest()
    if output_policy is None and attempt["validated_result_digest"] != digest:
        raise ProtocolError("Activity result lacks its original validation evidence")
    return result


def seal_result(runtime, store, attempt_id, *, lease, output_policy=None):
    identity = runtime._identity(lease)
    linked = runtime.journal.business_binding()
    if (
        linked is None
        or (linked.database, linked.database_device, linked.database_inode) != identity
    ):
        raise ProtocolError("Activity result belongs to another original database")
    attempt = store.get(attempt_id)
    result = final_result(runtime, attempt, output_policy=output_policy)
    if result is None:
        return False
    encoded = result.model_dump_json()
    digest = hashlib.sha256(encoded.encode()).hexdigest()
    now = int(runtime.clock())
    if now < attempt["terminal_at"]:
        raise ProtocolError("Original activity completion clock is ahead")
    with runtime.database.connect(write=True) as connection:
        previous = connection.execute(
            "SELECT * FROM autonomous_results WHERE attempt_id=?", (attempt_id,)
        ).fetchone()
        if previous is not None:
            if (
                previous["result_digest"] != digest
                or previous["result"] != encoded
                or previous["completed_at"] != attempt["terminal_at"]
            ):
                raise ProtocolError("Sealed activity result differs from its original turn")
        else:
            connection.execute(
                "INSERT INTO autonomous_results VALUES (?,?,?,?,?)",
                (attempt_id, encoded, digest, attempt["terminal_at"], now),
            )
    runtime._identity(lease)
    return True
