# V0 本地原型独立复验报告 v0.1

日期：2026-09-22  
复验角色：product_testing / technical QA  
范围：`exploration/migrations/001_initial.sql`、`exploration/validate_model.py` 及独立对抗脚本 `exploration/qa_adversarial.py`

## 1. 结论分层

本地验证：**Passed（基线场景）+ Failed（对抗场景发现缺陷）**。

- `python .\exploration\validate_model.py` 实际通过：`PASS: 10 local model checks completed (no network calls, no external credentials).`
- `python .\exploration\qa_adversarial.py` 实际发现 6 项模型/服务边界问题，详见第 2 节。
- 对抗脚本没有修改迁移或业务代码；它使用临时 SQLite 数据库，故障样例只在临时数据中产生。
- 未执行真实平台调用、没有凭据、没有费用，因此真实数据获取、真实证据可审查性、真实计费与平台重试语义均为 **Blocked / 未验证**。
- 本地验证只覆盖持久化、状态、快照、判断版本和恢复语义；不能替代完整 UI 验收，也不表示 P-09 访问保护已实现。

## 2. 缺陷

### QA-AGG-01：聚合未校验不可变计划数

严重程度：高。  
影响：P-03、P-06；AC-05、AC-14；INV-04。

前置条件：创建一条 `planned_question_count = 2` 的运行，运行项只物化 1 条（模拟计划集持久化不完整或迁移/服务错误）。

复现步骤：

1. 初始化迁移并调用 `seed_configuration`、`start_run`、`claim_run`。
2. 删除第二条尚未产生子记录的 `run_items`。
3. 对剩余一题写入 `CAPTURED_REVIEWABLE`。
4. 查询 `v_run_aggregate`。

预期结果：计划题数为 2 而实际只存在 1 条时，不能得到成功终态；应拒绝终结或明确计划不完整。

实际结果：`runs.planned_question_count = 2`，视图返回 `planned_count = 1, reviewable_count = 1, expected_terminal_status = 'SUCCESS'`。视图使用 `count(ri.id)`，没有核对 `runs.planned_question_count`。

验证证据：`python .\exploration\qa_adversarial.py` 输出 `FINDING HIGH QA-AGG-01`。建议开发修正聚合 SQL 或在服务事务中增加不可变计划集完整性检查，并补充缺题对抗测试。

### QA-LINK-01：运行项允许跨问题版本引用

严重程度：高。  
影响：P-02、P-04、P-06；AC-01、AC-08；INV-02。

前置条件：同一项目存在 `question_1` 与 `question_2` 及其版本。

复现步骤：将一条 `run_items.question_id = 'question_1'` 的记录直接更新为 `question_version_id = 'question_version_2_1'`。

预期结果：数据库或服务事务拒绝问题与问题版本不属于同一稳定问题的记录。

实际结果：更新成功，外键只分别验证两个 ID 存在，未验证二者的归属关系。历史问题快照的谱系可能被错误拼接。

验证证据：对抗脚本输出 `FINDING HIGH QA-LINK-01`。建议使用复合外键（例如在问题版本上保留 `(question_id, id)` 关系）或在同一事务中强制校验，并覆盖跨问题版本写入测试。

### QA-LINK-02：证据允许跨请求尝试引用

严重程度：高。  
影响：P-04、P-05、P-08；AC-06～AC-08、AC-13；INV-01/02。

前置条件：同一运行有两个问题结果及各自的 request attempt。

复现步骤：为 `run_item_1` 插入 `evidence_artifacts`，但把 `attempt_id` 填为 `run_item_2` 的请求尝试 ID。

预期结果：证据必须引用同一问题结果所属的请求尝试；跨题引用应被拒绝。

实际结果：插入成功。`evidence_artifacts.run_item_id` 与 `request_attempts.run_item_id` 没有复合关联约束，证据到外部请求的回溯链可被写错。

验证证据：对抗脚本输出 `FINDING HIGH QA-LINK-02`。建议增加复合外键或服务事务校验，并在证据审查/比较前再次验证关联完整性。

### QA-HIST-01：运行快照可直接改写

严重程度：中。  
影响：P-04、P-06；AC-01、AC-08；INV-02、INV-06。

复现步骤：创建运行后直接执行 `UPDATE runs SET project_snapshot_json = ...`。

预期结果：已发起运行的项目、服务对象和范围快照不可改写；配置编辑只影响后续运行。

实际结果：更新成功，迁移未提供不可变触发器或其他 DB 级保护。当前本地 helper 没有执行该更新，但数据库层本身允许。

验证证据：对抗脚本输出 `FINDING MEDIUM QA-HIST-01`。建议由服务层禁止已发起运行快照 UPDATE，并以事务测试覆盖；如数据库是唯一可信边界，再评估只追加触发器。

### QA-HIST-02：判断历史不是数据库级追加只读

严重程度：中。  
影响：P-05、P-08；AC-07、AC-09、AC-11、AC-13；INV-07/08。

复现步骤：创建判断版本后直接更新其 `reason`；在没有比较记录引用时直接删除该版本。

预期结果：每次人工判断/修订保留原始版本，说明性和实质性变化通过新版本追加。

实际结果：更新成功；未被外键引用的判断版本也可删除。当前 helper 采用追加方式，但迁移没有防止绕过 service 的改写/删除。

验证证据：对抗脚本输出 `FINDING MEDIUM QA-HIST-02`。建议服务接口只允许 INSERT 新版本，并补充 UPDATE/DELETE 拒绝或等价事务测试；不能以当前 helper 的良好调用方式代替边界保护。

### QA-IDEMP-01：双连接幂等竞态的失败调用未映射为既有运行

严重程度：中。  
影响：P-03；AC-03、AC-14；INV-03/05。

前置条件：两个真实 SQLite 连接同时以同一 `project_id + idempotency_key` 执行“先查后插入”。

复现步骤：两个线程在读取不存在后同时提交相同幂等键。

预期结果：最终仅有一个运行；两个调用方都得到同一运行或明确的幂等结果。若外部请求结果未知，不能因数据库竞态盲目重发。

实际结果：最终只有一条运行，但失败连接收到 `sqlite3.OperationalError: database is locked`，没有被 helper 映射为已有运行。对抗脚本输出 `FINDING MEDIUM QA-IDEMP-01`。

边界说明：本结果不证明外部请求 exactly-once，也不声称一定会重复收费；外部计费和重试行为必须以平台证据为准。需要保证同一次产品动作防重、未知结果不盲目重发，并对成本不确定状态可解释。

## 3. 已通过的本地范围

基线脚本实际覆盖并通过：同动作幂等的单连接路径、单项目活动运行、快照不被正常配置编辑覆盖、成功/部分成功/失败聚合样例、证据可用性与确定判断约束、首次确定性判断与实质修订时间、CR-01 时间字段可查询、比较引用判断版本、证据过期不改采集状态、中断恢复和 SQLite 外键/完整性检查。

这些通过项依赖当前 helper 的正常调用路径；第 2 节对抗结果说明其中若干保证尚未形成数据库级或服务边界级防护。

## 4. 未实施或未验证项

- 没有产品 UI；未据此判定 UI 功能通过或失败。
- 没有真实平台访问、地区“慈溪”实测、豆包返回样例、许可/价格/配额或真实证据保留验证。
- 没有真实外部请求的重试/计费故障注入；QA-IDEMP-01 只验证本地多连接竞态。
- P-09 的访问保护、凭据管理、备份恢复和部署边界尚未在本地原型中实现或验证。
- 本地模拟数据不得用于证明平台能力或正式监测闭环。

修复上述缺陷后，应重新运行基线脚本和对抗脚本，并针对修复点追加回归；真实平台验证仍需按探索计划阶段 A/B/C 闸门单独记录。
