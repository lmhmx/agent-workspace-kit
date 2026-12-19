# 模板仓库维护规范与架构联动修改矩阵

本专题为 `agent-workspace-kit` 模板产品自身（管理项目）的详细维护细则与联动核查表，由根目录 [AGENTS.md](../../AGENTS.md) A4 单跳索引。

## 1. 维护者权限与职责边界

- **专名口径（严禁混淆）**
  - **管理项目**：指本仓库自身（外层维护体系、`awkit/`、`tests/`、`docs/dev/` 与根自举配置 `.awkit/`）。
  - **模板项目**：指被维护与用于派生业务项目的内层体系（`template/` 与 `plugins/`）。
- **维护者视角**
  - 与派生后的业务项目不同，在本仓库中 **AI 被允许**按用户指令修改 `template/`（含 `template/AGENTS.md`）与 `plugins/` 下的全部文件。
  - 根 `AGENTS.md` Part B 🔒 与 `.awkit/manifest.json` 为本仓库自举（`--no-docker` 本机模式）的受管状态，修改 `template/` 或 `plugins/` 后应通过 `python -m awkit upgrade --dest . --allow-dirty` 同步，不手工修改受管区。
- **职责隔离与底座边界**
  - 外层维护工作与业务项目运行容器完全解耦；不存放具体业务代码或业务数据，也不在仓库根目录创建空的 `src/`、`docs/`、`reference/`、`deliverables/`。
  - 纯标准库回归测试拆分为 `tests/test_governance.py`、`tests/test_plugins.py`、`tests/test_report_cn.py`、`tests/test_project_lifecycle.py`（由 `tests/test_template.py` 聚合运行，不耦合 Docker），另提供可选真实容器冒烟 `tests/test_docker_smoke.py`。
  - 派生项目根目录保持极简 3 文件（`AGENTS.md`、`README.md`、`.gitignore`），工具配置与受管状态记录在 `.awkit/`（`config.json`、`manifest.json`、`schema_version: 3`），工程元文档归于 `docs/dev/`。
- **不污染载荷与低耦合**
  - 任何面向模板自身的架构说明、决策记录、演进日志与测试脚本，一律放在外层目录，禁止写入 `template/` 或 `plugins/`。
  - `awkit/` 与 `plugins/*/scripts/` 坚持单职责低耦合拆分；AI 默认不预读插件内容，按 `awkit brief` 与 `awkit run --list` 索引按需执行 `awkit plugin show <id>` 阅读对应 `SKILL.md`。
- **默认闭合（fail-closed）与编码一致**
  - 受管门禁在关键文件缺失、插件契约违背、配置损坏、非法 hook JSON 或 Git 异常时必须显式阻断或告警，严禁静默放行。
  - 子进程与 JSON/IO 统一显式使用 `utf-8` / `utf-8-sig`。

## 2. 架构联动修改矩阵

修改模板任一核心组件时，必须同步核查并更新下表中的关联文件：

| 修改位置 | 必须同步核查的联动点 |
|---|---|
| `template/AGENTS.md`（Part A 置顶、Part B 标记块或占位符） | `awkit/common.py`、`awkit/creator.py`、`awkit/upgrader.py`、`awkit/lint_checks/check_governance.py`、外层自举 `python -m awkit upgrade --dest .` |
| `template/README.md` 或 `template/.gitignore` | `awkit/common.py`、`awkit/creator.py`、`awkit/lint.py`、`tests/test_governance.py`、`tests/test_project_lifecycle.py` |
| `PLUGIN_CONTRACT.md` 或 `plugins/*/plugin.json` 契约 | `awkit/plugin_runtime.py`、`awkit/plugins.py`、`awkit/lint.py`、`awkit/lint_checks/check_governance.py`、`tests/test_plugins.py` |
| `plugins/changelog/seed/log_schema.json` 或日志格式 | `plugins/changelog/scripts/log_tool.py`、`awkit/creator.py`、`awkit/plugins.py`、`plugins/changelog/plugin.json` |
| `template/.docker/*`、`awkit/docker_base/*`、`awkit/docker_images.py` 或 `--devcontainer` | `template/README.md`、`template/AGENTS.md`、`awkit/common.py`、`awkit/plugin_runtime.py`、`tests/test_governance.py`、`tests/test_docker_smoke.py` |
| `awkit/hook_bus.py`、`awkit/hook_utils.py`、`plugins/agent-hooks/` 或 `plugins/remote-docker/` 运行时护栏 | `PLUGIN_CONTRACT.md`、`plugins/agent-hooks/`、`plugins/remote-docker/`、`tests/test_plugins.py` |
| `plugins/report-cn/checks/terms/general.json` 或写作规范 | `plugins/report-cn/specs/specification-*.md`、`plugins/report-cn/checks/_doc_common.py`、`tests/test_report_cn.py` |
| `pyproject.toml` 模板版本号（唯一真源） | 无需手改源码注释、文档或测试；直接运行 `python -m awkit upgrade --dest . --allow-dirty` 同步管理项目自举清单与 `AGENTS.md` 文首即可 |
| Docker 基础镜像大版本标签（如 `:1` → `:2`） | `awkit/docker_base/*`、`awkit/docker_images.py`、`template/.docker/*`、`plugins/*/docker/*`、`plugins/*/plugin.json`、`awkit/common.py`、`awkit/plugin_runtime.py`、`tests/test_governance.py`、`tests/test_docker_smoke.py` |
| `awkit/`、`pyproject.toml` 或 CI 门禁 | `.github/workflows/ci.yml`、外层 `AGENTS.md` / `README.md`、`tests/test_project_lifecycle.py` |

## 3. 版本粒度约定（四层独立单一真源）

- **模板整体版本**：唯一定义于 `pyproject.toml` 的 `project.version`（`template/AGENTS.md` 使用 `{{KIT_VERSION}}` 在派生/升级时自动注入）；源码 docstring、说明文档与测试不得硬编码当前模板版本号。
- **插件独立版本**：各插件独立维护于 `plugins/<id>/plugin.json`（`version` 与最低兼容 `requires_kit`），模板升版时未改动插件保持原版本号。
- **协议与清单结构版本**：各自维护于 `schema_version`（Plugin Contract `1`、清单 `3`），仅破坏性结构变更时递增。
- **Docker 镜像大版本**：独立大版本标签（`:1`，如 `common-ai-base:1` / `common-ai-report:1`），仅底层 Python/OS 破坏性换代时递增；单文件增量更新由清单 `SHA-256` 摘要驱动，未改动文件自动跳过。

## 4. 验收门禁与日志记账流程

1. 同步自举副本（若改动了 `template/` 或内置插件）：
   ```powershell
   python -m awkit upgrade --dest . --allow-dirty
   python -m awkit upgrade --dest . --check
   ```
2. 运行全套纯标准库回归测试与双基线体检：
   ```powershell
   python tests/test_template.py -v
   python -m awkit lint
   python -m awkit lint --dest template
   python -m awkit plugin list
   ```
3. 实质性架构调整或功能变更记入 `docs/dev/decisions.md`（每条 ≤ 5 行），并记入外层变更日志：
   ```powershell
   python -m awkit run changelog log_tool -- add --tool <工具名> -l <M|C> -a <action> -t <tag1,tag2> -m "<摘要>"
   python -m awkit run changelog log_tool -- validate
   ```
