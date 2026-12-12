---
name: agent-hooks
description: "AI 运行时护栏规则配置、按需客户端接线（claude/cursor）与调试指南（由底座 ai_src/hook_bus.py 调度）。Use when configuring, installing client hook shims, testing, or customizing runtime guard rules wired via ai_src/hook_bus.py."
---

# AI 运行时护栏规则（agent-hooks）

本插件通过 `contributions.hooks` 向底座事件总线 `ai_src/hook_bus.py` 注册核心护栏脚本 `ai_plugins/agent-hooks/scripts/hook_guard.py`；全局治理基线见 [AGENTS.md](../../AGENTS.md)。

> **洁净根目录约定**：安装本插件**默认不会**往项目根目录写入 `.claude/` 或 `.cursor/` 目录；跨所有 AI 工具的通用硬底线由容器沙箱与 Git `pre-commit`（`python ai_src/lint.py --install-hook`）保障，仅在使用对应客户端时按下方命令按需生成接线壳文件。

## 1. 按需生成客户端接线配置

仅在当前项目实际使用 **Claude Code** 或 **Cursor** 时执行对应命令（已存在时不覆盖，加 `--force` 强制覆写；不需要时可直接删除对应目录，`lint.py --sync-plugins` 与 `awkit upgrade` 不会自动重建）：

```bash
# 仅生成 Claude Code 接线配置 -> .claude/settings.json
python ai_plugins/agent-hooks/scripts/hook_guard.py install-client claude

# 仅生成 Cursor 接线配置 -> .cursor/hooks.json
python ai_plugins/agent-hooks/scripts/hook_guard.py install-client cursor

# 同时生成上述两者
python ai_plugins/agent-hooks/scripts/hook_guard.py install-client all
```

## 2. 底座事件总线与安全卸载架构

- 按需生成的 `.claude/settings.json` / `.cursor/hooks.json` 统一调用底座受管脚本 `python ai_src/hook_bus.py <event> --format <claude|cursor>`。
- **事件串接与上下文注入**：`ai_src/hook_bus.py` 按插件 `id` 排序自动串接 `ai_plugins/*/` 下所有声明 `contributions.hooks.<event>` 的插件（含本插件与任意第三方插件），并在 `stdin` JSON 中注入归一化 `_awkit` 字段与 `ai_src/hook_utils.py` 运行路径。
- **安全卸载与防自锁保障**：
  - 即使卸载 `agent-hooks` 且当前无任何插件声明钩子，`ai_src/hook_bus.py` 也会以退出码 `0` 静默放行，绝不会触发 Cursor `failClosed: true` 锁死。
  - 本地第三方插件 `plugin.json` 写坏时，`pre-edit` 仅放行对该损坏 `plugin.json` 本身的编辑以解除死锁（受保护内置插件与其余路径仍保持 fail-closed）。

## 3. 内置护栏规则与退出码

| 子命令 | 触发时机 | 拦截与行为 |
|---|---|---|
| `session-start` | 会话启动 / 恢复 | 调用 `ai_src/lint.py --brief` 注入开工快照（含插件触发索引）；始终退出 `0` |
| `pre-edit` | `Edit`/`Write` 写入前 | 阻断改写 `ai_docs/.kit-manifest.json`、`.docker/.env`/`.env*`、模板受管 🔒 核心文件（含 `hook_bus.py`/`hook_utils.py`/`lint.py` 及内置受保护插件）、`AGENTS.md` Part A / `0. 阅读须知` 只读区以及现有 `- [U]` 人类定制条目；非空非法 `stdin` JSON 按 fail-closed 阻断（退出 `2` 并向 `stderr` 输出原因） |
| `pre-bash` | `Bash`/`Shell` 执行前 | 阻断 A3 高危命令（`git push --force`/`-f`、`git reset --hard`、`rm -rf`，含经由 `docker exec` 与 `ssh` 透传的片段）、Shell 重定向/`tee` 改写受保护文件（含 `AGENTS.md`），并在存在 `.docker/compose.yml`（Docker 模式）时自动阻断宿主机直跑 `python src/...` / `python -m src...` / `python -c` 导入 `src`（`--no-docker` 本机模式下自动放行业务 Python，其余安全护栏照常生效）；放行 `docker compose -f .docker/compose.yml exec/run`、`ai_src/`、`ai_plugins/`、`tests/`；命中退出 `2` |
| `stop` | 回合收工前 | 检测 `git status --porcelain`：`src/` 或 `docs/` 有未提交改动且 `AGENTS.md` 未更新时输出非阻断交接提醒；始终退出 `0` |

## 4. 本地自检与人工定制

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

- **Linux / macOS 提示**：若宿主机未提供 `python` 软链（仅装有 `python3`），可直接将按需生成的 `.claude/settings.json` / `.cursor/hooks.json` 中的 `python` 改为 `python3`。
- **定制与卸载**：按需生成的接线文件归项目自有，可按需删改（Claude 本机覆写可放 `.claude/settings.local.json`）；卸载本插件执行 `awkit plugin remove agent-hooks --dest <项目路径>`。
