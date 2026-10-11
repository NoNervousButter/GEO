# Worker 运行可靠性 TDD 记录

日期：2026-10-05  
范围：首个 worker/启动命令切片。公开 seam 为 Alembic、worker 启动命令和 application service 查询；测试使用真实子进程、临时 SQLite 和离线 MockAdapter，不读取真实凭据或访问网络。

## 循环 1：未初始化启动拒绝

- RED：`run_worker --once` 会先创建数据目录和 SQLite 文件，随后因 `runs` 表不存在抛出 SQLAlchemy 堆栈；临时目录产生了副作用。
- GREEN：新增 `app.runtime.require_current_schema`。worker 在创建 engine 前校验专用数据目录、SQLite 文件位置、文件存在性和 Alembic revision；失败返回可解释错误并不创建路径或数据库。
- 定向回归：`test_uninitialized_data_dir_is_rejected_without_creating_runtime_files` 通过。

已迁移且数据库文件直接位于 `GEO_DATA_DIR` 的临时库仍可启动。worker 不要求 Web 的目录 marker，因此保留了既有 QA 夹具契约；非法路径、缺失文件和错误 revision 会被拒绝。

## 循环 2：单请求有限截止

- RED：实际 `run_worker` 不支持请求截止参数，长请求只能等待或在内部查询阶段失败。
- GREEN：`Worker` 以 daemon 请求线程执行 adapter，并在 `collection_timeout_seconds` 到期后把正在执行的 attempt 记为 `ABANDONED`、`UNKNOWN_OUTCOME`，题级记为 `FAILED`；尚未 dispatch 的题记为 `NOT_EXECUTED`，不自动重发。命令支持 `--request-timeout-seconds`，配置项为 `GEO_WORKER_REQUEST_TIMEOUT`，默认实现值为 120 秒。
- 定向回归：`test_long_request_reaches_unknown_failure_before_adapter_finishes` 通过，返回的正式 `RunService.get_run` 状态为 `FAILED`。

## 循环 3：长请求租约心跳

- RED：lease 为 1 秒、请求耗时 1.4 秒时，结果返回后写回被判定为陈旧 lease。
- GREEN：外部 adapter 等待期间以短事务维护 heartbeat 和 lease expiry；心跳不持有外部请求事务，陈旧 lease 仍拒绝写入。
- 定向回归：`test_long_request_keeps_lease_alive_until_formal_completion` 通过，运行状态为 `SUCCESS`。

## 循环 4：整次运行 deadline 与聚合

- RED：CLI 不支持整次运行 deadline 和按题离线延迟，无法验证“前题已完成、后题超时”的完整计划聚合。
- GREEN：加入独立的 `run_timeout_seconds`/`GEO_WORKER_RUN_TIMEOUT`（默认实现值 900 秒）与 `--run-timeout-seconds`；MockAdapter 支持按题延迟以构造离线边界。运行 deadline 超时会保留已完成证据，将当前未知请求和未发起题收敛为终态，并按完整计划聚合 `SUCCESS`、`PARTIAL_SUCCESS` 或 `FAILED`。
- 定向回归：`test_run_deadline_preserves_completed_evidence_and_aggregates_partial_success` 通过，第一题证据保留、第二题 `FAILED`、运行状态为 `PARTIAL_SUCCESS`。

## 冻结前验证

以下 15 项通过：

```text
.venv\Scripts\python.exe -m unittest tests.integration.test_tdd_worker_runtime tests.integration.test_tdd_acceptance_qa.WebRuntimeAcceptanceTests tests.integration.test_tdd_acceptance_qa.WorkerAcceptanceTests -v
```

已知限制：超时后 adapter 调用在线程中被放弃等待，线程不会继续写数据库；真实 Custom API adapter 尚未接入，本记录只证明离线 mock 的启动、截止、租约和终态收敛。

## 循环 5：Web 启动只读边界与目录保护

- RED：实际 `scripts/run_web.py` 普通启动在缺失数据目录时先创建目录，随后因 secret 缺失退出；已有非空未标记目录执行 `--init-secret` 还会返回 0 并写入 marker，形成目录接管风险。独立 QA 首次记录为 Web startup `3/4`，失败用例为 `test_init_rejects_existing_unmarked_directory_without_taking_it_over`，实际断言为返回码应非零但得到 0。
- GREEN：`_prepare_paths` 增加 `allow_create` 边界。普通启动传 `False`，只读检查并在 `app.runtime.require_current_schema` 前拒绝缺目录/缺数据库；显式初始化只对本次新建的专用目录写 marker。已有目录必须已有正确 marker，否则拒绝且不写 marker、不创建 secret、不改 ACL。
- 定向回归：缺目录、secret-only 缺数据库、显式初始化后 HTTP 登录页、非 loopback 拒绝，以及已有未标记目录保护均通过；worker/runtime、自有 Web 启动和 QA worker/Web startup 定向共 15 项通过。

当前完整 Web 功能 QA 仍在进行；并行 Web 功能中的清空字段用例尚未纳入本记录的通过结论。
