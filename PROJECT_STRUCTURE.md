# 项目文件结构梳理 v0.1

日期：2026-10-05
状态：结构审计稿；worker/runtime 启动切片已冻结，Web/HTTP 仍由 Main Agent 组织最终独立验收；本文件不改变产品基线、路线图或 AGENTS.md。

## 1. 结构结论

当前仓库保留可执行的标准库 SQLite 领域规则和历史回归，并已补齐首个正式 SQLAlchemy/Alembic、application service、离线 mock worker 与最小 FastAPI Web 切片。`app/runtime.py` 为 Web/worker 可复用的启动路径与 schema 只读校验入口；普通启动不创建缺失目录、空数据库或隐式 schema。现有 app/model.py 仍是规则回归依据，不能作为新 ORM/application/worker 链路的替代实现。

首个开发切片采用纵向方式：从空库迁移开始，经 SQLAlchemy/repository、application 创建项目和问题版本、手动幂等运行、独立 mock worker、证据和运行终态，到最小认证/CSRF 页面查看。mock 只验证本地领域链路，不表示真实 Custom API 已接入，也不表示真实监测 Web 已验收。

唯一当前技术入口是 [TECH_BASELINE.md](TECH_BASELINE.md)。产品规则以 [MVP_PRD_v0.2.md](MVP_PRD_v0.2.md) 为准；路线图以 [ROADMAP_v0.1.md](ROADMAP_v0.1.md) 为阶段安排；本文件只说明代码结构和迁移关系。

## 2. 当前目录审计

| 当前路径 | 现状 | 处理关系 |
| --- | --- | --- |
| app/db.py | 标准库 SQLite 连接、WAL/外键、schema 初始化 | 保留为旧模型验证连接入口；新 ORM 链路使用 app/persistence/，避免导入冲突 |
| app/model.py | 标准库 SQL helper，含运行、快照、证据、判断、CR-01、租约和恢复规则 | 保留作为规则回归依据；新 application/service 必须通过 ORM/repository 实现 |
| app/testing.py | demo seed 和测试夹具 | 仅测试使用，不被 Web/worker 生产代码依赖 |
| app/legacy_validation.py | 旧验证入口转发器 | 保留兼容入口，不增加业务规则 |
| migrations/001_initial.sql | 当前唯一原始 SQL schema | 作为语义基准；正式 ORM 落地后由 Alembic 成为应用迁移入口 |
| tests/test_model.py | 标准库 helper 测试 | 保留旧规则回归，不能替代新 ORM 集成测试 |
| tests/test_independent.py | 独立 QA 的模型/入口回归 | 保留；新集成测试另设文件，不修改 QA 独占文件 |
| scripts/run_tests.py | 统一 unittest discover 入口 | 保留；失败非零、空测试 exit 2 |
| exploration/ | 历史验证脚本、报告和说明 | 保留历史/兼容层，不增加新业务代码或第二套 schema |
| 根目录 Markdown | PRD、Brief、数据获取、数据模型、架构、验证、决策和路线图 | TECH_BASELINE 是当前技术入口，专项文档提供细节和证据 |

正式依赖由 `requirements.in`/`requirements.txt` 锁定，`.venv` 为本地安装位置；`alembic.ini`、`app/web/`、`app/worker/` 和 `tests/integration/` 已建立。真实平台 adapter、部署和 OS ACL 仍不在本切片范围。

## 3. 目标结构

    .
    ├── app/
    │   ├── persistence/         正式 SQLAlchemy engine/session 和事务边界
    │   ├── models/              SQLAlchemy ORM 模型
    │   ├── repositories/        持久化读写
    │   ├── application/         创建项目、运行和查看状态等用例
    │   ├── domain/              状态、聚合、租约和 CR-01
    │   ├── adapters/acquisition/ adapter contract 和 MockAdapter
    │   ├── worker/              单 worker、认领、心跳、逐题处理和恢复
    │   ├── runtime.py           启动路径与当前 Alembic schema 的只读校验
    │   ├── web/                 FastAPI、认证、CSRF、Jinja/HTMX
    │   └── config.py
    ├── alembic/
    │   ├── env.py
    │   └── versions/
    ├── templates/
    ├── static/
    ├── tests/
    │   ├── test_model.py
    │   ├── test_independent.py
    │   └── integration/
    │       ├── __init__.py
    │       ├── test_orm_integration.py
    │       ├── test_worker_integration.py
    │       ├── test_slice_01_qa.py
    │       ├── test_tdd_slice01.py
    │       ├── test_tdd_worker_runtime.py
    │       └── test_web_engineering.py
    └── scripts/
        ├── run_tests.py
        ├── run_web.py
        └── run_worker.py

目标目录是分层边界，不要求首切片一次性实现全部目录。首切片至少需要正式 persistence/models/repositories/application/domain/adapters/worker/web、alembic、templates、tests/integration 和运行脚本。

## 4. 保留、迁移与兼容规则

1. AGENTS.md、MVP_PRD_v0.2.md、ROADMAP_v0.1.md、Product Brief 和现有专题文档不搬迁、不改名。
2. migrations/001_initial.sql 的表、约束、索引和触发器是 ORM/Alembic 迁移的语义对照。正式应用运行只使用 Alembic 管理的 schema 版本，不能维护两套生产 schema。
3. app/model.py、app/db.py 和 exploration/旧入口继续用于规则回归。新代码不得从 Web 或 worker 调用旧 helper 作为正式链路捷径；业务语义应迁入 domain/application，并由新链路测试覆盖。
4. 现有测试继续运行。新测试使用独立临时数据库；QA 独占文件和报告由 product_testing 维护。
5. 真实平台 adapter 不在首切片实现；首切片使用显式标记为 mock 的本地 adapter，不读取真实凭据、不访问网络、不产生费用。
6. 新 ORM 链路通过独立集成测试后，再决定旧标准库 helper 是否仅保留兼容回归；此前不删除旧 helper。

## 5. 正式后端领域链路落点

| 链路 | 正式职责 | 首切片验收证据 |
| --- | --- | --- |
| 空库迁移 | Alembic revision 加载当前 SQL schema 的全部约束、触发器和视图；正式 persistence 模块集中配置 SQLite | 空临时库可迁移，schema 版本可查，约束有效 |
| 项目与问题版本 | SQLAlchemy models、repository、application service | 可创建项目、scope、启用问题和版本；历史不被覆盖 |
| 手动运行 | application service 校验幂等键、活动运行、快照和题计划 | 并发提交只得到一个运行，快照可读 |
| mock worker | 独立进程认领任务，使用 MockAdapter，记录请求尝试、证据和题级终态 | 实际启动 worker 后完成逐题处理并聚合运行终态 |
| 恢复 | 过期租约恢复；未知请求失败，未发起题未执行；陈旧租约拒绝写入 | 重启和陈旧 lease 集成测试通过 |
| 最小页面 | FastAPI + Jinja/HTMX 提供本机登录、CSRF、项目/运行状态查看 | 未授权拒绝，授权操作者能查看 mock 运行、证据和终态 |

新链路集成测试必须从空临时数据库开始，通过 Alembic、SQLAlchemy、application service、实际 worker 和 mock adapter 完成闭环；不得只调用 app/model.py 并称为 ORM/worker 集成。

## 6. 首切片范围与边界

首切片包含：

- 空库 Alembic 初始化和正式 SQLAlchemy ORM/repository；
- 创建一个项目、一个监测 scope、至少一个启用问题及问题版本；
- 手动创建运行，使用幂等键和不可变快照；
- 启动独立 mock worker，逐题处理并落证据；
- 运行终态和题级失败/未执行收敛；
- worker 恢复、租约和重复提交集成验证；
- 最小本机登录、会话、CSRF 和运行/证据查看页面；
- 集成测试和统一测试入口。

首切片不包含真实 Custom API、真实费用、正式监测能力、自动调度、多用户、多租户、完整配置后台、自动判断、自动归因、备份部署服务或商业化功能。

## 7. 可运行验收入口

现状回归继续使用：

    .venv\Scripts\python.exe scripts/run_tests.py
    .venv\Scripts\python.exe -m unittest discover -s tests -v

首切片的工程验收入口为：

    .venv\Scripts\python.exe -m unittest tests.integration.test_orm_integration -v
    .venv\Scripts\python.exe -m unittest tests.integration.test_worker_integration -v
    .venv\Scripts\python.exe -m unittest tests.integration.test_web_engineering -v
    .venv\Scripts\python.exe -m unittest tests.integration.test_tdd_worker_runtime -v
    .venv\Scripts\python.exe scripts/run_tests.py

初始化和启动入口为（PowerShell）：

    $env:GEO_DATA_DIR = (Join-Path (Get-Location) "data-v0")
    $env:GEO_DATABASE_URL = "sqlite:///" + ((Join-Path $env:GEO_DATA_DIR "geo.sqlite3") -replace '\\','/')
    $env:GEO_SECRET_FILE = Join-Path $env:GEO_DATA_DIR "local-secret"
    .venv\Scripts\python.exe scripts/run_web.py --init-secret
    .venv\Scripts\python.exe scripts/run_web.py --init-db
    .venv\Scripts\python.exe scripts/run_web.py
    .venv\Scripts\python.exe scripts/run_worker.py --once

普通 Web 启动要求数据目录 marker、secret、数据库文件和当前 Alembic revision 已存在；worker 启动要求专用数据目录、数据库文件和当前 Alembic revision，worker 不依赖 Web marker。只有 `--init-secret`/`--init-db` 显式允许创建初始化资源。TDD 过程见 `docs/development/TDD_EXECUTION_2026-10-04.md`、`docs/development/TDD_WORKER_CYCLES_2026-10-05.md`；独立 QA 入口和结论见 `docs/testing/TDD_BASELINE_RECHECK_2026-10-05.md`、`docs/testing/TDD_ACCEPTANCE_2026-10-05.md`。验收记录必须区分旧 helper 回归、新 ORM/application/worker/mock 集成和最小 Web/认证检查；mock 通过不能写成真实平台采集通过。
