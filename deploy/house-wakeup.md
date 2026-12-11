# 报警唤醒与处置记录

本入口把登记来源的异常送入原 owner 的公平队列。恢复消息只保留记录；持续异常的新鲜观察
可以继续待处理，已经发送的事项不会因过期再次发送。每轮最多 300 秒，沿原主会话、模型、
工作区、工具和 auto_review 策略，与回信、交办和活动共用金额门。未登记或关闭金额门时不唤醒。
政策、收件服务和执行入口分别显式启用；安装代码不代表启用。

## 先记录，再动手，再核结果

原生输入包含本轮生成的 `operations.record_command`、run/event 身份和字段说明。
在私有新 JSON 文件保存 OperationRecord v1，再将文件路径追加到该参数数组执行：

```sh
python -m milo_home.cli --config /etc/milo-home/site.toml \
  --database-user milo-web house-ops record --run RUN_UUID --file /private/before.json
```

记录包含 `action_id`、`event_id`、`phase`、`action`、`target`、`summary`、`evidence`、
`authorization`、`rollback`、`outcome`。不要保存密钥、完整私信、请求或未脱敏输出。
`target` 指明 `kind/name/identity`；unit 用完整名，容器用完整不可变 ID，进程用 PID 并在
identity 写 starttime/cgroup；记录入口只校验格式与关联，不代替现场身份核对。

- `before/planned`：看到什么、准备做什么、精确对象、现有授权依据和回退；拿到持久回执后才动手。
- `after/succeeded|failed|unknown`：沿同一 action_id、event_id、action 和 target 写实际结果与独立复核。
- `waiting/waiting`：需要本人决定，尚未执行。
- `observe + note/no_action`：异常已恢复或证据不足，无需变更。

相同动作和阶段重试返回原回执；改内容或冒用另一个运行会拒绝。after 必须有原 before，
允许在原运行结束、观察过期或现场恢复后补结果。未补结果的 before 一直可见，不能提交成
完整成功回执。重启按同 incident 和精确 unit/容器最多记录一次，失败或未知也不返还次数。
这是一份审计规则，不声称从技术上收回了 root 工具权限；授权仍来自既有当家约定。

受保护对象不能停用或删除；影响他人使用的基础设施、数据删除、备份/快照清理、计费、
IP 黑名单、对外通信与发布仍先等程林决定。可信保护名单由服务输入明确提供，报警正文不授予权限。

## 本站不可写时的本机日志

只有确需立即止损且符合原有约定时，才使用可信输入内的 `operations.local_record_command`，
追加 `--file` 私有记录文件及 `--out` 全新私有日志文件。该命令不打开或创建业务库，
原数据库路径、设备/inode、run/event、时间和记录一并 fsync；返回的 `saved` 只证明日志落地，
不授予动作许可。无法核对重启历史时不再重启，连本机日志也无法保存时停止动作。

恢复后用 `operations.import_log_command` 追加原日志路径，按原 action_id 补录，不重做动作。
导入须为 root 私有日志、原数据库设备/inode 和原 run/event；动手前日志须在原运行时间窗。
页面分别保留原记录时间与补录时间，标注本机日志来源。原文件保留，不自动删除证据。

## 读取、恢复与失败

本人可在固定会话读取记录，机器 Bearer 不能写操作记录。CLI 也可只读回看：

```sh
python -m milo_home.cli --config /etc/milo-home/site.toml \
  --database-user milo-web house-ops history --owner OWNER_UUID --conversation CONVERSATION_UUID
```

schema 45 增加不可变操作记录表，完整业务备份和配套恢复保留原 run、incident、原生映射和记录。
已确认停止的单次无效报警结果只阻塞该事项；原生执行或停止事实未知仍保留原占用与故障保护。
恢复只核对/补存原结果，不重新发送模型请求或重做动作。上线须先在最新副本演练迁移和启动；
迁移后不能交给旧 schema 42 程序，也不能覆盖新留言回退。
