"""Real third-source file/content generations restore independently without new turns."""

import hashlib
import io
import json
from dataclasses import replace
from uuid import uuid4
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from test_autonomous_admission import activity_case as activity_case
from test_autonomous_backup import backup_case as backup_case
from test_autonomous_backup import capture
from test_autonomous_execution import execution as execution
from test_autonomous_execution import requests
from test_native_reply_execution import native_reply_case as native_reply_case
from test_public_works import content
from test_reply_readiness import preparation as preparation
from test_work_process import fake_units as fake_units

from milo_home.app import create_app
from milo_home.automatic_services import service_database_matches
from milo_home.autonomous_files import read_files
from milo_home.autonomous_services import AutonomousServices
from milo_home.config import PublicAssetSettings, WorkAttachmentSettings
from milo_home.database import Database
from milo_home.execution_budget import ExecutionBudget
from milo_home.maintenance_backup import preflight_backup
from milo_home.maintenance_policy import BackupPolicy
from milo_home.maintenance_summary import directory_fact
from milo_home.paired_backup import rehearse_generation, verified_generation
from milo_home.paired_file_components import source_file_index
from milo_home.public_asset_store import PublicAssetStore
from milo_home.public_works import PublicWorks
from milo_home.work_attachment_store import AttachmentStore
from milo_home.workspace_archive_files import json_bytes

pytestmark = pytest.mark.parametrize("native_reply_case", [str(uuid4())], indirect=True)
BUDGET = 64 * 1024 * 1024


@pytest.fixture
def files_case(backup_case):
    execution, root, _, _ = backup_case
    case, worker, policy, _ = execution
    for name in ("private-store", "public-store"):
        (root / name).mkdir(mode=0o700)
    private = AttachmentStore(root / "private-store", max_bytes=1024, namespace="activities")
    public = PublicAssetStore(root / "public-store", max_bytes=1024)
    worker.file_store = private
    worker.public_store = public
    policy.set_access(case[0][0][1], True)
    AutonomousServices(worker.runtime.database, worker.runtime.clock).configure(
        worker.runtime, "synthetic-activity.timer", enabled=True
    )
    return backup_case, private, public


def capture_files(case, private, public):
    # Workspace originals are separately classified; only declared sealed IDs are delivery files.
    workspace = case[3]
    include = [p.relative_to(workspace).as_posix() for p in workspace.glob("activities/*/*/*")]
    return capture(case, include=include, attachment_store=private, public_asset_store=public)


def restored_client(client, output):
    settings = replace(
        client.app.state.settings,
        database=output / "business.sqlite3",
        work_attachments=WorkAttachmentSettings(output / "attachments", 1024),
        public_assets=PublicAssetSettings(output / "public-assets", 1024),
    )
    return TestClient(
        create_app(settings),
        base_url=str(client.base_url),
        cookies=client.cookies,
        headers=dict(client.headers),
    )


def verify_downloads(client, attempt_id, expected):
    base = f"/api/activity-attempts/{attempt_id}/files"
    files = client.get(base).json()["files"]
    assert len(files) == len(expected) == 2
    for item in files:
        response = client.get(base + f"/{item['id']}/download")
        assert response.status_code == 200 and response.content == expected[item["filename"]]
    for selected in (None, [files[0]["id"]]):
        response = client.post(base + "/archive", json={"file_ids": selected})
        assert response.status_code == 200
        with ZipFile(io.BytesIO(response.content)) as zipped:
            names = (
                expected
                if selected is None
                else {files[0]["filename"]: expected[files[0]["filename"]]}
            )
            assert {name: zipped.read(name) for name in zipped.namelist()} == names


@pytest.mark.parametrize("activity_case", ["publish"], indirect=True)
def test_nonempty_activity_files_draft_and_public_snapshot_restore_without_execution(
    files_case, client
):
    case, private, public = files_case
    execution, root, home, workspace = case
    peer, worker, _, source = execution
    peer[3][0] = "files_public"
    report = worker.run(source, 60)
    assert report["outcome"] == "completed"
    owner = peer[0][0][1]
    items = read_files(worker.runtime.database, owner, report["attempt_id"])["files"]
    expected = {item["filename"]: private.read(report["attempt_id"], item) for item in items}
    service = PublicWorks(worker.runtime.database, store=public)
    current = service.list_works()["works"][0]
    published = service.get(current["id"])
    revised = service.revise(current["id"], content(body="仍是私密的新稿"), 2)
    assert revised["latest_revision"] == 2 and revised["published_revision"] == 1
    recorded = requests(execution)
    captured = capture_files(case, private, public)
    manifest = json.loads((root / "archive/manifest.json").read_bytes())
    private_names = [n for n in manifest["artifacts"] if n.startswith("attachments/")]
    assert len(private_names) == 2 and all("/activities/" in name for name in private_names)
    # Recovery cannot depend on any original byte source remaining at its old path.
    for path in (home, workspace, private.root, public.root):
        path.rename(root / ("original-" + path.name + "-away"))
    output = root / "restored"
    restored = rehearse_generation(root / "archive", output, captured["manifest_sha256"])
    assert restored["activity_files_restored"] == restored["public_assets_restored"] == 2
    assert not restored["automatic_resume"] and not restored["execution_binding_verified"]
    with restored_client(client, output) as web:
        verify_downloads(web, report["attempt_id"], expected)
        assert web.get(f"/api/works/{current['id']}").json() == published
        for item in published["files"]:
            response = web.get(item["download_url"])
            assert response.status_code == 200
            assert hashlib.sha256(response.content).hexdigest() == item["sha256"]
        assert web.app.state.public_works.show(current["id"]) == revised
        with web.app.state.database.snapshot() as connection:
            service_row = connection.execute("SELECT * FROM autonomous_service").fetchone()
            assert service_row["enabled"] and not service_database_matches(connection, service_row)
        budget = ExecutionBudget(web.app.state.database, worker.runtime.clock).view()
        assert budget["held_or_charged_launches"] == 1
    assert requests(execution) == recorded


def test_pending_sealed_copies_restore_without_inventing_sql_index(files_case):
    case, private, public = files_case
    execution, root, _, _ = case
    peer, worker, _, source = execution
    peer[3][0] = "files"
    with worker.runtime.database.connect(write=True) as connection:
        connection.execute(
            "CREATE TRIGGER fail_file_index BEFORE INSERT ON autonomous_files "
            "BEGIN SELECT RAISE(ABORT,'synthetic index failure'); END"
        )
    report = worker.run(source, 60)
    assert report["outcome"] == "completed"
    with worker.runtime.database.connect(write=True) as connection:
        connection.execute("DROP TRIGGER fail_file_index")
    indexed, pending = source_file_index(worker.runtime.database, private, BUDGET, activities=True)
    assert len(indexed) == len(pending) == 2
    expected = {item["id"]: private.read(report["attempt_id"], item) for item in pending}
    recorded = requests(execution)
    captured = capture_files(case, private, public)
    private.root.rename(root / "original-private-away")
    result = rehearse_generation(root / "archive", root / "restored", captured["manifest_sha256"])
    assert result["activity_recovery_files_restored"] == 2
    database = Database(root / "restored/business.sqlite3")
    with database.snapshot() as connection:
        assert connection.execute("SELECT count(*) FROM autonomous_files").fetchone()[0] == 0
        assert connection.execute("SELECT count(*) FROM autonomous_file_batches").fetchone()[0] == 0
    restored = AttachmentStore(
        root / "restored/attachments", max_bytes=1024, namespace="activities"
    )
    assert {item["id"]: restored.read(report["attempt_id"], item) for item in pending} == expected
    assert requests(execution) == recorded and not result["automatic_resume"]
    # A trusted manifest cannot reinterpret an undeclared ID as a recoverable sealed copy.
    path = root / "archive/manifest.json"
    manifest = json.loads(path.read_bytes())
    manifest["activity_recovery_files"][0]["id"] = str(uuid4())
    data = json_bytes(manifest)
    path.write_bytes(data)
    with pytest.raises(ValueError, match="original explicit selections"):
        verified_generation(root / "archive", hashlib.sha256(data).hexdigest(), BUDGET)


def test_activity_capacity_joins_existing_preflight_and_refuses_damaged_bytes(files_case):
    case, private, public = files_case
    execution, root, home, workspace = case
    peer, worker, _, source = execution
    peer[3][0] = "files"
    attempt = worker.run(source, 60)["attempt_id"]
    items, _ = source_file_index(worker.runtime.database, private, BUDGET, activities=True)
    used = sum(item["size_bytes"] for item in items)
    assert directory_fact("attachments", private.root, limit=1024).used_bytes == used
    include = tuple(p.relative_to(workspace).as_posix() for p in workspace.glob("activities/*/*/*"))
    policy = BackupPolicy(BUDGET, include=include)
    kwargs = dict(attachment_store=private, public_asset_store=public)
    preflight = preflight_backup(
        worker.runtime.database, home, workspace, root / "archive", policy, **kwargs
    )
    assert preflight["ready"]
    with pytest.raises(ValueError, match="archive budget"):
        source_file_index(worker.runtime.database, private, used - 1, activities=True)
    selected = private.root / "activities" / attempt / items[0]["id"]
    selected.chmod(0o600)
    selected.write_bytes(b"changed")
    selected.chmod(0o400)
    with pytest.raises(ValueError):
        capture_files(case, private, public)
    assert (root / "archive/INCOMPLETE").exists()
    assert not (root / "archive/manifest.json").exists()
