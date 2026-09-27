# V0 本地技术独立复验报告 v0.1

日期：2026-09-25
复验角色：product_testing / technical QA
复验基线：`migrations/001_initial.sql`、`app/db.py`、`app/model.py`、`app/testing.py`、`tests/`、`scripts/run_tests.py`

## 1. 结论

本轮冻结后的本地技术回归：**Passed**。

- 正式测试共 9 项：`tests/test_independent.py` 5 项，`tests/test_model.py` 4 项。
- `python scripts/run_tests.py`：9/9 通过，退出码 0。
- `python -m unittest discover -s tests -v`：9/9 通过，退出码 0。
- `python -O scripts/run_tests.py`：9/9 通过，退出码 0。
- 历史兼容入口普通模式与 `-O` 均通过：形式验证入口执行正式 9 项；对抗入口 4/4 组通过。

上述命令均使用临时 SQLite 数据库，不访问网络、不读取凭据、不产生平台费用。正式测试使用 `unittest` 断言，不依赖会被 `python -O` 移除的裸 `assert`。

这份结论只覆盖本地持久化和业务规则 helper。它不代表完整 Web/UI、真实 Custom API、豆包 App/Web、费用/许可、worker 部署或访问控制已经通过。

## 2. 实际执行记录

| 命令 | 实际结果 |
| --- | --- |
| `python scripts/run_tests.py` | 9/9，退出码 0 |
| `python -m unittest discover -s tests -v` | 9/9，退出码 0 |
| `python -O scripts/run_tests.py` | 9/9，退出码 0 |
| `python .\exploration\validate_model.py` | 正式 9 项通过，退出码 0 |
| `python .\exploration\qa_adversarial.py` | 4/4 对抗组通过，退出码 0 |
| `python -O .\exploration\validate_model.py` | 正式 9 项通过，退出码 0 |
| `python -O .\exploration\qa_adversarial.py` | 4/4 对抗组通过，退出码 0 |
| 临时故意失败测试 + `python scripts/run_tests.py` | 预期退出码 1；随后已删除临时文件 |
| 临时空测试目录调用 runner | 输出 `No tests discovered`，预期结果码 2 |

历史入口现在只作为兼容命令：`exploration/validate_model.py` 转调 `app.legacy_validation`，后者运行正式 `tests/`；唯一 schema 是 `migrations/001_initial.sql`。`exploration/qa_adversarial.py` 保留 4 组独立对抗夹具，并调用 `app.model` 的实际 helper，不维护旧 schema 副本。

## 3. 正式测试覆盖

`tests/test_independent.py` 覆盖：

- 计划题数与实际题数不一致时聚合保持不可终结；跨问题版本和跨请求尝试的关联写入被拒绝。
- 运行快照不可改写；判断版本历史不可更新或删除。
- 两个真实 SQLite 连接并发调用 `start_run` 时只返回同一运行并保留一条记录。
- CR-01 逐题资格：行动后基线实质判断修订只使对应题失格；当前证据失效阻止该题闭环且不改写历史采集终态；行动前启动和未完成复测均失格。
- SQLite WAL 初始化失败时，已创建的连接被关闭，避免连接泄漏。

`tests/test_model.py` 覆盖：

- 单连接幂等、UUID 运行标识、快照和成功/部分成功聚合。
- 陈旧 worker 的 lease 与心跳/写入保护。
- 只有当前可审查证据允许确定人工判断。
- 中断恢复把未知请求标记为 abandoned/failed，把未发起题标记为 not executed。

## 4. 对抗入口结果

`qa_adversarial.py` 的 4 组实际结果均为 PASS：

1. 完整计划集合参与聚合，不完整集合不能成功终结。
2. 运行项、问题版本、证据、请求尝试、运行快照和判断历史的归属及追加保护。
3. 两个真实 SQLite 连接调用实际 `start_run` helper 的并发幂等。
4. CR-01 合格题、行动后实质修订、证据失效、行动时序、未结束复测和未执行行动。

## 5. 结论边界与剩余风险

本地回归已覆盖当前技术基线中可由模型 helper 和 SQLite schema 验证的规则，最终状态为 **Passed**。没有发现需要返回开发修复的本地缺陷。

以下属于产品实现或外部能力范围，未纳入本轮本地回归，因此保持未验证：

- Web 页面、表单校验、关键页面状态和完整浏览器流程。
- 官方联网问答 Agent Collab API 的真实响应、SSE 字段、费用、限流、请求幂等和证据许可。
- 浙江省宁波市慈溪市真实采集与豆包消费端等价性。
- 单 worker 部署、认证、CSRF、ACL、备份恢复和真实凭据隔离。

这些限制不会降低本轮本地测试结论，但在对应功能或真实试测开始前不能标记为通过。
