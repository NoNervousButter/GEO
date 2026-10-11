# TDD 独立验收记录

日期：2026-10-05  
角色：独立 QA  
当前阶段：worker/runtime 与 Web 启动边界已通过独立验收；Web 完整表单清空仍有业务缺陷，需修复后最终回归。

## 当前结论

**Worker scope: Passed（4/4）；Web startup scope: Passed（5/5）；Web functional scope: Failed（3/4）**

独立测试文件：[tests/integration/test_tdd_acceptance_qa.py](../../tests/integration/test_tdd_acceptance_qa.py)。测试只通过已确认的 Alembic、worker 启动命令和 application service 查询入口；使用临时 SQLite 与离线 MockAdapter，不访问真实 API、凭据或付费服务。

执行命令：

```text
.venv\Scripts\python.exe -m unittest tests.integration.test_tdd_acceptance_qa.WorkerAcceptanceTests -v
```

实际结果：`Ran 4 tests in 4.720s`、`OK`、退出码 `0`。

## 已验证行为

- 单请求截止：CLI 返回正常终态，正在执行的题为 `FAILED`，service 查询可见 deadline 原因。
- 整轮截止与聚合：三题计划中，先完成题保持 `CAPTURED_REVIEWABLE` 与证据；当前未知题为 `FAILED`；未发出题为 `NOT_EXECUTED`；运行聚合为 `PARTIAL_SUCCESS`，完成计数为 3。
- 长请求续租：lease 为 1 秒、请求约 1.35 秒时，worker 仍能完成为 `SUCCESS`，证据可从 service 查询读取。
- 未初始化启动：缺失专用数据目录和数据库时，worker 非零退出并报告 `not initialized`，不会创建目录或数据库文件。

三题截止测试根据创建 run 后由公开 `get_run` 返回的计划顺序选择慢题，并按题目文本匹配结果，避免依赖相邻创建时间或直接查表。

## Web 启动边界

独立测试同样位于 `tests/integration/test_tdd_acceptance_qa.py`，通过真实 `scripts/run_web.py` 子进程、临时专用目录和测试端口验证：

- 缺失数据目录正常启动拒绝，目录和数据库均未创建：通过。
- 仅 `--init-secret` 后正常启动拒绝缺失数据库，未产生空 SQLite 文件：通过。
- `--init-secret --init-db` 后启动真实 Web 进程，HTTP `GET /login` 返回 200 且页面包含登录入口：通过。
- 初始化后设置 `GEO_BIND_HOST=0.0.0.0`：被 loopback 约束拒绝：通过。

### 已修复并回归：已有未标记目录会被初始化接管

- 严重程度：High（启动边界/数据安全）。
- 前置条件：使用独立临时目录；目录已存在且包含 `keep.txt`，没有 `.geo-v0-data` marker、secret 或数据库。
- 复现步骤：执行 `python scripts/run_web.py --init-secret`，环境变量指向该目录。
- 预期结果：非零退出，提示目录未标记；原文件不变，marker、secret、数据库均不生成。
- 修复后实际结果：非零退出，原文件保持不变，marker、secret、数据库均未生成。
- 回归证据：`WebRuntimeAcceptanceTests` 共 5 项通过。

### Web 功能验收

- 运行快照保留旧正式标识、机构标识、别名和关系核对状态，编辑后的后续运行使用新配置：通过。
- 隐藏动作 token：同页重复提交返回同一 run，新页面 token 可发起下一次 run：通过。
- 真实 Chrome headless：活动页面初始存在 `hx-get`；worker 完成后浏览器自身轮询更新为 `SUCCESS`，终态节点移除 `hx-get`；终态后继续等待 4.2 秒，两个以上轮询周期内 `/runs/{id}/status` 资源请求计数保持不变：通过。
- 完整编辑表单清空：提交空的正式标识、机构名称/标识、关系，并选择 `alias_status=none` 且保留旧别名输入时，当前实现抛出 `sqlalchemy.exc.IntegrityError`，尝试写入不满足数据库约束的 `verification_status='RETIRED'`。该测试目前失败，待 Web 修复后回归。

## 限制与待办

- 完整表单清空缺陷修复前，Web functional scope 不能判定 Passed；修复后需重跑该失败测试及完整 QA/回归套件。
- 本轮只证明离线 MockAdapter 的截止、续租和终态收敛；真实 Custom API adapter 尚未接入。
- 开发工程的既有测试通过不等同于独立验收通过；本记录结论仅针对上列 4 个公开行为。
