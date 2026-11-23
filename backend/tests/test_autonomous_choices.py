"""Apply synthetic sealed facts through real SQLite without another native turn."""

import hashlib
import json
import sqlite3
from pathlib import Path
from uuid import uuid4

import pytest
from test_autonomous_admission import activity_case as activity_case
from test_native_reply_execution import native_reply_case as native_reply_case
from test_reply_readiness import preparation as preparation
from test_work_process import fake_units as fake_units

from milo_home.autonomous_choices import AutonomousChoices
from milo_home.autonomous_inputs import AutonomousActivityInput, AutonomousPolicyInput
from milo_home.autonomous_models import AutonomousControlInput
from milo_home.autonomous_sources import AutonomousSources
from milo_home.autonomous_turn_result import AutonomousTurnResult
from milo_home.execution_lock import execution_lock

SAMPLE = Path(__file__).parents[2] / "examples/autonomous-turn-result.json"


@pytest.fixture
def sealed(activity_case, request):
    case, runtime, policy, source, admission = activity_case
    now = int(runtime.clock())
    if getattr(request, "param", None) == "existing":
        sources = AutonomousSources(runtime.database, runtime.clock)
        sources.cancel(source, 1)
        identity, source = str(uuid4()), str(uuid4())
        sources.create(
            identity,
            AutonomousActivityInput(title="原想法", summary="原摘要", description="原说明"),
        )
        sources.schedule(source, now, 1, activity_id=identity, activity_revision=1)
    with execution_lock(runtime.database) as lease:
        attempt = admission.reserve(source, 60, lease=lease)

    def save(**changes):
        result = AutonomousTurnResult.model_validate(json.loads(SAMPLE.read_text()) | changes)
        encoded = result.model_dump_json()
        digest = hashlib.sha256(encoded.encode()).hexdigest()
        with runtime.database.connect(write=True) as connection:
            connection.execute(
                "UPDATE autonomous_execution SET authorized_at=?,request_id=3,"
                "accepted_turn_id='synthetic-turn',terminal='completed',terminal_at=?,"
                "stop_confirmed_at=?,validated_result_digest=? WHERE attempt_id=?",
                (now, now, now, digest, attempt["id"]),
            )
            connection.execute(
                "UPDATE autonomous_attempts SET state='completed',started_at=?,ended_at=? "
                "WHERE id=?",
                (now, now, attempt["id"]),
            )
            connection.execute(
                "UPDATE autonomous_opportunities SET state='consumed' WHERE id=?", (source,)
            )
            connection.execute(
                "INSERT INTO autonomous_results VALUES (?,?,?,?,?)",
                (attempt["id"], encoded, digest, now, now),
            )
        return result

    return case, runtime, policy, source, attempt, save


def test_rest_without_next_time_closes_quietly_and_replay_only_returns_original_receipt(sealed):
    _, runtime, _, _, attempt, save = sealed
    save()
    choices = AutonomousChoices(runtime.database, runtime.clock)
    receipt = choices.apply(attempt["id"])
    assert receipt["state"] == "applied" and receipt["next_opportunity_id"] is None
    assert choices.apply(attempt["id"]) == receipt
    with runtime.database.snapshot() as connection:
        assert connection.execute("SELECT count(*) FROM autonomous_activities").fetchone()[0] == 0
        assert (
            connection.execute("SELECT count(*) FROM autonomous_opportunities").fetchone()[0] == 1
        )


def test_chosen_intention_and_late_future_are_real_once_and_cancel_never_reopens(sealed):
    case, runtime, _, _, attempt, save = sealed
    identity = str(uuid4())
    due = int(runtime.clock()) + 30
    save(
        choice="continue",
        next_check_at=due,
        intention={
            "id": identity,
            "title": "想做的小事",
            "summary": "实际自选",
            "description": "留到下次继续",
        },
    )
    case[0][1][0] += 60  # Apply after its due time: validate against original completion.
    choices = AutonomousChoices(runtime.database, runtime.clock)
    receipt = choices.apply(attempt["id"])
    sources = AutonomousSources(runtime.database, runtime.clock)
    sources.cancel(receipt["next_opportunity_id"], 1)
    assert choices.apply(attempt["id"]) == receipt
    with runtime.database.snapshot() as connection:
        activity = connection.execute("SELECT * FROM autonomous_activities").fetchone()
        assert activity["id"] == identity and activity["origin"] == "native_result"
        assert activity["origin_attempt_id"] == attempt["id"]
        next_ = connection.execute(
            "SELECT * FROM autonomous_opportunities WHERE origin_attempt_id=?", (attempt["id"],)
        ).fetchone()
        assert next_["due_at"] == due and next_["state"] == "cancelled"
        assert next_["activity_id"] == identity


def test_pause_preserves_result_and_future_but_policy_change_supersedes_late_result(sealed):
    case, runtime, policy, _, attempt, save = sealed
    save(next_check_at=int(runtime.clock()) + 60)
    owner = case[0][0][1]
    policy.set_access(owner, True)
    policy.control(owner, AutonomousControlInput(action="pause", expected_revision=1), str(uuid4()))
    receipt = AutonomousChoices(runtime.database, runtime.clock).apply(attempt["id"])
    assert receipt["state"] == "applied"
    with runtime.database.snapshot() as connection:
        next_ = connection.execute(
            "SELECT * FROM autonomous_opportunities WHERE id=?", (receipt["next_opportunity_id"],)
        ).fetchone()
        assert next_["policy_revision"] == 2 and next_["state"] == "scheduled"
    policy.configure(AutonomousPolicyInput(purpose="改为别的范围"), 2)
    assert AutonomousChoices(runtime.database, runtime.clock).apply(attempt["id"]) == receipt
    with runtime.database.snapshot() as connection:
        assert (
            connection.execute(
                "SELECT state FROM autonomous_opportunities WHERE id=?", (next_["id"],)
            ).fetchone()[0]
            == "cancelled"
        )


def test_changed_authorization_does_not_create_or_revive_late_choice(sealed):
    _, runtime, policy, _, attempt, save = sealed
    save(next_check_at=int(runtime.clock()) + 60)
    policy.configure(AutonomousPolicyInput(purpose="现在关闭"), 1)
    receipt = AutonomousChoices(runtime.database, runtime.clock).apply(attempt["id"])
    assert receipt["state"] == "superseded" and receipt["next_opportunity_id"] is None


@pytest.mark.parametrize("sealed", ["existing"], indirect=True)
def test_operator_revision_wins_over_late_result(sealed):
    _, runtime, _, source, attempt, save = sealed
    save(choice="continue", next_check_at=int(runtime.clock()) + 60)
    with runtime.database.snapshot() as connection:
        identity = connection.execute(
            "SELECT activity_id FROM autonomous_opportunities WHERE id=?",
            (source,),
        ).fetchone()[0]
    AutonomousSources(runtime.database, runtime.clock).revise(
        identity,
        AutonomousActivityInput(
            title="后来改过", summary="后来选择", description="现在搁下", state="set_aside"
        ),
        1,
    )
    assert (
        AutonomousChoices(runtime.database, runtime.clock).apply(attempt["id"])["state"]
        == "superseded"
    )
    with runtime.database.snapshot() as connection:
        row = connection.execute("SELECT * FROM autonomous_activities").fetchone()
        assert row["title"] == "后来改过" and row["state"] == "set_aside"
        assert (
            connection.execute(
                "SELECT count(*) FROM autonomous_opportunities WHERE state='scheduled'"
            ).fetchone()[0]
            == 0
        )


def test_application_failure_rolls_back_intention_and_future_together(sealed):
    _, runtime, _, _, attempt, save = sealed
    save(
        choice="continue",
        next_check_at=int(runtime.clock()) + 60,
        intention={
            "id": str(uuid4()),
            "title": "想法",
            "summary": "摘要",
            "description": "说明",
        },
    )
    with runtime.database.connect(write=True) as connection:
        connection.execute(
            "CREATE TRIGGER fail_application BEFORE INSERT ON autonomous_applications "
            "BEGIN SELECT RAISE(ABORT,'synthetic disk full'); END"
        )
    choices = AutonomousChoices(runtime.database, runtime.clock)
    with pytest.raises(sqlite3.IntegrityError):
        choices.apply(attempt["id"])
    with runtime.database.connect(write=True) as connection:
        assert connection.execute("SELECT count(*) FROM autonomous_activities").fetchone()[0] == 0
        assert (
            connection.execute("SELECT count(*) FROM autonomous_opportunities").fetchone()[0] == 1
        )
        connection.execute("DROP TRIGGER fail_application")
    assert choices.apply(attempt["id"])["state"] == "applied"


def test_operator_intention_collision_is_preserved(sealed):
    _, runtime, _, _, attempt, save = sealed
    identity = str(uuid4())
    content = {"title": "实际想法", "summary": "摘要", "description": "说明"}
    save(choice="continue", intention={"id": identity, **content})
    AutonomousSources(runtime.database, runtime.clock).create(
        identity, AutonomousActivityInput(**content)
    )
    assert (
        AutonomousChoices(runtime.database, runtime.clock).apply(attempt["id"])["state"]
        == "superseded"
    )
    with runtime.database.snapshot() as connection:
        assert (
            connection.execute("SELECT origin FROM autonomous_activities").fetchone()[0]
            == "operator"
        )
