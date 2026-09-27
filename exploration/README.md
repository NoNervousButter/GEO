# V0 历史本地技术验证

正式工程入口见根目录 [TECH_BASELINE.md](../TECH_BASELINE.md)。正式测试使用 `tests/` 和 `scripts/run_tests.py`：旧标准库规则回归为 9 项，`tests/integration/` 另覆盖首切片的 ORM/service/worker/Web 边界。本目录保留历史验证命令：`validate_model.py` 转发旧正式 9 项测试，`qa_adversarial.py` 运行 4 组历史对抗检查；二者复用 `app/model.py`，不维护第二套规则或 schema。

本目录仅验证平台无关的持久化、状态与恢复语义，不是产品实现，也不证明联网问答 Agent Collab API、豆包 App/Web 或其他真实平台可用。V0 独立观测范围已确认采用官方联网问答 Agent Collab API（Custom 引擎），但真实响应、费用和保存边界仍待阶段 B。

运行：

```powershell
python .\exploration\validate_model.py
python .\exploration\qa_adversarial.py
```

脚本只使用 Python 3.12 标准库和临时 SQLite 数据库，不访问网络、不读取凭据、不产生费用。它验证：

1. 发起动作幂等与单项目单活动运行；`start_run` 使用 `BEGIN IMMEDIATE`，双连接同幂等键返回同一运行；
2. 运行及问题快照不被当前配置编辑覆盖；
3. 成功、部分成功和失败聚合；
4. 只有当前可用的可审查证据才能形成确定人工判断；
5. 首次确定性判断时间与实质修订时间分离；
6. `evaluate_cr01(db, comparison_id)` 实际按题检查 CR-01 的实验状态、运行终态、发起/采集/判断时序、当前证据、当前判断、可比性和基线实质修订；至少一题合格即可，单题失格不连坐；
7. 比较记录固定引用当时的两次判断版本；
8. 证据过期不改写历史采集终态；
9. 中断恢复将未知请求标为失败、未发起题标为未执行；
10. 外键和 SQLite 完整性检查；问题版本和证据请求尝试的跨题归属、运行快照和判断历史追加保护。

验证夹具中的 `run_<hex>`、`question_<n>` 等 ID 是便于阅读的 mock ID；正式应用使用 RFC 9562 UUID（V0 首选 UUIDv4）。请求尝试的 `status=STARTED` 表示外部请求已开始但结果尚未落库，题级 `collection_status=RUNNING` 表示题目正在执行，两者不能混用。

后续 Custom adapter 必须拒绝 1～100 字符之外的 `Query`，不得静默截断历史问题；如采用 SSE，必须汇总首帧来源、后续回答片段和最终 usage，不能把首帧 `Choices=null` 当作空回答。这些是适配契约要求，当前本地验证未执行真实请求。

外部请求是否允许安全重试取决于候选平台的幂等、计费及错误语义。在这些事实完成核验前，建议不自动重试；操作者可明确发起新运行，并保留原失败记录。
