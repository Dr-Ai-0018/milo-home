"""Validate recovery scope and immutable policy/evidence during doctor and restore."""

from .native_failure import FailureEvidence
from .native_network_policy import NetworkPolicy

TRIGGERS = {
    "native_network_policy_immutable_update",
    "native_network_policy_immutable_delete",
    "execution_failure_immutable_update",
    "execution_failure_immutable_delete",
    "reply_recovery_scope_insert",
    "reply_recovery_scope_update",
    "reply_recovery_no_delete",
}


def recovery_constraints_ok(connection):
    present = {
        r[0] for r in connection.execute("SELECT name FROM sqlite_master WHERE type='trigger'")
    }
    if not TRIGGERS.issubset(present):
        return False
    try:
        for row in connection.execute("SELECT * FROM native_network_policies"):
            policy = NetworkPolicy.model_validate_json(row["body"])
            if (
                any(
                    row[key] != getattr(policy, key)
                    for key in ("binding_id", "revision", "owner_id", "fingerprint", "created_at")
                )
                or policy.digest != row["digest"]
                or policy.encoded() != row["body"]
            ):
                return False
            binding = connection.execute(
                "SELECT s.owner_id,b.fingerprint FROM work_runtime_bindings b "
                "JOIN work_sessions s ON s.id=b.session_id WHERE b.binding_id=?",
                (policy.binding_id,),
            ).fetchone()
            if binding is None or tuple(binding) != (policy.owner_id, policy.fingerprint):
                return False
        for row in connection.execute("SELECT * FROM execution_failures"):
            facts = FailureEvidence.model_validate_json(row["evidence"])
            if facts.category != row["category"]:
                return False
    except ValueError:
        return False
    invalid = connection.execute(
        "SELECT 1 FROM reply_recovery_admissions a "
        "JOIN reply_run_scopes s ON s.run_id=a.original_run_id "
        "JOIN execution_failures f ON f.id=a.failure_id "
        "WHERE s.owner_id!=a.owner_id OR f.owner_id!=a.owner_id OR f.kind!='reply' "
        "OR f.source_id!=a.original_run_id UNION ALL "
        "SELECT 1 FROM reply_recovery_admissions a JOIN runs r ON r.id=a.original_run_id "
        "JOIN runs n ON n.id=a.successor_run_id JOIN reply_run_scopes s ON s.run_id=n.id "
        "WHERE n.conversation_id!=r.conversation_id OR s.owner_id!=a.owner_id UNION ALL "
        "SELECT 1 FROM execution_dependency_health h JOIN execution_failures f "
        "ON f.id=h.last_failure_id WHERE f.owner_id!=h.owner_id OR f.dependency!=h.dependency "
        "LIMIT 1"
    ).fetchone()
    return invalid is None
