# `awkit` 架构升级与改造清单（方案 A1）

> 本专题记录 `D036` 确定的架构改造目标与待办清单，供后续分步执行与验收。

## 1. 核心原则（最高优先级）

- **完全不考虑向后兼容性**：当前模板体系仍处于早期探索与快速迭代阶段，升级与重构期间**无需保留任何旧版兼容逻辑、旧标号回退（如旧 `Part A` 在前/`B4`/`B5` 兼容）、迁移垫片（`legacy_replace` 等）或旧版升级测试用例**，可直接破坏性重构与清理，保持代码极简。
- **保护边界**：不修改或删除 `.github/modernize/`。

## 2. 已完成（仅 `template/` 草案，尚未同步引擎）

- [x] `template/AGENTS.md`：重构为 `Part A · 本项目 AI 操作规范 ✏️`（`A1`–`A4` 置顶）+ `<!-- KIT:PART-B BEGIN/END -->` `Part B · 通用规则 🔒`（`B1`–`B5` 在后）；剥离重复 Docker/远程细节，`B5` 收敛为 4 行环境无关边界；统一改用 `awkit` CLI 命令。
- [x] `template/README.md`：聚焦项目概况、当前进展（含交接）、未来规划与当前任务、环境要求与逻辑命令，保留 `.docker/README.md` 指针。
- [x] 删除 `template/ai_docs/WORKSPACE.md`，新增极简 `template/.docker/README.md`（仅 Docker 模式存在）。
- [x] `template/ai_src/TOOLS.md`：受管区改为 `awkit` CLI 速查表。
- [x] `template/.docker/Dockerfile`：末层新增将 `awkit` 安装至独立 `/opt/awkit`（`--system-site-packages` + 软链 `/usr/local/bin/awkit`，支持 `ARG AWKIT_SPEC=""` 跳过）。
- [x] 目录结构收拢（`D037`）：`template/` 取消 `ai_docs/` 与 `.ai-tmp/`，收拢为 `.awkit/`（`config.json`、`scripts/TOOLS.md`、`plugins/`、`tasks/`、`tmp/`）+ `docs/dev/decisions.md`；移除默认 `reference/`、`deliverables/`、`topics/` 与 `archive/`，并同步更新 `.gitignore` 与 `.docker/` 白名单/挂载注释。
- [x] 插件混合模式与平铺 `.docker/` 模板草案（`D038`）：`.awkit/config.json` 新增 `enabled_plugins`，`.docker/requirements.txt` 与 `.docker/apt-packages.txt` 新增 `# KIT:PLUGINS` 受管区，`.docker/compose.yml` 移除 `base-image` 与 `include:` 改用 `# KIT:PLUGINS-SERVICES`，精简 `Dockerfile` / `Dockerfile.dockerignore` / `.docker/README.md` / `template/README.md` / `template/AGENTS.md` / `TOOLS.md`（注：`template/.docker/base/` 与 `template/ai_src/*.py` 暂留待后续迁入 `awkit/`）。
- [x] `AGENTS.md` 去重、`TOOLS.md` 移除与 `.gitignore` 清理（`D039`）：去除 `A1`/`A2` 与 `B5` 重复、清空 `A3` 占位条目、五类所有权简化为三类；删除 `template/.awkit/scripts/TOOLS.md` 改留 `.gitkeep`；`.gitignore` 保留全家桶并移除旧 `compose*.yml` 残留。
- 注：`template/ai_src/*.py` 暂留原位，待下方第 1 项迁入 `awkit/` 时统一移除。

## 3. 待办改造清单

### 3.1 治理与钩子引擎迁入 `awkit/`
- [ ] 将 `template/ai_src/lint.py`、`hook_bus.py`、`hook_utils.py`、`lint_checks/_plugin_runtime.py`、`lint_checks/check_governance.py` 迁入 `awkit/` 包内（如 `awkit/lint.py`、`awkit/hook_bus.py` 等）。
- [ ] 在 `awkit/cli.py` 新增统一子命令：`awkit brief`、`awkit tools`、`awkit lint`、`awkit hook`（与已有 `awkit plugin sync` / `doctor` / `init` / `upgrade` / `check` / `scan` 汇合）。
- [ ] 删除 `template/ai_src/lint.py`、`hook_bus.py`、`hook_utils.py` 及 `template/ai_src/lint_checks/` 内置引擎脚本（`template/ai_src/` 仅保留 `TOOLS.md` 及项目自建脚本空间）。
- [ ] 清理 `awkit/common.py` 中 `BASE_MANAGED_FILES`：移除 `ai_src/*.py` 与 `ai_docs/WORKSPACE.md`，视需要纳入 `.docker/README.md`（Docker 模式）。

### 3.2 适配 `Part A`（项目）/ `Part B`（受管通用 `KIT:PART-B`）新结构
- [ ] 更新 `awkit/common.py`、`awkit/upgrader.py`、`awkit/upgrade_support.py`、`awkit/creator.py`：受管标记从 `KIT:PART-A` 切换为 `KIT:PART-B`（`part_b` 清单字段），删除旧版 `Part A` 在前布局与 `legacy_replace` 等历史兼容代码。
- [ ] 更新治理检查器（原 `check_governance.py`）：按 `Part A`（`A1`–`A4`，`a3_max_items` / `a4_max_rows`）+ `KIT:PART-B`（`B1`–`B5`）校验，删除旧标号回退与 `WORKSPACE.md` 检查，更新 `template/ai_docs/lint_config.json`。

### 3.3 容器内 `awkit` 与版本漂移防护
- [ ] 在 `awkit` 运行命令（`brief` / `lint` / `tools` 等）中比对当前 `awkit` 版本与项目 `ai_docs/.kit-manifest.json` 的 `kit_version`：若本地 `awkit` 版本低于项目基线，直接明确提示升级（或重建容器镜像）。
- [ ] 在 `awkit`（`plugin sync` / `doctor` 等）中检测容器运行态（如 `/.dockerenv`）：容器内自动跳过宿主机 `HOST_FONTS_DIR`、`HOST_UID` 与 `docker image inspect` 探测，避免误写 `.docker/.env` 或误告警。
- [ ] 核查 `template/.docker/compose.yml` 与 `Dockerfile` 构建参数传递（如 `PIP_INDEX_URL` / `AWKIT_SPEC`）。

### 3.4 内置插件与契约同步
- [ ] 更新 `plugins/agent-hooks/`：将保护目标切换为 `KIT:PART-B` 与 `Part B`（删除旧 `PART-A` 逻辑），移除已删除的 `ai_docs/WORKSPACE.md` 与 `ai_src/*.py` 保护项；`seed/` 中的 Claude / Cursor 客户端接线模板改调 `awkit hook ...`；递增插件版本。
- [ ] 巡检其余内置插件（`changelog`、`report-cn`、`sci-compute`、`remote-docker`、`vscode-devcontainer`）与 `PLUGIN_CONTRACT.md`，将 `python ai_src/lint.py ...`、`Part A` 等旧引用统一更新为 `awkit` 命令与 `Part B`。

### 3.5 管理项目自举、文档与测试收口
- [ ] 清理管理项目根目录下冗余的 `ai_docs/WORKSPACE.md` 与 `ai_src/*.py`（保留 `ai_src/TOOLS.md`），同步外层 `AGENTS.md`（Part A 置顶 / Part B 在后）、`README.md` 与 `ai_docs/topics/specification-模板维护与联动矩阵.md`。
- [ ] 同步更新 `tests/` 回归测试：移除旧版兼容性/迁移测试，按新 `awkit` CLI 与 `Part A` / `Part B` 结构精简重写断言并跑通全套验收。
- [ ] 按需更新 `pyproject.toml` 版本号并记录外层 `changelog`。

### 3.6 目录结构收拢（`D037`）
- [ ] 更新 `awkit/common.py` 与 `creator.py`：`STANDARD_DIRS` 改为 `src`、`docs`、`docs/dev`、`.awkit/{plugins,scripts,tasks,tmp}`；`MANIFEST_REL` 改为 `.awkit/manifest.json`，`config.json` 改为 `.awkit/config.json`，`PROJECT_PLUGINS_REL` 改为 `.awkit/plugins`，decisions 路径改为 `docs/dev/decisions.md`。
- [ ] 更新内置插件（如 `report-cn` 种子迁至 `docs/dev/`、`changelog` 迁至 `.awkit/`、`agent-hooks` 保护路径与任务检查更新）。

### 3.7 插件混合模式与 Docker 共享地基（`D038`）
- [ ] 内置插件留在 `awkit` 包内，通过 `.awkit/config.json` 的 `enabled_plugins` 启用；自定义 Drop-in 保留 `.awkit/plugins/`；移除内置插件整包拷贝、`sha256_dir` 摘要与升级冲突代码。
- [ ] 新增 `awkit plugin show <id> [file]` 按需输出 `SKILL.md`/附带规范，`awkit run <plugin> <tool>` 调度内置/自定义插件脚本；`awkit brief` 列出已启用插件摘要并兼容扫描手写 `.agents/skills/`；`awkit plugin sync` 默认不生成 `.agents/skills/`（保留可选 `--skills`）。
- [ ] 支持插件资源单文件覆写（项目 `.awkit/plugins/<id>/` 下同名文件优先，缺失回退 `awkit` 包内默认），新增 `awkit plugin export <id> <file>` 一键导出；`report-cn` 配置支持 `extra_banned_file` 外挂词表（与已有 `allowed_terms`/`banned_terms` 配合）。
- [ ] `awkit plugin sync` 将插件依赖合并至 `.docker/requirements.txt` 与 `.docker/apt-packages.txt` 的 `# KIT:PLUGINS BEGIN/END` 区块，并更新 `.docker/compose.yml`（`# KIT:PLUGINS-SERVICES` / `BASE_IMAGE` / `VOLUMES`）；移除 `report-cn` 的 `compose.plugin.yml`。
- [ ] 将 `template/.docker/base/` 迁入 `awkit/`，新增 `awkit docker build-image [base|<plugin>] [--dest] [--all] [--rebuild] [--no-cache] [--dry-run]`、`list-images`、`show-image [name]`；支持从内置及 `.awkit/plugins/` 的 `contributions.docker`（`base_image`、`base_from`、`base_dockerfile`、`base_context`）拓扑排序构建；`init` / `plugin add` / `plugin sync` / `doctor` 缺镜像时输出一键构建提示（可选 `--build-image`）。
- [ ] 在容器内（`/.dockerenv`）执行 `awkit docker build-image` 时直接拦截并提示在宿主机运行。

### 3.8 精简 `AGENTS.md` 与移除 `TOOLS.md` 受管逻辑（`D039`）
- [ ] 删除 `awkit/common.py`、`upgrader.py`、`upgrade_support.py`、`check_governance.py` 中的 `TOOLS_MANAGED_RE` / `extract_tools_managed` / `tools_mode` / `TOOLS.md.new` 升级与校验代码。
- [ ] 治理检查 `_is_raw_template` 改为仅检查 `{{KIT_VERSION}}`（因 `template/AGENTS.md` 已清空默认日期条目）。
- [ ] 更新 `tests/test_governance.py` 中 `五类文件所有权` → `三类文件所有权` 及 `TOOLS.md` 相关断言。
