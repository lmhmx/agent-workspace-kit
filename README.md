# agent-workspace-kit（AI 项目管理规范与容器化模板）

面向多 AI 协作工具（Claude Code、Cursor、Codex、Antigravity 等）的项目治理规范、VS Code 风格自包含插件体系与可选 Docker 沙箱模板。通过纯 Python 3.11+ 标准库、零运行时依赖的统一 CLI `awkit`，一键派生干净规范的项目骨架，并在项目全生命周期内安全升级基线、插拔插件与体检诊断。

> **AI 操作规范入口**
> - 维护本模板仓库的任何 AI 工具开始任务前，必须先完整阅读 [AGENTS.md](AGENTS.md)（含权限边界与架构联动矩阵）。
> - 插件开发契约见 [PLUGIN_CONTRACT.md](PLUGIN_CONTRACT.md)；历史架构决策见 [ai_docs/decisions.md](ai_docs/decisions.md)。

## 3 步快速开始

### 1. 安装 `awkit`（仅需 Python 3.11+，零第三方运行时依赖）

- **直接从 Git 仓库安装（推荐）**：
  ```bash
  # 公开仓库（推荐在虚拟环境中使用，或追加 --user 安装到当前用户目录）
  pip install git+https://github.com/lmhmx/agent-workspace-kit.git

  # 私有仓库（SSH）
  pip install git+ssh://git@github.com/lmhmx/agent-workspace-kit.git

  # 后续升级到最新版本
  pip install --upgrade git+https://github.com/lmhmx/agent-workspace-kit.git
  ```
- **本地源码开发 / 免安装直跑**：
  - 克隆仓库后可编辑安装：`pip install -e .`（修改 `template/` 与 `plugins/` 即时生效）；
  - 或在仓库根目录免安装直跑：`python -m awkit ...`（向后兼容 `python -m scripts.kit.cli ...`）。

### 2. 派生一个新项目

```bash
# 查看所有内置插件（支持 --json）
awkit plugin list

# 默认 Docker 容器沙箱模式（纯净底座，按需通过 --plugins 挂载插件）
awkit init --dest ./my_proj --name my_proj --title "我的工程项目" --plugins changelog,agent-hooks

# 纯本机无容器模式（--no-docker，使用项目独立 .venv / conda，日后可随时 awkit upgrade --docker 补装）
awkit init --dest ./my_host_proj --name my_host_proj --no-docker --plugins sci-compute,agent-hooks

# 科研计算 + 中文报告/Word/PPT 全家桶（可选 --devcontainer）
awkit init --dest ./my_report --name my_report --plugins all --devcontainer
```

派生后的业务项目根目录始终保持极简 **3 个文件**，所有受管脚本、插件与容器配置分槽收纳：

```text
my_proj/
├── AGENTS.md           # 唯一协作规范（Part A 🔒 通用红线 + Part B ✏️ 项目交接与 [U] 人类规则）
├── README.md           # 项目上手与人类定制速查
├── .gitignore          # 人类维护的统一忽略规则（保护 reference/，忽略 .ai-tmp/ 与 deliverables/*）
├── .docker/            # Docker 模式编排与本机私有 .env（--no-docker 模式不生成）
├── .agents/skills/     # 自动同步的极薄插件触发桩（懒加载）
├── ai_src/             # 底座治理引擎（lint.py / hook_bus.py / check_governance.py）
├── ai_docs/            # 决策记录 decisions.md、专题 topics/、质检配置与受管清单
├── ai_plugins/         # 按需安装的自包含只读插件目录
└── src/ docs/ reference/ deliverables/
```

### 3. 在项目里启动 AI 协作

在任意 AI 编程工具中打开派生项目目录，发送开工提示词即可自动完成状态接续与插件按需路由：

> `请先阅读 AGENTS.md 并运行 python ai_src/lint.py --brief，确认状态后按 B1 下一步开展 <任务描述>。`

---

## 核心设计特点

### 1. VS Code 风格自包含插件 + 零侵入核心文档

每个插件完整收敛在派生项目的 `ai_plugins/<id>/` 目录中，由 `plugin.json`（`schema_version: 1`，详见 [PLUGIN_CONTRACT.md](PLUGIN_CONTRACT.md)）声明触发条件与 6 类可选扩展点（`checks`、`tools`、`hooks`、`docker`、`workspace_seeds`、`log_tags`）。

- 彻底移除 `AGENTS.md` 与 `TOOLS.md` 中的槽位注入，且永不自动改写项目根目录 `.gitignore`，实现零侵入热插拔与第三方 Drop-in 扩展。
- 多代理协作收敛至 `AGENTS.md` A4“父 AI 与子 Agent 汇聚规范（对外单一出口）”，避免并发改写治理文档。

**内置 6 个自包含插件（均按需安装）**：

- **`sci-compute`**：声明式科研 Python 依赖（`requirements.txt` 自动汇总入 `box`，本机模式可直接 `pip install -r`）与同源 300 DPI 绘图规范。
- **`report-cn`**：中文技术报告 / 论文 / Word / PPT 交付与去 AI 化自检插件，内置 `markdown`/`tex`/`docx`/`pptx` 四个按需触发检查器（`on_demand`，裸跑 `lint.py` 零 `[SKIP]` 噪音）与 6 个排版精修脚本；Docker 模式下自动将统一容器 `box` 切至 `common-ai-report:1` 并挂载宿主机字体。
- **`changelog`**：结构化分级变更日志套件（`ai_plugins/changelog/scripts/log_tool.py` + `events.jsonl` / `changelog.md` / `log_schema.json` / `.gitattributes` 种子）。
- **`agent-hooks`**：AI 核心运行时护栏插件（`ai_plugins/agent-hooks/scripts/hook_guard.py`），通过 `contributions.hooks` 挂载至底座通用事件总线 `ai_src/hook_bus.py`（共享 `ai_src/hook_utils.py` 并注入归一化 `_awkit` 负载）；默认不往项目根目录自动创建 `.claude/` 或 `.cursor/`，仅在需要时通过 `install-client claude|cursor|all` 按需生成对应客户端接线配置：
  - `session-start`：自动注入开工快照；
  - `pre-edit`：阻断改写清单、Part A、`[U]` 人类规则、`.docker/.env` 与受管 🔒 文件；
  - `pre-bash`：阻断高危命令（`git push -f`、`git reset --hard`、`rm -rf`、受保护写入重定向及经 `docker exec`/`ssh` 透传片段），并在 Docker 模式下阻断宿主机直跑业务 `src/` Python（`--no-docker` 自动放行，其余护栏照常生效）；
  - `stop`：输出非阻断交接提醒；卸载 `agent-hooks` 后底座 `hook_bus.py` 安全返回 `0`（永不锁死 Cursor `failClosed: true`）。
- **`remote-docker`**：远程 Linux 服务器 Docker 原位协作插件（`scripts/remote_docker.py` + `scripts/hook_remote_guard.py`），坚持服务器单源模式（零整仓复制同步）；首选直连远程工作区（`DOCKER_TARGET=local`，支持 VS Code Remote-SSH + Reopen in Container），无法直连时在 `.docker/.env` 设 `DOCKER_TARGET=remote-ssh` 原位操控并自动拦截 `docker context use` 与本地误跑 `docker compose`。
- **`vscode-devcontainer`**：VS Code Dev Containers 跨平台初始化与共享插件卷插件（`scripts/setup_devcontainer.py` + `checks/check_devcontainer.py`），一键创建共享插件卷（非 root 宿主机默认按 `HOST_UID` 隔离为 `awkit_vscode_server_<uid>` 并复用本机已有底座镜像自动 `chown`）、安全合并 `.docker/compose.override.yml`（`docker compose config -q` 校验失败即回滚）并维护 `.devcontainer/devcontainer.json`，同时在新机器缺失覆写文件时经 `lint.py` 自动告警。

### 2. 懒加载技能路由 + 单源插件运行时与动态聚合

- **单源运行时**：插件契约校验、冲突检测、目录摘要与宿主同步逻辑统一收敛至单源 `template/ai_src/lint_checks/_plugin_runtime.py`（外层 `awkit/plugins.py` 直接复用，零重复实现），并严格校验 `contributions.docker.requirements_file == "requirements.txt"` 与 `apt_packages_file == "apt-packages.txt"`。
- **一键宿主同步与新机启动指引**：`python ai_src/lint.py --sync-plugins`（或 `awkit plugin sync`）自动同步 `.agents/skills/<id>/SKILL.md` 极薄触发桩、`.docker/compose.yml` 三个插件受管区块（`# KIT:PLUGINS-INCLUDE` / `# KIT:BOX-BASE-IMAGE` / `# KIT:BOX-VOLUMES`）、缺失 `workspace_seeds`、`log_tags` 及 `.docker/.env`，并在 Docker 模式下自动探测本机是否缺少共享基础镜像、直接输出定制好的一行 `&&` 构建与启动命令。
- **开工快照与动态工具表**：`python ai_src/lint.py --brief` 自动识别 `host` / `local` / `remote-ssh` 模式并输出 `[已安装插件 (N)]` 单行触发路由；`python ai_src/lint.py --tools [--json]` 动态聚合底座与全部插件工具入口。
- **模块化治理质检**：`ai_src/lint.py` 自动发现 `ai_src/lint_checks/` 与 `ai_plugins/*/checks/check_*.py`，按 `plugin_id` 隔离 `default_options`；`check_governance.py` 机检 Part A 🔒 防篡改、插件契约与目录摘要、容量阈值、嵌套 `**/AGENTS.md`、断链与 `.gitignore` 密钥兜底。

### 3. 可选 Docker 模式 + 统一单容器 `box` + 四层独立版本

- **双模无缝切换**：`awkit init` 默认生成 `.docker/` 容器沙箱；追加 `--no-docker` 可派生纯本机独立虚拟环境项目（所有业务插件在双模式下均可用，仅 `--no-docker` 与 `--devcontainer` 互斥）；日后可随时通过 `awkit upgrade --docker` 补装容器编排。
- **统一单容器 `box` 与镜像源配置**：所有 Docker 项目始终仅运行一个工作容器 `box`，通过顶层 `name:` 原生隔离多项目容器与镜像名，默认启用 `init: true`、`no-new-privileges:true`、`pids_limit: 2048` 安全基线与 `reference/` `:ro` 只读挂载。基础 Dockerfile 默认启用清华 TUNA APT/PyPI 镜像源以加速国内构建；**海外网络或需直连官方源时，在 `.docker/.env` 中取消注释并将 `APT_MIRROR=` 与 `PIP_INDEX_URL=` 置空即可回退官方源**。
- **Plan-Apply 单一真源升级引擎**：`ai_docs/.kit-manifest.json`（`schema_version: 2`）记录受管文件哈希、运行模式与插件摘要；`awkit/upgrader.py` 通过 `UpgradePlan` 一次规划，`--dry-run` / `--diff` / `--check` / `apply_upgrade` 共享消费，内置异常自动回滚、冲突退出码 `2` 与 `--resolve`/`--adopt`。
- **四层独立版本（单一真源）**：模板整体版本号唯一定义于 [pyproject.toml](pyproject.toml)（`awkit --version` 查询）；各插件独立版本在 `plugins/<id>/plugin.json`；契约/清单使用独立 `schema_version`；Docker 基础镜像采用独立大版本标签 **`:1`**。

---

## 常用 `awkit` 命令速查

```bash
# 1. 插件生命周期管理（支持内置 ID 或本地第三方插件目录）
awkit plugin list                                              # 查看内置与当前项目已安装插件
awkit plugin new my-custom-plugin --with-check --with-hook --with-docker
awkit plugin new my-custom-plugin --dest ./my_proj --with-check --install
awkit plugin validate ./my-custom-plugin
awkit plugin add report-cn --dest ./my_proj
awkit plugin add remote-docker --dest ./my_proj
awkit plugin add ./my-custom-plugin --dest ./my_proj
awkit plugin sync --dest ./my_proj
awkit plugin remove report-cn --dest ./my_proj

# 2. 同步检查、差异预览、安全升级、补装 Docker 与接管存量项目（--dest 默认 .）
awkit check --dest ./my_proj
awkit upgrade --dest ./my_proj --diff
awkit upgrade --dest ./my_proj --resolve
awkit upgrade --dest ./my_host_proj --docker
awkit upgrade --dest ./legacy_proj --adopt

# 3. 跨目录批量扫描派生项目与综合健康诊断
awkit scan ./projects --max-depth 4
awkit doctor --dest ./my_proj
```

> 亦可直接放入第三方插件目录至 `<项目>/ai_plugins/<id>/` 后运行 `python ai_src/lint.py --sync-plugins` 完成即插即用；详细开发规范见 [PLUGIN_CONTRACT.md](PLUGIN_CONTRACT.md)。

---

## 仓库目录结构与开发维护（管理项目）

本仓库采用**“外层维护项目 + 内层通用底座 `template/` + 内置自包含插件 `plugins/`”**的分层架构，且以 `--no-docker` 模式自举套用于仓库自身：

```text
.
├── AGENTS.md                     # 管理项目协作规范（自举 Part A 🔒 + Part B ✏️，联动矩阵下沉至专题）
├── README.md                     # 体系总览、快速上手、插件体系与维护流程
├── LICENSE                       # MIT 开源许可证
├── PLUGIN_CONTRACT.md            # Plugin Contract v1 契约与第三方插件开发指南
├── pyproject.toml                # 零依赖 Hatchling 打包配置与模板版本号唯一真源（暴露 awkit CLI）
├── ai_docs/                      # 管理项目演进记忆（decisions.md / topics/ / lint_config.json / .kit-manifest.json / 日志）
├── ai_src/                       # 管理项目本机自举治理脚本副本（由 python -m awkit upgrade --dest . 同步）
├── ai_plugins/                   # 管理项目本机自举已装插件（agent-hooks / changelog）
├── .agents/skills/               # 自动同步的插件技能薄存根
├── awkit/                        # 纯标准库模板核心引擎包（支持 pip install git+... 与 python -m awkit）
│   ├── common.py                 # 清单 (schema v2)、目录摘要 sha256_dir、compose 归一哈希、源码/wheel 双模式路径解析
│   ├── plugins.py                # 插件目录管理、启停与脚手架引擎（单源复用 template _plugin_runtime.py）
│   ├── migrations.py             # 声明式有序版本迁移框架（按需增量扩展）
│   ├── creator.py                # 从 template/ + plugins/ 派生新业务项目的核心实现
│   ├── upgrade_support.py        # 升级数据结构、存量反推、Unified Diff 渲染与异常自动回滚守卫
│   ├── upgrader.py               # Plan-Apply 单一真源升级、内置插件更新、本地插件保留引擎
│   └── cli.py                    # 统一短命令 CLI（awkit: init/upgrade/check/scan/doctor/plugin ...）
├── scripts/                      # 向后兼容薄垫片（scripts/kit/*、kit_common.py、create_project.py、upgrade_project.py 委托 awkit）
├── tests/
│   ├── _helpers.py               # 回归测试共享常量与辅助函数
│   ├── test_governance.py        # 外层治理、模板基线、lint.py、check_governance、插件同步与 Skills 测试
│   ├── test_plugins.py           # Plugin Contract v1、6 个内置插件、第三方 Drop-in 插件与钩子总线测试
│   ├── test_report_cn.py         # report-cn 统一 box 底座编排、文档质检与 OOXML/OMML/TeX 精修脚本测试
│   ├── test_project_lifecycle.py # 派生、Plan-Apply 升级/回滚、内置/本地插件升级保留、--adopt 与 awkit CLI 测试
│   ├── test_template.py          # 聚合回归入口（一键加载以上 4 个领域模块）
│   └── test_docker_smoke.py      # 可选真实 Docker 冒烟（base :1 + 插件依赖汇总 + 多目录隔离 + report-cn 统一 box 底座）
├── plugins/                      # 内置自包含插件源码（派生/安装时原子复制至 ai_plugins/<id>/）
│   ├── sci-compute/              # plugin.json / SKILL.md / requirements.txt
│   ├── report-cn/                # plugin.json / SKILL.md / compose.plugin.yml / docker/ / checks/ / scripts/ / specs/
│   ├── changelog/                # plugin.json / SKILL.md / scripts/log_tool.py / seed/ / gitattributes
│   ├── agent-hooks/              # plugin.json / SKILL.md / scripts/hook_guard.py / seed/
│   ├── remote-docker/            # plugin.json / SKILL.md / scripts/remote_docker.py / scripts/hook_remote_guard.py
│   └── vscode-devcontainer/      # plugin.json / SKILL.md / scripts/setup_devcontainer.py / checks/check_devcontainer.py
└── template/                     # 通用轻量项目底座（干净 3 文件根目录，零插件槽位侵入）
    ├── AGENTS.md                 # 业务版通用协作规范（Part A 🔒 + Part B ✏️，派生时自动注入版本号）
    ├── README.md                 # 业务项目快速上手指南
    ├── .gitignore                # 人类维护的统一忽略规则
    ├── .docker/                  # compose.yml / Dockerfile.dockerignore / Dockerfile / base/Dockerfile.base
    ├── ai_src/                   # TOOLS.md / lint.py / hook_bus.py / hook_utils.py / lint_checks/（含单源 _plugin_runtime.py）
    └── ai_docs/                  # lint_config.json / decisions.md（.kit-manifest.json 于派生时生成）
```

### 回归测试、自举同步与离线构建

```bash
# 1. 运行全套纯标准库回归测试（不依赖 Docker）
python tests/test_template.py -v
# 可选：在已安装 Docker 的本机运行真实容器冒烟测试
python tests/test_docker_smoke.py -v
# 可选（PowerShell）：额外启用 report-cn 重型底座镜像构建与排版冒烟验证
# $env:AWKIT_DOCKER_REPORT_SMOKE="1"; python tests/test_docker_smoke.py -v

# 2. 检查管理项目与模板项目双基线、自举同步状态及插件列表
python ai_src/lint.py
python template/ai_src/lint.py
python -m awkit check --dest .
python -m awkit plugin list

# 若修改了 template/ 或 plugins/{agent-hooks,changelog}，一键同步管理项目自举副本
python -m awkit upgrade --dest . --allow-dirty

# 3. 记入管理项目演进日志并校验一致性
python ai_plugins/changelog/scripts/log_tool.py add --tool <工具名> -l C -a refine -t rules,tools -m "更新通用规则并同步测试"
python ai_plugins/changelog/scripts/log_tool.py validate
```

- **离线 wheel 构建与安装（可选）**：运行 `python -m build`（需先 `pip install build`）生成内含 `awkit/_bundled/{template,plugins}` 的纯 Python `.whl`，再在其他机器通过 `pip install dist/agent_workspace_kit-*.whl` 安装。
