# GEO V0

当前工程入口是 [TECH_BASELINE.md](TECH_BASELINE.md)。它指向产品基线、技术决策、数据模型、架构和验证文档，并标明哪些能力已经实现、哪些仍待验证。

实施阶段、模块依赖、验收闸门和首个真实项目路径见 [ROADMAP_v0.1.md](ROADMAP_v0.1.md)。

执行正式本地测试（Windows 本地环境使用仓库 `.venv`）：

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -v
.venv\Scripts\python.exe scripts/run_tests.py
```

初始化 Web 运行目录时，先选择一个专用目录，并显式执行初始化命令。普通 Web 启动和 worker 启动不会创建缺失目录、空数据库或隐式 schema。

在终端 A 设置共同环境变量：

```powershell
$env:GEO_DATA_DIR = (Join-Path (Get-Location) "data-v0")
$env:GEO_DATABASE_URL = "sqlite:///" + ((Join-Path $env:GEO_DATA_DIR "geo.sqlite3") -replace '\\','/')
$env:GEO_SECRET_FILE = Join-Path $env:GEO_DATA_DIR "local-secret"
```

仍在终端 A，显式初始化 secret 和数据库：

```powershell
.venv\Scripts\python.exe scripts\run_web.py --init-secret
.venv\Scripts\python.exe scripts\run_web.py --init-db
```

`--init-secret` 只会创建本机 secret 文件并输出文件路径，不会输出 secret 内容；该文件内容就是本机登录口令，需由操作者自行取得并妥善保存。

在终端 A 启动 Web（命令会持续运行）：

```powershell
.venv\Scripts\python.exe scripts\run_web.py
```

默认登录地址为 [http://127.0.0.1:8000/login](http://127.0.0.1:8000/login)。

然后在终端 B 重复同一组 `GEO_DATA_DIR`、`GEO_DATABASE_URL`、`GEO_SECRET_FILE` 环境变量，再启动 worker。`--once` 只处理一轮并退出；省略它会持续轮询：

```powershell
$env:GEO_DATA_DIR = (Join-Path (Get-Location) "data-v0")
$env:GEO_DATABASE_URL = "sqlite:///" + ((Join-Path $env:GEO_DATA_DIR "geo.sqlite3") -replace '\\','/')
$env:GEO_SECRET_FILE = Join-Path $env:GEO_DATA_DIR "local-secret"
.venv\Scripts\python.exe scripts\run_worker.py --once
```

worker 每个外部请求默认有 120 秒截止，整次运行默认有 900 秒截止；可用 `GEO_WORKER_REQUEST_TIMEOUT`、`GEO_WORKER_RUN_TIMEOUT` 或对应 CLI 参数调整实现参数。超时请求按未知结果收敛，不自动重发；长请求期间 worker 维护 lease heartbeat。

首切片的正式代码入口位于 `app/persistence/`、`app/models/`、`app/application/`、`app/adapters/acquisition/` 和 `app/worker/`；`app/model.py` 与 `exploration/` 仅保留历史规则回归和兼容命令。

测试不访问网络、不读取凭据、不产生平台费用。每个测试使用独立临时 SQLite 数据库。

TDD 执行记录见 [docs/development/TDD_EXECUTION_2026-10-04.md](docs/development/TDD_EXECUTION_2026-10-04.md)、[docs/development/TDD_WORKER_CYCLES_2026-10-05.md](docs/development/TDD_WORKER_CYCLES_2026-10-05.md) 和 [docs/development/TDD_WEB_CYCLES_2026-10-05.md](docs/development/TDD_WEB_CYCLES_2026-10-05.md)。独立 QA 记录见 [docs/testing/TDD_BASELINE_RECHECK_2026-10-05.md](docs/testing/TDD_BASELINE_RECHECK_2026-10-05.md) 与 [docs/testing/TDD_ACCEPTANCE_2026-10-05.md](docs/testing/TDD_ACCEPTANCE_2026-10-05.md)；后者当前只覆盖 worker 4 个公开行为。

`exploration/` 目录中的命令是历史兼容入口，实际规则来自 `app/model.py`，schema 唯一来源是 `migrations/001_initial.sql`。
