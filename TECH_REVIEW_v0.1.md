# V0 技术探索独立复验矩阵 v0.1

日期：2026-09-25
复验角色：product_testing / technical QA
依据：[MVP_PRD_v0.2.md](MVP_PRD_v0.2.md)、[TECH_BASELINE.md](TECH_BASELINE.md)、[AGENTS.md](AGENTS.md)

## 1. 当前复验结论

当前本地技术基线：**Passed**。

本结论针对已冻结的 `app/`、`migrations/`、`tests/` 和 `scripts/`。正式测试 9 项全部通过；标准入口、`unittest discover`、`python -O`、历史兼容入口及历史入口的 `-O` 回归均已实际执行。

本矩阵只评价本地规则和持久化实现。完整产品能力的外部 API、Web/UI、部署与安全仍按其自身验收条件执行，不作为本轮本地测试失败项。

## 2. 本地规则覆盖矩阵

| 检查 | 实际覆盖 | 结果 |
| --- | --- | --- |
| 运行计划完整性 | 计划题数、物化题数和聚合终态；不完整集合拒绝终结 | Passed |
| 运行幂等 | 两个真实 SQLite 连接调用 `start_run`；同一幂等键只保留一条运行 | Passed |
| 数据归属 | 问题版本、运行项、证据和请求尝试的跨对象关联拒绝 | Passed |
| 历史保护 | 运行快照不可改写；判断版本只能追加，不能更新/删除 | Passed |
| 采集与判断边界 | 无可审查证据不能形成确定判断；证据失效不回写采集终态 | Passed |
| CR-01 逐题资格 | 行动后实质判断修订使单题失格；其他合格题保留 | Passed |
| CR-01 时间门槛 | 行动前发起复测、未结束复测和未执行行动均不能闭环 | Passed |
| worker 安全边界 | 陈旧 lease 不能心跳或写题；中断时未知请求失败、未发起题未执行 | Passed |
| SQLite 初始化 | WAL 初始化异常时关闭已创建连接 | Passed |
| 测试失败传播 | 临时故意失败测试使统一入口返回退出码 1 | Passed |
| 空测试保护 | 空测试目录返回结果码 2 并输出 `No tests discovered` | Passed |

## 3. 执行入口回归

| 入口 | 实际结果 |
| --- | --- |
| `python scripts/run_tests.py` | 9/9，退出码 0 |
| `python -m unittest discover -s tests -v` | 9/9，退出码 0 |
| `python -O scripts/run_tests.py` | 9/9，退出码 0 |
| `python .\exploration\validate_model.py` | 正式 9 项通过，退出码 0 |
| `python .\exploration\qa_adversarial.py` | 4/4 对抗组通过，退出码 0 |
| 两个历史入口的 `python -O` 版本 | 正常通过，退出码 0 |

测试使用标准库 `unittest` 和每例独立临时 SQLite 数据库；无网络、无凭据、无费用。独立测试文件为 [tests/test_independent.py](tests/test_independent.py)，工程自测为 [tests/test_model.py](tests/test_model.py)。唯一 schema 为 [migrations/001_initial.sql](migrations/001_initial.sql)。

## 4. PRD/AC 范围说明

| 范围 | 本轮结论 |
| --- | --- |
| P-03 运行创建、幂等和题级终态 | 本地 helper Passed；页面和真实采集未测 |
| P-04 证据与采集状态 | 本地状态/关联/失效规则 Passed；真实证据保留未测 |
| P-05 人工判断历史和证据门槛 | 本地 helper Passed；人工操作页面未测 |
| P-06 历史保留 | 本地快照和追加保护 Passed；历史页面未测 |
| P-07/P-08 实验与 CR-01 比较 | 本地 CR-01 资格矩阵 Passed；完整 UI 和真实行动闭环未测 |
| P-09 访问保护 | 技术方案已有文档；实际 Web、认证、CSRF、ACL、备份部署未测，保持待验证 |

P-01/P-02 的完整项目配置页面、问题启停表单和运行前交互也未在本地模型测试中声称通过。它们属于后续应用实现验收范围。

## 5. 外部能力边界

V0 已确认的观测范围是官方联网问答 Agent Collab API Custom 独立观测范围；本地测试没有调用它，也没有调用豆包 App/Web。以下结论仍待 Research 与受控试测：真实响应字段、SSE 汇总、费用、配额、限流、请求幂等、证据许可、慈溪实际采集和消费端等价性。

本地 Passed 不能替代真实平台或部署验收，也不能推导获客因果。进入真实试测时仍需执行凭据、预算、停止条件和数据保护闸门。

## 6. 最终 QA 判断

针对本轮目标“形成唯一当前技术基线、修复验证问题、建立正式测试目录和运行入口”，本地可执行部分已 **Passed**：schema 唯一、业务 helper 唯一、正式 `tests/` 目录和统一 runner 已建立，失败/空集传播已验证，二次冻结后的 9 项独立回归通过。

尚未建立的 Web/API/部署功能不计入本轮测试失败，但在其实现后必须按独立验收重新测试。
