# 首个纵向切片框架实现核验记录

日期：2026-09-26  
范围：首个 MVP 纵向切片的 Python/FastAPI + Jinja2/HTMX + SQLAlchemy/Alembic + SQLite 实现依据  
状态：实现参考；不改变已确认的技术架构，不涉及真实 API、付费调用或部署上线

## 结论先行

首个切片可以按 Python 3.12、FastAPI、服务端 Jinja2、HTMX 本地静态文件、SQLAlchemy 2.x、Alembic 和 SQLite WAL 开始开发。建议把 FastAPI 本身锁在一个已验证的补丁范围，并由解析器决定兼容的 Starlette 版本；FastAPI 官方明确建议不要单独 pin Starlette，而是锁 FastAPI 后用 lockfile 固定完整解析结果。

当前官方包元数据核验到的可用版本如下。版本号是 2026-09-26 观察到的稳定发布版本，不等同于本项目已经完成兼容性测试；实现启动时应在全新虚拟环境中安装、导出 lockfile 并跑首个 HTTP 集成测试。

| 组件 | 观察到的稳定版本 | 首个切片建议 |
| --- | --- | --- |
| Python | 3.12（项目基线） | 锁定 CPython 3.12.x；以当前开发机的具体补丁版本为准 |
| FastAPI | 0.141.1（2026-07-29） | `fastapi[standard]==0.141.1`；或 `>=0.141.1,<0.142.0` 后生成 lockfile |
| Starlette | 1.7.0（2026-09-23） | 不直接 pin；由 FastAPI 解析。若解析到 1.7.x，必须执行下文的 `httpx2` TestClient 检查 |
| SQLAlchemy | 2.1.1（2026-09-25） | `SQLAlchemy==2.1.1`；使用 2.x typed ORM/Core API |
| Alembic | 1.20.0（2026-09-11） | `alembic==1.20.0`；迁移脚本手工维护触发器和 view |
| Jinja2 | 3.1.6（2025-03-05） | `Jinja2==3.1.6` |
| python-multipart | 0.0.32（2026-06-04） | `python-multipart==0.0.32`；表单路由需要 |
| httpx | 0.28.1（稳定线） | 作为 FastAPI 文档兼容项保留；不要升级到 1.0 dev 预发行版 |
| httpx2 | 2.13.1（2026-09-23） | 若使用 Starlette 1.7.x，开发/测试依赖显式加入 `httpx2==2.13.1` |
| HTMX | 2.0.11（2026-09-22） | 下载固定版本到 `app/web/static/vendor/htmx.min.js`，不运行时依赖 CDN |

FastAPI 0.141.1 的发布元数据要求 Starlette `>=0.46.0`，并在 `standard` extra 中提供 Jinja2、python-multipart、httpx 和 Uvicorn。FastAPI 的版本文档建议 pin FastAPI 版本、不要独立 pin Starlette。当前 Starlette 1.7 的 TestClient 源码优先尝试 `httpx2`，若只有 `httpx` 会回退但发出弃用警告；因此首个切片要么显式安装 `httpx2`，要么在 lockfile 中确认解析到的 Starlette 与测试客户端组合，并把警告当成兼容性问题处理。

## 已验证事实、推断和建议

### FastAPI、Starlette、Jinja2、表单和 TestClient

**已验证事实**

- FastAPI 官方模板用法是 `Jinja2Templates` 配合 `Request` 和 `TemplateResponse`；当前调用形式使用命名参数 `request=request, name=..., context=...`。FastAPI 文档说明，旧版本曾把 `request` 放在 context 中，首个切片不要混用旧签名。
- 表单参数使用 `Form()`；官方文档明确指出需要安装 `python-multipart`。首个切片的 HTML 表单优先使用普通 `application/x-www-form-urlencoded` 表单，不引入文件上传。
- FastAPI 的 `TestClient` 来自 Starlette，官方文档要求测试依赖 HTTPX，并支持普通同步测试函数；需要验证生命周期时使用 `with TestClient(app) as client:`。
- Starlette 的可选依赖明确列出 Jinja2、python-multipart、httpx 和 itsdangerous。`SessionMiddleware` 需要 itsdangerous。
- 当前 Starlette 1.7 官方源码在 `starlette.testclient` 中先导入 `httpx2`，缺失时回退到 `httpx` 并发出弃用警告。该兼容行为是当前实现事实，不应只依据旧 FastAPI 测试示例判断依赖完整性。

**实现建议**

```python
templates = Jinja2Templates(directory="app/web/templates")

@router.get("/runs/{run_id}", response_class=HTMLResponse)
def run_detail(request: Request, run_id: UUID):
    return templates.TemplateResponse(
        request=request,
        name="runs/detail.html",
        context={"run": service.get_run(run_id)},
    )
```

表单路由与集成测试至少覆盖：缺少 CSRF、缺少必填字段、重复动作令牌、成功重定向和 HTMX 局部响应。先把 `TestClient` 在当前 lockfile 中的导入和一次最小 GET/POST smoke test 固定下来，再扩展业务路由。

### SQLAlchemy 2.x、SQLite WAL、外键和 BEGIN IMMEDIATE

**已验证事实**

- SQLAlchemy 当前 SQLite 文档指出，Python 3.12 的 sqlite3 默认仍使用 legacy transaction control；官方支持通过 `connect_args={"autocommit": False}` 使用现代事务模式，或者由 SQLAlchemy event hook 接管 BEGIN。
- SQLAlchemy 文档给出了禁用 sqlite3 自动 BEGIN、再在 `ConnectionEvents.begin()` 中显式发出 `BEGIN` 的做法；文档也说明可以把锁定模式改成 `BEGIN EXCLUSIVE`。结合 SQLite 官方事务文档，V0 的写事务应在需要抢占写入时显式使用 `BEGIN IMMEDIATE`。
- SQLite 官方说明 `BEGIN IMMEDIATE` 会立即开始写事务，若另一个连接已持有写事务则可能返回 `SQLITE_BUSY`；WAL 模式仍然只有一个 writer。
- SQLite 官方说明 `PRAGMA journal_mode=WAL` 对数据库文件持久生效，所有进程必须在同一台主机，不能放在网络文件系统上。
- SQLite 官方说明 foreign key enforcement 默认不能假设为开启，并且必须对每一个连接单独执行 `PRAGMA foreign_keys=ON`；该 pragma 必须在连接尚未进入事务时执行。

**实现建议**

1. 在 SQLAlchemy engine 的连接事件中设置 `PRAGMA foreign_keys=ON`、`PRAGMA journal_mode=WAL` 和有限的 `PRAGMA busy_timeout`，并在连接建立后检查返回值。WAL 是文件级持久设置，外键是连接级设置，二者不能用同一种初始化假设处理。
2. 只在创建运行、认领题目、写入结果等短写事务使用 `BEGIN IMMEDIATE`。事务提交前不得执行外部 HTTP、流式读取或等待 worker；外部调用结束后重新打开短事务写回结果。
3. 如果通过 SQLAlchemy event hook 全局把每次 `begin()` 改成 `BEGIN IMMEDIATE`，必须单独验证页面读事务不会被不必要地升级为 writer。更稳妥的做法是集中提供一个命名清楚的 `begin_immediate()` 写事务 helper，让读事务继续使用普通 SQLAlchemy session/connection 生命周期。
4. 对 `SQLITE_BUSY` 只做短次数、短间隔的数据库锁重试；不能把锁重试混成外部采集请求重试，也不能在未知外部结果时自动补发。
5. 集成测试必须在临时文件 SQLite 上运行双连接检查：WAL、外键、`BEGIN IMMEDIATE` 竞争、写锁释放后页面读写恢复，以及外部 adapter 执行期间没有持有写锁。

### Alembic 与现有触发器、SQL view

**已验证事实**

- Alembic 官方说明 `op.execute()` 可以在迁移上下文中执行字符串或 SQLAlchemy SQL 表达式；迁移文件可以手工加入自动生成无法推断的结构。
- Alembic 官方 Cookbook 提供了通过自定义 operation 或迁移脚本创建、删除、替换 view/存储过程的方案，并提醒将 view 标记为 `info={"is_view": True}` 后在 autogenerate 中排除。
- SQLite batch migration 的官方流程是创建临时表、复制数据、删除旧表、重命名新表。该流程不是保留全部数据库对象定义的通用快照机制。

**推断**

SQLite 关联于旧表的触发器会随着旧表被删除而失去对象；view 和触发器也不一定被 SQLAlchemy metadata 反射并重新创建。因此，只运行 Alembic autogenerate 不能证明当前 `migrations/001_initial.sql` 中的触发器、聚合 view 和约束语义被保留。这是从 Alembic 官方 move-and-copy 步骤和当前 schema 结构得出的工程推断，需用本地迁移测试验证。

**实现建议**

- 首个 Alembic revision 应以当前唯一 schema 为基准手工编写：表、索引、触发器和 view 的定义都在迁移中明确执行；不要把 `Base.metadata.create_all()` 当成正式迁移。
- 把现有 SQL 结构拆成可审查的迁移片段，使用 `op.execute(text(...))`，并在 `downgrade()` 中按依赖逆序删除。保留 `migrations/001_initial.sql` 作为语义参考或校验源，但正式运行入口只能有 Alembic。
- 对 metadata 中代表 view 的对象使用 `info={"is_view": True}` 并配置 `include_object` 排除；触发器不交给 autogenerate 推断，全部由手写迁移维护。
- 任何会触发 SQLite batch recreate 的后续迁移，先显式记录受影响的触发器/view，必要时在 batch 前删除、batch 后按固定 SQL 重建；迁移集成测试检查 `sqlite_master` 中对象名称、SQL 定义和触发器执行行为。
- 初始迁移完成后，使用空临时数据库执行 `alembic upgrade head`，再核对表数量、关键索引、触发器、view、`PRAGMA foreign_keys` 和 `PRAGMA journal_mode`。该测试是首纵向切片的硬门槛。

### HTMX 本地分发

**已验证事实**

- HTMX 官方文档支持把 `htmx.min.js` 下载并复制到项目目录，再以普通 `<script src="/path/to/htmx.min.js"></script>` 引入；文档同时提示生产环境不应依赖 CDN。
- 当前官方文档示例和发布记录指向 HTMX 2.0.11。HTMX 是单文件浏览器库，首个切片不需要 Node 构建链。

**实现建议**

- 把固定版本的 `htmx.min.js` 放进 `app/web/static/vendor/`，通过 FastAPI `StaticFiles` 在 `/static` 下提供。记录来源 URL、版本和 SHA-256/SHA-384 校验值，文件进入版本控制。
- 页面只使用 HTMX 做运行状态轮询、表单局部更新和错误片段替换；所有业务动作仍由后端 application service 处理。
- 本地 vendor 文件未提交前，页面集成测试应把缺少静态资源视为失败；不使用未固定版本的 CDN URL。

### 单操作者 session 与 CSRF

**已验证事实**

- Starlette `SessionMiddleware` 提供签名 cookie session；官方文档明确说明 session 信息可读但不可修改，并提供 `HttpOnly`、`same_site`、`https_only`、`max_age` 等选项。它不是加密存储，也不是服务端 session store。
- Starlette 官方 middleware 文档没有内置的第一方 CSRF middleware，只列出第三方 `asgi-csrf` 等 double-submit 实现。
- HTMX 官方文档明确把 token 的生成和校验归为后端责任，同时支持通过 `hx-headers` 发送 CSRF header，并建议传统表单同时使用 hidden input。
- OWASP 官方 CSRF 指南推荐同步 token pattern：服务端为 session 生成不可预测 token，写入页面表单或 AJAX header，并在每个状态改变请求中比较校验；SameSite cookie 不应成为唯一措施。

**实现建议**

- 单操作者登录使用高熵一次性 secret；登录成功后只向浏览器发放随机、不可猜的 opaque session ID，服务端保存 session hash、创建时间、过期时间和 CSRF token。登录成功、登出和 secret 轮换时更新 session ID。
- 不把登录 secret、API key 或其他敏感内容放进 Starlette 签名 cookie；如果采用 `SessionMiddleware`，仅放非敏感的短状态，敏感 session 仍由服务端保存。
- 所有改变状态的 POST/PUT/PATCH/DELETE，包括 HTMX 请求，都要求 session cookie 加 CSRF token。Jinja 表单渲染 hidden input；HTMX 页面根元素配置 `hx-headers`。服务端同时接受表单字段和约定 header，但使用常量时间比较并拒绝缺失或不匹配的值。
- 首个切片不需要引入完整账号系统、OAuth 或密码找回。应用只监听 loopback；session/CSRF 是应用层的最小请求保护，OS 目录 ACL 和凭据隔离仍按技术基线执行。
- 集成测试覆盖未登录 401/重定向、登录后 cookie 属性、缺 CSRF 403、错误 token 403、普通表单正确提交、HTMX header 正确提交和 session 过期。

## 首个纵向切片的依赖与检查建议

开发 Agent 可以按以下顺序落地，避免先构建无验证的基础设施：

1. 创建全新 Python 3.12 虚拟环境，安装锁定的 FastAPI/SQLAlchemy/Alembic/Jinja2/form/test 依赖，生成 lockfile，并打印实际解析到的 FastAPI、Starlette、HTTPX/HTTPX2 版本。
2. 先完成 engine 初始化和 Alembic 空库迁移；测试 WAL、外键、现有 view/trigger 和短 `BEGIN IMMEDIATE` 写事务。
3. 完成一个正式 application service：创建运行、返回运行详情、由 mock worker 完成题目，全部通过 SQLAlchemy/Alembic 链路；外部调用只留 adapter seam，不读取真实凭据。
4. 加入最小 Jinja 页面和一个 HTMX 局部状态片段，再加 session/CSRF 保护。
5. 用 `TestClient` 集成验证从表单创建运行到页面显示终态，并加入重复动作、锁竞争、进程重启恢复和迁移对象完整性回归。

## 证据与核验日期

以下均为官方项目文档、官方项目仓库或 PyPI 项目页，核验日期为 2026-09-26；版本发布日期按页面记录保留。

| 主题 | 官方来源 |
| --- | --- |
| FastAPI 模板 | [FastAPI Templates](https://fastapi.tiangolo.com/advanced/templates/) |
| FastAPI 表单 | [FastAPI Request Forms and Files](https://fastapi.tiangolo.com/tutorial/request-forms-and-files/) |
| FastAPI TestClient | [FastAPI Testing](https://fastapi.tiangolo.com/tutorial/testing/)；[TestClient reference](https://fastapi.tiangolo.com/reference/testclient/) |
| FastAPI 版本策略 | [About FastAPI versions](https://fastapi.tiangolo.com/deployment/versions/) |
| FastAPI 0.141.1 元数据 | [PyPI fastapi](https://pypi.org/project/fastapi/0.141.1/) |
| Starlette session/可选依赖 | [Starlette Middleware](https://www.starlette.io/middleware/)；[PyPI starlette 1.7.0](https://pypi.org/project/starlette/1.7.0/) |
| Starlette 1.7 TestClient | [官方源码 testclient.py](https://raw.githubusercontent.com/Kludex/starlette/1.7.0/starlette/testclient.py) |
| SQLAlchemy SQLite 事务 | [SQLAlchemy SQLite dialect](https://docs.sqlalchemy.org/en/20/dialects/sqlite.html) |
| SQLAlchemy 2.1.1 元数据 | [PyPI SQLAlchemy](https://pypi.org/project/SQLAlchemy/2.1.1/) |
| Alembic 执行 SQL / batch | [Alembic Operations](https://alembic.sqlalchemy.org/en/latest/ops.html)；[Alembic Cookbook](https://alembic.sqlalchemy.org/en/latest/cookbook.html)；[SQLite batch migrations](https://alembic.sqlalchemy.org/en/latest/batch.html) |
| Alembic 1.20.0 元数据 | [PyPI alembic](https://pypi.org/project/alembic/1.20.0/) |
| SQLite WAL | [SQLite Write-Ahead Logging](https://www.sqlite.org/wal.html) |
| SQLite 事务与 BEGIN IMMEDIATE | [SQLite Transaction](https://www.sqlite.org/lang_transaction.html) |
| SQLite 外键 | [SQLite Foreign Key Support](https://www.sqlite.org/foreignkeys.html) |
| HTMX 本地分发与 CSRF header | [HTMX Documentation](https://htmx.org/docs/)；[hx-headers](https://htmx.org/attributes/hx-headers/) |
| HTMX 2.0.11 变更记录 | [HTMX official changelog](https://github.com/bigskysoftware/htmx/blob/master/CHANGELOG.md) |
| CSRF 同步 token 依据 | [OWASP CSRF Prevention Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html) |

## 限制

本记录只核验官方文档和包元数据，没有安装新依赖、运行真实平台请求、读取凭据或修改业务代码。Starlette 1.7 与 FastAPI TestClient 的 `httpx2` 组合已从官方源码确认，但本仓库仍需由开发 Agent 在新虚拟环境中实际安装并运行一次最小测试，才能把依赖组合标为“本项目已验证”。

