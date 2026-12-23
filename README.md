# agent-workspace-kit（自解释项目模板与轻量 AI 辅助工具箱）

面向单人开发者与 AI 协同的极简项目模板（不依赖任何外部工具即可独立运行）与纯 Python 3.11+ 零依赖辅助工具箱 `awkit`（`init` / `brief` / `lint` / `plugin` / `docker` / `run`）。

> **核心定位**：
> - **模板独立自洽**：派生出的项目只是一套清晰的 Markdown 约定与可选 `.docker/` 编排，不用 `awkit` 也能由人或 AI 顺畅开发。
> - **`awkit` 是可选小工具箱**：提供项目生成、开工快照、按需专业插件（中文报告、科研计算、远程 Docker、Dev Containers）、共享基础镜像管理与分模块验证。
> - 插件契约见 [PLUGIN_CONTRACT.md](PLUGIN_CONTRACT.md)；架构地图见 [docs/architecture.md](docs/architecture.md)；决策台账见 [docs/dev/decisions.md](docs/dev/decisions.md)。

## 3 步快速开始

### 1. 安装 `awkit`

```bash
pip install git+https://github.com/lmhmx/agent-workspace-kit.git
# 本地开发可编辑安装：pip install -e .
```

### 2. 派生一个新项目

```bash
# 查看内置插件
awkit plugin list

# 默认纯本机模式（不生成 .docker/）
awkit init --dest ./my_proj --name my_proj --plugins sci-compute

# 按需启用 Docker 容器沙箱模式（生成 .docker/）
awkit init --dest ./my_docker_proj --name my_docker_proj --docker --plugins report-cn

# 科研计算 + 中文报告/Word/PPT/LaTeX 全家桶（--devcontainer 自动启用 --docker）
awkit init --dest ./my_report --name my_report --plugins all --devcontainer

# 已有纯本机项目后续按需补装 .docker/ 容器编排
awkit docker init --dest ./my_proj
```

派生后的业务项目结构：

```text
my_proj/
├── README.md           # 项目概况、当前进展、未来规划与当前任务（人 & AI 共读）
├── AGENTS.md           # AI 协作规范（Part A 本项目规范 + Part B 通用约定）
├── .gitignore          # 人类维护的 git 规则（含 .gitattributes 跨平台换行约定）
├── .docker/            # 可选容器编排（默认不生成；通过 --docker 或 awkit docker init 按需生成）
├── .awkit/             # 可选工具配置（config.json、gitignored tmp/；启用插件时自动生成 PLUGINS.md；plugins/ 按需生成）
├── docs/dev/           # decisions.md、长期开发规范与按需阶段任务 tasks/
└── src/ docs/
```

### 3. 在项目里启动协作

- **不装 `awkit`**：直接让 AI 先读 `README.md` 与 `AGENTS.md`（配合 `git status`）即可开始工作。
- **已装 `awkit`**：可运行 `awkit brief` 一键聚合进展、`@HUMAN` 批注、Git、容器状态与可用插件工具。

---

## 核心设计特点

### 1. 4 个高价值内置插件 + 单文件定制覆写

内置插件随 `awkit` 分发，项目只需在 `.awkit/config.json` 的 `enabled_plugins` 声明启用；第三方自定义插件或单文件覆写按需存于 `.awkit/plugins/<id>/`。

- **`report-cn`**：中文技术报告 / 论文 / Word / PPT / LaTeX 交付与去 AI 化自检插件，内置 `markdown`/`tex`/`docx`/`pptx` 四个按需检查器与 6 个排版精修脚本（支持步骤模块化与 `plugins.report-cn` 默认参数透传）；Docker 模式下自动切换 `common-ai-report:1`（含 `libreoffice-math` 公式渲染）并挂载宿主机字体。
- **`sci-compute`**：科研计算 Python 依赖与绘图规范（支持 `awkit plugin requirements --install` 装配至本机虚拟环境，或自动汇总至 `.docker/requirements.txt`）。
- **`remote-docker`**：远程 Linux 服务器 Docker 原位协作工具（`remote_docker.py`，支持 `status`/`compose`/`exec`/`run-bg`/`ps`/`kill`/`logs` 与单文件 `fetch`）。
- **`vscode-devcontainer`**：VS Code Dev Containers 跨项目共享插件卷（`setup_devcontainer.py`）与 `.docker/compose.override.yml` 安全合并。

### 2. 轻量 6 命令 `awkit` 工具箱

| 命令 | 职责 |
|---|---|
| `awkit init` | 一次性生成或原位补齐项目骨架（默认纯本机模式；支持 `--in-place`、`--plugins`、`--docker`、`--devcontainer`、`--archive-existing`、`--git`） |
| `awkit brief` | 纯只读开工快照（`README.md`、`@HUMAN` 两态批注、`verify`、`plugins`、Git、容器） |
| `awkit lint` | 纯只读体检（极简 `.gitignore` 密钥、断链、`reference`/`releases` 只读冻结与 `.docker/` 同步漂移检查 + 已启用插件的按需业务检查） |
| `awkit plugin` | 插件管理（日常：`list` / `show` / `add` / `remove`；环境与同步：`sync` / `requirements`） |
| `awkit docker` | 项目容器编排与宿主机共享基础镜像管理（`init` / `build` / `list` / `show`，构建 `base` 时自动离线打包本地 `awkit` 进 `/opt/awkit`） |
| `awkit run` | 调度插件工具脚本（`awkit run <plugin> <tool>` / `--list`）与分模块业务验证（`awkit run --verify <name> \| --changed`） |

---

## 后续演进候选

- [ ] 只读模板对比（`awkit diff`）：基于标准库 `difflib` 对比现有项目核心文件与最新内置模板差异，无清单无版本锁，供人或 AI 按需吸收模板改进（暂缓，按需评估）。
- [ ] 分模块验证支持提交范围基线（`awkit run --verify --changed [ref]`）：支持按指定 Git 基线（如 `HEAD~1` / `main`）匹配受影响验证项（暂缓，按需评估）。

---

## 仓库目录结构与验收

```text
.
├── AGENTS.md                     # 管理项目协作规范
├── README.md                     # 体系总览、快速上手与目录结构
├── LICENSE                       # MIT 开源许可证
├── PLUGIN_CONTRACT.md            # Plugin Contract v1 插件开发契约
├── pyproject.toml                # Hatchling 打包配置与版本号唯一真源
├── .awkit/config.json            # 管理项目自身质检配置
├── docs/
│   ├── architecture.md           # awkit 核心引擎架构地图
│   └── dev/                      # decisions.md（ADR 台账）与联动矩阵
├── awkit/                        # 纯标准库核心引擎（init / brief / lint / plugin / docker / run）
├── plugins/                      # 4 个内置插件（report-cn / sci-compute / remote-docker / vscode-devcontainer）
├── template/                     # 独立自洽的项目底座模板
└── tests/                        # 纯标准库回归测试（test_template.py 聚合入口）
```

```bash
python tests/test_template.py -v -j auto
python -m awkit lint
python -m awkit lint --dest template
python -m awkit brief
```
