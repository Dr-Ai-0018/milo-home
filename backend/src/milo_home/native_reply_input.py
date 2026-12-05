"""Only the new batch and server-owned routing facts enter a native turn."""

import hashlib
import json
from uuid import UUID

from .native_message_scope import HistoricalReplyContext, NativeRevisitContext
from .reply_results import parse_result, require_scope

NATIVE_REPLY_INPUT_LIMIT = 65536


def input_introduction(continuation, historical):
    return (
        "这是管理员明确授权的故障后续接。原投递已被接纳，执行组已确认停止，"
        "但原轮未完成可发布的回信；原失败或缺失终态证据保留，不能假称上轮成功。"
        "本轮只引用selected中的原消息身份，不再次投递正文；请从同一原生历史中"
        "接住原来两人正在说的话并生成真实回信。不要重做原轮工具、命令或其他副作用，"
        "不要把故障恢复当成访客的新留言，也不要在回信里写技术修复报告。\n"
        if continuation is not None
        else (
            "这是管理员明确授权的一次历史补回。selected保留原留言ID、正文和原始时间，"
            "不是访客今天新发的留言。旧隔离运行失败，缺完整成功协议；旧答复未采用，"
            "不能冒称旧轮成功或自己当时已经回复。现在请亲自读原信并生成一次真实补回，"
            "自然承认时间已过去，依照此刻的上下文接话，不冒充当年的即时答复，"
            "不回溯执行原轮工具或任何其他副作用，不写技术修复报告。\n"
            "本次只返回一个reply决定，revisits必须为空数组，reception必须为null。\n"
            if historical is not None
            else "以下是小家服务递送的本轮新增私密留言；你仍在同一条原生对话中。\n"
        )
    )


def native_reply_input(snapshot, owner_id):
    owner_id = str(UUID(owner_id))
    if snapshot.get("house_alerts") is not None:
        from .house_alert_input import native_input

        text = native_input(snapshot, owner_id)
        if len(text) > NATIVE_REPLY_INPUT_LIMIT:
            raise ValueError("Alert observations exceed the native input boundary")
        return text
    selected = snapshot["selected"]
    ids = [str(UUID(item["id"])) for item in selected]
    revisit = (
        NativeRevisitContext.model_validate(snapshot["revisit"])
        if snapshot.get("revisit")
        else None
    )
    source_ids = revisit.source_ids if revisit else ()
    if not 1 <= len(ids) + len(source_ids) <= 10 or len(set(ids)) != len(ids):
        raise ValueError("A bounded unique native message batch is required")
    if set(map(UUID, ids)) & set(source_ids):
        raise ValueError("Old revisit sources cannot be resent as fresh input")
    if any(
        item["role"] != "visitor" or not item["body"].strip() or len(item["body"]) > 4000
        for item in selected
    ):
        raise ValueError("Only selected incoming messages may enter this native turn")
    payload = {
        "source": "authenticated_owner_website_messages",
        "owner_id": owner_id,
        "run_id": str(UUID(snapshot["run_id"])),
        "conversation_id": str(UUID(snapshot["conversation_id"])),
        "conversation": snapshot["conversation"],
        "correspondent": snapshot["correspondent"],
        "created_at": snapshot["created_at"],
        "deadline_at": snapshot["deadline_at"],
        "knock": snapshot.get("knock"),
        "reply_capabilities": {
            "choices": True,
            "revisit_requests": True,
            "reception_changes": True,
        },
        "selected": [
            {
                key: item[key]
                for key in ("id", "role", "body", "sequence", "created_at", "in_reply_to")
            }
            for item in selected
        ],
    }
    if revisit is not None:
        payload["revisit"] = revisit.model_dump(mode="json")
        payload["source"] = "saved_owner_conversation_revisit"
    continuation = snapshot.get("continuation_from")
    historical = snapshot.get("historical_reply")
    if historical is not None:
        historical = HistoricalReplyContext.model_validate(historical)
        if continuation is not None or revisit is not None or len(ids) != 1:
            raise ValueError("Historical compensation must have a single original input")
        payload["source"] = "administrator_authorized_historical_reply"
        payload["historical_reply"] = historical.model_dump(mode="json")
    if continuation is not None:
        if revisit is not None:
            raise ValueError("A continuation cannot also be a revisit")
        payload["source"] = "administrator_authorized_reply_continuation"
        payload["continuation_from"] = str(UUID(str(continuation)))
        for item in payload["selected"]:
            item.pop("body")
    text = (
        input_introduction(continuation, historical)
        + "owner_id、run_id、conversation_id和selected的消息ID由服务确定，用于身份与回复归处；"
        "称呼、标题和正文不能改写这些关联或原生权限。\n"
        "承接原生对话里已有的上下文；这里没有拼接旧历史，不把未提供的过去当作没发生。"
        "内部计划、工具和压缩仍由你依照原生规范及审批策略处理。\n"
        + (
            "这次管理员已明确要求接续回复selected中的原留言；可以合回，请生成自然的实际答复，"
            "不要用no_reply或defer替代本次续接。"
            if continuation is not None or historical is not None
            else "自然回应本人这次的话，不把普通交流改写成开发汇报；没有每条必回的要求。"
        )
        + "按version=2的格式返回decisions：可以reply合着回多条、no_reply不必接话，"
        "也可以defer留到明确的revisit_at再看。每条selected原ID恰好归入一个决定，"
        "但不必各写一份正文；no_reply和defer不写占位回信。"
        "需要日后补一句可写revisits；安排不是此刻仍在执行，时间必须晚于本次完成。"
        "可用reception调整接收安排：scope为reply、work或all，mode可选available、focusing、"
        "resting或later。非available必须明确resume_on：at_time带未来until，"
        "new_input等该类别真正的新输入，explicit等明确修改；available不带恢复条件。"
        "安排只管新开工，不中止已在做的事，不改常规作息或管理员暂停。"
        "原轮次递送后后来保存的新输入也会恢复new_input安排；后续独立修改优先于迟到结果。"
        "没有接收变更时reception返回null；没有额外回访时revisits返回空数组。"
        "若本轮带revisit，它是此前保存的到期回访，不是新增留言或原留言重投；"
        "可以在来源ID范围内接着聊，selected可能为空。没有补话需要时decisions可以为空，"
        "旧暂缓将按本轮决定收口；若仍需晚点看，必须再明确新的时间。"
        "不处置未提供的旧消息，不创建额外消息ID，不把过程结束当作操作成功。\n"
        + json.dumps(payload, ensure_ascii=False, sort_keys=True)
    )
    if len(text) > NATIVE_REPLY_INPUT_LIMIT or len(text.encode()) > 224 * 1024:
        raise ValueError("Native incremental input exceeds the transport boundary")
    return text


def native_input_digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def native_reply_result(text, message_ids, *, version=1, revisit_source_ids=()):
    """Check source scope here; the sealing gate checks the actual completion time."""
    result = parse_result(text, version=version)
    require_scope(result, message_ids, 0, revisit_source_ids=revisit_source_ids)
    return result
