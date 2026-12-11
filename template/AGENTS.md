# 0. 阅读须知

> **模板基线** 🔒：`v0.2.0`｜基础镜像：`{{BASE_IMAGE}}`｜能力包：`{{PACKS}}`

1. 开始任务前完整阅读本文档，重点看 [B1 项目概览与当前交接](#b1-项目概览与当前交接) 与 [B2 项目约定](#b2-项目约定按主题分组)。
2. **优先级**：用户当次明确指令 > A3 安全红线（不可被 Part B 覆盖） > Part B 中带 `[U]` 的用户条目 > Part A 通用规则 > Part B 其他条目 > 工具默认行为；发生冲突时按优先级执行，并在回复中指出。
3. **权限标记**：`🔒` 只读（AI 不得修改，仅可在回复中提“建议修改 AGENTS.md：…”由用户确认后改）；`✏️` 可维护（按 [A4](#a4-多工具协作交接与文档自维护) 主动更新）；`[U]` 用户条目（AI 不得删改，仅可建议）。
4. **串行 / 并行开工必检（高优先级）**：开工前运行 `python ai_src/lint.py --brief`（汇总 B1、活跃任务卡、Git 与容器状态）。**处于并行状态时必须严格遵守 [A4 并行分槽规范](#a4-多工具协作交接与文档自维护)**；若当前执行者是由父 AI 派发的子 Agent，严禁改写任何治理文档或调用 `log_tool.py` / `task_ctl.py`。

---

<!-- KIT:PART-A BEGIN v0.2.0 -->
# Part A · 通用规则 🔒

## A1. 工作流程、修改原则与沟通文风

### 工作流程
1. **理解**：先确认目标；需求含糊时先读现有代码与文档自查；仍存在多种合理理解且影响方向、数据结构或产生外部副作用时先提问。低风险、可逆细节可作合理假设，但须在执行前或汇报中说明。
2. **计划**：超过 3 步或涉及多个文件的任务，先给出简短计划再动手。
3. **执行**：小步修改，一次聚焦一件事；不做未被要求的顺手优化。
4. **验证**：**命令退出码为 0 不等于结果正确**。代码改动须跑构建/测试/lint；文档、图表、格式转换或数据重算任务，必须对**最终产物**执行自动化断言或抽检（资产计数、交叉引用、结构合规、渲染抽检）。汇报时明确区分“已验证项”与“未验证/待验证项”。
5. **汇报**：简明交代改了什么、为什么改、如何验证及遗留待决项（实质变更同步按 A4 收工）。

### 修改原则
- **先读后改**：修改前阅读相关代码、文档与上下文，遵循既有风格与约定。
- **最小改动**：只改必要部分；不擅自重命名、重排格式、升级依赖。
- **先征得同意**：删除用户文件或大段内容、修改公共接口、修改数据结构/数据库、新增依赖。
- **遵守上游刚性基准**：合同/任务书、外部模板大纲、固定专有名词与单位简称、原始实测数据与既定数值基线，未经用户明确确认不得删改或重命名。
- **就地修改**：文本型文件收到修改指令时直接修改源文件，不额外派生副本；非文本或高风险文件变更前先确认。
- **保持干净**：不留注释掉的旧代码、调试打印、无意义 TODO 或半成品占位。

### 沟通与产出文风
- **对话沟通**：结论先行、简明扼要；不确定就直说“不确定”，绝不编造 API、路径、版本号、数值或运行结果。引用文件时给出路径（必要时带行号）。
- **遇到阻塞**：缺权限、缺信息或反复失败时立即停下汇报；同一方案失败 2 次即换思路或求助，不盲试。
- **正式文档去 AI 化**：编写对外技术报告、方案、文档或汇报材料时，严格使用目标领域习惯用语；避免生硬翻译腔、跨领域网红词、机械式章节导读、自评式小结及空泛修饰副词，以事实、方法、定量结果与专业逻辑直陈（若 B5 挂载了写作规范专题，交稿前须先完整阅读并自检）。

## A2. 文件归属与参考文档管理

所有 AI 生成的内容必须放在约定位置，且**文件名与路径严格区分并统一大小写**（Linux 容器大小写敏感，如统一用 `README.md`）：

| 类型 | 位置 | 规则 |
|---|---|---|
| 环境基础设施 | `.docker/` | `Dockerfile` / `requirements.txt` / `apt-packages.txt` / `docker-compose.yml` / `compose.<pack>.yml`，🔒 变更前须征得同意 |
| 正式代码 / 文档 | 原有目录（如 `src/`、`docs/`） | 核心逻辑、正式文档与用户常用代码 |
| AI 辅助 / 中间脚本 | `ai_src/` | AI 生成的工具/构建/质检脚本（不混入 `src/`，也不放 `.ai-tmp/`） |
| 决策记录 | `ai_docs/decisions.md` | 追加式，每条 ≤ 5 行，编号 `D001`…（并行期间禁止子会话直写，须先记入任务卡待汇总升格） |
| 并行任务卡 | `ai_docs/tasks/<track>.md` | 由 `task_ctl.py` 开闭卡（声明负责文件边界、进度与待升格决策；完结移入 `archive/`） |
| 变更日志 | `ai_docs/changelog.md` | 底账 `ai_docs/events.jsonl` + 词表 `log_schema.json`，由 `ai_src/log_tool.py` 写入并渲染 |
| 专题活文档 | `ai_docs/topics/<prefix>-<主题>.md` | 完整英文前缀：`reference-`（外部留档，只读）、`specification-`（现行规范/蓝图，长期生效）、`task-`（动态进度/待办，完结移入 `archive/`） |
| 报告 / 分析 | 默认直接在对话回复 | 要求保存时放 `ai_docs/reports/YYYYMMDD-HHMMSS-主题.md` |
| 临时输出 / 草稿 | `.ai-tmp/`（已 `.gitignore`） | 运行中间产物与草稿，可随时清空（并行时放 `.ai-tmp/<track>/`） |

- **不重复写**：当前进度与最新文件名写进 [B1 项目概览与当前交接](#b1-项目概览与当前交接)，稳定用法写 `README.md`，长细则写唯一专题并在 B5 路由索引，其余地方只留链接不抄内容；`topics/` 规范不抄动态算例数值、图号总数与瞬时版本号，且彼此零互引。
- **保持洁净**：不在根目录或源码目录随意新建 `SUMMARY.md`、`notes.txt`、`test_xxx.py`；任务结束前清理临时文件或归入 `.ai-tmp/`。
- **参考文档管理**：重要非文本参考资料（PDF、DOC/DOCX、PPTX、XLSX 等），首次解析后将核心要点留档至 `ai_docs/topics/reference-<主题>.md`，文首注明**源文件路径、源文件版本/日期与解析日期**，并在 B5 留一行索引；源文件更新时同步刷新。

## A3. 安全红线与 Git 规范

- **安全红线**：不读取、输出、提交任何密钥 / 令牌 / 密码（`.env` 仅引变量名）；未经明确同意不执行 `git push --force`、`git reset --hard`、删除分支、`rm -rf`、生产环境操作、数据库删改；未经明确要求不修改 CI/CD、部署配置、权限配置及 `.docker/` 容器编排与挂载权限。
- **Git 规范**：未经要求不自动 `commit / push`；提交信息格式 `<type>(<scope>): <描述>`，`type ∈ feat / fix / refactor / docs / test / chore`。

## A4. 多工具协作交接与文档自维护

本文件 + `ai_docs/` 是跨工具共享的决策与交接记忆。

### 并行多会话分槽规范（高优先级）
- **模式判定与开卡**：`ai_docs/tasks/` 无活跃任务卡且单会话推进时走串行模式（直接覆盖写 B1）；多会话/多 AI 并行时由用户声明或由会话先执行 `python ai_src/task_ctl.py new <track> --files "<glob>" --goal "<摘要>"` 认领任务卡（自动跨 worktree 检测文件边界碰撞）。
- **文件边界与禁写**：每个并行会话仅修改任务卡声明边界内的文件，**严禁越界修改其他活跃任务卡占用的文件**，且**不得直接覆盖 B1 或写入 `decisions.md`**；提交前运行 `python ai_src/task_ctl.py check --track <track>`。
- **临时目录与日志隔离**：设置 `AI_TRACK=<track>`，所有临时/预览产物输出至 `.ai-tmp/<track>/`；日志调用 `log_tool.py add --tool <工具名> --track <track> ...`（带 `--track` 时默认延迟刷新 `changelog.md`，多分支合并 `events.jsonl` 如遇行尾冲突，保留双方追加行后运行 `log_tool.py render`）。
- **同改代码隔离与收口汇总**：多个 AI 同时修改 `src/` 代码时优先使用 `git worktree` 隔离目录；阶段收口时执行 `task_ctl.py close <track>` 输出待升格决策并归档任务卡，由主会话统一汇总至 B1、`decisions.md` 并渲染 `changelog.md`。

### 父 AI 与子 Agent 汇聚规范（对外单一出口）
- **单一治理写口**：无论父 AI 内部派发多少子 Agent，对外只体现为父 AI 自己这 1 个轨道；子 Agent 严禁改写 `AGENTS.md`、`ai_docs/` 或调用 `log_tool.py` / `task_ctl.py`。
- **扇出与扇入**：父 AI 派发子任务须明确禁写治理文档约束、划定不重叠写边界、将临时产物隔离至 `.ai-tmp/sub-<sub-id>/`（或 `.ai-tmp/<track>/<sub-id>/`）；子 Agent 仅返回改动清单、验证输出与建议决策，由父 AI 统一验收与记账。

### 常规开工、收工与文档自维护
- **开工**：先读 B1 并运行 `python ai_src/lint.py --brief`（宿主机直跑），一次摸清活跃并行轨道、Git 脏文件、容器状态与最近日志（未启动容器则按 B3 启动）。
- **收工（按粒度触发）**：
  - 产生实质代码/文档变更或阶段推进时：按固定要素（最新有效产物 / 本次完成与验证 / 阻塞与待决 / 下一步）**覆盖重写** B1 交接状态，并用 `python ai_src/log_tool.py add --tool <工具名>` 记入对应级别事件（`M` / `C`；`decisions.md` 记“为什么”以防后续推翻，`events.jsonl` 记阶段状态流并可用 `--refs DXXX` 关联，不重复解释原因）。
  - **纯问答、只读排查或不改变阶段状态/产物的微小改动，无需更新 B1 与日志**。
- **跨工具核对与尊重决策**：新建或重写核心规划/目录/台账文档后，须对照 `AGENTS.md` 与上游基准复核专有名词、章节编号与硬约束；不擅自推翻 `ai_docs/decisions.md` 中的既定决策（确需变更先征得同意，替代时不删原记录，追加新编号并在原条目标注“已被 DXXX 替代”）。
- **何时必须更新本文档**：

| 触发事件（满足其一即须更新） | 更新位置 |
|---|---|
| 任务阶段、最新有效产物或待决事项变化 | B1（覆盖写） |
| 用户纠正做法 / 表达长期偏好 / 确定专名红线 | B2 项目约定 |
| 技术栈、常用命令、容器依赖或目录结构变化 | B3 目录、交付线与常用命令 |
| 踩坑：耗时 ≥ 2 次尝试才定位解决（且可能复发） | B4 注意事项与已知坑 |
| 做出关键决策（新对话不知情即可能做相反选择） | `ai_docs/decisions.md` |

- **何时不要更新**：一次性调试过程、从代码/配置一眼可得的清单、通用常识、未经验证的猜测。
- **维护方式与容量控制**：1）改写优先于追加；2）一条一行 `- 内容（YYYY-MM-DD）` ≤ 80 字，长内容外移至 `ai_docs/topics/`；3）B5 路由超限时先归档/合并，仍超则建 `ai_docs/topics/INDEX.md`；4）带 `[U]` 标记的条目由用户编写，AI 不得删改；5）仅改 `✏️` 区块，`🔒` 区块只能提建议；6）更新后在回复末尾注明；7）总长 ≤ 300 行（Part B ≤ 150 行）；8）**主动作废**：已根治的坑或已完结阶段待办收工时主动移除。

## A5. Docker 容器沙箱规范

- **宿主机治理 vs 容器业务执行**：纯标准库治理脚本（`lint.py --brief`、`lint.py --only governance`、`task_ctl.py`、`log_tool.py`、`docker_ctl.py`）统一在**宿主机**直接运行，以保持与 Git / `git worktree` / `pre-commit` 一致；项目业务代码、依赖测试与重型文档转换/质检一律通过 `docker exec <容器名> ...` 在容器内执行（禁止私自在宿主机运行业务 Python 或安装包）。
- **Worktree 与安全边界**：在 linked `git worktree` 中执行 `docker_ctl.py up` 会自动按目录名隔离 Compose 栈与 `CONTAINER_NAME`；容器提供运行时固化与爆炸半径隔离（`reference/` `:ro` 只读挂载），AI 工具本体仍运行于宿主机。
- **路径映射铁律**：宿主机项目根目录固定映射至容器 `/workspace`；脚本与配置内**严禁硬编码 Windows 绝对路径**（如 `C:\...`、`/mnt/c/...`），统一使用相对路径或 `/workspace/...`。
- **依赖固化闭环**：禁止仅在容器内临时 `pip install` 或 `apt-get install` 而不入库；确需新增依赖时，先征得用户同意，写入 `.docker/requirements.txt` 或 `.docker/apt-packages.txt` 并执行 `python ai_src/docker_ctl.py up --build`。
<!-- KIT:PART-A END -->

---

# Part B · 项目说明 ✏️

> **[U] 人类定制规则入口**：想为本项目增加长期约定或覆盖 Part A（A3 安全红线除外），无需修改 Part A，直接在 **B2** 新增 `- [U] 你的规则` 即可；带 `[U]` 条目 AI 不得删改、免受日期/字数格式告警，且升级模板时永久保留。

## B1. 项目概览与当前交接

- **项目名称**：`{{PROJECT_NAME}}`（{{PROJECT_TITLE}}）
- **项目介绍**：{{PROJECT_DESC}}
- **当前阶段与非目标**：项目初始化完成，待开展首批任务；本目录不存放生产级机密数据。
- **当前有效交付件**（覆盖写）：尚无业务交付件。
- **本次完成与验证**：通过模板完成项目初始化（容器 `{{CONTAINER_NAME}}`）。
- **阻塞 / 待决 / 暂缓**：无阻塞；待启动容器并补充项目约定。
- **下一步**：启动容器、按需定制 `ai_docs/lint_config.json` 与 `ai_src/lint_checks/`，并开展首批任务。

## B2. 项目约定（按主题分组）

<!-- 人类定制规则请直接在此追加，示例：- [U] 所有对外图表优先采用色盲友好配色 -->
- 所有业务脚本、测试与质检默认在容器 `{{CONTAINER_NAME}}` 内执行，路径以 `/workspace` 为根（{{INIT_DATE}}）。
- 中间复算与临时产物统一输出至 `.ai-tmp/`，核验无误后再落入 `deliverables/`（{{INIT_DATE}}）。
- 内部迭代放 `deliverables/`（带北京时间戳且默认不自动清理旧版）；对外正式提交另建独立目录（如 `handover/`）按明确指令打包并校验 SHA256，禁止常规构建自动覆写对外目录（{{INIT_DATE}}）。
<!-- PACK:B2 -->

## B3. 目录结构、交付线与常用命令

```text
.
├── AGENTS.md           # 多 AI 协作规则与当前状态（唯一真相源）
├── README.md           # 快速上手命令与环境说明
├── .gitignore          # 忽略 .ai-tmp/、敏感密钥与本机 .docker/.env
├── .docker/            # 容器增量层（Dockerfile / compose*.yml / requirements.txt / base/stack.json）
├── src/                # 正式核心代码
├── ai_src/             # AI 辅助脚本（TOOLS.md / lint.py / task_ctl.py / log_tool.py / docker_ctl.py）
├── docs/               # 项目文档与大纲
├── reference/          # 原始外部参考资料（物理只读 :ro，不直接修改）
├── deliverables/       # 当前最新交付件
├── ai_docs/            # decisions.md / kit_manifest.json / lint_config.json / events.jsonl / tasks/ / topics/
└── .ai-tmp/            # 临时输出与缓存，可随时清空
```

- **容器环境**：项目镜像 `{{PROJECT_NAME}}-box:local`（基于 `{{BASE_IMAGE}}` 增量叠加）、容器 `{{CONTAINER_NAME}}`。
- **常用命令**：
  - 开工快照与治理门禁（宿主机）：`python ai_src/lint.py --brief` | `python ai_src/lint.py --only governance`
  - 容器启停与加包（宿主机）：`python ai_src/docker_ctl.py up` | `down` | `up --build` | `add-pkg <包名>`
  - 容器内业务与质检：`docker exec {{CONTAINER_NAME}} python /workspace/src/<script>.py` | `lint.py --json`
  - 并行任务卡（宿主机）：`python ai_src/task_ctl.py new <track> --files "<glob>" --goal "<摘要>"` | `check` | `close <track>`
  - 日志记账与查询（宿主机）：`python ai_src/log_tool.py add --tool <工具名> -l <M|C> -a <action> -t <tags> -m "<摘要>"` | `list -l M`

## B4. 注意事项与已知坑（≤ 8 条，根治了即删）

- 项目质检模块（`ai_src/lint_checks/`）与开关（`ai_docs/lint_config.json`）归本项目自由定制，不再绑定模板母版版本号（{{INIT_DATE}}）。
<!-- PACK:B4 -->

## B5. 资料与专题查阅路由（唯一单跳入口，≤ 12 条）

| 什么时候读 | 文件 |
|---|---|
| 按任务查找本项目全部可用脚本工具（渐进式入口：先查表，再 `--help`） | [TOOLS.md](ai_src/TOOLS.md) |
| 查看或追加历史关键决策详情 | [decisions.md](ai_docs/decisions.md) |
| 查看分级变更日志自动视图与词表定义 | [changelog.md](ai_docs/changelog.md) / [log_schema.json](ai_docs/log_schema.json) |
| 查看或调整本项目启用的质检模块与阈值 | [lint_config.json](ai_docs/lint_config.json) |
| 查看或追加容器增量依赖与基础镜像栈配置 | [requirements.txt](.docker/requirements.txt) / [apt-packages.txt](.docker/apt-packages.txt) / [stack.json](.docker/base/stack.json) |
<!-- PACK:B5 -->
