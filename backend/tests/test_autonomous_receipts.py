"""Actual private HTTP receipts from original sealed execution facts."""

import pytest
from test_autonomous_admission import activity_case as activity_case
from test_autonomous_choices import sealed as sealed
from test_native_reply_execution import native_reply_case as native_reply_case
from test_reply_readiness import preparation as preparation
from test_work_process import fake_units as fake_units

from milo_home.autonomous_results import read_receipt
from milo_home.errors import ApiError


def test_original_receipt_is_independent_of_goal_completion_and_desk(sealed):
    case, runtime, policy, _, attempt, save = sealed
    owner = case[0][0][1]
    policy.set_access(owner, True)
    save(goal_completed=False, choice="finish", receipt="本轮收好，目标还没做完。")
    receipt = read_receipt(runtime.database, owner, attempt["id"])
    assert receipt["state"] == "available" and receipt["goal_completed"] is False
    assert receipt["choice"] == "finish" and receipt["text"] == "本轮收好，目标还没做完。"
    policy.set_access(owner, False)
    with pytest.raises(ApiError, match="activity_access_denied"):
        read_receipt(runtime.database, owner, attempt["id"])


def test_actual_http_receipt_does_not_fabricate_or_hide_corrupt_facts(sealed, client):
    case, runtime, policy, _, attempt, save = sealed
    owner = case[0][0][1]
    policy.set_access(owner, True)
    url = f"/api/activity-attempts/{attempt['id']}/receipt"
    response = client.get(url)
    assert response.status_code == 200 and response.json()["state"] == "pending"
    save()
    assert client.get(url).json()["choice"] == "rest"
    with runtime.database.connect(write=True) as connection:
        connection.execute("DROP TRIGGER autonomous_execution_no_replay")
        # Corrupt original validation evidence, not a fabricated second model output.
        connection.execute(
            "UPDATE autonomous_execution SET validated_result_digest=? WHERE attempt_id=?",
            ("0" * 64, attempt["id"]),
        )
    assert client.get(url).status_code == 503
    policy.set_access(owner, False)
    assert client.get(url).status_code == 403
    client.cookies.clear()
    assert client.get(url).status_code == 401
