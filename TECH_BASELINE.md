# V0 当前技术基线

日期：2026-10-05
状态：当前 V0 技术基线；worker/runtime 启动可靠性切片已冻结，Web/HTTP 最终独立验收仍由 Main 组织，真实平台与部署能力仍待验证。

## 唯一当前技术基线

本文件是当前唯一技术基线入口。用户确认的 [MVP_PRD_v0.2.md](MVP_PRD_v0.2.md) 是产品规则基线；本文件把已确认技术决策、代码落点、测试入口和实现状态收敛为一个当前状态。专项文档提供详细设计和证据，不形成另一套当前选型：

- 产品规则以 `MVP_PRD_v0.2.md` 为准。
- [TECH_DECISIONS_v0.1.md](TECH_DECISIONS_v0.1.md) 记录用户确认、技术探索过程和验收状态；技术基线的当前汇总以本文件为准。
- 数据字段、约束和关系以 [DATA_MODEL_v0.1.md](DATA_MODEL_v0.1.md) 及唯一 schema [migrations/001_initial.sql](migrations/001_initial.sql) 为准。
- 组件与运行边界以 [TECH_ARCHITECTURE_v0.1.md](TECH_ARCHITECTURE_v0.1.md) 为准。
- 本地验证命令和结果以 [TECH_VALIDATION_v0.1.md](TECH_VALIDATION_v0.1.md) 与独立 QA 报告为依据；旧探索说明只保留历史兼容入口。

`migrations/001_initial.sql` 是业务对象的唯一 SQL 语义来源，由 `alembic/versions/0001_initial_schema.py` 加载；`exploration/migrations/` 不再保存副本。`app/model.py` 是旧标准库规则回归 helper；正式业务链路使用 `app/models`、`app/repositories`、`app/application` 和 `app/worker`，二者不维护两套正式应用 schema。

## 已确认的 V0 技术边界

V0 采用 Python 3.12、FastAPI、Jinja2/HTMX、SQLAlchemy/Alembic 和 SQLite WAL；Web 与一个采集 worker 分进程运行在同一台机器。当前首切片已实现正式 persistence、ORM 映射、application service、离线 Mock adapter、独立 worker、启动路径/schema 校验和最小 Web/会话模块；普通 Web/worker 启动不会创建缺失运行目录、空数据库或隐式 schema，只有显式初始化命令允许创建；真实平台 adapter、生产凭据和部署仍未实现或验证。

观测范围是官方联网问答 Agent Collab API Custom 的独立观测范围，不等同豆包 App/Web。真实 API 接入、凭据、费用、平台响应、证据许可和保存边界仍待 Research 与阶段 B 受控试测；本地 mock 不产生网络请求或费用。

## 代码落点

| 责任 | 当前落点 | 状态 |
| --- | --- | --- |
| 正式 SQLite 连接、WAL、外键和事务 | `app/persistence/database.py` | 已实现；Alembic 空库升级已测 |
| 正式 ORM 与迁移 | `app/models/`、`alembic/`、`migrations/001_initial.sql` | 已实现；约束/触发器/视图由唯一 SQL 来源加载 |
| 项目、问题版本、启停、运行幂等与快照 | `app/application/services.py`、`app/repositories/` | 已实现；集成测试已覆盖 |
| Mock 采集、证据、请求尝试、终态和租约恢复 | `app/adapters/acquisition/mock.py`、`app/worker/` | 已实现；不访问网络、不产生费用 |
| 启动路径、目录边界和 Alembic schema 只读校验 | `app/runtime.py`、`scripts/run_web.py`、`scripts/run_worker.py` | 已实现；未初始化普通启动无副作用 |
| 旧规则回归与测试 seed | `app/model.py`、`app/testing.py` | 保留兼容回归，不是正式新链路 |
| 演示 seed | `app/testing.py` | 仅测试使用 |
| 正式可复用测试 | `tests/test_model.py`、`tests/test_independent.py` | 已建立，临时 DB 独立隔离；后者由独立 QA 维护 |
| 统一测试入口 | `scripts/run_tests.py` | 已建立，失败返回非零；支持 `python -O` |
| HTTP 页面、单 worker、会话认证、CSRF | `app/web/`、`scripts/run_web.py`、`scripts/run_worker.py` | 已实现代码；Web 最终独立 QA 仍需复验 |
| 本地目录 OS ACL、部署和备份 | `scripts/run_web.py` 专用目录/secret 保护；部署与备份尚未建立 | 专用目录保护已实现；非全面部署安全验证 |
| Custom API adapter、真实证据与费用 | 尚未建立 | 待 Research/受控试测 |

模型层已包含单活动运行、幂等键、不可变快照、请求尝试与题级状态分离、租约心跳、防陈旧 worker 写入、完整计划聚合、证据可审查门槛、判断历史、CR-01 按题资格、证据过期失格和中断恢复。未知外部请求不会自动重试。

## 正式运行命令

在仓库根目录执行（Windows 使用仓库 `.venv`）：

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -v
.venv\Scripts\python.exe scripts/run_tests.py
```

Web/worker 运行目录必须显式初始化。设置 `GEO_DATA_DIR`、`GEO_DATABASE_URL` 和 `GEO_SECRET_FILE` 指向同一专用目录后执行：

```powershell
.venv\Scripts\python.exe scripts\run_web.py --init-secret
.venv\Scripts\python.exe scripts\run_web.py --init-db
.venv\Scripts\python.exe scripts\run_web.py
.venv\Scripts\python.exe scripts\run_worker.py --once
```

worker 每请求默认 120 秒、每轮默认 900 秒；可通过 `GEO_WORKER_REQUEST_TIMEOUT`/`GEO_WORKER_RUN_TIMEOUT` 或 `--request-timeout-seconds`/`--run-timeout-seconds` 调整实现参数。未知请求不自动重发，长请求期间维护 lease heartbeat。

两条命令均在测试失败时返回非零；测试使用标准库 `unittest` 和每例独立临时 SQLite 数据库。两个历史入口的职责不同：

```powershell
python .\exploration\validate_model.py
python .\exploration\qa_adversarial.py
```

`validate_model.py` 是薄包装，转发正式 9 项测试；`qa_adversarial.py` 运行 4 组历史对抗检查并复用正式 helper。二者都不代表真实平台、费用、保存许可或部署安全已验证。

## 当前验证状态

旧标准库套件和历史独立 QA 仍按 [TECH_REVIEW_v0.1.md](TECH_REVIEW_v0.1.md) 记录；本次首切片新增 `tests/integration/`，覆盖 Alembic、正式 service、worker、证据、恢复和启动命令。冻结前工程定向自测为 33 项通过；独立 QA 基线为 25/25，worker/runtime 新公开行为独立验收为 4/4，具体范围见 [TDD_BASELINE_RECHECK_2026-10-05.md](docs/testing/TDD_BASELINE_RECHECK_2026-10-05.md) 和 [TDD_ACCEPTANCE_2026-10-05.md](docs/testing/TDD_ACCEPTANCE_2026-10-05.md)。当前全量发现还包含并行 Web 功能验收，其中 5 个清空字段用例仍失败；因此不能宣称整个 Web/HTTP 新 TDD 行为或整套发现通过，也不证明真实平台采集或部署安全通过。

仍未验证：真实 API、慈溪实际采集、凭据和费用、证据保存许可、Web/HTTP 新行为的最终独立 QA、部署访问控制、备份恢复和部署安全。
