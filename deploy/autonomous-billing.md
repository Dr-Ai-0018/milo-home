# 自主活动的月度金额门

活动可以使用独立的计费profile和凭据，同时保留已登记的原生主对话、模型、工作目录、
执行规则和原配置指纹。部署配置中的全站凭据不变；活动unit显式选择专用profile和
`LoadCredential`。凭据只交给该次活动进程，不回落到回信或交办的令牌。

## 计量和开工

`activity budget`在现有业务库追加登记、月账、观察和原attempt费用许可。
未登记时保留原有显式部署方式；一旦登记，所有活动`run`和`take-next`都必须通过同一门，
缺少读账器、凭据不符、源计数回退、账单不一致或观察过期时停止新领取。
恢复原结果、回执及文件读取不调用模型，不受金额门阻断。

月界固定为Asia/Shanghai自然月，按网关每笔consume记录的结算时刻归月，正向消费
用整数quota累计。退款、充值和重启不抹掉本月已计消费；跨月另记当月额度，保留旧账。
新月不会解除用户暂停、故障、休息或创建新的自由机会。网关令牌余额需独立维护，
本地换月不会给网关充值。

费用达到登记的月限额即停止新领取。已经发送的原turn沿原许可收尾；金额门不参与
在途停止判断，不改作息、原期限、用户叫停或未知占用规则。因此末轮自然收尾可能
使最终消费超过开工阈值。网关令牌有限额度可作第二道保险，但也可能拒绝在途轮次
后续请求，不能宣传成“精确封顶且任何一轮必然完整结束”。

## 权威只读观察

`scripts/read-activity-billing.py`仅执行固定的本机PostgreSQL只读查询。
配置只包含container/database/role/view标识，不含provider key。给该角色的视图应只
投影指定token的身份摘要、状态、累计用量和各自然月consume汇总，不能读取原始key、
私人正文或其他令牌，不授予写账权限。应用不使用缓存用量接口或最近一页日志代替月账。

观察格式见`BillingSnapshot`：version、source_id、observed_at、token_id、key_sha256、
enabled、expires_at、unlimited、available_quota、used_quota、quota_per_usd、months、models。
key_sha256是网关中不带`sk-`前缀的令牌值的SHA-256，不是key明文；仍只保存在私密设施中。
months每项提供month/quota/log_count/max_log_id，必须覆盖该专用token的全部保留月份。
源日志缺失、计量单位变化、未知预扣/退款差额或异常模型均阻断新领取。

上一轮必须已知结束，等待登记的结算缓冲，且有相应新增网关消费记录和一致的累计计数，
才解除待结算许可；未知原轮继续占用。登记信息和所有观察随业务库同代备份，
复制或恢复到新数据库身份只供文件核对，不赋予新执行权。

## 显式管理

先审查[示例登记](../examples/autonomous-billing.json)，填入自己的专用token身份、
只读源UUID、计量单位及私密配置路径，保持关闭制备候选：

```bash
milo-home --config /path/to/site.toml activity budget configure \
  --file /path/to/private/billing-registration.json --expected-revision 0
milo-home --config /path/to/site.toml activity budget status
milo-home --config /path/to/site.toml activity budget check \
  --native-home /path/to/original/native-home \
  --credential-file /path/to/private/activity.key
```

`check`只核原配置/绑定、凭据身份和权威账，不发送模型请求；`status`是保留观察，
须看其月份和观察时间，不能冒充实时账单。登记需执行空闲和当前schema，命令不迁移、
安装timer或启动服务。换token/账单源不能借重新登记获得新额度，需要另行核对合并旧账。

独立计费profile允许改变显示名和凭据变量名；真实模型必须等于已登记native policy的
模型，endpoint、wire、推理/服务档位及其他执行设置须与原配置一致。后台内部继续沿用
原native配置，仅替换该次活动的凭据，不编辑已有native-home/config.toml或重新绑定thread。

## 停用及恢复

先`activity service disable`并停止活动timer，不stop在途service、不提前关闭其policy。
待原turn正常结束并保存后再切换配置；未知只沿原recover核对，不重投。
新schema写入后保留兼容程序并关闭新领取，不能用旧库覆盖新月账/消息，
也不能让旧后端读取新schema。原回信、交办、作息和资料都保留。
