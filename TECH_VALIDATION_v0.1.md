# V0 技术验证记录 v0.1

日期：2026-10-05
状态：旧规则回归通过；首个正式 ORM/service/worker/runtime 切片已完成自测，Web/HTTP 最终独立复验仍待完成，真实平台与部署安全仍未验证。

## 1. 本轮结论

当前可执行技术基线位于 [TECH_BASELINE.md](TECH_BASELINE.md)。旧规则回归实现位于 `app/model.py`；首切片正式连接、ORM、迁移、service、mock worker 分别位于 `app/persistence/`、`app/models/`、`alembic/`、`app/application/` 和 `app/worker/`。唯一 SQL 语义来源是 `migrations/001_initial.sql`，`exploration/` 入口仅兼容旧命令。

冻结前工程定向测试实际执行 33 项通过，验证了：运行幂等和 UUIDv4 记录、双连接并发、完整计划数聚合、跨对象关联保护、运行快照与判断历史保护、CR-01 按题资格、证据/判断门槛、中断恢复、租约归属、worker 请求/整轮截止、长请求 lease 续租、启动前 schema/目录校验，以及连接初始化失败后的关闭。独立 QA 基线 25/25、worker/runtime 新公开行为 4/4，具体范围见第 6 节链接。当前全量发现包含并行 Web 功能验收，其中 5 个清空字段用例仍失败；不把 33 项定向结果写成整套发现或最终 Web 独立通过。

这些结果只证明本地 SQLite、正式离线 service/worker 链路、启动边界和服务规则。它们不证明联网问答 Agent Collab API、豆包 App/Web、真实证据保存许可、价格、限流、外部 exactly-once、部署访问控制或部署安全。

## 2. 实现与验证落点

| 内容 | 实现 | 验证 |
| --- | --- | --- |
| Alembic 空库迁移、完整 SQL 约束/触发器/视图 | `alembic/versions/0001_initial_schema.py`、`migrations/001_initial.sql` | integration smoke，重复 upgrade 可运行 |
| 正式 ORM/service 项目、问题版本、运行快照与幂等 | `app/models/`、`app/application/`、`app/repositories/` | `tests/integration/test_orm_integration.py` |
| Mock worker 请求尝试、证据哈希、终态和过期租约恢复 | `app/adapters/acquisition/mock.py`、`app/worker/` | `tests/integration/test_worker_integration.py` 与 QA slice |
| worker 请求/整轮截止、长请求续租和启动前校验 | `app/worker/`、`app/runtime.py`、`scripts/run_worker.py`、`scripts/run_web.py` | `tests/integration/test_tdd_worker_runtime.py`；独立 QA 4/4 |
| SQLite WAL、外键、busy timeout、schema 初始化 | `app/db.py`、`migrations/001_initial.sql` | 独立连接测试 |
| 运行创建、幂等、快照和计划聚合 | `app/model.py` | 正式测试 + 独立 QA |
| 证据可审查门槛、判断版本和 CR-01 | `app/model.py` | 正向/负向逐题测试 |
| 恢复、租约和陈旧 worker 防写 | `app/model.py` | 正式测试 |
| 测试 seed | `app/testing.py` | 每例临时数据库 |
| 统一入口 | `scripts/run_tests.py` | 普通模式和 `python -O` |

运行命令（Windows 使用仓库 `.venv`）：

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -v
.venv\Scripts\python.exe scripts/run_tests.py
.venv\Scripts\python.exe -O scripts/run_tests.py
```

初始化和启动命令见 [README.md](README.md)；普通 Web 启动要求专用目录 marker、secret、已有 SQLite 文件和当前 Alembic revision，worker 启动要求专用数据目录、已有 SQLite 文件和当前 Alembic revision，只有 `--init-secret`/`--init-db` 显式创建初始化资源。worker 默认每请求 120 秒、每轮 900 秒，这些是实现参数，不是用户批准的真实 API 预算或费用上限。

测试失败返回非零；测试发现数为零时入口返回 2。每例测试在 finally/cleanup 中关闭连接，避免失败时遗留 Windows SQLite 文件锁。

## 3. 已验证规则

- `start_run` 使用短 `BEGIN IMMEDIATE` 事务，在同一事务中回查幂等键、固定快照并物化全部 `PENDING` 题。同一项目最多一个活动运行。
- 正式运行和题目使用 UUIDv4；可读前缀 ID 只存在于测试 seed 或历史夹具。
- `CAPTURED_REVIEWABLE`、`CAPTURED_UNREVIEWABLE`、`FAILED` 和 `NOT_EXECUTED` 分开保存；计划数与实际物化题数不一致时禁止终结。
- 请求尝试的 `STARTED` 与题级 `RUNNING` 分开保存；未知请求恢复为 `ABANDONED/OUTCOME_UNKNOWN`，未发起题恢复为 `NOT_EXECUTED`，不自动重试。
- 确定人工判断要求当前可用且捕获时可审查的主证据；判断历史追加保存，当前版本单独维护。
- CR-01 重新读取运行、实验、题快照、证据和判断事实，按题返回原因；至少一题合格即可，单题失格不会连坐；行动后的基线实质修订或证据过期会使对应题失格。
- `connect_database` 在任一必须的 PRAGMA 失败时关闭已创建连接后再抛错；正式测试覆盖该失败路径。

## 4. 历史兼容入口

以下命令仍可运行，但职责不同：

```powershell
python .\exploration\validate_model.py
python .\exploration\qa_adversarial.py
```

`validate_model.py` 是薄包装，转发正式 9 项测试；`qa_adversarial.py` 运行 4 组历史对抗检查并复用正式 helper。它们不维护第二套 schema 或业务规则。

## 5. 未验证边界

- 尚未进行真实 API 请求、慈溪市中文本地服务实测、凭据配置、费用/配额核验、平台错误与计费重试验证。
- Custom adapter 仍须在真实接入前拒绝 1～100 字符之外的 Query，并在流式场景汇总完整回答、来源和最终 usage；这些契约尚未通过真实请求验证。
- FastAPI 页面、单 worker 进程、会话认证和 CSRF 已有代码；Web/HTTP 新行为的最终独立 QA 尚待 Main 冻结后执行。Web 已实现专用目录 marker、secret 文件和当前用户 ACL 保护；这不等于全面部署安全验证。备份恢复和部署访问检查尚未执行。

## 6. QA 结果

旧正式代码和测试目录的独立 QA 结果仍见 [TECH_REVIEW_v0.1.md](TECH_REVIEW_v0.1.md) 与 [exploration/TECH_QA_REPORT_v0.1.md](exploration/TECH_QA_REPORT_v0.1.md)。当前基线复核见 [docs/testing/TDD_BASELINE_RECHECK_2026-10-05.md](docs/testing/TDD_BASELINE_RECHECK_2026-10-05.md)，报告原有 25/25 通过；worker/runtime 新行为见 [docs/testing/TDD_ACCEPTANCE_2026-10-05.md](docs/testing/TDD_ACCEPTANCE_2026-10-05.md)，报告 4/4 通过。该 worker 报告明确不覆盖 Web HTTP 最终验收；本节不提前宣称整个切片独立通过。
