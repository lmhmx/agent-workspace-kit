# agent-workspace-kit（AI 项目管理规范与容器化模板）

本仓库采用**“外层维护项目 + 内层通用底座 `template/` + 可选能力包 `packs/`”**的分层架构，向各类 AI 协作项目一键派生干净的项目骨架，并支持按需装配中文技术报告/LaTeX/Word/PPT 能力包。

> **AI 操作规范入口**：维护本模板仓库的任何 AI 工具开始任务前，必须先完整阅读 [AGENTS.md](AGENTS.md)（含权限边界与架构联动矩阵）；历史架构决策见 [ai_docs/decisions.md](ai_docs/decisions.md)。

## 核心设计特点

- **通用底座 + 能力包 v2 零开销组合**：`template/` 仅保留领域无关的治理规范（可见 `ai_src/` 与 `ai_docs/`）、原生 `compose.yml` 轻量容器底座与插件化质检调度器；4 个可选能力包（`sci-compute`、`report-cn`、`parallel`、`changelog`，均为 `default: false`）通过 `compose_services`/`compose_volumes` 片段与 `managed_files`/`seed_files` 清单按需注入，支持多包冲突检测；`report-cn` 按 AAIF 标准将详细写作/转换/预览工作流封装为 `.agents/skills/report-cn/SKILL.md` 并精简 `AGENTS.md` Part B。
- **插件化质检与硬门禁**：`ai_src/lint.py` 支持各 `check_*.py` 自注册 CLI 参数、`lint_config.json` 默认 `targets` 与 `--json` 输出；缺失启用模块或零实际执行直接阻断，杜绝假绿灯；`check_governance.py` 机检 Part A 🔒 哈希防篡改、分级容量软硬阈值、子目录 `**/AGENTS.md` 按需校验（≤ 80 行且禁重复 Part A/B1）、`.agents/skills/*/SKILL.md` 按需校验（YAML frontmatter `name`/`description`、断链与 `skill_max_lines: 150` 软告警）、B4/B5 上限、`decisions.md` 结构、`topics/` 前缀/孤儿与完结归档提醒、桥接文件、`.gitignore` 密钥规则及待合并冲突。
- **原生 Docker Compose + 双层共用镜像 + BuildKit 缓存**：根目录 `compose.yml` 直接编排 `docker compose --profile base build base-image`、`docker compose up -d`、`docker compose exec box ...` 与 `docker compose exec -T box pip freeze`（彻底移除 `docker_ctl.py` 与 `stack.json`），默认启用进程与权限安全基线（`init: true`、`no-new-privileges:true`、`pids_limit: 2048`）；`Dockerfile.base`、`Dockerfile` 与 `Dockerfile.report` 统一启用 BuildKit `--mount=type=cache`（apt + pip，无 `# syntax=` 头与 `--no-cache-dir` / `PIP_NO_CACHE_DIR=1`）；支持可选 `--devcontainer` 生成 `.devcontainer/devcontainer.json` 复用根 `compose.yml` 与 `box` 服务；共用层封顶两级（`common-ai-base:0.5` 与 `common-ai-report:0.5`），通过 `/etc/kit-entrypoint.d/*.sh` 组合启动脚本，`HOST_UID`/`HOST_GID`/`HOST_FONTS_DIR` 写入根目录 `.env`。
- **按需装配 `parallel` + `changelog` + `lint --brief`**：`lint.py --brief` 一键输出开工快照（含 B1、近期 Git 提交、专题任务完结提醒与容器状态）；启用 `parallel` 注入 `task_ctl.py`（精确路径匹配、跨 worktree 文件边界碰撞检测、`new` 自动同步 `.env` 与可选 `.worktreeinclude`、`--verify` 登记验收命令并在 `list`/`close` 展示但不自动执行、多活跃轨道检测 `ports:` 宿主机端口冲突告警、`close` 高亮提取 `## 待升格决策`、`--staged` 校验、`prune`/`drop`）；启用 `changelog` 注入 `log_tool.py`（`--track` 延迟渲染 `changelog.md`、配 `ai_docs/.gitattributes` `merge=union`）；`lint.py --install-hook` 安装跨 worktree 生效的 Git `pre-commit` 自动门禁。
- **可控升级与有序迁移**：隐藏清单 `ai_docs/.kit-manifest.json` 记录模板基线、四类文件所有权、受管哈希与 `applied_migrations`，通过 `scripts/upgrade_project.py` 内置声明式有序 `MIGRATIONS` 表安全升级（支持 v0.4→v0.5 自动启用 `changelog`/`parallel`、清理未使用的 0/1 行日志与退役文件、保留用户 `.env`、卸载能力包时向上清理 `.agents/` 等空父目录；带写入失败 `_RollbackGuard` 自动回滚；存在 `.new` 冲突返回退出码 `2`；支持 `--diff`、`--check`、`--resolve`、`--devcontainer`、`--add-pack`、`--remove-pack`、`--adopt`）。

## 目录结构

```text
.
├── AGENTS.md                 # 外层模板维护规则与联动修改矩阵
├── README.md                 # 体系总览、派生用法与维护流程
├── ai_docs/                  # 模板自身演进记忆（decisions.md / log_schema.json / events.jsonl / changelog.md）
├── scripts/
│   ├── kit_common.py         # 派生/升级公共引擎（清单、哈希、能力包校验与冲突检测）
│   ├── create_project.py     # 从 template/ + packs/ 派生新业务项目的一键生成器
│   └── upgrade_project.py    # 安全升级 Part A/受管工具、追加能力包与 --adopt 接管工具
├── tests/
│   ├── test_template.py      # 纯标准库回归测试套件（验证外层、底座、能力包、派生与升级）
│   └── test_docker_smoke.py  # 可选的真实 Docker 容器冒烟测试（Docker 不可用时自动跳过）
├── packs/
│   ├── sci-compute/          # 科学计算、数据分析与科研绘图能力包（default: false，复用 common-ai-base:0.5）
│   │   └── pack.json         # 声明 NumPy/SciPy/Pandas/Matplotlib 等增量包、计算/绘图日志标签与规范
│   ├── report-cn/            # 中文技术报告 / LaTeX / Word / PPT 交付与去 AI 化自检能力包（default: false）
│   │   ├── pack.json         # 能力包声明清单（schema v2，common-ai-report:0.5）
│   │   ├── docker/           # Dockerfile.report / requirements.report.txt / entrypoint-fonts.sh / empty_fonts/
│   │   ├── checks/           # _doc_common.py / terms/general.json / check_markdown / check_tex / check_docx / check_pptx
│   │   ├── scripts/          # render_preview.py / docx_template.py / docx_ooxml.py / docx_polish.py / tex_to_docx.py / latex_to_omml.py
│   │   ├── skills/           # SKILL.md（装配至 .agents/skills/report-cn/SKILL.md）
│   │   └── specs/            # specification-技术报告写作与自检规范.md
│   ├── parallel/             # 多会话并行任务卡与文件边界防碰撞门禁（default: false，含 task_ctl.py）
│   └── changelog/            # 结构化分级变更日志与自动视图渲染（default: false，含 log_tool.py / gitattributes / seed）
└── template/                 # 通用轻量项目底座（唯一默认复制的载荷）
    ├── AGENTS.md             # 业务版通用协作规范（Part A 标记块 🔒 + Part B ✏️ + PACK 插槽）
    ├── README.md             # 业务项目快速上手指南
    ├── compose.yml           # 根目录原生 Docker Compose 编排（含进程安全基线与 # PACK 插槽）
    ├── .gitignore            # 基础忽略规则（含 .env / *.pem / *.key / AGENTS.local.md / compose.override.yml）
    ├── .docker/              # Dockerfile 增量层 / requirements.txt / apt-packages.txt / base/Dockerfile.base
    ├── ai_src/               # TOOLS.md / lint.py / lint_checks/（无冗余包装器）
    └── ai_docs/              # lint_config.json / decisions.md（.kit-manifest.json 于派生时生成）
```

## 派生与升级业务项目

在仓库根目录执行（不能位于本仓库内；若目标目录已存在，会自动交互询问是否将原有内容保留 `.git/` 并存档至 `legacy/`，亦可传 `--archive-existing` 直接存档并生成 AI 改造提示词）：

```powershell
# 查看可用能力包
python scripts/create_project.py --list-packs

# 1. 默认派生：纯净通用轻量底座（common-ai-base:0.5，--container 可选，默认 <name>_box）
python scripts/create_project.py --dest D:\Projects\my_tool --name my_tool --title "我的工程项目"

# 2. 按需启用科研计算 / 中文报告 / 并行任务卡 / 变更日志（或 --packs all 全量装配）
python scripts/create_project.py --dest D:\Projects\my_report --name my_report --container my_report_box --packs all
python scripts/create_project.py --dest D:\Projects\my_proj --name my_proj --packs parallel,changelog

# 3. 自由多选、排除能力包，或按需启用工具桥接 / Dev Container
python scripts/create_project.py --dest D:\Projects\my_calc --name my_calc --packs sci-compute
python scripts/create_project.py --dest D:\Projects\my_calc2 --name my_calc2 --packs all,-report-cn
python scripts/create_project.py --dest D:\Projects\my_proj2 --name my_proj2 --packs sci-compute --packs report-cn --bridges all --devcontainer

# 4. 接管改造已有项目目录（原有文件自动存档至 legacy/，保留根目录 .git/）
python scripts/create_project.py --dest D:\Projects\existing_proj --name existing_proj --container existing_box --archive-existing

# 5. 安全升级已派生项目（默认阻断脏工作区，支持 --dry-run / --diff / --check / --resolve / --devcontainer / --add-pack / --remove-pack / --adopt）
python scripts/upgrade_project.py --dest D:\Projects\my_tool --dry-run
python scripts/upgrade_project.py --dest D:\Projects\my_tool --diff
python scripts/upgrade_project.py --dest D:\Projects\my_tool --check
python scripts/upgrade_project.py --dest D:\Projects\my_tool --resolve
python scripts/upgrade_project.py --dest D:\Projects\my_tool --devcontainer
python scripts/upgrade_project.py --dest D:\Projects\my_tool --add-pack report-cn
python scripts/upgrade_project.py --dest D:\Projects\my_tool --remove-pack report-cn
python scripts/upgrade_project.py --dest D:\Projects\legacy_proj --adopt
```

## 维护与回归测试

```powershell
# 1. 运行全套模板回归测试（纯标准库，不依赖 Docker）
python tests/test_template.py -v

# 可选：在已安装 Docker 的本机运行真实容器冒烟测试
python tests/test_docker_smoke.py -v

# 2. 单独检查 template/ 通用底座基线是否合规
python template/ai_src/lint.py

# 3. 记入模板自身演进日志（在仓库根目录可直接执行，无需 --root .；必须显式指定 --tool）
python packs/changelog/scripts/log_tool.py add --tool <工具名> -l C -a refine -t rules,tools -m "更新通用规则并同步测试"

# 4. 校验外层日志一致性
python packs/changelog/scripts/log_tool.py validate
```
