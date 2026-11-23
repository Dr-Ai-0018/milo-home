"""Historical activity settlement, independent of current grants or publication state."""

from .autonomous_protocol import final_result
from .journal_retention_facts import one, require, rows


def read_business(connection, snapshot):
    execution = one(
        connection,
        "SELECT a.*,e.* FROM autonomous_attempts a "
        "JOIN autonomous_execution e ON e.attempt_id=a.id "
        "WHERE e.stream_id=?",
        (snapshot["stream"]["id"],),
    )
    require(execution is not None, "activity_execution_missing")
    execution.setdefault("result_version", 1)
    identity = execution["id"]
    source = one(
        connection,
        "SELECT * FROM autonomous_opportunities WHERE id=?",
        (execution["opportunity_id"],),
    )
    result = {
        "execution": execution,
        "source": source,
        "policy": one(
            connection,
            "SELECT * FROM autonomous_policy_revisions WHERE revision=?",
            (source["policy_revision"],),
        ),
        "result": one(
            connection, "SELECT * FROM autonomous_results WHERE attempt_id=?", (identity,)
        ),
        "application": one(
            connection, "SELECT * FROM autonomous_applications WHERE attempt_id=?", (identity,)
        ),
    }
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    result["batch"] = (
        one(connection, "SELECT * FROM autonomous_file_batches WHERE attempt_id=?", (identity,))
        if version >= 39
        else None
    )
    result["files"] = (
        rows(
            connection, "SELECT * FROM autonomous_files WHERE attempt_id=? ORDER BY id", (identity,)
        )
        if version >= 39
        else []
    )
    result["actions"] = (
        rows(
            connection,
            "SELECT * FROM autonomous_content_actions WHERE attempt_id=? ORDER BY action_id",
            (identity,),
        )
        if version >= 40
        else []
    )
    return result


def validate(runtime, snapshot, facts, linked, starts, policy, **_):
    execution, source = facts["execution"], facts["source"]
    require(
        snapshot["work"] is None
        and execution["stream_id"] == snapshot["stream"]["id"]
        and execution["binding_id"] == linked.binding_id
        and execution["fingerprint"] == linked.fingerprint
        and execution["native_thread_id"] == runtime.journal.binding().thread_id
        and facts["policy"]["workspace_id"] == linked.workspace_id,
        "activity_binding_conflict",
    )
    require(
        execution["state"] == "completed"
        and execution["ended_at"] is not None
        and execution["stop_confirmed_at"] is not None
        and source["state"] == "consumed",
        "activity_not_successfully_completed",
    )
    require(
        facts["result"] is not None and facts["application"] is not None, "activity_result_pending"
    )
    require(starts == [execution["request_id"]], "activity_turn_projection_conflict")
    original = final_result(runtime, execution)
    require(
        original is not None
        and original.model_dump_json() == facts["result"]["result"]
        and facts["application"]["result_digest"] == facts["result"]["result_digest"],
        "activity_result_projection_conflict",
    )
    selected = {str(item.id) for item in getattr(original, "files", [])}
    require(
        not selected
        or (
            facts["batch"] is not None
            and facts["batch"]["state"] == "available"
            and {item["id"] for item in facts["files"]} == selected
        ),
        "activity_files_pending",
    )
    require(
        {item["action_id"] for item in facts["actions"]}
        == {str(item.action_id) for item in getattr(original, "actions", [])}
        and all(item["state"] != "needs_reconciliation" for item in facts["actions"]),
        "activity_content_pending",
    )
    return {
        "kind": "activity",
        "attempt_id": execution["id"],
        "opportunity_id": source["id"],
        "completed_turns": 1,
    }
