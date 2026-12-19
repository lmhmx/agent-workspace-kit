# `awkit` 核心引擎架构地图与改动导航

本文仅记录**跨文件、长期稳定**的架构边界、数据契约与改动入口；单模块内部流程与局部不变量直接维护在各 `awkit/*.py` 模块顶部 docstring 与行内注释中，避免文档与代码脱节。

> 关联文档：[specification-模板维护与联动矩阵.md](dev/specification-模板维护与联动矩阵.md)（模板变更联动）｜[PLUGIN_CONTRACT.md](../PLUGIN_CONTRACT.md)（插件契约）｜[decisions.md](dev/decisions.md)（ADR 台账）

---

## 1. 硬性工程约束

- **双层隔离**：外层管理项目（`awkit/`、`tests/`、`docs/dev/`、根 `.awkit/`）与内层模板载荷（`template/`、`plugins/`）严格分离；外层文档与测试严禁写入 `template/` 或 `plugins/`。
- **纯标准库零依赖**：`awkit/` 与 `tests/` 仅依赖 Python 3.11+ 标准库。
- **源码 / Wheel 双模式**：`awkit/common.py:_resolve_kit_roots` 统一解析资源目录——源码运行读仓库 `template/` 与 `plugins/`，wheel 安装后自动回退至 `awkit/_bundled/{template,plugins}`。
- **四层独立版本**：模板基线版本号唯一定义于 `pyproject.toml`；插件版本在 `plugins/<id>/plugin.json`；清单/契约用 `schema_version`；共享 Docker 基础镜像用 `:1` 大版本标签。
- **跨平台 UTF-8 与 Fail-Closed**：所有文件显式 `utf-8`（读兼容 `utf-8-sig`），哈希统一 `\r\n -> \n` 归一化；契约损坏、受管冲突或未启用插件调用默认阻断，不做静默降级。

---

## 2. 模块 4 层单向依赖 DAG

`awkit/` 保持严格无环单向依赖（禁止底层逆向 import 上层）：

```text
Level 4 · CLI 薄封装层
  __main__.py ──▶ cli.py                # 仅负责 argparse、子命令分发与表格/JSON 渲染

Level 3 · 领域编排层（10 项顶层命令按职责正交划分）
  ├── creator.py                        # init 派生流水线
  ├── upgrader.py                       # upgrade 纯内存 Plan-Apply 引擎
  ├── diagnostics.py                    # scan 跨目录扫描 + doctor 六维体检
  ├── lint.py                           # brief 开工快照 + lint 只读质检调度
  ├── plugins.py                        # plugin 生命周期管理 + run 工具调度
  ├── docker_images.py                  # docker 共享基础镜像注册表、拓扑构建与离线打包
  └── hook_bus.py                       # hook 事件总线与 git/claude/cursor 接线

Level 2 · 单源运行时与支撑层（禁止依赖 Level 3/4）
  ├── plugin_runtime.py                 # 插件契约校验、冲突检测、混合发现与宿主同步单源
  ├── upgrade_support.py                # UpgradePlan、_RollbackGuard 回滚、Diff 与 --adopt
  ├── verify.py                         # 按模块/按 Git 改动路径分别执行的业务验证调度器
  ├── migrations.py                     # 声明式有序版本迁移注册表
  ├── hook_utils.py                     # 跨平台路径归一化、Shell 词法分段与透传解包
  └── lint_checks/                      # LintContext 与核心内置检查器 check_governance.py

Level 1 · 最底层原语（禁止依赖同包其他模块）
  └── common.py                         # manifest v3、哈希、AGENTS 拼接、资源路径与向上寻根
```

---

## 3. 跨模块持久契约

| 契约 | 载体 / 位置 | 核心不变量 |
|---|---|---|
| **项目清单** | `.awkit/manifest.json` (`schema_version: 3`) | 记录 `kit_version`、`docker` 开关、`sec0_sha256`、`part_b_sha256`、`managed_files`（`compose.yml` 经剥离插件块归一化后算哈希）、`resolved_conflicts` 与 `plugins.<id>`（含 `digest` 与 `override_digest`） |
| **项目配置** | `.awkit/config.json` | 声明 `enabled_plugins`（内置插件不拷贝源码）、质检开关与阈值覆写 |
| **`AGENTS.md` 三段协议** | 根 `AGENTS.md` | `# 0`（受管版本号）+ `Part A`（项目自有，升级永不覆盖）+ `<!-- KIT:PART-B BEGIN -->` 起 `Part B 🔒`（受管） |
| **混合插件解析** | 内置 `plugins/` + `.awkit/plugins/<id>/` | 本地同名相对路径自动覆写内置单文件（仅变化 `override_digest`，不触发基线失步）；本地目录名须与 `id` 一致且禁止抢注未启用内置 ID |
| **退出码契约** | 全局 CLI | `0` 成功/同步；`1` 参数/校验/质检/运行失败或 `out_of_sync`；`2` 升级冲突（需 `--resolve`/`--force`）或 `hook_bus` 阻断；卸载所有钩子插件后 `hook_bus` 安全返回 `0`（防 Cursor `failClosed` 锁死） |

---

## 4. 常见改动导航表（改什么 → 动哪几个文件）

| 开发需求 | 必改模块 | 联动核查 / 同步更新 |
|---|---|---|
| **新增或调整 CLI 子命令** | 对应领域模块 + `awkit/cli.py`（保持薄封装） | `common.resolve_default_dest()` 向上寻根；`tests/test_project_lifecycle.py`；顶层命令变化同步 `README.md` / `AGENTS.md` |
| **调整核心治理规则/阈值** | `awkit/lint_checks/check_governance.py`（`AgentsThresholds`） | `tests/test_governance.py`；领域专属检查优先做进插件 `checks/check_*.py` |
| **扩展 Plugin Contract v1 字段** | `awkit/plugin_runtime.py`（校验 + `sync_plugins`） | `PLUGIN_CONTRACT.md`；`tests/test_plugins.py`（含负面 fail-closed 用例） |
| **新增一次性版本迁移** | `awkit/migrations.py` | `upgrader.plan_upgrade()` 自动对账 `manifest.applied_migrations` |
| **修改 `template/` 或内置插件** | `template/` 或 `plugins/<id>/` | 先核查 [specification-模板维护与联动矩阵.md](dev/specification-模板维护与联动矩阵.md)；改完运行 `python -m awkit upgrade --dest . --allow-dirty` 自举同步 |
| **新增随 wheel 分发的顶层资源** | `pyproject.toml`（`force-include`） | `awkit/common.py:_resolve_kit_roots`；`tests/test_project_lifecycle.py`（wheel 用例） |

---

## 5. 测试布局与验收流水线

`tests/test_template.py`（支持 `-j auto` 并发）聚合全部 41 项纯标准库回归测试：
- `tests/test_governance.py`：双基线治理、`brief`、`lint`、插件同步与跨插件模块隔离
- `tests/test_plugins.py`：Plugin Contract v1、6 个内置插件、第三方插件与 `hook_bus` 护栏
- `tests/test_report_cn.py`：`report-cn` 编排、文档质检与 OOXML/OMML/TeX 脚本
- `tests/test_project_lifecycle.py`：`init`、`upgrade`（Plan-Apply/回滚/`--adopt`/双模切换）、`scan`、`doctor`、`docker` 与 wheel 打包
- `tests/test_docker_smoke.py`：可选真实 Docker 冒烟（不随默认套件运行）

**提测必跑验收**：
```bash
python tests/test_template.py -v -j auto
python -m awkit lint
python -m awkit lint --dest template
python -m awkit upgrade --dest . --check
python -m awkit doctor --dest .
```
实质性架构变更追加 `docs/dev/decisions.md`（≤ 5 行），并经 `python -m awkit run changelog log_tool -- add ...` 与 `-- validate` 记账校验。
