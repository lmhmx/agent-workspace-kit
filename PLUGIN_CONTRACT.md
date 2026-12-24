# Plugin Contract v1（插件开发与接入规范）

> 本规范定义 `agent-workspace-kit` 采用的 **零 Docker 依赖、环境无关自包含插件契约（Plugin Contract v1，`schema_version: 1`）**，同时适用于仓库内置插件（`plugins/<id>/`）与任意第三方即插即用插件（Drop-in Plugins）。

---

## 1. 设计理念与核心约束

1. **混合模式与洁净项目根**：
   - 内置插件随 `awkit` 包分发，项目只需在 `.awkit/config.json` 的 `plugins` 声明启用；本地自定义插件与单文件覆写按需位于 `.awkit/plugins/<id>/`，不污染业务目录。
   - **插件与 Docker 解耦**：插件本身不写 `Dockerfile`，不声明镜像名或派生链；插件只显式声明环境无关的 `requirements`（`python` / `apt` / `commands`）。无 Docker 时直接用于本机依赖体检与 `.venv` 安装；有 Docker 时由 `awkit/docker_base/catalog.json` 预置共享基础镜像自动按 `apt` 交集匹配并计算差量。
2. **对 `AGENTS.md` 与 `.gitignore` 零侵入**：
   - 插件不得向 `AGENTS.md` 注入段落，也不自动改写 `.gitignore`。
3. **动态查询与静态只读索引（`.awkit/PLUGINS.md`）**：
   - `awkit plugin list` 展示可用插件与能力标签；
   - `awkit plugin show <id>` 输出能力卡片与完整 `SKILL.md`（支持 `--summary` 仅看能力卡片、`--json` 输出结构化摘要、`--list` 列出文件、`<file>` 查看原文）；
   - `awkit init` / `plugin add` / `plugin remove` / `plugin sync` 自动在 `.awkit/PLUGINS.md` 生成/更新只读能力索引（无启用插件时自动删除，顶部标明请勿手改），与 `awkit check` 漂移检测联动。
4. **单文件定制覆写与显式参数输入**：
   - 通过 `awkit plugin show <id> --list` 与 `awkit plugin show <id> <rel_file>` 查看原文后，直接写入 `.awkit/plugins/<id>/<rel_file>` 即可进行单文件覆写（禁止放入 `plugin.json`，以防与内置插件 ID 冲突）。
   - 核心 `.awkit/config.json` 仅保留 `plugins`（启用插件 ID 列表）与 `checks`（项目验证命令）；全部插件工具均通过 CLI 显式传参（多参数场景可显式传入 `--config <json>` 规则文件），零隐式环境变量参数透传；跨脚本统一使用 `-o / --out` 与 `--json`。
5. **宿主机纯标准库与跨平台**：所有在宿主机执行的插件脚本（`tools`）必须仅依赖 Python 3.11+ 标准库，显式声明 UTF-8 / `utf-8-sig` 读写。

---

## 2. `plugin.json` 完整契约（`schema_version: 1`）

`awkit/plugin_schema.py` 对顶层、`contributions`、`tools[]` 与 `requirements` 全部执行**严格白名单键校验**，未知字段将直接报错。

```json
{
  "schema_version": 1,
  "id": "my-plugin",
  "name": "示例插件展示名",
  "version": "0.1.0",
  "description": "一句话说明本插件的职责与能力边界",
  "when": "可选：一句话触发条件，说明 AI 何时应激活并阅读本插件说明文档。",
  "skill": "SKILL.md",
  "contributions": {
    "tools": [
      {
        "name": "my_tool",
        "script": "scripts/my_tool.py",
        "summary": "脚本职责一句话说明",
        "usage": "awkit run my-plugin my_tool -- --help"
      }
    ],
    "requirements": {
      "python": "requirements.txt",
      "apt": "apt-packages.txt",
      "commands": ["pandoc", "ffmpeg"]
    },
    "init_files": {
      "config.example.json": "docs/dev/my_config.json"
    }
  }
}
```

- **顶层必填**：`schema_version`（固定整数 `1`）、`id`（与目录名一致）、`name`、`version`（`X.Y.Z`）、`description`。
- **顶层可选**：`when`（非空字符串）、`skill`（默认 `"SKILL.md"`，须为插件内存在的文件）。

### 三项可选扩展点（`contributions`）

1. **`tools`**：对象数组。必填 `script`（插件内相对路径）与 `summary`；可选 `name`（默认取脚本 stem，同插件内不得重复）与 `usage`（默认 `awkit run <id> <name>`）。统一由 `awkit run --list` 汇总并由 `awkit run <plugin> <tool> -- [args...]` 调度。
2. **`requirements`**：环境无关依赖声明（三项全部可选）：
   - `python`：标准 PEP 508 `requirements.txt` 相对路径（用于 `awkit plugin requirements` 本机 `.venv` 检查/安装，以及容器 `.docker/requirements.txt` 汇总）；
   - `apt`：标准 Debian `apt-packages.txt` 相对路径（用于 `awkit/docker_base/catalog.json` 预置基础镜像交集匹配与差量 `.docker/apt-packages.txt` 计算）；
   - `commands`：真实可执行命令名数组（用于本机模式 `shutil.which` 跨平台体检）。
3. **`init_files`**：`{"<插件内相对源路径>": "<项目根相对目标路径>"}`，仅在目标文件不存在时复制，归项目自由修改且卸载时不删。

---

## 3. 接入第三方插件

参照本契约与内置插件结构创建 `./my-plugin/`（须含 `plugin.json`、`SKILL.md`），然后直接安装（安装与同步时自动校验契约）：

```bash
awkit plugin add ./my-plugin --dest /path/to/my_proj
awkit plugin show my-plugin --summary --dest /path/to/my_proj
awkit plugin requirements --dest /path/to/my_proj
awkit run my-plugin my_tool --dest /path/to/my_proj -- --help
```
