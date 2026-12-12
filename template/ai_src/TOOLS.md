# `ai_src/` 工具渐进式索引

> **渐进式披露原则**：AI 按需检索工具，无需预读全部脚本源码。
> 1. 先在本表按**使用场景**定位脚本与依赖；
> 2. 再运行 `python ai_src/<script>.py --help` 查看精确参数；
> 3. 仅在需要二次开发或排错时再打开对应脚本源码。

<!-- KIT:TOOLS-MANAGED BEGIN -->
## 模板受管工具 🔒

| 使用场景 | 脚本 | 一句话说明 | 典型命令 / 依赖 |
|---|---|---|---|
| 开工一键状态快照 | `lint.py` | 聚合 B1 交接、专题计划、Git 与容器状态 | `python ai_src/lint.py --brief`（宿主机纯标准库） |
| 项目交付与治理体检 | `lint.py` | 动态加载 `lint_checks/` 与 `lint_config.json`（支持 `targets`），支持 `--json` 及 `--install-hook` 门禁 | `python ai_src/lint.py --only governance`（宿主机直跑） |
<!-- PACK:TOOLS -->
<!-- KIT:TOOLS-MANAGED END -->

## 项目自定义工具 ✏️

> 业务项目新增的 `ai_src/` 辅助脚本请登记于下表；模板升级时仅更新上方受管区块，严格保留本区内容。

| 使用场景 | 脚本 | 一句话说明 | 典型命令 / 依赖 |
|---|---|---|---|
