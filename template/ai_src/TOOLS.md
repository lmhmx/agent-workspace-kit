# `ai_src/` 工具渐进式索引

> **渐进式披露原则**：AI 按需检索工具，无需预读全部脚本源码。
> 1. 先在本表按**使用场景**定位脚本与依赖；
> 2. 再运行 `python ai_src/<script>.py --help` 查看精确参数；
> 3. 仅在需要二次开发或排错时再打开对应脚本源码。

<!-- KIT:TOOLS-MANAGED BEGIN -->
## 模板受管工具 🔒

| 使用场景 | 脚本 | 一句话说明 | 典型命令 / 依赖 |
|---|---|---|---|
| 开工一键状态快照 | `lint.py` | 聚合 B1 交接、活跃任务卡、专题计划、Git/容器状态与最近日志 | `python ai_src/lint.py --brief`（宿主机纯标准库） |
| 项目交付与治理体检 | `lint.py` | 动态加载 `lint_checks/` 与 `lint_config.json`（支持 `targets`），支持 `--json` 及 `--install-hook` 门禁 | `python ai_src/lint.py --only governance`（宿主机直跑） |
| 启动/执行/锁依赖容器 | `docker_ctl.py` | 读取 `stack.json`，校验级联哈希，提供 `exec`（隔离 worktree 容器并透传 `AI_TRACK`）与 `freeze` 锁依赖 | `python ai_src/docker_ctl.py exec -- <cmd>`（宿主机 Docker） |
| 管理并行任务卡与边界检测 | `task_ctl.py` | 开闭 `ai_docs/tasks/<track>.md`、`--staged` 越界检测、`prune`/`drop` 清理僵死卡与收口归档 | `python ai_src/task_ctl.py list`（宿主机纯标准库） |
| 记录或校验 AI 变更日志 | `log_tool.py` | 写入 `ai_docs/events.jsonl`、渲染 `changelog.md` 并提供跨 worktree 写锁 | `python ai_src/log_tool.py add ...`（宿主机纯标准库） |
<!-- PACK:TOOLS -->
<!-- KIT:TOOLS-MANAGED END -->

## 项目自定义工具 ✏️

> 业务项目新增的 `ai_src/` 辅助脚本请登记于下表；模板升级时仅更新上方受管区块，严格保留本区内容。

| 使用场景 | 脚本 | 一句话说明 | 典型命令 / 依赖 |
|---|---|---|---|
