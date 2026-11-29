# 旧隔离悬信的一次性原生补回

只用于已有独立回信范围中：一个旧输入仅有一次已启动、已结算的
`failed/execution_failed` 隔离运行，原消息仍为 `unknown`，没有成功封存、
决定、回复关联、同文已发表结果或原生投递记录。批量、其他失败类型、
未知执行及已有原生投递必须走原恢复入口；本工具不会重投这些输入。

旧 `answer.json` 只核结构、身份和摘要，不充当可信成功凭证，也不发布其正文。
管理员须先判断原信仍适合补回，检查可能已有的回复与冲突；明确批准一次新的
模型执行。新提示保留原消息ID、时间和正文，说明这是今天补回旧信，不冒充过去
即时回复。只能产生一条实际回复，不能以不回、暂缓或修改接收安排代替。

沿已有部署配置、数据库账户、私密运行目录、主对话和凭据登记操作；所有UUID及
路径均须替换为准确值，凭据沿现有systemd LoadCredential交付，不放入命令正文。

```sh
milo-home --config /etc/milo-home/site.toml --database-user SERVICE_ACCOUNT \
  --run-directory /private/replies reply-service inspect-historical \
  --owner OWNER_UUID --run ORIGINAL_FAILED_RUN_UUID --message ORIGINAL_MESSAGE_UUID \
  --native-home /private/native --credential-file /run/credentials/UNIT/provider-key
```

检查只读、不发RPC；输出脱敏证据与 `evidence_digest`。检查及执行均要求真实
原生绑定、策略与权限。先备份业务库及必要的原生私密资料，暂停本项目新领取，
确认无在途任务，再沿相同配置执行：

```sh
milo-home --config /etc/milo-home/site.toml --database-user SERVICE_ACCOUNT \
  --run-directory /private/replies reply-service compensate \
  --owner OWNER_UUID --run ORIGINAL_FAILED_RUN_UUID --message ORIGINAL_MESSAGE_UUID \
  --native-home /private/native --credential-file /run/credentials/UNIT/provider-key \
  --key ONE_TIME_PERMISSION_UUID --evidence-sha256 INSPECTED_EVIDENCE_SHA256 \
  --timeout 600 --confirm-unpublished --execute
```

执行仍受作息、暂停、共同预算、宿主锁、容量及原生审批约束。业务库只追加新的
run、输入映射、正常许可与实际结果；不改原失败、旧attempts或原投递审计。
本能力不改变业务schema；私密 `native-message-links.sqlite3` 增量升至v3，新增不可变
许可表，唯一约束原消息、来源run、新run及许可键。旧v1/v2记录保持原编码。

先提交业务预约，再保存私密许可，最后才允许RPC；这是明确的跨库边界。
预约后许可前中断会留下未执行run，原消息的第二份run映射会阻止所有再补回。
许可后中断，同键只返回原run状态，换键也拒绝。任何未知投递不重发；使用既有
`reply-service recover`核对占用，或在完整成功结果已封存时用`replay`仅补原结果。
本工具保证此补回入口至多启动一次；不宣称故障后一定能自动完成。原许可没有
原生投递时也不恢复执行；这类极窄中断必须另外评审，不能删记录再领。

验收须核原消息身份、前台待回计数及原始对话顺序、唯一回复与coverage、
新run的sent/accepted/terminal/stopped、成功封存和原失败审计保持；恢复原timer。
同键返回 `historical_reply_already_recorded` 只表示记录存在，须按status及实际
结果判断是否成功。完整私密证据备份／恢复已支持v3许可，副本不恢复执行权。

v3写入后不能回退到只支持v2的消费者；保留本版本读取与恢复能力，优先前向修复。
备份只作准确恢复材料，不能用旧快照覆盖新增留言或删除许可来“回滚”。
