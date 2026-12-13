# agent-workspace-kit（AI 项目管理规范与容器化模板）

本仓库采用**“外层维护项目 + 内层通用底座 `template/` + VS Code 风格自包含插件 `plugins/`”**的分层架构，向各类 AI 协作项目一键派生零冗余的项目骨架，并通过零依赖统一 CLI `awkit` 管理项目派生、Plan-Apply 升级、内置/第三方即插即用插件、跨项目扫描与健康诊断。

- **四层独立版本（单一真源）**：模板整体版本号唯一定义于 [pyproject.toml](pyproject.toml)（可用 `awkit --version` 查询）；各插件独立版本维护在 `plugins/<id>/plugin.json`；插件契约/清单使用独立 `schema_version`；Docker 基础镜像采用独立大版本标签 **`:1`**（以 `.docker/compose.yml` 与插件 `compose.plugin.yml` 为真源）。

> **AI 操作规范入口**
> - 维护本模板仓库的任何 AI 工具开始任务前，必须先完整阅读 [AGENTS.md](AGENTS.md)（含权限边界与架构联动矩阵）。
> - 插件开发契约见 [PLUGIN_CONTRACT.md](PLUGIN_CONTRACT.md)；历史架构决策见 [ai_docs/decisions.md](ai_docs/decisions.md)。

## 核心设计特点

### 1. VS Code 风格自包含插件 + 零侵入核心文档

每个插件完整收敛在派生项目的 `ai_plugins/<id>/` 目录中，由 `plugin.json`（`schema_version: 1`，详见 [PLUGIN_CONTRACT.md](PLUGIN_CONTRACT.md)）声明触发条件与 6 类可选扩展点（`checks`、`tools`、`hooks`、`docker`、`workspace_seeds`、`log_tags`）。

- 彻底移除 `AGENTS.md` 与 `TOOLS.md` 中的 `<!-- PACK:... -->` 槽位，且永不自动改写项目根目录 `.gitignore`，实现零侵入热插拔与第三方 Drop-in 扩展。
- 多代理协作收敛至 `AGENTS.md` A4“父 AI 与子 Agent 汇聚规范（对外单一出口）”，不再维护重型并行任务卡与 worktree 同步脚本。

**内置 5 个自包含插件（均按需安装）**：

- **`sci-compute`**
  - 声明式科研 Python 依赖（`requirements.txt` 自动汇总入 `box`，本机模式可直接 `pip install -r`）与同源 300 DPI 绘图规范。
- **`report-cn`**
  - 中文技术报告 / 论文 / Word / PPT 交付与去 AI 化自检插件，内置 `markdown`/`tex`/`docx`/`pptx` 四个按需触发检查器（`on_demand`，裸跑 `lint.py` 零 `[SKIP]` 噪音）与 6 个排版精修脚本。
  - Docker 模式下自动将项目统一工作容器 `box` 的基础镜像切为 `common-ai-report:1` 并挂载宿主机字体，与 `sci-compute` 等插件在同一 `box` 内无缝协作。
- **`changelog`**
  - 结构化分级变更日志套件（`ai_plugins/changelog/scripts/log_tool.py` + `events.jsonl` / `changelog.md` / `log_schema.json` / `.gitattributes` 种子）。
- **`agent-hooks`**
  - AI 核心运行时护栏插件（`ai_plugins/agent-hooks/scripts/hook_guard.py`），通过 `contributions.hooks` 挂载至底座通用事件总线 `ai_src/hook_bus.py`（共享 `ai_src/hook_utils.py` 并注入归一化 `_awkit` 负载）；默认不往项目根目录自动创建 `.claude/` 或 `.cursor/`，仅在需要时通过 `install-client claude|cursor|all` 按需生成对应客户端接线配置：
    - `session-start`：自动注入开工快照；
    - `pre-edit`：阻断改写清单、Part A、`[U]` 人类规则、`.docker/.env` 与受管 🔒 文件；
    - `pre-bash`：阻断高危命令（`git push -f`、`git reset --hard`、`rm -rf`、受保护写入重定向及经 `docker exec`/`ssh` 透传片段），并在存在 `.docker/compose.yml` 的 Docker 模式下阻断宿主机 `python src/...` / `python -c` 导入 `src`（`--no-docker` 本机模式自动放行业务 Python，其余安全护栏保持生效）；
    - `stop`：输出非阻断交接提醒。
  - 卸载 `agent-hooks` 后底座 `ai_src/hook_bus.py` 安全返回 `0`（永不锁死 Cursor `failClosed: true`）；本地插件 `plugin.json` 损坏时亦自动解除自锁以便修复。
- **`remote-docker`**
  - 远程 Linux 服务器 Docker 原位协作插件（`scripts/remote_docker.py` + `scripts/hook_remote_guard.py`），坚持单源服务器模式（文件仅存远程服务器，零整仓本地复制同步）。
  - 远程开发首选直接连接服务器工作区并保持默认 `DOCKER_TARGET=local`；无法直连远程工作区时，由人类在自说明 `.docker/.env` 设 `DOCKER_TARGET=remote-ssh`（本地仅作控制桩，复用 `~/.ssh/config` 主机别名）。
  - 提供 `status`/`compose`/`exec`/`run-bg`/`ps`/`kill`/`logs` 以及受控单文件单向拉取 `fetch`（全支持 `--dry-run`，落盘限定 `.ai-tmp/`），并通过 `hook_remote_guard.py` 自动拦截全局 `docker context use` 污染与误在本地执行的业务 `docker compose` 命令。

### 2. 懒加载技能路由 + 单源插件运行时与动态聚合

- **单源运行时**：插件契约校验、冲突检测、目录摘要与宿主同步逻辑统一收敛至单源 `template/ai_src/lint_checks/_plugin_runtime.py`（外层 `scripts/kit/plugins.py` 直接复用，零重复实现），并严格校验 `contributions.docker.requirements_file == "requirements.txt"` 与 `apt_packages_file == "apt-packages.txt"`。
- **一键宿主同步**：`python ai_src/lint.py --sync-plugins`（或 `awkit plugin sync`）自动完成：
  - 为每个已安装插件生成极薄 AAIF 触发桩 `.agents/skills/<id>/SKILL.md`（清理过期桩时不触碰人工编写技能）；
  - 同步 `.docker/compose.yml` 三个插件受管区块（`# KIT:PLUGINS-INCLUDE` / `# KIT:BOX-BASE-IMAGE` / `# KIT:BOX-VOLUMES`）；
  - 补齐缺失 `workspace_seeds`、合并 `log_tags` 并就地维护 `.docker/.env`。
- **开工快照与工具表**：
  - `python ai_src/lint.py --brief` 输出开工快照（按 `.docker/compose.yml` 与 `.docker/.env` 自动识别 `host` / `local` / `remote-ssh` 模式）与 `[已安装插件 (N)]` 单行触发路由；
  - `python ai_src/lint.py --tools [--json]` 动态聚合底座（`lint.py`、`hook_bus.py`）与全部插件工具表。
- **模块化治理质检**：
  - `ai_src/lint.py` 自动扫描 `ai_src/lint_checks/` 与 `ai_plugins/*/checks/check_*.py`，按 `plugin_id` 严格隔离 `default_options` 作用域并支持 `enable`/`on_demand` 激活模式；
  - `check_governance.py` 机检 Part A 🔒 防篡改、插件契约与目录 SHA-256 摘要（识别 `--resolve` 已收口定制，消除告警疲劳）、`.docker/compose.yml` 归一哈希、软硬容量阈值、嵌套 `**/AGENTS.md`、`.agents/skills/`、`decisions.md`、`topics/` 与 `.gitignore` 密钥兜底。

### 3. 干净 3 文件根目录 + 可选 Docker 模式 + 统一单容器 `box`

- **默认开启 Docker，支持 `--no-docker` 本机模式与零隐式插件绑定**
  - `awkit init` 默认生成 `.docker/` 容器沙箱；追加 `--no-docker` 可派生纯本机独立虚拟环境项目（不生成 `.docker/`）。
  - 彻底解除插件与 Docker 的隐式绑定：所有业务插件在两种模式下均可独立使用，仅 `--no-docker` 与 `--devcontainer` 互斥快速失败。
  - 日后可随时通过 `awkit upgrade --docker` 补装容器编排；`hook_guard.py`、`lint.py --brief` 与 `awkit doctor` 均按 `.docker/compose.yml` 存在与否自动适配。
- **极简 3 文件根目录与自说明 `.docker/.env`**
  - 派生项目根目录仅保留 `AGENTS.md`、`README.md`、`.gitignore` 3 个文件；Compose 编排（`.docker/compose.yml`）、BuildKit 白名单（`.docker/Dockerfile.dockerignore`）与自说明本机私有配置（`.docker/.env`，已 `.gitignore`，自带「人类配置区 / 脚本自动维护区」）全部收拢至 `.docker/`。
  - 初始化与 `lint.py --sync-plugins` 自动生成或就地合并宿主机探测项（完整保留全部注释与自定义键，卸载插件绝不删文件，新克隆后可一键重建），通用底座 `template/` 与具体版本号、特定插件及特定 IDE 特性完全解耦。
- **统一单容器 `box` 与独立大版本基础镜像 `:1`**
  - 所有项目始终仅运行一个工作容器 `box`：默认基于轻量 `common-ai-base:1`（`build.context: ..`、`dockerfile: .docker/Dockerfile` + `.docker/Dockerfile.dockerignore` 白名单），自动汇总 `.docker/` 与全部 `ai_plugins/*/{requirements.txt,apt-packages.txt}`（支持 BuildKit apt/pip 缓存挂载与 `requirements.lock`）。
  - `.docker/compose.yml` 通过顶层 `name: ${COMPOSE_PROJECT_NAME:-{{PROJECT_NAME}}}` 且不对 `box` 硬编码 `image:`，原生隔离多项目容器与本地镜像名，默认启用 `init: true`、`no-new-privileges:true`、`pids_limit: 2048` 安全基线，并支持可选 `--devcontainer`。
  - 安装含专用系统底座的插件（如 `report-cn`）时，插件同步自动更新 `# KIT:PLUGINS-INCLUDE`、`# KIT:BOX-BASE-IMAGE`（切为 `common-ai-report:1`）与 `# KIT:BOX-VOLUMES`（只读挂载宿主机字体）；所有计算、绘图、排版与预览命令统一使用 `docker compose -f .docker/compose.yml exec box ...`。

### 4. Plan-Apply 单一真源升级引擎与统一 `awkit` CLI

- `ai_docs/.kit-manifest.json`（`schema_version: 2`）记录受管文件哈希、运行模式（`docker`）与已安装插件 `{version, source, digest}`。
- `scripts/kit/upgrader.py` 通过 `UpgradePlan` 一次规划，`--dry-run` / `--diff` / `--check` / `apply_upgrade` 共享消费，内置 `_RollbackGuard` 异常自动回滚、冲突退出码 `2` 与 `--resolve`/`--adopt`，升级内置插件同时完整保留本地第三方插件。
- 根目录 `pyproject.toml` 提供零运行时依赖 `awkit` CLI。

## 目录结构

```text
.
├── AGENTS.md                     # 管理项目协作规范（自举 Part A 🔒 + Part B ✏️，联动矩阵下沉至专题）
├── README.md                     # 体系总览、插件体系、CLI 与维护流程
├── LICENSE                       # MIT 开源许可证
├── PLUGIN_CONTRACT.md            # Plugin Contract v1 契约与第三方插件开发指南
├── pyproject.toml                # 零依赖 Hatchling 打包配置与模板版本号唯一真源（安装为 awkit 包，暴露 awkit CLI）
├── ai_docs/                      # 管理项目演进记忆（decisions.md / topics/ / lint_config.json / .kit-manifest.json / 日志）
├── ai_src/                       # 管理项目本机自举治理脚本副本（由 awkit upgrade --dest . 同步）
├── ai_plugins/                   # 管理项目本机自举已装插件（agent-hooks / changelog）
├── .agents/skills/               # 自动同步的插件技能薄存根
├── awkit/                        # 纯标准库模板核心引擎包（支持 git+https/ssh 直接安装与 python -m awkit）
│   ├── common.py                 # 清单 (schema v2)、目录摘要 sha256_dir、compose 归一哈希、源码/wheel 双模式路径与版本解析
│   ├── plugins.py                # 插件目录管理、启停与脚手架引擎（单源复用 template _plugin_runtime.py）
│   ├── migrations.py             # 声明式有序版本迁移框架（按需增量扩展）
│   ├── creator.py                # 从 template/ + plugins/ 派生新业务项目的核心实现
│   ├── upgrade_support.py        # 升级数据结构、存量反推、Unified Diff 渲染与异常自动回滚守卫
│   ├── upgrader.py               # Plan-Apply 单一真源升级、内置插件更新、本地插件保留引擎
│   └── cli.py                    # 统一短命令 CLI（awkit: init/upgrade/check/scan/doctor/plugin list|new|add|remove|validate|sync）
├── scripts/                      # 向后兼容薄垫片（scripts/kit/*、kit_common.py、create_project.py、upgrade_project.py 委托 awkit）
├── tests/
│   ├── _helpers.py               # 回归测试共享常量与辅助函数
│   ├── test_governance.py        # 外层治理、模板基线、lint.py、check_governance、插件同步与 Skills 测试
│   ├── test_plugins.py           # Plugin Contract v1、5 个内置插件、第三方 Drop-in 插件与钩子总线测试
│   ├── test_report_cn.py         # report-cn 统一 box 底座编排、文档质检与 OOXML/OMML/TeX 精修脚本测试
│   ├── test_project_lifecycle.py # 派生、Plan-Apply 升级/回滚、内置/本地插件升级保留、--adopt 与 awkit CLI 测试
│   ├── test_template.py          # 向后兼容聚合入口（一键加载以上 4 个领域模块）
│   └── test_docker_smoke.py      # 可选真实 Docker 冒烟（base :1 + 插件依赖汇总 + 多目录隔离 + report-cn 统一 box 底座）
├── plugins/                      # 内置自包含插件目录（派生/安装时原子复制至 ai_plugins/<id>/）
│   ├── sci-compute/              # plugin.json / SKILL.md / requirements.txt
│   ├── report-cn/                # plugin.json / SKILL.md / compose.plugin.yml / docker/ / checks/ / scripts/ / specs/
│   ├── changelog/                # plugin.json / SKILL.md / scripts/log_tool.py / seed/ / gitattributes
│   ├── agent-hooks/              # plugin.json / SKILL.md / scripts/hook_guard.py / seed/
│   └── remote-docker/            # plugin.json / SKILL.md / scripts/remote_docker.py / scripts/hook_remote_guard.py
└── template/                     # 通用轻量项目底座（干净 3 文件根目录，零插件槽位侵入）
    ├── AGENTS.md                 # 业务版通用协作规范（Part A 🔒 + Part B ✏️，派生时自动注入版本号，含 ai_plugins/ 懒读规则）
    ├── README.md                 # 业务项目快速上手指南
    ├── .gitignore                # 人类维护的统一忽略规则（忽略 .ai-tmp/、deliverables/* 与常见缓存，保护 reference/，跟踪 handover/ 与 reports/）
    ├── .docker/                  # compose.yml（顶层 name: + 插件受管区块）/ Dockerfile.dockerignore / Dockerfile / base/Dockerfile.base
    ├── ai_src/                   # TOOLS.md / lint.py / hook_bus.py / hook_utils.py / lint_checks/（含单源 _plugin_runtime.py）
    └── ai_docs/                  # lint_config.json / decisions.md（.kit-manifest.json 于派生时生成）
```

## 快速上手：`awkit` CLI 与插件管理

`agent-workspace-kit` 采用纯 Python 3.11+ 标准库实现（零运行时依赖），安装后的 wheel 会内置打包 `template/` 与 `plugins/` 并对外暴露 `awkit` 命令（不向 `site-packages` 暴露顶层 `scripts/`）。可按场景任选以下安装方式：

- **方式 A（推荐，直接从 Git 仓库安装）**：无需手动 clone 整仓，换新电脑一行即可全局装好 `awkit`（也可用 `pip install --user ...` 替代 `pipx`）：
  - 公开仓库：`pipx install git+https://github.com/lmhmx/agent-workspace-kit.git`
  - 私有仓库（SSH）：`pipx install git+ssh://git@github.com/lmhmx/agent-workspace-kit.git`
  - 后续升级：`pipx upgrade agent-workspace-kit`
- **方式 B（本地源码开发 / 免安装）**：
  - 本地可编辑安装：`pipx install -e .`（或 `pip install -e .`），修改 `template/` 与 `plugins/` 即时生效；
  - 零安装直跑：在仓库根目录执行 `python -m awkit ...`（向后兼容 `python -m scripts.kit.cli ...`）。

```powershell
# 1. 查看内置可用插件（支持 --json；若在派生项目内同时展示已安装列表）
awkit plugin list
# 或免安装直跑：python -m scripts.kit.cli plugin list

# 2. 派生新业务项目（默认开启 Docker 与纯净底座 --plugins none；可选 --no-docker 纯本机模式，支持多选、all、all,-report-cn 或本地插件目录路径）
awkit init --dest D:\Projects\my_tool --name my_tool --title "我的工程项目"
awkit init --dest D:\Projects\my_host_proj --name my_host_proj --no-docker --plugins sci-compute,agent-hooks
awkit init --dest D:\Projects\my_proj --name my_proj --plugins sci-compute,changelog,agent-hooks
awkit init --dest D:\Projects\my_report --name my_report --plugins all --devcontainer

# 3. 生命周期内随时创建、校验、增删或同步自包含插件（支持内置 ID 或本地第三方插件目录）
awkit plugin new my-custom-plugin --with-check --with-hook --with-docker
awkit plugin new my-custom-plugin --dest D:\Projects\my_tool --with-check --with-hook --install
awkit plugin validate ./my-custom-plugin
awkit plugin add report-cn --dest D:\Projects\my_tool
awkit plugin add remote-docker --dest D:\Projects\my_tool
awkit plugin add ./my-custom-plugin --dest D:\Projects\my_tool
awkit plugin sync --dest D:\Projects\my_tool
awkit plugin remove report-cn --dest D:\Projects\my_tool

# 4. 同步检查、差异预览、安全升级、补装 Docker 与接管存量项目（--dest 默认 .）
awkit check --dest D:\Projects\my_tool
awkit upgrade --dest D:\Projects\my_tool --diff
awkit upgrade --dest D:\Projects\my_tool --resolve
awkit upgrade --dest D:\Projects\my_host_proj --docker
awkit upgrade --dest D:\Projects\legacy_proj --adopt

# 5. 跨目录批量扫描派生项目与综合健康诊断
awkit scan D:\Projects --max-depth 4
awkit doctor --dest D:\Projects\my_tool
```

> 亦可直接放入第三方插件目录至 `<项目>/ai_plugins/<id>/` 后运行 `python ai_src/lint.py --sync-plugins` 完成即插即用；详细开发规范见 [PLUGIN_CONTRACT.md](PLUGIN_CONTRACT.md)。向后兼容脚本入口 `python scripts/create_project.py` 与 `python scripts/upgrade_project.py` 同样可用。

## 维护与回归测试

```powershell
# 1. 运行全套模板回归测试（纯标准库，不依赖 Docker；聚合运行 4 个拆分测试模块）
python tests/test_template.py -v
# 或使用 unittest 自动发现各领域模块（Docker 不可用时自动跳过冒烟测试）
python -m unittest discover -s tests -p "test_*.py" -v

# 可选：在已安装 Docker 的本机运行真实容器冒烟测试（默认验证 :1 base + 插件依赖汇总 + 多目录隔离 + report-cn 统一 box 编排）
python tests/test_docker_smoke.py -v
# 可选：额外启用 report-cn 重型底座镜像构建与 pandoc/xelatex/pymupdf 统一 box 冒烟验证
$env:AWKIT_DOCKER_REPORT_SMOKE="1"; python tests/test_docker_smoke.py -v

# 2. 检查管理项目与模板项目双基线、自举同步状态及插件列表
python ai_src/lint.py
python template/ai_src/lint.py
python -m scripts.kit.cli check --dest .
python -m scripts.kit.cli plugin list

# 若修改了 template/ 或 plugins/{agent-hooks,changelog}，一键同步管理项目自举副本
python -m scripts.kit.cli upgrade --dest . --allow-dirty

# 3. 记入管理项目演进日志（必须显式指定 --tool；在仓库根目录可直接执行）
python ai_plugins/changelog/scripts/log_tool.py add --tool <工具名> -l C -a refine -t rules,tools -m "更新通用规则并同步测试"

# 4. 校验管理项目日志一致性
python ai_plugins/changelog/scripts/log_tool.py validate
```

### 本地构建与安装验证（可选）

- 如需离线导出可移植 `.whl` 安装包并在其他机器安装，可运行 `python -m build`（需 `build`）生成内含 `awkit/_bundled/{template,plugins}` 的纯 Python wheel，再通过 `pipx install dist/agent_workspace_kit-*.whl` 安装。
