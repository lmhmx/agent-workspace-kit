---
name: changelog
description: "结构化分级变更日志工作流（ai_docs/events.jsonl 底账、ai_docs/log_schema.json 词表、ai_docs/changelog.md 自动视图渲染与校验）。Use when adding, listing, rendering, or validating structured project changelog events."
---

# 结构化分级变更日志（changelog）

实质变更或阶段收工时，通过 `ai_plugins/changelog/scripts/log_tool.py`（宿主机纯标准库）记录结构化事件并自动刷新 `ai_docs/changelog.md`；全局交接约定见 [AGENTS.md](../../AGENTS.md)。

## 1. 数据分工与只读原则

- `ai_docs/events.jsonl`：追加式事件底账（事实源，配合 `ai_docs/.gitattributes` 支持 `merge=union`）。
- `ai_docs/log_schema.json`：受控级别（`M`/`C`）、动作类型与领域标签词表（其他插件声明的 `contributions.log_tags` 会在同步时自动合入）。
- `ai_docs/changelog.md`：由 `log_tool.py` 自动生成的 Markdown 视图，**禁止手工编辑**。

## 2. 常用命令（宿主机项目根目录）

```bash
# 查看受控级别、动作与领域标签词表
python ai_plugins/changelog/scripts/log_tool.py tags

# 追加常规变更 [C] 或里程碑 [M]（自动渲染 ai_docs/changelog.md）
python ai_plugins/changelog/scripts/log_tool.py add \
  --tool Antigravity -l C -a feat -t code -m "实现数据清洗与基准评估脚本"
python ai_plugins/changelog/scripts/log_tool.py add \
  --tool Antigravity -l M -a deliver -t docs -m "完成首版实验交付件验收" --refs D002

# 按级别、标签或关键词检索历史事件
python ai_plugins/changelog/scripts/log_tool.py list -l M
python ai_plugins/changelog/scripts/log_tool.py list -t code --grep "评估"

# 重新渲染视图与全量一致性校验
python ai_plugins/changelog/scripts/log_tool.py render
python ai_plugins/changelog/scripts/log_tool.py validate
```

## 3. 写入约定

- 必须通过 `--tool <工具名>`（或环境变量 `AI_TOOL_NAME`）标明执行工具。
- 单条事件选 1–2 个已注册标签，摘要简洁聚焦事实（默认 ≤ 100 字）；涉及架构/口径决策时用 `--refs DXXX` 关联 `ai_docs/decisions.md`。
- 微小改动（错别字、纯问答、只读排查）无需记日志。
