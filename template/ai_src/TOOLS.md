# `ai_src/` 工具渐进式索引

> **渐进式披露原则**：AI 按需检索工具，无需预读全部脚本源码。
> 1. 先在本表或运行 `python ai_src/lint.py --tools` 按**使用场景**定位底座与已安装插件脚本；
> 2. 再运行 `python <script> --help` 查看精确参数；
> 3. 仅在需要二次开发或排错时再打开对应脚本源码。

<!-- KIT:TOOLS-MANAGED BEGIN -->
## 模板受管工具 🔒

| 使用场景 | 脚本 | 一句话说明 | 典型命令 / 依赖 |
|---|---|---|---|
| 开工一键状态快照 | `ai_src/lint.py` | 聚合 B1 交接、已安装插件激活路由、专题计划、Git 与容器状态 | `python ai_src/lint.py --brief`（宿主机纯标准库） |
| 项目交付与治理体检 | `ai_src/lint.py` | 自动发现 `ai_src/lint_checks/` 与 `ai_plugins/` 质检模块，支持 `--json` 及 `--install-hook` | `python ai_src/lint.py --only governance`（宿主机直跑） |
| 动态工具总清单 | `ai_src/lint.py` | 动态汇总底座工具与全部已安装 `ai_plugins/<id>/` 声明的工具入口 | `python ai_src/lint.py --tools`（支持 `--json`） |
| 宿主机插件同步 | `ai_src/lint.py` | 同步 `.agents/skills/` 薄存根、`.docker/compose.yml` `include:`、`.gitignore` 插件区块、工作区种子与日志标签 | `python ai_src/lint.py --sync-plugins`（宿主机纯标准库） |
| 插件运行时钩子总线 | `ai_src/hook_bus.py` | 供 Claude Code / Cursor 调用，按插件 `id` 顺序分发并归一化 `session-start/pre-edit/pre-bash/stop` 钩子事件 | `python ai_src/hook_bus.py --help`（宿主机纯标准库） |

> 已安装扩展插件（`ai_plugins/<id>/`）的工具入口由 `python ai_src/lint.py --tools` 自动聚合展示，无需手工写入本表。
<!-- KIT:TOOLS-MANAGED END -->

## 项目自定义工具 ✏️

> 业务项目新增的 `ai_src/` 辅助脚本请登记于下表；模板升级时仅更新上方受管区块，严格保留本区内容。

| 使用场景 | 脚本 | 一句话说明 | 典型命令 / 依赖 |
|---|---|---|---|
