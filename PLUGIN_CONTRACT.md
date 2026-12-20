# Plugin Contract v1（插件开发与接入规范）

> 本规范定义 `agent-workspace-kit` 采用的 **VS Code 风格自包含插件契约（Plugin Contract v1，`schema_version: 1`）**，同时适用于仓库内置插件（`plugins/<id>/`）与任意第三方即插即用插件（Drop-in Plugins）。

---

## 1. 设计理念与核心约束

1. **混合模式与洁净项目根**：
   - 内置插件随 `awkit` 包分发，项目只需在 `.awkit/config.json` 的 `enabled_plugins` 声明启用；本地自定义插件与单文件覆写按需位于 `.awkit/plugins/<id>/`，不污染业务目录。容器编排与依赖统一放至 `.docker/compose.yml`、`.docker/requirements.txt` 与 `.docker/apt-packages.txt`。
2. **对 `AGENTS.md` 与 `.gitignore` 零侵入**：
   - 插件不得向 `AGENTS.md` 注入段落。
   - 项目根目录 `.gitignore` 由人类统一维护（已预置常见临时/缓存与迭代交付物忽略），插件与同步脚本不自动改写 `.gitignore`。
3. **懒加载按需激活（Lazy Activation）**：
   - `awkit brief` 动态输出 `[已启用插件 (N)]` 单行触发索引（`- <id>: <when> -> awkit plugin show <id>`）。
   - 宿主同步命令 `awkit plugin sync` 自动同步 `.docker/` 依赖与编排、缺失种子与日志标签；可选 `--skills` 按需导出 `.agents/skills/<id>/SKILL.md`。
   - AI 会话默认不预读任何插件目录，仅在当前任务命中 `activation.when` 时才执行 `awkit plugin show <id>` 按需阅读。
4. **单文件定制覆写（Override）**：
   - 需要针对特定项目微调内置插件的词表、依赖或检查规则时，运行 `awkit plugin export <id> <rel_file>` 将单文件导出至 `.awkit/plugins/<id>/<rel_file>`；`awkit plugin show`、`awkit run`、`awkit hook`、`awkit lint` 与 `awkit plugin sync` 均自动优先读取覆写文件。
5. **宿主机纯标准库与跨平台**：所有在宿主机执行的插件脚本（`checks`、`tools`、`hooks`）必须仅依赖 Python 3.11+ 标准库，显式声明 UTF-8 / `utf-8-sig` 读写，兼容 Windows / Linux / macOS。

---

## 2. `plugin.json` 完整契约（`schema_version: 1`）

每个插件根目录**必须**包含 `plugin.json`：

```json
{
  "schema_version": 1,
  "id": "my-plugin",
  "name": "示例插件展示名",
  "version": "0.1.0",
  "requires_kit": ">=0.2.0",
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
        "usage": "awkit run my-plugin my_tool -- --help"
      }
    ],
    "hooks": {
      "session-start": "scripts/my_hook.py",
      "pre-edit": "scripts/my_hook.py",
      "pre-bash": "scripts/my_hook.py",
      "stop": "scripts/my_hook.py"
    },
    "docker": {
      "base_image": "common-ai-custom:1",
      "base_from": "base",
      "base_dockerfile": "docker/Dockerfile.custom",
      "base_context": "docker",
      "requirements_file": "requirements.txt",
      "apt_packages_file": "apt-packages.txt",
      "needs_host_fonts": false,
      "empty_fonts_dir": "docker/empty_fonts"
    },
    "workspace_seeds": {
      "seed/config.json": "docs/dev/my_config.json"
    },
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
| `version` | `str` | 语义化版本号（如 `"0.1.0"`） |
| `requires_kit` | `str` | 兼容模板基线约束（如 `">=0.2.0"`、`"==0.2.0"`） |
| `description` | `str` | 非空一句话功能简介 |
| `activation.when` | `str` | 非空单句触发条件（写入 `awkit brief` 与可选 `.agents/skills/<id>/SKILL.md`） |
| `activation.skill` | `str` | 指向插件内工作流文档的相对路径（如 `"SKILL.md"`），文件必须存在 |

### 2.2 六项可选扩展点（`contributions`）

`contributions` 及其全部子键均可选，按需声明：

1. **`checks`**（模块化质检插件）
   - `dir`：包含 `check_*.py` 的插件内相对目录。
   - `enable`：默认随 `awkit lint` 启用的常驻检查模块名列表。
   - `on_demand`：按 CLI 参数（`CLI_TRIGGERS`）、`.awkit/config.json` 中非空 `targets.<name>` 或 `--only <name>` 按需激活的检查模块名列表（如 `report-cn` 的 `markdown`/`tex`/`docx`/`pptx`）。
   - `enable` 与 `on_demand` 不可重叠，且全局不得与内置 `governance` 或其他插件重名。
   - `default_options`：按 `plugin_id` 严格隔离作用域的默认参数（仅对本插件检查器生效，优先级：`plugin.default_options < config.json options < plugins.<id> < options.<check_name>`）。
   - `awkit lint` 自动扫描活跃插件 `checks/check_*.py`（优先加载 `.awkit/plugins/<id>/` 中的单文件覆写）。
2. **`tools`**（动态工具索引与统一 CLI 接口公约）
   - 对象数组，每项包含 `scenario`、`script`（插件内存在的文件相对路径）、`summary`、`usage`。
   - 运行 `awkit run --list [--json]`（或 `awkit brief`）时动态聚合展示，并通过 `awkit run <plugin> <tool> -- [args...]` 统一调度（注入 `AWKIT_PROJECT_ROOT`、`AWKIT_PLUGIN_ID`、`AWKIT_PLUGIN_CONFIG_JSON` 与 `PYTHONPATH`，优先解析单文件覆写）。
   - **项目级插件默认参数（`.awkit/config.json` `plugins.<id>`）**：`awkit run` 自动读取当前项目 `.awkit/config.json` 中 `plugins.<id>` 字典并以 JSON 写入环境变量 `AWKIT_PLUGIN_CONFIG_JSON` 透传给工具脚本（与 `checks` 共享同一配置命名空间）；插件脚本应遵循 **CLI 显式参数 > `plugins.<id>` 默认值 > 脚本内置默认值** 的优先级，使常见项目级小适配无需 `export` 改源码。
   - **插件脚本 CLI 参数公约（推荐遵循）**：
     - 输出路径统一支持 `-o / --out`（目录输出支持 `-o / --outdir`），覆盖确认统一 `--overwrite`，预演/只读统一 `--dry-run` / `--check`，结构化输出按需支持 `--json`；
     - 包含多步骤处理的复杂脚本（如 `docx_polish`）应将步骤具名模块化并提供 `--only` / `--skip` / `--list-steps`，使常见项目级小适配通过传参完成而无需 `export` 改源码；
     - `SKILL.md` 应包含紧凑的“工具与常用参数速查表”（控制在 `skill_max_lines` 上限内），并注明可通过 `-- --help` 查询完整参数。
3. **`hooks`**（底座运行时钩子事件总线）
   - 键取自 `session-start`、`pre-edit`、`pre-bash`、`stop`，值为插件内 Python 脚本相对路径。
   - **独立于 `agent-hooks` 与防自锁设计**：
     - 通用底座内置受管事件总线 `awkit hook`（`awkit/hook_bus.py`，配合共享辅助 `awkit/hook_utils.py`），即使未启用 `agent-hooks` 插件，任何声明 `contributions.hooks.<event>` 的第三方插件也可原生生效。
     - 若当前 0 个插件声明某事件，`awkit hook` 以退出码 `0` 静默放行，停用 `agent-hooks` 绝不会导致 Cursor `failClosed: true` 锁死。
     - 若本地第三方插件的 `plugin.json` 写坏，`pre-edit` 放行对该损坏 `plugin.json` 本身的编辑以解除死锁。
   - **调度、归一化信封与传参契约**：`awkit hook` 按插件 `id` 字典序依次执行：
     - `python <script> <event> --root <root> --format <fmt>`（`pre-edit` 透传 `--path <target>`，`pre-bash` 透传 `--cmd <command>`）；
     - 通过 `stdin` 透传原始 Claude / Cursor JSON 负载，并注入归一化字段 `"_awkit": {"version": 1, "event": ..., "root": ..., "format": ..., "path": ..., "rel_path": ..., "command": ...}`；
     - 自动将 `awkit` 包路径注入 `PYTHONPATH` 并设置 `AWKIT_HOOK_BUS_ACTIVE=1` 防止递归调用。
   - **退出码与输出约定**：
     - `pre-edit` / `pre-bash`：退出 `0` 放行；任一插件钩子退出非零（推荐 `2`）即立刻短路阻断（总线返回 `2` 并透传其 `stderr` 原因）。
     - `session-start` / `stop`：永不阻断会话（总线始终退出 `0`）；各插件向 `stdout` 输出的纯文本或 JSON 会被合并到单份钩子响应中。
4. **`docker`**（统一单容器 `box` 与共享基础镜像分层模型）
   - **严格依赖文件名契约（校验器强制执行）**：
     - 若声明 `requirements_file`，其规范化相对路径**必须严格为 `"requirements.txt"`**（且位于插件根目录）；
     - 若声明 `apt_packages_file`，其规范化相对路径**必须严格为 `"apt-packages.txt"`**（且位于插件根目录）；
     - `awkit plugin sync` 自动汇总写入 `.docker/requirements.txt` 与 `.docker/apt-packages.txt` 的 `# KIT:PLUGINS BEGIN/END` 区块（支持单文件覆写）；`--no-docker` 宿主机项目可通过 `awkit plugin deps [-o requirements.txt | --install]` 汇总或安装已启用插件的 Python 依赖。
   - **声明式共享基础镜像与字体挂载**：
     - 若插件需要专用重型系统工具链（如 `report-cn` 的 TeX Live / LibreOffice / Pandoc），可声明 `base_image`（如 `"common-ai-report:1"`）、`base_from`（默认 `"base"`）、`base_dockerfile` 与 `base_context`，由宿主机 `awkit docker build` 按拓扑顺序统一构建。
     - `awkit plugin sync` 自动更新 `.docker/compose.yml` 中的 `# KIT:BOX-BASE-IMAGE` 与 `# KIT:BOX-VOLUMES` 区块（在 `needs_host_fonts: true` 时挂载宿主机字体，卸载插件时自动回退）。
5. **`workspace_seeds`**（项目工作区种子文件）
   - 映射 `{"<插件内相对源路径>": "<项目根相对目标路径>"}`。初始化或执行同步时**仅在目标文件不存在时复制**，绝不覆盖用户已定制的文件（例如 `changelog` 将人类视图渲染至 `docs/dev/changelog.md`）。
6. **`log_tags`**（变更日志领域标签）
   - 映射 `{"<tag>": "<中文说明>"}`，若项目存在 `.awkit/log_schema.json`（如启用了 `changelog` 插件），同步时自动合并注册。

---

## 3. 安全边界、冲突检测与单源校验

- **单源运行时**：Plugin Contract v1 的校验、目录摘要、冲突检测与同步逻辑唯一实现于 `awkit/plugin_runtime.py`，由 `awkit lint`、`awkit plugin` 与 `awkit upgrade` 共同复用，消除双套漂移。
- **路径防穿越**：所有声明的源路径与目标路径均禁止绝对路径（`/`、`C:\...`）、禁止 `..` 上溯，且源文件必须实际存在于插件目录内部。
- **冲突检测**：启用与治理体检自动拦截重复 `id`、重复 `checks.enable`/`on_demand` 名称（含静态 AST 检查 `NAME`）、重复 `workspace_seeds` 目标路径，以及多插件 `docker.base_image` 冲突。
- **目录摘要与升级策略**：`.awkit/manifest.json`（`schema_version: 3`）按 `plugins.<id> = {version, source, digest}` 记录插件状态；`digest` 为确定性目录 SHA-256（忽略 `__pycache__`/`*.pyc`/`*.pyo`）。
  - `source: "builtin"`：随 `awkit` 包直接升级，无需拷贝源码进项目；
  - `source: "local"`（位于 `.awkit/plugins/<id>/`）：升级模板时原样保留，绝不覆写。
- **薄桩与 Compose 同步保护**：
  - 可选 `.agents/skills/<id>/SKILL.md` 由 `<!-- AUTO-GENERATED BY KIT PLUGIN SYNC; DO NOT EDIT MANUALLY -->` 标记，清理过期桩时不触碰人工编写的自定义技能。
  - `.docker/compose.yml` 校验哈希时自动归一 `# KIT:BOX-BASE-IMAGE` 与 `# KIT:BOX-VOLUMES` 受管区块。

---

## 4. 快速创建第三方插件（Quickstart）

### 方式 A：使用 `awkit plugin new` 一键生成脚手架（推荐）

```bash
# 生成含质检模块、钩子脚本与 Docker 增量依赖骨架的独立插件目录
awkit plugin new secret-guard --dest . --name "敏感文件扩展守卫" --with-check --with-hook --with-docker

# 或直接生成并安装同步到已有派生项目（写入 .awkit/plugins/secret-guard/ 并登记为 local 插件）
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
  "version": "0.1.0",
  "requires_kit": ">=0.2.0",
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

- 运行 `awkit lint --only secret_guard` 执行专项扫描。
- 可在 `.awkit/config.json` 的 `plugins.secret-guard` 下覆写 `blocked_suffixes`。
```

`secret-guard/checks/check_secret_guard.py`：

```python
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
from __future__ import annotations

from awkit.lint_checks import LintContext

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

# 或直接 Drop-in 放入项目 .awkit/plugins/ 后同步
cp -r ./secret-guard /path/to/my_proj/.awkit/plugins/secret-guard
cd /path/to/my_proj
awkit plugin sync

# 验证懒激活快照、插件工具表、质检与钩子总线
awkit brief
awkit run --list
awkit lint --only governance,secret_guard
```
