# `awkit` 核心引擎架构地图与改动导航

本文仅记录**跨文件、长期稳定**的架构边界、数据契约与改动入口；单模块内部流程与局部不变量直接维护在各 `awkit/*.py` 模块顶部 docstring 与行内注释中，避免文档与代码脱节。

> 关联文档：[specification-模板维护与联动矩阵.md](dev/specification-模板维护与联动矩阵.md)（模板变更联动）｜[PLUGIN_CONTRACT.md](../PLUGIN_CONTRACT.md)（插件契约）｜[decisions.md](dev/decisions.md)（ADR 台账）

---

## 1. 硬性工程约束

- **双层隔离**：外层管理项目（`awkit/`、`tests/`、`docs/dev/`、根 `.awkit/`）与内层模板载荷（`template/`、`plugins/`）严格分离；外层文档与测试严禁写入 `template/` 或 `plugins/`。
- **模板独立自洽**：`template/` 派生后的项目不依赖 `awkit` 即可独立运行与协作；`awkit` 仅作为松耦合的可选辅助小工具箱。
- **纯标准库零依赖**：`awkit/` 与 `tests/` 仅依赖 Python 3.11+ 标准库。
- **源码 / Wheel 双模式**：`awkit/common.py:_resolve_kit_roots` 统一解析资源目录——源码运行读仓库 `template/` 与 `plugins/`，wheel 安装后自动回退至 `awkit/_bundled/{template,plugins}`。
- **四层独立版本**：模板基线版本号唯一定义于 `pyproject.toml`；插件版本在 `plugins/<id>/plugin.json`；契约用 `schema_version`；共享 Docker 基础镜像用 `:1` 大版本标签。

---

## 2. 模块 4 层单向依赖 DAG

`awkit/` 保持严格无环单向依赖（禁止底层逆向 import 上层）：

```text
Level 4 · CLI 薄封装层
  __main__.py ──▶ cli.py                # 仅负责 argparse、6 项子命令分发与表格/JSON 渲染

Level 3 · 领域编排层（6 项独立小工具命令，彼此解耦）
  ├── creator.py                        # init 一次性项目派生
  ├── brief.py                          # brief 只读开工快照（README、@HUMAN 批注、Git、容器）
  ├── lint.py                           # lint 只读业务检查调度与插件隔离作用域
  ├── plugin_scaffold.py                # 自定义插件脚手架生成器（scaffold_new_plugin）
  ├── plugins.py                        # plugin 生命周期管理 + run 插件脚本调度
  └── docker_images.py                  # docker 按需项目容器脚手架（init）与共享基础镜像注册表、拓扑构建

Level 2 · 单源运行时与支撑层（禁止依赖 Level 3/4）
  ├── plugin_schema.py                  # 插件契约校验、冲突检测、混合发现与单文件覆写解析
  ├── plugin_sync.py                    # 插件宿主同步（.docker/ 依赖、compose 区块、seeds、.env）与漂移检查
  ├── plugin_sdk.py                     # 供插件脚本复用的极薄 SDK（stdio、寻根、配置与 .env 读取）
  ├── wheel_builder.py                  # 纯标准库本地 awkit wheel 离线打包器
  ├── verify.py                         # 按模块/按 Git 改动路径分别执行的业务验证调度器
  └── lint_checks/                      # LintContext 与极简 check_governance.py（密钥、断链、reference/releases 保护与 .docker/ 同步漂移）

Level 1 · 最底层原语（禁止依赖同包其他模块）
  └── common.py                         # 路径常量、项目配置读写与 Schema 校验、NUL 分隔 Git 状态解析、.docker/.env 读写与环境探测、项目名推断、资源路径与向上寻根
```

---

## 3. 跨模块持久契约

| 契约 | 载体 / 位置 | 核心不变量 |
|---|---|---|
| **项目配置** | `.awkit/config.json` | 声明 `enabled_plugins`、可选 `verify`、`options`（`lint` 质检）与 `plugins.<id>`（`run` 工具参数），经 `validate_project_config` 校验 |
| **混合插件解析** | 内置 `plugins/` + `.awkit/plugins/<id>/` | 本地同名相对路径自动覆写内置单文件；本地目录名须与 `id` 一致且禁止抢注未启用内置 ID |
| **极简治理边界** | `awkit/lint_checks/check_governance.py` | 校验 `.gitignore` 密钥兜底、核心文档相对路径断链、`reference/` 只读与 `releases/` 只增不改，以及 `.docker/` 插件同步漂移；不校验排版格式、字数、日期或哈希 |
| **退出码契约** | 全局 CLI | `0` 成功；`1` 参数/校验/质检/运行失败（`brief` 遇 `plugin_errors` 或 `verify_error` 亦返回 `1`） |

---

## 4. 常见改动导航表（改什么 → 动哪几个文件）

| 开发需求 | 必改模块 | 联动核查 / 同步更新 |
|---|---|---|
| **新增或调整 CLI 子命令** | 对应领域模块 + `awkit/cli.py`（保持薄封装） | `common.resolve_default_dest()` 向上寻根；`tests/test_project_lifecycle.py` |
| **扩展 Plugin Contract v1 字段** | `awkit/plugin_schema.py` + `awkit/plugin_sync.py` | `PLUGIN_CONTRACT.md`；`tests/test_plugins.py` |
| **修改 `template/` 或内置插件** | `template/` 或 `plugins/<id>/` | 先核查 [specification-模板维护与联动矩阵.md](dev/specification-模板维护与联动矩阵.md) |
| **新增随 wheel 分发的顶层资源** | `pyproject.toml`（`force-include`） | `awkit/common.py:_resolve_kit_roots`；`tests/test_project_lifecycle.py`（wheel 用例） |

---

## 5. 测试布局与验收流水线

`tests/test_template.py`（支持 `-j auto` 并发）聚合 4 个纯标准库回归测试模块：
- `tests/test_governance.py`：L2 极简治理、`brief`、`lint`、插件同步与跨插件模块隔离
- `tests/test_plugins.py`：Plugin Contract v1、4 个内置插件与第三方 Drop-in 插件
- `tests/test_report_cn.py`：`report-cn` 编排、文档质检与 OOXML/OMML/TeX 脚本
- `tests/test_project_lifecycle.py`：`init`、`verify`、`docker` 与 wheel 打包
- `tests/test_docker_smoke.py`：可选真实 Docker 冒烟（不随默认套件运行）

**提测必跑验收**：
```bash
python tests/test_template.py -v -j auto
python -m awkit lint
python -m awkit lint --dest template
python -m awkit brief
```
