"""Project original native outcome evidence into dependency health, without relaunching."""

from .execution_health import record_failure, record_success
from .native_failure import inspect_failure


def observe_outcome(runtime, config, kind, source_id, stream_id, *, succeeded, failure_code=None):
    if runtime.network_policy is None:
        return None
    if succeeded:
        record_success(runtime, config)
        return None
    snapshot = runtime.journal.stream_snapshot(stream_id)
    evidence = inspect_failure(
        snapshot, runtime.conversation_binding().thread_id, failure_code=failure_code
    )
    failure_id = record_failure(runtime, config, kind, source_id, evidence)
    return failure_id, evidence
