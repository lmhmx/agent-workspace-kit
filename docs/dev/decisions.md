# 关键决策记录

> 追加式记录，每条 ≤ 15 行，编号 `D001` 起；状态取值：`生效` / `已被 DXXX 替代` / `已废弃`。决策被替代时不删除原记录，追加新编号并在原条目标注“已被 DXXX 替代”。
> **当前生效架构速查（`v0.3.0` 基线）**：直接查阅 **`D052`–`D067`**（单人+AI 定位不内置多人协作治理、6 命令轻量 `awkit` 工具箱 `init`/`brief`/`check`/`plugin`/`run`/`docker`、独立自洽 `template/` + 按需 `.docker/`、极简 `config.json`（仅 `plugins`/`checks`）、零 Docker 3 扩展点插件契约（`tools`/`requirements`/`init_files`）、并列预置镜像目录 `catalog.json` 自动匹配与差量安装、容器内不装 `awkit` 并支持 `awkit run --docker`、3 个内置插件（`report-cn`/`sci-compute`/`vscode-devcontainer`）、`.awkit/PLUGINS.md` 只读能力索引、6 项精简 `plugin` 子命令、协作文档 `[HUMAN]` 重点提取、底线+项目检查合一 `awkit check`、`report-cn` 6 工具）；`D001`–`D051` 为早期演进与局部特性记录。

## D001

- **日期**：2026-12-07
- **决策**：采用 `.docker/` 本地容器沙箱（镜像 `ai-office-toolbox:latest`，容器 `test_project_box`）运行所有 Python、LaTeX 与文档转换任务。（镜像名已由 D003 调整为 `common-ai-toolbox:latest`）
- **原因**：将 AI 命令执行范围隔离在项目根目录（容器 `/workspace`）内，避免误操作宿主机其他文件，同时固化跨平台环境。

## D002

- **日期**：2026-12-07
- **决策**：采用 `AGENTS.md`（Part A 🔒 + Part B ✏️）配合 `ai_docs/` 作为多 AI 协作的唯一真相源与交接体系。（分区顺序与目录结构已被 D036、D037 替代）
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
- **决策**：升级至 `v0.2.0`：将模板拆分为通用轻量底座 `template/` 与可选能力包 `packs/doc-cn/`；将 `lint_report.py` 重构为可插拔模块化 `ai_src/lint.py` + `lint_checks/` + `lint_config.json`（修复多文件 TeX 子文件漏检）；采用声明式双层共用镜像（`common-ai-base:0.2` / `common-ai-doc:0.2`）与项目增量清单（`requirements.txt` / `apt-packages.txt` / `docker_ctl.py add-pkg`）。（`packs/` 与 `ai_src/` 已被 D019、D036、D038 替代）
- **原因**：避免纯代码项目背负重型排版依赖与字体配置，使质检模块派生后归项目自治，并在零镜像组合爆炸的前提下支持一键增量加包。

## D008

- **日期**：2026-12-10
- **决策**：在模板中引入高优先级“串并双模”多 AI 协作机制：文首与 A4 强制并行时按 `ai_docs/tasks/<track>.md` 与 `.ai-tmp/<track>/` 分槽、禁止子会话直接覆盖 B1/`decisions.md`；`log_tool.py` 增加 `--track` 与原子写锁；新增 `.gitattributes`（`events.jsonl merge=union`）及 `check_governance.py` 活跃任务卡检测。（路径与实现已被 D037、D040、D043 替代）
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

## D018

- **日期**：2026-12-12
- **决策**：发布 `v0.5.1`（复用 `0.5` 系列共用镜像）：移除 `compose.yml` `box` 硬编码 `image:` 以原生隔离多 worktree 镜像并弃用 `--container`；`check_governance.py` / `lint.py --brief` 对损坏 `task_ctl.py` fail-closed 且移除 `part_a.override` 绕过提示；`parallel` 增补 AAIF Skill 与 `lint_config.json`/`TOOLS.md`/`**/AGENTS.md` 禁区；新增可选 `packs/agent-hooks/` 运行时护栏包；将 `scripts/` 重构为纯标准库 `scripts/kit/`（Plan-Apply 单一真源 + 动态 `applied_migrations` + 脱敏 `kit_source`）与零依赖 `pyproject.toml` `awkit` CLI（`packs`/`init`/`upgrade`/`check`/`scan`/`doctor`），并将单文件回归测试按领域拆分为 4 模块及增强 Docker 冒烟测试。
- **原因**：根除多 worktree 镜像碰撞与门禁静默绕过风险、为 Claude Code/Cursor 提供确定性运行时护栏、消除升级预览与落盘双实现分歧，并以统一短命令 CLI 与模块化测试提升跨项目治理可维护性。

## D019

- **日期**：2026-12-12
- **决策**：发布 `v0.6.0`（`docker_series="0.6"`，全新预发布基线）：以 VS Code 风格原子自包含插件体系（`plugins/<id>/` → 派生项目 `ai_plugins/<id>/`，契约 `PLUGIN_CONTRACT.md` `schema_version: 1`）全面替代 `packs/`，彻底移除 `AGENTS.md`/`TOOLS.md` 中的 `PACK:` 槽位及 `parallel`/`task_ctl.py`/v0.4-v0.5 历史迁移包袱；`lint.py` 自动发现插件检查器并提供 `--tools`/`--sync-plugins`（薄 `.agents/skills/` 触发桩 + `compose.yml` 原生 `include:`），Docker 采用轻量依赖自动汇总（`.dockerignore` + `Dockerfile`）与重型 sidecar（`report-cn`）分层混合模型，`agent-hooks` 升级为可扩展插件钩子总线，`awkit` 新增 `plugin list/add/remove/validate/sync` 子命令。（侧车部分已被 D024 替代）
- **原因**：实现核心规范零侵入、支持第三方即插即用插件扩展、保持主容器轻量快速构建并简化维护面与心智负担。

## D020

- **日期**：2026-12-12
- **决策**：`v0.6.0` 预发布精修（不升版本）：将 `compose.yml`、`.dockerignore` 与本机 `.env` 收拢至 `.docker/`（`.docker/compose.yml` 设顶层 `name:` 防撞名、`.docker/Dockerfile.dockerignore`、`.docker/.env`），派生项目根目录仅留 `AGENTS.md`/`README.md`/`.gitignore` 3 文件；将插件钩子事件总线沉淀至底座 `ai_src/hook_bus.py`（`agent-hooks` 作为一等插件注册，卸载后安全返回 0 不锁死 Cursor，第三方钩子插件可独立运行）；抽取单源 `template/ai_src/lint_checks/_plugin_runtime.py` 供 `scripts/kit/plugins.py` 复用并严格校验 `requirements.txt`/`apt-packages.txt` 命名契约；新增 `awkit plugin new` 插件脚手架命令。（`ai_src/` 已由 D036 收敛进 `awkit/` 包）
- **原因**：彻底消除项目根目录容器配置杂项、根除卸载护栏插件后的 IDE 锁死风险与双实现漂移、消除非标准依赖文件名静默漏装并降低第三方插件开发门槛。

## D021

- **日期**：2026-12-12
- **决策**：在 `v0.6.0` 底座与内置插件中正式区分本地容器与远程服务器原位执行（`DOCKER_TARGET=local` vs `remote-ssh`，配置仅存于 gitignored `.docker/.env`）：更新 `template/AGENTS.md`（A5/B3）、`template/README.md` 与 `lint.py --brief`（非阻塞识别并展示 `mode=local|remote-ssh`）；零改动 `scripts/kit/` 新增第 5 个自包含插件 `plugins/remote-docker/`（`remote_docker.py` 提供 `status`/`compose`/`exec`/`run-bg`/`logs` 原位 SSH 执行与 `--dry-run`，`hook_remote_guard.py` 接入 `ai_src/hook_bus.py` 在 `remote-ssh` 下阻断全局 `docker context use` 与误跑本地 `docker compose`）。
- **原因**：确保项目文件仅在远程服务器单源留存（严禁来回复制同步引发漂移）、杜绝全局 Docker 上下文污染并防止 AI 在本地与远程机器间误执行命令。

## D022

- **日期**：2026-12-12
- **决策**：进一步解耦 `v0.6.0` 通用底座并升级 `.docker/.env` 为单源就地自说明配置：移除 `template/AGENTS.md` Part B 与 `template/README.md` 中的硬编码版本号/镜像标签，移除 `template/` 对特定插件名（`remote-docker`）及 IDE 特性名（`Remote-SSH`）的耦合，补充本机私有配置所有权与远程单向预览拉取边界；将 `.docker/.env` 自说明模板与就地保注释读写（`DOCKER_ENV_TEMPLATE` / `write_docker_env`）沉淀至单源 `_plugin_runtime.py`（`init` 与 `lint.py --sync-plugins` 自动生成/合并、卸载插件不删文件），并移除冗余的 `plugins/remote-docker/seed/remote.env.example`。
- **原因**：杜绝模板升级后 Part B/README 残留过期版本号、保持底座对任意插件与 AI/IDE 工具的中立性，并消除 `.example` 模板与实际 `.docker/.env` 双文件维护及覆写用户注释的隐患。

## D023

- **日期**：2026-12-12
- **决策**：对 `v0.6.0` 实施全仓架构与护栏深度加固：抽取共享 `ai_src/hook_utils.py` 并在 `hook_bus.py` 注入归一化 `_awkit` 负载与损坏本地插件 `plugin.json` 防自锁机制；加固 `agent-hooks` 拦截 `.docker/.env`/受管 🔒 文件/内置插件/`[U]` 人类规则/`rm -rf`/受保护 Shell 重定向/`python -c` 导入 `src` 及 `ssh` 高危命令；升级 `remote-docker` 明确同机 `local` 首选并补齐 `ps`/`kill`/`fetch`；修复 `plugins.py` 目标项目版本校验、`.gitignore` 托管区块同步、`HOST_UID` 局部保留、`lint.py` 按插件隔离 `default_options`、`checks.on_demand`、`--resolve` 漂移消噪、`awkit doctor` 远程与镜像探测、容器内 `requirements.lock` 重定向、CI 轻量 Docker 冒烟及 `upgrade_support.py` 拆分。（`.gitignore` 托管区块部分已被 D025 替代）
- **原因**：封堵运行时护栏自保与红线绕过盲区、消除跨版本插件安装与 Drop-in 同步缝隙、消除日常 `lint` 噪音与 PowerShell 锁文件编码坑，并提升远程运维闭环与大模块可维护性。

## D024

- **日期**：2026-12-12
- **决策**：回归统一单容器 `box` 模型并彻底取消 `report` 侧车服务：`.docker/Dockerfile` 改为 `ARG BASE_IMAGE=common-ai-base:0.6` / `FROM ${BASE_IMAGE}`，`.docker/compose.yml` 新增 `# KIT:BOX-BASE-IMAGE` 与 `# KIT:BOX-VOLUMES` 受管区块（纳入 `normalize_compose_for_hash`）；插件契约新增 `contributions.docker.base_image` 与 `empty_fonts_dir`（含多插件 `base_image` 冲突检测）；`report-cn` 移除 `report` 侧车服务仅保留 `--profile base` 的 `report-base` 底座构建，安装后自动将 `box` 切至 `common-ai-report:0.6` 并挂载宿主机字体，卸载自动回退。
- **原因**：消除双容器（`exec box` vs `--profile report run --rm report`）与“侧车”术语带来的认知负担，打通科研计算与报告排版在同一容器内的流水线协作，且依托 Docker 分层缓存保持日常增量构建零额外开销。

## D025

- **日期**：2026-12-12
- **决策**：移除插件自动改写 `.gitignore`（取消 `contributions.gitignore` 与 `# KIT:PLUGINS-GITIGNORE` 同步逻辑），收敛为单一由人类维护的 `template/.gitignore`（忽略 `.ai-tmp/`、`deliverables/*` 与常见测试/构建/日志/IDE/科研/LaTeX 缓存，显式保护 `reference/`，保留 `handover/` 与 `ai_docs/reports/` 入库跟踪，末尾留人类自定义区）。
- **原因**：消除多插件全局后缀禁令与白名单补丁冲突、避免脚本改写用户忽略规则及 AI 迭代产物膨胀仓库，确保跨机 `git clone` 开箱即用。

## D026

- **日期**：2026-12-12
- **决策**：将 Docker 基础镜像标签与模板语义化版本及项目文档彻底解耦，切换为独立大版本标签 `:1`（`common-ai-base:1` / `common-ai-report:1`、`LABEL template.image_major="1"`，`Dockerfile.report` 参数化为 `ARG BASE_IMAGE` + `FROM ${BASE_IMAGE}`），移除 `template/AGENTS.md` 文首与 `plugins/report-cn/SKILL.md` 中的镜像标签硬编码，并在 `template/README.md` 补充 `docker image prune -f` 清理提示。
- **原因**：避免模板例行迭代迫使全机重建重型镜像与引发多处文档版本号漂移，确保 `.docker/compose.yml` 与插件 `compose.plugin.yml` 为镜像配置唯一真源。

## D027

- **日期**：2026-12-12
- **决策**：引入可选 Docker 运行模式（默认开启，零隐式插件绑定）：`awkit init` 默认生成 `.docker/` 容器沙箱，追加 `--no-docker` 可派生纯本机独立虚拟环境项目（不生成 `.docker/`，仅与 `--devcontainer` 互斥；`sci-compute`/`report-cn` 等全部业务插件均无隐式 Docker 绑定，可在双模式下独立工作）；本机项目可随时经 `awkit upgrade --docker` 补装容器编排，且 `hook_guard.py`、`lint.py --brief` 与 `awkit doctor` 按 `.docker/compose.yml` 存在与否自动适配。
- **原因**：兼顾强容器隔离与轻量本机虚拟环境场景，避免按插件名隐式切换运行架构带来的认知黑箱。

## D028

- **日期**：2026-12-12
- **决策**：将本模板以 `--no-docker` 本机模式自举套用于 `agent-workspace-kit` 自身：在 `template/ai_src/lint_checks/check_governance.py` 增加通用配置项 `nested_agents_skip_dirs`（外层 `ai_docs/lint_config.json` 排除 `template`），通过 `awkit upgrade --dest . --adopt` 与 `awkit plugin add changelog`/`agent-hooks` 装配外层 `ai_src/`、`ai_plugins/`、`.agents/skills/` 与 `ai_docs/.kit-manifest.json`（不创建空业务目录与 `.docker/`），外层 `AGENTS.md` 采用标准 Part A 🔒 + Part B ✏️ 并将联动矩阵下沉至 `ai_docs/topics/specification-模板维护与联动矩阵.md`。（旧目录路径已由 D036–D040 迁移至 `.awkit/` 与 `docs/dev/`）
- **原因**：以实战方式持续狗粮验证本机无容器治理链路与 `awkit upgrade` 自同步闭环，同时保护根自举副本并放行对 `template/` 与 `plugins/` 的维护修改。

## D029

- **日期**：2026-12-13
- **决策**：解除 `agent-hooks` 插件对 `.claude/` 与 `.cursor/` 客户端目录的强制默认播种：移除 `plugins/agent-hooks/plugin.json` 的 `workspace_seeds`，改为在 `hook_guard.py` 提供显式子命令 `install-client claude|cursor|all [--force]` 按需生成对应客户端接线配置（不覆写既有定制，删除后不再被 `--sync-plugins` 或 `awkit upgrade` 自动复活），并同步清理管理项目根目录的 `.claude/` 与 `.cursor/`。
- **原因**：保持与 `--bridges` 一致的极简根目录与 IDE 中立原则，避免用户未使用的客户端文件夹污染项目根目录及随未来新客户端无限膨胀。

## D030

- **日期**：2026-12-13
- **决策**：将模板项目（`template/AGENTS.md`、`pyproject.toml`、5 个内置插件 `requires_kit: ">=1.0.0"`、`scripts/kit/` 脚手架与文档测试）及自举管理项目统一升级定版为正式首版 **`v1.0.0`**（Docker 基础镜像大版本保持独立标签 `:1` 不变；已被 D033 替代）。
- **原因**：自包含插件契约 v1、统一单容器 `box`、人类维护 `.gitignore`、镜像标签三层解耦、`--no-docker` 本机模式与管理项目自举闭环均已成型并全量验证，正式迈入 1.0.0 稳定发布阶段。

## D031

- **日期**：2026-12-13
- **决策**：确立四层独立版本与模板版本号单一真源（SSOT）：`scripts/kit/common.py:parse_kit_version()` 改为直接从 `pyproject.toml` 读取 `project.version`；`template/AGENTS.md` 文首改用 `v{{KIT_VERSION}}`（派生/升级自动注入）并移除 `KIT:PART-A BEGIN` 版本后缀；清除源码 docstring、说明文档与回归测试中的模板版本号硬编码，并按新机制发补丁版 `1.0.1` 验证单点改版。
- **原因**：消除升一个小版本牵连修改数十个源码注释、文档与测试的反模式，让未改动文件仅由 Git 与清单 SHA-256 摘要按需同步，各插件、契约与镜像 `:1` 真正独立演进。

## D032

- **日期**：2026-12-13
- **决策**：改造 `agent-workspace-kit` 为标准 Python wheel/sdist 可安装包：将核心引擎迁至顶层标准包 `awkit/`（`scripts/kit/` 保留向后兼容薄垫片），改用 `hatchling` 将 `template/` 与 `plugins/` 内置打包至 `awkit/_bundled/`；`awkit/common.py` 支持源码态与 wheel 态双模式路径解析及 `importlib.metadata` 版本回退；补充 MIT `LICENSE` 与完整包元数据（暂不启用公共 PyPI 自动发布流水线，优先经 Git 仓库直接安装分发）。
- **原因**：同时原生支持跨机 `pipx/pip install git+...`（兼容私有/公开仓库）、离线 wheel 安装与本地 `pipx/pip install -e .` 可编辑开发模式，避免污染 `site-packages/scripts/` 并 100% 保留原有调用入口向后兼容。

## D033

- **日期**：2026-12-13
- **决策**：按用户决策将整套 `agent-workspace-kit`（`pyproject.toml` 唯一版本真源、5 个内置插件 `version` 与 `requires_kit: ">=0.1.0"` 及管理项目自举基线）统一切回 `0.1.0`（替代 D030 的 `1.0.0` 编号），并消除回归测试中对 `>=1.0.0` 的硬编码假设；Docker 基础镜像大版本 `:1` 独立不变。
- **原因**：当前体系仍处于早期实战打磨阶段，采用 `0.1.0` 起步更贴合真实成熟度与语义化版本预期，便于按需小步演进。

## D034

- **日期**：2026-12-15
- **决策**：发布 `v0.1.1`：下沉单源 `extract_compose_service_images` 与 `resolve_docker_bootstrap_plan`，在 `lint.py --sync-plugins` 末尾按本机镜像实测结果输出定制的一行 `&&` 启动命令并补充 `remote-docker` Remote-SSH 两步法；新增第 6 个内置插件 `vscode-devcontainer`（非 root 卷按 `HOST_UID` 隔离为 `awkit_vscode_server_<uid>` 并复用本机底座镜像 `chown`、纯标准库安全合并并校验回滚 `.docker/compose.override.yml`、维护 `.devcontainer/devcontainer.json` 及缺失覆写告警）；保留 `v0.1.0` 到 `v0.1.1` 无冲突平滑升级。
- **原因**：打通全新服务器/跨机 `git clone` 后的镜像构建提示、Linux 非 root 卷权限隔离与 Dev Containers 共享插件持久化闭环，同时保持现有 `v0.1.0` 业务项目零破坏直接升级。

## D035

- **日期**：2026-12-18
- **决策**：重划模板核心文档职责并调整 `AGENTS.md` 顺序：`README.md` 回归项目本身（概况、当前进展与交接、人类主导的未来规划与当前任务）；`AGENTS.md` 收敛为纯 AI 规则与项目操作规范，且 **Part B 置顶、Part A 在后**；原模板运维手册下沉至模板受管 `ai_docs/WORKSPACE.md`。（`AGENTS.md` 分区编号与 `WORKSPACE.md` 已被 D036 替代）
- **原因**：让人与 AI 都能通过 `README.md` 直接掌握项目现状与推进方向，打开 `AGENTS.md` 第一眼即见本项目操作规范而不被长段通用规则遮挡，同时保持 `awkit upgrade` 对旧版 `Part A` 在前项目的无冲突兼容。

## D036

- **日期**：2026-12-18
- **决策**：确立方案 A1 与 `AGENTS.md` 标号重构：治理/质检/钩子引擎由 `ai_src/` 迁入统一 `awkit` CLI（并在容器 `Dockerfile` 末层安装至 `/opt/awkit`）；`AGENTS.md` 调整为 `Part A`（项目规范）置顶 + `Part B`（受管通用规则 `KIT:PART-B`）在后并剥离 Docker/远程耦合；删除 `ai_docs/WORKSPACE.md` 改由 `.docker/README.md` 承载；现阶段改造**完全不考虑向后兼容**。
- **原因**：消除人机命令割裂与业务仓库冗余脚本、避免容器内找不到 `awkit`、理顺“项目需求 vs 可选容器载体”边界，并以零历史包袱快速收敛模板架构。

## D037

- **日期**：2026-12-18
- **决策**：收拢模板非业务目录为单一 `.awkit/`（`manifest.json`、`config.json`、`plugins/`、`scripts/`、`tasks/`、gitignored `tmp/`），将面向所有协作者（含非 AI）的架构决策与长期规范迁至 `docs/dev/`（`decisions.md`），取消 `topics/` 与 `archive/`，并移除默认 `reference/` 与 `deliverables/`（默认仅建 `src/` 与 `docs/`）。（`scripts/` 与 `tasks/` 已由 D040 精简迁移）
- **原因**：保持 `docs/` 归业务正式文档干净无污染，让不用 AI 的协作者也能在 `docs/dev/` 查阅决策与规范，同时使根目录更清爽并方便团队按需对 `.awkit/` 整体入库或隐藏。

## D038

- **日期**：2026-12-19
- **决策**：采用插件混合模式与平铺 `.docker/` 架构：内置插件留在 `awkit` 包内按 `.awkit/config.json` 声明启用，自定义插件保留 `.awkit/plugins/` Drop-in；默认不生成 `.agents/skills/`，由 `awkit brief` 列出摘要并按需 `awkit plugin show <id>` 阅读；取消 `.docker/plugins/` 与项目内 `.docker/base/`，插件依赖与服务合并进 `.docker/` 受管区块，共享基础镜像由宿主机 `awkit docker build-image [base|<plugin>]` / `list-images` / `show-image` 管理。
- **原因**：避免向业务仓库拷贝内置插件与重复基础镜像文件，消除 `.agents/` 同步漂移与跨机 CRLF 冲突，同时保持标准 `docker compose` 工作流与清晰的宿主/容器职责边界。

## D039

- **日期**：2026-12-19
- **决策**：完成模板细节收口：精简 `template/AGENTS.md`（去除 `A1`/`A2` 与 `B5` 重复、清空 `A3` 默认假坑、五类所有权简化为三类）；删除默认 `TOOLS.md`（由 `awkit --help` / `awkit tools` 替代，后续移除 `KIT:TOOLS-MANAGED` 逻辑）；`template/.gitignore` 保留科研/LaTeX 全家桶并清理旧版根目录 `compose*.yml` 残留及重归类 LaTeX 后缀。
- **原因**：进一步消除模板冗余与重复维护负担，同时保留科研与文档排版场景的开箱即用忽略规则。

## D040

- **日期**：2026-12-19
- **决策**：`.awkit/` 极简收口与离线底座打包：取消 `.awkit/tasks/` 与 `.awkit/scripts/`（阶段任务按需归入 `docs/dev/tasks/`），取消预建空 `.awkit/plugins/` 目录（按需自动创建），将 `changelog.md` 视图移至 `docs/dev/changelog.md`；宿主机 `awkit docker build-image base` 自动用纯标准库打包本地 `awkit` wheel 离线装入 `common-ai-base:1` 的 `/opt/awkit`；删除旧版 `scripts/` 兼容垫片并修复 `remote_docker.py` `.awkit/tmp/`、`awkit run --dest` 及单文件覆写盲区。
- **原因**：将人类可共享文档与工具配置彻底拆分、实现零警告基线与离线同版本容器构建，并消除双真源与架构审查遗留缺陷。

## D041

- **日期**：2026-12-19
- **决策**：完成架构评估改进收口：将 `upgrader` 改为纯内存模板渲染、对损坏插件 fail-closed 并支持对称 `upgrade --no-docker`；同步维护 `manifest.json` 的 `plugins` 元数据，新增子目录向上自动寻根与宿主机插件依赖命令 `awkit plugin deps`；支持多级 `base_from` 镜像链、`AWKIT_VERSION` 镜像标签与离线 wheel 权限/双入口点；加固 `hook_guard` 自保护（拦截篡改 `.git`/客户端钩子配置/内置插件 `plugin.json` 及 `rm` 删除受保护文件）、中文路径 `quotepath=false`、GUI `pre-commit` 解释器注入与 `doctor` 进程内门禁调用，清理废弃 `# KIT:PLUGINS-SERVICES` 与旧路径残留。
- **原因**：消除升级与插件状态漂移、多级基础镜像构建、运行时护栏自保护盲区及跨平台体验短板，在零历史兼容包袱前提下完成 `v0.2.0` 发布前全面加固。

## D042

- **日期**：2026-12-19
- **决策**：完成二次代码深查与异常边界加固：修复损坏插件或断裂 `base_from` 下 `doctor`、`plugin list`、`docker list-images/show-image` 与 `plugin sync` 未捕获 `ValueError` 的崩溃；强制本地插件目录名与 `id` 一致、阻止抢注未启用内置插件 ID，卸载内置插件默认保留用户单文件覆写并在 `manifest.json` 记录 `override_digest` 及刷新本地插件 `digest`；`awkit plugin deps --install` 优先定位项目虚拟环境（`$VIRTUAL_ENV`/`.venv`/`--python`）且隔离 `--json` 输出；为 `awkit lint` 插件实现 `run(ctx)` 延迟导入与 `sys.modules` 跨插件隔离；`upgrade --no-docker` 同步清理默认悬空 `devcontainer.json`，对全量基础镜像检查继承的 `awkit.version` 过期标签，并为 `hook_guard` 补齐桥接指令文件、`.vscode/tasks.json` 与 `git checkout/restore` 保护。
- **原因**：根治异常诊断路径崩溃、混合插件生命周期边界漏洞、虚拟环境错位与跨插件模块命名串扰，确保 `v0.2.0` 全链路健壮自洽。

## D043

- **日期**：2026-12-19
- **决策**：补齐轻量级项目管理与多 Agent 协作治理闭环：新增 `awkit task list|new|done` 统一阶段任务单骨架与完结清理，在 `check_governance` 增加 `README.md`「当前进展」交接锚点、`docs/dev/tasks/` 行数及自举清单同步门禁；在 `agent-hooks` 落地 `AWKIT_AGENT_ROLE=subagent` 父子单一写口硬隔离、`AWKIT_WRITE_SCOPE` 并发范围锁与 `README.md` 交接章节防误删；在 `B2` 明确按需 `data/`/`results/` 持久结果目录并在 `report-cn` 增加交付文档滞后于 `results/` 的新鲜度提醒；新增 `awkit scan --upgrade [--dry-run]` 跨项目无冲突批量升级、`tests/test_template.py -j/--jobs` 原生并发回归加速及外层 `decisions.md` 生效基线速查与历史替代标注。（`awkit task` 子命令已被 D044 替代）
- **原因**：在不增加底座文件与上下文开销的前提下，把状态交接、父子 Agent 并行防踩踏、科研数据与报告同步、多项目批管和模板自举防漂移从口头规范升级为可自动核验的工程抓手。

## D044

- **日期**：2026-12-19
- **决策**：精简合并 `awkit` 命令面并接入按需问题台账：将顶层命令由 13 项收敛为 10 项，裁撤 `check`（统一用 `upgrade --check`）、`tools`（并入 `run --list` 与 `brief` 插件工具提示）和 `task`（回归 `docs/dev/tasks/*.md` 纯 Markdown 直写 + `brief`/`lint` 自动追踪）；清理 `lint` 内残留的 `--brief/--tools/--sync-plugins/--install-hook` 与 `init --list-plugins` 双轨参数，将 `docker` 子命令简化为 `build/list/show`，并将 Git 与 Claude/Cursor 钩子接线统一收拢至 `awkit hook install|uninstall`；在模板规范中引入按需 `docs/dev/issues.md` 问题与排障台账（`## I001` + `OPEN/RESOLVED`），联动 `brief` 未决问题快照、`check_governance` 格式/容量校验与 `subagent` 写口保护。
- **原因**：坚守“结构化记录归 Markdown 直写、确定性校验与聚合归 CLI”的分界原则，彻底消除历史双轨入口与命令概念重叠，同时在不新增空文件和子命令的前提下补齐跨会话问题与排障留痕闭环。

## D045

- **日期**：2026-12-19
- **决策**：完成全链路使用摩擦与逻辑边界打磨（保持 `awkit run <plugin> <tool>` 显式双参不绑短写）：修复 `plugin export` 后未刷清单与项目单文件覆写编辑误触发 `upgrade --check`/`doctor` 失步、手改 `config.json` `enabled_plugins` 在 `lint` 漏告警、`awkit run` 尾随 `--dest` 吞参与项目内越权执行未启用内置插件；为 `hook install claude|cursor` 增加 Conda/虚拟环境解释器自动绑定与 `--portable`，补充容器内增删插件的宿主机重建提醒、护栏对 `hook uninstall`/`upgrade --force`/自卸载的 `pre-bash` 拦截、`report-cn` 最新结果时间戳追踪修复、`init --git` 一键建仓装钩子、`AGENTS.md` 任务勾选与 `issues.md` 免挂 `A4` 优化及 `.gitignore` `tmp*` 收窄。
- **原因**：消除单文件覆写与基线门禁打架、Conda 环境 GUI 客户端 `failClosed` 锁死、未启用插件越界运行及日常建项/交接的细微摩擦，确保插件命名空间面向第三方扩展保持正交稳定。

## D046

- **日期**：2026-12-19
- **决策**：面向课题攻关、技术报告与小工具协作补齐低仪式感防呆与数据溯源：`sci-compute` 新增纯标准库 `scripts/provenance.py`（`stamp`/`inspect` 与 `record_provenance()`）按需在 `results/*.json` 写入/核查 `_meta`；`agent-hooks`（`hook_guard.py`）新增 `reference/` 全只读拦截与 `releases/` 只增不改拦截（允许归档新文件，阻断改写、覆写、移动或删除既有冻结文件），并同步更新 `template/AGENTS.md`（B2/B5）与 `template/README.md`。
- **原因**：在不增加日常开发仪式税（不强加 `tests/` 或强制验证命令）的前提下，确保计算基准结果长期可溯源核账，并从运行时防止 AI 误改原始资料或对外冻结定稿。

## D047

- **日期**：2026-12-19
- **决策**：在不改变对外 CLI/API 行为的前提下完成 `awkit/` 可读性重构与开发文档补齐：拆分 `creator.main`、`upgrader.plan_upgrade` 与 `plugin_runtime._validate_contributions` 三个超大函数，将 `scan`/`doctor` 领域逻辑从 `cli.py` 抽离至独立模块 `awkit/diagnostics.py`，以 `AgentsThresholds` 收拢 `check_governance._lint_agents` 的 12 个参数并修复动态加载质检模块的 `sys.modules` 注册，新增 `docs/architecture.md` 并在 `AGENTS.md` `A4` 索引。
- **原因**：降低核心引擎单函数圈复杂度与 `cli.py` 职责耦合，为后续维护与二次开发提供清晰的分层边界与架构文档。

## D048

- **日期**：2026-12-20
- **决策**：优化人机协同精简架构：彻底移除 `AGENTS.local.md` 与 `docs/dev/issues.md` 协议；统一以 `@HUMAN` 替代 `AGENTS.md` `[U]` 并作为全项目代码/文档人类明确介入标记（由 `awkit brief` 自动扫描置顶），在 `template/README.md` 补充 5 行信息落点速查表；新增 `awkit/verify.py` 并在 `awkit run --verify` 支持按模块名称、`--changed` 改动路径匹配与 `--all` 分别验证；精简 `B4` 子 Agent 独立小节并将 `agent-hooks` 明确为非默认按需选装插件。
- **原因**：消除多处台账分散注意力与全量测试耗时痛点，用单一 `@HUMAN` 标记降低人类协作者认知门槛，聚焦轻量高效的人机协同主链路。

## D049 完善 `@HUMAN` 两态流转与 `decisions.md` 固化格式

- **日期**：2026-12-20 ｜ **状态**：生效
- **决策**：为代码/文档中的 `@HUMAN` 批注引入 `@HUMAN[to be reviewed]` 待验收态，并将 `decisions.md` 单条上限放宽至 15 行且固化标准模板。
- **核心约定与边界**：
  - `awkit brief` 分组展示 `[人类待办 @HUMAN]` 与 `[待人类验收 @HUMAN[to be reviewed]]`，并自动跳过 Markdown 已勾选 `- [x]` 项；`AGENTS.md` `A1` 的 `- @HUMAN` 仍保持永久不可变。
  - `template/docs/dev/decisions.md` 固化 3 类状态（`生效` / `已被 DXXX 替代` / `已废弃`）、顶部速查与 HTML 注释示例；`_lint_decisions` 放开 `## D001 简短标题`、剥离 HTML 注释、阻断自替代并对缺 `日期`/`决策` 字段给软告警。
  - `template/AGENTS.md` `B4` 补齐“删除 `tasks/` 前将长期约定沉淀至 `decisions.md`”与“多分支并行进展写各自 `tasks/` 防 `README.md` 冲突”规则。
- **原因与否决方案**：解决 AI 改完批注后既不能删又反复刷屏的闭环缺口，同时在不新增 `spec-*.md` 文件层的前提下承接复杂接口约定与边界说明。

## D050 内置插件步骤模块化、CLI 参数公约与 `SKILL.md` 速查表升级

- **日期**：2026-12-20 ｜ **状态**：生效
- **决策**：将 `report-cn` 与 `sci-compute` 等插件脚本按步骤模块化并统一 CLI 参数公约，在 `SKILL.md` 补全紧凑工具参数速查表。
- **核心约定与边界**：
  - `docx_polish.py` 10 项精修步骤具名化，新增 `--only` / `--skip` / `--list-steps` / `--json`（`tex_to_docx.py` 同步支持 `--polish-only` / `--polish-skip` 透传）；`render_preview.py` 新增 `--pages` 页码范围渲染。
  - 跨脚本统一 `-o / --out`（目录 `-o / --outdir`）与 `--json` 输出（覆盖 `docx_template` / `tex_to_docx` / `docx_polish` / `docx_ooxml` / `latex_to_omml` / `render_preview` / `provenance stamp`），公约写入 `PLUGIN_CONTRACT.md`。
  - `report-cn` / `sci-compute` / `changelog` 的 `SKILL.md` 升级为完整参数速查表（均严守 `≤ 150` 行），让常见小适配通过传参完成，无需频繁 `export` 改源码。
- **原因与否决方案**：消除剥离内置插件后做小适配必须导出大脚本改源码的摩擦，以及跨脚本参数命名不统一、文档隐藏已有参数导致 AI 误猜的问题。

## D051 项目级插件默认参数透传与 `awkit brief` 工具/配置索引

- **日期**：2026-12-20 ｜ **状态**：生效
- **决策**：复用 `.awkit/config.json` 的 `plugins.<id>` 命名空间承载项目级插件工具默认参数，并在 `awkit brief` 中补充紧凑的插件工具调用索引与配置/覆写摘要。
- **核心约定与边界**：
  - `awkit run` 执行插件脚本时自动注入 `AWKIT_PLUGIN_ID` 与 `AWKIT_PLUGIN_CONFIG_JSON`（来自 `.awkit/config.json` `plugins.<id>`），与 `awkit lint` 的插件检查器共享同一配置区块，不新增顶层配置键。
  - 遵循 **CLI 显式参数 > `plugins.<id>` 默认值 > 脚本内置默认值**；首批接入 `report-cn`（`polish_only`/`polish_skip`/`title`/`org`/`date`/`outdir`/`template`/`dpi`/`preview_pages`）与 `sci-compute`（`default_note`），公约同步写入 `PLUGIN_CONTRACT.md` 与对应 `SKILL.md`。
  - `awkit brief` 展示 `[可用插件工具 (awkit run <plugin> <tool>)]` 紧凑索引，并在插件行内标记已生效的 `config` 键与单文件 `override` 计数（JSON 同步输出 `config_keys` 与 `override_count`）。
- **原因与否决方案**：避免项目固定参数反复写进 `AGENTS.md` 或被迫 `export` 整份脚本，同时让新会话 AI 在 `brief` 阶段即掌握可用工具与项目定制态，无需一次性读取全部 `SKILL.md`。

## D052 路径 B 彻底瘦身：模板独立自洽与 `awkit` 回归轻量工具箱

- **日期**：2026-12-22 ｜ **状态**：生效
- **决策**：实施路径 B 解耦重构：使 `template/` 彻底脱离 `awkit` 独立可用，将 `awkit` 收口为 6 项松耦合小工具（`init` / `brief` / `lint` / `plugin` / `docker` / `run`），内置插件精简为 4 个（`report-cn`、`sci-compute`、`remote-docker`、`vscode-devcontainer`）。
- **核心约定与边界**：
  - 移除 `.awkit/manifest.json`、Part B 哈希防篡改锁、`upgrader`/`migrations`/`scan`/`doctor` 与 `hook_bus`/`agent-hooks`/`changelog`/`pre-commit`；`AGENTS.md` 与 `decisions.md` 回归自由编辑。
  - `check_governance.py` 采用 L2 极简门禁（≤ 80 行），仅校验 `.gitignore` 密钥兜底与核心文档断链，移除所有格式/字数/日期/自举检查。
- **原因与否决方案**：消除重型治理引擎带来的版本错配、强耦合与高维护摩擦，让不用 `awkit` 与不用 AI 的协作者都能无门槛使用项目模板。

## D053 模板去除默认 `.docker/`，容器编排改为按需启用（`--docker` / `awkit docker init`）

- **日期**：2026-12-22 ｜ **状态**：生效
- **决策**：将 `.docker/` 容器模板从 `template/.docker/` 迁入 `awkit/docker_base/project_template/`，使 `template/` 与默认 `awkit init` 保持纯本机轻量骨架，容器编排改为按需显式启用（`awkit init --docker` 或后续 `awkit docker init`）。
- **核心约定与边界**：
  - `awkit init` 默认不生成 `.docker/`；传入 `--docker`、`--devcontainer` 或 `--build-image` 时通过 `awkit/docker_images.py:init_project_docker` 生成 `.docker/`、`.docker/.env` 并同步已启用插件。
  - 新增 `awkit docker init` 子命令，支持任何已有项目随时按需生成 `.docker/`（保护已有 `.docker/` 防误覆写，传 `--force` 时保留 `.docker/.env` 用户私有配置）并自动同步已启用插件的 `BASE_IMAGE`、字体卷与依赖清单。
  - 移除 `--no-docker` 遗留开关（按 D036 原则不保留冗余兼容参数），并净化 `template/README.md` 与 `template/AGENTS.md` 中的默认 `.docker/` 引用。
- **原因与否决方案**：不强制不使用 Docker 的项目携带 `.docker/` 文件与说明，同时保留一键启用容器化与多插件协同的完整能力。

## D054 方向 A 模板打磨与 `brief`/`lint` 缺陷修复

- **日期**：2026-12-22 ｜ **状态**：生效
- **决策**：面向个人与小团队科研、工程攻关及技术交付场景打磨 `template/` 与 `awkit` 核心链路，修复全项目 `@HUMAN` 扫描与初始化 `decisions.md` 覆盖缺陷。
- **核心约定与边界**：
  - 模板新增 `.gitattributes` 统一 LF/二进制规则，精简 `.gitignore`（移除 `*.new` 等旧残留）；`AGENTS.md`/`README.md` 补齐 `tests/` 归属、复杂改动先对齐方案、`A3` 节制更新、`.env.example` 与多人 `@HUMAN` 署名提示。
  - `creator.py` 初始化 `decisions.md` 改为保留模板头追加 `D001`；`lint.py` 改为全项目扫描 `@HUMAN`（优先未处理待办、跳 `AGENTS.md`/HTML 注释、报告截断计数）并通用化交接提醒。
  - `check_governance.py` 增加 `reference/` 只读与 `releases/` 只增不改的 Git 工作区轻量只读检查。
- **原因与否决方案**：暂不引入多人大型团队分支/分文件 ADR 仪式税，优先补齐跨平台、测试落位与防误改底线。

## D055 明确单人项目定位，不内置多人团队协作治理

- **日期**：2026-12-22 ｜ **状态**：生效
- **决策**：明确 `agent-workspace-kit` 定位为**单人开发者（个人 + AI）的独立项目模板与轻量工具箱**，不再内置或设计多人团队协作治理机制。
- **核心约定与边界**：
  - 坚持单人视角极简一体化设计（`README.md` 承载当前进展与任务、单文件 `docs/dev/decisions.md`、`AGENTS.md` `A3` 主动沉淀、纯 `@HUMAN` 批注），不为多人并行引入拆分与仪式税。
  - 若项目需要多人协作，由用户自行将本工具与外部协作工具（Git 分支/PR、Issue 看板等）配合使用，本工具不集成多人协作功能。
- **原因与否决方案**：聚焦个人高效开发与低心智负担；否决内置 `--team` 模式或拆分单文件进度/决策架构，后续演进无需再考虑多人协作需求。

## D056 全仓架构审计收口：过期文档清理、`brief` 注释级扫描、`--in-place` 与死代码清理

- **日期**：2026-12-22 ｜ **状态**：生效
- **决策**：清理插件 `SKILL.md` 与 CLI 中残留的 D052/D053 过期指令，修复 `brief` 源码字面量误报与 `.docker/` 同步漂移漏检，补齐单人老项目 `--in-place` 原位接入、根 `requirements.txt` 合并及虚拟环境感知 `awkit run`。
- **核心约定与边界**：
  - `lint.py` 仅从源码注释区提取 `@HUMAN` 批注（跳过字符串字面量与正则）；`check_governance.py` 接入 `check_plugins_sync_status` 告警 `.docker/` 漂移。
  - `awkit init --in-place` 仅补齐缺失模板文件并合并 `enabled_plugins`，不覆写已有文件；`awkit run` 在宿主机优先解析 `.venv` 解释器；Docker 构建自动去重合并根目录 `requirements.txt`。
  - 清理 `common.py`/`plugins.py`/`plugin_runtime.py` 中 D052 裁撤后的无用函数，并将 `plugin deps` 编排逻辑下沉出 `cli.py`。
- **原因与否决方案**：消除过期文档对 AI 的误导、提升既有项目接入与本机/容器切换体验并保持核心引擎精简。

## D057 扶正 L1-L4 单向依赖并完善 `lint`/`brief`/`verify`/`init`/`plugin new`

- **日期**：2026-12-23 ｜ **状态**：生效
- **决策**：消除 `common.py` 对 `plugin_runtime.py` 的反向依赖与死代码，修复 `lint` 损坏插件 fail-open 与 `brief` 退出码/三引号解析，并补齐日常使用高频体验项。
- **核心约定与边界**：
  - `.docker/.env` 探测读写与 `infer_project_name` 下沉至 `common.py`（L1 零同包导入），移除 `discover_installed_plugins`、`skip_log_render`、`sys.modules['lint_checks']` 与失效路径分支，统一 `docker_images.format_bootstrap_guidance()`。
  - `Plugin Contract v1` 新增可选 `contributions.docker.requires_docker` 消除插件名硬编码；`awkit lint` 对损坏/未知插件 fail-closed 并纳入 `docs/*.md` 断链检查。
  - `awkit brief` 退出码对齐 `ok`、支持 `--all-human` 与 Python 三引号屏蔽；`awkit run --verify` 自动注入 `.venv` 到 `PATH`、阻断 `remote-ssh` 误跑 `--docker` 并支持 `--fail-fast`；`awkit init` 支持省略 `--name` 自动推断，`awkit plugin new` 新增 `--with-tool`。
- **原因与否决方案**：守住四层单向 DAG 与 fail-closed 门禁底线，降低老项目接入、自定义插件开发与日常分模块验证的摩擦。

## D058 P0/P1 架构清债：`brief`/`plugin_schema`/`plugin_sync` 拆分、单文件覆写修复与全链路 fail-closed

- **日期**：2026-12-23 ｜ **状态**：生效
- **决策**：拆出 `awkit/brief.py` 与 `awkit/plugin_sdk.py`，将 `plugin_runtime.py` 拆分为 `plugin_schema.py` 与 `plugin_sync.py`（移除冗余 `resolve_docker_bootstrap_plan` 与 `lint_checks` 重导出），彻底解除 L3 `plugins.py` ↔ `docker_images.py` 横向耦合，并修复多处单文件覆写与 fail-closed 盲区。
- **核心约定与边界**：
  - `read_project_config(..., strict=True)` 默认 fail-closed，损坏 `.awkit/config.json` 时 `brief`/`lint`/`remove_plugin`/`init --in-place`/`run` 均明确报错退出而不覆写原文件；`docker_images.py` 对损坏本地插件 fail-closed 并支持 `override_context` 合并构建。
  - `report-cn` 检查器改为经 `_plugin_import_scope`（`ov_checks > ov_scripts > checks > scripts`）导入 `_doc_common` 与 `docx_ooxml`，修复单文件覆写失效与崩溃；`check_governance.py` 递归校验 `docs/` 子目录断链、剥离 HTML 注释并拦截 `releases/`/`reference/` 重命名移出；`brief.py` 移除 `--agents` 死参数并修复 Rust 生命周期引号误吞。
  - `awkit run` 仅在进入工具参数前解析 `--dest`，`verify.py` 统一使用 `[FAIL]` 前缀，JSON 失败统一含 `ok: false` 与 `error` 字段。
- **原因与否决方案**：消除上帝模块、双实现漂移与静默吞错隐患，为后续功能扩展提供清晰、可测试的四层单向架构底座。

## D059 第二轮 P0/P1 架构清债：覆写导入链修复、配置分界、统一 Git/Schema 原语与模块拆分

- **日期**：2026-12-23 ｜ **状态**：生效
- **决策**：修复 `awkit run` 单文件覆写导入链与 `export plugin.json` 漏洞，统一 L1 `collect_git_status` / `validate_project_config` 与全链路 `requires_kit` 校验，收口 `options` vs `plugins.<id>` 配置边界，支持 `base_from` 线性镜像链，并拆出 `wheel_builder.py` 与 `plugin_scaffold.py`。
- **核心约定与边界**：
  - `run_plugin_tool` 注入 `PYTHONSAFEPATH=1` 与 `ov_scripts > builtin_scripts > pkg_parent` `PYTHONPATH`，脚本回退改用 `sys.path.append`；`export_plugin_file` 禁止导出 `plugin.json`。
  - `.awkit/config.json` 经 `validate_project_config` 校验未知键与字段类型；`options` 专管 `lint`、`plugins.<id>` 专管 `run`（不再交叉覆盖）；`discover_active_plugins` 默认校验 `kit_version` 且 `lint --config`/参数注册冲突/本地抢注均 fail-closed。
  - 清理 `empty_fonts_dir` 死字段，同插件禁止重复工具 stem；`docker init --force` 保留 `.docker/requirements.txt`、`apt-packages.txt` 及 `Dockerfile` 自定义安装区。
- **原因与否决方案**：消除契约静默放行、单文件覆写失效、配置命名空间混杂及重复 Git 状态解析，保持四层单向 DAG 清晰与可扩展性。

## D060 插件脚本契约统一、全 CLI `--json` 补齐、测试分片提速与暂缓项沉淀

- **日期**：2026-12-23 ｜ **状态**：生效
- **决策**：增强 `plugin_sdk.resolve_option` 并收口插件脚本样板，修复 `tex_to_docx.py --json` 污染与结构化报错，对齐 `remote_docker.py`（`--dest`/`-o`/`--json`）及全部 `awkit plugin`/`docker init` `--json` 信封，收紧代码注释 `@HUMAN` 匹配，引入容器依赖主版本上限与测试分片并发提速；将 `awkit diff` 与 `verify --changed [ref]` 记入 `README.md` 后续演进候选暂缓实施。
- **核心约定与边界**：
  - `tex_to_docx.py --json` 禁止向 stdout 打印 `[INFO]`/`[FAIL]` 文本，统一输出 `{ok, ...}` JSON；`remote_docker.py` 兼容 `--root`/`--dest` 与 `-o`/`--out` 并全子命令支持 `--json`。
  - `awkit brief` 代码注释匹配收紧为注释起首 `@HUMAN` 或带 `:`/`：`/`(`/ `[` 标记，避免说明性提及误报；`tests/test_template.py -j` 按分片批量执行子进程。
  - 三份容器 `requirements*.txt` 增加温和主版本上限防止跨大版本漂移。
- **原因与否决方案**：消除插件工具与主 CLI 的接口割裂与 JSON 污染、减少回归耗时并预防镜像重建漂移；`awkit diff` 与 `verify --changed [ref]` 暂缓以保持当前核心功能克制。

## D061 插件体验与契约收口：`.awkit/PLUGINS.md`、`init_files`、精简 `plugin` 至 6 子命令并移除 `--skills`

- **日期**：2026-12-24 ｜ **状态**：生效
- **决策**：采用路线 B 在 `.awkit/PLUGINS.md` 自动生成只读插件能力索引（顶部声明禁手改及与 `awkit` 命令替代关系，无插件自动删除并纳入 `lint` 漂移检测）；将能力卡片合并进单一 `awkit plugin show <id>`（支持 `--summary` / `--json` / `--list` / `<file>`），`plugin list` 按领域能力与容器辅助分类并附能力标签；`workspace_seeds` 更名 `init_files` 并拍平 `plugins/report-cn/技术报告写作与自检规范.md`；彻底移除 `--skills` / `.agents/skills/`、`export`、`validate`、`new` 及 `awkit/plugin_scaffold.py`，`deps` 更名为 `requirements`。
- **核心约定与边界**：
  - `awkit plugin` 收敛为 6 项子命令：日常 `list / show / add / remove` 与环境同步 `sync / requirements`（单文件覆写运行时机制完整保留，改由 `show <id> <file>` 查看原文后直接写入 `.awkit/plugins/<id>/<file>`）。
  - `template/AGENTS.md` 与 `template/README.md` 仅用纯反引号提及可选 `.awkit/PLUGINS.md`，严禁写相对 Markdown 链接以免无插件项目触发断链。
  - 保持 `awkit run <plugin> <tool>` 显式双参不变（否决单工具省略 `<tool>` 简写与单独保留 `plugin info`）。
- **原因与否决方案**：消除插件能力分散、命名晦涩与低频子命令噪音，在不污染根目录文档的前提下让用户与 AI 一眼掌握已启用插件功能。

## D062 收敛 `report-cn` 质检红线与告警噪音：清除历史私货、风格降级与可选开关

- **日期**：2026-12-24 ｜ **状态**：生效
- **决策**：按“FAIL 只拦客观故障、WARN 仅报高置信度嫌疑、个人偏好与启发式规则默认关闭或降级”原则收敛 `report-cn` 检查项，保持 `governance`、`devcontainer`、`verify` 与客观故障硬拦截不动。
- **核心约定与边界**：
  - 清除历史补丁 `ISOLATED_YANJIU_RE`，清洗 `general.json`（移除学科/修稿痕迹词，保留跨领域 AI 套话与 `本研究`），移除 DOCX 表格空单元格 WARN 与 PPTX 非整数字号 WARN，`pptx_min_font_pt` 默认放宽至 `10.0`。
  - TeX 独生子四级标题、小节标题含括号、图表题注含中文括号、Unicode `×`、中文正文 `---` 降级为 WARN；保留 `''`/`verbatim`/科学计数法/`\!`/缺图/断链等硬拦截；DOCX 重复编号检查泛化至 `heading 1`–`heading 4`。
  - `check_results_freshness` 与文风节奏检查 `check_prose_style`（>350 字/括号堆砌）改为默认关闭（`false`），统一在 `.awkit/config.json` 的 `options` 按需开启；日常 `.docx` 质检统一推荐 `awkit lint --docx`。
- **原因与否决方案**：消除跨项目误报、Git 检出重置 `mtime` 假告警与五号字 `10.5pt`/表格留空等噪音，同时保留需要严格终稿审校时一键开启的能力。

## D063 架构 A 重构：纯化 `awkit check`、精简插件契约至 3 扩展点与极简 `config.json`

- **日期**：2026-12-24 ｜ **状态**：生效
- **决策**：彻底分离“核心工作区底线治理”、“插件领域工具”与“项目验证”：`awkit lint` 更名纯化为 `awkit check`；插件契约取消 `checks` 扩展点（仅留 `tools`/`docker`/`init_files`）；`.awkit/config.json` 收口为 `plugins` 与 `verify` 两键（移除 `enabled`/`disabled`/`targets`/`options`、`plugins.<id>` 隐式工具参数透传及 `verify` 的 `paths`/`--changed`）。
- **核心约定与边界**：
  - 删除 `awkit/lint.py`、`awkit/lint_checks/` 与 `plugins/vscode-devcontainer/checks/`；新增 `awkit/check.py` 固定校验配置/插件契约、密钥兜底、文档断链、`reference/`/`releases/` 保护与同步漂移；Dev Container 缺失本机覆写告警并入 `awkit brief`。
  - `report-cn` 文档检查重构为独立工具 `awkit run report-cn check`（支持纯 CLI 参数与显式 `--config <json>`，禁止顶层 `files`，取消 `.txt` 规则协议与隐藏配置目录）。
  - `awkit run --verify` 仅保留按显式名称与 `--all` 运行（移除 `paths` 与 `--changed` 演进候选）；所有插件工具回归纯 CLI 显式传参。
- **原因与否决方案**：消除核心与插件的双向耦合、隐式参数黑箱及 `paths` 漏配静默跳过风险；否决新增 `.awkit/configs/`、保留 `checks` 扩展点与 `verify --changed [ref]`。

## D064 收口精简：`verify` 并入 `awkit check`、`[HUMAN]` 回归重点标注并清理 `tasks/` 与低频入口

- **日期**：2026-12-24 ｜ **状态**：生效
- **决策**：将 `awkit run --verify` 合并进 `awkit check`（`.awkit/config.json` 键名同步为 `checks`，移除 `awkit/verify.py`）；`awkit run` 回归纯插件工具调度；彻底移除 `docs/dev/tasks/`、`handoff_reminder` 与 `awkit docker show`；`@HUMAN` 回归初衷为 `[HUMAN]`（仅作协作文档重点/红线标注，删去 `[to be reviewed]` 状态机与多语言代码词法解析器）。
- **核心约定与边界**：
  - `awkit check` 默认仅跑 5 项工作区底线，传 `--list` / `<name>` / `--all` 时读取 `common.list_check_specs()` 调度 `checks` 项目验证。
  - `awkit brief` 仅轻量扫描 `AGENTS.md`、`README.md` 与 `docs/**/*.md`（排除 `decisions.md`、HTML 注释与反引号内容）中的 `[HUMAN]` 条目并置顶展示。
  - `report-cn` 将样式模板校验并入 `docx_template --check`，`docx_ooxml.py` 退回纯内部库（对外工具 7 → 6）并消除 `check_docx.py` 重复表；清理 `awkit/plugins.py` 历史别名重导出垫片。
- **原因与否决方案**：消除 `verify` 与 `check` 概念重叠、`brief.py` 词法状态机重度维护负担及 `@HUMAN` 工单化跑偏；否决将 `verify` 拆成第 7 个一级命令或保留代码批注工单流转。

## D065 移除 `remote-docker` 插件并清理内核 `remote-ssh` 耦合

- **日期**：2026-12-24 ｜ **状态**：生效
- **决策**：删除内置插件 `plugins/remote-docker/`，并清理 `awkit/{common,brief,check,docker_images}.py` 中的 `DOCKER_TARGET=remote-ssh`、`REMOTE_SSH_*` 模板字段与特判分支，内置插件收敛为 3 个（`report-cn`、`sci-compute`、`vscode-devcontainer`）。
- **原因与否决方案**：IDE/Antigravity 已原生支持 Remote-SSH 直接打开远程工作区同机协作，消除本机控制桩半截桥接及反向污染通用 `.docker/.env` 模板与内核模块的耦合。

## D066 插件契约彻底去 Docker 化、统一 `requirements` 体检与并列预置镜像匹配

- **日期**：2026-12-24 ｜ **状态**：生效
- **决策**：从插件契约彻底移除 `contributions.docker`、`requires_kit`、`requires_docker` 与 `activation` 嵌套，统一为 3 项环境无关扩展点（`tools`/`requirements`/`init_files`）并执行严格白名单键校验；将共享基础镜像收编至 `awkit/docker_base/catalog.json`（并列无互相依赖的 `base` 与 `report`，各自 `*.apt.txt` 为构建与匹配单一真源），删除 `awkit/wheel_builder.py` 与 `plugins/report-cn/docker/`，`.docker/compose.yml` 采用静态只读字体挂载（方式 B）。
- **核心约定与边界**：
  - `requirements` 统一承载 `python`（`requirements.txt`）、`apt`（`apt-packages.txt`）与 `commands`（本机 `shutil.which` 体检）；`awkit plugin requirements` 同时输出本机命令与 Python 包安装状态。
  - `awkit plugin sync` 对启用插件 `apt` 并集在 `catalog.json` 中选出交集最大（同分最轻）的 1 张基础镜像，仅将差量写入 `.docker/apt-packages.txt`。
- **原因与否决方案**：实现插件环境声明与运行载体（本机 vs Docker）完全解耦、避免跨项目重复构建大镜像与多插件 `base_from` 冲突；否决多容器拆分及自造抽象能力 ID / `provides` 词表。

## D067 容器内零安装 `awkit`、新增 `awkit run --docker` 与 `render_preview` 跨平台兼容

- **日期**：2026-12-24 ｜ **状态**：生效
- **决策**：明确容器内不预装 `awkit`，新增宿主机 `awkit run <plugin> <tool> --docker`（与 `awkit check --docker` 对称）：本地插件直连 `/workspace/.awkit/plugins/<id>/` 执行，内置插件于 `.awkit/tmp/` 临时暂存合并单文件覆写副本并由 `docker compose exec -T box python` 执行后自动清理；同步修复 `render_preview.py` 优先探测 `soffice` 再回退 `libreoffice`。
- **原因与否决方案**：避免宿主机与容器双端 `awkit` 版本漂移及重新引入离线打包复杂度，同时打通 Docker 模式下调用 `report-cn` 等重工具链的最后一公里。
