---
name: agent-hooks
description: "AI 运行时护栏规则配置与调试指南（由底座 ai_src/hook_bus.py 调度：SessionStart 开工快照、PreToolUse 防篡改与高危命令阻断、Stop 交接提醒）。Use when configuring, testing, or customizing runtime guard rules wired via ai_src/hook_bus.py."
---

# AI 运行时护栏规则（agent-hooks）

本插件通过 `contributions.hooks` 向底座事件总线 `ai_src/hook_bus.py` 注册核心护栏脚本 `ai_plugins/agent-hooks/scripts/hook_guard.py`，并提供 Claude Code / Cursor 种子配置；全局治理基线见 [AGENTS.md](../../AGENTS.md)。

## 1. 底座事件总线与安全卸载架构

- `.claude/settings.json` 与 `.cursor/hooks.json` 统一调用底座受管脚本 `python ai_src/hook_bus.py <event> --format <claude|cursor>`。
- **事件串接与上下文注入**：`ai_src/hook_bus.py` 按插件 `id` 排序自动串接 `ai_plugins/*/` 下所有声明 `contributions.hooks.<event>` 的插件（含本插件与任意第三方插件），并在 `stdin` JSON 中注入归一化 `_awkit` 字段与 `ai_src/hook_utils.py` 运行路径。
- **安全卸载与防自锁保障**：
  - 即使卸载 `agent-hooks` 且当前无任何插件声明钩子，`ai_src/hook_bus.py` 也会以退出码 `0` 静默放行，绝不会触发 Cursor `failClosed: true` 锁死。
  - 本地第三方插件 `plugin.json` 写坏时，`pre-edit` 仅放行对该损坏 `plugin.json` 本身的编辑以解除死锁（受保护内置插件与其余路径仍保持 fail-closed）。

## 2. 内置护栏规则与退出码

| 子命令 | 触发时机 | 拦截与行为 |
|---|---|---|
| `session-start` | 会话启动 / 恢复 | 调用 `ai_src/lint.py --brief` 注入开工快照（含插件触发索引）；始终退出 `0` |
| `pre-edit` | `Edit`/`Write` 写入前 | 阻断改写 `ai_docs/.kit-manifest.json`、`.docker/.env`/`.env*`、模板受管 🔒 核心文件（含 `hook_bus.py`/`hook_utils.py`/`lint.py` 及内置受保护插件）、`AGENTS.md` Part A / `0. 阅读须知` 只读区以及现有 `- [U]` 人类定制条目；非空非法 `stdin` JSON 按 fail-closed 阻断（退出 `2` 并向 `stderr` 输出原因） |
| `pre-bash` | `Bash`/`Shell` 执行前 | 阻断 A3 高危命令（`git push --force`/`-f`、`git reset --hard`、`rm -rf`，含经由 `docker exec` 与 `ssh` 透传的片段）、Shell 重定向/`tee` 改写受保护文件（含 `AGENTS.md`），并在存在 `.docker/compose.yml`（Docker 模式）时自动阻断宿主机直跑 `python src/...` / `python -m src...` / `python -c` 导入 `src`（`--no-docker` 本机模式下自动放行业务 Python，其余安全护栏照常生效）；放行 `docker compose -f .docker/compose.yml exec/run`、`ai_src/`、`ai_plugins/`、`tests/`；命中退出 `2` |
| `stop` | 回合收工前 | 检测 `git status --porcelain`：`src/` 或 `docs/` 有未提交改动且 `AGENTS.md` 未更新时输出非阻断交接提醒；始终退出 `0` |

## 3. 本地自检与人工定制

```bash
# 通过底座事件总线联调全部已安装钩子插件
python ai_src/hook_bus.py session-start --format text
python ai_src/hook_bus.py pre-edit --path ai_docs/.kit-manifest.json
python ai_src/hook_bus.py pre-bash --cmd "git push --force"
python ai_src/hook_bus.py pre-bash --cmd "docker compose -f .docker/compose.yml exec box python src/train.py"
python ai_src/hook_bus.py stop --format text

# 亦可直接独立调试本插件规则脚本
python ai_plugins/agent-hooks/scripts/hook_guard.py --help
python ai_plugins/agent-hooks/scripts/hook_guard.py pre-bash --cmd "python src/train.py"
```

- **Linux / macOS 提示**：若宿主机未提供 `python` 软链（仅装有 `python3`），可直接将种子文件 `.claude/settings.json` / `.cursor/hooks.json` 中的 `python` 改为 `python3`。
- **定制与卸载**：种子文件初始化后归项目自有，可按需删改条目（Claude 本机覆写可放 `.claude/settings.local.json`）；卸载本插件执行 `awkit plugin remove agent-hooks --dest <项目路径>`。
