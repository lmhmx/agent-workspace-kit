---
name: changelog
description: "结构化分级变更日志（.awkit/events.jsonl + docs/dev/changelog.md + log_tool.py）。Use when recording, querying, rendering, or validating structured project changelog events."
---

# 结构化变更日志（changelog）

- **底账**：`.awkit/events.jsonl`（追加式 JSONL，支持 Git `merge=union` 自动合并不冲突）。
- **视图**：`docs/dev/changelog.md`（由 `log_tool` 自动渲染，禁止手工修改）。
- **词表**：`.awkit/log_schema.json`（受控 `levels` / `actions` / `tags`）。

## 常用命令

```bash
# 查看受控级别、动作与领域标签
awkit run changelog log_tool -- tags

# 记录一条变更事件（自动校验词表并重渲染 docs/dev/changelog.md）
awkit run changelog log_tool -- add --tool <工具名> -l <M|C> -a <feat|fix|refine|deliver|breaking> -t <tag1,tag2> -m "<摘要>"

# 检索历史事件
awkit run changelog log_tool -- list -l M
awkit run changelog log_tool -- list -t env

# 校验底账格式与视图同步性
awkit run changelog log_tool -- validate
```
