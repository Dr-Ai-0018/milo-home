"""Reserve one actual source under the original host lease and common execution policy."""

import hashlib
import json
from uuid import UUID, uuid4

from .activity_billing_store import require_permit, reserve_permit
from .autonomous_content_context import content_context
from .autonomous_pending import pending_outputs
from .autonomous_services import require_service, service_scope
from .autonomous_storage import activity_row, conflict, missing, policy_row
from .autonomous_turn_result import CURRENT_RESULT_VERSION
from .codex_rpc import ProtocolError
from .errors import ApiError
from .execution_budget import held_budget_allows, reserve_budget
from .execution_control import execution_busy, working
from .shared_billing_permits import authorize as authorize_money
from .shared_billing_permits import reserve as reserve_money
from .work_attachment_source import owned_directories

AUTHORIZATION = ("enabled", "purpose", "workspace_id", "workspace_revision", "publication")


def opportunity_row(connection, identity):
    row = connection.execute(
        "SELECT * FROM autonomous_opportunities WHERE id=?", (identity,)
    ).fetchone()
    if row is None:
        raise missing()
    return row


def require_authorization(connection, opportunity, *, starting):
    current = policy_row(connection)
    original = connection.execute(
        "SELECT * FROM autonomous_policy_revisions WHERE revision=?",
        (opportunity["policy_revision"],),
    ).fetchone()
    if current is None or not current["enabled"]:
        raise ApiError(409, "activity_disabled", "自主活动尚未启用。")
    if any(current[key] != original[key] for key in AUTHORIZATION):
        raise ApiError(409, "activity_policy_changed", "活动授权已变化，请核对原安排。")
    if starting and current["starts_paused"]:
        raise ApiError(409, "activity_paused", "后续活动安排已暂停。")
    workspace = connection.execute(
        "SELECT * FROM workspaces WHERE id=? AND enabled=1", (current["workspace_id"],)
    ).fetchone()
    if workspace is None or workspace["revision"] != current["workspace_revision"]:
        raise ApiError(409, "activity_workspace_changed", "主工作区登记已变化，请先核对。")
    if opportunity["activity_id"] is not None:
        activity = activity_row(connection, opportunity["activity_id"])
        if (
            activity["revision"] != opportunity["activity_revision"]
            or activity["state"] != "planned"
        ):
            raise conflict()
    return current


def execution_row(connection, identity):
    row = connection.execute(
        "SELECT a.*,e.binding_id,e.fingerprint,e.native_policy_digest,e.native_thread_id,"
        "e.stream_id,e.unit_name,e.input_id,e.input_text,e.input_digest,e.authorized_at,"
        "e.request_id,e.accepted_turn_id,e.terminal,e.terminal_at,e.stop_confirmed_at,"
        "e.validated_result_digest,e.service_revision,e.result_version "
        "FROM autonomous_attempts a JOIN autonomous_execution e ON e.attempt_id=a.id WHERE a.id=?",
        (identity,),
    ).fetchone()
    if row is None:
        raise missing()
    return row


class AutonomousAdmission:
    def __init__(self, runtime, *, billing=None):
        self.runtime = runtime
        self.database = runtime.database
        self.clock = runtime.clock
        self.billing = billing
        self.money = None

    def reserve(self, identity, seconds, *, lease, service_revision=None, delivery=None):
        identity = str(UUID(identity))
        runtime, journal = self.runtime, self.runtime.journal
        runtime.verify_execution_rules()
        if journal.outstanding():
            raise ProtocolError("Previous native execution needs reconciliation")
        journal.require_capacity()
        with self.database.snapshot() as connection:
            opportunity = opportunity_row(connection, identity)
            policy = require_authorization(connection, opportunity, starting=True)
            expected = dict(policy)
        linked = runtime.check_activity_binding(
            policy["workspace_id"], policy["workspace_revision"], lease=lease
        )
        fingerprint = journal.fingerprint()
        native_policy_digest = runtime.native_policy.digest
        native_thread = runtime.conversation_binding().thread_id
        now = int(self.clock())
        with self.database.connect(write=True) as connection:
            opportunity = opportunity_row(connection, identity)
            policy = require_authorization(connection, opportunity, starting=True)
            if dict(policy) != expected:
                raise conflict()
            if service_revision is not None:
                self._service(
                    connection, policy, linked.binding_id, native_policy_digest, service_revision
                )
            if pending_outputs(connection, limit=1):
                raise ApiError(
                    409,
                    "activity_choice_pending",
                    "原活动决定或内容动作尚待补保存，不会开启下一轮。",
                )
            if opportunity["state"] != "scheduled":
                raise ApiError(
                    409, "activity_opportunity_taken", "这个机会已领取或收口，不会重发。"
                )
            if now < opportunity["created_at"]:
                raise ApiError(409, "execution_clock_rewind", "活动记录时钟需要核对。")
            if opportunity["due_at"] > now:
                raise ApiError(409, "activity_not_due", "尚未到这次安排的时间。")
            if execution_busy(connection):
                raise ApiError(409, "run_busy", "已有执行占用，请等待原执行收口。")
            if not working(connection, now):
                raise ApiError(409, "work_schedule_closed", "现在尚未到工作时段。")
            seconds = reserve_budget(connection, now, seconds, required=True)
            attempt_id, stream_id = str(uuid4()), uuid4().hex
            deadline = now + seconds
            activity = (
                dict(activity_row(connection, opportunity["activity_id"]))
                if opportunity["activity_id"] is not None
                else None
            )
            contents = content_context(connection, opportunity["activity_id"])
            prompt = self._input(
                opportunity, policy, activity, attempt_id, deadline, contents, delivery
            )
            connection.execute(
                "UPDATE autonomous_opportunities SET state='claimed',"
                "revision=revision+1,updated_at=? "
                "WHERE id=?",
                (now, identity),
            )
            connection.execute(
                "INSERT INTO autonomous_attempts "
                "(id,revision,opportunity_id,opportunity_revision,state,created_at,deadline_at) "
                "VALUES (?,1,?,?,'reserved',?,?)",
                (attempt_id, identity, opportunity["revision"] + 1, now, deadline),
            )
            connection.execute(
                "INSERT INTO autonomous_execution "
                "(attempt_id,binding_id,fingerprint,native_policy_digest,native_thread_id,stream_id,"
                "unit_name,input_id,input_text,input_digest,created_at,"
                "service_revision,result_version) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    attempt_id,
                    linked.binding_id,
                    fingerprint,
                    native_policy_digest,
                    native_thread,
                    stream_id,
                    "milo-activity-" + UUID(attempt_id).hex + ".service",
                    "activity_" + UUID(attempt_id).hex,
                    prompt,
                    hashlib.sha256(prompt.encode()).hexdigest(),
                    now,
                    service_revision,
                    CURRENT_RESULT_VERSION,
                ),
            )
            reserve_permit(connection, self.billing, attempt_id, now)
            reserve_money(connection, self.money, "activity", attempt_id, now)
            result = dict(execution_row(connection, attempt_id))
        runtime._identity(lease)
        return result

    @staticmethod
    def _input(opportunity, policy, activity, attempt_id, deadline, contents, delivery):
        context = {
            "kind": "autonomous_activity",
            "version": CURRENT_RESULT_VERSION,
            "attempt_id": attempt_id,
            "opportunity": {
                key: opportunity[key]
                for key in (
                    "id",
                    "revision",
                    "source",
                    "activity_id",
                    "activity_revision",
                    "due_at",
                )
            },
            "purpose": policy["purpose"],
            "deadline_at": deadline,
            "directories": owned_directories("activities", opportunity["id"]),
            "publication": json.loads(policy["publication"]),
            "saved_content": contents,
            "delivery": delivery or {"private_files": False, "public_assets": False},
            "activity": {
                key: activity[key] for key in ("id", "revision", "title", "summary", "description")
            }
            if activity
            else None,
        }
        return (
            "这是一项真实的自主活动机会，不是访客订单或来信。沿用当前原生对话与规则。\n"
            "在授权范围内自行选择做一点事情、继续已有想法、暂缓、搁置或休息；没有产出也正常。\n"
            "本轮只允许一次turn，保留原cwd，不代改回信或交办安排，不自行扩大权限。\n"
            "交回一份简明JSON结果；下一次时间可留空，明确填写时须晚于本轮结束。\n"
            "工作及交付目录见directories（相对原cwd），中间文件放work；仅明确选择handoff内的文件，"
            "给出文件id、单层文件名、确切字节数和SHA-256，不扫描其他目录。没有交付则files为空。\n"
            "delivery说明本入口的实际文件能力；未配置private_files时files留空，"
            "未配置public_assets时不提交带文件的作品草稿。\n"
            "内容动作只用独立公开副本；草稿、发表和撤下各给确切action_id、目标及预期版本，"
            "遵循publication授权，不提取私人往来。没有动作则actions为空。"
            "保存意向不等于动作已成功，执行后从实际关联核对。\n"
            "saved_content只列这项活动实际保存的副本；expected_version指条目版本（新建为0），"
            "revision指确切正文修订。publish/withdraw不带正文，file_ids必须是该修订的完整白名单。\n"
            + json.dumps(context, ensure_ascii=False, sort_keys=True)
        )

    def identity(self, attempt, *, lease):
        runtime = self.runtime
        runtime.verify_execution_rules()
        with self.database.snapshot() as connection:
            source = opportunity_row(connection, attempt["opportunity_id"])
            policy = connection.execute(
                "SELECT * FROM autonomous_policy_revisions WHERE revision=?",
                (source["policy_revision"],),
            ).fetchone()
        linked = runtime.check_activity_binding(
            policy["workspace_id"], policy["workspace_revision"], lease=lease
        )
        if (
            linked.binding_id != attempt["binding_id"]
            or linked.fingerprint != attempt["fingerprint"]
            or runtime.native_policy.digest != attempt["native_policy_digest"]
            or runtime.conversation_binding().thread_id != attempt["native_thread_id"]
        ):
            raise ProtocolError("Activity native identity changed")

    def checkpoint(self, attempt_id, *, lease, starting=False):
        with self.database.snapshot() as connection:
            attempt = dict(execution_row(connection, attempt_id))
        self.identity(attempt, lease=lease)
        now = int(self.clock())
        with self.database.connect(write=True) as connection:
            row = execution_row(connection, attempt_id)
            if row["state"] in {
                "completed",
                "failed",
                "cancelled",
                "timed_out",
                "needs_reconciliation",
            }:
                raise ApiError(409, "activity_not_active", "这次活动已结束或仍待核对。")
            reason = row["stop_reason"]
            if reason is None:
                try:
                    source = opportunity_row(connection, row["opportunity_id"])
                    require_authorization(connection, source, starting=starting)
                except ApiError:
                    reason = "policy_changed"
            if now < row["created_at"]:
                reason = "clock_rewind"
            elif now >= row["deadline_at"]:
                reason = "timed_out"
            elif not working(connection, now):
                reason = reason or "schedule_closed"
            elif not held_budget_allows(connection, now):
                reason = reason or "cancelled"
            if reason:
                connection.execute(
                    "UPDATE autonomous_attempts SET state=CASE WHEN started_at IS NULL "
                    "THEN 'reserved' ELSE 'stopping' END,revision=revision+1,"
                    "stop_requested_at=coalesce(stop_requested_at,?),"
                    "stop_reason=coalesce(stop_reason,?) "
                    "WHERE id=? AND state IN ('reserved','running')",
                    (now, reason, attempt_id),
                )
            row = dict(execution_row(connection, attempt_id))
        if row["stop_reason"]:
            raise ApiError(409, "activity_stop_requested", "本次活动已请求停止。")
        return row

    def authorize(self, attempt_id, input_id, *, lease):
        row = self.checkpoint(attempt_id, lease=lease, starting=True)
        if row["input_id"] != input_id or row["authorized_at"] is not None:
            return False
        self.runtime.journal.require_turn_capacity(row["stream_id"])
        now = int(self.clock())
        with self.database.connect(write=True) as connection:
            if not require_permit(connection, attempt_id, now):
                return False
            current = execution_row(connection, attempt_id)
            if current["state"] != "reserved" or current["stop_requested_at"] is not None:
                return False
            require_authorization(
                connection, opportunity_row(connection, current["opportunity_id"]), starting=True
            )
            if current["service_revision"] is not None:
                self._service(
                    connection,
                    policy_row(connection),
                    current["binding_id"],
                    current["native_policy_digest"],
                    current["service_revision"],
                )
            if (
                now >= current["deadline_at"]
                or not working(connection, now)
                or not held_budget_allows(connection, now)
            ):
                return False
            if not authorize_money(connection, "activity", attempt_id, now):
                return False
            changed = connection.execute(
                "UPDATE autonomous_execution SET authorized_at=? "
                "WHERE attempt_id=? AND authorized_at IS NULL",
                (now, attempt_id),
            ).rowcount
            if changed:
                connection.execute(
                    "UPDATE autonomous_billing_admissions SET authorized_at=? WHERE attempt_id=?",
                    (now, attempt_id),
                )
                connection.execute(
                    "UPDATE autonomous_attempts SET state='running',started_at=?,"
                    "revision=revision+1 WHERE id=?",
                    (now, attempt_id),
                )
            return changed == 1

    @staticmethod
    def _service(connection, policy, binding_id, digest, revision):
        service = require_service(connection, revision=revision, starting=True)
        if (
            not service_scope(service, policy)
            or service["binding_id"] != binding_id
            or service["native_policy_digest"] != digest
        ):
            raise ApiError(409, "activity_service_changed", "活动服务与原生身份不符。")
