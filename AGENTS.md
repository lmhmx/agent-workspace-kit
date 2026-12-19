# 0. 阅读须知

> **模板基线** 🔒：`v0.2.0`

1. **新会话或切换任务阶段**开始前，先阅读 [README.md](README.md) 掌握项目概况、当前进展与任务规划，再完整阅读本文档（重点看 [Part A](#part-a--本项目-ai-操作规范-)）。
2. **优先级**：用户当次明确指令 > B3 安全红线（不可被 Part A 覆盖） > Part A 中带 `@HUMAN` 的用户条目 > Part B 通用规则 > Part A 其他条目 > 工具默认行为；冲突时按优先级执行并在回复中指出。
3. **权限标记**：`🔒` 只读（AI 不得修改，仅可建议）；`✏️` 可维护（按 [B4](#b4-协作与交接流程) 主动更新）；`@HUMAN` 人类明确介入标记（AI 须优先响应且不得擅自删改）。
4. **开工检查**：新会话或切换任务阶段时运行 `awkit brief`。

---
# Part A · 本项目 AI 操作规范 ✏️

> **`@HUMAN` 人类规则入口**：增加项目长期约定或覆写 Part B（B3 红线除外），直接在 **A1** 新增 `- @HUMAN 你的规则`；AI 禁删改、免日期/字数告警，升级永久保留。

## A1. 项目约定与用户规则
- @HUMAN 专名区分：本仓库自身（外层维护体系、`awkit/`、`tests/`、`docs/dev/` 及根自举配置 `.awkit/`）统一称**管理项目**；内层被维护与派生的 `template/` 与 `plugins/` 体系统一称**模板项目**，对话与文档中须严格区分，避免混淆。
- @HUMAN 维护者视角：本仓库允许 AI 按指令修改 `template/`（含 `template/AGENTS.md`）与 `plugins/`；根 `AGENTS.md` Part B 🔒 与 `.awkit/manifest.json` 为自举受管状态，改源后经 `python -m awkit upgrade --dest . --allow-dirty` 同步。
- @HUMAN 不污染载荷与保护目录：外层说明、决策、日志与测试严禁写入 `template/` 或 `plugins/`；不要修改或删除 `.github/modernize/`。
- @HUMAN 架构联动与四层独立版本：修改核心组件前必核查专题 [specification-模板维护与联动矩阵.md](docs/dev/specification-模板维护与联动矩阵.md)；模板版本唯一真源在 `pyproject.toml`，插件/契约/镜像 `:1` 各自独立演进。
- @HUMAN 暂不考虑向后兼容性：当前仍处于早期架构探索期，模板与 `awkit` 升级改造完全无需保留旧版兼容逻辑、旧标号回退或迁移垫片，可直接破坏性重构与清理。

## A2. 运行环境与常用命令
- **运行环境**：纯 Python 3.11+ 本机模式（`--no-docker`，无 `.docker/`），核心引擎与全部回归测试零第三方依赖；已启用自举插件 `agent-hooks` 与 `changelog`。
- **常用命令**：
  - 状态快照与双基线体检：`python -m awkit brief` | `python -m awkit lint` | `python -m awkit lint --dest template`
  - 回归测试与插件列表：`python tests/test_template.py -v` | `python -m awkit plugin list`
  - 自举同步与健康诊断：`python -m awkit upgrade --dest . --check` | `python -m awkit upgrade --dest . --allow-dirty` | `python -m awkit doctor --dest .`
  - 外层日志记账与校验：`python -m awkit run changelog log_tool -- add --tool <工具名> -l <M|C> -a <action> -t <tag1,tag2> -m "<摘要>"` | `python -m awkit run changelog log_tool -- validate`

## A3. 注意事项与已知坑（≤ 8 条，根治了即删）
<!-- 踩坑 ≥ 2 次再记录，根治即删；格式：- 问题描述与规避方式（YYYY-MM-DD） -->

## A4. 资料与文档路由（唯一单跳入口，≤ 12 条）
| 什么时候读 | 文件 |
|---|---|
| 查看项目总览、当前进展与未来规划 | [README.md](README.md) |
| 修改模板核心组件前核查架构联动矩阵与三层解耦细则 | [specification-模板维护与联动矩阵.md](docs/dev/specification-模板维护与联动矩阵.md) |
| 理解 `awkit/` 核心引擎架构、模块分层与二次开发流程 | [architecture.md](docs/architecture.md) |
| 查看或追加模板演进关键决策 | [decisions.md](docs/dev/decisions.md) |
| 调整本仓库质检开关与 `nested_agents_skip_dirs` | [config.json](.awkit/config.json) |
| 开发或审计 Plugin Contract v1 插件契约 | [PLUGIN_CONTRACT.md](PLUGIN_CONTRACT.md) |
| 查阅模板演进变更日志（自动视图） | [changelog.md](docs/dev/changelog.md) |
| 编辑内层通用底座规范载荷 | [template/AGENTS.md](template/AGENTS.md) |

---
<!-- KIT:PART-B BEGIN -->
# Part B · 通用规则 🔒
## B1. 修改边界、验证契约与文风门禁

- **范围与修改契约**
  - 小步修改、不做无关顺手优化，不擅自重命名或升级依赖；文本文件就地修改不派生副本。
  - 任务授权内可逆操作直接执行；涉及删用户文件/大段内容、改公共接口/数据结构/数据库、新增依赖或重大歧义时先确认。
  - 严守合同、任务书、外部大纲、专名与实测数据等刚性基准；代码或文档中带 `@HUMAN` 的人类批注须优先响应，严禁删除原批注，处理完成后将标记推进为 `@HUMAN[to be reviewed]` 待人类验收清理（`AGENTS.md` `A1` 中的 `- @HUMAN` 为永久红线，严禁任何改动）。
- **验证与止损契约**
  - 退出码为 0 不等于正确：代码须跑对应模块测试/验证（优先 `awkit run --verify <name>` 或 `--changed` 按改动范围分别验证，避免无谓全量重跑），产物须做断言或抽检；同一方案失败 2 次即换思路或求助。
  - 汇报须区分已验证与未验证项，不编造路径、数值或结果，引用给出路径（必要时带行号）。
- **对外文风门禁**
  - 正式对外报告/文档去 AI 化（采用行业习惯用语，直陈事实与定量结果，禁翻译腔、网红词、机械导读与自评小结）。

## B2. 文件归属与参考文档管理
所有 AI 生成内容放约定位置，且**文件名与路径严格区分大小写**：

| 类型 | 位置 | 规则 |
|---|---|---|
| 项目门面与规划 | `README.md` | 项目概况、当前进展（含阻塞/待决）、未来规划与当前任务（人 & AI 共读；概况与规划由人类主导） |
| 正式代码、数据与文档 | `src/`、`docs/`（按需建 `data/`、`results/`） | 正式源码、正式文档与按需建立的持久实验数据/计算基准结果（大体积原始数据入 `.gitignore`） |
| 只读资料与对外冻结 | 按需 `reference/`、`releases/` | `reference/` 存外部原始资料/母版（一律只读）；`releases/` 存对外定稿归档（仅允许追加新批次，已冻结文件禁改/删） |
| 工程元文档与阶段任务 | `docs/dev/` | `decisions.md`（ADR，追加式每条 ≤ 15 行，`## D001 简短标题`，含状态与核心约定/否决方案）、长期规范与按需阶段任务（`docs/dev/tasks/`，完成后删除） |
| 可选扩展插件 | `.awkit/plugins/<id>/` | 内置插件由 `awkit` 提供（在 `.awkit/config.json` 启用）；自定义插件或单文件覆写按需存于此目录。通过 `awkit brief` 查看摘要，命中时运行 `awkit plugin show <id>` 按需阅读 |
| 临时输出 / 草稿 | `.awkit/tmp/` | 运行中间产物与草稿（已 `.gitignore`，可随时清空） |
| 容器编排与环境 | `.docker/` | 可选容器环境配置与说明，🔒 变更前须征得同意 |

- **三类文件所有权**（详见 `.awkit/manifest.json`）：
  - **模板受管 🔒**：`AGENTS.md` Part B 与 `.docker/` 受管配置（由 `awkit` 更新，内置插件随 `awkit` 提供；`.awkit/manifest.json` 由脚本维护禁手改）。
  - **项目自有 ✏️**：其余入库文件（`README.md`、`src/`、`docs/`、`AGENTS.md` Part A、`.awkit/config.json`、按需创建的 `.awkit/plugins/`）。
  - **本机私有（不入库）**：`.awkit/tmp/`、`.docker/.env`、`.docker/compose.override.yml`。
- **不重复写与洁净**
  - 项目进展、阻塞与规划写 `README.md`，操作规范写 `AGENTS.md` Part A，长期工程规范与按需阶段任务放 `docs/dev/` 并在 `A4` 索引（阶段任务完成后直接删除）。
  - 不在根目录新建 `SUMMARY.md`、`notes.txt`、`test_xxx.py`。

## B3. 安全红线与 Git 规范
- **安全红线**
  - 不读取、输出或提交任何密钥、令牌与密码（`.env` 仅引变量名）。
  - 未经明确同意不执行 `git push --force`、`git reset --hard`、删分支、`rm -rf`、生产环境或数据库删改；未经明确要求不修改 CI/CD、部署、权限及容器编排与挂载权限。
- **Git 规范**
  - 未经要求不自动 `commit / push`；提交信息采用 `<type>(<scope>): <描述>`，`type ∈ feat / fix / refactor / docs / test / chore`。

## B4. 协作与交接流程
`README.md`（项目现状与规划）、本文件（AI 规范）、`docs/dev/`（决策、规范与阶段任务）与 `.awkit/`（工具配置与插件声明）共同构成跨工具共享记忆。

- **开工**：新会话或切换任务阶段时先读 `README.md`（了解项目概况、当前进展与聚焦任务）与本文件，并运行 `awkit brief`；优先响应工作区中的 `@HUMAN` 批注与未提交改动，按需通过 `awkit plugin show <id>` 或 `awkit run --list` 查阅插件与工具。
- **收工（按粒度触发）**：产生实质变更或阶段推进时，**覆盖更新 `README.md` 的「当前进展」**（当前阶段、最近完成与验证结论、当前有效交付件、阻塞/待决，需人类拍板项加 `@HUMAN` 标记）；多分支并行开发时，各分支进行中进展记在各自 `docs/dev/tasks/<slug>.md`（防合并冲突），合入主干并清理任务单时再统一汇总更新 `README.md`；**微小改动**（错别字、注释、纯问答或只读排查等）无需更新。
- **`README.md` 写边界**：`README.md` 中的「项目概况」与「未来规划与当前任务」由人类主导；对应聚焦任务完成并通过验证后，AI 收工时可将 `- [ ]` 勾选为 `- [x]`，但不得擅自增删任务条目、调整优先级或改写项目目标。
- **尊重决策与更新时机**：
  - 不擅自推翻 `docs/dev/decisions.md`（变更须先同意，追加新编号并将原条目状态改为 `已被 DXXX 替代` 或 `已废弃`；高成本试错后被否决的路线亦可顺带记录以防重复踩坑）。
  - 约定/专名红线更新 `A1`，环境/命令变化更新 `A2`，AI 高频操作坑（≥ 2 次）更新 `A3`（根治即删），已拍板决策与核心约定写入 `decisions.md`；删除 `docs/dev/tasks/<slug>.md` 前须将其中仍有效的接口约定或关键假设沉淀至 `decisions.md` 或既有 `docs/`；改动影响目录结构、公共接口或架构契约时，同步更新既有说明文档（如 `docs/` 与 `A4` 索引项，不主动新建冗余文档）。
- **容量与格式**：
  - 改写优先于追加；`A1`/`A3` 单条 `- 内容（YYYY-MM-DD）` ≤ 120 字；`@HUMAN` 条目 AI 不得删改；仅改 `✏️` 区块。
  - `AGENTS.md` 全文 ≤ 240 行（Part A ≤ 120 行）；已根治的坑与已完结待办收工时主动移除；子目录局部 `**/AGENTS.md` 须 ≤ 80 行且不得重复 `# Part B` / 全局根目录章节。

## B5. 执行环境与路径边界
- **环境遵循**：在当前会话指定的目标环境（容器、远程工作区或项目独立虚拟环境）中直接执行项目命令；不擅自切换环境或污染全局 Python 环境。
- **路径与只读**：禁止硬编码宿主机绝对路径（如 `C:\...`、`/mnt/c/...`）；按需创建的 `reference/` 一律只读，`releases/` 中已冻结定稿禁止改写或删除（新版本按批次追加归档）。
- **私有配置与依赖**：不直接读取、输出或修改本机私有环境文件（如 `.env`、`.docker/.env`）；新增或升级依赖须先征得同意并同步至项目依赖清单。
- **可选容器与跨机细则**：仅在需要管理 `.docker/` 配置或从宿主机跨环境操作时，才按需查阅 `.docker/README.md` 或已安装的对应插件文档。
<!-- KIT:PART-B END -->
