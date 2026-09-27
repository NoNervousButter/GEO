# V0 数据模型设计 v0.1

日期：2026-09-22
状态：V0 技术基线的数据模型细化；本地正式测试已通过，真实采集字段和许可边界待阶段 B 校准
当前技术基线：[TECH_BASELINE.md](TECH_BASELINE.md)
产品基线：[MVP_PRD_v0.2.md](MVP_PRD_v0.2.md)；探索过程：[TECH_EXPLORATION_PLAN_v0.1.md](TECH_EXPLORATION_PLAN_v0.1.md)

## 1. 结论

V0 采用一个关系数据库保存配置、不可变运行快照、持久任务状态、问题级采集结果、证据、人工判断版本、实验和比较记录。当前采用同机 SQLite；该选择与部署边界见 [TECH_ARCHITECTURE_v0.1.md](TECH_ARCHITECTURE_v0.1.md)。

模型围绕以下约束设计：

- 操作者、被监测服务对象和关联机构是不同实体；首个项目位于浙江省宁波市慈溪市并优先关注豆包，这些是配置和范围快照，不写死在表结构中。
- 每次运行在受理时固定服务对象、已确认别名、机构关系、监测范围和问题原文；之后编辑当前配置不覆盖历史。
- 采集状态、人工出现判断、跨运行可比性分别存储，不能折叠成一个结果状态。
- `run`、`run_item`、`request_attempt` 分层，分别表示一次用户动作、计划题结果和一次实际外部请求，支持重复提交去重、中断收敛和成本核对。
- 人工判断采用追加版本；首次确定性判断时间由历史推导，当前判断和实质修订另行识别。
- 比较记录引用当时的两条判断版本。判断后来改变时，旧比较依据仍可复盘，但当前闭环资格必须重新计算，不能沿用旧结论。
- 证据当前失效不追溯改变采集终态；失效证据不能支持新的确定判断或当前闭环。

用户已确认 V0 的独立观测范围为官方“联网问答 Agent Collab API（Custom 引擎）”，它不等同豆包 App/Web 消费端。该确认只确定观测范围，不代表费用、长期保存许可、真实响应字段或正式部署已获确认。`provider_key` 与 `access_scope_key` 必须使用不同标识表达不同观测范围；平台返回字段通过适配层映射到通用证据合同。

## 2. ER 图

```mermaid
erDiagram
    OPERATOR ||--o{ PROJECT : operates
    ENTITY ||--o{ PROJECT : monitored_as_service
    PROJECT ||--o{ ENTITY_ALIAS : verifies
    PROJECT ||--o{ ENTITY_RELATIONSHIP : records
    ENTITY ||--o{ ENTITY_ALIAS : has
    ENTITY ||--o{ ENTITY_RELATIONSHIP : from_or_to
    PROJECT ||--o{ MONITOR_SCOPE_VERSION : configures
    PROJECT ||--o{ QUESTION : owns
    QUESTION ||--|{ QUESTION_VERSION : versions
    PROJECT ||--o{ RUN : executes
    MONITOR_SCOPE_VERSION ||--o{ RUN : snapshots
    RUN ||--|{ RUN_ITEM : plans
    QUESTION ||--o{ RUN_ITEM : stable_identity
    QUESTION_VERSION ||--o{ RUN_ITEM : text_snapshot
    RUN_ITEM ||--o{ REQUEST_ATTEMPT : dispatches
    REQUEST_ATTEMPT ||--o{ EVIDENCE_ARTIFACT : produces
    RUN_ITEM ||--o{ JUDGMENT_VERSION : reviewed_by_human
    PROJECT ||--o{ EXPERIMENT : records
    RUN ||--o{ EXPERIMENT : baseline
    EXPERIMENT ||--o{ COMPARISON : evaluated_by_human
    RUN ||--o{ COMPARISON : baseline_or_retest
    COMPARISON ||--|{ COMPARISON_ITEM : contains
    RUN_ITEM ||--o{ COMPARISON_ITEM : baseline_or_retest_item
    JUDGMENT_VERSION ||--o{ COMPARISON_ITEM : cited_basis
```

## 3. 数据字典

本节列出业务字段；正式实现的所有主键使用应用生成的 RFC 9562 UUID 字符串（V0 首选 UUIDv4），所有时间使用 UTC ISO 8601 并以 `Z` 结尾。展示时才转换为 `Asia/Shanghai`。JSON 字段必须是有效 JSON，不能存凭据。

验证原型为了让夹具易读，使用 `run_<hex>`、`question_<n>` 等带前缀的 mock ID；它们只是临时 SQLite 验证数据，不是正式 ID 格式，也不能作为 API 或迁移实现的 UUID 约定。

### 3.1 配置与身份

| 表 | 关键字段 | 规则 |
| --- | --- | --- |
| `operators` | `id`, `display_name`, `created_at` | V0 只有一位操作者，但仍显式保留身份，不把操作者等同服务对象。 |
| `entities` | `entity_type`, `display_name`, `formal_identifier`, `business_context` | 个人、机构、品牌、业务分开建实体；不硬编码“教师”行业。 |
| `projects` | `operator_id`, `service_entity_id`, `name`, `alias_review_status`, `alias_reviewed_at` | `CONFIRMED_NONE` 是合法状态；只有 `PENDING` 阻止运行前核对通过。 |
| `entity_aliases` | `project_id`, `entity_id`, `alias_text`, `verification_status`, `verified_at` | 只有 `CONFIRMED` 别名进入运行快照；项目内同一实体别名唯一。 |
| `entity_relationships` | `from_entity_id`, `to_entity_id`, `relationship_type`, `verification_status` | 教师与琴行等关系独立记录；关系两端不得相同。 |
| `monitor_scope_versions` | `version_no`, `provider_key`, `access_scope_key`, `language_tag`, `region_code`, `identity_context_json`, `other_settings_json`, `verification_status` | 追加版本。慈溪市等真实地区放入设置；消费端人工访问与 Ark API 必须是不同 `access_scope_key`。仅 `VERIFIED` 版本可启动正式运行。 |
| `questions` | `project_id`, `enabled`, `updated_at` | `id` 是跨运行共同问题的稳定身份。 |
| `question_versions` | `question_id`, `version_no`, `question_text` | 改写问题新增版本，不更新旧版本；共同问题还要求两次快照原文一致。 |

### 3.2 运行、请求和证据

| 表 | 关键字段 | 规则 |
| --- | --- | --- |
| `runs` | `project_id`, `idempotency_key`, `status`, `initiated_at`, `started_at`, `finished_at`, `lease_*`, 三个快照 JSON, `planned_question_count` | 同一项目和发起令牌唯一；同一项目最多一个 `QUEUED/RUNNING` 运行。快照在创建后不可编辑。 |
| `run_items` | `run_id`, `question_id`, `question_version_id`, `question_text_snapshot`, `collection_status`, `attempt_count`, `collected_at`, `terminal_at`, 错误字段 | 运行受理时为每个计划题一次性创建；同一运行同一稳定问题唯一。所有计划题最终必须进入四个采集终态之一。 |
| `request_attempts` | `run_item_id`, `attempt_no`, `status`, `started_at`, `finished_at`, `provider_request_id`, 错误、usage、observed cost | 每次实际外部 dispatch 单独记录。`request_attempts.status=STARTED` 表示请求已开始但结果尚未落库；它不同于 `run_items.collection_status=RUNNING`，后者表示题级采集正在执行。阶段 B 前不自动产生第二次尝试；`ABANDONED` 表示进程中断且外部结果未知。 |
| `evidence_artifacts` | `storage_mode`, `content_text/locator`, `content_sha256`, `captured_at`, `reviewability_at_capture`, `current_availability`, `expires_at`, `retention_policy_snapshot_json` | 每题最多一个主证据；支持获准的全文、稳定定位或经核验的受限形式。证据从 `AVAILABLE` 变为失效状态不改写 `run_item`。 |

`runs` 的快照最少包含：项目与操作者标识、服务对象正式标识及当时展示名、已确认别名、已确认实体关系、范围版本和所有实际设置。`run_items.question_text_snapshot` 单独保存原问题，避免以后查询依赖当前问题版本。

### 3.3 人工判断、实验和比较

| 表 | 关键字段 | 规则 |
| --- | --- | --- |
| `judgment_versions` | `run_item_id`, `version_no`, `judgment_status`, `relevance`, `reason`, `entity_basis_json`, `change_kind`, `created_at`, `is_current` | 无记录即“未核对”。每题只有一个当前版本；版本连续递增。确定判断只能在当时存在可用且可审查主证据时创建。 |
| `experiments` | `baseline_run_id`, `planned_action`, `status`, `actual_action`, `executed_at` | `EXECUTED` 必须同时有实际内容和时间；计划中或未执行不能完成闭环。 |
| `comparisons` | `experiment_id`, `baseline_run_id`, `retest_run_id`, `supersedes_comparison_id`, `closure_decision`, `evaluated_at` | 是一次人工评估事件，不是自动归因结果；重新评估新建记录并关联旧记录。 |
| `comparison_items` | 稳定 `question_id`, 两个 `run_item_id`, 两个 `judgment_id`, `comparability`, `reason`, `eligibility_at_assessment` | 两次题必须属于比较所选运行、稳定 ID 相同且原文快照相同；固定引用当时判断版本，支持复盘。 |

`first_determinate_at` 不重复写入判断表，而由同题第一次 `APPEARED/NOT_APPEARED` 版本的 `created_at` 推导。`latest_substantive_change_at` 同理由最近一次 `change_kind=SUBSTANTIVE` 推导。验证迁移提供 `v_judgment_summary` 统一查询这两个值。

## 4. 状态与聚合

### 4.1 采集生命周期

```text
PENDING -> RUNNING -> CAPTURED_REVIEWABLE
                   -> CAPTURED_UNREVIEWABLE
                   -> FAILED
PENDING -----------------------> NOT_EXECUTED
```

- `CAPTURED_REVIEWABLE`：取得当时允许保存或定位、完整且足以人工审查的证据。
- `CAPTURED_UNREVIEWABLE`：收到响应，但内容为空、截断、上下文缺失或不能回溯。
- `FAILED`：请求、权限、限流、超时或进程中断时外部结果未知。
- `NOT_EXECUTED`：运行终结前该题从未 dispatch。

运行聚合只看整个计划题集合：全部 `CAPTURED_REVIEWABLE` 为 `SUCCESS`；至少一题可审查且其余有其他终态为 `PARTIAL_SUCCESS`；没有任何可审查题为 `FAILED`。人工判断不影响运行终态。

### 4.2 人工判断与可比性

- 人工判断：无当前记录=`UNREVIEWED`；有记录时为 `APPEARED`、`NOT_APPEARED`、`UNDETERMINED`。
- 可比性：`NOT_ASSESSED`、`COMPARABLE`、`LIMITED`、`NOT_COMPARABLE`。
- `APPEARED/NOT_APPEARED` 要求证据当时可用且可审查；`UNDETERMINED` 必须写原因。
- 说明、错别字或措辞修订记 `EXPLANATORY`；判断状态或关键实体依据变化记 `SUBSTANTIVE`。应用层在一个事务中撤销旧 `is_current` 并追加新版本。

## 5. CR-01 闭环资格查询

数据库保存全部原始事实，服务层执行以下确定性检查；不建设自动评分或归因引擎。

```text
实验.status == EXECUTED
基线运行.status in {SUCCESS, PARTIAL_SUCCESS}
基线运行.finished_at < 实验.executed_at
复测运行.initiated_at > 实验.executed_at
复测运行.status in {SUCCESS, PARTIAL_SUCCESS}
复测运行.finished_at <= 比较.evaluated_at

至少一个 comparison_item 同时满足：
  stable question_id 相同且原文快照相同
  两个 run_item 都是 CAPTURED_REVIEWABLE
  两份主证据 current_availability == AVAILABLE
  基线 collected_at < executed_at < 复测 collected_at
  基线 first_determinate_at < executed_at
  当前两条判断均为 APPEARED/NOT_APPEARED
  comparison_item.comparability == COMPARABLE
  comparison_item 引用的判断仍是当前版本
  基线在 executed_at 之后没有 SUBSTANTIVE 修订
```

比较记录中的 `eligibility_at_assessment` 是审计快照，不是永远有效的真值。再次打开比较时服务层按当前证据可用性和当前判断重算；若依据变化，显示旧记录已过期，并要求新建一次评估。这样既保留历史，也满足 PRD 对当前判断和证据有效性的要求。

验证原型中的 `evaluate_cr01(db, comparison_id)` 已按上述规则实际查询并返回 `run_checks`、逐题 `items`、逐题失败原因、`eligible_question_ids` 和总体 `eligible`。它检查实验已执行、基线/复测成功或部分成功、基线完成早于行动、复测发起晚于行动且完成早于评估、共同题与原文快照、逐题采集时点、两份主证据当前可用、行动前首次确定判断、两条当前确定判断、人工可比、比较引用当前判断，以及基线行动后无实质修订。资格按题计算，至少一题合格才返回总体合格；它不自动写入闭环结论。

## 6. 约束、索引和幂等

### 6.1 数据库直接保证

- 所有主外键、枚举、JSON 合法性和时间/状态基本组合。
- `runs(project_id, idempotency_key)` 唯一，避免同一发起动作重复成本。
- 条件唯一索引保证每项目最多一个活动运行、每题最多一个当前判断和一个主证据。
- 问题版本、范围版本、判断版本和请求尝试号唯一；判断插入触发器要求版本连续。
- 确定判断插入触发器要求当前有可用的可审查主证据。
- 比较题触发器要求两题属于指定运行、稳定问题相同且原文快照相同。

### 6.2 服务事务保证

- 运行创建事务使用短 `BEGIN IMMEDIATE` 写事务，先回查 `project_id + idempotency_key`；同键竞态在获胜事务提交后返回已有运行，不重新创建计划或触发外部请求。随后校验服务对象、别名核对状态、已验证范围及至少一个启用问题，再固定所有快照和计划题。
- worker 使用短事务认领一个 `QUEUED` 运行并写入随机 `lease_token`；外部请求不在数据库事务内执行。
- 每次判断修订在同一事务中撤销旧 current 并追加新版本。
- 运行终结事务读取 `v_run_aggregate.expected_terminal_status`，写入终态和结束时间。
- 创建比较时校验实验、项目、运行、时序、当前判断及证据资格；不依赖前端传入的“合格”布尔值。

### 6.3 必要索引

- 历史：`runs(project_id, initiated_at DESC)`。
- worker：`runs(status, initiated_at)`。
- 进度与聚合：`run_items(run_id, collection_status, ordinal)`。
- 题版本和范围版本：各父 ID + `version_no DESC`。
- 当前证据/判断：`run_item_id + availability/current + version_no`。
- 实验和比较：项目或实验 ID + 时间倒序。

验证迁移已实现这些索引，未增加全文搜索、分析仓库或多租户索引。

## 7. 典型读写流程

### 7.1 修改配置并创建运行

1. 编辑实体、别名和关系；问题或范围变化时追加版本。
2. `POST /runs` 携带一次性发起令牌。
3. 一个 `BEGIN IMMEDIATE` 事务校验运行前条件、复用同令牌已有运行，或创建 `QUEUED run` 及所有 `PENDING run_item`；同幂等键的双连接竞态返回同一运行 ID，不同令牌仍由单活动运行约束拒绝。
4. 返回运行 ID；页面轮询当前状态。

### 7.2 worker 采集和异常收敛

1. worker 用数据库事务认领最早的 `QUEUED` 运行并取得租约。
2. 每题 dispatch 前写 `request_attempts.status=STARTED`，同时将题置为 `run_items.collection_status=RUNNING`；收到结果后先持久化原始/定位证据和元数据，再终结 attempt 与 run item。
3. 若进程在 dispatch 后、结果落库前退出，恢复器将该 attempt 标为 `ABANDONED/OUTCOME_UNKNOWN`、题标为 `FAILED`，尚未发起题标为 `NOT_EXECUTED`，然后聚合运行。
4. 在平台幂等与计费语义未核验前不自动重发未知请求；操作者明确发起新运行。

### 7.3 判断和修订

1. 读取问题快照、当时实体/范围快照及当前可用证据。
2. 保存初次判断；确定状态由数据库触发器再次守卫。
3. 修订时加载当前版本，明确 `EXPLANATORY` 或 `SUBSTANTIVE`，事务追加下一版本。
4. 历史视图展示首次确定时间、当前版本时间和全部修订。

### 7.4 实验与比较

1. 创建计划并关联基线运行；实际完成后补实际内容和 `executed_at`。
2. 行动后以新发起令牌创建复测运行。
3. 选择基线/复测，服务只列出稳定 ID 与原文都相同的共同题。
4. 操作者查看两次快照和证据，逐题保存可比性，再记录闭环决定。
5. 以后打开时重算当前资格；依据变化时新建比较评估并通过 `supersedes_comparison_id` 串联。

## 8. 迁移和备份方式

- [001_initial.sql](migrations/001_initial.sql) 是当前唯一可执行 schema，也是生产 Alembic 模型的字段与约束基准；正式实现时转换为 Alembic revision，禁止应用启动时隐式改表。
- `schema_migrations` 记录验证库版本。正式应用由 Alembic 维护版本表；每次迁移前先做一致备份，迁移失败整次回滚。
- SQLite 使用 WAL 时不能在运行中只复制主 `.db` 文件；正式备份调用 SQLite online backup API 生成一致快照。数据库只放同机本地磁盘，不放网络共享目录。
- 需要还原时停止 Web/worker 写入，将备份恢复到新路径，执行 `foreign_key_check`、`integrity_check` 和 schema revision 检查后再切换；原库保留至验收完成。

## 9. PRD 与验收映射

| 需求/场景 | 模型与保证 |
| --- | --- |
| P-01、AC-01 | `operators/entities/projects/aliases/relationships`；运行实体快照不随当前编辑变化。 |
| P-02、AC-02 | 稳定 `questions` + 追加 `question_versions`；运行受理事务固定计划题。 |
| P-03、AC-03/05/14 | `runs/run_items/request_attempts`、发起幂等键、单活动运行、租约与中断收敛。 |
| P-04、AC-04/06/08 | 采集四终态、证据存储/定位/哈希/可用性与保留策略快照。 |
| P-05、AC-07/09 | 追加判断版本、首次确定时间视图、说明性/实质修订。 |
| P-06 | 项目时间索引和不可变运行/题快照。 |
| P-07 | `experiments` 强制区分计划与实际执行。 |
| P-08、AC-10～13 | 比较引用两次运行、共同题和当时判断版本；CR-01 服务查询。 |
| P-09、AC-15 | 数据层不存凭据；访问、文件 ACL 与备份保护见架构文档，属于已确认架构中的后续实现与部署验证项。 |
| AC-16 | 功能状态来自运行/证据表；真实闭环来自实验/比较，分开报告。 |

## 10. 已验证边界与未决项

本地实验已经验证：数据库约束可执行，幂等、单活动运行、快照、运行聚合、判断门槛、修订时间、比较依据、证据失效和崩溃收敛均可表示。详细记录见 [TECH_VALIDATION_v0.1.md](TECH_VALIDATION_v0.1.md)。

仍需阶段 B 真实证据校准的字段是：平台请求 ID、实际响应结构、来源/引用、usage 与费用、可合法保存的正文或定位、过期语义、平台错误分类、城市/账号/搜索设置。若豆包消费端只能人工观察，需确认哪些最小记录足以满足 PRD 的“可审查、可回溯证据”；未满足前不得将观察状态写成 `CAPTURED_REVIEWABLE`。
