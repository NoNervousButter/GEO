# Web 首切片 TDD 执行记录（2026-10-05）

起点：`97fac33`。本轮只使用已确认的 HTTP/表单和 application service 公开入口；worker 结果通过 `python -m scripts.run_worker --once` 启动命令取得。测试使用 `.venv`，未访问真实平台、凭据或付费 API。

## 循环 1：项目对象、机构关系可见

- RED：`test_authenticated_operator_can_view_project_subject_and_relationship` 失败。HTTP 创建成功，但正式 `application.views.ProjectView` 没有对象名称、机构名称和关系字段，首页只能显示类型和地区。
- GREEN：在正式 DTO 增加对象正式名称、对象正式标识、机构名称/标识和关系；`ProjectService._project_view` 通过正式 ORM/repository 查询 `EntityRelationship` 和机构实体映射这些字段。
- 定向回归：测试通过。

## 循环 2：项目编辑与别名历史

- RED：新增项目编辑 HTTP 测试首次返回 `405`，因为项目详情没有 POST 编辑入口。
- GREEN：增加 `ProjectService.update_project` 的独立字段更新和 `/projects/{project_id}` 表单；项目名称、对象正式标识、机构及关系分别可提交。别名撤销会保留旧行并标记为拒绝，同名再次保存复用历史行，不创建重复别名。
- 定向回归：编辑测试通过；原有 Web 工程测试通过。

## 循环 3：运行详情快照与题级元数据

- RED：运行详情测试首次因正式 `RunView` 没有 `snapshot` 属性失败。
- GREEN：正式 application DTO 现在暴露项目、服务对象和 scope 的 JSON 快照；题级 DTO 暴露问题 ID、题版本、采集时间和错误码。测试先创建运行，再编辑当前项目和问题，通过实际 worker CLI 完成旧运行，验证页面仍展示创建时的不可变快照与问题文本。
- 运行错误场景使用公开 CLI 的 `--mock-delay-seconds` 与 `--request-timeout-seconds`，验证终态页面暴露错误码。
- 定向回归：快照/题级详情测试通过。

## 循环 4：本地固定版本 HTMX

- RED：新增测试因页面没有本地 vendor 脚本引用失败。
- 外部核验：2026-10-05 查阅 htmx 官方文档和官方仓库。官方文档为 2.0.11 的 jsDelivr 下载地址及 SRI：
  `https://cdn.jsdelivr.net/npm/htmx.org@2.0.11/dist/htmx.min.js`
  `sha384-2OatzQy1H+Zd/IIrjr1TcuDGqLXeHhbooAyJY1KdQMKnr4LZ22k31GBLdYKHmVjg`
  官方仓库许可证为 Zero-Clause BSD。下载文件的实际 SHA-384 与上述 SRI 一致，文件大小为 52182 bytes。
- GREEN：将经过核验的文件固定到 `app/web/static/vendor/htmx-2.0.11.min.js`，加入官方许可证文本，并在基础模板使用本地路径和相同 SRI。
- 定向回归：本地 vendor 资源测试通过。

## 当前定向结果

`.venv` 下（身份快照循环完成时）：

- `tests.integration.test_tdd_slice01`：5/5 通过；
- `tests.integration.test_web_engineering`：3/3 通过。

HTMX 官方资料：

- https://htmx.org/docs/
- https://github.com/bigskysoftware/htmx/blob/master/LICENSE

## 循环 5：身份快照与别名配置连续性

- RED：新增测试先以 `KeyError` 失败：运行的服务对象快照没有教师正式标识。该测试通过 `ApplicationServices` 创建/编辑配置，并用公开 worker CLI 完成连续运行。
- GREEN：运行创建时保存教师正式标识、机构身份及正式标识、关系类型和关系核对状态；项目/运行页面对 `PENDING` 关系显示“待核对”，不把它展示成已确认。测试验证旧运行保持 `teacher-v1`、旧机构/关系和旧别名，编辑后运行使用 `teacher-v2`。
- 同一循环补上别名配置连续性：只修改教师标识时，新 scope 保留原 `active_alias`；实际 HTTP 表单提交 `alias_status=none` 且别名输入为空时，当前别名被清空；再次确认同名别名不会新增重复历史行。
- 定向回归：新增身份快照测试、全部 TDD Web 测试和既有 Web 工程测试通过。

## 循环 6：终态轮询停止

- RED：直接请求 `/runs/{id}/status` 时只返回内部状态片段，没有 `run-status` 父节点；父节点使用 `hx-swap="innerHTML"`，终态响应无法移除原有 `hx-get`，会继续轮询。
- GREEN：状态响应改为返回完整 `run-status` section，页面使用 `hx-swap="outerHTML"`。运行中响应保留轮询属性，终态响应省略 `hx-get` 和 `hx-trigger`，由 HTMX 替换整个父节点后停止轮询。
- 定向回归：活动状态和终态状态接口测试通过。

## 循环 7：服务端运行动作令牌

- RED：项目运行表单没有服务端生成的动作令牌，页面要求操作者手填幂等键。
- GREEN：项目详情每次渲染生成新的隐藏 `idempotency_key`；同一页面重复提交保持幂等，新页面获得新令牌并可在上一运行完成后发起下一运行。运行按钮不再展示幂等键输入框。
- 定向回归：真实 HTTP 表单提取隐藏令牌、重复提交和新页面新运行测试通过。

## 先前冻结结果

- `.venv` 全套测试：40/40 通过；
- `tests.integration.test_tdd_slice01`：6/6 通过；
- `tests.integration.test_web_engineering`：3/3 通过；
- 未修改 worker/config/scripts；worker 结果均由公开启动命令取得。

## 循环 8：完整编辑表单的空值语义

- RED：完整 HTTP 表单把教师和机构正式标识提交为空时，路由使用 `Form(None)` 将空值解析为 `None`，更新被当成“未修改”；同时 `alias_status=none` 携带旧别名文本会重新激活旧别名。
- GREEN：编辑路由读取公开表单字段并区分字段缺失与显式空值；正式标识可以清空，`none` 状态始终忽略别名文本并清除当前别名及 scope active alias，同时保留历史记录。
- 定向回归：完整表单清空测试、项目编辑测试和 Web 工程测试通过。

本轮追加测试后，`tests.integration.test_tdd_slice01` 与 `tests.integration.test_web_engineering` 定向合计 10/10 通过。完整 discover 尚未重新冻结：并行 QA 新增的 `tests/integration/test_tdd_acceptance_qa.py` 当前存在 Python 语法错误，已报告 Main，未修改 QA 文件。

