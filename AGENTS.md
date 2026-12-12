# AI 项目管理模板维护指南

本仓库是 **AI 项目管理规范与容器化模板产品**（采用“外层维护项目 + 内层通用底座 `template/` + 可选能力包 `packs/`”结构）。此处**不存放具体业务代码或业务数据**。

## 1. 权限与角色边界

- **维护者视角**：与派生后的业务项目不同，在本仓库中 **AI 被允许**按用户指令修改 `template/`（含 `AGENTS.md` 的 `Part A 🔒`）与 `packs/` 下的全部文件。
- **职责隔离**：外层维护工作与业务项目运行容器完全解耦；回归测试 `tests/test_template.py` 仅使用宿主机 Python 标准库运行，不耦合 Docker。派生项目采用根目录 `compose.yml` + 原生 `docker compose`（无 `docker_ctl.py` / `stack.json`），支持可选 `--container` / `--devcontainer`、4 个默认关闭（`default: false`）的能力包（`sci-compute`、`report-cn`、`parallel`、`changelog`）、按需 `.agents/skills/*/SKILL.md` 技能路由，以及可见 `ai_src/` & `ai_docs/` + 隐藏清单 `ai_docs/.kit-manifest.json`。
- **不污染载荷**：任何面向模板自身的架构说明、决策记录、演进日志与测试脚本，一律放在外层目录，禁止写入 `template/` 或 `packs/`。
- **低耦合与渐进式披露**：`template/ai_src/` 与 `packs/*/scripts/` 坚持单职责低耦合拆分，并通过 `template/ai_src/TOOLS.md` + `--help` 分层索引，避免 AI 预读全部脚本源码。
- **默认闭合（fail-closed）与编码一致**：受管门禁在关键文件缺失、配置损坏或 Git 异常时必须显式阻断或告警，严禁静默放行；子进程与 JSON/IO 统一显式使用 `utf-8` / `utf-8-sig`。

## 2. 架构联动修改矩阵

修改模板任一核心组件时，必须同步核查并更新下表中的关联文件：

| 修改位置 | 必须同步核查的联动点 |
|---|---|
| `template/AGENTS.md`（B1 字段、Part A 标记块、插槽或占位符） | `scripts/kit_common.py`、`scripts/create_project.py`、`scripts/upgrade_project.py`、`packs/*/pack.json`、`template/ai_src/lint_checks/check_governance.py` |
| `packs/changelog/seed/log_schema.json` 或日志格式 | `packs/changelog/scripts/log_tool.py`、`scripts/create_project.py`、`scripts/upgrade_project.py`、`packs/*/pack.json` |
| `template/compose.yml`、`template/.docker/`、`packs/*/docker/` 或 `--devcontainer` | `template/README.md`、`template/AGENTS.md`、`scripts/kit_common.py`、`scripts/create_project.py`、`scripts/upgrade_project.py`、`tests/test_template.py` |
| `packs/*/skills/` 或 `.agents/skills/*/SKILL.md` 技能路由 | `packs/*/pack.json`、`template/ai_src/lint_checks/check_governance.py`、`template/ai_docs/lint_config.json`、`scripts/create_project.py`、`scripts/upgrade_project.py`、`tests/test_template.py` |
| `packs/report-cn/checks/terms/general.json` 或写作规范 | `packs/report-cn/specs/specification-*.md`、`packs/report-cn/checks/_doc_common.py` |
| `template/AGENTS.md` 文首模板基线版本号 | `template/compose.yml`、`template/.docker/base/*`、`packs/*/docker/*`、`packs/*/pack.json`、`tests/test_template.py` |
| `template/ai_src/` 或 `packs/*/scripts/` 工具增删或 CLI 变更 | `template/ai_src/TOOLS.md`、`scripts/kit_common.py`、`packs/*/pack.json`、外层 `AGENTS.md` / `README.md`、`template/README.md`、`tests/test_template.py` |

> **版本粒度约定**：修订号 `PATCH`（如 `0.1.0` → `0.1.1`）仅改文档或脚本时复用 `0.1` 系列共用镜像；修改 `.docker/base/` 或 `packs/*/docker/` 时递增 `MINOR`（如 `0.2.0`）并同步 `docker_series`（`0.2`）。

## 3. 验收与交接规范

1. **回归门禁**：每次修改 `template/`、`packs/` 或 `scripts/` 后，必须运行并确认全通过：
   ```powershell
   python tests/test_template.py -v
   ```
2. **模板基线自检**：确认通用底座自身可过基线体检：
   ```powershell
   python template/ai_src/lint.py
   ```
3. **决策与日志记账**：实质性架构调整或功能变更，须追加记录至外层 `ai_docs/decisions.md`（编号按当前末尾顺延，每条 ≤ 5 行），并调用 `packs/changelog/scripts/log_tool.py`（注意 `--root` 须置于子命令之前）写入外层 `ai_docs/events.jsonl`：
   ```powershell
   python packs/changelog/scripts/log_tool.py --root . add --tool <工具名> -l <M|C> -a <action> -t <tag1,tag2> -m "<摘要>"
   ```

## 4. 安全与 Git 规范

- 未经用户明确要求，禁止自动执行 `git commit` / `git push` / `git reset --hard`。
- 不要修改或删除 `.github/modernize/` 目录下的外部插件运行时文件（CI 工作流 `.github/workflows/` 除外）。

## 5. 导航索引

| 用途 | 路径 |
|---|---|
| 体系总览、壳核结构、能力包与派生指南 | [README.md](README.md) |
| 关键架构决策账本 | [ai_docs/decisions.md](ai_docs/decisions.md) |
| 模板演进变更日志（自动视图 / 词表） | [ai_docs/changelog.md](ai_docs/changelog.md) / [ai_docs/log_schema.json](ai_docs/log_schema.json) |
| 新项目一键派生 / 升级脚本 | [create_project.py](scripts/create_project.py) / [upgrade_project.py](scripts/upgrade_project.py) |
| 纯标准库回归测试 / 可选容器冒烟 | [tests/test_template.py](tests/test_template.py) / [tests/test_docker_smoke.py](tests/test_docker_smoke.py) |
| 内层通用底座规范载荷 | [template/AGENTS.md](template/AGENTS.md) |
