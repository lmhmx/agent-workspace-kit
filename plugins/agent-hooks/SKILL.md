---
name: agent-hooks
description: "AI 运行时护栏规则配置、按需客户端接线（claude/cursor）与调试指南（由底座 awkit hook 调度）。Use when configuring, installing client hook shims, testing, or customizing runtime guard rules wired via awkit hook."
---

# AI 运行时护栏规则（agent-hooks）

本插件通过 `contributions.hooks` 向底座事件总线 `awkit hook` 注册核心护栏脚本 `scripts/hook_guard.py`；全局治理基线见 [AGENTS.md](../../AGENTS.md)。

> **洁净根目录约定**：启用本插件**默认不会**往项目根目录写入 `.claude/` 或 `.cursor/` 目录；跨所有 AI 工具的通用硬底线由容器沙箱与 Git `pre-commit`（`awkit hook install git`）保障，仅在使用对应客户端时通过统一的 `awkit hook install` 按需生成接线壳文件。

## 1. 按需安装/卸载钩子接线配置

通过底座统一入口 `awkit hook install | uninstall` 管理 Git `pre-commit` 与 **Claude Code** / **Cursor** 客户端接线（已存在时不覆盖，加 `--force` 强制覆写；卸载用 `awkit hook uninstall <target>`）：

```bash
# 安装 Git pre-commit 治理门禁钩子
awkit hook install git

# 生成 Claude Code / Cursor 接线配置 -> .claude/settings.json / .cursor/hooks.json
# （在 Conda / venv 或全局 PATH 无 awkit 时自动绑定当前 Python 解释器防 GUI 锁死；入库共享配置可加 --portable）
awkit hook install claude
awkit hook install cursor
awkit hook install cursor --portable --force

# 一键安装全部可用钩子（claude + cursor + git pre-commit）
awkit hook install all
```

## 2. 底座事件总线与安全卸载架构

- 按需生成的 `.claude/settings.json` / `.cursor/hooks.json` 统一调用底座受管命令 `awkit hook <event> --format <claude|cursor>`（隔离环境下自动展开为 `"<python>" -m awkit hook ...`）。
- **事件串接与上下文注入**：`awkit hook` 按插件 `id` 排序自动串接全部活跃插件（含内置与 `.awkit/plugins/*/` 本地插件）声明的 `contributions.hooks.<event>`，并在 `stdin` JSON 中注入归一化 `_awkit` 字段与 `AWKIT_PROJECT_ROOT` 环境变量。
- **安全卸载与防自锁保障**：
  - 即使禁用 `agent-hooks` 且当前无任何插件声明钩子，`awkit hook` 也会以退出码 `0` 静默放行，绝不会触发 Cursor `failClosed: true` 锁死。
  - 本地第三方插件 `plugin.json` 写坏时，`pre-edit` 仅放行对该损坏 `plugin.json` 本身的编辑以解除死锁（受保护内置插件与其余路径仍保持 fail-closed）。

## 3. 内置护栏规则与退出码

| 子命令 | 触发时机 | 拦截与行为 |
|---|---|---|
| `session-start` | 会话启动 / 恢复 | 调用 `awkit brief` 注入开工快照（含活跃插件索引）；始终退出 `0` |
| `pre-edit` | `Edit`/`Write` 写入前 | 阻断改写 `.awkit/manifest.json`、`.docker/.env`/`.env*`、`.git/*`、客户端钩子/任务配置、桥接入口文件、模板受管 🔒 核心文件、`AGENTS.md` 只读区与 `- [U]` 人类条目、`reference/` 只读资料、`releases/` 既有冻结文件，以及误删 `README.md` `## 当前进展` 交接章节；支持子 Agent 与并发写范围硬隔离（见下）；命中退出 `2` |
| `pre-bash` | `Bash`/`Shell` 执行前 | 阻断高危命令（`git push --force`/`-f`、`git reset --hard`、`git checkout/restore` 受保护文件、`rm -rf` 及删除受保护文件，含 `docker exec` 与 `ssh` 透传片段）、护栏自毁命令（`awkit hook uninstall`、`awkit upgrade --force`、`awkit plugin remove agent-hooks\|remote-docker`）、Shell 重定向/`tee`/`cp`/`mv`/`sed -i` 改写或删除受保护文件（含 `reference/` 全只读与 `releases/` 既有冻结文件防覆写/防删），并在存在 `.docker/compose.yml`（Docker 模式）时阻断宿主机直跑 `python src/...`（`--no-docker` 自动放行）；命中退出 `2` |
| `stop` | 回合收工前 | 检测 `git status --porcelain`：业务代码或业务文档（排除 `docs/dev/` 元文档）有未提交改动且交接文件未更新时输出非阻断提醒；始终退出 `0` |

### 多 Agent 并行硬隔离环境变量（按需启用）

- `AWKIT_AGENT_ROLE=subagent`：执行 B4“父子 Agent 单一写口”机器护栏，在 `pre-edit` 与 `pre-bash` 硬阻断子 Agent 改写 `README.md`、`AGENTS.md`、`docs/dev/decisions.md`、`docs/dev/issues.md`、`docs/dev/changelog.md` 与 `.awkit/`（放行 `.awkit/tmp/` 草稿目录）。
- `AWKIT_WRITE_SCOPE=src/sim,docs/ch3.md`：按逗号分隔前缀锁定当前会话允许写入的目录/文件范围（`.awkit/tmp/` 始终放行），防止并行会话相互踩踏。

## 4. 本地自检与人工定制

```bash
# 通过底座事件总线联调全部活跃钩子插件
awkit hook session-start --format text
awkit hook pre-edit --path .awkit/manifest.json
awkit hook pre-bash --cmd "git push --force"
awkit hook pre-bash --cmd "docker compose -f .docker/compose.yml exec box python src/train.py"
awkit hook stop --format text

# 亦可直接独立调试本插件规则脚本
awkit run agent-hooks hook_guard -- --help
awkit run agent-hooks hook_guard -- pre-bash --cmd "python src/train.py"
```

- **定制与卸载**：按需生成的接线文件归项目自有，可按需删改（Claude 本机覆写可放 `.claude/settings.local.json`）；禁用本插件执行 `awkit plugin remove agent-hooks --dest <项目路径>`。
