"""A saved v1 native request remains recoverable after v2 becomes the send default."""

from test_autonomous_admission import activity_case as activity_case
from test_autonomous_execution import execution as execution
from test_autonomous_execution import requests
from test_native_reply_execution import native_reply_case as native_reply_case
from test_reply_readiness import preparation as preparation
from test_work_process import fake_units as fake_units

import milo_home.autonomous_admission as admission_module
from milo_home.autonomous_recovery import recover_activity


def test_original_v1_turn_keeps_schema_digest_and_save_only_recovery(execution, monkeypatch):
    case, worker, _, source = execution
    with monkeypatch.context() as patch:
        patch.setattr(admission_module, "CURRENT_RESULT_VERSION", 1)
        report = worker.run(source, 60)
    assert report["outcome"] == "completed"
    before = len(requests(execution))
    case[0][0][-1].unlink()
    assert recover_activity(worker.runtime, report["attempt_id"])["outcome"] == "completed"
    assert len(requests(execution)) == before
    with worker.runtime.database.snapshot() as connection:
        execution = connection.execute("SELECT * FROM autonomous_execution").fetchone()
        result = connection.execute("SELECT * FROM autonomous_results").fetchone()
        assert execution["result_version"] == 1
        assert execution["validated_result_digest"] == result["result_digest"]
        assert '"version":1' in result["result"] and '"files"' not in result["result"]
