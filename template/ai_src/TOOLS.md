# `ai_src/` 工具渐进式索引

> **渐进式披露原则**：AI 按需检索工具，无需预读全部脚本源码。
> 1. 先在本表按**使用场景**定位脚本与依赖；
> 2. 再运行 `python ai_src/<script>.py --help` 查看精确参数；
> 3. 仅在需要二次开发或排错时再打开对应脚本源码。

## 工具清单

| 使用场景 | 脚本 | 一句话说明 | 典型命令 / 依赖 |
|---|---|---|---|
| 启动/进入/重建项目容器 | `docker_ctl.py` | 读取 `.docker/base/stack.json`，校验镜像内容哈希、编排多片段并支持 `freeze-base` 锁依赖 | `python ai_src/docker_ctl.py up`（宿主机 Docker） |
| 项目交付与治理体检 | `lint.py` | 动态加载 `lint_checks/` 与 `lint_config.json`，支持 `--json` 及 `--install-hook` 门禁 | `python ai_src/lint.py`（纯标准库） |
| 管理并行任务卡与边界检测 | `task_ctl.py` | 开闭 `ai_docs/tasks/<track>.md`、跨 worktree 文件边界碰撞检测与收口归档 | `python ai_src/task_ctl.py list`（纯标准库） |
| 记录或校验 AI 变更日志 | `log_tool.py` | 写入 `ai_docs/events.jsonl`、渲染 `changelog.md` 并提供跨 worktree 写锁 | `python ai_src/log_tool.py add ...`（纯标准库） |
<!-- PACK:TOOLS -->
