# 关键决策记录

> 追加式记录，每条 ≤ 5 行，编号 `D001` 起。决策被替代时不删除原记录，追加新编号并在原条目标注“已被 DXXX 替代”。

## D001

- **日期**：2026-12-07
- **决策**：采用 `.docker/` 本地容器沙箱（镜像 `ai-office-toolbox:latest`，容器 `test_project_box`）运行所有 Python、LaTeX 与文档转换任务。（镜像名已由 D003 调整为 `common-ai-toolbox:latest`）
- **原因**：将 AI 命令执行范围隔离在项目根目录（容器 `/workspace`）内，避免误操作宿主机其他文件，同时固化跨平台环境。

## D002

- **日期**：2026-12-07
- **决策**：采用 `AGENTS.md`（Part A 🔒 + Part B ✏️）配合 `ai_docs/` 作为多 AI 协作的唯一真相源与交接体系。
- **原因**：控制上下文体积（≤ 300 行），统一不同 AI 工具的规范、决策留痕与阶段交接。

## D003

- **日期**：2026-12-08
- **决策**：将共用基础镜像重命名为 `common-ai-toolbox:latest`，并在 `.docker/docker-compose.yml` 启用顶层 `name:` 隔离各项目 Compose 栈。
- **原因**：`ai-office-toolbox` 易被误解为仅限办公文档；各项目均将配置置于 `.docker/` 下，显式声明顶层 `name:` 可防止多项目共用默认栈名 `docker` 而相互覆盖容器。

## D004

- **日期**：2026-12-10
- **决策**：将 `AGENTS.md` 升级为直线化 `A1–A5` + `B1–B5` 单跳路由架构，并引入 `log_schema.json` + `events.jsonl` + `log_tool.py` 分级标签日志套件与 `ai_docs/` 全量断链校验。
- **原因**：消除多节互跳与冗余索引维护负担，防止多 AI 日志格式漂移及过时数值污染，并保持 `topics/` 零互引的单向树结构。

## D005

- **日期**：2026-12-10
- **决策**：采用单仓库“外层维护项目 + 内层纯净 `template/` 载荷”壳核分离架构，用 `scripts/create_project.py` 取代原 `init_project.py`，并新增纯标准库 `tests/test_template.py`。
- **原因**：消除业务规范只读锁定与模板演进权限之间的冲突，避免派生项目继承母版历史噪音，并实现规范维护与业务容器解耦。

## D006

- **日期**：2026-12-10
- **决策**：发布模板 `v0.1.0`：内置 `template_version.json` 并与 Docker 镜像/依赖版本对齐，新增 `docker_ctl.py` 跨平台自动识别宿主机字体，统一由 `README.md` 显式引导各 AI 工具阅读 `AGENTS.md`、强化 `log_tool.py` 强制 `--tool`、`.gitignore` 资产白名单与多文件 TeX/专属词表自检。（已被 D007 替代）
- **原因**：让模板版本随载荷自描述并与容器环境绑定，消除跨平台字体硬编码与多 AI 工具协作时的入口/日志归属盲区。

## D007

- **日期**：2026-12-10
- **决策**：升级至 `v0.2.0`：将模板拆分为通用轻量底座 `template/` 与可选能力包 `packs/doc-cn/`；将 `lint_report.py` 重构为可插拔模块化 `ai_src/lint.py` + `lint_checks/` + `lint_config.json`（修复多文件 TeX 子文件漏检）；采用声明式双层共用镜像（`common-ai-base:0.2` / `common-ai-doc:0.2`）与项目增量清单（`requirements.txt` / `apt-packages.txt` / `docker_ctl.py add-pkg`）。
- **原因**：避免纯代码项目背负重型排版依赖与字体配置，使质检模块派生后归项目自治，并在零镜像组合爆炸的前提下支持一键增量加包。

## D008

- **日期**：2026-12-10
- **决策**：在模板中引入高优先级“串并双模”多 AI 协作机制：文首与 A4 强制并行时按 `ai_docs/tasks/<track>.md` 与 `.ai-tmp/<track>/` 分槽、禁止子会话直接覆盖 B1/`decisions.md`；`log_tool.py` 增加 `--track` 与原子写锁；新增 `.gitattributes`（`events.jsonl merge=union`）及 `check_governance.py` 活跃任务卡检测。
- **原因**：防止多 AI 或多会话同时改代码、报告、PPT 时互相覆盖交接状态、撞号决策编号或触发日志合并冲突。

## D009

- **日期**：2026-12-11
- **决策**：升级至 `v0.4.0`（`docker_series="0.4"`）：新增 `ai_docs/kit_manifest.json`、公共引擎 `scripts/kit_common.py` 与 `scripts/upgrade_project.py`（支持 `--adopt`/`--add-pack`）；`lint.py` 改为插件自注册参数并支持 `--json`；`check_governance.py` 补全 Part A 防篡改/B4-B5/decisions/topics/桥接文件/`.gitignore` 门禁；新增 `task_ctl.py` 跨 worktree 任务卡闭环；`docker_ctl.py` 引入内容哈希与多 `compose.<pack>.yml` 片段编排；可选 `--bridges`（默认关闭）。（清零前内部迭代号，已被 D012 替代）
- **原因**：消除底座与能力包耦合、补齐硬门禁与并行闭环、让派生项目可安全升级上游基线并提升跨平台容器复现性。

## D010

- **日期**：2026-12-11
- **决策**：升级至 `v0.5.0`（`docker_series="0.5"`）：基础镜像引入 `/etc/kit-entrypoint.d/*.sh` 可组合入口（`doc-cn` 改用 `10-fonts.sh`，不再覆写 `command:`）；`docker_ctl.py` 新增 `freeze-base` 锁文件导出；`lint.py` 新增 `--install-hook`/`--uninstall-hook` 管理 Git `pre-commit` 门禁；`upgrade_project.py` 新增 `--remove-pack` 与脏工作区保护；`template/README.md` 补齐人类操作速查并新增可选 `tests/test_docker_smoke.py`。（清零前内部迭代号，已被 D012 替代）
- **原因**：解决多能力包启动命令互斥、门禁全靠自觉、依赖锁无导出入口、能力包无法卸载与缺乏真实容器冒烟验证等结构性短板。

## D011

- **日期**：2026-12-11
- **决策**：将 `packs/doc-cn/` 拆分为职责清晰的两个能力包：`packs/sci-compute/`（科学计算与绘图，复用轻量 `common-ai-base:0.5`）与 `packs/report-cn/`（中文技术报告/论文/Word/PPT 交付与去 AI 化质检，镜像 `common-ai-report:0.5`）。
- **原因**：消除 `doc-cn` 易被误解为“仅处理 Word / 说明文档”且把科学计算栈与重型排版引擎混装的耦合问题，支持按需单独或组合装配。

## D012

- **日期**：2026-12-11
- **决策**：将前期演进清零定基，正式以 **`v0.1.0`**（`docker_series="0.1"`）作为首个发布基线；同步完成全量缺陷与硬编码清查（`requires_kit` 校验、`docx_polish` 动态版心制表位、`upgrade_project` 动态包反推、`KIT_TZ_OFFSET` 时区配置、`latex_to_omml` 索引修正及 `docx_template` 视觉排版精修）。
- **原因**：以统一、无历史包袱的 `0.1.0` 基线对外交付，确保所有脚本、文档、镜像与样式模板经过机器与视觉双重核验。

## D013

- **日期**：2026-12-11
- **决策**：发布 `v0.2.0`（`docker_series="0.2"`）：默认派生纯净轻量通用底座（`sci-compute`/`report-cn` 改为 `default=false` 按需装配），修复 `docker_ctl` 级联哈希与 linked worktree 容器隔离、`task_ctl` 中文路径及 `ai_docs/.gitattributes`；新增 `lint.py --brief`、拆分 `TOOLS.md` 受管/自定义区、补齐 `upgrade_project` 卸载与反推、取消 `T` 级日志并去领域化通用词表。
- **原因**：消除通用工程项目被重型科研/排版包绑架、多 worktree 撞名、中文路径误报与合规仪式税过高等结构性短板。

## D014

- **日期**：2026-12-11
- **决策**：发布 `v0.3.0`（`docker_series="0.3"`）：消除 `lint.py`/`task_ctl.py`/`upgrade_project.py` 误放行（缺失模块报错、零执行阻断、`targets` 默认目标、精确 glob 与 `--staged`/`prune`/`drop`、冲突返回码 `2` 与写入回滚）；新增 `docker_ctl.py exec/freeze` 与非 root 字体缓存修复；统一三类文件所有权、授权延续、验收交接与写作 L1–L3 分层。
- **原因**：确保质检与升级结果可信、彻底打通 `git worktree` 隔离执行与门禁闭环，并降低日常协作摩擦。

## D015

- **日期**：2026-12-11
- **决策**：发布 `v0.4.0`（`docker_series="0.4"`）：门禁全面 fail-closed 与 pre-commit 钩子前置阻断、统一 UTF-8/BOM 编码、worktree 镜像标签与容器防碰撞隔离、`requirements.lock` 约束补装、`upgrade_project` 安全 `--adopt`/`--resolve`/未登记冲突保护，及 `report-cn` 预览/OOXML/TeX/PPTX 缺陷清零。
- **原因**：封堵跨平台编码、静默放行与升级覆盖等结构性漏洞，使质检、并行协作与文档交付链路全量可信。

## D016

- **日期**：2026-12-11
- **决策**：发布 `v0.5.0`（`docker_series="0.5"`）：移除 `docker_ctl.py`/`stack.json` 改用根目录原生 `compose.yml` + 根 `.env`、将 `parallel`/`changelog` 拆分为 `default: false` 可选能力包实现 `--packs none` 零开销底座、清单隐藏为 `ai_docs/.kit-manifest.json` 并支持 `--container` 可选及 v0.4.0 平滑迁移。
- **原因**：消除自定义包装器与默认底座冗余脚本税，让用户直用标准 `docker compose` 工作流并按需装配并行与日志套件。

## D017

- **日期**：2026-12-12
- **决策**：深化 `v0.5.0` 工程底座与全仓审计加固：Dockerfile 全面启用 BuildKit apt/pip 缓存挂载（移除 `PIP_NO_CACHE_DIR`/`--no-cache-dir`）；`report-cn` 引入 AAIF `.agents/skills/report-cn/SKILL.md` 及按需 `_lint_skills` 校验；新增可选 `--devcontainer`；升级引擎重构为声明式有序 `MIGRATIONS` 表并补齐 `--check`/`--diff`/回滚/空父目录清理；`task_ctl.py` 增补 `--verify` 展示、`ports:` 多轨道告警与跨 worktree 钩子修复。
- **原因**：加速重复构建、按标准渐进式披露领域技能、支持 VS Code/Cursor 一键容器开发、消除跨版本迁移与并行协作边界盲区并清零全仓审计缺陷。
