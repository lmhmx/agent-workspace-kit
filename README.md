# agent-workspace-kit（AI 项目管理规范与容器化模板）

面向多 AI 工具与多轮对话的项目治理规范、VS Code 风格自包含插件体系与可选 Docker 沙箱模板。通过纯 Python 3.11+ 标准库、零运行时依赖的统一 CLI `awkit`，一键派生干净规范的项目骨架，并在项目全生命周期内安全升级基线、插拔插件与体检诊断。

> **AI 操作规范入口**
> - 如果利用AI工具来维护本模板管理仓库，开始任务前，AI工具必须先完整阅读 [AGENTS.md](AGENTS.md)。
> - 插件开发契约见 [PLUGIN_CONTRACT.md](PLUGIN_CONTRACT.md)；历史架构决策见 [docs/dev/decisions.md](docs/dev/decisions.md)。

## 3 步快速开始

### 1. 安装 `awkit`

- **直接从 Git 仓库安装（推荐）**：
  ```bash
  # pip 公开仓库安装
  pip install git+https://github.com/lmhmx/agent-workspace-kit.git

  # 升级到最新版本
  pip install --upgrade git+https://github.com/lmhmx/agent-workspace-kit.git
  ```

### 2. 派生一个新项目

```bash
# 查看内置插件
awkit plugin list

# 示例安装：

# 默认 Docker 容器沙箱模式（默认不预装任何插件；追加 --git 可一键完成 git init 与 pre-commit 门禁安装）
awkit init --dest ./my_proj --name my_proj --title "我的工程项目" --plugins changelog --git

# 纯本机无容器模式（可通过 awkit plugin deps --install 安装插件依赖，并支持 --docker / --no-docker 对称切换）
awkit init --dest ./my_host_proj --name my_host_proj --no-docker --plugins sci-compute --git

# 科研计算 + 中文报告/Word/PPT/tex 全家桶（可选 --devcontainer；agent-hooks 按需另行添加）
awkit init --dest ./my_report --name my_report --plugins sci-compute,report-cn,changelog --devcontainer
```

派生后的业务项目根目录保持如下结构：

```text
my_proj/
├── README.md           # 项目概况、当前进展、未来规划与当前任务（人 & AI 共读）
├── AGENTS.md           # AI 协作规范（Part A 本项目操作规范置顶 + Part B 通用规则）
├── .gitignore          # 人类维护的 git 规则
├── .docker/            # Docker 模式编排（--no-docker 模式不生成；扁平结构）
├── .awkit/             # config.json、manifest.json 与 .gitignore 忽略的 tmp/（plugins/ 按需生成）
├── docs/dev/           # decisions.md、长期规范、可选 changelog.md 与按需 tasks/
└── src/ docs/
```

### 3. 在项目里启动 AI 协作

在任意 AI 编程工具中打开派生项目目录，发送开工提示词即可自动完成状态接续与插件按需路由：

> `请先阅读 README.md 与 AGENTS.md 并运行 awkit brief，确认状态后按 README.md 当前聚焦开展任务。`

---

## 核心设计特点

### 1. 混合模式自包含插件 + 零侵入核心文档

内置插件随 `awkit` 包分发，项目只需在 `.awkit/config.json` 的 `enabled_plugins` 声明启用；第三方自定义插件或单文件覆写按需存于 `.awkit/plugins/<id>/`，不污染业务目录或 `AGENTS.md`。每个插件由 `plugin.json` 声明触发条件与 6 类可选扩展点（`checks`、`tools`、`hooks`、`docker`、`workspace_seeds`、`log_tags`）。

**内置 6 个可按需安装的插件**：

- **`sci-compute`**：声明式科研 Python 依赖（Docker 模式自动汇总入 `.docker/requirements.txt`，本机模式可通过 `awkit plugin deps --install` 或 `-o requirements.txt` 一键安装/导出）、绘图规范与轻量结果溯源工具（`provenance.py`，支持 `stamp` / `inspect` 在 `results/*.json` 写入或核查 `_meta`）。
- **`report-cn`**：中文技术报告 / 论文 / Word / PPT / LaTeX 交付与去 AI 化自检插件，内置 `markdown`/`tex`/`docx`/`pptx` 四个按需触发检查器与 6 个排版精修脚本；Docker 模式下自动将统一容器 `box` 切至 `common-ai-report:1` 并挂载宿主机字体。支持 `awkit plugin export report-cn checks/terms/general.json` 进行单文件定制覆写。
- **`changelog`**：结构化分级变更日志套件（`log_tool.py` + `.awkit/events.jsonl` / `.awkit/log_schema.json` / `.awkit/.gitattributes` 与人类可读视图 `docs/dev/changelog.md`）。
- **`agent-hooks`**（进阶可选，默认不安装）：AI 核心运行时护栏插件（`hook_guard.py`），通过 `contributions.hooks` 挂载至底座通用事件总线 `awkit hook`（共享 `awkit/hook_utils.py` 并注入归一化 `_awkit` 负载）；仅在强需要 Claude Code / Cursor 客户端硬拦截时手动 `awkit plugin add agent-hooks` 并经 `awkit hook install claude|cursor` 按需接线：
  - `session-start`：自动注入开工快照；
  - `pre-edit`：阻断改写清单、Part B 🔒、`@HUMAN` 人类规则、`.docker/.env`、受管 🔒 文件与误删 `README.md`「当前进展」；
  - `pre-bash`：阻断高危命令（`git push -f`、`git reset --hard`、`git checkout/restore` 受保护文件、`rm -rf`、受保护写入重定向及经 `docker exec`/`ssh` 透传片段），并在 Docker 模式下阻断宿主机直跑业务 `src/` Python（`--no-docker` 自动放行）；
  - `stop`：输出非阻断交接提醒；卸载 `agent-hooks` 后底座 `awkit hook` 安全返回 `0`（永不锁死 Cursor `failClosed: true`）。
- **`remote-docker`**：远程 Linux 服务器 Docker 原位协作插件（`remote_docker.py` + `hook_remote_guard.py`），坚持服务器单源模式；首选直连远程工作区（`DOCKER_TARGET=local`，支持 VS Code Remote-SSH + Reopen in Container），无法直连时在 `.docker/.env` 设 `DOCKER_TARGET=remote-ssh` 原位操控并自动拦截 `docker context use` 与本地误跑 `docker compose`。
- **`vscode-devcontainer`**：VS Code Dev Containers 跨平台初始化与共享插件卷插件（`setup_devcontainer.py` + `check_devcontainer.py`），一键创建共享插件卷（非 root 宿主机默认按 `HOST_UID` 隔离为 `awkit_vscode_server_<uid>` 并复用本机已有底座镜像自动 `chown`）、安全合并 `.docker/compose.override.yml`（`docker compose config -q` 校验失败即回滚）并维护 `.devcontainer/devcontainer.json`，同时在新机器缺失覆写文件时经 `awkit lint` 自动告警。

### 2. 统一 `awkit` CLI + 单源插件运行时与懒加载路由

- **单源运行时**：插件契约校验、冲突检测、目录摘要与宿主同步逻辑统一收敛至 `awkit/plugin_runtime.py`，由 `awkit lint`、`awkit plugin` 与 `awkit upgrade` 共同复用，零重复实现；严格校验 `contributions.docker.requirements_file == "requirements.txt"` 与 `apt_packages_file == "apt-packages.txt"`。
- **一键宿主同步与按需阅读**：`awkit plugin sync` 自动同步 `.docker/` 依赖与 compose 受管区块、缺失 `workspace_seeds`、`log_tags` 及 `.docker/.env`，并按本机镜像探测结果输出构建与启动指引（可选 `--skills` 导出 `.agents/skills/<id>/SKILL.md`）。默认通过 `awkit brief` 展示 `[已启用插件 (N)]`（含插件提供的脚本工具名），命中时执行 `awkit plugin show <id>` 按需阅读。
- **10 项正交命令与纯文本协作闭环**：遵循“结构化记录归 Markdown 直写、确定性校验与聚合归 `awkit`”原则，`awkit brief` 自动汇总项目进展、工作区 `@HUMAN` 人类介入标记、项目验证项、活跃阶段任务（`docs/dev/tasks/*.md`）、插件路由、Git 与容器状态；`awkit run` 统一调度活跃插件脚本及按模块/按改动路径分别执行的业务验证（`awkit run --verify <name> | --changed | --all`）；`awkit lint` 保持纯只读质量与治理门禁；`awkit hook install/uninstall` 统一收拢 Git `pre-commit` 与按需客户端接线。

### 3. 人机协作分层与 `@HUMAN` 统一介入标记（零空文件膨胀）

派生项目通过 3 类核心文档 + 按需阶段任务实现跨会话、跨工具清晰留痕，并统一使用 **`@HUMAN`** 作为全项目人类明确介入标记：
- **`README.md`（项目门面、进展与极简速查表）**：「项目概况」与「未来规划与当前任务」由人类主导；「当前进展」由 AI 在阶段收工时覆盖更新（阻塞与待拍板项可直接加 `@HUMAN` 标注）；内置「信息写在哪里」极简对照表。
- **`AGENTS.md`（AI 协作规范与 `@HUMAN` 长期红线）**：`A1` 中以 `- @HUMAN` 开头的条目 AI 严禁删改且升级永久保留；`A3` 仅记 AI 踩坑 ≥ 2 次的高频防呆（≤ 8 条，根治即删）。业务代码与文档中的 `@HUMAN:` 批注严禁删除，AI 改完后标为 `@HUMAN[to be reviewed]`，由 `awkit brief` 分组置顶待人类验收清理。
- **`docs/dev/decisions.md` 与按需 `docs/dev/tasks/*.md`**：`decisions.md` 固化标准格式（`## D001 简短标题`，每条 ≤ 15 行，含状态 `生效` / `已被 DXXX 替代` / `已废弃` 与核心约定/否决方案）；复杂多步拆解与并行分支进展按需写入 `docs/dev/tasks/<slug>.md`（删前将长期约定沉淀至 `decisions.md`）。

### 4. 可选 Docker 模式 + 共享基础镜像离线预装 + 四层独立版本

- **双模对称切换**：`awkit init` 默认生成扁平 `.docker/` 容器沙箱；追加 `--no-docker` 可派生纯本机独立虚拟环境项目（仅 `--no-docker` 与 `--devcontainer` 互斥）；日后可随时通过 `awkit upgrade --docker` 与 `awkit upgrade --no-docker` 对称切换。
- **统一单容器 `box` 与宿主机共享基础镜像**：所有 Docker 项目仅运行一个工作容器 `box`，通过顶层 `name:` 隔离容器与镜像名，默认启用 `init: true`、`no-new-privileges:true`、`pids_limit: 2048` 安全基线与可选 `reference/` `:ro` 只读挂载。共享基础镜像（支持多级 `base_from` 链式继承）在宿主机通过 `awkit docker build` 统一拓扑构建，构建 `base` 时注入 `awkit.version` 标签并将当前宿主机 `awkit` 自动打包离线安装至 `/opt/awkit`（`awkit doctor` 与 `awkit docker list` 自动提示过期镜像）。
- **Plan-Apply 纯内存升级引擎**：`.awkit/manifest.json`（`schema_version: 3`）完整记录受管文件哈希、运行模式与活跃插件摘要（`plugins.<id>`）；`awkit/upgrader.py` 通过纯内存模板渲染与 `UpgradePlan` 一次规划（对损坏插件 fail-closed），`--dry-run` / `--diff` / `--check` / `apply_upgrade` 共享消费，内置异常自动回滚、冲突退出码 `2` 与 `--resolve`/`--adopt`。
- **四层独立版本（单一真源）**：模板整体版本号唯一定义于 [pyproject.toml](pyproject.toml)（`awkit --version` 查询）；各插件独立版本在 `plugins/<id>/plugin.json`；契约/清单使用独立 `schema_version`；Docker 基础镜像采用独立大版本标签 **`:1`**。

---

## 常用 `awkit` 命令速查（10 项核心命令）

```bash
# 1. 项目内日常高频协作三件套（省略 --dest 时自动从子目录向上定位 .awkit 项目根）
awkit brief                                                    # 开工快照（进展、@HUMAN 批注、验证项、阶段任务、插件路由、Git、容器）
awkit run --list                                               # 列出当前活跃插件提供的脚本工具（或 awkit run <plugin> <tool>）
awkit run --verify --changed                                   # 按 Git 改动路径分别运行命中的业务验证项（亦支持 <name1,name2> / --all / --list）
awkit lint                                                     # 收工/提交前纯只读治理与交付物质检

# 2. 插件生命周期、宿主机依赖与单文件覆写管理（支持内置 ID 或本地第三方插件目录）
awkit plugin list                                              # 查看内置与当前项目已启用插件
awkit plugin add report-cn --dest ./my_proj                    # 启用内置插件
awkit plugin show report-cn                                    # 查看插件完整 SKILL.md（--list 显示 [override] 状态）
awkit plugin export report-cn checks/terms/general.json        # 导出单文件至 .awkit/plugins/ 进行覆写
awkit plugin deps --dest ./my_host_proj --install              # 汇总/安装已启用插件的 Python 依赖（支持 -o requirements.txt）
awkit plugin new my-custom-plugin --with-check --with-hook --with-docker
awkit plugin validate ./my-custom-plugin
awkit plugin sync --dest ./my_proj
awkit plugin remove report-cn --dest ./my_proj
awkit run changelog log_tool -- validate                       # 调度插件内置或已覆写工具脚本

# 3. 钩子一键安装/卸载（Git pre-commit 与 Claude Code / Cursor 客户端接线）
awkit hook install git                                         # 安装 Git pre-commit 治理门禁钩子
awkit hook install claude                                      # 按需生成 .claude/settings.json（亦支持 cursor / all）
awkit hook uninstall git                                       # 卸载对应钩子配置

# 4. 宿主机共享基础镜像管理
awkit docker list
awkit docker show base
awkit docker build --dest ./my_proj                            # 按项目启用插件自动拓扑构建所需基础镜像

# 5. 同步差异检查、安全升级、Docker 双模切换与接管存量项目
awkit upgrade --dest ./my_proj --check --diff                  # 检查与上游模板基线的同步状态并预览差异
awkit upgrade --dest ./my_proj --resolve
awkit upgrade --dest ./my_host_proj --docker
awkit upgrade --dest ./my_proj --no-docker
awkit upgrade --dest ./legacy_proj --adopt

# 6. 跨目录批量扫描/批量安全升级派生项目与综合健康诊断
awkit scan ./projects --max-depth 4
awkit scan ./projects --upgrade --dry-run                      # 批量预演/升级所有无本地冲突的 out_of_sync 派生项目
awkit doctor --dest ./my_proj
```

> 亦可直接放入第三方插件目录至 `<项目>/.awkit/plugins/<id>/` 后运行 `awkit plugin sync` 完成即插即用；详细开发规范见 [PLUGIN_CONTRACT.md](PLUGIN_CONTRACT.md)。

---

## 仓库目录结构与开发维护（管理项目）

本仓库采用**“外层管理项目 + 内层模板项目 `template/` + 内置自包含插件 `plugins/`”**的分层架构，且以 `--no-docker` 模式自举套用于仓库自身：

```text
.
├── AGENTS.md                     # 管理项目协作规范（Part A @HUMAN 维护规则置顶 + 受管 Part B）
├── README.md                     # 体系总览、快速上手、插件体系与维护流程
├── LICENSE                       # MIT 开源许可证
├── PLUGIN_CONTRACT.md            # Plugin Contract v1 契约与第三方插件开发指南
├── pyproject.toml                # 零依赖 Hatchling 打包配置与模板版本号唯一真源（暴露 awkit CLI）
├── .awkit/                       # 管理项目自举工具配置（config.json / manifest.json / events.jsonl / log_schema.json / tmp/）
├── docs/                         # 管理项目文档（architecture.md 架构地图 + dev/ 工程台账与维护规范）
├── awkit/                        # 纯标准库模板核心引擎包（支持 pip install git+... 与 python -m awkit）
│   ├── common.py                 # 清单 (schema v3)、目录摘要 sha256_dir、compose 归一哈希、源码/wheel 双模式路径解析
│   ├── plugin_runtime.py         # Plugin Contract v1 校验、冲突检测、依赖同步与混合插件发现单源引擎
│   ├── plugins.py                # 插件启停、show/export 单文件覆写、run 工具调度与脚手架引擎
│   ├── docker_base/              # 默认共享底座镜像 Dockerfile.base 与 requirements.base.txt
│   ├── docker_images.py          # 共享基础镜像注册表、拓扑构建与本地 awkit wheel 离线打包
│   ├── lint.py                   # 开工快照（brief）与纯只读质检调度器
│   ├── verify.py                 # 按模块/按 Git 改动路径分别执行的业务验证调度器
│   ├── lint_checks/              # 内置治理质检模块（check_governance.py 等）
│   ├── hook_bus.py / hook_utils.py # 运行时钩子分发总线与跨平台辅助函数
│   ├── migrations.py             # 声明式有序版本迁移框架
│   ├── creator.py                # 从 template/ + plugins/ 派生新业务项目的核心实现
│   ├── upgrade_support.py        # 升级数据结构、存量反推、Unified Diff 渲染与异常自动回滚守卫
│   ├── upgrader.py               # Plan-Apply 单一真源升级、内置插件更新、本地插件保留引擎
│   ├── diagnostics.py            # 跨目录派生项目扫描（scan）与综合健康体检（doctor）领域引擎
│   └── cli.py                    # 统一短命令 CLI（awkit 10 项核心命令：init/upgrade/scan/doctor/brief/lint/plugin/docker/run/hook）
├── tests/
│   ├── _helpers.py               # 回归测试共享常量与辅助函数
│   ├── test_governance.py        # 外层治理、模板基线、lint、check_governance、插件同步与 Skills 测试
│   ├── test_plugins.py           # Plugin Contract v1、6 个内置插件、第三方 Drop-in 插件与钩子总线测试
│   ├── test_report_cn.py         # report-cn 统一 box 底座编排、文档质检与 OOXML/OMML/TeX 精修脚本测试
│   ├── test_project_lifecycle.py # 派生、Plan-Apply 升级/回滚、内置/本地插件升级保留、--adopt 与 awkit CLI 测试
│   ├── test_template.py          # 聚合回归入口（一键加载以上 4 个领域模块）
│   └── test_docker_smoke.py      # 可选真实 Docker 冒烟（base :1 + 插件依赖汇总 + 多目录隔离 + report-cn 统一 box 底座）
├── plugins/                      # 内置自包含插件源码（随 awkit 打包分发）
│   ├── sci-compute/              # plugin.json / SKILL.md / requirements.txt / scripts/provenance.py
│   ├── report-cn/                # plugin.json / SKILL.md / docker/ / checks/ / scripts/ / specs/
│   ├── changelog/                # plugin.json / SKILL.md / scripts/log_tool.py / seed/ / gitattributes
│   ├── agent-hooks/              # plugin.json / SKILL.md / scripts/hook_guard.py / seed/
│   ├── remote-docker/            # plugin.json / SKILL.md / scripts/remote_docker.py / scripts/hook_remote_guard.py
│   └── vscode-devcontainer/      # plugin.json / SKILL.md / scripts/setup_devcontainer.py / checks/check_devcontainer.py
└── template/                     # 通用轻量项目底座（干净 3 文件根目录，零插件槽位侵入）
    ├── AGENTS.md                 # 业务版通用协作规范（Part A ✏️ + Part B 🔒，派生时自动注入版本号）
    ├── README.md                 # 业务项目快速上手指南
    ├── .gitignore                # 人类维护的统一忽略规则
    ├── .docker/                  # compose.yml / Dockerfile.dockerignore / Dockerfile / requirements.txt / apt-packages.txt / README.md
    ├── .awkit/                   # config.json（manifest.json 与 tmp/ 于派生时生成）
    └── docs/dev/                 # decisions.md
```

### 回归测试、自举同步与离线构建

```bash
# 1. 运行全套纯标准库回归测试（不依赖 Docker，-j auto 多线程并发加速）
python tests/test_template.py -v -j auto
# 可选：在已安装 Docker 的本机运行真实容器冒烟测试
python tests/test_docker_smoke.py -v

# 2. 检查管理项目与模板项目双基线、自举同步状态及插件列表
python -m awkit lint
python -m awkit lint --dest template
python -m awkit upgrade --dest . --check
python -m awkit plugin list

# 若修改了 template/ 或内置插件，一键同步管理项目自举副本
python -m awkit upgrade --dest . --allow-dirty

# 3. 记入管理项目演进日志并校验一致性
python -m awkit run changelog log_tool -- add --tool <工具名> -l C -a refine -t rules,tools -m "更新通用规则并同步测试"
python -m awkit run changelog log_tool -- validate
```

- **离线 wheel 构建与安装（可选）**：运行 `python -m build`（需先 `pip install build`）生成内含 `awkit/_bundled/{template,plugins}` 的纯 Python `.whl`，再在其他机器通过 `pip install dist/agent_workspace_kit-*.whl` 安装。

---

## 当前进展

- **当前阶段**：`v0.2.0` 插件步骤模块化、CLI 参数统一与 `SKILL.md` 速查表升级（`D050`）
- **最近完成与验证结论**：完成多插件模块化与接口统一——`docx_polish` 10 项精修支持 `--only`/`--skip`/`--list-steps`/`--json`（`tex_to_docx` 透传），`render_preview` 支持 `--pages`，全插件统一 `-o/--out` 与 `--json` 公约（写入 `PLUGIN_CONTRACT.md`），并升级 `report-cn`/`sci-compute`/`changelog` 的 `SKILL.md` 紧凑参数速查表；回归测试与双基线体检通过。
- **当前有效交付件**：`template/` 底座、`plugins/` 6 个内置插件、`awkit/` 核心引擎包与更新后的规范/决策文档。
- **阻塞 / 待决**：无阻塞（改动待按需提交）。

## 未来规划与当前任务

### 当前聚焦
- [x] 完成 `v0.2.0` 核心架构重构、全面评估加固、CLI 精简与使用体验打磨（`D036`–`D046`）
- [x] 提交代码并打标签发布 `v0.2.0`

### 后续规划
- [ ] 按需补充真实容器端到端冒烟验证（`AWKIT_DOCKER_REPORT_SMOKE=1`）
