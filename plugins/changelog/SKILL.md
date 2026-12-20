---
name: changelog
description: "结构化分级变更日志（.awkit/events.jsonl + docs/dev/changelog.md + log_tool.py）。Use when recording, querying, rendering, or validating structured project changelog events."
---

# 结构化变更日志（changelog）

- **底账**：`.awkit/events.jsonl`（追加式 JSONL，支持 Git `merge=union` 自动合并不冲突）。
- **视图**：`docs/dev/changelog.md`（由 `log_tool` 自动渲染，禁止手工修改）。
- **词表**：`.awkit/log_schema.json`（受控 `levels` / `actions` / `tags`）。

## `log_tool` 子命令与参数速查

统一调用：`awkit run changelog log_tool -- <子命令> [参数...]`（完整参数见 `-- --help`）：

| 子命令 | 职责 | 常用参数 |
|---|---|---|
| `tags` | 查看受控级别、动作与领域标签 | `--root <根>` |
| `add` | 追加事件并自动刷新 `changelog.md` | `--tool <工具名>`（或设 `AI_TOOL_NAME`）、`-l/--level <M\|C>`、`-a/--action <动作>`、`-t/--tags <t1,t2>`、`-m/--summary "<摘要>"`；可选 `--refs`、`--track`、`--ts`、`--no-render` |
| `list` | 按条件检索历史事件 | `-l/--level`、`-t/--tag`、`-a/--action`、`--tool`、`--track`、`--grep <关键词>`、`-n/--limit 30` |
| `render` | 按底账重新渲染 `docs/dev/changelog.md` | `--root <根>` |
| `validate` | 校验底账词表格式与视图同步性 | `--root <根>` |

```bash
awkit run changelog log_tool -- tags
awkit run changelog log_tool -- add --tool <工具名> -l C -a feat -t code -m "实现核心模块"
awkit run changelog log_tool -- list -l M -n 10
awkit run changelog log_tool -- validate
```
