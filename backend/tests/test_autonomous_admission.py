"""Real source reservation joins the existing native binding and shared budget."""

import sqlite3
from uuid import uuid4

import pytest
from test_execution_control import execution_case as execution_case
from test_native_reply_execution import native_reply_case as native_reply_case
from test_reply_readiness import preparation as preparation
from test_work_process import fake_units as fake_units
from test_work_tasks import work_case as work_case

from milo_home.autonomous_admission import AutonomousAdmission
from milo_home.autonomous_inputs import AutonomousFirstOpportunity, AutonomousPolicyInput
from milo_home.autonomous_policy import AutonomousPolicy
from milo_home.autonomous_sources import AutonomousSources
from milo_home.codex_config import NewawzConfig
from milo_home.errors import ApiError
from milo_home.execution_budget import ExecutionBudget, ExecutionPolicy
from milo_home.execution_control import ExecutionControl, execution_busy
from milo_home.execution_lock import execution_lock
from milo_home.messages import MessageService
from milo_home.runs import RunStore
from milo_home.work_access import WorkAccess
from milo_home.work_runtime import configured_native_runtime
from milo_home.work_tasks import WorkTasks


@pytest.fixture
def activity_case(native_reply_case, request):
    case, journal, *_ = native_reply_case
    database, owner, thread, schedule, directory, profile, key = case[0]
    now = case[1]
    runtime = configured_native_runtime(
        database, journal.path.parent, NewawzConfig.load(profile), clock=lambda: now[0]
    )
    linked = journal.business_binding()
    policy = AutonomousPolicy(database, runtime.clock)
    first = AutonomousFirstOpportunity(id=uuid4(), due_at=now[0])
    policy.configure(
        AutonomousPolicyInput(
            purpose="合成自由活动",
            enabled=True,
            workspace_id=linked.workspace_id,
            **(
                {
                    "publication": {
                        "mode": "publish_authorized",
                        "kinds": ["note", "work"],
                        "sources": ["activity_output"],
                    }
                }
                if getattr(request, "param", None) == "publish"
                else {}
            ),
        ),
        0,
        first=first,
    )
    return native_reply_case, runtime, policy, str(first.id), AutonomousAdmission(runtime)


def test_reservation_holds_one_common_turn_and_frozen_real_source_without_any_rpc(activity_case):
    case, runtime, _, source, admission = activity_case
    with execution_lock(runtime.database) as lease:
        attempt = admission.reserve(source, 3600, lease=lease)
        with pytest.raises(ApiError, match="activity_opportunity_taken"):
            admission.reserve(source, 3600, lease=lease)
    budget = ExecutionBudget(runtime.database, runtime.clock).view()
    assert budget["held_or_charged_launches"] == 1 and budget["remaining_launches"] == 199
    assert budget["held_or_charged_seconds"] == 3600
    assert attempt["opportunity_id"] == source and attempt["native_thread_id"] == "synthetic-main"
    assert attempt["started_at"] is None and attempt["authorized_at"] is None
    assert not case[2].exists() and not runtime.journal.outstanding()
    with runtime.database.snapshot() as connection:
        assert execution_busy(connection)
        assert connection.execute("SELECT count(*) FROM runs").fetchone()[0] == 0
        assert connection.execute("SELECT count(*) FROM work_tasks").fetchone()[0] == 0


@pytest.mark.parametrize("reason", ["paused", "schedule", "future", "budget"])
def test_normal_admission_block_preserves_source_and_does_not_reserve_or_spawn(
    activity_case, reason
):
    case, runtime, policy, source, admission = activity_case
    database = runtime.database
    now = case[0][1]
    if reason == "paused":
        from milo_home.autonomous_models import AutonomousControlInput

        owner = case[0][0][1]
        policy.set_access(owner, True)
        policy.control(
            owner, AutonomousControlInput(action="pause", expected_revision=1), str(uuid4())
        )
    elif reason == "schedule":
        case[0][0][3].pause(True)
    elif reason == "future":
        sources = AutonomousSources(database, runtime.clock)
        sources.cancel(source, 1)
        source = str(uuid4())
        sources.schedule(source, now[0] + 60, 1)
    else:
        ExecutionBudget(database, runtime.clock).configure(
            ExecutionPolicy(daily_launches=1, daily_seconds=None)
        )
        owner, thread = case[0][0][1:3]
        MessageService(database).post(owner, thread, "合成额度记录", str(uuid4()))
        runs = RunStore(database, runtime.clock)
        run_id = runs.queue(thread, 60)
        assert runs.authorize_launch(run_id)
        runs.finish_failed(run_id, "execution_failed")
    with execution_lock(database) as lease, pytest.raises(ApiError):
        admission.reserve(source, 3600, lease=lease)
    assert not case[2].exists()
    with database.snapshot() as connection:
        assert (
            connection.execute(
                "SELECT state FROM autonomous_opportunities WHERE id=?", (source,)
            ).fetchone()[0]
            == "scheduled"
        )
        assert connection.execute("SELECT count(*) FROM autonomous_execution").fetchone()[0] == 0


def test_activity_authority_does_not_depend_on_old_desk_grant(activity_case):
    case, runtime, _, source, admission = activity_case
    owner = case[0][0][1]
    WorkAccess(runtime.database, runtime.clock).revoke(owner)
    with execution_lock(runtime.database) as lease:
        assert admission.reserve(source, 60, lease=lease)["state"] == "reserved"


def test_activity_reservation_blocks_old_entries_in_both_python_and_sql(activity_case):
    case, runtime, _, source, admission = activity_case
    database, owner, thread, *_ = case[0][0]
    tasks = WorkTasks(database, runtime.clock)
    session = runtime.journal.business_binding().session_id
    task, _ = tasks.create(owner, session, "合成交办", str(uuid4()))
    MessageService(database).post(owner, thread, "合成回信候选", str(uuid4()))
    with execution_lock(database) as lease:
        admission.reserve(source, 60, lease=lease)
    with pytest.raises(ApiError, match="run_busy"):
        ExecutionControl(database, runtime.clock).reserve(owner, task["id"], 60)
    with pytest.raises(ApiError):
        RunStore(database, runtime.clock).queue(thread, 60)
    with database.connect(write=True) as connection:
        with pytest.raises(sqlite3.IntegrityError, match="Activity already occupied"):
            connection.execute(
                "INSERT INTO execution_windows VALUES (?,?,?,?,?,'held',NULL,NULL)",
                (
                    str(uuid4()),
                    task["id"],
                    "synthetic-work",
                    int(runtime.clock()),
                    int(runtime.clock()) + 60,
                ),
            )
        with pytest.raises(sqlite3.IntegrityError, match="Activity already occupied"):
            connection.execute(
                "INSERT INTO work_main_creations "
                "(id,session_id,choice_digest,owner_revision,workspace_revision,"
                "created_at,deadline_at,state) "
                "VALUES (?,?,?,?,?,?,?,'held')",
                (
                    str(uuid4()),
                    session,
                    "a" * 64,
                    1,
                    1,
                    int(runtime.clock()),
                    int(runtime.clock()) + 60,
                ),
            )


def test_original_opportunity_authorizes_at_most_one_native_turn(activity_case):
    _, runtime, _, source, admission = activity_case
    with execution_lock(runtime.database) as lease:
        attempt = admission.reserve(source, 60, lease=lease)
        runtime.journal.open_stream(
            attempt["unit_name"],
            stream=attempt["stream_id"],
            binding=runtime.journal.business_binding(),
        )
        assert not admission.authorize(attempt["id"], "wrong-input", lease=lease)
        assert admission.authorize(attempt["id"], attempt["input_id"], lease=lease)
        assert not admission.authorize(attempt["id"], attempt["input_id"], lease=lease)
    assert ExecutionBudget(runtime.database, runtime.clock).view()["held_or_charged_launches"] == 1


@pytest.mark.parametrize("kind", ["reply", "work"])
def test_existing_sources_block_activity_in_both_python_and_sql(activity_case, kind):
    case, runtime, _, source, admission = activity_case
    database, owner, thread, *_ = case[0][0]
    session = runtime.journal.business_binding().session_id
    tasks = WorkTasks(database, runtime.clock)
    task, _ = tasks.create(owner, session, "合成交办", str(uuid4()))
    if kind == "reply":
        MessageService(database).post(owner, thread, "合成旧来源", str(uuid4()))
        RunStore(database, runtime.clock).queue(thread, 60)
    elif kind == "work":
        ExecutionControl(database, runtime.clock).reserve(owner, task["id"], 60)
    with execution_lock(database) as lease, pytest.raises(ApiError, match="run_busy"):
        admission.reserve(source, 60, lease=lease)
    with database.connect(write=True) as connection:
        connection.execute(
            "UPDATE autonomous_opportunities SET state='claimed' WHERE id=?", (source,)
        )
        with pytest.raises(sqlite3.IntegrityError, match="Execution already occupied"):
            connection.execute(
                "INSERT INTO autonomous_attempts "
                "(id,revision,opportunity_id,opportunity_revision,state,created_at,deadline_at) "
                "VALUES (?,1,?,1,'reserved',?,?)",
                (str(uuid4()), source, int(runtime.clock()), int(runtime.clock()) + 60),
            )


def test_pending_main_creation_blocks_activity_before_a_native_main_is_bound(execution_case):
    work, _, _, now = execution_case
    database, _, _, workspace, *_ = work
    source = str(uuid4())
    policy = AutonomousPolicy(database, lambda: now[0])
    policy.configure(
        AutonomousPolicyInput(purpose="合成活动", enabled=True, workspace_id=workspace),
        0,
        first=AutonomousFirstOpportunity(id=source, due_at=now[0]),
    )
    with database.connect(write=True) as connection:
        connection.execute(
            "INSERT INTO work_main_creations "
            "(id,session_id,choice_digest,owner_revision,workspace_revision,"
            "created_at,deadline_at,state) VALUES (?,?,?,?,?,?,?,'held')",
            (str(uuid4()), work[-1]["id"], "b" * 64, 1, 1, now[0], now[0] + 60),
        )
        assert execution_busy(connection)
        connection.execute(
            "UPDATE autonomous_opportunities SET state='claimed' WHERE id=?", (source,)
        )
        with pytest.raises(sqlite3.IntegrityError, match="Execution already occupied"):
            connection.execute(
                "INSERT INTO autonomous_attempts "
                "(id,revision,opportunity_id,opportunity_revision,state,created_at,deadline_at) "
                "VALUES (?,1,?,1,'reserved',?,?)",
                (str(uuid4()), source, now[0], now[0] + 60),
            )
