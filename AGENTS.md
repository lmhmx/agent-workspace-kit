# 0. 阅读须知

> **模板基线** 🔒：`v0.1.1`

1. **新会话或切换任务阶段**开始前，先阅读 [README.md](README.md) 掌握项目概况、当前进展与任务规划，再完整阅读本文档（重点看 [Part B](#part-b--本项目-ai-操作规范-)）。
2. **优先级**：用户当次明确指令 > A3 安全红线（不可被 Part B 覆盖） > Part B 中带 `[U]` 的用户条目 > Part A 通用规则 > Part B 其他条目 > 工具默认行为；冲突时按优先级执行并在回复中指出。
3. **权限标记**：`🔒` 只读（AI 不得修改，仅可建议）；`✏️` 可维护（按 [A4](#a4-协作与交接流程) 主动更新）；`[U]` 用户条目（AI 不得删改，仅可建议）。
4. **开工必检（高优先级）**：新会话或切换任务阶段时在宿主机运行 `python ai_src/lint.py --brief`；若当前执行者是由父 AI 派发的子 Agent，严禁改写治理文档与 `README.md`。

---
# Part B · 本项目 AI 操作规范 ✏️

> **[U] 人类定制规则入口**：增加项目长期约定或覆写 Part A（A3 红线除外），直接在 **B1** 新增 `- [U] 你的规则`；AI 禁删改、免日期/字数告警，升级永久保留。

## B1. 项目约定与人类规则
- [U] 专名区分：本仓库自身（外层维护体系、`scripts/`、`tests/`、`ai_docs/` 及根自举副本）统一称**管理项目**；内层被维护与派生的 `template/` 与 `plugins/` 体系统一称**模板项目**，对话与文档中须严格区分，避免混淆。
- [U] 维护者视角：本仓库允许 AI 按指令修改 `template/`（含 `template/AGENTS.md` Part A）与 `plugins/`；根目录 `ai_src/`、`ai_plugins/` 与根 `AGENTS.md` Part A 为自举受管副本，改源后经 `awkit upgrade --dest . --allow-dirty` 同步。
- [U] 不污染载荷与保护目录：外层说明、决策、日志与测试严禁写入 `template/` 或 `plugins/`；不要修改或删除 `.github/modernize/`。
- [U] 架构联动与四层独立版本：修改核心组件前必核查专题 [specification-模板维护与联动矩阵.md](ai_docs/topics/specification-模板维护与联动矩阵.md)；模板版本唯一真源在 `pyproject.toml`，插件/契约/镜像 `:1` 各自独立演进。
- [U] 暂不考虑向后兼容性：当前仍处于早期架构探索期，模板与 `awkit` 升级改造完全无需保留旧版兼容逻辑、旧标号回退或迁移垫片，可直接破坏性重构与清理。

## B2. 运行环境与常用命令
- **执行环境**：纯 Python 3.11+ 本机模式（`--no-docker`，无 `.docker/`），核心引擎与全部回归测试零第三方依赖；已安装自举插件 `changelog` 与 `agent-hooks`。
- **常用命令**：
  - 开工快照与双基线体检：`python ai_src/lint.py --brief` | `python ai_src/lint.py` | `python template/ai_src/lint.py`
  - 回归测试与插件列表：`python tests/test_template.py -v` | `python -m awkit plugin list`
  - 自举同步与健康诊断：`python -m awkit check --dest .` | `python -m awkit upgrade --dest . --allow-dirty` | `python -m awkit doctor --dest .`
  - 外层日志记账与校验：`python ai_plugins/changelog/scripts/log_tool.py add --tool <工具名> -l <M|C> -a <action> -t <tag1,tag2> -m "<摘要>"` | `python ai_plugins/changelog/scripts/log_tool.py validate`

## B3. 注意事项与已知坑（≤ 8 条，根治了即删）
- 改 `template/` 或内置插件后须跑 `awkit upgrade --dest . --allow-dirty` 同步自举副本，防 `awkit check` 报漂移（2026-12-12）。

## B4. 资料与专题路由（唯一单跳入口，≤ 12 条）
| 什么时候读 | 文件 |
|---|---|
| 查看项目总览、当前进展、未来规划与 `awkit` 用法 | [README.md](README.md) |
| 查看工作区运维与 `awkit` 协作速查（自举副本） | [WORKSPACE.md](ai_docs/WORKSPACE.md) |
| 修改模板核心组件前核查架构联动矩阵与三层解耦细则 | [specification-模板维护与联动矩阵.md](ai_docs/topics/specification-模板维护与联动矩阵.md) |
| 查看待执行的 `awkit` 架构升级与改造清单（方案 A1） | [task-awkit架构升级与改造.md](ai_docs/topics/task-awkit架构升级与改造.md) |
| 查找本仓库底座与已安装插件脚本（或运行 `lint.py --tools`） | [TOOLS.md](ai_src/TOOLS.md) |
| 查看或追加模板演进关键决策 | [decisions.md](ai_docs/decisions.md) |
| 调整本仓库质检开关与 `nested_agents_skip_dirs` | [lint_config.json](ai_docs/lint_config.json) |
| 开发或审计 Plugin Contract v1 插件契约 | [PLUGIN_CONTRACT.md](PLUGIN_CONTRACT.md) |
| 查阅模板演进变更日志（自动视图） | [changelog.md](ai_docs/changelog.md) |
| 编辑内层通用底座规范载荷 | [template/AGENTS.md](template/AGENTS.md) |

---
<!-- KIT:PART-A BEGIN -->
# Part A · 通用规则 🔒
## A1. 修改边界、验证契约与文风门禁

- **范围与修改契约**
  - 小步修改、不做无关顺手优化，不擅自重命名或升级依赖；文本文件就地修改不派生副本。
  - 任务授权内可逆操作直接执行；涉及删用户文件/大段内容、改公共接口/数据结构/数据库、新增依赖或重大歧义时先确认。
  - 严守合同、任务书、外部大纲、专名与实测数据等刚性基准。
- **验证与止损契约**
  - 退出码为 0 不等于正确：代码须跑测试/lint，产物须做断言或抽检；同一方案失败 2 次即换思路或求助。
  - 汇报须区分已验证与未验证项，不编造路径、数值或结果，引用给出路径（必要时带行号）。
- **对外文风门禁**
  - 正式对外报告/文档去 AI 化（采用行业习惯用语，直陈事实与定量结果，禁翻译腔、网红词、机械导读与自评小结）。

## A2. 文件归属与参考文档管理
所有 AI 生成内容放约定位置，且**文件名与路径严格区分大小写**：

| 类型 | 位置 | 规则 |
|---|---|---|
| 项目门面与规划 | `README.md` | 项目概况、当前进展、未来规划与当前任务（人 & AI 共读；概况与规划由人类主导） |
| 工作区运维手册 | `ai_docs/WORKSPACE.md` | 🔒 模板受管工作区速查（`awkit` / Docker / 插件 / 五类所有权说明） |
| 容器编排与环境 | `.docker/` | `compose.yml` / `Dockerfile` / `requirements.txt` / `apt-packages.txt`，🔒 变更前须征得同意 |
| 正式代码 / 文档 / 交付 | `src/`、`docs/`、`deliverables/` | 核心代码、正式文档与当前交付件（外部原始资料放 `reference/` 只读） |
| AI 辅助 / 中间脚本 | `ai_src/` | AI 生成的工具/构建/质检脚本（不混入 `src/`，也不放 `.ai-tmp/`） |
| 可选扩展插件 | `ai_plugins/<id>/` | 🔒 自包含只读插件；禁止预读全部插件内容，仅在 `.agents/skills/` 或 `lint.py --brief` 触发时按需读 `ai_plugins/<id>/SKILL.md` |
| 决策记录 | `ai_docs/decisions.md` | 追加式，每条 ≤ 5 行，编号 `D001`… |
| 专题活文档 | `ai_docs/topics/<prefix>-<主题>.md` | 完整前缀：`reference-`（外部留档只读）、`specification-`（长期规范）、`task-`（阶段清单，完成后移入 `archive/`） |
| 报告 / 分析 | 默认直接在对话回复 | 要求保存时放 `ai_docs/reports/YYYYMMDD-HHMMSS-主题.md` |
| 临时输出 / 草稿 | `.ai-tmp/` | 运行中间产物与草稿，可随时清空 |

- **五类文件所有权**（详见 `ai_docs/WORKSPACE.md` 与 `ai_docs/.kit-manifest.json`）：
  - **模板受管 🔒**：`AGENTS.md` Part A、`ai_docs/WORKSPACE.md`、治理引擎、钩子总线、容器底座及内置 `ai_plugins/`。
  - **项目自有 ✏️**：`README.md`、`src/`、`docs/`、`AGENTS.md` Part B、`decisions.md`、自建 `lint_checks/check_*.py`、`TOOLS.md` 自定义区、本地 `ai_plugins/`。
  - **种子文件**：`README.md`、`lint_config.json` 与插件种子，初始化后移交项目。
  - **机器生成 / 本机私有**：`.kit-manifest.json`、`.agents/skills/` 存根由脚本维护禁手改；`.docker/.env`、`compose.override.yml`、`AGENTS.local.md` 不入库。
- **不重复写与洁净**
  - 项目进展与规划写 `README.md`，操作规范写 `AGENTS.md` Part B，长细则写唯一专题并在 `B4` 索引，其余只留链接。
  - 不在根目录新建 `SUMMARY.md`、`notes.txt`、`test_xxx.py`；重要非文本参考资料首次解析后留档 `ai_docs/topics/reference-<主题>.md`（注明源文件路径、版本/日期与解析日期）并在 `B4` 索引。

## A3. 安全红线与 Git 规范
- **安全红线**
  - 不读取、输出或提交任何密钥、令牌与密码（`.env` 仅引变量名）。
  - 未经明确同意不执行 `git push --force`、`git reset --hard`、删分支、`rm -rf`、生产环境或数据库删改；未经明确要求不修改 CI/CD、部署、权限及容器编排与挂载权限。
- **Git 规范**
  - 未经要求不自动 `commit / push`；提交信息采用 `<type>(<scope>): <描述>`，`type ∈ feat / fix / refactor / docs / test / chore`。

## A4. 协作与交接流程
`README.md`（项目现状与规划）、本文件（AI 规范）与 `ai_docs/`（决策与专题）共同构成跨工具共享记忆。

### 父 AI 与子 Agent 汇聚规范（对外单一出口）
- 无论父 AI 内部派发多少子 Agent，治理写口对外唯一；子 Agent 严禁改写 `README.md`、`AGENTS.md` 或 `ai_docs/`，仅返回改动清单、验证输出与建议决策，由父 AI 统一验收与更新。

### 常规开工、收工与文档自维护
- **开工**：新会话或切换任务阶段时先读 `README.md`（了解项目概况、当前进展与聚焦任务）与本文件，并在宿主机运行 `python ai_src/lint.py --brief`；按需通过 `--brief` 插件路由或 `python ai_src/lint.py --tools` 定位插件与工具。
- **收工（按粒度触发）**：产生实质变更或阶段推进时，**覆盖更新 `README.md` 的「当前进展」**（当前阶段、最近完成与验证结论、当前有效交付件、阻塞/待决）；**微小改动**（错别字、注释、纯问答或只读排查等不改变程序行为与交付产物的操作）无需更新。
- **`README.md` 写边界**：`README.md` 中的「项目概况」与「未来规划与当前任务」由人类主导，AI 可提建议或按明确指令勾选已完成项，不得擅自改写项目目标、优先级或删除未完成项。
- **尊重决策与更新时机**：
  - 不擅自推翻 `ai_docs/decisions.md`（变更须先同意并追加新编号标注“已被 DXXX 替代”）。
  - 约定/专名红线更新 `B1`，环境/命令变化更新 `B2`，踩坑 ≥ 2 次更新 `B3`，关键决策写入 `decisions.md`。
- **容量与格式**：
  - 改写优先于追加；`B1`/`B3` 单条 `- 内容（YYYY-MM-DD）` ≤ 120 字；`[U]` 条目 AI 不得删改；仅改 `✏️` 区块。
  - `AGENTS.md` 全文 ≤ 240 行（Part B ≤ 120 行）；已根治的坑与已完结待办收工时主动移除；子目录局部 `**/AGENTS.md` 须 ≤ 80 行且不得重复 `# Part A` / 全局根目录章节。

## A5. 执行环境与容器沙箱规范
- **执行分工与模式判别**：纯标准库治理脚本（`lint.py`、`hook_bus.py`）始终在宿主机直跑；业务代码与测试按开工 `lint.py --brief` 判别模式执行（完整命令见 `ai_docs/WORKSPACE.md`）：
  - **Docker 模式（默认，存在 `.docker/compose.yml`）**：业务代码、测试与重型转换一律在容器内执行（禁宿主机直跑业务 `src/`）；`DOCKER_TARGET=local`（默认且远程同机首选）直跑 `docker compose -f .docker/compose.yml exec box ...`，`remote-ssh`（本地控制桩跨机桥接）在远程目录原位执行。
  - **本机无容器模式（`--no-docker`，无 `.docker/compose.yml`）**：业务代码与测试须在项目独立虚拟环境（`.venv` / `conda`）内执行，禁止污染全局 Python 环境。
- **远程单源与读写边界**：
  - `remote-ssh` 模式以服务器目录为唯一真源，本地仅留控制桩，禁整仓复制到本地维护双副本；查看/修改远程文件须经 SSH 原位操作，仅允许按需单向拉取单个预览图或交付件至 `.ai-tmp/` 供核验；严禁执行全局 `docker context use`。
- **`.docker/.env` 权责（Docker 模式）**：
  - `.docker/.env` 为本机私有配置（已 `.gitignore`），脚本仅自动合并宿主机探测项（`HOST_UID`/`HOST_GID`/`HOST_FONTS_DIR`），人类维护模式与连接变量（`DOCKER_TARGET`、`REMOTE_SSH_HOST`、`REMOTE_PROJECT_DIR`）；AI 禁直接读写 `.docker/.env`，缺配置时直接告知人类补全变量名。
- **挂载、路径与依赖复现**：
  - 禁硬编码 Windows 绝对路径（`C:\...`、`/mnt/c/...`），增补依赖须先征得同意。
  - Docker 模式下根目录映射至 `/workspace`、`reference/` `:ro` 只读挂载；改 `.docker/requirements.txt` 或 `.docker/apt-packages.txt` 后重建，正式交付在容器内执行 `sh -c "pip freeze > /workspace/.docker/requirements.lock"` 锁版本；本机无容器模式在独立虚拟环境维护依赖并导出锁文件。
<!-- KIT:PART-A END -->
