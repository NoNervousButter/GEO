# TDD 基线复核记录

日期：2026-10-05  
角色：独立 QA  
范围：首个正式 SQLAlchemy/Alembic/Web slice 的现有 25 项套件。按当前约定排除仍在开发中的 `tests/integration/test_tdd_*.py`。

## 结论

**Passed：25/25**

使用仓库 `.venv` 的 Python 3.12 执行原有套件，命令为：

```text
.venv\Scripts\python.exe -m unittest tests.test_model tests.test_independent tests.integration.test_slice_01_qa tests.integration.test_orm_integration tests.integration.test_worker_integration tests.integration.test_web_engineering -v
```

实际结果：`Ran 25 tests in 6.227s`、`OK`、进程退出码 `0`。

## RED 复现

在修正 QA 测试前执行 `tests.integration.test_slice_01_qa`，实际结果为 8 项中 7 项通过、1 项失败：

```text
FAIL: test_web_uses_formal_services_and_rejects_bad_csrf
AssertionError: '&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;' not found
```

页面由 Jinja 输出了等价的 `&#34;` 实体。失败来自测试把一种合法 HTML 实体序列化形式当成唯一字面结果，属于测试误报，不是业务行为失败。

同次运行还实际观察到 worker 重启测试的两个 `ResourceWarning`：`process.stdout` 与 `process.stderr` 未关闭。

## QA 测试修正

修改文件：[tests/integration/test_slice_01_qa.py](../../tests/integration/test_slice_01_qa.py)

- 用标准库 `HTMLParser(convert_charrefs=True)` 观察最终 HTML 的项目标题文本，验证浏览器语义得到原始恶意输入文本。
- 只在用户项目名称的 `h3` 内容范围内收集并断言没有 `script`、`iframe`、`object`、`embed` 或事件/`javascript:` 属性；没有仅通过 `unescape` 掩盖 XSS，也不会把页面未来合法的 HTMX 静态脚本当成缺陷。
- 为被终止的 worker 进程增加统一清理，确保进程及 stdout/stderr 管道关闭。
- 未修改业务代码、未调用私有查表接口、未模拟内部 service；测试仍通过已确认的页面/HTTP 与 application service 公开入口。

定向复核命令：

```text
.venv\Scripts\python.exe -m unittest tests.integration.test_slice_01_qa.Slice01FormalBoundaryTests.test_web_uses_formal_services_and_rejects_bad_csrf tests.integration.test_slice_01_qa.Slice01FormalBoundaryTests.test_worker_restart_closes_unknown_request_and_pending_item -v
```

实际结果：`Ran 2 tests in 2.827s`、`OK`、进程退出码 `0`，未再出现资源未关闭警告。

## 覆盖范围

25 项包含：迁移后正式数据库与快照、项目配置与问题启用规则、并发幂等、登录/CSRF/HTML 输出、真实 worker 成功与部分失败、worker 重启恢复、租约失效保护、ORM 历史快照、worker 证据写入与终态、Web 轮询终态。

## 限制与剩余风险

- `tests/integration/test_tdd_slice01.py` 与 `tests/integration/test_tdd_worker_runtime.py` 属于并行开发中的新 TDD 测试，本次按要求未纳入 25 项基线结论。
- 本次未执行真实外部 API、凭据或付费调用。
- 本次未进行冻结后对象显示、项目编辑、逐题快照元数据、HTMX 状态轮询及 worker 截止/心跳新行为的最终公开 seam 验收；需待 Main Agent 冻结两个开发工程后再做独立验收与回归。
- 运行中出现已知依赖/配置弃用提示（Starlette `httpx` 提示、Alembic `path_separator` 提示），未导致测试失败。
