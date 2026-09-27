# GEO V0

当前工程入口是 [TECH_BASELINE.md](TECH_BASELINE.md)。它指向产品基线、技术决策、数据模型、架构和验证文档，并标明哪些能力已经实现、哪些仍待验证。

实施阶段、模块依赖、验收闸门和首个真实项目路径见 [ROADMAP_v0.1.md](ROADMAP_v0.1.md)。

执行正式本地测试：

```powershell
python -m unittest discover -s tests -v
python scripts/run_tests.py
```

初始化空库并运行离线 Mock worker：

```powershell
python -m alembic upgrade head
python -m scripts.run_worker --once
```

首切片的正式代码入口位于 `app/persistence/`、`app/models/`、`app/application/`、`app/adapters/acquisition/` 和 `app/worker/`；`app/model.py` 与 `exploration/` 仅保留历史规则回归和兼容命令。

测试不访问网络、不读取凭据、不产生平台费用。每个测试使用独立临时 SQLite 数据库。

`exploration/` 目录中的命令是历史兼容入口，实际规则来自 `app/model.py`，schema 唯一来源是 `migrations/001_initial.sql`。
