"""One actual native activity creates real private files and an explicit public snapshot."""

import hashlib

import pytest
from test_autonomous_admission import activity_case as activity_case
from test_autonomous_execution import execution as execution
from test_autonomous_execution import requests
from test_autonomous_files import delivered as delivered
from test_native_reply_execution import native_reply_case as native_reply_case
from test_reply_readiness import preparation as preparation
from test_work_process import fake_units as fake_units

from milo_home.autonomous_delivery_integrity import (
    autonomous_content_constraints_ok,
    autonomous_delivery_constraints_ok,
)
from milo_home.autonomous_recovery import recover_activity
from milo_home.public_asset_store import PublicAssetStore
from milo_home.public_works import PublicWorks


@pytest.mark.parametrize("activity_case", ["publish"], indirect=True)
def test_actual_worker_publishes_only_whitelisted_copies_and_recovery_does_not_revive(
    delivered, tmp_path
):
    execution, client, private, _ = delivered
    case, worker, _, source = execution
    case[3][0] = "files_public"
    root = tmp_path / "public-assets"
    root.mkdir(mode=0o700)
    public = PublicAssetStore(root, max_bytes=1024)
    worker.public_store = public
    client.app.state.public_asset_store = public
    client.app.state.public_works = PublicWorks(worker.runtime.database, store=public)
    report = worker.run(source, 60)
    assert report["outcome"] == "completed"
    base = f"/api/activity-attempts/{report['attempt_id']}"
    private_files = client.get(base + "/files").json()["files"]
    links = client.get(base + "/publications").json()["publications"]
    assert [link["state"] for link in links] == ["published", "published"]
    identity = links[0]["content_id"]
    work = client.get(f"/api/works/{identity}").json()
    assert work["revision"] == 1 and len(work["files"]) == 2
    expected = {item["filename"]: item for item in private_files}
    for item in work["files"]:
        response = client.get(item["download_url"])
        assert response.status_code == 200
        assert hashlib.sha256(response.content).hexdigest() == expected[item["filename"]]["sha256"]
        assert item["id"] not in {f["id"] for f in private_files}
    with worker.runtime.database.snapshot() as connection:
        assert autonomous_delivery_constraints_ok(connection)
        assert autonomous_content_constraints_ok(connection)
        assert connection.execute("SELECT count(*) FROM work_tasks").fetchone()[0] == 0
    client.app.state.public_works.withdraw(identity, 2)
    count = len(requests(execution))
    recover_activity(worker.runtime, report["attempt_id"], file_store=private, public_store=public)
    assert len(requests(execution)) == count
    assert client.get(f"/api/works/{identity}").status_code == 404
    for item in work["files"]:
        assert client.get(item["download_url"]).status_code == 404
    assert client.get(base + "/files").json()["state"] == "available"
    assert all(
        link["state"] == "withdrawn"
        for link in client.get(base + "/publications").json()["publications"]
    )
