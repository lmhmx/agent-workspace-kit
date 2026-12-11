# agent-workspace-kit（AI 项目管理规范与容器化模板）

本仓库采用**“外层维护项目 + 内层通用底座 `template/` + 可选能力包 `packs/`”**的分层架构，向各类 AI 协作项目一键派生干净的项目骨架，并支持按需装配中文技术报告/LaTeX/Word/PPT 能力包。

> **AI 操作规范入口**：维护本模板仓库的任何 AI 工具开始任务前，必须先完整阅读 [AGENTS.md](AGENTS.md)（含权限边界与架构联动矩阵）；历史架构决策见 [ai_docs/decisions.md](ai_docs/decisions.md)。

## 核心设计特点

- **通用底座 + 能力包 v2 组合**：`template/` 只保留领域无关的治理规范、轻量容器底座与插件化质检调度器；能力包（`packs/sci-compute/` 科研计算绘图、`packs/report-cn/` 中文报告/论文/PPT 交付）通过 `compose.<pack>.yml` 片段与 `managed_files`/`seed_files` 清单注入，支持多包冲突检测。
- **插件化质检与硬门禁**：`ai_src/lint.py` 支持各 `check_*.py` 自注册 CLI 参数、`lint_config.json` 默认 `targets` 与 `--json` 输出；缺失启用模块或零实际执行直接阻断，杜绝假绿灯；`check_governance.py` 机检 Part A 🔒 哈希防篡改、B4/B5 上限、`decisions.md` 结构、`topics/` 前缀与孤儿文件、桥接文件、`.gitignore` 密钥规则及待合并冲突。
- **声明式双层共用镜像 + 级联哈希校验 + 统一执行入口**：共用层封顶两级（`common-ai-base:0.4` 与 `common-ai-report:0.4`），`docker_ctl.py` 级联校验父层与当前层内容哈希，提供 `exec`（自动隔离 linked `git worktree` 容器并透传 `AI_TRACK`）与 `freeze` / `freeze-base` 锁依赖导出；容器通过 `/etc/kit-entrypoint.d/*.sh` 顺序执行各能力包启动脚本。
- **串并双模 + `task_ctl.py` + `lint --brief`**：`lint.py --brief` 一键输出开工快照（含 `topics/task-*.md` 进度与漏记提醒）；`task_ctl.py` 提供精确路径匹配、跨 worktree 文件边界碰撞检测、`--staged` 暂存区校验、`prune`/`drop` 清理僵死卡与收口归档；`log_tool.py --track` 默认延迟渲染 `changelog.md`（配 `ai_docs/.gitattributes` `merge=union`）；`lint.py --install-hook` 一键安装 Git `pre-commit` 自动门禁。
- **可控升级与存量接管**：`ai_docs/kit_manifest.json` 记录模板基线、三类文件所有权与受管哈希，通过 `scripts/upgrade_project.py` 安全升级（带写入失败回滚；存在 `.new` 冲突时返回退出码 `2` 并记录 `pending_conflicts`；支持 `--resolve` / `--add-pack` / `--remove-pack` / `--adopt`）。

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
│   └── test_template.py      # 纯标准库回归测试套件（验证外层、底座、能力包、派生与升级）
├── packs/
│   ├── sci-compute/          # 科学计算、数据分析与科研绘图能力包（轻量，复用 common-ai-base:0.4）
│   │   └── pack.json         # 声明 NumPy/SciPy/Pandas/Matplotlib 等增量包、计算/绘图日志标签与规范
│   └── report-cn/            # 中文技术报告 / LaTeX / Word / PPT 交付与去 AI 化自检能力包
│       ├── pack.json         # 能力包声明清单（schema v2，common-ai-report:0.4）
│       ├── docker/           # Dockerfile.report / requirements.report.txt / entrypoint-fonts.sh / compose.report-cn.yml / empty_fonts/
│       ├── checks/           # _doc_common.py / terms/general.json / check_markdown / check_tex / check_docx / check_pptx
│       ├── scripts/          # render_preview.py / docx_template.py / docx_ooxml.py / docx_polish.py / tex_to_docx.py / latex_to_omml.py
│       └── specs/            # specification-技术报告写作与自检规范.md
└── template/                 # 通用轻量项目底座（唯一默认复制的载荷）
    ├── AGENTS.md             # 业务版通用协作规范（Part A 标记块 🔒 + Part B ✏️ + PACK 插槽）
    ├── README.md             # 业务项目快速上手指南
    ├── .gitignore            # 基础忽略规则（含 .env / *.pem / *.key / .docker/.env）
    ├── .docker/              # Dockerfile 增量层 / requirements.txt / apt-packages.txt / base/stack.json
    ├── ai_src/               # TOOLS.md / lint.py / task_ctl.py / log_tool.py / docker_ctl.py / lint_checks/
    └── ai_docs/              # lint_config.json / log_schema.json / 空账本骨架
```

## 派生与升级业务项目

在仓库根目录执行（不能位于本仓库内；若目标目录已存在，会自动交互询问是否将原有内容保留 `.git/` 并存档至 `legacy/`，亦可传 `--archive-existing` 直接存档并生成 AI 改造提示词）：

```powershell
# 查看可用能力包
python scripts/create_project.py --list-packs

# 1. 默认派生：纯净通用轻量底座（common-ai-base:0.4），适用于通用软件与 AI 工程项目
python scripts/create_project.py --dest D:\Projects\my_tool --name my_tool --container my_tool_box --title "我的工程项目"

# 2. 科研计算绘图 / 中文报告全套能力包（sci-compute + report-cn）
python scripts/create_project.py --dest D:\Projects\my_report --name my_report --container my_report_box --packs all

# 3. 自由多选或排除能力包（支持逗号分隔、重复 --packs，以及 -pack 排除语法）
python scripts/create_project.py --dest D:\Projects\my_calc --name my_calc --container my_calc_box --packs sci-compute
python scripts/create_project.py --dest D:\Projects\my_calc2 --name my_calc2 --container my_calc2_box --packs all,-report-cn
python scripts/create_project.py --dest D:\Projects\my_proj --name my_proj --container my_proj_box --packs sci-compute --packs report-cn --bridges all

# 4. 接管改造已有项目目录（原有文件自动存档至 legacy/，保留根目录 .git/）
python scripts/create_project.py --dest D:\Projects\existing_proj --name existing_proj --container existing_box --archive-existing

# 5. 安全升级已派生项目（默认阻断脏工作区，支持 --dry-run / --resolve / --add-pack / --remove-pack / --adopt）
python scripts/upgrade_project.py --dest D:\Projects\my_tool --dry-run
python scripts/upgrade_project.py --dest D:\Projects\my_tool --resolve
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

# 3. 记入模板自身演进日志（注意 --root 置于子命令前，且必须显式指定 --tool）
python template/ai_src/log_tool.py --root . add --tool <工具名> -l C -a refine -t rules,tools -m "更新通用规则并同步测试"

# 4. 校验外层日志一致性
python template/ai_src/log_tool.py --root . validate
```
