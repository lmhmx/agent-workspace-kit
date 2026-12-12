# AI 项目管理模板维护指南

本仓库是 **AI 项目管理规范与容器化模板产品**，采用“外层维护项目 + 内层通用底座 `template/` + VS Code 风格自包含插件目录 `plugins/`”分层结构。此处**不存放具体业务代码或业务数据**。

## 1. 权限与角色边界

- **维护者视角**
  - 与派生后的业务项目不同，在本仓库中 **AI 被允许**按用户指令修改 `template/`（含 `AGENTS.md` 的 `Part A 🔒`）与 `plugins/` 下的全部文件。
- **职责隔离与底座边界**
  - 外层维护工作与业务项目运行容器完全解耦。
  - 纯标准库回归测试拆分为 `tests/test_governance.py`、`tests/test_plugins.py`、`tests/test_report_cn.py`、`tests/test_project_lifecycle.py`（由 `tests/test_template.py` 聚合兼容运行，不耦合 Docker），另提供可选真实容器冒烟 `tests/test_docker_smoke.py`。
  - 派生项目根目录保持极简 3 文件（`AGENTS.md`、`README.md`、`.gitignore`），受管状态记录在 `ai_docs/.kit-manifest.json`（`schema_version: 2`）。
- **可选 Docker 沙箱与统一单容器 `box`**
  - 默认启用 Docker 容器沙箱，编排与本机配置收拢至 `.docker/`：
    - `.docker/compose.yml` 设顶层 `name:` 防多项目撞名，`box` 不硬编码 `image:`，按插件声明动态切换 `BASE_IMAGE` 与只读字体卷；
    - `.docker/Dockerfile.dockerignore` 采用严格白名单，自动汇总 `ai_plugins/*/{requirements.txt,apt-packages.txt}`；
    - `.docker/.env` 存放本机私有配置与 `DOCKER_TARGET=local|remote-ssh`（已 `.gitignore`），同时支持可选 `--devcontainer`。
  - 追加 `awkit init --no-docker` 可派生纯本机独立虚拟环境项目：零隐式插件-Docker 绑定，所有业务插件双模可用，可随时通过 `awkit upgrade --docker` 补装 `.docker/`，`hook_guard.py`、`lint.py --brief` 与 `awkit doctor` 按 `.docker/compose.yml` 存在与否自动适配。
- **自包含插件与通用钩子总线**
  - 底座内置通用钩子事件总线 `ai_src/hook_bus.py` 与单源插件运行时 `ai_src/lint_checks/_plugin_runtime.py`。
  - 内置 5 个可选插件（`sci-compute`、`report-cn`、`changelog`、`agent-hooks`、`remote-docker`，遵循 [PLUGIN_CONTRACT.md](PLUGIN_CONTRACT.md)），对 `AGENTS.md`/`TOOLS.md`/`.gitignore` 零侵入，通过 `.agents/skills/<id>/SKILL.md` 薄桩与 `lint.py --brief`/`--tools` 懒加载。
- **模块化引擎与统一 CLI**
  - 核心引擎位于纯标准库包 `scripts/kit/`：`common.py`、`plugins.py`（单源复用 `_plugin_runtime.py`）、`migrations.py`、`creator.py`、`upgrade_support.py`、`upgrader.py`（Plan-Apply 单一真源）、`cli.py`。
  - 通过 `pyproject.toml` 暴露零依赖 `awkit` 短命令（`init` / `upgrade` / `check` / `scan` / `doctor` / `plugin list|new|add|remove|validate|sync`），并保留 `scripts/kit_common.py`、`scripts/create_project.py`、`scripts/upgrade_project.py` 薄垫片。
- **不污染载荷与低耦合**
  - 任何面向模板自身的架构说明、决策记录、演进日志与测试脚本，一律放在外层目录，禁止写入 `template/` 或 `plugins/`。
  - `template/ai_src/` 与 `plugins/*/scripts/` 坚持单职责低耦合拆分；AI 默认不预读插件内容，按 `lint.py --brief`、`--tools` 与 `.agents/skills/` 薄桩按需进入对应 `ai_plugins/<id>/SKILL.md`。
- **默认闭合（fail-closed）与编码一致**
  - 受管门禁在关键文件缺失、插件契约违背、配置损坏、非法 hook JSON 或 Git 异常时必须显式阻断或告警，严禁静默放行。
  - 子进程与 JSON/IO 统一显式使用 `utf-8` / `utf-8-sig`。

## 2. 架构联动修改矩阵

修改模板任一核心组件时，必须同步核查并更新下表中的关联文件：

| 修改位置 | 必须同步核查的联动点 |
|---|---|
| `template/AGENTS.md`（B1 字段、Part A 标记块或占位符） | `scripts/kit/common.py`、`scripts/kit/creator.py`、`scripts/kit/upgrader.py`、`template/ai_src/lint_checks/check_governance.py` |
| `PLUGIN_CONTRACT.md` 或 `plugins/*/plugin.json` 契约 | `template/ai_src/lint_checks/_plugin_runtime.py`、`scripts/kit/plugins.py`、`template/ai_src/lint.py`、`template/ai_src/lint_checks/check_governance.py`、`tests/test_plugins.py` |
| `plugins/changelog/seed/log_schema.json` 或日志格式 | `plugins/changelog/scripts/log_tool.py`、`scripts/kit/creator.py`、`scripts/kit/plugins.py`、`plugins/*/plugin.json` |
| `template/.docker/compose.yml`、`template/.docker/Dockerfile.dockerignore`、`template/.docker/`、`plugins/*/compose.plugin.yml`、`plugins/*/docker/` 或 `--devcontainer` | `template/README.md`、`template/AGENTS.md`、`scripts/kit/common.py`、`scripts/kit/plugins.py`、`tests/test_governance.py`、`tests/test_docker_smoke.py` |
| `template/ai_src/hook_bus.py`、`template/ai_src/hook_utils.py`、`plugins/agent-hooks/` 或 `plugins/remote-docker/` 运行时护栏与钩子协议 | `PLUGIN_CONTRACT.md`、`plugins/agent-hooks/`、`plugins/remote-docker/`、`tests/test_plugins.py` |
| `plugins/report-cn/checks/terms/general.json` 或写作规范 | `plugins/report-cn/specs/specification-*.md`、`plugins/report-cn/checks/_doc_common.py`、`tests/test_report_cn.py` |
| `template/AGENTS.md` 文首模板基线版本号 | `pyproject.toml`、`tests/test_governance.py`、`tests/test_project_lifecycle.py` |
| Docker 基础镜像大版本标签（如 `:1` → `:2`） | `template/.docker/`、`plugins/*/compose.plugin.yml`、`plugins/*/docker/`、`plugins/*/plugin.json`、`scripts/kit/common.py`、`template/ai_src/lint_checks/_plugin_runtime.py`、`tests/test_governance.py`、`tests/test_docker_smoke.py` |
| `scripts/kit/`、`pyproject.toml` 或兼容垫片 | `scripts/kit_common.py`、`scripts/create_project.py`、`scripts/upgrade_project.py`、`.github/workflows/ci.yml`、外层 `AGENTS.md` / `README.md`、`tests/test_project_lifecycle.py` |
| `template/ai_src/` 或 `plugins/*/scripts/` 工具增删或 CLI 变更 | `template/ai_src/TOOLS.md`、`plugins/*/plugin.json`、外层 `AGENTS.md` / `README.md`、`template/README.md`、`tests/` 对应测试模块 |

> **版本粒度约定（三层解耦）**
> - 模板语义化版本（如 `v0.6.0` → `v0.6.1`/`v0.7.0`）与 Docker 基础镜像大版本标签（`:1`，如 `common-ai-base:1` / `common-ai-report:1`）及项目文档完全解耦。
> - 常规基础镜像依赖增补与维护在 `:1` 上原地重建，仅底层 Python/OS 发生破坏性换代时递增镜像大版本号（`:1` → `:2`）。
> - 早期高频迭代依托 `awkit upgrade` 的受管文件 SHA-256 摘要按内容增量同步，无需为小改动频繁升版。

## 3. 验收与交接规范

1. **回归门禁**：每次修改 `template/`、`plugins/` 或 `scripts/` 后，必须运行并确认全通过：
   ```powershell
   python tests/test_template.py -v
   python -m scripts.kit.cli plugin list
   ```
2. **模板基线自检**：确认通用底座自身可过基线体检：
   ```powershell
   python template/ai_src/lint.py
   ```
3. **决策与日志记账**：
   - 实质性架构调整或功能变更，须追加记录至外层 `ai_docs/decisions.md`（编号按当前末尾顺延，每条 ≤ 5 行）。
   - 同时调用 `plugins/changelog/scripts/log_tool.py`（注意 `--root` 须置于子命令之前）写入外层 `ai_docs/events.jsonl`：
   ```powershell
   python plugins/changelog/scripts/log_tool.py --root . add --tool <工具名> -l <M|C> -a <action> -t <tag1,tag2> -m "<摘要>"
   ```

## 4. 安全与 Git 规范

- 未经用户明确要求，禁止自动执行 `git commit` / `git push` / `git reset --hard`。
- 不要修改或删除 `.github/modernize/` 目录下的外部插件运行时文件（CI 工作流 `.github/workflows/` 除外）。

## 5. 导航索引

| 用途 | 路径 |
|---|---|
| 体系总览、壳核结构、自包含插件与派生指南 | [README.md](README.md) |
| 插件契约 v1 规范与第三方插件开发指南 | [PLUGIN_CONTRACT.md](PLUGIN_CONTRACT.md) |
| 关键架构决策账本 | [ai_docs/decisions.md](ai_docs/decisions.md) |
| 模板演进变更日志（自动视图 / 词表） | [ai_docs/changelog.md](ai_docs/changelog.md) / [ai_docs/log_schema.json](ai_docs/log_schema.json) |
| 统一 CLI 与包元数据 | [pyproject.toml](pyproject.toml) / [scripts/kit/cli.py](scripts/kit/cli.py) |
| 插件引擎 / 派生 / Plan-Apply 升级核心 | [scripts/kit/plugins.py](scripts/kit/plugins.py) / [scripts/kit/creator.py](scripts/kit/creator.py) / [scripts/kit/upgrader.py](scripts/kit/upgrader.py) |
| 纯标准库回归测试聚合入口 / 可选容器冒烟 | [tests/test_template.py](tests/test_template.py) / [tests/test_docker_smoke.py](tests/test_docker_smoke.py) |
| 内层通用底座规范载荷 | [template/AGENTS.md](template/AGENTS.md) |
