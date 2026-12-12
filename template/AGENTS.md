# 0. 阅读须知

> **模板基线** 🔒：`v{{KIT_VERSION}}`

1. **新会话或切换任务阶段**开始前完整阅读本文档，重点看 [B1 项目概览与当前交接](#b1-项目概览与当前交接) 与 [B2 项目约定](#b2-项目约定按主题分组)。
2. **优先级**：用户当次明确指令 > A3 安全红线（不可被 Part B 覆盖） > Part B 中带 `[U]` 的用户条目 > Part A 通用规则 > Part B 其他条目 > 工具默认行为；冲突时按优先级执行并在回复中指出。
3. **权限标记**：`🔒` 只读（AI 不得修改，仅可建议）；`✏️` 可维护（按 [A4](#a4-交接与文档自维护) 主动更新）；`[U]` 用户条目（AI 不得删改，仅可建议）。
4. **开工必检（高优先级）**：新会话或切换任务阶段时在宿主机运行 `python ai_src/lint.py --brief`；若当前执行者是由父 AI 派发的子 Agent，严禁改写治理文档。

---
<!-- KIT:PART-A BEGIN -->
# Part A · 通用规则 🔒
## A1. 修改边界、验证契约与文风门禁

- **范围与修改契约**
  - 小步修改、不做无关顺手优化，不擅自重命名、重排或升级依赖；文本文件就地修改不派生副本。
  - 任务授权内可逆操作直接执行；涉及删用户文件/大段内容、改公共接口/数据结构/数据库、新增依赖或重大歧义时先确认。
  - 严守合同、任务书、外部大纲、专名与实测数据等刚性基准。
- **验证与止损契约**
  - 退出码为 0 不等于正确：代码须跑测试/lint，产物须做断言或抽检；同一方案失败 2 次即换思路或求助。
  - 汇报须区分已验证与未验证项，不编造路径、API、数值或结果，引用给出路径（必要时带行号）。
- **对外文风门禁**
  - 不确定直说“不确定”；正式对外报告/文档去 AI 化（采用行业习惯用语，直陈事实与定量结果，禁翻译腔、网红词、机械导读与自评小结）。

## A2. 文件归属与参考文档管理
所有 AI 生成内容放约定位置，且**文件名与路径严格区分大小写**：

| 类型 | 位置 | 规则 |
|---|---|---|
| 容器编排与环境 | `.docker/` | `compose.yml` / `Dockerfile` / `requirements.txt` / `apt-packages.txt`，🔒 变更前须征得同意 |
| 正式代码 / 文档 / 交付 | `src/`、`docs/`、`deliverables/` | 核心代码、正式文档与当前交付件（外部原始资料放 `reference/` 只读） |
| AI 辅助 / 中间脚本 | `ai_src/` | AI 生成的工具/构建/质检脚本（不混入 `src/`，也不放 `.ai-tmp/`） |
| 可选扩展插件 | `ai_plugins/<id>/` | 🔒 自包含只读插件；禁止预读全部插件内容，仅在 `.agents/skills/` 或 `lint.py --brief` 触发时按需读 `ai_plugins/<id>/SKILL.md` |
| 决策记录 | `ai_docs/decisions.md` | 追加式，每条 ≤ 5 行，编号 `D001`… |
| 专题活文档 | `ai_docs/topics/<prefix>-<主题>.md` | 完整前缀：`reference-`（外部留档只读）、`specification-`（长期规范）、`task-`（阶段清单，完成后移入 `archive/`） |
| 报告 / 分析 | 默认直接在对话回复 | 要求保存时放 `ai_docs/reports/YYYYMMDD-HHMMSS-主题.md` |
| 临时输出 / 草稿 | `.ai-tmp/`（已 `.gitignore`） | 运行中间产物与草稿，可随时清空 |

- **五类文件所有权**（详见 `ai_docs/.kit-manifest.json`）：
  - **模板受管 🔒**：治理引擎、钩子总线、容器底座及内置 `ai_plugins/`（通过 `ai_docs/lint_config.json` 调参，升级覆盖或生成 `.new`）。
  - **项目自有 ✏️**：`src/`、`docs/`、Part B、`decisions.md`、自建 `lint_checks/check_*.py`、`TOOLS.md` 自定义区、本地第三方 `ai_plugins/`（升级保留）。
  - **种子文件**：`lint_config.json` 与插件种子，初始化后移交项目。
  - **机器生成区**：`ai_docs/.kit-manifest.json`、自动同步的 `.agents/skills/` 存根等，由脚本维护，禁止手改。
  - **本机私有配置**：`.docker/.env`、`.docker/compose.override.yml`、`AGENTS.local.md`，不入库。
- **不重复写与洁净**
  - 进度与验收写 B1，稳定用法写 `README.md`，长细则写唯一专题并在 B5 索引，其余只留链接。
  - 不在根目录新建 `SUMMARY.md`、`notes.txt`、`test_xxx.py`；重要非文本参考资料首次解析后留档 `ai_docs/topics/reference-<主题>.md`（注明源文件路径、版本/日期与解析日期）并在 B5 索引。

## A3. 安全红线与 Git 规范
- **安全红线**
  - 不读取、输出或提交任何密钥、令牌与密码（`.env` 仅引变量名）。
  - 未经明确同意不执行 `git push --force`、`git reset --hard`、删分支、`rm -rf`、生产环境或数据库删改；未经明确要求不修改 CI/CD、部署、权限及容器编排与挂载权限。
- **Git 规范**
  - 未经要求不自动 `commit / push`；提交信息采用 `<type>(<scope>): <描述>`，`type ∈ feat / fix / refactor / docs / test / chore`。

## A4. 交接与文档自维护
本文件 + `ai_docs/` 是跨工具共享的决策与交接记忆。

### 父 AI 与子 Agent 汇聚规范（对外单一出口）
- 无论父 AI 内部派发多少子 Agent，治理写口对外唯一；子 Agent 严禁改写 `AGENTS.md` 或 `ai_docs/`，仅返回改动清单、验证输出与建议决策，由父 AI 统一验收与更新。

### 常规开工、收工与文档自维护
- **开工**：新会话或切换任务阶段时先读 B1 并运行 `python ai_src/lint.py --brief`（宿主机直跑）；按需通过 `--brief` 插件路由或 `python ai_src/lint.py --tools` 定位插件与工具，任务开始时在 B1 明确预期交付与验收条件。
- **收工（按粒度触发）**：产生实质变更或阶段推进时，按固定要素（预期交付与验收 / 最新产物与验证 / 阻塞与待决 / 下一步）**覆盖重写** B1；**微小改动**（错别字、注释、纯问答或只读排查等不改变程序行为与交付产物的操作）无需更新 B1。
- **尊重决策与更新时机**：
  - 不擅自推翻 `ai_docs/decisions.md`（变更须先同意并追加新编号标注“已被 DXXX 替代”）。
  - 阶段/产物变化更新 B1，用户偏好/专名红线更新 B2，技术栈/命令/结构变化更新 B3，踩坑 ≥ 2 次更新 B4，关键决策写入 `decisions.md`。
- **容量与格式**：
  - 改写优先于追加；B2/B4 单条 `- 内容（YYYY-MM-DD）` ≤ 120 字；`[U]` 条目 AI 不得删改；仅改 `✏️` 区块。
  - 全文 ≤ 240 行（Part B ≤ 120 行）；已根治的坑与已完结待办收工时主动移除；子目录局部 `**/AGENTS.md` 须 ≤ 80 行且不得重复 Part A / B1。

## A5. 执行环境与容器沙箱规范
- **执行分工与模式判别**：纯标准库治理脚本（`lint.py`、`hook_bus.py`）始终在宿主机直跑；业务代码与测试按开工 `lint.py --brief` 判别模式执行：
  - **Docker 模式（默认，存在 `.docker/compose.yml`）**：业务代码、测试与重型转换一律在容器内执行（禁宿主机直跑业务 `src/`）；`DOCKER_TARGET=local`（默认且远程同机首选）直跑 `docker compose -f .docker/compose.yml exec box ...`，`remote-ssh`（本地控制桩跨机桥接）在远程目录原位执行（启用对应插件则按其 `SKILL.md` 执行）。
  - **本机无容器模式（`--no-docker`，无 `.docker/compose.yml`）**：业务代码与测试须在项目独立虚拟环境（`.venv` / `conda`）内执行，禁止污染全局 Python 环境。
- **远程单源与读写边界**：
  - `remote-ssh` 模式以服务器目录为唯一真源，本地仅留控制桩，禁整仓复制到本地维护双副本；查看/修改远程文件须经 SSH 原位操作，仅允许按需单向拉取单个预览图或交付件至 `.ai-tmp/` 供核验。
  - 严禁执行全局 `docker context use`（会污染本机 Docker）。
- **`.docker/.env` 权责（Docker 模式）**：
  - `.docker/.env` 为本机私有配置（已 `.gitignore`，顶部附格式说明），脚本仅自动合并宿主机探测项（`HOST_UID`/`HOST_GID`/`HOST_FONTS_DIR`），**人类**维护模式与连接变量（如 `DOCKER_TARGET`、`REMOTE_SSH_HOST`、`REMOTE_PROJECT_DIR`）。
  - AI 禁直接读写 `.docker/.env`，缺配置时直接告知人类需补全的变量名。
- **挂载、路径与依赖复现**：
  - 禁硬编码 Windows 绝对路径（`C:\...`、`/mnt/c/...`），增补依赖须先征得同意。
  - Docker 模式下根目录映射至 `/workspace`、`reference/` `:ro` 只读挂载；改 `.docker/requirements.txt` 或 `.docker/apt-packages.txt` 后重建（升级依赖或卸载插件前先刷新/移除旧锁），正式交付在容器内执行 `sh -c "pip freeze > /workspace/.docker/requirements.lock"` 锁版本；本机无容器模式在独立虚拟环境维护依赖并导出锁文件。
<!-- KIT:PART-A END -->
---
# Part B · 项目说明 ✏️

> **[U] 人类定制规则入口**：增加项目长期约定或覆写 Part A（A3 红线除外），直接在 **B2** 新增 `- [U] 你的规则`；AI 禁删改、免日期/字数告警，升级永久保留。

## B1. 项目概览与当前交接
- **项目名称**：`{{PROJECT_NAME}}`（{{PROJECT_TITLE}}）
- **项目介绍**：{{PROJECT_DESC}}
- **当前阶段与非目标**：项目初始化完成，待开展首批任务；本目录不存放生产级机密数据。
- **预期交付与验收条件**：待首批任务明确预期交付件、验收标准与可执行验证命令（如 `docker compose -f .docker/compose.yml exec box ...`）。
- **当前有效交付件**（覆盖写）：尚无业务交付件。
- **最近完成与验证结论**：通过模板完成项目初始化（容器服务 `box`），基线治理自检待运行。
- **阻塞 / 待决 / 暂缓**：无阻塞；按需启动容器并补充项目约定。
- **下一步**：补充任务验收条件，按需启动容器与定制 `ai_docs/lint_config.json`，开展首批任务。

## B2. 项目约定（按主题分组）
<!-- 人类定制规则请直接在此追加，示例：- [U] 所有对外图表优先采用色盲友好配色 -->
- Docker 模式业务与测试在 `box` `/workspace` 执行；`--no-docker` 在独立虚拟环境执行（{{INIT_DATE}}）。
- 中间复算与临时产物统一输出至 `.ai-tmp/`，核验无误后再落入 `deliverables/`（{{INIT_DATE}}）。
- 内部迭代放 `deliverables/`；`handover/` 仅在对外正式交付时按需创建并校验 SHA256，禁自动覆写（{{INIT_DATE}}）。

## B3. 运行环境与常用命令
- **执行环境**：
  - 默认 Docker 模式：使用 `.docker/compose.yml` 统一单容器服务 `box`（按项目名隔离，插件按需切换底座镜像与只读卷）。
  - 本机无容器模式（`--no-docker`）：使用项目独立 `.venv` / `conda` 环境，随时可通过 `awkit upgrade --docker` 启用容器（目录见 A2）。
- **模式判别与基线**：开工以 `python ai_src/lint.py --brief` 判别本机模式或 `.docker/.env` 的 `DOCKER_TARGET`（`local` 默认；`remote-ssh` 远程原位执行）；项目级稳定环境特性待按需记录（禁记 IP、凭据或瞬时状态）。
- **常用命令**：
  - 宿主机快照与门禁：`python ai_src/lint.py --brief` | `python ai_src/lint.py --tools` | `python ai_src/lint.py --only governance`
  - 同步插件与启停容器（Docker）：`python ai_src/lint.py --sync-plugins` | `docker compose -f .docker/compose.yml --profile base build base-image` | `docker compose -f .docker/compose.yml up -d --build` | `docker compose -f .docker/compose.yml down`
  - 业务执行与锁依赖：`docker compose -f .docker/compose.yml exec box python src/<script>.py` | `docker compose -f .docker/compose.yml exec -T box sh -c "pip freeze > /workspace/.docker/requirements.lock"`（本机模式在虚拟环境直跑 `python src/<script>.py`）

## B4. 注意事项与已知坑（≤ 8 条，根治了即删）
- `lint_config.json` 与自建 `lint_checks/check_*.py` 归项目定制；受管检查器与插件优先走配置，升级保留自建模块（{{INIT_DATE}}）。

## B5. 资料与专题查阅路由（唯一单跳入口，≤ 12 条）
| 什么时候读 | 文件 |
|---|---|
| 按任务查找底座与已安装插件可用脚本（或运行 `lint.py --tools`） | [TOOLS.md](ai_src/TOOLS.md) |
| 查看或追加历史关键决策详情 | [decisions.md](ai_docs/decisions.md) |
| 查看或调整本项目启用的质检模块、插件选项与阈值 | [lint_config.json](ai_docs/lint_config.json) |
| 查看或追加容器编排与依赖（Docker 模式） | `.docker/compose.yml` / `.docker/requirements.txt` / `.docker/apt-packages.txt` |
