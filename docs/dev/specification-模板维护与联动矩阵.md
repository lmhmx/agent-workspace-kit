# 模板仓库维护规范与架构联动修改矩阵

本专题为 `agent-workspace-kit` 管理项目的维护细则与联动核查表，由根目录 [AGENTS.md](../../AGENTS.md) A4 索引。

## 1. 维护者权限与职责边界

- **专名口径**
  - **管理项目**：指本仓库自身（`awkit/`、`tests/`、`docs/`、`.awkit/`）。
  - **模板项目**：指用于派生业务项目的 `template/` 与 `plugins/`。
- **不污染载荷**：任何面向模板自身的架构说明、决策记录与测试脚本，一律放在外层目录，禁止写入 `template/` 或 `plugins/`。
- **模板独立自洽**：`template/` 派生出的项目不依赖 `awkit` 即可独立运行；`awkit` 仅作为松耦合的辅助工具箱。

## 2. 架构联动修改矩阵

| 修改位置 | 必须同步核查的联动点 |
|---|---|
| `template/AGENTS.md` 或 `template/README.md` | `awkit/creator.py`、`awkit/check.py`、`tests/test_governance.py`、`tests/test_project_lifecycle.py` |
| `PLUGIN_CONTRACT.md` 或 `plugins/*/plugin.json` | `awkit/plugin_schema.py`、`awkit/plugin_sync.py`、`awkit/plugins.py`、`awkit/check.py`、`tests/test_plugins.py` |
| `awkit/docker_base/project_template/*`、`awkit/docker_base/*`、`awkit/docker_base/catalog.json`、`awkit/docker_images.py` | `awkit/plugin_schema.py`、`awkit/plugin_sync.py`、`tests/test_governance.py`、`tests/test_project_lifecycle.py`、`tests/test_docker_smoke.py` |
| `plugins/report-cn/checks/terms/general.json` 或写作规范 | `plugins/report-cn/技术报告写作与自检规范.md`、`plugins/report-cn/checks/_doc_common.py`、`plugins/report-cn/scripts/check.py`、`tests/test_report_cn.py` |
| `awkit/` 核心引擎或 `pyproject.toml` | `docs/architecture.md`、`.github/workflows/ci.yml`、`tests/test_project_lifecycle.py` |

## 3. 验收门禁

```powershell
python tests/test_template.py -v -j auto
python -m awkit check
python -m awkit check --dest template
python -m awkit brief
```
