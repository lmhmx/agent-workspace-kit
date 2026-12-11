# {{PROJECT_NAME}}

基于 Docker 容器沙箱与 `AGENTS.md` 直线化规范搭建的多 AI 协作项目。

> **AI 操作规范入口**：参与本项目的任何 AI 工具开始任务前，必须先完整阅读 [AGENTS.md](AGENTS.md) 并严格遵守其中的全部操作规范、容器约定与交接流程。

## 快速上手（常用命令）

在项目根目录运行：

```powershell
# 开工一键状态快照与治理门禁（宿主机直跑，纯标准库）
python ai_src/lint.py --brief
python ai_src/lint.py --only governance

# 自动检查/补建基础镜像（含级联哈希校验）并启动本项目容器
python ai_src/docker_ctl.py up
# 可选：从已构建基础镜像导出 pip freeze 锁文件固化依赖版本
python ai_src/docker_ctl.py freeze-base

# 安装 Git pre-commit 自动治理门禁钩子（提交前自动检查 AGENTS/任务卡）
python ai_src/lint.py --install-hook

# 在容器内执行业务脚本与全量模块化质检
docker exec {{CONTAINER_NAME}} python /workspace/src/<script>.py
docker exec {{CONTAINER_NAME}} python /workspace/ai_src/lint.py
docker exec {{CONTAINER_NAME}} python /workspace/ai_src/lint.py --list
docker exec {{CONTAINER_NAME}} python /workspace/ai_src/lint.py --json

# 新增本项目专属 Python 包或 Linux 系统软件（仅增量重建本项目镜像，不改共用底座）
python ai_src/docker_ctl.py add-pkg scikit-learn
python ai_src/docker_ctl.py add-pkg --apt graphviz

# 并行多会话任务卡开卡、边界检测与收口归档
python ai_src/task_ctl.py new solver-a --files "src/solver/**" --goal "实现求解器"
python ai_src/task_ctl.py check --track solver-a
python ai_src/task_ctl.py close solver-a

# 结构化分级日志记账、查询与校验（宿主机直跑，纯标准库）
python ai_src/log_tool.py tags
python ai_src/log_tool.py add --tool <工具名> -l C -a feat -t code -m "实现核心模块"
python ai_src/log_tool.py list -l M

# 关闭容器（项目文件完整保留）
python ai_src/docker_ctl.py down
```

## 质检、容器边界与依赖定制说明

- **质检模块与升级清单**：`ai_src/lint_checks/` 与 `ai_docs/lint_config.json` 可由本项目自由定制；`ai_docs/kit_manifest.json` 记录模板基线与受管文件哈希，支持安全同步上游底座更新。
- **隔离依赖与多片段编排**：新增 Python 包写入 `.docker/requirements.txt`，Linux 软件写入 `.docker/apt-packages.txt`；各能力包通过 `.docker/compose.<pack>.yml` 叠加，本机临时覆写可放 `.docker/compose.local.yml`（已忽略）。
- **只读输入与安全边界**：`reference/` 以 `:ro` 只读挂载至容器 `/workspace/reference`。容器提供项目运行时环境固化与脚本爆炸半径隔离，AI 工具本体仍运行于宿主机。

## 人类如何参与与定制规则

### 文件维护分工一览

| 区域 | 典型文件 | 谁来维护 | 说明 |
|---|---|---|---|
| **人类主控区** | `src/`、`docs/`、`AGENTS.md` 中的 `[U]` 条目 | 人类（或按指令让 AI 改） | 带 `[U]` 条目 AI 绝不删改，且升级模板时保留 |
| **AI 主维护区** | `AGENTS.md` B1、`ai_docs/decisions.md`、`tasks/`、`events.jsonl` | AI | 人类无需手写，收工时由 AI 自动维护与记账 |
| **机器生成区** | `ai_docs/changelog.md`、`ai_docs/kit_manifest.json` | 脚本自动生成 | 禁止手工编辑；由 `log_tool.py` / 升级脚本维护 |
| **只读输入防线** | `reference/`、`AGENTS.md` Part A 🔒 | 物理/门禁锁定 | 原始资料 `:ro` 挂载；Part A 由模板统一升级 |

### 4 条极简定制指南

1. **加长期规矩**：无需改动 `Part A`，直接在 `AGENTS.md` **B2** 追加一行 `- [U] 你的规则`（优先级高于 Part A，A3 安全红线除外；且免受日期/字数格式告警）。
2. **调质检开关或词表**：编辑 `ai_docs/lint_config.json`（或直接对 AI 说“把 XXX 加入项目禁用词/白名单”）。
3. **记账署名**：手改后若需记入日志可用 `--tool Human`；日常改动直接交给 AI 代记即可。
4. **紧急跳过门禁**：若安装了 `pre-commit` 钩子但需临时提交草稿，可用 `git commit --no-verify`。

## 常用 AI 协作提示词速查（人工操作指南）

- **单会话新任务开工**：`请先阅读 AGENTS.md 并运行 python ai_src/lint.py --brief，确认状态后按 B1 下一步开展 <任务描述>。`
- **开启多 AI / 多会话并行**：`本次进入并行模式，你的轨道名为 <track>，请先运行 python ai_src/task_ctl.py new <track> --files "<目录或文件glob>" --goal "<目标>" 认领任务卡，设置 AI_TRACK=<track> 并严格在边界内工作。`
- **阶段收口与汇总**：`各并行轨道已提交，请运行 python ai_src/task_ctl.py close <track> 归档任务卡，并将待升格决策与最新交付状态统一汇总至 AGENTS.md B1 / ai_docs/decisions.md，最后运行 lint.py 校验。`
