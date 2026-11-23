"""Actual activity worker handoff and private HTTP downloads, using a synthetic peer."""

import hashlib
import io
from uuid import uuid4
from zipfile import ZipFile

import pytest
from test_autonomous_admission import activity_case as activity_case
from test_autonomous_execution import execution as execution
from test_autonomous_execution import requests
from test_native_reply_execution import native_reply_case as native_reply_case
from test_reply_readiness import preparation as preparation
from test_work_process import fake_units as fake_units

from milo_home.autonomous_files import seal_files
from milo_home.autonomous_recovery import recover_activity
from milo_home.execution_lock import execution_lock
from milo_home.work_attachment_store import AttachmentStore


@pytest.fixture
def delivered(execution, client, tmp_path):
    case, worker, policy, source = execution
    case[3][0] = "files"
    root = tmp_path / "private-files"
    root.mkdir(mode=0o700)
    store = AttachmentStore(root, max_bytes=1024, namespace="activities")
    worker.file_store = store
    client.app.state.autonomous_file_store = store
    owner = case[0][0][1]
    policy.set_access(owner, True)
    return execution, client, store, owner


def test_real_worker_single_selected_and_all_zip_are_exact_immutable_and_independent(delivered):
    execution, client, store, owner = delivered
    _, worker, policy, source = execution
    report = worker.run(source, 60)
    assert report["outcome"] == "completed"
    base = f"/api/activity-attempts/{report['attempt_id']}"
    page = client.get(base + "/files").json()
    assert page["state"] == "available" and len(page["files"]) == 2
    items = page["files"]
    originals = {}
    handoff = worker.runtime.journal.binding().cwd / "activities" / source / "handoff"
    for item in items:
        original = handoff / item["filename"]
        originals[item["filename"]] = original.read_bytes()
        original.write_bytes(b"changed original")
        response = client.get(base + f"/files/{item['id']}/download")
        assert response.status_code == 200
        assert response.content == originals[item["filename"]]
        assert hashlib.sha256(response.content).hexdigest() == item["sha256"]
    for selection in (None, [items[0]["id"]]):
        response = client.post(base + "/files/archive", json={"file_ids": selection})
        assert response.status_code == 200
        with ZipFile(io.BytesIO(response.content)) as zipped:
            expected = (
                originals
                if selection is None
                else {items[0]["filename"]: originals[items[0]["filename"]]}
            )
            assert {name: zipped.read(name) for name in zipped.namelist()} == expected
    assert client.get(base + f"/files/{uuid4()}/download").status_code == 404
    assert (
        client.post(base + "/files/archive", json={"file_ids": [str(uuid4())]}).status_code == 404
    )
    # File failure stays local, leaving the original receipt readable.
    (store.root / "activities" / report["attempt_id"] / items[0]["id"]).unlink()
    assert client.get(base + f"/files/{items[0]['id']}/download").status_code == 503
    assert client.get(base + "/receipt").json()["state"] == "available"
    policy.set_access(owner, False)
    for suffix in ("/files", f"/files/{items[1]['id']}/download", "/receipt"):
        assert client.get(base + suffix).status_code == 403
    assert client.post(base + "/files/archive", json={"file_ids": None}).status_code == 403


def test_index_failure_recovers_original_sealed_bytes_without_credential_or_model(delivered):
    execution, client, store, _ = delivered
    _, worker, _, source = execution
    with worker.runtime.database.connect(write=True) as connection:
        connection.execute(
            "CREATE TRIGGER fail_file_index BEFORE INSERT ON autonomous_files "
            "BEGIN SELECT RAISE(ABORT,'synthetic index failure'); END"
        )
    report = worker.run(source, 60)
    assert report["outcome"] == "completed"
    base = f"/api/activity-attempts/{report['attempt_id']}"
    assert client.get(base + "/receipt").json()["state"] == "available"
    assert client.get(base + "/files").json()["state"] == "unavailable"
    count = len(requests(execution))
    handoff = worker.runtime.journal.binding().cwd / "activities" / source / "handoff"
    for path in handoff.iterdir():
        path.write_bytes(b"changed after original sealing")
    with worker.runtime.database.connect(write=True) as connection:
        connection.execute("DROP TRIGGER fail_file_index")
    # The recovery entry has no credential parameter and sends no original/native input.
    recovered = recover_activity(worker.runtime, report["attempt_id"], file_store=store)
    assert recovered["outcome"] == "completed" and len(requests(execution)) == count
    assert client.get(base + "/files").json()["state"] == "available"
    assert client.get(base + "/files/archive").status_code == 405


def test_ownership_and_shared_capacity_do_not_create_a_second_free_store(delivered):
    execution, _, store, _ = delivered
    _, worker, _, source = execution
    task = AttachmentStore(store.root, max_bytes=store.max_bytes)
    data = b"x" * 1010
    task.seal(
        str(uuid4()),
        [
            (
                {
                    "id": str(uuid4()),
                    "size_bytes": len(data),
                    "sha256": hashlib.sha256(data).hexdigest(),
                },
                data,
            )
        ],
    )
    report = worker.run(source, 60)
    with worker.runtime.database.snapshot() as connection:
        assert connection.execute("SELECT count(*) FROM autonomous_files").fetchone()[0] == 0
        assert connection.execute("SELECT count(*) FROM autonomous_results").fetchone()[0] == 1
    assert report["outcome"] == "completed"
    with execution_lock(worker.runtime.database) as lease:
        with pytest.raises(ValueError, match="originally validated"):
            seal_files(worker.runtime, report["attempt_id"], store, lease=lease)
    # No private bytes were promoted under the task namespace.
    assert not (store.root / "tasks" / report["attempt_id"]).exists()


def test_prelaunch_directory_failure_is_known_and_does_not_strand_native_occupancy(delivered):
    execution, _, _, _ = delivered
    case, worker, _, source = execution
    existing = worker.runtime.journal.binding().cwd / "activities" / source
    existing.mkdir(parents=True)
    report = worker.run(source, 60)
    assert report["outcome"] == "failed" and report["turns"] == 0
    assert not case[2].exists() and not worker.runtime.journal.outstanding()
    with worker.runtime.database.snapshot() as connection:
        row = connection.execute("SELECT * FROM autonomous_attempts").fetchone()
        assert row["ended_at"] is not None and row["state"] == "failed"


@pytest.mark.parametrize("kind", ["symlink", "hardlink", "directory"])
def test_selected_source_rejects_unsafe_paths_without_scanning_workspace(
    delivered, monkeypatch, kind
):
    execution, client, store, _ = delivered
    _, worker, _, source = execution
    original_seal = store.seal

    def replace_before_snapshot(attempt_id, items):
        directory = worker.runtime.journal.binding().cwd / "activities" / source / "handoff"
        path = directory / "小成果.bin"
        path.unlink()
        outside = directory.parent / "private-original.bin"
        outside.write_bytes(b"\x00\x01synthetic\xff")
        if kind == "symlink":
            path.symlink_to(outside)
        elif kind == "hardlink":
            path.hardlink_to(outside)
        else:
            path.mkdir()
        return original_seal(attempt_id, items)

    monkeypatch.setattr(store, "seal", replace_before_snapshot)
    report = worker.run(source, 60)
    base = f"/api/activity-attempts/{report['attempt_id']}"
    assert client.get(base + "/files").json()["state"] == "unavailable"
    assert client.get(base + "/receipt").json()["state"] == "available"
