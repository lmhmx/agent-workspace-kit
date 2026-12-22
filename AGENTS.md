# 0. 阅读须知

1. **新会话或切换任务阶段**开始前，先阅读 [README.md](README.md) 掌握项目概况、当前进展与任务规划，再浏览本文档（重点看 [Part A](#part-a--本项目-ai-操作规范)）。
2. **优先级**：用户当次明确指令 > B3 安全红线 > Part A 中带 `@HUMAN` 的用户条目 > Part B 通用约定 > Part A 其他条目 > 工具默认行为；冲突时按优先级执行并在回复中指出。
3. **权限与介入标记**：`@HUMAN` 为人类长期红线或明确介入标记（AI 须优先响应且不得擅自删改）。
4. **开工检查**：新会话或切换任务阶段时运行 `python -m awkit brief`（或直接读 `README.md` 与 `git status`）。

---
# Part A · 本项目 AI 操作规范

> **`@HUMAN` 人类规则入口**：增加项目长期约定或覆写 Part B（B3 红线除外），直接在 **A1** 新增 `- @HUMAN 你的规则`。

## A1. 项目约定与用户规则
- @HUMAN 专名区分：本仓库自身（外层维护体系、`awkit/`、`tests/`、`docs/dev/` 及根 `.awkit/`）统一称**管理项目**；内层被维护与派生的 `template/` 与 `plugins/` 体系统一称**模板项目**，对话与文档中须严格区分，避免混淆。
- @HUMAN 维护者视角：本仓库允许 AI 按指令修改 `template/`（含 `template/AGENTS.md`）与 `plugins/`。
- @HUMAN 不污染载荷与保护目录：外层说明、决策与测试严禁写入 `template/` 或 `plugins/`；不要修改或删除 `.github/modernize/`。
- @HUMAN 架构联动与四层独立版本：修改核心组件前必核查专题 [specification-模板维护与联动矩阵.md](docs/dev/specification-模板维护与联动矩阵.md)；模板版本唯一真源在 `pyproject.toml`，插件/契约/镜像 `:1` 各自独立演进。
- @HUMAN 暂不考虑向后兼容性：当前仍处于早期架构探索期，模板与 `awkit` 改造完全无需保留旧版兼容逻辑、旧标号回退或迁移垫片，可直接破坏性重构与清理。

## A2. 运行环境与常用命令
- **运行环境**：纯 Python 3.11+ 本机模式，核心引擎与全部回归测试零第三方依赖。
- **常用命令**：
  - 状态快照与双基线体检：`python -m awkit brief` | `python -m awkit lint` | `python -m awkit lint --dest template`
  - 回归测试与插件列表：`python tests/test_template.py -v -j auto` | `python -m awkit plugin list`
  - 本机可编辑安装：`pip install -e . --no-build-isolation --no-deps`

## A3. 注意事项、用户提醒与已知坑
<!-- 由 AI 主动维护、人类可随时增删：按主题使用多级列表组织；新增前须与已有条目合并归纳，避免重复堆砌；已根治或过时条目及时清理。 -->

## A4. 资料与文档路由
| 什么时候读 | 文件 |
|---|---|
| 查看项目总览、当前进展与未来规划 | [README.md](README.md) |
| 修改模板核心组件前核查架构联动矩阵与三层解耦细则 | [specification-模板维护与联动矩阵.md](docs/dev/specification-模板维护与联动矩阵.md) |
| 理解 `awkit/` 核心引擎架构、模块分层与二次开发流程 | [architecture.md](docs/architecture.md) |
| 查看或追加模板演进关键决策 | [decisions.md](docs/dev/decisions.md) |
| 调整本仓库质检开关 | [config.json](.awkit/config.json) |
| 开发或审计 Plugin Contract v1 插件契约 | [PLUGIN_CONTRACT.md](PLUGIN_CONTRACT.md) |
| 编辑内层通用底座规范载荷 | [template/AGENTS.md](template/AGENTS.md) |

---
# Part B · 通用协作约定

## B1. 修改边界、验证契约与文风门禁

- **范围与修改契约**
  - 小步修改、不做无关顺手优化，不擅自重命名或升级依赖；文本文件就地修改不派生副本。
  - 任务授权内可逆操作直接执行；涉及删用户文件/大段内容、改公共接口/数据结构/数据库、新增依赖或重大歧义时先确认。
  - 严守合同、任务书、外部大纲、专名与实测数据等刚性基准；代码或文档中带 `@HUMAN` 的人类批注须优先响应，严禁删除原批注，处理完成后将标记推进为 `@HUMAN[to be reviewed]` 待人类验收清理。
- **验证与止损契约**
  - 退出码为 0 不等于正确：代码须跑对应模块测试/验证，产物须做断言或抽检；同一方案失败 2 次即换思路或求助。
  - 汇报须区分已验证与未验证项，不编造路径、数值或结果，引用给出路径（必要时带行号）。
- **对外文风门禁**
  - 正式对外报告/文档去 AI 化（采用行业习惯用语，直陈事实与定量结果，禁翻译腔、网红词、机械导读与自评小结）。

## B2. 文件归属与目录约定
- **管理项目与模板项目分离**：外层维护文档放 `docs/` / `docs/dev/`，测试放 `tests/`，不向 `template/` 或 `plugins/` 写入维护产物。

## B3. 安全红线与 Git 规范
- **安全红线**：不读取、输出或提交任何密钥、令牌与密码（`.env` 仅引变量名）；未经明确同意不执行 `git push --force`、`git reset --hard`、删分支、`rm -rf`、生产环境或数据库删改。
- **Git 规范**：未经要求不自动 `commit / push`；提交信息采用 `<type>(<scope>): <描述>`，`type ∈ feat / fix / refactor / docs / test / chore`。

## B4. 主动沉淀、记忆分工与决策尊重
- **主动沉淀**：收到用户的纠偏、明确要求、隐性背景说明或共同拍板的方案后，不得只在当前回复口头答应，须主动更新至对应文档。
- **记忆分工与整理**：人类默认清楚但 AI 新开对话容易遗忘或踩坑的提醒/偏好/实操口径，按主题以多级列表写入 `A3`（不限条数，新增前须与已有条目合并归纳，根治或过时即清理）；项目推进期形成的正式架构决策、技术选型与否决方案记入 `docs/dev/decisions.md`，长期规范与结构变更同步更新 `docs/` 对应文档。
- **尊重既有决策**：不擅自推翻 `docs/dev/decisions.md` 中的已生效决策；确需变更须先征得人类同意，追加新编号并将原条目状态改为 `已被 DXXX 替代` 或 `已废弃`。
