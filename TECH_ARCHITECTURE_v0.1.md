# V0 技术架构方案 v0.1

日期：2026-09-25
状态：V0 技术基线架构；本机部署设计已确认，Web/worker/访问保护/费用与真实接入尚未实现或验证
当前技术基线：[TECH_BASELINE.md](TECH_BASELINE.md)
产品基线：[MVP_PRD_v0.2.md](MVP_PRD_v0.2.md)；数据模型：[DATA_MODEL_v0.1.md](DATA_MODEL_v0.1.md)；数据获取依据：[DATA_ACQUISITION_RESEARCH_v0.1.md](DATA_ACQUISITION_RESEARCH_v0.1.md)

## 1. 已确认的 V0 架构

V0 当前采用一套本地优先、单主机、单代码库应用：

- Python 3.12；
- FastAPI 提供 HTTP 路由和表单接口；
- Jinja2 服务端渲染，HTMX 只用于运行状态轮询和局部表单更新，并以本地静态文件提供；
- SQLAlchemy 2.x 作为数据访问层，Alembic 管理迁移；
- SQLite 使用 WAL 模式保存配置、持久任务、证据和历史；
- Web 与一个采集 worker 是两个独立进程，部署在同一主机、使用同一数据库；
- 平台接入通过一个小型采集 adapter 接口；V0 独立观测范围已确认采用官方联网问答 Agent Collab API（Custom 引擎），不等同豆包 App/Web 消费端，真实接入仍须通过阶段 B 受控试测。

不引入 Redis、Celery、消息中间件、对象存储、容器编排、前端 SPA、多租户或自动调度。真实运行证明单机/单 worker 不足后再提出架构调整。

用户已确认该架构作为 V0 技术基线。确认的是本机单 Web、单 worker、SQLite WAL 和安全边界设计；本轮没有安装服务、部署应用或进行真实 API/费用调用。访问保护、备份、费用和证据长期保存仍需在实现和受控试测中验证，不能据文档宣称 AC-15 或真实采集通过。

## 2. 为什么选择这套方案

| 约束 | 架构响应 |
| --- | --- |
| 当前一位操作者、一个真实项目、手动运行 | 一个 Web、一个 worker、一个 SQLite 文件足够；无需分布式组件。 |
| 采集可能比 HTTP 请求耗时长且会中断 | Web 只创建持久运行；独立 worker 执行。进程退出不会丢掉任务记录。 |
| 重复点击不能产生重复成本 | 发起令牌唯一约束 + 每项目单活动运行；worker 租约只允许一个执行者。 |
| 所有计划题最终必须终结 | worker 有运行截止、租约和启动恢复；未知请求失败收敛、未发起题记未执行。 |
| 历史必须可回溯 | 关系模型、追加版本、不可变快照、证据哈希及显式可用性。 |
| V0 观测范围已确定但真实契约仍待试测 | adapter 隔离联网问答 Agent API 与通用业务模型；该 API 与豆包消费端使用不同 scope，不能混称为“豆包结果”。 |
| P0 不需要复杂账号系统 | 应用仅绑定本机回环地址，另以最小应用会话保护每个请求；专用数据目录仍使用 OS ACL。 |

Research 已核验 SQLite WAL 适用于同机读写但只有一个 writer，且不适合网络文件系统；在线备份 API 可产生一致快照。Research 也核验 FastAPI `BackgroundTasks` 适合小型响应后工作，本身不是持久恢复机制。因此本方案不把采集放在进程内 `BackgroundTasks`，而使用数据库任务表和独立 worker。来源及核验日期见数据获取调研第 9 节。

## 3. 组件与部署图

```mermaid
flowchart LR
    U[单一操作者浏览器] -->|http://127.0.0.1| W[FastAPI Web\nJinja2 + HTMX]
    W -->|短事务读写| DB[(SQLite WAL\n配置 / 运行 / 证据 / 历史)]
    K[单 worker 进程] -->|认领 / 心跳 / 持久结果| DB
    K --> A[首期采集 Adapter]
    A -->|仅出站 HTTPS 或人工导入| P[用户确认的监测范围]
    B[一致备份脚本] -->|SQLite online backup| DB
    B --> BK[(受限备份目录)]
```

Web 与 worker 分进程而非同进程。二者使用同一 Python 包和配置，减少重复逻辑。本轮不安装系统服务；正式 V0 可由用户确认的单机进程管理器拉起两个进程，但选择 Windows 任务计划、服务包装器或 Linux systemd 属于后续部署决定。

SQLite 数据库必须位于同机本地文件系统。V0 不支持多主机共享数据库，也不建议启动多个 Web worker；如以后需要多实例，需另做数据库和任务队列迁移决策。

## 4. 代码模块边界

```text
app/
  web/              路由、Jinja 页面、表单校验、HTMX 片段
  application/      创建运行、判断修订、实验、比较等用例事务
  domain/           枚举、状态聚合、CR-01 资格规则
  adapters/
    acquisition/    CollectRequest/CollectOutcome 及唯一启用的平台实现
    persistence/    SQLAlchemy repository
  worker/           认领、心跳、截止、恢复、逐题执行
  models/           ORM 与迁移映射
  security/         凭据加载、输出脱敏、访问边界检查
migrations/         Alembic revisions
tests/              业务规则、事务及 adapter contract 测试
```

页面直接调用 application 用例，不建立无消费方的通用公开 API。HTTP 层至少需要：项目配置、运行创建/状态/详情、判断追加、实验更新、比较创建。所有写操作校验 CSRF token；运行创建还要求一次性 `Idempotency-Key` 或等价隐藏动作令牌。

## 5. 采集 adapter 合同

平台实现不得把厂商原始字段散落到业务层。建议接口：

```python
@dataclass(frozen=True)
class CollectRequest:
    run_id: str
    run_item_id: str
    question_text: str
    scope_snapshot: dict
    deadline_at: datetime

@dataclass(frozen=True)
class CollectOutcome:
    kind: Literal["REVIEWABLE", "UNREVIEWABLE", "FAILED"]
    captured_at: datetime | None
    provider_request_id: str | None
    raw_evidence: bytes | None
    locator: str | None
    media_type: str | None
    response_metadata: dict
    usage: dict | None
    observed_cost_micros: int | None
    error_category: str | None
    error_code: str | None
    error_message: str | None
```

adapter 只报告采集事实，不判断教师是否出现。联网问答 Agent Custom 适配器必须在发出请求前验证 `Query` 为 1～100 个字符；超长问题直接返回可解释的适配器失败，不截断、不改写历史问题快照，也不静默改成另一条 query。业务层根据用户确认的保留策略决定保存全文、稳定定位或允许的受限形式，并计算 SHA-256。凭据不进入 `CollectRequest`、数据库、日志或错误消息，由 adapter 进程配置读取。

若该路径使用 SSE/流式响应，适配器必须消费至流结束并汇总首帧来源元数据、后续回答片段和最终 usage/成本字段，再生成一个 `CollectOutcome`。首帧 `Choices=null` 不能单独判为空回答；只有流结束后确实没有可审查回答或来源证据时，才映射为 `UNREVIEWABLE`。原始事件是否保存仍受许可和临时保存边界约束。

正式应用主键使用 RFC 9562 UUID（V0 首选 UUIDv4）；`app/testing.py` 中的 `run_<hex>` 等前缀 ID 仅用于测试夹具，不是正式数据格式。

适配器必须把 `request_attempts.status=STARTED` 与 `run_items.collection_status=RUNNING` 分开记录：前者是一次外部请求已开始但结果未落库，后者是题级执行状态。收到最终结果后才在短事务中终结 attempt、证据和 run item。

首个真实上下文是浙江省宁波市慈溪市、中文本地服务，产品关注点来自豆包但 V0 独立观测范围是联网问答 Agent Collab API Custom。地区、语言、登录身份、是否启用搜索等必须原样进入 `scope_snapshot`。豆包消费端人工参照与联网问答 Agent API 不得共用同一个 `access_scope_key`，也不能在界面中混称为“豆包结果”。

## 6. 一次运行的数据流

1. 操作者核对服务对象、别名状态、关系、范围版本和启用问题。
2. 浏览器提交运行创建表单及发起令牌。
3. Web 在一个 `BEGIN IMMEDIATE` 短事务中验证前置条件，创建 `QUEUED run`、不可变快照及所有 `PENDING run_item`；重复令牌及双连接竞态都返回已有运行，不触发第二次外部请求。
4. 单 worker 用 `BEGIN IMMEDIATE` 类短事务认领最早任务，条件更新 `QUEUED -> RUNNING` 并写随机租约；提交后才执行外部请求。
5. 每题 dispatch 前持久化 `request_attempts.status=STARTED`，并将题置为 `run_items.collection_status=RUNNING`。adapter 返回或流式响应完成后，在短事务中保存证据、请求元数据和问题终态。
6. worker 每题之间检查运行截止、预算停止条件和租约归属；达到停止条件时，未发起题进入 `NOT_EXECUTED`。
7. 所有题终结后按整次计划集合聚合为 `SUCCESS/PARTIAL_SUCCESS/FAILED`，写 `finished_at`，清理租约。
8. 页面轮询只读取数据库状态。人工判断、实验和比较均在采集完成后独立写入。

外部请求期间不得持有 SQLite 写事务，以避免单 writer 阻塞页面读写。配置 `foreign_keys=ON`、`journal_mode=WAL`、有限 `busy_timeout`，事务遇锁只做短次数、短间隔重试；不把 SQLite 锁重试等同外部请求重试。

## 7. 崩溃恢复、重复执行与重试

### 7.1 租约与单 worker

- 数据库条件更新与 `ux_runs_one_active_per_project` 共同防止同项目并发运行。
- 即使误启动第二个 worker，只有成功把指定 `QUEUED` 行改为 `RUNNING` 并取得 `lease_token` 的进程能执行。
- worker 在题与题之间更新 `heartbeat_at/lease_expires_at`；写结果时必须携带并核对 lease token，过期 worker 不得覆盖新状态。

### 7.2 进程退出后的启动恢复

worker 启动时扫描已过期的 `RUNNING`：

- 已经终结的题保持原状态；
- `PENDING` 题标为 `NOT_EXECUTED/RUN_INTERRUPTED`；
- 有 `STARTED` attempt 但没有已持久结果的题，attempt 标 `ABANDONED/OUTCOME_UNKNOWN`，题标 `FAILED`；
- 随后聚合并终结整次运行；操作者可明确创建新运行。

这里不会把 `RUNNING` 简单改回队列。外部调用可能已成功和计费，只是进程来不及持久化；在平台幂等键、请求查询和计费行为未实测前盲目重发会造成重复成本与不可解释结果。

### 7.3 外部请求重试策略

阶段 B 前默认 `max_attempts=1`。真实平台验证后才可为“明确未到达提供方”的连接错误设计有限自动重试；限流、服务端错误、读超时和结果未知均先失败收敛。若平台官方提供且实测验证请求幂等键或按 request ID 查询结果，再单独修改策略并记录技术决策。

## 8. 部署、访问和安全推荐

### 8.1 V0 当前边界

- 部署在操作者控制的单台电脑上；Web 只监听 `127.0.0.1`，防火墙不开放入站端口，不经公网或局域网暴露。
- 回环监听只限制远程网络访问，不能阻止同一台电脑上的其他 OS 用户访问端口。因此正式 V0 至少需要按请求执行应用认证：首次启动生成高熵本地 secret，只保存在当前 OS 用户可读的 secrets 文件；操作者通过本地登录表单提交 secret，服务端只保存轮换后的会话 ID，设置 `HttpOnly`、`SameSite=Strict` cookie，并在登录后轮换会话。所有改变状态的 POST/HTMX 请求都必须同时携带服务端生成的 CSRF token；无有效会话或 token 的请求返回 401/403。secret 不放 URL、页面 HTML、普通日志或数据库业务表。
- 数据库、日志、备份、secrets 和配置目录 ACL 只允许该 OS 用户；应用会话认证与 OS ACL 是两层边界，不能互相替代。
- 首版不建设用户注册、密码找回或多用户账号系统。若必须跨设备访问，先暂停部署决定，改为经确认的私网隧道并增加独立身份认证，不能直接把端口暴露到公网。
- 对外仅允许 adapter 所需 HTTPS 连接；具体域名待首期路径确定后配置。

该方案是单设备使用时的最小访问保护草案；会话、CSRF、secret 轮换、监听地址、ACL、日志和备份权限都需要在实际部署后检查，完成前不能宣称 AC-15 通过。

### 8.2 凭据和敏感数据

- API 凭据使用进程环境或同一 OS 用户可读的本地 secrets 文件，文件不进 Git；启动时只记录“已配置/未配置”。
- Web 进程无必要时不读取采集凭据；优先仅让 worker 进程取得。
- 日志禁止写 Authorization header、请求全文、回答全文、学生个人信息和环境变量值；错误消息先经过 adapter 脱敏。
- 项目不收集学生明细。平台政策未允许前不持久化消费端或 API 完整回答。

### 8.3 证据和保留

- 少量获准文本可存 SQLite，使事务、哈希和备份保持一致；当前规模不引入对象存储。
- 每条证据写入捕获时保留策略快照、哈希、过期时间及当前可用性。
- 具体全文保存许可、保留期限和销毁规则取决于 Research/阶段 B；未确认时使用短暂人工查看或 locator，并且只有真正足以复核时才标“可审查”。

### 8.4 备份与恢复

- 每次 schema 迁移前、真实基线或复测完成后调用 SQLite online backup API，输出时间戳快照到仅当前 OS 用户可读目录。
- 备份保留数量/期限待证据政策确认；不要把数据库同步到未经确认的网盘。
- 恢复演练：停止 worker 写入，在新路径还原，运行迁移版本、`PRAGMA integrity_check`、`foreign_key_check`，启动只读页面核对最近运行，再切换路径。

## 9. 日志与可观察性

结构化日志最少包含：`run_id`、`run_item_id`、内部 attempt ID、adapter 名、状态迁移、耗时、归一错误分类、provider request ID（若许可）、usage/cost 是否已知。原问题和回答不进入普通日志。

V0 不安装监控平台。运行详情页加一个面向操作者的诊断区，显示题级状态、开始/结束时间、错误类别、实际请求数和可观察费用；开发日志按文件大小轮转。真实试测报告另行汇总耗时与费用。

## 10. 本地开发与实现顺序

当前环境已有 Python 3.12.10，无 Docker；推荐直接使用项目 `.venv`。Node 不参与构建，HTMX 作为经许可核对后的本地静态文件。依赖版本在首次实现兼容性验证后锁定，不在探索文档猜测版本号。

实施顺序：

1. 将验证 SQL 转为 SQLAlchemy 模型与 Alembic 初始迁移，移植状态/CR-01 单元测试。
2. 实现项目、问题、范围配置和运行创建事务；完成历史快照页面。
3. 实现 mock adapter、单 worker、租约、截止和启动恢复；跑中断场景。
4. 实现证据查看、判断版本、实验和比较。
5. 在平台、预算和保存边界确认后实现唯一真实 adapter，并执行阶段 B 受控试测。
6. 按实测校准错误、超时、字段和保留规则，再进入正式真实项目基线。

## 11. 备选方案及不采用理由

| 方案 | 本轮不采用原因 | 重新评估条件 |
| --- | --- | --- |
| FastAPI 进程内 `BackgroundTasks` | 无持久任务与跨重启恢复保证，难以满足 AC-14。 | 仅执行不影响运行状态的短小后处理。 |
| Redis + Celery | 增加服务、部署和故障面；当前单 worker 与 SQLite 持久表已满足需求。 | 并发或多主机成为已验证需求。 |
| PostgreSQL | 当前没有多用户、多实例和高写入并发，运维收益不足。 | 需要远程多实例、并发写或 SQLite 锁成为实测瓶颈。 |
| Next.js/SPA 前后端分离 | 引入 Node 构建、客户端状态和额外 API 合同，对三个轻页面收益小。 | 交互复杂度经真实使用证明服务端页面不足。 |
| Docker/容器编排 | 当前机器无 Docker，且单机本地验证不需编排。 | 用户确认部署环境并要求可移植镜像。 |
| 浏览器自动化采集消费端 | 当前许可、稳定性和保存边界未证实，且可能扩大维护与合规风险。 | Research 获得明确许可且真实技术试测通过。 |

## 12. PRD/AC 覆盖与验证

| PRD/AC | 负责组件 | 验证方式 |
| --- | --- | --- |
| P-01/02，AC-01/02 | Web + application + 配置版本/运行快照 | 编辑后查询旧运行；运行前缺项事务测试。 |
| P-03，AC-03/05/14 | 运行创建 + worker + 持久任务/租约 | 重复令牌、部分成功、全失败、进程中断恢复。 |
| P-04/05，AC-04/06～09 | adapter + 证据表 + 判断版本 | mock 三种返回；失败题不能确定判断；修订历史。 |
| P-06 | 历史查询与索引 | 多运行时间倒序、失败与旧配置均可查。 |
| P-07/08，AC-10～13 | 实验/比较用例 + `evaluate_cr01` 资格查询 | helper 实际覆盖实验状态、运行终态、发起/采集/判断时序、当前证据、当前判断、可比性和基线实质修订；按题计算，至少一题合格即可。 |
| P-09，AC-15 | loopback 绑定、OS ACL、凭据隔离、脱敏日志 | 部署后端口、目录权限、日志和未授权访问检查。 |
| AC-16 | 运行报告与试点报告 | 功能验证和真实行动闭环分栏。 |

## 13. 仍未验证的风险

- 已确认 V0 独立观测范围为联网问答 Agent Collab API（Custom 引擎），不等同豆包 App/Web 消费端；消费端人工路径仍不是正式采集路径。
- 当前没有真实平台响应、费用、限流、超时、请求幂等或保存期限证据；Query 1～100 字符和 SSE 汇总规则已列入适配器契约，仍需真实返回校准字段。
- SQLite 与双进程仅做模型实验，尚未做 Web/worker 并发和真实长任务压力测试。
- 本地回环 + OS ACL 已纳入 V0 架构基线；未完成实际部署、会话认证和目录权限检查前不能宣称 AC-15 通过。
- 观察结果因地区、账号、身份和时间变化；模型能保存上下文，但不能保证两次回答具有统计可比性，也不会自动推断获客因果。
