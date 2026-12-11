# 米洛在家

一个可以来访、读近况、看作品、留信与托付事务的个人小家应用。前端采用暖纸手绘与现代排版骨架，后端保存真实记录并按显式配置管理作息、公开内容与可选的独立执行入口。

## 主要功能

- **公开参观（无需登录）**
  - **首页与作息告示**：展示手绘窗景、北京时间作息安排、最新公开作品与最近公开近况。
  - **公开近况与历史（`/#/notes`）**：纯文本草稿、修订、明确发布与撤下；首页展示最近 3 条，支持按发布序号翻阅历史与阅读全文。
  - **公开作品展示（`/#/works`）**：作品介绍、显示版本、明确访问链接、任意类型附件下载与可选 PNG 封面；支持草稿暂存与完整快照发布。
- **邀请制私密交流（需登录）**
  - **书信（`/#/letters`）与传纸条（`/#/chat`）**：邀请激活账号、会话分页、幂等发信、敲门回执与真实处理状态展示；私信默认仅参与双方可见，不会自动转为公开内容。
  - **交办工作桌（`/#/work`）**：需显式授权；支持任务提交、状态筛选、补话、叫停、文字回执、附件下载与本人只读维护摘要。
  - **手边的事（`/#/activities`）**：需独立活动资格；登录后的账号签可直达安排、尝试历史、私密回执、文件及公开关联。暂停后续与停下当前分别控制，查看资格不等于启用活动或公开能力。
- **本机管理与可选独立执行**
  - 公开内容、作息规则、账号邀请、在线备份与恢复演练均通过本机 CLI `milo-home` 显式操作，不暴露网页后台编辑器或任意文件上传。
  - 读信与交办执行默认**关闭**；启用前需在受控 Linux 环境中显式配置目录、账号权限、预算政策与外部模型凭据，普通网页读写不会触发模型调用。

## 环境要求

- **后端**：Python `3.12–3.13` 与 [uv](https://docs.astral.sh/uv/)（依赖锁定在 `backend/uv.lock`）
- **前端**：Node.js `>= 24.21.0` 与 `pnpm 10.33.4`（依赖锁定在 `frontend/pnpm-lock.yaml`）
- **高级部署（可选）**：Linux + systemd + Nginx（仅在部署生产 HTTPS 或受限自动执行入口时需要）

## 快速开始（本地隔离开发）

在任意普通用户工作目录即可拉起完整的本地回环前后端，无需 root 或外部模型凭据：

### 1. 安装依赖并核对配置

```bash
uv sync --project backend --locked
uv run --project backend --frozen milo-home --config examples/deployment.toml config-check
```

`examples/deployment.toml` 仅用于本机隔离开发：允许来源 `http://127.0.0.1:7473`、使用本地 HTTP Cookie，不启用任何模型、账号或定时服务。未显式指定数据库路径时，默认写入 `$XDG_STATE_HOME/milo-home/home.sqlite3`（或 `~/.local/state/milo-home/home.sqlite3`）。

### 2. 初始化数据库、生成邀请并启动 API

```bash
uv run --project backend --frozen milo-home --config examples/deployment.toml init-db
milo_private_dir="$(mktemp -d)"
uv run --project backend --frozen milo-home --config examples/deployment.toml \
  invite --handle visitor --out "$milo_private_dir/invitation.json"
uv run --project backend --frozen milo-home --config examples/deployment.toml serve --port 7484
```

新建的临时私密目录为 `0700`，邀请文件以 `0600` 权限写入且不向终端打印秘密。激活账号时请从该文件中读取一次性邀请码，不将邀请码放入网址；已有文件不会覆盖。

### 3. 启动前端并访问

在另一个终端启动 Vite 开发服务器（默认监听 `http://127.0.0.1:7473`，并将 `/api` 代理至 `127.0.0.1:7484`）：

```bash
cd frontend
pnpm install --frozen-lockfile
pnpm dev
```

打开 `http://127.0.0.1:7473`：

- 未登录可直接浏览首页、作息、公开作品与公开近况（新库默认空态，不自动导入演示内容）。
- 进入「书信」或「传纸条」，选择「有邀请」并用上述邀请文件激活账号即可登录体验。

### 4. 可选：体验合成预览库与本机发布入口

- **生成带合成往来的独立预览库**（不改已有库、不调用模型）：

```bash
uv run --project backend --frozen milo-home dev-fixture --scenario dual-entry
```

命令会在临时私有目录生成独立的 `home.sqlite3` 与 `login.json`，将 `--database`（或 `MILO_DATABASE`）指向该库即可登录查看多封书信与纸条样例；也可选 `replied` / `pending` / `failed` / `cancelled` / `timed_out` 场景。

- **配置本机作息与发布合成近况 / 作品**（输入模板见 `examples/`）：

```bash
uv run --project backend --frozen milo-home --config examples/deployment.toml schedule configure --file examples/schedule.json
uv run --project backend --frozen milo-home content note --help
uv run --project backend --frozen milo-home content work --help
```

## 配置说明

应用使用显式 TOML 配置文件（通过全局 `--config FILE` 或环境变量 `MILO_CONFIG` 选择），同时保留 `MILO_*` 环境变量覆盖；程序**不会**自动搜索当前目录配置，也**不会**自动加载 `.env`。

- 同一字段解析优先级：**显式命令行参数 > 受支持环境变量 > 选定 TOML > 通用非秘密默认**。
- 配置文件只保存非秘密设置与凭据路径引用，严禁将密码、邀请码、会话 Cookie 或 API 密钥写入 TOML 或仓库。
- 完整字段表、环境变量映射、路径保护边界与脱敏核对（`config-check`）见 [deploy/configuration.md](deploy/configuration.md) 与 [examples/deployment.toml](examples/deployment.toml)。

## 开发与验证

### 后端检查与接口契约

```bash
uv run --project backend --frozen ruff check backend/src backend/tests
uv run --project backend --frozen ruff format --check backend/src backend/tests
uv run --project backend --frozen pytest backend/tests -q
uv run --project backend --frozen python backend/tests/http_smoke.py
```

修改后端 HTTP 接口后，重新导出 OpenAPI 并同步前端类型：

```bash
uv run --project backend --frozen milo-home export-openapi --out contracts/openapi.json
cd frontend && pnpm api:generate
```

自主活动已接通政策、真实安排、独立账号资格、读取 API、原生单轮执行、有限自动消费者，以及私密回执、明确文件封存下载、内容动作与同代备份恢复，**默认关闭，需分别明确政策和服务登记**。接口从实际路由导出；原生尝试的停止请求保存后返回 `202`，原执行组确认停止后同键核对返回 `200`。没有原生执行证据的历史尝试，成果读取和停止仍返回 `503 autonomous_unavailable`，不虚构交付或停止事实。页面可按 [合成场景](examples/autonomous-activities.json) 开发完整状态；页面联调及实际部署分别验收，不把接口接通当成已经启用。

- `/api/auth/me` 的可选 `activity_access` 独立于交办权限；缺失或 `null` 表示资格未知，不代表已授权或已拒绝。资格也不等于活动启用或公开能力。
- 样例含固定 `observed_at`、HTTP 包和合成文件字节；预览时统一平移所有时间字段，分别按各观察的有效期降级。活动安排、一次尝试、结果及公开关联分别读取，局部失败不清空其他区块。
- 列表按永不复用的递增 `sequence` 倒序，`before` 是排他的游标；续页取 `next_before`，`null` 表示没有更早页。
- 暂停后续和停止当前是不同操作；控制请求带 `Idempotency-Key` 及 `expected_revision`，版本冲突用 `409`，丢响应沿原键核对。停止的 `202 requested` 只是请求已收下，确认停止后才返回 `200 confirmed`。文件打包的 `file_ids: null` 表示全部，非空数组表示所选文件。

### 自主活动的本机管理

`activity` 命令只操作已有库，不隐式建库、升级或安装 timer；只有另行明确的 `run --execute` 会调用模型。先显式运行 `init-db` 升级到当前 schema，再操作选定的隔离数据库：

```bash
uv run --project backend --frozen milo-home activity --help
uv run --project backend --frozen milo-home activity policy show
uv run --project backend --frozen milo-home activity policy configure \
  --file examples/autonomous-policy.json --expected-revision 0
uv run --project backend --frozen milo-home activity access grant --user USER_UUID
uv run --project backend --frozen milo-home activity create \
  --id ACTIVITY_UUID --file examples/autonomous-activity.json
```

示例政策保持关闭、私密；账号资格、活动启用和有限公开能力互不推导。被授予资格的账号可以读取同一份站主活动记录及控制后续开工，无需交办权限；每条活动 API 独立鉴权，匿名 `401`、未授权 `403`、不存在的记录 `404`。

政策首次配置用 `--expected-revision 0`，以后传 `policy show` 的当前修订。启用时 JSON 必须明确 `enabled: true` 和已有 `workspace_id`，同时传 `--first-opportunity OPPORTUNITY_UUID --due-at UNIX_SECONDS` 安排一次自由选择机会；这里只保存来源，尚不会执行。政策冻结工作区身份和修订，HTTP 不暴露目录路径。配置有限公开能力时另需 `--confirm-public`；这也不自动公开任何内容。

已有活动可以用 `revise --id ... --file ... --expected-revision ...` 搁下或结束。`opportunity schedule --id ... --due-at ... --policy-revision ...` 明确安排一次机会；若针对已有活动，另传 `--activity-id` 与 `--activity-revision`。`opportunity show/cancel` 核对或取消待执行机会，取消需原 `--expected-revision`。时间使用非负 Unix 秒，新安排不能回填过去；不设下次机会就保持安静，不按空闲 tick 自动补机会。

修改政策会取消旧的待执行来源，修改活动会取消该活动旧的待执行来源；新的安排须明确保存。已领取来源保留原授权供后续执行核对，不能靠修订抹掉运行事实。暂停／恢复只变更后续开工开关，保留来源，不启用已关闭的政策；同一个控制键重查返回原始回执，当前状态以重读 overview 为准。CLI 创建和安排沿原 UUID 重试不会重复，取消／消费后的 UUID 永不复活。

### 显式执行与仅核对恢复

在已注册原生主对话、规则、工作区和共同执行额度的 Linux/systemd 环境中，可明确执行一个已保存且到期的机会：

```bash
uv run --project backend --frozen milo-home --config /path/to/site.toml activity run \
  --opportunity OPPORTUNITY_UUID --native-home /path/to/existing/native-home \
  --profile /path/to/provider.toml --credential-file /path/to/provider.key \
  --timeout 3600 --execute
```

`profile` 和凭据文件也可由部署配置显式指定。不会初始化新主对话、更换模型或 cwd；沿原绑定使用 auto_review。一次机会最多发送一个原生 turn，内部工具步骤不增加受管理轮次；与回信、交办共同使用原预算、作息及互斥。管理员中断或活动账号的停止请求会尝试中断原 turn，并核对执行组实际停止。暂停后续安排不会中断当前尝试，也不会改变回信或交办接收。

原生 auto_review 入口在进程启动时就显式选择 workspace-write、on-request 和 auto_review，随后仍逐项核对原 thread/resume 的实际结果。
需要固定自动审批模型时，可在原生执行 profile 和活动计费 profile 中同时设置 `model_catalog_json`，指向同一份私有、受保护的 Codex 模型目录。
目录须包含可用于 API 的 `codex-auto-review`，并在主模型条目中将 `auto_review_model_override` 明确设为该标识；目录最多 64 个模型、2 MiB。
启动前复核目录摘要，路径或内容不明就拒绝本轮；新进程记录目录路径、摘要和审批模型，费用仍计入原共同金额门。
目录通过进程参数加载，原生历史绑定与冻结配置字节保持。`review_model` 属于代码审查，不用于选择自动审批模型。

输出封存在私密数据库中，版本 2 的 [结果约定](contracts/autonomous-turn-result.schema.json) 与 [休息样例](examples/autonomous-turn-result.json) 包含简明回执、自选决定、目标完成、可空的下次时间、明确文件及有限内容动作；[原版本 1](contracts/autonomous-turn-result-v1.schema.json) 的原请求、编码及验证摘要仍可恢复。每次发送冻结版本，不拿新 schema 重验旧 turn。有效结果只应用一次，保存自选意图和明确的未来机会；休息且不设时间便安静结束。原活动后来被修改或政策改变时，迟到结果保留，旧安排不复活。

发送给原生上游的 schema 使用独立严格投影：嵌套字段全部显式返回，允许为空的值用 `null`，不携带默认值注释。保存结果的 v1/v2 约定和默认值保持；核对恢复只识别已知的原请求格式，不重写旧请求或再次发送。

文件放入原 cwd 下 `activities/<opportunity-id>/work` 和 `handoff` 两个目录，中间文件与交付分开。只封存结果 `files` 明确列出的单层文件名、文件 ID、字节数及 SHA-256，不扫描其他文件。复用 `work_attachments.root/max_bytes`，在 `activities/<attempt-id>` 下保存独立所有权的不可变副本，与 `tasks` 共同计入原容量；最多 16 份、单份 32 MiB、一轮 128 MiB，支持任意类型及单份／选择／全部 ZIP。未配置私密文件库时，输入会如实说明文件能力关闭。原件变化不改变封存版；文件失败不清空文字回执。

内容动作只操作该活动明确创建的独立近况／作品副本，复用现有草稿、修订、发布与撤下。默认 `draft_only` 可以存草稿，公开需原政策明确授权种类和 `activity_output`；不自动提取私信或交办内容。每个动作固定 `action_id`、目标 `content_id`、条目 `expected_version` 与正文 `revision`：新草稿的预期版本为 `0`，发布／撤下只引用已保存修订及完整文件白名单，不夹带新正文。作品文件另存 `public_assets` 副本后才可能公开；私密和公开文件身份分开。内容变更与成功回执同事务保存，丢响应只核对／补关联，旧动作不复活已撤下内容；未核对的动作不启动新模型轮次。下一次输入只带同一活动实际保存的内容身份及版本，不能由旧对话猜成功。原生结果中的意向与 `/publications` 读取到的真实结果分别记录。

发送、接受、终态或停止事实不明时，尝试保持 `needs_reconciliation` 和共同占用，不重发。显式恢复只核对原数据库、原主对话及原执行组，停止并补保存已经验证的原结果，不发送原生请求、不读取新凭据：

```bash
uv run --project backend --frozen milo-home --config /path/to/site.toml activity recover \
  --attempt ATTEMPT_UUID --native-home /path/to/existing/native-home --confirm-stop
```

确认进程停止不能推断遗失的接受或终态；缺少原证据时继续保留未知。若只因保存失败延迟恢复，按原完成和停止时刻记账，不把补保存时间算作超时或第二轮。文件恢复只补原来已验证的封存副本及索引，不重新采集变化后的工作区原件；内容恢复只处理原结果中的确切动作。包含第三来源、文件和内容关联的[同代备份／独立恢复](deploy/backup-recovery.md#自主活动的同代范围)沿原配套包实现，保留正常休息、私密新稿及未知占用；文件恢复不会授权副本自动执行。

### 有限自动活动入口

需要按金额限制长期活动时，可另外登记[活动专用月度金额门](deploy/autonomous-billing.md)。
它使用专用令牌的权威账单，按北京时间自然月记账；到额或账单不可读时停止新领取，
不因费用中断已开始的原turn。专用计费profile与原主对话身份分开，月账/许可随业务库
保存；复制库不获得执行权。金额门和原作息、次数预算、暂停及公开能力分别控制。

政策启用和服务启用分开。登记服务时默认关闭，明确恢复后才允许新领取；这些命令不会安装或启动 timer：

```bash
uv run --project backend --frozen milo-home --config /path/to/site.toml activity service register \
  --native-home /path/to/existing/native-home --timer-unit milo-home-activity.timer
uv run --project backend --frozen milo-home --config /path/to/site.toml activity service status
uv run --project backend --frozen milo-home --config /path/to/site.toml activity service resume
uv run --project backend --frozen milo-home --config /path/to/site.toml activity take-next \
  --native-home /path/to/existing/native-home --execute
```

`take-next` 使用部署配置里的 profile 与凭据文件引用；也可显式传 `--profile`、`--credential-file` 和 `--timeout`。每次至多执行一个真实到期机会，不持续等候；没有来源或未到期便零模型调用，不因空闲生成新邀请。明确安排与来信、交办按就绪时间公平排序，同秒按回信→交办→活动；自由机会让外部已就绪来源先走。运行中收到新信照常保存，不强行中断活动。

网页暂停／恢复只管后续安排；本机 `activity service disable` 关闭活动服务新领取，两者都不截断当前轮或关闭回信／交办。停止当前仍走真实停止链。服务故障会锁住后续活动；核对原尝试并用 `activity recover` 补存原结果后，再用 `activity service resume` 明确恢复。服务观察独立过期；重启或恢复到另一数据库身份不冒充已安排。

部署生成器只有显式加 `--execution --activities` 才输出活动 service／timer 预览；保留共同资源及期限边界，不安装或启用。活动接口、文件、发表与同代恢复通道已经接通；完整页面联调和实际部署启用仍分别核验。

### 前端检查与构建

```bash
cd frontend
pnpm api:check
pnpm format:check
pnpm typecheck
pnpm build
```

更多前端开发代理、合成预览页、验证脚本及自托管字体细节见 [frontend/README.md](frontend/README.md)。

### 轻量结构检查与受控执行

```bash
python3 scripts/check-structure.py
```

说明：后端既有历史模块间仍留有 5 组已知依赖环，当前运行该检查器会返回非零退出码并列出这些债务（前端与 `scripts/` 源码均为 0 问题）。

在资源受限的宿主机上，可通过 `python3 scripts/guard-command.py <command...>` 在受限 CPU/内存配额与整机负载阈值下运行测试和构建。

## 部署、备份与文档索引

- **配置与通用部署**：[部署配置说明](deploy/configuration.md)、[网页部署说明与模板](deploy/README.md)、[资料维护说明](deploy/maintenance.md)、[备份与恢复说明](deploy/backup-recovery.md)
- **部署与素材工具**：[生成器用法](scripts/README.md)、[systemd配置示例](examples/site-systemd.toml)；先生成审查，不自动安装或启用服务。
- **基础体检与在线备份**（使用同一显式 `--config` 或 `MILO_DATABASE`）：

```bash
uv run --project backend --frozen milo-home --config /path/to/site.toml doctor
uv run --project backend --frozen milo-home --config /path/to/site.toml backup --out /path/to/private/backup.sqlite3
uv run --project backend --frozen milo-home backup-rehearse \
  --file /path/to/private/backup.sqlite3 \
  --out /path/to/private/rehearsal.sqlite3
```

- **接口规范（OpenAPI / JSON Schema）**：见 [contracts/](contracts/)（含 `openapi.json`、`reply-choice-result.schema.json`、`work-decision-result.schema.json`）。
- **受限值守与共同金额门**：见 [部署边界及命令](deploy/house-operations.md)。报警可沿原会话和正常工具唤醒，每轮最多300秒，须分别启用登记与共同金额门；恢复通知只留记录。本人可在固定运维提醒里分页读取米洛动手前、动手后及等待决定的真实记录，详见[处置记录](deploy/house-wakeup.md)。
- **自主活动配套发布**：见[候选验收、现场顺序与恢复边界](deploy/autonomous-release.md)。

## 支持范围与已知边界

原生图片读取与已接纳失败回信的显式续接见 [回信恢复说明](deploy/native-reply-continuation.md)。
有限网络重试、共享冷却、单次回信恢复及运维命令见 [重试与恢复说明](deploy/retry-recovery-design.md)。需在原绑定上明确登记网络政策后启用；升级数据库不会自动开启。
缺少原生投递记录的历史隔离失败，只能沿[历史悬信单次补偿](deploy/historical-reply-compensation.md)核实证据并明确授权；私密账本写入v3后须保留兼容读取能力。

- 面向单实例个人站点设计，不提供多租户、网页后台编辑器、公开注册、富文本/CMS、站内搜索或应用 iframe 托管。
- 基础网页与 API 可由普通用户运行；独立自动回信、受限工作执行器与 systemd 定时服务仅面向 Linux/systemd 运维场景，默认均不启用。
- 浏览器自动化验证覆盖 Chromium 桌面（1440px）与窄屏（390px / 320px）及 `prefers-reduced-motion`；Safari / Firefox 与 iOS 真机输入法细节仍以实际使用核对为准。

## 许可与第三方素材

- **源码许可**：MIT License，见 [LICENSE](LICENSE)。
- **手写旁白字体子集**：`frontend/public/fonts/long-cang-subset.woff2` 提取自 Google Fonts 的 Long Cang（版权归 The Long Cang Project Authors），遵循 **SIL Open Font License 1.1**，许可全文见 [frontend/public/fonts/LongCang-OFL.txt](frontend/public/fonts/LongCang-OFL.txt)，来源摘要与重生成方法见 [frontend/scripts/subset-hand-font.md](frontend/scripts/subset-hand-font.md)。
