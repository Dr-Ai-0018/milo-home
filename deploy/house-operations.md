# 受限值守收件与共同金额门

本片使用独立机器身份，把结构化观察保存在原 owner 的固定「运维提醒」书信中。
机器凭据只能投递报警；读记录仍须 owner 的普通登录。采集、收件和展示不调用模型。

**当前限制：报警唤醒被代码硬关闭。** 本机 Codex 0.174.0 在已验证的
readOnly/never 和空 MCP 配置下仍向模型提供执行及通信工具，包括 Responses
`additional_tools` 内的工具。因此 `wake_enabled: true` 登记会被拒绝，旧开启登记也不能
领取或启动报警。只改提示词、设置环境变量或重复登记都不能开放这个入口。
后续必须先实现并验证真正的无工具执行边界，再单独评审启用。

## 登记与收件

先在隔离副本显式迁移到 schema 44。`house-alert` 与 `budget` 命令不会隐式迁移。
按部署配置的服务数据库账号执行管理命令；值守投递器不持有该账号或业务库权限。

```bash
milo-home --config /path/to/site.toml house-alert credential --out /private/config/machine.key
milo-home --config /path/to/site.toml house-alert configure \
  --file /private/config/house-alerts.json \
  --credential-file /private/config/machine.key --expected-revision 0
milo-home --config /path/to/site.toml house-alert status
```

配置结构见 `examples/house-alerts.json`，示例默认关闭。owner 必须已经存在；服务端绑定
其原 thread 内唯一的 letter 会话，不把值守设为访客。会话 UUID、来源和对象白名单
须在发布单中确定。每次修改均核 expected revision；改变身份、凭据或目标须先核对历史。
数据库恢复保留旧登记和事件，但新文件 inode 会关闭入口，须显式核对后重绑。

`POST /api/house-alerts/intake` 只接受 `Authorization: Bearer …`、UUID
`Idempotency-Key` 和 Observation。不能指定会话、访客作者、命令、路径或执行许可。
首次事务落库后才确认；丢响应沿原键重试。同键异内容拒绝。初始正常只更新观察；
异常、升级和恢复分别留事件，持续同状态更新最新事实，不重复发信。

owner 可在固定书信中读取独立的值守历史、时间、投递状态和实际回执，并继续留普通留言。
页面按需读取和分页；后台不持续轮询。Bearer 不提供普通登录、建会话、读私信或交办权限。

## 采集器与投递器

配置样式见 `examples/house-monitor-collector.json`、`examples/house-monitor-sender.json`。
示例 UID、来源文件和 URL 是部署占位，必须与真实环境核对；不可直接当成生产配置。

采集器只读登记的备份 JSON、磁盘报告、精确 unit 及 `/proc` CPU 区间；缺失、过期、
乱序、重启和格式不明均记 unknown。备份优先登记 `observation_file`，读取 AWZ 发布的
schema 1 `observation.json`，按真实采集年龄核四类备份，并分别报告仓库检查、数据抽检、
PostgreSQL/Milo 恢复演练及退役任务待核对；观察文件的发布时间才是心跳。
采集端不导入备份引擎、不重算来源指纹，配置排版变化不会覆盖权威新鲜度结论。
缺少或损坏的新观察不退回旧成功记录。旧 `state_file` 加 `health_unit` 登记仍兼容，
但不具备新观察的检查与采集年龄合同。oneshot 的正常 inactive 不算宕机。
CPU 仅报警，没有停止、重启或清理入口。
来源读取拒绝符号链接、变化中的文件、超限和深嵌套 JSON；原始日志和凭据不进入观察。

生产需要独立的 `milo-house-sender` 无登录账号。采集状态目录由 root 持有、0700；
spool、sender state 由该账号持有、0700，凭据与状态文件为0600。root 采集器只写自身状态
和 sender spool，不读取模型凭据。sender 只有固定目标的值守凭据，没有 root shell 能力。
首次网络请求前，sender 先持久绑定 URL、配置和凭据摘要；结果未知不能改投另一个目标。
只有服务器确认了同一个原键后才删除该条一次性传输副本。

模板位于 `deploy/milo-house-{collect,deliver}.{service,timer}`，不会自动安装或启动。
采集每60秒一次，最多16个 unit（采用新备份观察的完整首片每轮19条，支持上界30条）；sender 每15秒一次，
每次最多32条、20秒启动预算、2秒 socket 超时，service 最长30秒。spool 上限512条；失败按持久状态
有限退避，满队列保留证据并明确失败，不覆盖结果未知的旧请求。慢链路或长期断线下，
过期事实仍可确认收件但不会作为当前健康或新执行依据。
sender 禁止重定向和环境代理，只允许 HTTPS 或回环 HTTP 的固定同源 intake。
URL 与 Origin 必须同时通过本站现有 Host/Origin 校验，不能为值守放宽普通 API 保护。

当前 intake 幂等审计逐请求保留；19条/分钟约每天27,360行。上线应核磁盘容量并观察增长，
不能直接删除仍在 spool 或结果未知的请求来缩小账目。长期保留策略另行实现。

## 共同金额门

`examples/shared-billing.json` 使用多个权威令牌的账单聚合，默认关闭。
每个来源登记固定 source UUID、token ID、凭据 SHA256、管理员安装的只读 reader，
以及非通配的模型白名单。真实 key 只留在已有执行凭据文件；不更换原生 profile。

```bash
milo-home --config /path/to/site.toml budget configure \
  --file /private/config/shared-billing.json --expected-revision 0
milo-home --config /path/to/site.toml budget status
milo-home --config /path/to/site.toml budget check \
  --credential-file /private/config/execution.key --model registered-model
```

默认口径为北京时间自然月100美元，以权威 quota 换算，包含网站 reply/work/activity；
报警入口目前硬关闭。手动CLI、续接和历史补回同样受门约束，纯结果补发布不收费也不读账。
站外聊天若使用已登记 token，其消费会进入总额；本站门不能阻止站外进程自行启动，
不得宣称已约束站外的全部入口。

核账须覆盖所有来源，允许的历史模型逐源核对，本轮模型只核本轮凭据所对应来源。
保留旧活动账目、许可和未结算状态；未知或过期账单、未结算冲突、身份漂移、月界与到额
均停新领取。交办按每个 turn 预留；上一轮未结算时，后续输入留 queued，关闭当前窗口
后再续领。运行中的一轮自然收尾，不把应用门描述为绝对不超额的上游硬限制。

## 发布与恢复

迁移为加法表，不重写原身份、原生映射和旧账。发布前必须用现有备份副本完成迁移、
字段保持、启动和恢复演练，并另交准确的账号、目录权限、采集源、计费来源与 timer 清单。
本片未授权自动操作任何被监控服务。

关闭新 collector/deliver timer 并关闭收件登记即可停用本片；保留事件、spool 和未知结果。
不能用旧数据库覆盖新写入。发生 schema 升级后优先保持新代码并关闭入口；若回退旧代码，
先验证其对加法 schema 的兼容性，不能假定旧 doctor/backup 接受新版本。

独立验证入口：`test_house_alert_intake.py`、`test_house_alert_queue.py`、
`test_house_monitor.py`、`test_shared_billing*.py`、`test_native_reply_presend.py`。
`test_house_alert_delivery.py` 仅用显式开启的合成能力与 stdio fake 验证结果关联/恢复，
不证明真实执行器的工具隔离已通过。浏览器验证见 `scripts/verify_house_alerts_ui.mjs`。
