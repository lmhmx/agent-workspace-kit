# Plugin Contract v1（`v0.6.0` 插件开发与接入规范）

> 本规范定义 `agent-workspace-kit` 自 `v0.6.0` 起采用的 **VS Code 风格自包含插件契约（Plugin Contract v1）**，同时适用于仓库内置插件（`plugins/<id>/`）与任意第三方即插即用插件（Drop-in Plugins）。

---

## 1. 设计理念与核心约束

1. **目录即边界与洁净项目根**：
   - 每个插件全部文件完整收敛在派生项目的 `ai_plugins/<id>/` 目录下，移除该目录即可彻底卸载，不污染 `ai_src/` 或其他业务目录。
   - 派生项目根目录仅保留 3 个核心文件（`AGENTS.md`、`README.md`、`.gitignore`）；容器编排、忽略白名单与本机容器变量统一收敛至 `.docker/compose.yml`、`.docker/Dockerfile.dockerignore` 与 `.docker/.env`。
2. **对 `AGENTS.md` 与 `TOOLS.md` 零侵入**：插件不得向 `AGENTS.md` 或 `ai_src/TOOLS.md` 注入段落或占位槽位（`v0.6.0` 已彻底移除 `<!-- PACK:... -->` 槽位）。
3. **懒加载按需激活（Lazy Activation）**：
   - 宿主同步命令（`python ai_src/lint.py --sync-plugins` 或 `awkit plugin sync`）为每个已安装插件在 `.agents/skills/<id>/SKILL.md` 生成极薄 AAIF 触发桩（仅含 `activation.when` 与指向 `ai_plugins/<id>/<skill>` 的相对链接）。
   - `python ai_src/lint.py --brief` 动态输出 `[已安装插件 (N)]` 单行触发索引（`- <id>: <when> -> ai_plugins/<id>/<skill>`）。
   - AI 会话默认不预读任何插件目录，仅在当前任务命中 `activation.when` 时才按需打开对应 `SKILL.md`。
4. **宿主机纯标准库与跨平台**：所有在宿主机执行的插件脚本（`checks`、`tools`、`hooks`）必须仅依赖 Python 3.11+ 标准库，显式声明 UTF-8 / `utf-8-sig` 读写，兼容 Windows / Linux / macOS，且安全/治理检查须遵循 **fail-closed** 原则。

---

## 2. `plugin.json` 完整契约（`schema_version: 1`）

每个插件根目录**必须**包含 `plugin.json`：

```json
{
  "schema_version": 1,
  "id": "my-plugin",
  "name": "示例插件展示名",
  "version": "1.0.0",
  "requires_kit": ">=0.6.0",
  "description": "一句话说明本插件的职责与能力边界",
  "activation": {
    "when": "一句话触发条件，说明 AI 何时应激活并阅读本插件 SKILL.md。",
    "skill": "SKILL.md"
  },
  "contributions": {
    "checks": {
      "dir": "checks",
      "enable": ["my_check"],
      "on_demand": [],
      "default_options": {}
    },
    "tools": [
      {
        "scenario": "使用场景（一句话）",
        "script": "scripts/my_tool.py",
        "summary": "脚本职责一句话说明",
        "usage": "python ai_plugins/my-plugin/scripts/my_tool.py --help"
      }
    ],
    "hooks": {
      "session-start": "scripts/my_hook.py",
      "pre-edit": "scripts/my_hook.py",
      "pre-bash": "scripts/my_hook.py",
      "stop": "scripts/my_hook.py"
    },
    "docker": {
      "base_image": "common-ai-custom:0.6",
      "requirements_file": "requirements.txt",
      "apt_packages_file": "apt-packages.txt",
      "compose_file": "compose.plugin.yml",
      "needs_host_fonts": false,
      "empty_fonts_dir": "docker/empty_fonts"
    },
    "workspace_seeds": {
      "seed/config.json": "ai_docs/my_config.json"
    },
    "gitignore": [
      "# my-plugin 中间产物",
      "*.mycache"
    ],
    "log_tags": {
      "mytag": "本插件关联的变更日志领域标签说明"
    }
  }
}
```

### 2.1 必填字段与命名规则

| 字段 | 类型 | 规则 |
|---|---|---|
| `schema_version` | `int` | 必须为 `1` |
| `id` | `str` | 匹配 `^[a-z0-9][a-z0-9_-]{0,39}$`，且**必须与所在目录名完全一致** |
| `name` | `str` | 非空展示名称 |
| `version` | `str` | 语义化版本号（如 `"1.0.0"`） |
| `requires_kit` | `str` | 兼容模板基线约束（如 `">=0.6.0"`、`"==0.6.0"`） |
| `description` | `str` | 非空一句话功能简介 |
| `activation.when` | `str` | 非空单句触发条件（写入 `.agents/skills/<id>/SKILL.md` 与 `lint.py --brief`） |
| `activation.skill` | `str` | 指向插件内工作流文档的相对路径（如 `"SKILL.md"`），文件必须存在 |

### 2.2 七项可选扩展点（`contributions`）

`contributions` 及其全部子键均可选，按需声明：

1. **`checks`**（模块化质检插件）
   - `dir`：包含 `check_*.py` 的插件内相对目录；`enable`：默认随 `python ai_src/lint.py` 启用的常驻检查模块名列表；`on_demand`：按 CLI 参数（`CLI_TRIGGERS`）、`lint_config.json` 中非空 `targets.<name>` 或 `--only <name>` 按需激活的检查模块名列表（如 `report-cn` 的 `markdown`/`tex`/`docx`/`pptx`，避免裸跑 `lint.py` 刷出无意义的 `[SKIP]` 噪音）。`enable` 与 `on_demand` 不可重叠，且全局不得与内置 `governance` 或其他插件重名。
   - `default_options`：按 `plugin_id` 严格隔离作用域的默认参数（仅对本插件检查器生效，不污染其他插件或 `governance`），优先级：`plugin.default_options < lint_config.json options < plugins.<id> < options.<check_name>`。
   - `ai_src/lint.py` 自动扫描 `ai_plugins/<id>/<dir>/check_*.py`，无需手动改配置即可即插即用。
2. **`tools`**（动态工具索引）
   - 对象数组，每项包含 `scenario`、`script`（插件内存在的文件相对路径）、`summary`、`usage`。
   - 运行 `python ai_src/lint.py --tools [--json]` 时与核心工具表动态聚合展示。
3. **`hooks`**（底座运行时钩子事件总线）
   - 键取自 `session-start`、`pre-edit`、`pre-bash`、`stop`，值为插件内 Python 脚本相对路径。
   - 通用底座内置受管事件总线 `ai_src/hook_bus.py`（配合共享辅助 `ai_src/hook_utils.py`），**即使未安装 `agent-hooks` 插件**，任何声明 `contributions.hooks.<event>` 的第三方插件也可直接经由 `ai_src/hook_bus.py` 原生生效；若当前 0 个插件声明某事件，`hook_bus.py` 以退出码 `0` 静默放行，卸载 `agent-hooks` 绝不会导致 Cursor `failClosed: true` 锁死；若本地第三方插件的 `plugin.json` 写坏，`pre-edit` 放行对该损坏 `plugin.json` 本身的编辑以解除死锁（受保护内置插件与其余路径保持 fail-closed）。
   - **调度、归一化信封与传参契约**：`ai_src/hook_bus.py` 按插件 `id` 字典序依次执行：
     - `python <script> <event> --root <root> --format <fmt>`（`pre-edit` 透传 `--path <target>`，`pre-bash` 透传 `--cmd <command>`）
     - 通过 `stdin` 透传原始 Claude / Cursor JSON 负载，并统一注入归一化字段 `"_awkit": {"version": 1, "event": ..., "root": ..., "format": ..., "path": ..., "rel_path": ..., "command": ...}`；同时将 `ai_src/` 注入 `PYTHONPATH`（便于复用 `hook_utils.py`）并设置 `AWKIT_HOOK_BUS_ACTIVE=1` 防止递归调用。
   - **退出码与输出约定**：
     - `pre-edit` / `pre-bash`：退出 `0` 放行；任一插件钩子退出非零（推荐 `2`）即立刻短路阻断（总线返回 `2` 并透传其 `stderr` 原因）。
     - `session-start` / `stop`：永不阻断会话（总线始终退出 `0`）；各插件向 `stdout` 输出的纯文本或 JSON（`hookSpecificOutput.additionalContext` / `additional_context` / `systemMessage` / `user_message`）会被合并到单份钩子响应中。
4. **`docker`**（统一单容器 `box` 分层构建模型）
   - **严格依赖文件名契约（校验器强制执行）**：
     - 若声明 `requirements_file`，其规范化相对路径**必须严格为 `"requirements.txt"`**（且文件位于插件根目录 `ai_plugins/<id>/requirements.txt`）；
     - 若声明 `apt_packages_file`，其规范化相对路径**必须严格为 `"apt-packages.txt"`**（且文件位于插件根目录 `ai_plugins/<id>/apt-packages.txt`）。
     - 此约束与 `.docker/Dockerfile.dockerignore` 白名单及 `.docker/Dockerfile` 自动收集规则精确对齐，杜绝因自定义子路径导致依赖被静默漏装。
   - **专用基础镜像与字体挂载（统一单容器 `box`）**：
     - 若插件需要专用重型系统工具链（如 `report-cn` 的 TeX Live / LibreOffice / Pandoc），可声明 `base_image`（如 `"common-ai-report:0.6"`）与 `compose_file`（如 `"compose.plugin.yml"`，仅定义 `--profile base` 构建服务）。
     - 插件同步会自动更新 `.docker/compose.yml` 中的 `# KIT:PLUGINS-INCLUDE`、`# KIT:BOX-BASE-IMAGE` 与 `# KIT:BOX-VOLUMES` 三个受管区块：将项目唯一主容器 `box` 的 `BASE_IMAGE` 切换为插件声明的基础镜像，并在 `needs_host_fonts: true` 时自动为 `box` 追加 `${HOST_FONTS_DIR:-../ai_plugins/<id>/<empty_fonts_dir>}:/usr/local/share/fonts/hostfonts:ro` 只读字体挂载（卸载插件时自动回退为默认基础镜像并清空挂载）。
     - 所有日常执行命令统一使用 `docker compose -f .docker/compose.yml exec box ...`，无需引入多套容器服务名或侧车命令；多插件声明不同 `base_image` 时冲突检测器自动拦截。
5. **`workspace_seeds`**（项目工作区种子文件）
   - 映射 `{"<插件内相对源路径>": "<项目根相对目标路径>"}`。初始化或执行同步时**仅在目标文件不存在时复制**，绝不覆盖用户已定制的文件。
6. **`gitignore`**（托管忽略规则区块）
   - 字符串数组，由 `lint.py --sync-plugins` / `awkit` 幂等同步写入项目根 `.gitignore` 的 `# KIT:PLUGINS-GITIGNORE BEGIN ... END` 区块，天然覆盖初始化、Drop-in 接入、插件升级更新与卸载自动清理，且绝不触碰区块外的用户自定义规则。
7. **`log_tags`**（变更日志领域标签）
   - 映射 `{"<tag>": "<中文说明>"}`，若项目存在 `ai_docs/log_schema.json`（如安装了 `changelog` 插件），同步时自动合并注册。

---

## 3. 安全边界、冲突检测与单源校验

- **单源运行时**：Plugin Contract v1 的校验、目录摘要、冲突检测与同步逻辑唯一实现于 `template/ai_src/lint_checks/_plugin_runtime.py`，由项目内 `lint.py` / `check_governance.py` 与外层 `awkit` 引擎共同复用，消除双套漂移。
- **路径防穿越**：所有声明的源路径与目标路径均禁止绝对路径（`/`、`C:\...`）、禁止 `..` 上溯，且源文件必须实际存在于 `ai_plugins/<id>/` 内部。
- **冲突检测**：安装与治理体检自动拦截重复 `id`、重复 `checks.enable`/`on_demand` 名称（含静态 AST 检查 `NAME`）、重复 `workspace_seeds` 目标路径、多插件 `docker.base_image` 冲突，以及与保留服务（`base-image`、`box`）或其他插件 `compose_file` 之间的 Compose 服务名冲突。
- **目录摘要与升级策略**：`ai_docs/.kit-manifest.json`（`schema_version: 2`）按 `plugins.<id> = {version, source, digest}` 记录插件状态；`digest` 为确定性目录 SHA-256（按排序后的相对 POSIX 路径与规范化换行字节计算，忽略 `__pycache__`/`*.pyc`/`*.pyo`）。
  - `source: "builtin"`：升级模板时自动比对目录摘要，未改动则静默升级，本地改动则生成冲突提示。
  - `source: "local"` 或手动放入 `ai_plugins/` 的第三方插件：升级模板时原样保留，绝不覆写。
- **薄桩与 Compose 同步保护**：`.agents/skills/<id>/SKILL.md` 由 `<!-- AUTO-GENERATED BY KIT PLUGIN SYNC; DO NOT EDIT MANUALLY -->` 标记，清理过期桩时不触碰人工编写的自定义技能；`.docker/compose.yml` 校验哈希时自动归一 `# KIT:PLUGINS-INCLUDE`、`# KIT:BOX-BASE-IMAGE` 与 `# KIT:BOX-VOLUMES` 三个受管区块，避免同步插件触发误报漂移。

---

## 4. 快速创建第三方插件（Quickstart）

### 方式 A：使用 `awkit plugin new` 一键生成脚手架（推荐）

```bash
# 生成含质检模块、钩子脚本与 Docker 增量依赖骨架的独立插件目录
awkit plugin new secret-guard --dest . --name "敏感文件扩展守卫" --with-check --with-hook --with-docker

# 或直接生成并安装同步到已有派生项目（自动写入 ai_plugins/secret-guard/、同步薄桩并登记为 local 插件）
awkit plugin new secret-guard --dest /path/to/my_proj --with-check --with-hook --install
```

### 方式 B：手工创建最小 3 文件插件

```text
secret-guard/
├── plugin.json
├── SKILL.md
└── checks/
    └── check_secret_guard.py
```

`secret-guard/plugin.json`：

```json
{
  "schema_version": 1,
  "id": "secret-guard",
  "name": "敏感文件扩展守卫",
  "version": "1.0.0",
  "requires_kit": ">=0.6.0",
  "description": "检测业务目录中遗留的明文凭证文件",
  "activation": {
    "when": "排查仓库敏感文件或调整安全守卫规则时激活。",
    "skill": "SKILL.md"
  },
  "contributions": {
    "checks": {
      "dir": "checks",
      "enable": ["secret_guard"],
      "default_options": { "blocked_suffixes": [".p12", ".pfx"] }
    }
  }
}
```

`secret-guard/SKILL.md`：

```markdown
---
name: secret-guard
description: "排查并阻止敏感凭证文件落入业务代码目录。"
---

# 敏感文件扩展守卫（secret-guard）

- 运行 `python ai_src/lint.py --only secret_guard` 执行专项扫描。
- 可在 `ai_docs/lint_config.json` 的 `plugins.secret-guard` 下覆写 `blocked_suffixes`。
```

`secret-guard/checks/check_secret_guard.py`：

```python
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
from __future__ import annotations

from lint_checks import LintContext

NAME = "secret_guard"
DESCRIPTION = "检查 src/ 与 docs/ 中是否存在禁止入库的凭证后缀文件"


def run(ctx: LintContext) -> tuple[list[str], list[str]]:
    opts = ctx.options(NAME)
    suffixes = tuple(opts.get("blocked_suffixes", [".p12", ".pfx"]))
    issues: list[str] = []
    for folder in ("src", "docs"):
        base = ctx.root / folder
        if not base.is_dir():
            continue
        for fp in sorted(base.rglob("*")):
            if fp.is_file() and fp.suffix.lower() in suffixes:
                issues.append(f"检测到禁止入库的敏感文件: {fp.relative_to(ctx.root).as_posix()}")
    return issues, []
```

### 校验、接入与验证

```bash
# CLI 校验并接入
awkit plugin validate ./secret-guard
awkit plugin add ./secret-guard --dest /path/to/my_proj
awkit plugin list --dest /path/to/my_proj

# 或直接 Drop-in 放入项目 ai_plugins/ 后同步
cp -r ./secret-guard /path/to/my_proj/ai_plugins/secret-guard
cd /path/to/my_proj
python ai_src/lint.py --sync-plugins

# 验证懒激活快照、动态工具表、质检与钩子总线（无需手改 AGENTS.md / TOOLS.md / lint_config.json）
python ai_src/lint.py --brief
python ai_src/lint.py --tools
python ai_src/lint.py --only governance,secret_guard
python ai_src/hook_bus.py pre-edit --path src/demo.py

# 若插件声明了 requirements.txt / apt-packages.txt，重建 box 容器即自动装入
docker compose -f .docker/compose.yml up -d --build

# 卸载
awkit plugin remove secret-guard --dest /path/to/my_proj
```
