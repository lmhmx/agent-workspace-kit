# `.awkit/scripts/` 工具渐进式索引

> **渐进式披露原则**：AI 按需检索工具，无需预读全部脚本源码。
> 1. 先在本表或运行 `awkit tools` 按**使用场景**定位项目自建脚本与已安装插件工具；
> 2. 再运行 `<command> --help` 查看精确参数；
> 3. 仅在需要二次开发或排错时再打开对应脚本源码。

<!-- KIT:TOOLS-MANAGED BEGIN -->
## `awkit` CLI 受管速查 🔒

| 使用场景 | 命令 | 一句话说明 |
|---|---|---|
| 开工一键状态快照 | `awkit brief` | 聚合 `README.md` 进展与聚焦任务、已安装插件路由、专题计划、Git 与容器状态 |
| 项目交付与治理体检 | `awkit lint` | 自动加载 `.awkit/scripts/` 与 `.awkit/plugins/` 质检模块，支持 `--only`、`--json` |
| 动态工具总清单 | `awkit tools` | 动态汇总全部已安装 `.awkit/plugins/<id>/` 声明的工具入口（支持 `--json`） |
| 宿主机插件同步 | `awkit plugin sync` | 同步 `.agents/skills/` 薄存根、`.docker/compose.yml` 插件编排区块、工作区种子与日志标签 |
| 综合健康诊断 | `awkit doctor` | 诊断受管清单、插件、治理规则、Git 与 Docker 环境状态 |
| 查看完整 CLI 用法 | `awkit --help` | 查看 `init` / `upgrade` / `check` / `scan` / `plugin` 等全部子命令 |

> 已安装扩展插件（`.awkit/plugins/<id>/`）的工具入口由 `awkit tools` 自动聚合展示，无需手工写入本表。
<!-- KIT:TOOLS-MANAGED END -->

## 项目自定义工具 ✏️

> 业务项目新增的 `.awkit/scripts/` 辅助脚本请登记于下表；模板升级时仅更新上方受管区块，严格保留本区内容。

| 使用场景 | 脚本 | 一句话说明 | 典型命令 / 依赖 |
|---|---|---|---|
